"""合作のチャット欄。待合室とルームの窓の両方で同じものを使う。"""

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QPushButton, QSizePolicy,
                               QTextEdit, QVBoxLayout, QWidget)

from neotja.collab import CHAT_MAX
from neotja.theme import COLORS


class ChatPanel(QWidget):
    #: 送る本文
    sent = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.log = QTextEdit()
        self.log.setObjectName("chatLog")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(60)
        v.addWidget(self.log, 1)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.edit = QLineEdit()
        self.edit.setObjectName("chatEdit")
        self.edit.setMaxLength(CHAT_MAX)
        self.edit.returnPressed.connect(self._send)
        row.addWidget(self.edit, 1)
        self.btn_send = QPushButton("送信")
        self.btn_send.clicked.connect(self._send)
        row.addWidget(self.btn_send)
        v.addLayout(row)

    def _send(self):
        text = self.edit.text().strip()
        if text:
            self.edit.clear()
            self.sent.emit(text)

    def add(self, name, color, text):
        """1通足す。本文は文字としてだけ入れる(相手の書いたものなので、
        HTML として読ませない)。"""
        c = QTextCursor(self.log.document())
        c.movePosition(QTextCursor.End)
        if not self.log.document().isEmpty():
            c.insertBlock()
        f = QTextCharFormat()
        f.setForeground(QColor(color))
        f.setFontWeight(700)
        c.insertText(str(name) + "  ", f)
        f = QTextCharFormat()
        f.setForeground(QColor(COLORS["fg"]))
        c.insertText(str(text), f)
        bar = self.log.verticalScrollBar()
        bar.setValue(bar.maximum())


class ChatTicker(QWidget):
    """ツールバーのすき間に、いちばん新しいチャットを1行だけ出す。

    右の「ルーム」ボタンに寄せて描き、入りきらなければ末尾を省く。
    押すとルームの窓を開く(clicked)。"""

    clicked = Signal()
    PAD = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._name = self._color = self._text = ""

    def show_chat(self, name, color, text):
        self._name, self._color, self._text = str(name), color, str(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("")
        self.update()

    def clear(self):
        self._name = self._color = self._text = ""
        self.unsetCursor()
        self.update()

    def text(self):
        return ("%s %s" % (self._name, self._text)).strip()

    def mousePressEvent(self, ev):
        if self._text and ev.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, ev):
        if not self._text:
            return
        bold = QFont(self.font())
        bold.setBold(True)
        fb, f = QFontMetrics(bold), QFontMetrics(self.font())
        name = self._name + "  "
        nw = fb.horizontalAdvance(name)
        room = self.width() - 2 * self.PAD - nw
        if room < 40:
            return
        text = f.elidedText(self._text, Qt.ElideRight, room)
        x = self.width() - self.PAD - nw - f.horizontalAdvance(text)
        p = QPainter(self)
        p.setFont(bold)
        p.setPen(QColor(self._color))
        p.drawText(QRect(x, 0, nw, self.height()), Qt.AlignVCenter, name)
        p.setFont(self.font())
        p.setPen(QColor(COLORS["fg"]))
        p.drawText(QRect(x + nw, 0, room + 4, self.height()), Qt.AlignVCenter, text)
        p.end()
