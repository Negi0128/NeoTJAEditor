"""変換の窓(ハイスピ変換・ストロボ変換)の共通の土台。

並びは利用者の指定(2026-12-24)。上から プレビュー → 開始・終了 → 区切り線 →
ふだん触らない設定 → 譜面データ(畳んである) → ボタン。
開始 → Enter → 終了 → Enter で適用される。
"""
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QPushButton, QToolButton,
)


class ConvertDialog(QDialog):
    """ed_start / ed_end と _apply() は中身の側で用意する。"""

    @staticmethod
    def _line():
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setObjectName("convertLine")
        from neotja import theme as theme_mod
        line.setStyleSheet("#convertLine { border: none; max-height: 1px; "
                           "background: %s; margin: 5px 0; }"
                           % theme_mod.COLORS["border"])
        line.setFixedHeight(11)
        return line

    def _buttons(self, layout):
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("キャンセル")
        btn_cancel.clicked.connect(self.reject)
        btn_apply = QPushButton("エディタに適用")
        btn_apply.setObjectName("accentButton")
        btn_apply.clicked.connect(self._apply)
        btn_row.addWidget(btn_apply)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)
        # 開始 → Enter → 終了 → Enter で適用(利用者の指定 2026-12-24)。
        # 既定のボタンが Enter を拾う前に、欄のほうで受ける(eventFilter)。
        # 本文の欄(QPlainTextEdit)の中では今までどおり改行が入る。
        from neotja.dialogs import set_default_button
        set_default_button(self, btn_apply)
        for ed in (self.ed_start, self.ed_end):
            ed.installEventFilter(self)

    def _section(self, layout, title, body, opened=False):
        """見出しを押すと開け閉めできる欄。"""
        btn = QToolButton()
        btn.setText(title)
        btn.setCheckable(True)
        btn.setChecked(opened)
        btn.setAutoRaise(True)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        btn.setStyleSheet("QToolButton, QToolButton:checked, QToolButton:hover "
                          "{ background: transparent; border: none; padding: 2px 0; }")

        def flip(on):
            btn.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
            body.setVisible(on)
            # 開け閉めしたぶんだけ窓の高さを合わせる(幅はそのまま)。
            QTimer.singleShot(0, self._fit_height)
        btn.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)
        layout.addWidget(btn)
        layout.addWidget(body)
        body.setVisible(opened)
        btn.toggled.connect(flip)
        return btn

    def _fit_height(self):
        self.layout().activate()
        self.resize(self.width(), self.minimumSizeHint().height())

    def showEvent(self, ev):
        super().showEvent(ev)
        self._fit_height()
        self._focus(self.ed_start)

    @staticmethod
    def _focus(ed):
        ed.setFocus()
        ed.selectAll()

    @staticmethod
    def _number(ed):
        try:
            v = float(ed.text())
        except ValueError:
            return None
        return v if abs(v) < 1e9 else None      # nan / inf は数として扱わない

    def eventFilter(self, obj, ev):
        if (ev.type() == QEvent.KeyPress
                and ev.key() in (Qt.Key_Return, Qt.Key_Enter)
                and obj in (self.ed_start, self.ed_end)):
            if ev.isAutoRepeat():
                return True     # 押しっぱなしで2つの欄を通り過ぎない
            if obj is self.ed_start:
                self._focus(self.ed_end)
            else:
                self._apply()
            return True
        return super().eventFilter(obj, ev)

    def _must(self):
        """数字が入っていないと適用できない欄。"""
        return (self.ed_start, self.ed_end)

    def _numbers_ok(self):
        # 数字が入っていない欄があれば、閉じずにそこへカーソルを移す。
        for ed in self._must():
            if self._number(ed) is None:
                self._focus(ed)
                return False
        return True
