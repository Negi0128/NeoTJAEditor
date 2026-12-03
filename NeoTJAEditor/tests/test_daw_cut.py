"""DAW のカット: 選んだ範囲を削って詰める。譜面の前を削ったら OFFSET を直す(2026-12-04)。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class DawCutTest(unittest.TestCase):
    @real_qt_test
    def test_cut_offset_and_undo(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            sr = d._daw_sr
            n0 = d._daw_pcm.shape[0]
            # 譜面の中(2〜3秒)を削る: OFFSET はそのまま。
            self.assertTrue(d.daw_cut(2.0, 3.0))
            self.assertEqual(d._daw_pcm.shape[0], n0 - sr)
            self.assertAlmostEqual(d.spin_offset.value(), 0.0)
            # 譜面が 1 秒目から始まるとき、頭の 0〜0.5 秒を削ると OFFSET が 0.5 進む。
            d.spin_offset.setValue(-1.0)
            self.assertTrue(d.daw_cut(0.0, 0.5))
            self.assertAlmostEqual(d.spin_offset.value(), -0.5)
            self.assertIn("OFFSET:-0.500", win.editor.toPlainText())
            # 元に戻すと音も OFFSET も戻る。
            d._daw_edit("undo")
            self.assertAlmostEqual(d.spin_offset.value(), -1.0)
            d._daw_edit("undo")
            self.assertEqual(d._daw_pcm.shape[0], n0)
            d._daw_edit("redo")
            self.assertEqual(d._daw_pcm.shape[0], n0 - sr)


if __name__ == "__main__":
    unittest.main()
