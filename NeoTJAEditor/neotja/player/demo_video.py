"""Player の無音背景動画(難易度選択・曲名表示・結果画面)。

- 難易度選択: 試聴の音源の時計に追従する(DEMOSTART・折り返しも音源に合わせる)。
- 曲名表示: 難易度選択の動画をそのまま引き継ぎ(set_targets)、試聴が止まったら
  自分の時計で流し続ける(free_run。無音・ループ)。
- 結果画面: 最初から自分の時計で流す(start(..., free=True))。

コマは再生画面の背景と同じ係(backdrop.FrameReader)で読む。別のプロセスが
出す大きさへ縮めてから渡すので、GUI の手間は 1080p でも1秒あたり 65ms。
前の QMediaPlayer + toImage は 1080p60 で 456ms かかり、遅い PC では画面が
カクついた(2027-01-02)。音源の時計より前のコマのうち、いちばん新しいものを
出すので、ずれは1コマに収まる。
"""
import os
import threading
import time

from PySide6.QtCore import QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter

VIDEO_EXTENSIONS = {'.mp4', '.webm', '.mov', '.mkv', '.avi', '.m4v'}


def is_video_path(path):
    return os.path.splitext(str(path or ''))[1].lower() in VIDEO_EXTENSIONS


def draw_cover(p, w, h, image):
    """image を w x h の面いっぱいに敷く(はみ出しは切る)。"""
    k = max(w / float(image.width()), h / float(image.height()))
    sw, sh = w / k, h / k
    p.save()
    if abs(k * p.device().devicePixelRatioF() - 1.0) > 0.01:
        p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.drawImage(QRectF(0, 0, w, h), image,
                QRectF(round((image.width() - sw) / 2), round((image.height() - sh) / 2), sw, sh))
    p.restore()


class DemoVideo(QObject):
    #: 時計がこれより戻ったら / 先へ飛んだら、その位置から読み直す(秒)。
    SEEK_BACK, SEEK_AHEAD = 0.15, 3.0
    #: 読み直してから最初のコマが届くまで待つ上限(秒)。
    GRACE = 5.0

    def __init__(self, core, frame_callback, clear_callback, parent=None):
        super().__init__(parent)
        self.core = core
        self._frame_callback = frame_callback
        self._clear_callback = clear_callback
        self.path = ""
        #: 音源の時計を見ずに、自分で流し続けているか(無音・ループ)。
        self.free = False
        #: 最後に届いた絵(引き継ぎ先へすぐ渡すため)と、その時刻。
        self.last_image, self._at = None, None
        #: 動画の (幅, 高さ, fps, 長さ秒)。別のスレッドで調べ終わるまで None。
        self._info = None
        self._reader = None
        #: 自分の時計が 0 だった時刻。最初のコマが届くまでは None(進めない)。
        self._zero = None
        self._generation = 0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(10)
        self._timer.timeout.connect(self._tick)

    def start(self, path, free=False):
        """path を読み込んで流す。free=True なら音源の時計を見ずに、
        読めたら頭から無音でループ再生する(結果画面・曲名表示のやり直し)。"""
        self.stop()
        if not is_video_path(path) or not os.path.isfile(path):
            return
        self.path = path
        self.free = bool(free)
        self._generation += 1
        found = self._found = []

        def probe():
            from neotja.player.backdrop import probe_video
            found.append(probe_video(path))
        threading.Thread(target=probe, name="neotja-demoprobe", daemon=True).start()
        self._timer.start()

    _found = None

    def set_targets(self, frame_callback, clear_callback):
        """絵を渡す先を替える(難易度選択 → 曲名表示など)。最後の絵はすぐ渡す。"""
        self._frame_callback = frame_callback
        self._clear_callback = clear_callback
        if self.last_image is not None:
            frame_callback(self.last_image)

    def free_run(self):
        """音源の時計から離れ、今の位置から自分で流し続ける(無音・ループ)。
        試聴が止まった・下がりきったあとも絵を止めないため。"""
        if self.free:
            return
        self.free = True
        if self._at is not None:
            self._zero = time.monotonic() - self._at

    def stop(self):
        self._generation += 1
        self._timer.stop()
        self._close()
        self._found = self._info = self.last_image = None
        if self.core is not None and not self.free:
            self.core.set_demo_video_duration(None)
        self._clear_callback()

    # ------------------------------------------------------------------
    def _close(self):
        reader, self._reader = self._reader, None
        self._at = self._zero = None
        if reader is not None:
            reader.close()

    def _size(self):
        """読む大きさ。画面いっぱいに敷いたときの実寸(元より大きくはしない)。"""
        from neotja.player.backdrop import decode_size
        w, h = self._info[0], self._info[1]
        page = self.parent()
        page = getattr(page, "body", page)
        want = h
        if page is not None and hasattr(page, "devicePixelRatioF"):
            want = max(page.height(), page.width() * h / float(w)) * page.devicePixelRatioF()
        return decode_size(w, h, round(want))

    def _open(self, at):
        from neotja.player.backdrop import MAX_FPS, FrameReader
        self._close()
        w, h = self._size()
        self._reader = FrameReader(self.path, at, w, h, min(self._info[2], MAX_FPS))

    def _probed(self):
        """動画を調べ終わったか。読めない動画なら、ここで止める。"""
        if self._info is not None:
            return True
        if not self._found:
            return False
        self._info = self._found[0]
        if self._info is None:
            self.stop()
            return False
        if not self.free and self.core is not None and self._info[3]:
            self.core.set_demo_video_duration(self._info[3])
        return True

    def _now(self):
        """いま出すべき動画の秒。まだ決まらなければ None。"""
        if self.free:
            if self._reader is None:
                return 0.0
            return self._reader.start if self._zero is None else time.monotonic() - self._zero
        if self.core is None or not self.core.demo_ready():
            return None
        return max(0.0, self.core.demo_position())

    def _tick(self):
        if not self._probed():
            return
        t, end = self._now(), self._info[3]
        if t is None:
            return
        r = self._reader
        if end and t >= end - 0.5 / self._info[2]:      # 終わりまで来た。頭へ
            if self.free:
                t, r = 0.0, None
            elif t >= end:
                self.core.restart_demo()
                return
        head = None if r is None else r.start if self._at is None else self._at
        if (r is None or t < head - self.SEEK_BACK
                or t > head + self.SEEK_AHEAD
                and (self._at is not None or time.monotonic() - r.started_at > self.GRACE)):
            if r is not None and r.eof and self._at is not None and t > head:
                if self.free:                           # 長さの分からない動画の終わり
                    self._open(0.0)
                return                                  # 音源だけ先へ。最後の絵のまま
            self._open(t)
            r = self._reader
        got = r.take(t)
        if got is None:
            return
        self._at, image, buf = got
        image._keep = buf           # 絵は buf の中身を指すだけ。絵より先に消さない
        if self.free and self._zero is None:
            self._zero = time.monotonic() - self._at
        self.last_image = image
        self._frame_callback(image)
