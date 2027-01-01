"""画面の真ん中に出す選択の板(演奏オプション・並び替え)。

D・K で行を移り、F・J で決める。選んでいる行は青、値は白(利用者の指定
2027-01-01)。値が多い行は、決めると ◀ ▶ が出て D・K で変わる。
"""

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from neotja.player import look

BLUE = QColor(0x1f, 0x6f, 0xc4)
WHITE = QColor(245, 245, 246)
#: 板の幅・見出し・行の高さと間(1920x1080 の数)。
WIDTH, HEAD, ROW, GAP, FOOT = 860, 104, 84, 10, 16


class Item:
    """1行。values があれば値を選ぶ行、無ければ押すだけの行。"""

    def __init__(self, key, text, values=(), index=0, picked=False, back=False):
        self.key, self.text, self.values = key, text, tuple(values)
        self.index, self.picked, self.back = index, picked, back

    def many(self):
        return len(self.values) > 3


class OptionPanel(QWidget):
    #: 値が変わった (キー, 値) / 押すだけの行を決めた (キー) / 閉じる。
    changed = Signal(str, object)
    picked = Signal(str)
    closed = Signal()
    sound_requested = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.title, self.items, self.at, self.editing = "", [], 0, False
        self._focus_back = None
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, obj, ev):
        if obj is self.parent() and ev.type() == QEvent.Resize and self.isVisible():
            self.setGeometry(self.parent().rect())
        return False

    # --- 出し入れ --------------------------------------------------------
    def open(self, title, items, at=0):
        self.title = title
        self.items = list(items) + [Item("", "戻る", back=True)]
        self.at, self.editing = at, False
        self.setGeometry(self.parent().rect())
        self._focus_back = self.parent().focusWidget()
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)

    def close_panel(self):
        """閉じる(音は鳴らさない)。"""
        if not self.isVisible():
            return
        back, self._focus_back = self._focus_back, None
        (back if back is not None and back.isVisible() else self.parent()).setFocus(
            Qt.OtherFocusReason)
        self.hide()
        self.closed.emit()

    def go_back(self):
        self.sound_requested.emit("back")
        self.close_panel()

    # --- 操作 ------------------------------------------------------------
    def move_by(self, d):
        if self.editing:
            self.step(d)
            return
        self.at = (self.at + d) % len(self.items)
        self.sound_requested.emit("ka")
        self.update()

    def step(self, d):
        """いまの行の値を隣へ。端では止まる。"""
        it = self.items[self.at]
        i = max(0, min(len(it.values) - 1, it.index + d))
        if it.values and i != it.index:
            it.index = i
            self.sound_requested.emit("ka")
            self.changed.emit(it.key, it.values[i][0])
            self.update()

    def decide(self):
        it = self.items[self.at]
        if it.back:
            self.go_back()
        elif it.many():
            self.editing = not self.editing
            self.sound_requested.emit("don")
        elif it.values:
            it.index = (it.index + 1) % len(it.values)
            self.sound_requested.emit("don")
            self.changed.emit(it.key, it.values[it.index][0])
        else:
            self.picked.emit(it.key)        # 音は受ける側
        self.update()

    def set_value(self, key, value):
        """外で変わった値を写す(合図は出さない)。"""
        for it in self.items:
            if it.key == key:
                it.index = next((i for i, v in enumerate(it.values) if v[0] == value), it.index)
        self.update()

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_D, Qt.Key_K, Qt.Key_Up, Qt.Key_Down) and not ev.modifiers():
            if k in (Qt.Key_Up, Qt.Key_Down):
                self.editing = False
            self.move_by(1 if k in (Qt.Key_K, Qt.Key_Down) else -1)
        elif k in (Qt.Key_Left, Qt.Key_Right):
            self.step(1 if k == Qt.Key_Right else -1)
        elif k in (Qt.Key_F, Qt.Key_J, Qt.Key_Return, Qt.Key_Enter) and not ev.modifiers():
            if not ev.isAutoRepeat():
                self.decide()
        elif k == Qt.Key_Escape:
            self.go_back()
        else:
            ev.ignore()

    def _row_at(self, pos):
        return next((i for i in range(len(self.items)) if self.row_rect(i).contains(pos)), None)

    def mouseMoveEvent(self, ev):
        self.setCursor(Qt.ArrowCursor if self._row_at(ev.position()) is None
                       else Qt.PointingHandCursor)

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return
        i = self._row_at(ev.position())
        if i is None:
            if not self.box().contains(ev.position()):
                self.go_back()
            return
        if i != self.at:
            self.at, self.editing = i, False
        it = self.items[i]
        if it.many():
            b = self.value_rect(i)
            self.editing = True
            if b.contains(ev.position()):
                self.step(-1 if ev.position().x() < b.center().x() else 1)
            self.update()
        else:
            self.decide()

    def wheelEvent(self, ev):
        i = self._row_at(ev.position())
        if i is not None and self.items[i].many() and ev.angleDelta().y():
            self.at = i
            self.step(1 if ev.angleDelta().y() > 0 else -1)
        ev.accept()

    # --- 配置と絵 --------------------------------------------------------
    def _k(self):
        return max(0.3, min(self.width() / 1920.0, self.height() / (1080.0 - look.BAND_H)))

    def box(self):
        k = self._k()
        h = (HEAD + len(self.items) * (ROW + GAP) + FOOT) * k
        return QRectF((self.width() - WIDTH * k) / 2, (self.height() - h) / 2, WIDTH * k, h)

    def row_rect(self, i):
        k, b = self._k(), self.box()
        return QRectF(b.left() + 20 * k, b.top() + (HEAD + i * (ROW + GAP)) * k,
                      b.width() - 40 * k, ROW * k)

    def value_rect(self, i):
        k, r = self._k(), self.row_rect(i)
        return QRectF(r.right() - 340 * k, r.top() + 12 * k, 320 * k, r.height() - 24 * k)

    def paintEvent(self, ev):
        k = self._k()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(10, 10, 11, 160))
        b = self.box()
        p.fillRect(b, QColor(30, 30, 31))
        p.setPen(QPen(look.BAND_LINE, max(1.0, 2 * k)))
        p.setBrush(Qt.NoBrush)
        p.drawRect(b)
        look.text_at(p, b.left() + 44 * k, b.top() + 54 * k, self.title, 42 * k, WHITE)
        for i, it in enumerate(self.items):
            r, on = self.row_rect(i), i == self.at
            p.fillRect(r, BLUE if on else look.CARD)
            ink, cy = WHITE if on else look.TEXT, r.center().y()
            x = r.left() + 30 * k
            if it.back:
                p.setPen(QPen(ink, 6 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(QPolygonF([QPointF(x + 17 * k, cy - 15 * k), QPointF(x + 2 * k, cy),
                                          QPointF(x + 17 * k, cy + 15 * k)]))
                x += 40 * k
            look.text_at(p, x, cy, it.text, 38 * k, ink)
            if it.picked:
                p.setPen(QPen(WHITE, 7 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                a = r.right() - 66 * k
                p.drawPolyline(QPolygonF([QPointF(a, cy), QPointF(a + 13 * k, cy + 13 * k),
                                          QPointF(a + 36 * k, cy - 14 * k)]))
            if it.values:
                v = self.value_rect(i)
                p.fillRect(v, WHITE)
                look.text_mid(p, v.center().x(), cy, it.values[it.index][1], 36 * k, look.TEXT_ON)
                if it.many() and on:
                    p.setPen(Qt.NoPen)
                    for d, ok in ((-1, it.index > 0), (1, it.index < len(it.values) - 1)):
                        p.setBrush(QColor(190, 190, 191) if not ok or not self.editing else BLUE)
                        q = 16 * k
                        c = v.left() + 32 * k if d < 0 else v.right() - 32 * k
                        p.drawPolygon(QPolygonF([QPointF(c + d * q, cy), QPointF(c - d * q * .7, cy - q),
                                                 QPointF(c - d * q * .7, cy + q)]))
        p.end()
