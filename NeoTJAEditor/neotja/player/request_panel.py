"""配信リクエストの板。どの画面でも右から出る(F2)。

D・K で上から順に選び、F・J で決める。曲を決めると、その行の難易度の所が
「演奏・最後に回す・見送る・★(保存)・戻る」に替わる。形は選曲画面と同じ斜め。
見た目は利用者と決めた(2027-01-02)。
"""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from neotja.player import look
from neotja.player.difficulty import COURSE_COLOR, SLOT_NAMES

WHITE, NAME, DIM = QColor(245, 245, 246), QColor(212, 212, 213), QColor(150, 150, 151)
RED, BLUE = QColor(241, 72, 48), QColor(62, 176, 212)
PLAY = QColor(31, 111, 196)
GREEN, GOLD = QColor(110, 214, 150), QColor(240, 190, 60)
EDGE, BOX = QColor(138, 138, 139), QColor(36, 36, 37)
LINE = QColor(105, 105, 106)
#: 左の辺の傾き(選曲画面と同じ)と、上の端での場所。1920x1080 の数。
TILT, LEFT = look.SLANT * 2, 1014.6
#: 行の高さ(普段・選んだとき・コメントがあるときに足す分)と間。一覧の上の端と下の端。
LOW, HIGH, TALK, GAP = 79, 176, 46, 9
TOP, BOTTOM = 264, 968
#: 開け閉め(ミリ秒)。行の伸び縮みの速さ(大きいほど速い)。
SLIDE_MS, QUICK = 130, 20.0
ACTIONS = (("play", "演奏", 160), ("later", "最後に回す", 150), ("done", "見送る", 104),
           ("save", "", 0), ("", "戻る", 84))
AGAIN = (("play", "もう一度", 200), ("undo", "未演奏に戻す", 176),
         ("save", "", 0), ("", "戻る", 84))
BACK = (("restore", "受付順に戻す", 200), ("save", "", 0), ("", "戻る", 84))
#: ON/OFF のつまみが動く時間(ミリ秒)。
FLIP_MS = 130


def _x(y):
    return LEFT - y * TILT


