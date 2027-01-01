"""窓のボタン: 標準ボタンは日本語、並びはどの窓も OK → キャンセル。"""

import unittest
from pathlib import Path

from gui_support import real_qt_test


class DialogButtonsTest(unittest.TestCase):
    @real_qt_test
    def test_standard_buttons_are_japanese(self):
        from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox
        from neotja import qt_ja
        qt_ja.install(QApplication.instance())
        B = QDialogButtonBox
        box = B(B.Ok | B.Cancel | B.Close | B.Yes | B.No)
        self.assertEqual([box.button(k).text() for k in (B.Ok, B.Cancel, B.Close, B.Yes, B.No)],
                         ["OK", "キャンセル", "閉じる", "はい", "いいえ"])
        m = QMessageBox()
        M = QMessageBox
        m.setStandardButtons(M.Yes | M.No | M.Save | M.Discard)
        self.assertEqual([m.button(k).text() for k in (M.Yes, M.No, M.Save, M.Discard)],
                         ["はい", "いいえ", "保存", "保存しない"])

    @real_qt_test
    def test_context_menu_and_key_names_are_not_blank(self):
        """訳を持たない言葉が空の文字になり、右クリックの名前と Ctrl+ が消えていた。"""
        from PySide6.QtGui import QKeySequence
        from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit
        from neotja import qt_ja
        qt_ja.install(QApplication.instance())
        for w in (QPlainTextEdit(), QLineEdit()):
            names = [a.text().split("\t")[0] for a in w.createStandardContextMenu().actions()
                     if not a.isSeparator()]
            self.assertEqual(names, ["元に戻す", "やり直す", "切り取り", "コピー",
                                     "貼り付け", "削除", "すべて選択"])
        self.assertEqual(QKeySequence("Ctrl+Shift+S").toString(QKeySequence.NativeText),
                         "Ctrl+Shift+S")

    @real_qt_test
    def test_ok_is_left_of_cancel(self):
        from PySide6.QtWidgets import QPushButton
        from neotja.dialogs.header_dialog import HeaderDialog
        dlg = HeaderDialog({}, lambda *_a: None)
        dlg.show()
        try:
            by = {b.text(): b for b in dlg.findChildren(QPushButton)}
            self.assertLess(by["反映"].x(), by["キャンセル"].x())
        finally:
            dlg.close()

    @real_qt_test
    def test_key_help_columns_line_up(self):
        from neotja.dialogs.key_help import SECTIONS, KeyHelpWindow
        from PySide6.QtWidgets import QLabel
        w = KeyHelpWindow()
        w.show()
        try:
            what = {t for _h, rows in SECTIONS for _k, t in rows}
            xs = {lb.x() for lb in w.findChildren(QLabel) if lb.text() in what}
            self.assertEqual(len(xs), 1, xs)
        finally:
            w.close()


if __name__ == "__main__":
    unittest.main()
