"""段位を選ぶ画面。D・K(←・→)で札を送り、F・J(Enter)で決める。

絵は dan_view。札は左端が「戻る」で、端まで行くと反対側へ回る。
"""
import time

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from neotja.player import dan_view, look

MAKE, EXPORT = dan_view.MAKE, dan_view.EXPORT
MOVE = {Qt.Key_D: -1, Qt.Key_Left: -1, Qt.Key_K: 1, Qt.Key_Right: 1}
DECIDE = (Qt.Key_F, Qt.Key_J, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space)
#: 段位を替えたとき、右と左の中身が出てくる動き(秒)と横のずれ。
SHOW_SEC, SHIFT = 0.12, 46


class DanPage(QWidget):
    #: 時計(録画では、仮の時計に差し替える)。
    _clock = staticmethod(time.perf_counter)

    back_requested = Signal()
    #: 決めた段位(dan.Dan)。
    chosen = Signal(object)
    sound_requested = Signal(str)
    #: 「作る」を決めた(自分のパックだけに出る)。
    make_requested = Signal()
    #: 「書き出し」を決めた(段位の入った自分のパックだけに出る)。
    export_requested = Signal()

    #: 段位 → {"seal": (合格, 輪), "best": {条件: 値}}。PlayerHost が入れる。
    record_of = staticmethod(lambda _dan: None)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.title = ""
        self.dans = [None]
        self.index = 0
        #: まとまりの道 → 前に選んでいた番目。
        self._seen = {}
        self._path = ""
        self._records = []
        self._rects = []
        self._top = self._body = None
        self._dir, self._t0 = 0, 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(6)
        self._timer.timeout.connect(self._tick)

    def set_dans(self, dan_set, own=False):
        """own は NeoTJAEditor で作ったパック(右端に「作る」「書き出し」が付く)。"""
        self._path, self.title = dan_set.path, dan_set.name
        self.dans = [None] + list(dan_set.dans)
        if own:
            self.dans += [MAKE] + [EXPORT] * bool(dan_set.dans)
        self.index = min(self._seen.get(self._path, 1), len(self.dans) - 1)
        self._timer.stop()
        self.refresh()

    def refresh(self):
        """合格の印・自己ベスト・名札を読み直す。"""
        from neotja.player.results import nameplate_pixmap
        self._records = [(self.record_of(d) if d and not isinstance(d, str) else None) or {}
                         for d in self.dans]
        self._nameplate = nameplate_pixmap(self.cfg)
        self._top = self._body = None
        self.update()

    def select(self, index):
        """音も動きもなしで選ぶ。"""
        self.index = max(0, min(index, len(self.dans) - 1))
        self._seen[self._path] = self.index
        self._top = self._body = None
        self.update()

    def current(self):
        """選んでいる段位。「戻る」「作る」「書き出し」なら None。"""
        d = self.dans[self.index]
        return None if isinstance(d, str) else d

    # --- 選ぶ ------------------------------------------------------------
    def move_to(self, index, way=0):
        if index == self.index:
            return
        self._dir = way or (1 if index > self.index else -1)
        self.index = index
        self._seen[self._path] = index
        self.sound_requested.emit("ka")
        self._top = self._body = None
        self._t0 = self._clock()
        self._timer.start()
        self.update()

    def move_by(self, n):
        self.move_to((self.index + n) % len(self.dans), n)

    def decide(self):
        dan = self.current()
        if self.dans[self.index] == MAKE:
            self.sound_requested.emit("don")
            self.make_requested.emit()
            return
        if self.dans[self.index] == EXPORT:
            self.sound_requested.emit("don")
            self.export_requested.emit()
            return
        if dan is None:
            self.go_back()
            return
        self.sound_requested.emit("don")
        self.chosen.emit(dan)

    def go_back(self):
        self.sound_requested.emit("back")
        self.back_requested.emit()

    #: 録画の進み具合(0〜1)。していなければ None。
    recording = None

    def set_recording(self, rate):
        self.recording = rate
        self.update()

    def _tick(self):
        if self._clock() - self._t0 >= SHOW_SEC:
            self._timer.stop()
        self.update()

    def keyPressEvent(self, ev):
        if ev.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(ev)
            return
        if ev.key() in MOVE:
            self.move_by(MOVE[ev.key()])
        elif ev.key() in DECIDE:
            if not ev.isAutoRepeat():
                self.decide()
        elif ev.key() == Qt.Key_Escape:
            self.go_back()
        else:
            super().keyPressEvent(ev)
            return
        ev.accept()

    def _s(self):
        return max(0.3, min(self.width() / 1920.0, self.height() / float(1080 - look.BAND_H)))

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return
        s = self._s()
        x = (ev.position().x() - (self.width() - 1920 * s) / 2) / s
        y = ev.position().y() / s + look.BAND_H
        k = next((k for k, r in self._rects if r.contains(x, y)), None)
        if k is not None and k != self.index:
            self.move_to(k)
        elif k is not None or dan_view.PANEL.contains(x, y) and self.current():
            self.decide()

    def wheelEvent(self, ev):
        d = ev.angleDelta().y()
        k = self.index + (-1 if d > 0 else 1)
        if d and 0 <= k < len(self.dans):
            self.move_to(k)
        ev.accept()

    # --- 描く ------------------------------------------------------------
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._top = self._body = None

    def _layer(self, paint, fill):
        s, dpr = self._s(), self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr + .5), int(self.height() * dpr + .5))
        pm.setDevicePixelRatio(dpr)
        pm.fill(fill)
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.translate((self.width() - 1920 * s) / 2, -look.BAND_H * s)
        p.scale(s, s)
        paint(p)
        p.end()
        return pm

    def paintEvent(self, ev):
        from neotja.player.results import _skin_pm
        art = {"plates": _skin_pm("Dan_Select_Plate.png"), "seals": _skin_pm("Result_DanRank.png")}
        seals = [r.get("seal") for r in self._records]
        if self._top is None:
            def top(p):
                self._rects = dan_view.paint_tabs(
                    p, [d if d is None or isinstance(d, str) else d.title for d in self.dans], self.index, seals, art)
                dan_view.paint_nameplate(p, self._nameplate)
            self._top = self._layer(top, look.BASE)
        dan = self.current()
        if self._body is None:
            self._body = self._layer(
                lambda p: dan and dan_view.paint_body(
                    p, dan, seals[self.index], self._records[self.index].get("best"), art), Qt.transparent)
        p = QPainter(self)
        p.drawPixmap(0, 0, self._top)
        t = 1.0
        if self._timer.isActive():
            t = min(1.0, (self._clock() - self._t0) / SHOW_SEC)
        ease = 1 - (1 - t) ** 3
        p.setOpacity(ease)
        p.drawPixmap(QRectF(self._dir * SHIFT * self._s() * (1 - ease), 0, self.width(),
                            self.height()), self._body, QRectF(self._body.rect()))
        if self.recording is not None:
            s = self._s()
            p.setOpacity(1.0)
            p.setRenderHint(QPainter.TextAntialiasing)
            look.text_mid(p, self.width() / 2 + 830 * s, 40 * s,
                          "● 録画 %d%%" % (self.recording * 100), 26 * s, QColor("#ff6b5a"))
        p.end()
