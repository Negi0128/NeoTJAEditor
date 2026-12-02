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
                    # 扇に掛からない幅では 9999(4桁)までが矢印を残したまま見える
                    for spin in (panel.sp_num, panel.sp_den):
                        le = spin.lineEdit()
                        self.assertGreaterEqual(
                            le.width(),
                            le.fontMetrics().horizontalAdvance("9999"))
        finally:
            panel.close()

    def test_panel_does_not_overlap_roll_fan(self):
        """作譜モードの右上パネルが連打数の扇(5桁の数字まで)に掛からない。"""
        from PySide6.QtCore import QRectF
        from neotja import game_screen as gs
        from neotja.command_panel import CommandPanel
        dw = gs.ROLL_FAN_CELL[0] * gs.ROLL_FAN_SCALE
        dh = gs.ROLL_FAN_CELL[1] * gs.ROLL_FAN_SCALE
        fx0 = gs.ROLL_FAN_CENTER_X - dw / 2.0
        fy0 = gs.ROLL_FAN_BOTTOM - dh
        fan = QRectF(fx0, fy0, dw, dh)
        # 5桁の数字の右端(draw の並べ方と同じ式)
        gw = gs.ROLL_NUM_CELL[0] * gs.ROLL_NUM_SCALE
        step = gw * gs.ROLL_NUM_ADVANCE
        ncx = fx0 + gs.ROLL_NUM_ANCHOR[0] * gs.ROLL_FAN_SCALE + gs.ROLL_NUM_OFF[0]
        right = ncx - step * 5 / 2.0 + step * 4 + gw + 1
        fan.setRight(max(fan.right() - dw * (1 - 284 / 334.0), right))
        # パネルは 1280 幅の右上(_place_command_panel と同じ 10px 空け)
        left = 1280 - 10 - CommandPanel.WIDTH
        panel = QRectF(left, 6, CommandPanel.WIDTH, CommandPanel.HEIGHT)
        self.assertFalse(panel.intersects(fan), (panel, fan))
        self.assertGreaterEqual(left - fan.right(), 6)


if __name__ == '__main__':
    unittest.main()
