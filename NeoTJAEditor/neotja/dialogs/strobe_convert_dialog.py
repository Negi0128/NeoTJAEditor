"""ストロボ変換の窓。選んだ範囲を、音符を残したままストロボにする。"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QLineEdit, QPlainTextEdit, QSpinBox, QVBoxLayout,
)

from neotja.dialogs.convert_dialog import ConvertDialog
from neotja.dialogs.convert_preview import ConvertPreview
from neotja.dialogs.strobe_dialog import CURVES


class StrobeConvertDialog(ConvertDialog):
    def __init__(self, main_window, rng, apply_cb, analyzer, context,
                 values=None, parent=None):
        """rng は strobe_convert.StrobeRange。apply_cb(新しい本文) で書き戻す。
        context は範囲の前後の譜面(PreviewContext)。
        values は変換済みのストロボの値 (開始, 終了, カーブ, 小数点以下)。
        渡すと「ストロボの変更」になる。"""
        super().__init__(parent or main_window)
        self._rng = rng
        self.apply_cb = apply_cb
        self._result = None
        self.setWindowTitle("ストロボの変更" if values else "ストロボ変換")
        start, end, curve, prec = values or (100, 500, CURVES[0], 3)
        self.setMinimumWidth(480)
        self.resize(640, 0)

        layout = QVBoxLayout(self)
        self.preview = ConvertPreview(analyzer, context, self)
        self._section(layout, "プレビュー", self.preview, opened=True)

        form = QFormLayout()
        # 初期値は利用者の指定(2026-12-24)。
        self.ed_start = QLineEdit("%.10g" % start)
        form.addRow("開始 SCROLL", self.ed_start)
        self.ed_end = QLineEdit("%.10g" % end)
        form.addRow("終了 SCROLL", self.ed_end)
        form.addRow(self._line())
        self.cb_curve = QComboBox()
        self.cb_curve.addItems(list(CURVES))
        self.cb_curve.setCurrentText(curve)
        form.addRow("変化カーブ", self.cb_curve)
        # 流れてくる音符の速さ。範囲に音符があるときだけ出す(利用者の指定
        # 2026-12-24)。触らなければ、音符ごとに今の値をそのまま引き継ぐ。
        ns = rng.note_scrolls or ["1"]
        self.ed_note, self.ed_note_end = QLineEdit(ns[0]), QLineEdit(ns[-1])
        if rng.has_notes:
            form.addRow("音符の開始 SCROLL", self.ed_note)
            form.addRow("音符の終了 SCROLL", self.ed_note_end)
        self.sp_prec = QSpinBox()
        self.sp_prec.setRange(1, 5)
        self.sp_prec.setValue(prec)
        form.addRow("小数点以下", self.sp_prec)
        layout.addLayout(form)

        self.txt_after = QPlainTextEdit()
        self.txt_after.setReadOnly(True)
        self.txt_after.setFixedHeight(180)
        self._after_btn = self._section(layout, "変換後の譜面データ", self.txt_after)
        self._after_btn.toggled.connect(self._show_text)
        layout.addStretch(1)
        self._buttons(layout)

        self._wait = QTimer(self)
        self._wait.setSingleShot(True)
        self._wait.setInterval(80)
        self._wait.timeout.connect(self._convert)
        self._linked = ns[0] == ns[-1]      # 終了を打つまでは開始と同じ値
        self._same_notes = True
        self.ed_note_end.textEdited.connect(self._unlink)
        self.ed_note.textChanged.connect(self._follow)
        for ed in (self.ed_note, self.ed_note_end):
            ed.textChanged.connect(self._notes_changed)
        for sig in (self.ed_start.textChanged, self.ed_end.textChanged,
                    self.ed_note.textChanged, self.ed_note_end.textChanged,
                    self.cb_curve.currentTextChanged, self.sp_prec.valueChanged):
            sig.connect(lambda *_: self._wait.start())
        self._convert()

    def _must(self):
        if self._same_notes:
            return (self.ed_start, self.ed_end)
        return (self.ed_start, self.ed_end, self.ed_note, self.ed_note_end)

    def _notes_changed(self, *_):
        self._same_notes = False

    def _unlink(self, *_):
        self._linked = False

    def _follow(self, text):
        if self._linked:
            self.ed_note_end.setText(text)

    def _convert(self):
        self._wait.stop()
        vals = [self._number(ed) for ed in self._must()]
        if None in vals:
            return False
        self._result, _core = self._rng.build(
            vals[0], vals[1], self.cb_curve.currentText(),
            self.sp_prec.value(), None if self._same_notes else vals[2:])
        self.preview.set_text(self._result, *self._rng.seconds)
        self._show_text()
        return True

    def _show_text(self, *_):
        # 何千行にもなるので、開いているときだけ流し込む。
        if self._after_btn.isChecked() and self._result is not None:
            self.txt_after.setPlainText(self._result)

    def _apply(self):
        if self._numbers_ok() and self._convert():
            self.apply_cb(self._result)
            self.accept()
