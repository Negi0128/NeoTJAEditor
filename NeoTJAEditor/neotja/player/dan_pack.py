"""段位パックの名前を決める小さな窓。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from neotja.player.pad_nav import DialogPad, PadNav, sound_of
from neotja.player.playlist_view import DIALOG_QSS, PadLineEdit, ui_css_family


class PackDialog(QDialog):
    """太鼓のキーでも使える(文字の欄は、選んで決めてから書き始める)。"""

    def __init__(self, title, new=True, by_pad=False, parent=None):
        super().__init__(parent)
        self.setObjectName("PlaylistDialog")
        self.setWindowTitle("段位パックを作成" if new else "段位パックの名前")
        self.setModal(True)
        self.setStyleSheet(DIALOG_QSS.replace("%UIFAM%", ui_css_family()))
        self.resize(520, 210)
        v = QVBoxLayout(self)
        v.setContentsMargins(26, 22, 26, 20)
        v.setSpacing(6)
        head = QLabel(self.windowTitle())
        head.setObjectName("plHead")
        v.addWidget(head)
        v.addSpacing(12)
        self.ed_title = PadLineEdit(title)
        self.ed_title.setMinimumHeight(34)
        self.ed_title.setMaxLength(60)
        v.addWidget(self.ed_title)
        v.addStretch(1)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        self.btn_ok = QPushButton("作成" if new else "保存")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        self.btn_cancel = QPushButton("キャンセル")
        self.btn_cancel.clicked.connect(self.reject)
        for b in (self.btn_ok, self.btn_cancel):
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b)
        v.addLayout(row)
        self.ed_title.textChanged.connect(
            lambda t: self.btn_ok.setEnabled(bool(t.strip())))
        self._pad_used = by_pad
        self.pad = DialogPad(self)
        self.pad.nav = PadNav(lambda: [self.ed_title, self.btn_ok, self.btn_cancel],
                              lambda k: sound_of(self.parentWidget())(k),
                              first=lambda: self.btn_ok)
        self.pad.nav.moved = self.pad_moved
        self.ed_title.pad_owner = self
        if by_pad:
            self.btn_ok.setFocus()
        else:
            self.ed_title.setFocus()
            self.ed_title.selectAll()

    def pad_moved(self, w):
        self._pad_used = True
        if hasattr(w, "set_typing"):
            w.set_typing(False)

    def keyPressEvent(self, ev):
        cur = self.focusWidget()
        if self.pad.key(ev):
            ev.accept()
            return
        if ev.key() == Qt.Key_Escape and getattr(cur, "typing", False) and self._pad_used:
            cur.set_typing(False)
            ev.accept()
            return
        super().keyPressEvent(ev)

    def name(self):
        return self.ed_title.text().strip()
