# BPM 欄の ÷2 / ×2 と、Shift での 0.1 刻み(αテストの要望 2026-12-16)。
import unittest
from unittest import mock

from gui_support import editor_session, open_test_chart, real_qt_test
from neotja import command_panel


class BpmScaleTests(unittest.TestCase):
    @real_qt_test
    def test_half_double_and_fine_step(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root, "0,\n0,\n0,", bpm=150)
            pd = win.preview_dock
            pd.set_game_preview_visible(True)
            pd.show_chart_edit()
            chart, panel = pd.chart_edit, pd.command_panel
            chart.set_cursor_address(1, 0)
            QTest.qWait(50)
            pd._sync_command_panel()
            half, double = panel._bpm_scale_buttons
            text = win.editor.toPlainText

            def click(b):
                QTest.mouseClick(b, Qt.LeftButton)
                QTest.qWait(300)

            click(half)
            self.assertIn("0,\n#BPMCHANGE 75\n0,", text())
            # もう一度押しても増えず、同じ行を書き換える。
            click(double)
            click(double)
            self.assertEqual(text().count("#BPMCHANGE"), 1, text())
            self.assertIn("#BPMCHANGE 300\n", text())
            win.editor.undo()
            self.assertIn("#BPMCHANGE 150\n", text())
            QTest.qWait(300)
            pd._sync_command_panel()

            sp = panel.sp_bpm

            def wheel(mod):
                pos = QPointF(10, 10)
                ev = QWheelEvent(pos, sp.mapToGlobal(pos), QPoint(), QPoint(0, 120),
                                 Qt.NoButton, mod, Qt.NoScrollPhase, False)
                QApplication.sendEvent(sp, ev)
                QTest.qWait(300)

            sp.setFocus()
            base = sp.value()
            QTest.keyClick(sp, Qt.Key_Up, Qt.ShiftModifier)
            QTest.qWait(300)
            self.assertAlmostEqual(sp.value(), base + 0.1)
            self.assertIn("#BPMCHANGE %g\n" % (base + 0.1), text())
            QTest.keyClick(sp, Qt.Key_Up)
            self.assertAlmostEqual(sp.value(), base + 1.1)
            wheel(Qt.NoModifier)
            self.assertAlmostEqual(sp.value(), base + 2.1)
            with mock.patch.object(command_panel, "QApplication") as app:
                app.keyboardModifiers.return_value = Qt.ShiftModifier
                wheel(Qt.ShiftModifier)
            self.assertAlmostEqual(sp.value(), base + 2.2)
            # 範囲を超えるときは何もしない。
            sp.setValue(1.5)
            sp.scale_by(0.5)
            self.assertEqual(sp.value(), 1.5)


if __name__ == "__main__":
    unittest.main()
