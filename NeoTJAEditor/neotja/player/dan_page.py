"""段位を選ぶ画面。D・K(←・→)で札を送り、F・J(Enter)で決める。

絵は dan_view。札は左端が「戻る」で、端まで行くと反対側へ回る。
"""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from neotja.player import dan_view, look
from neotja.player.dan import Failed

MAKE, EXPORT = dan_view.MAKE, dan_view.EXPORT
MOVE = {Qt.Key_D: -1, Qt.Key_Left: -1, Qt.Key_K: 1, Qt.Key_Right: 1}
DECIDE = (Qt.Key_F, Qt.Key_J, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space)
#: 段位を替えたときの動き(AC を測った値)。お題は画面1枚ぶん横へ流れる: 一気に
#: 動く長さ・そこで動く割合・最後にゆっくり寄せて止まるまで(秒)。札の枠は TAB_SEC。
RUSH, RUSHED, SHOW_SEC, TAB_SEC = 0.13, 0.93, 0.3, 0.2


def slide(t):
    """動き始めて t 秒の、お題の進み(0〜1)。"""
    if t < RUSH:
        return RUSHED * t / RUSH
    u = min(1.0, (t - RUSH) / (SHOW_SEC - RUSH))
    return RUSHED + (1 - RUSHED) * (1 - (1 - u) ** 2)


