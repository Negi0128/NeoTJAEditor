"""合作のチャット欄。待合室とルームの窓の両方で同じものを使う。"""

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QPushButton, QTextEdit,
                               QVBoxLayout, QWidget)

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
