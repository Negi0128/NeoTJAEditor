import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class MeasureRangeTests(unittest.TestCase):
    def test_measure_accepts_five_digits_and_shows_them(self):
        from PySide6.QtWidgets import QApplication
        from neotja.command_panel import CommandPanel
        app = QApplication.instance() or QApplication([])
        panel = CommandPanel()
        panel.show()
        try:
            for spin in (panel.sp_num, panel.sp_den):
                self.assertEqual(spin.maximum(), 99999)
                spin.setValue(99999)
                self.assertEqual(spin.value(), 99999)
                le = spin.lineEdit()
                self.assertGreaterEqual(
                    le.width(), le.fontMetrics().horizontalAdvance("99999"))
        finally:
            panel.close()


if __name__ == '__main__':
    unittest.main()