#: 焼いておく中身の数(1080p で1枚 8MB ほど)。
KEEP = 7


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
        #: 焼いたお題 {番目: 絵}・焼いた札。
        self._bodies, self._tabs = {}, {}
        #: お題を横に並べた帯 {場所: 番目} と、行き先・動き始め・いまの場所。
        self._strip, self._to, self._was, self._x = {0: 0}, 0, 0.0, 0.0
        #: 動き始めの所・いまの所・離れた所へ飛んだか。
        self._from = self._pos = 0.0
        self._jump, self._t0 = False, None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(6)
        self._timer.timeout.connect(self._tick)
        # 中身は字が重い(1枚 50〜100ms)ので、止まっているあいだに隣を焼いておく。
        self._ahead = QTimer(self)
        self._ahead.setSingleShot(True)
        self._ahead.setInterval(60)
        self._ahead.timeout.connect(self._bake_ahead)

    def set_dans(self, dan_set, own=False):
        """own は NeoTJAEditor で作ったパック(右端に「作る」「書き出し」が付く)。"""
        self._path, self.title = dan_set.path, dan_set.name
        # 読めなかった段位は、わけを見せるために後ろへ並べる(決められない)。
        self.dans = [None] + list(dan_set.dans) + list(dan_set.failed)
        if own:
            self.dans += [MAKE] + [EXPORT] * bool(dan_set.dans)
        self.index = min(self._seen.get(self._path, 1), len(self.dans) - 1)
        self._timer.stop()
        self.refresh()

    def refresh(self):
        """合格の印・自己ベスト・名札を読み直す。"""
        from neotja.player.results import nameplate_pixmap
        self._records = [(self.record_of(d) if d and not isinstance(d, (str, Failed)) else None) or {}
                         for d in self.dans]
        self._nameplate = nameplate_pixmap(self.cfg)
        self._bodies, self._tabs = {}, {}
        self.update()

    def select(self, index):
        """音も動きもなしで選ぶ。"""
        self.index = max(0, min(index, len(self.dans) - 1))
        self._seen[self._path] = self.index
        self._timer.stop()
        self.update()

    def current(self):
        """選んでいる段位。「戻る」「作る」「書き出し」と、読めない段位なら None。"""
        d = self.dans[self.index]
        return None if isinstance(d, (str, Failed)) else d

    # --- 選ぶ ------------------------------------------------------------
    def move_to(self, index, way=0):
        """way は流れる向き(端から反対側へ回るとき)。"""
        if index == self.index:
            return
        way = way or (1 if index > self.index else -1)
        if self._timer.isActive():
            self._was = max(self._to - 1.0, min(self._to + 1.0, self._x))
        else:
            self._strip, self._to, self._was = {0: self.index}, 0, 0.0
        self._to += way
        self._strip[self._to] = index
        self._jump = abs(index - self.index) > 1
        self._from = float(self.index) if self._jump or not self._timer.isActive() else self._pos
        self.index = index
        self._seen[self._path] = index
        self.sound_requested.emit("ka")
        self._t0 = None             # 次に描いた時から動かす
        self._timer.start(look.tick_ms(self))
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
        if isinstance(self.dans[self.index], Failed):
            self.sound_requested.emit("error")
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
        if self._t0 is not None and self._clock() - self._t0 >= SHOW_SEC:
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
        if k == 0:                  # 「戻る」は1回で戻る
            self.go_back()
        elif k is not None and k != self.index:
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
        self._bodies, self._tabs = {}, {}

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

    def _body_pm(self, k, art):
        """k 番目のお題(札・曲・条件)。"""
        pm = self._bodies.pop(k, None)
        if pm is None:
            d, rec = self.dans[k], self._records[k]
            pm = self._layer(
                (lambda q: dan_view.paint_failed(q, d)) if isinstance(d, Failed) else
                lambda q: d and not isinstance(d, str) and dan_view.paint_body(
                    q, d, rec.get("seal"), rec.get("best"), art), look.BASE)
            while len(self._bodies) >= KEEP:
                self._bodies.pop(next(iter(self._bodies)))
        self._bodies[k] = pm            # 最後に使ったものほど後ろ
        return pm

    def _next_bake(self):
        """先に焼いておく番目(隣の2つずつ)。揃っていれば None。"""
        n = len(self.dans)
        return next((k for k in ((self.index + d) % n for d in (1, -1, 2, -2))
                     if k not in self._bodies), None)

    def _bake_ahead(self):
        k = self._next_bake()
        if k is None or self._timer.isActive() or not self.isVisible():
            return
        from neotja.player.results import _skin_pm
        self._body_pm(k, {"plates": _skin_pm("Dan_Select_Plate.png"),
                          "seals": _skin_pm("Result_DanRank.png")})
        self._ahead.start()

    def _tab_pm(self, k, sheet):
        """札1枚を焼いたもの(字が重いので、動かすあいだに描き直さない)。"""
        pm = self._tabs.get(k)
        if pm is None:
            s, d = self._s() * self.devicePixelRatioF(), self.dans[k]
            pm = QPixmap(math.ceil(dan_view.TAB_W * s), math.ceil(dan_view.TAB_H * s))
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            q.scale(s, s)
            dan_view.paint_tab(q, QRectF(0, 0, dan_view.TAB_W, dan_view.TAB_H),
                               d if d is None or isinstance(d, str) else d.title, sheet,
                               isinstance(d, Failed))
            q.end()
            pm.setDevicePixelRatio(self.devicePixelRatioF())
            self._tabs[k] = pm
        return pm

    def _paint_tabs(self, p, ease, seals, art):
        """上の札。隣へ動くときは枠が滑り、離れた所へは枠が入れ替わる。"""
        V, n, s = dan_view, len(self.dans), self._s()
        self._pos = pos = self._from + (self.index - self._from) * ease
        left, first = V.tab_row(n, pos)
        # 押せる場所は、動き終わった所で見る。
        home, at = V.tab_row(n, self.index)
        self._rects = [(k, QRectF(home + k * V.PITCH, V.TAB_Y + 12 * (k == self.index),
                                  V.TAB_W, V.TAB_H))
                       for k in range(int(at), min(n, int(at) + V.SHOWN))]
        if self._jump:
            on = {int(round(self._from)): 1 - ease, self.index: ease}
        else:
            on = {k: 1 - abs(k - pos) for k in (math.floor(pos), math.ceil(pos))}
        ox, dpr = (self.width() - 1920 * s) / 2, self.devicePixelRatioF()
        p.save()
        p.translate(ox, -look.BAND_H * s)
        p.scale(s, s)
        seen = []
        for k in range(max(0, math.floor(first)), min(n, math.ceil(first) + V.SHOWN)):
            # 端から出入りする札は、端で薄くする。
            a = min(1.0, k - first + 1, first + V.SHOWN - k)
            if a <= 0:
                continue
            x, y = left + k * V.PITCH, V.TAB_Y + 12 * max(0.0, on.get(k, 0.0))
            pm = self._tab_pm(k, art["plates"])
            # 画素に合わせる(字がにじまない。1枚ずつ拡大縮小の計算もしなくて済む)。
            x = (round((ox + x * s) * dpr) / dpr - ox) / s
            y = round((y - look.BAND_H) * s * dpr) / dpr / s + look.BAND_H
            r = QRectF(x, y, V.TAB_W, V.TAB_H)
            p.setOpacity(a)
            p.save()
            p.resetTransform()
            p.drawPixmap(QPointF(round((ox + x * s) * dpr) / dpr,
                                 round((y - look.BAND_H) * s * dpr) / dpr), pm)
            p.restore()
            seen.append((k, r, a))
        if self._jump:
            for k, r, a in seen:
                if on.get(k, 0) > 0:
                    p.setOpacity(a * on[k])
                    V.paint_frame(p, r, art["plates"])
        else:
            p.setOpacity(1.0)
            V.paint_frame(p, QRectF(left + pos * V.PITCH, V.TAB_Y + 12, V.TAB_W, V.TAB_H),
                          art["plates"])
        for k, r, a in seen:
            p.setOpacity(a)
            V.paint_seal(p, r.center().x(), r.y() + 30, 84, seals[k], art["seals"])
        p.restore()

    def _moved(self):
        """動き始めてからの秒。止まっていれば SHOW_SEC。"""
        if not self._timer.isActive():
            return SHOW_SEC
        return max(0.0, min(SHOW_SEC, self._clock() - self._t0))

    def paintEvent(self, ev):
        from neotja.player.results import _skin_pm
        art = {"plates": _skin_pm("Dan_Select_Plate.png"), "seals": _skin_pm("Result_DanRank.png")}
        seals = [r.get("seal") for r in self._records]
        body = self._body_pm(self.index, art)
        if self._t0 is None:
            self._t0 = self._clock()
        t = self._moved()
        still = t >= SHOW_SEC
        if still and self._next_bake() is not None:
            self._ahead.start()
        look.own_all(self)
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if still:
            p.drawPixmap(0, 0, body)
        else:
            self._x = self._was + (self._to - self._was) * slide(t)
            for at in {math.floor(self._x), math.ceil(self._x)}:
                if at in self._strip:
                    dpr = self.devicePixelRatioF()
                    p.drawPixmap(QPointF(round((at - self._x) * self.width() * dpr) / dpr, 0),
                                 self._body_pm(self._strip[at], art))
        # 名札は動かさず、流れるお題の手前に置く。
        s = self._s()
        p.save()
        p.translate((self.width() - 1920 * s) / 2, -look.BAND_H * s)
        p.scale(s, s)
        dan_view.paint_nameplate(p, self._nameplate)
        p.restore()
        self._paint_tabs(p, 1 - (1 - min(1.0, t / TAB_SEC)) ** 3, seals, art)
        if self.recording is not None:
            s = self._s()
            p.setOpacity(1.0)
            p.setRenderHint(QPainter.TextAntialiasing)
            look.text_mid(p, self.width() / 2 + 830 * s, 40 * s,
                          "● 録画 %d%%" % (self.recording * 100), 26 * s, QColor("#ff6b5a"))
        p.end()
