"""ストロボ変換の窓。選んだ範囲を、音符を残したままストロボにする。"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QLineEdit, QPlainTextEdit, QSpinBox, QVBoxLayout,
)

from neotja.dialogs.convert_dialog import ConvertDialog
from neotja.dialogs.convert_preview import ConvertPreview, PreviewContext
from neotja.dialogs.strobe_dialog import CURVES


class StrobeConvertDialog(ConvertDialog):
    def __init__(self, main_window, rng, apply_cb, analyzer, parent=None):
        """rng は strobe_convert.StrobeRange。apply_cb(新しい本文) で書き戻す。"""
        super().__init__(parent or main_window)
        self._rng = rng
        self.apply_cb = apply_cb
        self._result = None
        self.setWindowTitle("ストロボ変換")
        self.setMinimumWidth(480)
        self.resize(640, 0)

        layout = QVBoxLayout(self)
        ctx = PreviewContext(bpm=rng.head.bpm)
        self.preview = ConvertPreview(analyzer, ctx, self)
        self._section(layout, "プレビュー", self.preview, opened=True)

        form = QFormLayout()
        self.ed_start = QLineEdit("90")
        form.addRow("開始 SCROLL", self.ed_start)
        # 終了は、自分で打つまで開始と同じ値(= 速さの変わらないストロボ)。
        self.ed_end = QLineEdit("90")
        form.addRow("終了 SCROLL", self.ed_end)
        form.addRow(self._line())
        self.cb_curve = QComboBox()
        self.cb_curve.addItems(list(CURVES))
        form.addRow("変化カーブ", self.cb_curve)
        self.ed_note = QLineEdit("1")
        form.addRow("音符の SCROLL", self.ed_note)
        self.sp_prec = QSpinBox()
        self.sp_prec.setRange(1, 5)
        self.sp_prec.setValue(3)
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
        self._linked = True
        self.ed_end.textEdited.connect(self._unlink)
        self.ed_start.textChanged.connect(self._follow)
        for sig in (self.ed_start.textChanged, self.ed_end.textChanged,
                    self.ed_note.textChanged, self.cb_curve.currentTextChanged,
                    self.sp_prec.valueChanged):
            sig.connect(lambda *_: self._wait.start())
        self._convert()

    def _must(self):
        return (self.ed_start, self.ed_end, self.ed_note)

    def _unlink(self, *_):
        self._linked = False

    def _follow(self, text):
        if self._linked:
            self.ed_end.setText(text)

    def _convert(self):
        self._wait.stop()
        vals = [self._number(ed) for ed in self._must()]
        if None in vals:
            return False
        self._result, core = self._rng.build(
            vals[0], vals[1], self.cb_curve.currentText(),
            self.sp_prec.value(), vals[2])
        self.preview.set_text(core)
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
