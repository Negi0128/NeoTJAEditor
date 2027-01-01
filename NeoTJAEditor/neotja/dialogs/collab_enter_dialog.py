"""ルームを作る/入るときに名前(と合言葉)を入れてもらう画面。

名前は**相手の画面に出る**(カーソルの名札・編集モードの持ち主・入退室の
知らせ)。利用者の指定 2026-10-16「ルーム作成、入室の際は自分の名前を
入力したい」。前に入れた名前を覚えておき、次からは初期値にする。
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout)

from neotja.collab import invite_link, invites_in

#: 名前の長さ。相手の画面の名札に出るので、長すぎると譜面が隠れる。
#:
#: **数え方を字の幅で決める**(利用者の指定 2026-10-16「名前は五文字まで、
#: アルファベットは8文字まで」)。半角1つを 1.0、全角1つを 1.6 と数えて
#: 上限 8.0 にすると、ひらがな・漢字なら5文字、英数字なら8文字でちょうど
#: 止まる。混ざった名前(「ねぎ3」など)も見た目の幅でそろう。
NAME_WIDTH_MAX = 8.0
HALF_W, FULL_W = 1.0, 1.6


def clip_name(s):
    """上限の幅に収まるところまでで切る。"""
    out, w = [], 0.0
    for c in str(s or ''):
        w += HALF_W if ord(c) < 128 else FULL_W
        if w > NAME_WIDTH_MAX + 1e-9:
            break
        out.append(c)
    return ''.join(out)


class CollabEnterDialog(QDialog):
    """mode は "create"(ルームを作る) か "join"(入室)。"""

    def __init__(self, mode, default_name="", parent=None, code=""):
        super().__init__(parent)
        self._mode = "join" if mode == "join" else "create"
        self.setWindowTitle("ルームを作成" if self._mode == "create"
                            else "ルームに入室")
        lay = QVBoxLayout(self)
        # 14.0.0 から正式(利用者の指定 2026-10-25)。驚かせる文言は外し、
        # 「どこを触るか」だけ最初に伝える。
        warn = QLabel(
            "譜面はアプリの隣の「合作」フォルダに写して扱うので、"
            "元のファイルは触りません。")
        warn.setWordWrap(True)
        warn.setStyleSheet("color:#8a94a6;")
        lay.addWidget(warn)
        lay.addWidget(QLabel(
            "この名前が相手の画面に出ます（カーソルの名札）。"))
        form = QFormLayout()
        self.ed_name = QLineEdit(str(default_name or ""))
        # 幅で切るので、Qt の「文字数」の上限は使えない。
        self.ed_name.textChanged.connect(self._clip)
        self.ed_name.setPlaceholderText("例: ねぎ")
        form.addRow("あなたの名前:", self.ed_name)
        self.ed_code = None
        if self._mode == "join":
            self.ed_code = QLineEdit()
            self.ed_code.setPlaceholderText("渡された招待リンクを貼ってください")
            self.ed_code.textChanged.connect(lambda _t: self._warn.setText(""))
            self.btn_link = QPushButton("リンクで入室")
            self.btn_link.setAutoDefault(False)
            self.btn_link.clicked.connect(self._use_link)
            row = QHBoxLayout()
            row.addWidget(self.ed_code, 1)
            row.addWidget(self.btn_link)
            form.addRow("招待リンク:", row)
        lay.addLayout(form)

        self._warn = QLabel("")
        self._warn.setStyleSheet("color: #f7768e;")
        lay.addWidget(self._warn)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._try_accept)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Ok).setText(
            "ルームを作る" if self._mode == "create" else "入室する")
        lay.addWidget(bb)
        self.resize(460, 170)
        if self.ed_code is not None and code:
            self.ed_code.setText(invite_link(code) or code)
            self.ed_code.setCursorPosition(0)
            self.ed_name.setFocus(Qt.OtherFocusReason)
        else:
            (self.ed_code or self.ed_name).setFocus(Qt.OtherFocusReason)

    def name(self):
        return self.ed_name.text().strip()

    def code(self):
        return self.ed_code.text().strip() if self.ed_code else ""

    def _clip(self, text):
        """幅の上限を超えたら切り戻す。残りの幅も知らせる。"""
        cut = clip_name(text)
        if cut != text:
            at = self.ed_name.cursorPosition()
            self.ed_name.blockSignals(True)
            self.ed_name.setText(cut)
            self.ed_name.setCursorPosition(min(at, len(cut)))
            self.ed_name.blockSignals(False)
        self._warn.setText("")

    def _use_link(self):
        """コピーしてある招待で、そのまま入室する。"""
        found = invites_in(QApplication.clipboard().text())
        if len(found) != 1:
            self._warn.setText("招待が2つ以上あります。1つだけコピーしてください。" if found
                               else "コピーした文字の中に、招待が見つかりません。")
            return
        self.ed_code.setText(invite_link(found[0]) or found[0])
        self.ed_code.setCursorPosition(0)
        self._try_accept()

    def _try_accept(self):
        """空のまま進ませない。名無しだと相手の画面で誰だか分からない。"""
        if not self.name():
            self._warn.setText("名前を入れてください。")
            self.ed_name.setFocus(Qt.OtherFocusReason)
            return
        if self._mode == "join" and not self.code():
            self._warn.setText("招待リンクを貼ってください。")
            self.ed_code.setFocus(Qt.OtherFocusReason)
            return
        if self._mode == "join":
            # 案内文ごと貼られたら、中の招待だけにする。手で打った LAN の
            # 番号などは、これまでどおりそのまま渡す。
            found = invites_in(self.code())
            if len(found) > 1:
                self._warn.setText("招待が2つ以上あります。1つだけ貼ってください。")
                return
            if found:
                self.ed_code.setText(found[0])
        self.accept()
