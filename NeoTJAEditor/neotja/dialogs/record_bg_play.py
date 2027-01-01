# -*- coding: utf-8 -*-
"""録画の背景の見本を、譜面と重ねたまま動かす(利用者の指定 2026-12-30)。

動画は ffmpeg に**見本の大きさまで縮めて**吐かせ(player/backdrop.FrameReader。
待たずに読む)、時計が来たコマの上へ、いまの設定の画面とジャケットを重ねる。
録画の出来上がりには関わらない。音は鳴らさない。
"""
import os
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage

from neotja.dialogs.record_bg_check import _bg_frame, _lay_bg, compose_check_frame

#: 再生中の見本の高さ。元の動画が 4K でも、読む量はこれで決まる。
PLAY_H = 540
TICK_MS = 33
#: 見本は CPU で復号する。4K の途中から始めると、GPU の復号は最初の
#: コマまで 4.0 秒、CPU 4スレッドなら 0.7 秒(実測、H.264 の 4K60)。
THREADS = 4
#: つまみや秒数を動かし終えてから、動画を読み直すまで(秒)。
SETTLE_SEC = 0.15
#: 動画がこれより遅れたら、追いつくまで時計を待たせる(秒)。4K は
#: 読み始めや重い所で遅れる。待たせないと、最後まで1コマも出ない。
LAG_SEC = 0.3


class BgPlayer(QObject):
    #: (絵, 曲の秒)
    shown = Signal(QImage, float)

    def __init__(self, bg, at, widget, canvas=None, parent=None):
        super().__init__(parent)
        cw, ch = canvas or ((widget.width(), widget.height()) if widget is not None
                            else (1280, 720))
        k = min(1.0, PLAY_H / float(ch))
        self.size = (int(round(cw * k)) & ~1, int(round(ch * k)) & ~1)
        self._scale = k
        self._widget = widget
        self._at, self._since = float(at), None
        self._reader = self._last = self._still = None
        self._info, self._probed, self._looking = None, "", False
        self._due = 0.0
        self._set_bg(bg)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    def _set_bg(self, bg):
        # 枠の太さは出来上がりの画素なので、見本の大きさに合わせて細くする。
        bg.art_edge = int(round((getattr(bg, "art_edge", 0) or 0) * self._scale))
        self.bg = bg
        self.video = bool(bg) and not bg.is_image and os.path.isfile(bg.path)

    def start(self):
        self._since = time.monotonic()
        self._open(self.bg.path if self.video else "")
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self._close()

    def now(self):
        return self._at + (time.monotonic() - self._since)

    def change(self, bg, at):
        """設定か見る位置が変わった。止めずに合わせる。"""
        old = (self.bg.path, self.bg.offset)
        jumped = abs(at - self.now()) > 0.2
        self._set_bg(bg)
        self._still = None
        if jumped:
            self._at, self._since = float(at), time.monotonic()
        if jumped or (bg.path, bg.offset) != old:
            self._close()
            self._due = time.monotonic() + SETTLE_SEC
            if bg.path != old[0]:
                self._last = None
                self._open(bg.path if self.video else "")

    # ---- 動画 -----------------------------------------------------------
    def _open(self, path):
        """大きさを調べる(時間がかかることがあるので別のスレッドで)。"""
        self._info, self._probed, self._looking = None, path, bool(path)
        if not path:
            return

        def look():
            from neotja.player.backdrop import probe_video
            info = probe_video(path)
            if self._probed == path:
                self._info = info
                self._looking = False
        threading.Thread(target=look, name="neotja-bgprobe", daemon=True).start()

    def _close(self):
        reader, self._reader = self._reader, None
        if reader is not None:
            if self._last is not None:
                self._last = self._last.copy()   # 絵は読み手の入れ物を指している
            reader.close()

    def _video(self, song_sec):
        """いま出す動画のコマ。まだ無ければ前のコマ(それも無ければ黒)。"""
        t = song_sec + self.bg.offset
        if self._reader is None and self._info and time.monotonic() >= self._due:
            from neotja.player.backdrop import FrameReader, decode_size
            w, h, fps, _dur = self._info
            dw, dh = decode_size(w, h, self.size[1], cap=PLAY_H)
            self._reader = FrameReader(self.bg.path, max(0.0, t), dw, dh, fps,
                                       hwaccel="", threads=THREADS)
        if t < 0.0:
            return None
        if self._reader is not None:
            got = self._reader.take(t)
            if got is not None:
                self._last = got[1]
        return self._last

    def _hold(self, at):
        """動画がまだなら、時計を動画の所で待たせる。返り値は出す秒。"""
        t = at + self.bg.offset
        if t < 0.0:
            return at
        reader = self._reader
        if reader is None:
            if not (self._looking or self._info):
                return at                       # 読めない動画
            keep = self._at
        elif reader.eof:
            return at
        elif not reader.frames:
            keep = reader.start - self.bg.offset
        elif reader.next_time() < t - LAG_SEC:
            keep = reader.next_time() - self.bg.offset
        else:
            return at
        self._at, self._since = min(at, keep), time.monotonic()
        return self._at

    # ---- 1コマ ----------------------------------------------------------
    def _tick(self):
        at, (w, h) = self.now(), self.size
        base = None
        if self.video:
            at = self._hold(at)
            src = self._video(at)
            if src is None:
                base = QImage(w, h, QImage.Format_RGB32)
                base.fill(Qt.black)
            else:
                base = _lay_bg(src, self.bg, w, h)
        elif self.bg:
            if self._still is None:
                self._still = _bg_frame(self.bg, 0.0, w, h)
            base = None if self._still is None else self._still.copy()
        if self._widget is not None:
            base = compose_check_frame(self._widget, self.bg, at,
                                       canvas=(w, h), base=base)
        if isinstance(base, QImage):
            self.shown.emit(base, at)
