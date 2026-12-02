import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class MeasureRangeTests(unittest.TestCase):
    def test_measure_accepts_five_digits_and_row_fits_in_box(self):
        from PySide6.QtWidgets import QApplication, QPushButton
        from neotja.command_panel import CommandPanel
        app = QApplication.instance() or QApplication([])
        panel = CommandPanel()
        panel.show()
        try:
            for spin in (panel.sp_num, panel.sp_den):
                self.assertEqual(spin.maximum(), 99999)
                spin.setValue(99999)
                self.assertEqual(spin.value(), 99999)
            for s in (1.0, 0.5):
                panel.set_ui_scale(s)
                app.processEvents()
                box = panel.sp_num.parentWidget()
                inner = box.contentsRect()
                # 「！」(枠の一番右)まで枠の中におさまる
                for w in box.findChildren(QPushButton):
                    self.assertLessEqual(w.geometry().right(), inner.right() + 1,
                                         (s, w.text()))
                self.assertLess(panel.sp_num.geometry().right(),
                                panel.sp_den.geometry().left())
                if s == 1.0:
                    # 99999 が矢印を残したまま全部見える
                    for spin in (panel.sp_num, panel.sp_den):
                        le = spin.lineEdit()
                        self.assertGreaterEqual(
                            le.width(),
                            le.fontMetrics().horizontalAdvance("99999"))
        finally:
            panel.close()


if __name__ == '__main__':
    unittest.main()
