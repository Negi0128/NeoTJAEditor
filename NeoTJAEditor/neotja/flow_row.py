"""幅が足りなければ次の段へ折り返す、ボタンの並び。"""

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QSizePolicy, QWidget


class FlowRow(QWidget):
    """addWidget した順に左から並べ、入りきらない分は下の段へ回す。

    QToolBar は入りきらないボタンを右端の細い「続き」に隠すので、狭いと
    何があるのか分からない。ここでは隠さず、自分の高さを段の数に合わせる。"""

    def __init__(self, parent=None, margin=5, gap=5):
        super().__init__(parent)
        self._items = []
        self._margin = margin
        self._gap = gap
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def addWidget(self, w):
        w.setParent(self)
        w.show()
        self._items.append(w)
        self._place()

    def _place(self):
        m, g = self._margin, self._gap
        x = y = m
        line_h = 0
        right = max(self.width(), 1) - m
        for w in self._items:
            s = w.sizeHint()
            if x > m and x + s.width() > right:
                x = m
                y += line_h + g
                line_h = 0
            w.setGeometry(x, y, min(s.width(), max(1, right - x)), s.height())
            x += s.width() + g
            line_h = max(line_h, s.height())
        h = y + line_h + m
        if self.minimumHeight() != h or self.maximumHeight() != h:
            self.setFixedHeight(h)

    def sizeHint(self):
        return QSize(200, self.minimumHeight())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def showEvent(self, event):
        super().showEvent(event)
        self._place()           # スタイルが当たり切ってからの大きさで並べ直す

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (event.Type.StyleChange, event.Type.FontChange):
            self._place()
