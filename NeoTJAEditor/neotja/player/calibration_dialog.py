"""判定の自動調整の結果の窓(選曲の確かめの窓と同じ見た目)。

以前は Windows の素の QMessageBox だった(2026-12-03 に置き換え)。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from neotja.player.library_view import _GlassDialog, library_qss
from neotja.theme import COLORS


class CalibrationResultDialog(_GlassDialog):
    """結果を見せて、InputLagFrame へ入れるかを選ぶ。

    value が None(打数が足りない・ばらつきが大きい)なら値は出さず、
    閉じるだけ。accept() = 反映する。"""

    #: 調整の最後の1打で「反映」が決まらないように、少し待つ。
    PAD_HOLD_MS = 900

    def __init__(self, current, value, mean, n, sd, parent=None):
        super().__init__(parent)
        self.setObjectName("calibDialog")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(420)
        v = QVBoxLayout(self)
        v.setContentsMargins(30, 26, 30, 24)
        v.setSpacing(0)
        head = QLabel("判定調整")
        head.setObjectName("dlgHead")
        v.addWidget(head)
        v.addSpacing(18)

        if value is not None:
            big = QLabel("%d  →  %d" % (current, value))
            big.setObjectName("calibValue")
            big.setAlignment(Qt.AlignCenter)
            v.addWidget(big)
            cap = QLabel("InputLagFrame")
            cap.setObjectName("calibCap")
            cap.setAlignment(Qt.AlignCenter)
            v.addWidget(cap)
            v.addSpacing(16)
        stats = QLabel("平均 %+.1fms   ばらつき %.0fms   %d打" % (mean, sd, n))
        stats.setObjectName("calibStats")
        stats.setAlignment(Qt.AlignCenter)
        v.addWidget(stats)
        v.addSpacing(24)

        bh = QHBoxLayout()
        bh.setSpacing(10)
        bh.addStretch(1)
        if value is not None:
            self.btn_cancel = QPushButton("そのまま")
            self.btn_cancel.clicked.connect(self.reject)
            bh.addWidget(self.btn_cancel)
            self.btn_ok = QPushButton("反映")
            self.btn_ok.setObjectName("primary")
            self.btn_ok.clicked.connect(self.accept)
            bh.addWidget(self.btn_ok)
        else:
            self.btn_cancel = None
            self.btn_ok = QPushButton("閉じる")
            self.btn_ok.setObjectName("primary")
            self.btn_ok.clicked.connect(self.reject)
            bh.addWidget(self.btn_ok)
        v.addLayout(bh)

        from neotja.start_screen import StartScreen
        self.setStyleSheet(StartScreen._qss() + library_qss() + """
            QLabel#calibValue { font-size: 34px; font-weight: 700; color: %s; }
            QLabel#calibCap { font-size: 12px; color: %s; }
            QLabel#calibStats { font-size: 13px; color: %s; }
        """ % (COLORS["fg"], COLORS["fg_dim"], COLORS["fg_dim"]))
        self.btn_ok.setDefault(True)
        self.btn_ok.setFocus()