class RequestPanel(QWidget):
    sound_requested = Signal(str)
    start_requested = Signal()
    stop_requested = Signal()
    copy_requested = Signal()
    #: ("auto" か "band", 入れたか)。
    option_changed = Signal(str, bool)
    #: (すること, 行)。play / later / done / undo / save / restore。
    row_action = Signal(str, object)
    #: 履歴の片付け。押した(数を聞く)・決めた。
    clean_asked = Signal()
    clean_requested = Signal()
    #: 開くところ(一覧を読み直す)。
    opening = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.state, self._wait0 = "off", 0.0
        self.options = {"auto": True, "band": True}
        #: つまみの場所(0 = OFF、1 = ON)。
        self._knob = {"auto": 1.0, "band": 1.0}
        self.history = False
        self._lists = ([], [])
        #: 片付けてよいか聞いているときの (曲の数, 容量)。
        self._asking = None
        #: 選んでいるもの。行なら番目の数、ボタンなら名前。
        self.at = "start"
        #: 選んだ行でのすることの番目。None なら行を選んでいるだけ。
        self.act = None
        #: 最後に回した・見送ったとき: 選ぶ場所はそのまま(次の曲になる)。
        self._stay = False
        #: 1回目に押した曲(2回押しで演奏へ進む)。
        self._clicked = None
        self._grow, self._scroll = {}, 0.0      # 行の伸び具合(受付の番号ごと)
        self._note, self._note_good, self._note_until = "", False, 0.0
        self._back_to, self._slide, self._goal, self._pm = None, 0.0, 0, None
        self._last = 0.0
        #: 字の入った絵の作り置き(1コマ 13ms → 2ms)。
        self._baked, self._baked_for = {}, None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)
        self._clock = QTimer(self)              # 準備中・受付中の時間と、知らせの片付け
        self._clock.setInterval(500)
        self._clock.timeout.connect(self._on_clock)
        self.hide()

    # --- 中身 ------------------------------------------------------------
    @property
    def rows(self):
        return [] if self._asking else self._lists[1 if self.history else 0]

    def set_rows(self, waiting, history):
        was = self.rows[self.at]["no"] if self._on_row() else None
        self._lists = (waiting, history)
        if was is not None:
            # 選んでいた曲を選んだまま。無くなっていれば、同じ場所の曲。
            new = None if self._stay else next(
                (i for i, r in enumerate(self.rows) if r["no"] == was), None)
            if new is None:
                self.act = None
                new = min(self.at, len(self.rows) - 1) if self.rows else self.order()[0]
            self.at = new
        self._go()

    def set_state(self, state, waited=0.0):
        self.state, self._wait0 = state, time.monotonic() - waited
        if self.at not in self.order():
            self.at = "stop" if self.at == "start" else self.buttons()[0]
        self.update()

    def set_options(self, auto, band):
        self.options = {"auto": auto, "band": band}
        if not self._timer.isActive():
            self._knob = {n: float(v) for n, v in self.options.items()}
        self.update()

    def tell(self, text, good=False):
        """板の下に出す短い知らせ。"""
        self._note, self._note_good = text, good
        self._note_until = time.monotonic() + 5.0
        self.update()

    def buttons(self):
        """一覧より上のボタン。"""
        if self.history:
            return ["clean"] if self._lists[1] and not self._asking else []
        on = {"off": ["start"], "wait": ["stop"], "open": ["copy", "stop"]}[self.state]
        return on + ["auto", "band"]

    def order(self):
        if self._asking:
            return ["keep", "erase"]
        return self.buttons() + list(range(len(self.rows))) + ["history", "close"]

    @staticmethod
    def _full(r):
        """選んだときの行の高さ。"""
        return HIGH + (TALK if r.get("comment") else 0)

    def ask_clean(self, n, size):
        """片付けてよいか聞く。"""
        if not n:
            self.tell("いま消せる曲はありません。")
            return
        self._asking, self.at = (n, size), "keep"
        self.update()

    def _on_row(self):
        return isinstance(self.at, int) and self.at < len(self.rows)

    def actions(self):
        if self.history:
            return BACK
        return AGAIN if self._on_row() and self.rows[self.at].get("ran") else ACTIONS

    # --- 出し入れ --------------------------------------------------------
    def is_open(self):
        return self.isVisible() and self._goal == 1

    def open_panel(self, sound=True):
        if self.is_open():
            return
        if sound:
            self.sound_requested.emit("don")
        if not self.isVisible():
            self._back_to = QApplication.focusWidget()
        self.history, self.act, self._asking = False, None, None
        self._scroll, self._grow = 0.0, {}
        self.setGeometry(self.parentWidget().rect())
        self._goal = 1
        self.show()
        self.raise_()
        self.opening.emit()
        # まだ演奏していない最初の曲から。
        self.at = (next((i for i, r in enumerate(self.rows) if not r.get("ran")), 0)
                   if self.rows else self.buttons()[0])
        self._settle()
        self._pm = None
        self.setFocus(Qt.OtherFocusReason)
        self._clock.start()
        self._go()

    def close_panel(self, sound=True):
        if not self.is_open():
            return
        if sound:
            self.sound_requested.emit("back")
        self._goal, self._pm = 0, None
        self._go()

    def drop(self):
        """すぐに片付ける(画面が替わるとき)。"""
        self._timer.stop()
        self._clock.stop()
        self._slide, self._goal, self._pm, self._back_to = 0.0, 0, None, None
        self.hide()

    def _closed(self):
        back = self._back_to
        self.drop()
        try:
            if back is not None and back.isVisible():
                back.setFocus(Qt.OtherFocusReason)
                return
        except RuntimeError:            # 開いているあいだに消えた部品
            pass
        self.parentWidget().setFocus(Qt.OtherFocusReason)

    # --- 動き ------------------------------------------------------------
    def _go(self):
        if self.isVisible() and not self._timer.isActive():
            self._last = time.perf_counter()
            self._timer.start(look.tick_ms(self))
        self.update()

    def _on_clock(self):
        if self._note and time.monotonic() > self._note_until:
            self._note = ""
            self.update()
        elif self.state != "off":
            self.update()

    def _targets(self):
        """行の伸び具合とずらしの行き先。"""
        grow = {r["no"]: 1.0 if i == self.at else 0.0 for i, r in enumerate(self.rows)}
        room = BOTTOM - self._top()
        total = len(self.rows) * (LOW + GAP) - GAP + (
            self._full(self.rows[self.at]) - LOW if self._on_row() else 0)
        scroll = self._scroll
        if self._on_row():
            y = self.at * (LOW + GAP)
            # 前後の曲も1つ見えるように。
            scroll = min(scroll, y - (LOW + GAP))
            scroll = max(scroll, y + self._full(self.rows[self.at]) + LOW + GAP - room)
        elif self.at in self.buttons():
            scroll = 0.0
        return grow, max(0.0, min(scroll, total - room))

    def _settle(self):
        self._grow, self._scroll = self._targets()

    def _on_tick(self):
        now = time.perf_counter()
        self.step(min(0.05, now - self._last))
        self._last = now

    def step(self, dt):
        if self._slide != self._goal:
            d = dt * 1000.0 / SLIDE_MS
            self._slide = (min(1.0, self._slide + d) if self._goal else
                           max(0.0, self._slide - d))
            if self._slide == self._goal:
                self._pm = None
                if not self._goal:
                    self._closed()
                    return
            self.update()
            return
        grow, scroll = self._targets()
        k, still = 1.0 - math.exp(-QUICK * dt), True
        new = {}
        for no, goal in grow.items():
            v = self._grow.get(no, goal)
            v += (goal - v) * k
            if abs(goal - v) < 0.004:
                v = goal
            still = still and v == goal
            new[no] = v
        self._grow = new
        self._scroll += (scroll - self._scroll) * k
        if abs(scroll - self._scroll) < 0.4:
            self._scroll = scroll
        for n, v in self.options.items():
            d = dt * 1000.0 / FLIP_MS
            self._knob[n] = min(1.0, self._knob[n] + d) if v else max(0.0, self._knob[n] - d)
            still = still and self._knob[n] == float(v)
        if still and self._scroll == scroll:
            self._timer.stop()
        self.update()

    # --- 操作 ------------------------------------------------------------
    def move_by(self, d):
        if self.act is not None:
            self.act = (self.act + d) % len(self.actions())
        else:
            order = self.order()
            i = order.index(self.at) if self.at in order else -1
            self.at = order[(i + d) % len(order)]
        self.sound_requested.emit("ka")
        self._go()

    def decide(self):
        at = self.at
        if self._on_row():
            if self.act is None:
                self.act = 0
                self.sound_requested.emit("don")
                self.update()
                return
            kind, row = self.actions()[self.act][0], self.rows[at]
            self.act = None
            self.sound_requested.emit("don" if kind else "back")
            self.update()
            if kind:
                self._stay = True
                self.row_action.emit(kind, row)
                self._stay = False
            return
        if at == "close":
            self.close_panel()
            return
        self.sound_requested.emit("don")
        if at == "history":
            self.history = not self.history
            self._settle()
            self._scroll = 0.0
        elif at == "clean":
            self.clean_asked.emit()
        elif at in ("keep", "erase"):
            self._asking, self.at = None, "history"
            if at == "erase":
                self.clean_requested.emit()
        elif at in self.options:
            self.options[at] = not self.options[at]
            self.option_changed.emit(at, self.options[at])
        else:
            {"start": self.start_requested, "stop": self.stop_requested,
             "copy": self.copy_requested}[at].emit()
        self._go()

    def _back(self):
        if self.act is not None:
            self.act = None
            self.sound_requested.emit("back")
            self.update()
        elif self._asking:
            self._asking, self.at = None, "clean"
            self.sound_requested.emit("back")
            self.update()
        else:
            self.close_panel()

    def keyPressEvent(self, ev):
        k = ev.key()
        ev.accept()
        if not self.is_open() or ev.modifiers() & ~Qt.KeypadModifier:
            return
        if k in (Qt.Key_D, Qt.Key_Up, Qt.Key_Left):
            self.move_by(-1)
        elif k in (Qt.Key_K, Qt.Key_Down, Qt.Key_Right):
            self.move_by(1)
        elif k in (Qt.Key_F, Qt.Key_J, Qt.Key_Return, Qt.Key_Enter):
            if not ev.isAutoRepeat():
                self.decide()
        elif k == Qt.Key_Space:         # 待っている曲は、そのまま難易度選択へ
            if not ev.isAutoRepeat() and not (self.act is None and self._play_now()):
                self.decide()
        elif k == Qt.Key_Escape:
            self._back()

    def _play_now(self):
        """選んでいる曲の「演奏」をすぐ決める。できなければ False。"""
        if not self._on_row() or self.actions()[0][0] != "play":
            return False
        self.act = 0
        self.decide()
        return True

    def mouseDoubleClickEvent(self, ev):
        """曲名の上の2回押し。1回目で行が動くので、場所からは選び直さない。"""
        ev.accept()
        no, self._clicked = self._clicked, None
        if (ev.button() == Qt.LeftButton and self.is_open() and no is not None
                and self._on_row() and self.rows[self.at]["no"] == no and self.act == 0):
            self._play_now()
        elif no is None:
            self.mousePressEvent(ev)

    def _hit(self, pos):
        """そこにあるもの。(選ぶもの, することの番目か None)。板の外は ("out", None)。"""
        k, ox = self._k()
        x, y = (pos.x() - ox) / k, pos.y() / k
        if x < _x(y) - 14:
            return "out", None
        for name, r in self._button_rects().items():
            if r.contains(x, y):
                return name, None
        if self._top() <= y < BOTTOM:
            for i, top, h in self._row_spans():
                if top <= y < top + h:
                    if i == self.at:    # 星は、いつでも押せる
                        for j, r in enumerate(self._action_rects(top, h)):
                            if r.contains(x, y) and (self.act is not None
                                                     or self.actions()[j][0] == "save"):
                                return i, j
                    return i, None
        return None, None

    def mouseMoveEvent(self, ev):
        on = self._hit(ev.position())[0] not in (None, "out")
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

    def mousePressEvent(self, ev):
        ev.accept()
        if ev.button() != Qt.LeftButton or not self.is_open():
            return
        at, j = self._hit(ev.position())
        self._clicked = (self.rows[at]["no"] if isinstance(at, int) and j is None else None)
        if at == "out":
            self.close_panel()
        elif at is not None:
            if j is not None:
                self.act = j
            elif at == self.at and self.act is not None:
                return
            else:
                self.at, self.act = at, None
            self.decide()

    def wheelEvent(self, ev):
        ev.accept()
        d = ev.angleDelta().y()
        if d and self.is_open():
            self.act = None
            self.move_by(-1 if d > 0 else 1)

    def resizeEvent(self, ev):
        self._pm = None
        super().resizeEvent(ev)

    def hideEvent(self, ev):
        self._clock.stop()
        super().hideEvent(ev)

    # --- 配置(1920x1080 の数) ------------------------------------------
    def _k(self):
        """(倍率, 右へのずらし)。板は窓の右の端にそろえる。"""
        k = max(0.3, min(self.width() / 1920.0, self.height() / 1080.0))
        return k, self.width() - 1920 * k

    def _high(self):
        return self.height() / self._k()[0]

    def _top(self):
        return 192 if self.history else TOP

    def _button_rects(self):
        if self._asking:
            return {"keep": QRectF(1010, 610, 410, 66), "erase": QRectF(1436, 610, 410, 66)}
        out = {}
        if "clean" in self.buttons():
            out["clean"] = QRectF(1040, 112, 840, 62)
        if not self.history:
            if self.state == "off":
                out["start"] = QRectF(1040, 112, 840, 62)
            elif self.state == "open":
                out["copy"] = QRectF(1040, 112, 410, 62)
                out["stop"] = QRectF(1466, 112, 414, 62)
            else:
                out["stop"] = QRectF(1040, 112, 840, 62)
            out["auto"] = QRectF(1030, 186, 370, 58)
            out["band"] = QRectF(1416, 186, 464, 58)
        out["history"] = QRectF(910, 1008, 470, 54)
        out["close"] = QRectF(1400, 1008, 480, 54)
        return out

    def _row_spans(self):
        """見えている行の (番目, 上の端, 高さ)。"""
        y = self._top() - self._scroll
        out = []
        for i, r in enumerate(self.rows):
            h = LOW + (self._full(r) - LOW) * self._grow.get(r["no"], 0.0)
            if y + h > self._top() and y < BOTTOM:
                out.append((i, y, h))
            y += h + GAP
        return out

    def _action_rects(self, top, h):
        acts = self.actions()
        x = 1882 - sum(w for _k, _t, w in acts) - 8 * (len(acts) - 2)
        out = []
        for kind, _t, w in acts:
            if kind == "save":          # 曲名の右の星
                out.append(self._star_rect(top, h))
                continue
            up = 14 if kind == "play" else 0        # 演奏だけ大きい
            out.append(QRectF(x, top + h - 68 - up, w, 50 + up))
            x += w + 8
        return out

    @staticmethod
    def _star_rect(top, h):
        """選んだ行の右の星。ボタンの並びより上の、真ん中。"""
        cy = top + (h - 78) / 2
        return QRectF(1802, cy - 38, 76, 76)

    @staticmethod
    def _star(p, cx, cy, r, ink, fill):
        """保存の星。fill は中の色(無ければ輪郭だけ)。"""
        p.setPen(QPen(ink, r * .17, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(fill or Qt.NoBrush)
        p.drawPolygon(QPolygonF([QPointF(cx + q * math.sin(i * math.pi / 5),
                                         cy + r * .06 - q * math.cos(i * math.pi / 5))
                                 for i, q in enumerate((r, r * .44) * 5)]))

    # --- 絵 --------------------------------------------------------------
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = 1.0 - (1.0 - self._slide) ** 3
        p.fillRect(self.rect(), QColor(0, 0, 0, int(120 * t)))
        if self._slide >= 1.0:
            self._draw(p)
        else:
            # 動いているあいだは1枚の絵を滑らせる。
            if self._pm is None:
                d = self.devicePixelRatioF()
                self._pm = QPixmap(self.size() * d)
                self._pm.setDevicePixelRatio(d)
                self._pm.fill(Qt.transparent)
                q = QPainter(self._pm)
                q.setRenderHint(QPainter.Antialiasing)
                self._draw(q)
                q.end()
            k, _ox = self._k()
            p.drawPixmap(QPointF((1.0 - t) * (1920 - _x(1080) + 20) * k, 0), self._pm)
        p.end()

    def _bake(self, p, key, x, y, w, h, draw):
        """(x, y, w, h) に描く draw(q) を絵にして貼る。2回目からは貼るだけ。

        q の (0, 0) が (x, y)。p は板の数(1920x1080)で描く状態で渡す。"""
        k, ox = self._k()
        d = self.devicePixelRatioF()
        if self._baked_for != (k, d):
            self._baked, self._baked_for = {}, (k, d)
        if key[0] == "frame" and key not in self._baked:    # 大きいので1枚だけ持つ
            self._baked = {n: v for n, v in self._baked.items() if n[0] != "frame"}
        pm = self._baked.get(key)
        if pm is None:
            if len(self._baked) > 120:
                self._baked = {}
            pm = QPixmap(math.ceil(w * k * d), math.ceil(h * k * d))
            pm.setDevicePixelRatio(d)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            q.scale(k, k)
            draw(q)
            q.end()
            self._baked[key] = pm
        p.save()
        p.resetTransform()              # 画素にそろえて、そのままの大きさで貼る
        p.drawPixmap(QPointF(round((ox + x * k) * d) / d, round(y * k * d) / d), pm)
        p.restore()

    def _draw(self, p):
        k, ox = self._k()
        p.save()
        p.translate(ox, 0)
        p.scale(k, k)
        high = self._high()
        note = self._note if time.monotonic() < self._note_until else ""
        at = None if isinstance(self.at, int) else self.at
        self._bake(p, ("frame", self.state, self.history, at, note, not self.rows,
                       self._asking, bool(self._lists[1])), 700, 0, 1220, high,
                   lambda q: (q.translate(-700, 0), self._draw_frame(q, high, note)))
        if not self.history:
            left = sum(not r.get("ran") for r in self.rows)
            self._bake(p, ("head", self.state, left, self._waited() if self.state != "off" else 0),
                       1350, 0, 540, 92, lambda q: self._draw_state(q, left))
            rects = self._button_rects()
            for name in self.options:
                if name in rects:
                    r, v = rects[name], round(self._knob[name] * 12) / 12.0
                    self._bake(p, ("switch", name, v, at == name), r.right() - 130, r.y(), 124,
                               r.height(), lambda q: self._draw_switch(q, v, at == name))
        p.setClipRect(QRectF(700, self._top(), 1220, BOTTOM - self._top()))
        for i, y, h in self._row_spans():
            g = self._grow.get(self.rows[i]["no"], 0.0)
            low, high = ((look.mix(look.BASE, look.CARD, 0.4), look.mix(look.CARD, look.SELECT, 0.72))
                         if self.rows[i].get("ran") else (look.CARD, look.SELECT))
            self._side(p, y, y + h, 16, look.mix(low, high, g))
            self._draw_row(p, self.rows[i], y, h, g, i == self.at)
        p.restore()

    @staticmethod
    def _side(p, y0, y1, x0, color):
        """左の辺が斜めの面。"""
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPolygon(QPolygonF([QPointF(_x(y0) + x0, y0), QPointF(1930, y0),
                                 QPointF(1930, y1), QPointF(_x(y1) + x0, y1)]))

    def _waited(self):
        return max(0, int(time.monotonic() - self._wait0))

    def _draw_frame(self, p, high, note):
        """一覧のほか全部。"""
        self._side(p, 0, high, 0, look.BASE)
        self._side(p, 0, 92, 0, look.BAND)
        p.setBrush(EDGE)
        p.drawPolygon(QPolygonF([QPointF(_x(0) - 14, 0), QPointF(_x(0) + 2, 0),
                                 QPointF(_x(high) + 2, high), QPointF(_x(high) - 14, high)]))
        look.text_at(p, 1065, 48, "履歴" if self.history else "配信リクエスト", 40, WHITE)
        if self._asking:
            n, size = self._asking
            mb = size / 1024.0 ** 2
            for y, text in ((430, "演奏した曲と見送った曲を削除しますか？"),
                            (490, "%d曲　%s" % (n, "%.1f GB" % (mb / 1024) if mb >= 1000
                                                else "%.1f MB" % max(0.1, mb))),
                            (545, "譜面と音源を消します。元には戻せません。")):
                look.text_mid(p, 1428, y, text, 34 if y < 500 else 27, WHITE if y < 500 else DIM,
                              900)
        elif not self.rows:
            look.text_mid(p, 1405, 560, "履歴はありません" if self.history
                          else "届いた曲はありません", 34, DIM)
        names = {"clean": "履歴を削除", "keep": "やめる", "erase": "削除する", "start": "受付を開始", "stop": "受付を停止", "copy": "受付リンクをコピー",
                 "auto": "自動で次の曲へ", "band": "演奏ゲームの帯の表示",
                 "history": "受付順" if self.history else "履歴", "close": "閉じる"}
        for name, r in self._button_rects().items():
            on = name == self.at
            p.setPen(QPen(LINE, 2))
            p.setBrush(look.SELECT if on else BOX)
            p.drawRect(r)
            ink = look.TEXT_ON if on else WHITE
            if name in self.options:    # つまみは _draw_switch
                look.text_at(p, r.left() + 24, r.center().y(), names[name], 30, ink)
            else:
                look.text_mid(p, r.center().x(), r.center().y(), names[name], 30, ink)
        if note:
            look.text_mid(p, 1400, 988, note, 23, GREEN if self._note_good else GOLD, 920)

    @staticmethod
    def _draw_switch(p, v, lit):
        """ON/OFF のつまみ(設定の板と同じ形)。v は 0〜1、lit は選んでいるか。"""
        r = QRectF(4, 11, 104, 36)
        off = QColor(120, 120, 121) if lit else QColor(58, 58, 59)
        p.setPen(QPen(look.mix(QColor(150, 150, 151), BLUE, v), 2))
        p.setBrush(look.mix(off, QColor(31, 111, 196), v))
        p.drawRoundedRect(r, 18, 18)
        d = r.height() - 8
        p.setPen(Qt.NoPen)
        p.setBrush(WHITE)
        p.drawEllipse(QRectF(r.left() + 4 + (r.width() - 8 - d) * v, r.top() + 4, d, d))
        if v > 0.5:
            look.text_mid(p, r.left() + 38, r.center().y(), "ON", 21, WHITE)
        else:
            look.text_mid(p, r.right() - 36, r.center().y(), "OFF", 21, WHITE)

    def _draw_state(self, p, left):
        """受付の様子と時間、待っている曲の数(右の端が 530)。"""
        w = look.text_at(p, 530, 48, "待ち %d" % left, 36, WHITE, right=True)
        m, s = divmod(self._waited(), 60)
        t = "%d:%02d:%02d" % (m // 60, m % 60, s) if m >= 60 else "%d:%02d" % (m, s)
        text, ink = {"off": ("受付停止中", DIM), "open": ("受付中 " + t, WHITE),
                     "wait": ("準備中 " + t, GOLD)}[self.state]
        x = 530 - w - 36
        w = look.text_at(p, x, 48, text, 36, ink, right=True)
        if self.state != "off":
            p.setPen(Qt.NoPen)
            if self.state == "open":    # 録画中のように、赤い丸が1秒ごとに光る
                ink = look.mix(look.BAND, RED, 0.35 if s % 2 else 1.0)
            p.setBrush(ink)
            p.drawEllipse(QPointF(x - w - 24, 48), 12, 12)

    @staticmethod
    def _check(p, cx, cy, r, ink):
        """演奏済みの印。"""
        p.setPen(QPen(ink, r * 0.34, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(cx - r * 0.75, cy + r * 0.05),
                                  QPointF(cx - r * 0.2, cy + r * 0.58),
                                  QPointF(cx + r * 0.8, cy - r * 0.55)]))

    @staticmethod
    def _who(p, x, cy, name, px, ink, room):
        """人のマークと、送った人の名前。右の端を返す。"""
        r = px * 0.5
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(x + r, cy - r * 0.48), r * 0.5, r * 0.5)
        p.drawChord(QRectF(x + r * 0.1, cy + r * 0.2, r * 1.8, r * 1.6), 0, 180 * 16)
        x += r * 2 + px * 0.3
        # 長い名前は、まず字を縮める。
        size = look.fit_text(name, look.ui_font, px, room, px * 1.25, keep=0.0, floor=px * 0.6)[0]
        return x + look.text_at(p, x, cy, name, size, ink, room)

    def _draw_row(self, p, r, y, h, g, on):
        x, no = _x(y + h) + 56, str(r.get("ticket") or r["no"])
        talk, full = r.get("comment") or "", self._full(r)
        ran, saved = bool(r.get("ran")), bool(r.get("saved"))
        key = (r["no"], r["title"], r["sender"], no, talk, ran, saved)
        if g < 0.5:                     # 普段の行
            p.setOpacity(1.0 - 2.0 * g)

            def small(q):
                if ran:                 # 演奏済み: 薄くして、右の端に印
                    self._check(q, right - 24, LOW / 2, 17, GREEN)
                    q.setOpacity(0.45)
                look.text_mid(q, 50, LOW / 2, no, 46, BLUE, 100)
                room = (min(690, right - 190) if ran else 740) - (40 if saved else 0)
                end = self._title(q, 130, 30, r["title"], 36, WHITE, room)
                if saved:
                    self._star(q, end + 24, 30, 13, GOLD, GOLD)
                end = self._who(q, 132, 61, r["sender"], 23, NAME, 300)
                if talk:
                    look.text_at(q, end + 22, 61, talk, 21, DIM, (min(800, right - 60) if ran else 850) - end)
            right = int(1880 - _x(y + LOW) - 56)
            if ran:                     # 印の場所は高さで変わる
                key += (right,)
            self._bake(p, ("low",) + key, x, y + (h - LOW) / 2, 900, LOW, small)
        elif g > 0.5:                   # 選んだ行
            p.setOpacity(2.0 * g - 1.0)
            p.fillRect(QRectF(1912, y, 8, h), RED)
            act = self.act if on else None

            room = 130 if len(r["courses"]) > 3 else 260
            if act is not None:         # 名前は、することの手前まで
                room = int(self._action_rects(0, HIGH)[0].left() - x - 190)

            def big(q):
                if ran:
                    q.setOpacity(0.72)
                look.text_mid(q, 50, full / 2, no, 104, RED, 116)
                self._title(q, 130, 50, r["title"], 54, look.TEXT_ON, 590 if ran else 650)
                if talk:
                    size, lines = look.fit_text(talk, look.ui_font, 28, 590 if ran else 650, 62, keep=0.8)
                    look.draw_lines(q, 132, 117 - len(lines) * size * look.LINE / 2, lines, size,
                                    look.ui_font, QColor(70, 70, 71))
                self._who(q, 132, full - 43, r["sender"], 32, look.TEXT_ON, room)

            def side(q):                # 右の端(1880)が絵の 1000
                if act is None:
                    self._draw_courses(q, r["courses"])
                else:
                    self._draw_actions(q)
            top = y + (h - full) / 2
            self._bake(p, ("high", room) + key, x, top, 850, full, big)
            self._bake(p, ("side", act, ran, self.history, tuple(r["courses"])), 880, top + full - HIGH,
                       1030, HIGH, side)
            b, have = self._star_rect(top, full), bool(r.get("saved"))
            lit = act is not None and self.actions()[act][0] == "save"
            self._star(p, b.center().x(), b.center().y(), 36 if lit else 31,
                       RED if lit else QColor(214, 150, 0) if have else QColor(90, 90, 91),
                       QColor(246, 190, 40) if have else None)
            if ran:
                self._check(p, 1766, b.center().y(), 24, QColor(22, 120, 66))
        p.setOpacity(1.0)

    @staticmethod
    def _title(p, x, cy, text, px, ink, room):
        """曲名は省略しない。長ければ字を縮める。右の端を返す。"""
        size, lines = look.fit_text(text, look.song_font, px, room, px * 1.25, keep=0.0,
                                    floor=6.0)
        look.draw_lines(p, x, cy - size * look.LINE / 2, lines[:1], size, look.song_font, ink)
        return x + QFontMetricsF(look.song_font(size)).horizontalAdvance(lines[0])

    @staticmethod
    def _draw_courses(p, courses):
        """難易度と★(右の端が 1000)。"""
        show = [(c, lv) for c, lv in courses if c in COURSE_COLOR][::-1]
        if not show:
            return
        w = min(198.0, 560.0 / len(show) - 10)
        x = 1000 - len(show) * (w + 10) + 10
        for i, (c, lv) in enumerate(show):
            b = QRectF(x + i * (w + 10), HIGH - 67, w, 48)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COURSE_COLOR[c]))
            p.drawRoundedRect(b, 24, 24)
            look.text_mid(p, b.center().x(), b.center().y(), SLOT_NAMES[c] + (
                "　★%d" % lv if lv is not None else ""), 25, WHITE, w - 26)

    def _draw_actions(self, p):
        rects = [r.translated(-880, 0) for r in self._action_rects(0, HIGH)]
        for j, ((kind, text, _w), b) in enumerate(zip(self.actions(), rects)):
            on = j == self.act
            if kind == "save":          # 星は曲名の右(_draw_row)
                continue
            play = kind == "play"
            p.setPen(Qt.NoPen if on or play else QPen(QColor(110, 110, 111), 2))
            p.setBrush(RED if on else PLAY if play else Qt.NoBrush)
            p.drawRect(b)
            cx, cy = b.center().x(), b.center().y()
            if play:
                w = QFontMetricsF(look.ui_font(34)).horizontalAdvance(text)
                x = cx - (w + 36) / 2
                p.setPen(Qt.NoPen)
                p.setBrush(WHITE)
                p.drawPolygon(QPolygonF([QPointF(x, cy - 14), QPointF(x + 24, cy),
                                         QPointF(x, cy + 14)]))
                look.text_at(p, x + 36, cy, text, 34, WHITE)
                continue
            look.text_mid(p, b.center().x(), b.center().y(), text, 26,
                          WHITE if on else look.TEXT_ON, b.width() - 12)
