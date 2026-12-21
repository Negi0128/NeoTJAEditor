"""「譜面分岐を作成」の窓。中身は neotja.branch_create。"""
from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout,
)

from neotja import branch_create as BC


class BranchDialog(QDialog):
    """範囲・分岐条件・写す譜面を選び、出力TJA を見てから作る。

    作れたら self.new_text に新しい本文が入る(本文へ入れるのは呼んだ側)。"""

    def __init__(self, parent, text, course_range, spans, m0, m1):
        super().__init__(parent)
        self.setWindowTitle("譜面分岐を作成")
        self._text, self._rng, self._spans = text, course_range, spans
        self.new_text = None
        self._last = {}
        v = QVBoxLayout(self)

        g = QGroupBox("範囲")
        h = QHBoxLayout(g)
        self.first, self.last = QSpinBox(), QSpinBox()
        for sb, val in ((self.first, m0), (self.last, m1)):
            sb.setRange(1, max(1, len(spans)))
            sb.setValue(val + 1)
            sb.valueChanged.connect(self._refresh)
        self.count = QLabel()
        h.addWidget(QLabel("小節"))
        h.addWidget(self.first)
        h.addWidget(QLabel("〜"))
        h.addWidget(self.last)
        h.addWidget(self.count)
        h.addStretch(1)
        v.addWidget(g)

        g = QGroupBox("分岐条件")
        grid = QGridLayout(g)
        self.kind = QComboBox()
        for name, key, *_rest in BC.CONDITIONS:
            self.kind.addItem(name, key)
        self.kind.currentIndexChanged.connect(self._on_kind)
        grid.addWidget(self.kind, 0, 0, 1, 3)
        self.x, self.y = QLineEdit(), QLineEdit()
        self._x_label, self._y_label = QLabel("玄人"), QLabel("達人")
        self._x_unit, self._y_unit = QLabel(), QLabel()
        for r, (lab, ed, unit) in enumerate(((self._x_label, self.x, self._x_unit),
                                             (self._y_label, self.y, self._y_unit)), 1):
            ed.setFixedWidth(90)
            ed.textChanged.connect(self._refresh)
            grid.addWidget(lab, r, 0)
            grid.addWidget(ed, r, 1)
            grid.addWidget(unit, r, 2)
        self.section = QCheckBox("ここから判定を数え直す（#SECTION）")
        self.section.toggled.connect(self._refresh)
        grid.addWidget(self.section, 3, 0, 1, 3)
        grid.setColumnStretch(2, 1)
        v.addWidget(g)

        g = QGroupBox("今の音符を写す譜面")
        h = QHBoxLayout(g)
        self.copy = {}
        for key, name in BC.ROUTES:
            c = QCheckBox(name)
            c.setChecked(True)
            c.toggled.connect(self._refresh)
            self.copy[key] = c
            h.addWidget(c)
        h.addStretch(1)
        v.addWidget(g)

        g = QGroupBox("出力TJA")
        h = QVBoxLayout(g)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(QFont("Consolas", 10))
        self.output.setMinimumHeight(180)
        h.addWidget(self.output)
        v.addWidget(g, 1)

        self.message = QLabel(" ")
        self.message.setStyleSheet("color: #f38ba8;")
        v.addWidget(self.message)
        h = QHBoxLayout()
        h.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("作成")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self._accept)
        h.addWidget(cancel)
        h.addWidget(self.ok)
        v.addLayout(h)
        self.resize(440, 600)
        self._on_kind()

    def _on_kind(self, _i=None):
        i = self.kind.currentIndex()
        _name, key, unit, dx, dy = BC.CONDITIONS[i]
        forced = not unit
        for w in (self.x, self.y, self._x_label, self._y_label,
                  self._x_unit, self._y_unit):
            w.setVisible(not forced)
        if not forced:
            # 種類ごとに入れた値を覚えておく(切り替えて戻っても消えない)。
            prev = self.property("_kind")
            if prev:
                self._last[prev] = (self.x.text(), self.y.text())
            x, y = self._last.get(key, (dx, dy))
            for ed, val in ((self.x, x), (self.y, y)):
                ed.blockSignals(True)
                ed.setText(val)
                ed.blockSignals(False)
            self._x_unit.setText(unit + " 以上")
            self._y_unit.setText(unit + " 以上")
            self.setProperty("_kind", key)
        self._refresh()

    def _build(self):
        m0, m1 = self.first.value() - 1, self.last.value() - 1
        copy = tuple(k for k, c in self.copy.items() if c.isChecked())
        return BC.make_branch(self._text, self._rng, self._spans, m0, m1,
                              self.kind.currentData(), self.x.text(),
                              self.y.text(), copy=copy,
                              section=self.section.isChecked())

    def _refresh(self, *_a):
        a, b = sorted((self.first.value(), self.last.value()))
        self.count.setText("（%d小節）" % (b - a + 1))
        try:
            new, block = self._build()
        except ValueError as e:
            self.output.setPlainText("")
            self.message.setText(str(e))
            self.ok.setEnabled(False)
            return
        self.output.setPlainText(block.rstrip("\n"))
        self.message.setText(" ")
        self.ok.setEnabled(True)

    def _accept(self):
        try:
            self.new_text = self._build()[0]
        except ValueError as e:
            self.message.setText(str(e))
            return
        self.accept()
