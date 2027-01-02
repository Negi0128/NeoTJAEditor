"""配信リクエストの受付中、画面の上にずっと出しておく札と、届いた知らせ。

札は「● F2 配信リクエスト 待ちの数」。押しても板が開く。上の帯がある画面では
帯の中(ロゴの右)、無い画面では右上の角に置く。知らせは、どの画面でも右上。
"""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetricsF, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from neotja.player import look
from neotja.player.request_panel import BLUE, BOX, GOLD, LINE, RED, WHITE, RequestPanel

#: 札の幅・高さ、知らせのいちばん広い幅・高さ。上の帯での左の端。1920x1080 の数。
W, H, NOTE_W, NOTE_H, LEFT = 456, 58, 760, 92, 470
#: 知らせの字の左の端(その左にマーク)。
TEXT_X = 104
#: 知らせを出しておく長さと、出るときの動き(ミリ秒)。
NOTE_MS, SLIDE_MS = 4500, 130


def _slant(p, w, h, fill, line=None):
    d = look.SLANT * h
    p.setPen(QPen(line, 2) if line is not None else Qt.NoPen)
    p.setBrush(fill)
    p.drawPolygon(QPolygonF([QPointF(1 + d, 1), QPointF(w - 1, 1), QPointF(w - 1 - d, h - 1),
                             QPointF(1, h - 1)]))


class RequestBadge(QWidget):
    clicked = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.state, self.count, self._lit = "off", 0, True
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._blink)
        self.note = ArrivalNote(parent)
        self.hide()

    def place(self, bar):
        """bar は、上の帯がある画面か。"""
        p = self.parentWidget()
        s = max(0.3, min(p.width() / 1920.0, p.height() / 1080.0))
        w, h = round(W * s), round(H * s)
        x = round(LEFT * s) if bar else p.width() - round(28 * s) - w
        self.setGeometry(x, round((92 - H) / 2 * s), w, h)
        self.note.place(round(100 * s), s)

    def show_state(self, state, count, bar):
        if (state, count) != (self.state, self.count):
            self.state, self.count = state, count
            self.update()
        self.place(bar)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.note.raise_()
        self._timer.start()

    def drop(self):
        self._timer.stop()
        self.note.drop()
        self.hide()

    def _blink(self):
        self._lit = not self._lit
        self.update()

    def mousePressEvent(self, ev):
        ev.accept()
        if ev.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width() / W, self.height() / H)
        _slant(p, W, H, BOX, LINE)
        ink = RED if self.state == "open" else GOLD
        p.setPen(Qt.NoPen)
        p.setBrush(ink if self._lit else look.mix(BOX, ink, 0.35))
        p.drawEllipse(QPointF(40, H / 2), 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(look.SELECT)
        p.drawRoundedRect(QRectF(66, 12, 56, H - 24), 5, 5)
        look.text_mid(p, 94, H / 2, "F2", 25, look.TEXT_ON)
        x = 138 + look.text_at(p, 138, H / 2, "配信リクエスト", 29, WHITE)
        look.text_mid(p, (x + W - 12) / 2, H / 2, str(self.count), 32, BLUE, W - 30 - x)
        p.end()


class ArrivalNote(QWidget):
    """曲名と「〇〇 からリクエスト」。数秒で消える。キーもマウスも取らない。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.title = self.sender_name = ""
        self._wide, self._scale = W, 1.0
        self._y, self._t = 0, 0.0
        self._off = QTimer(self)
        self._off.setSingleShot(True)
        self._off.timeout.connect(self._leave)
        self._move = QTimer(self)
        self._move.setInterval(8)
        self._move.timeout.connect(self._step)
        self._goal = 0
        self.hide()

    def place(self, y, s):
        """右の端にそろえる。幅は中身に合わせる。"""
        self._y, self._scale = y, s
        w = round(self._wide * s)
        self.setGeometry(self.parentWidget().width() - round(28 * s) - w, y, w,
                         round(NOTE_H * s))
        self._step(0)

    def tell(self, title, sender):
        self.title, self.sender_name = title, sender
        need = max(QFontMetricsF(look.song_font(34)).horizontalAdvance(title),
                   QFontMetricsF(look.ui_font(24)).horizontalAdvance(sender + "からリクエスト") + 46)
        self._wide = min(NOTE_W, max(W, need + TEXT_X + 36))
        self.place(self._y, self._scale)
        self._goal = 1
        if not self.isVisible():
            self._t = 0.0
            self.show()
        self.raise_()
        self._off.start(NOTE_MS)
        self._move.start()
        self.update()

    def _leave(self):
        self._goal = 0
        self._move.start()

    def drop(self):
        self._off.stop()
        self._move.stop()
        self._t = 0.0
        self.hide()

    def _step(self, ms=None):
        d = (self._move.interval() if ms is None else ms) / SLIDE_MS
        self._t = min(1.0, self._t + d) if self._goal else max(0.0, self._t - d)
        up = (1.0 - self._t) ** 3
        self.move(self.x(), round(self._y - up * self.height() * 0.4))
        self.update()
        if self._t == self._goal:
            self._move.stop()
            if not self._goal:
                self.hide()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self._t)
        p.scale(self.width() / self._wide, self.height() / NOTE_H)
        _slant(p, self._wide, NOTE_H, RED)
        look.draw_icon(p, "requests", 58, NOTE_H / 2 - 1, 27, WHITE)
        RequestPanel._title(p, TEXT_X, 32, self.title, 34, WHITE, self._wide - TEXT_X - 34)
        x = RequestPanel._who(p, TEXT_X - 2, 69, self.sender_name, 24, WHITE, 420)
        look.text_at(p, x + 14, 69, "からリクエスト", 24, WHITE)
        p.end()
