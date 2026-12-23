"""同時再生の難易度選び。"""

import unittest

from PySide6.QtWidgets import QApplication, QDialogButtonBox

from neotja.dialogs.multi_course_dialog import MultiCourseDialog
from neotja.multi_screen import MAX_BANDS


class MultiCourseDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dlg(self, n, selected=None):
        courses = [{"key": "C%d" % i, "label": "コース%d" % i, "level": i}
                   for i in range(n)]
        return MultiCourseDialog(None, courses, selected)

    def test_open_without_selection(self):
        """選択なしで開いてもエラーにならず、上限まで選ばれている。"""
        import sys
        errors = []
        old, sys.excepthook = sys.excepthook, lambda *a: errors.append(a)
        try:
            dlg = self._dlg(MAX_BANDS + 1)
        finally:
            sys.excepthook = old
        self.assertEqual(errors, [])
        self.assertEqual(len(dlg.selected()), MAX_BANDS)
        self.assertFalse(dlg._boxes[-1][1].isEnabled())

    def test_ok_follows_selection(self):
        dlg = self._dlg(3, ["C0", "C1"])
        ok = dlg._buttons.button(QDialogButtonBox.Ok)
        self.assertTrue(ok.isEnabled())
        dlg._boxes[0][1].setChecked(False)
        self.assertFalse(ok.isEnabled())


if __name__ == "__main__":
    unittest.main()
