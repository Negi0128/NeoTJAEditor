"""作譜: 選択の枠は画面に入る所だけ描く(2026-12-10。たくさん選ぶと重かった)。"""
import unittest
from fractions import Fraction

from gui_support import editor_session, open_test_chart, real_qt_test


class SelectionDrawCullTest(unittest.TestCase):
    @real_qt_test
    def test_lists_are_cached_and_culled(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.show()
            open_test_chart(win, root, body="1212121212121212,\n" * 32, bpm=200)
            pd = win.preview_dock
            pd.set_game_preview_visible(True)
            pd.show_chart_edit()
            QTest.qWait(300)
            ce = pd.chart_edit
            ce.set_cursor_address(8, 0)
            allk = {("note", Fraction(m) + Fraction(s, 16)) for m in range(32) for s in range(16)}
            ce.set_selection(allk)
            QTest.qWait(100)
            lists = ce._sel_draw_lists()
            self.assertEqual(len(lists[0]), 512)
            self.assertIs(ce._sel_draw_lists(), lists)          # 毎コマ作り直さない
            vis = ce._visible_sel_objects(lists[0])
            self.assertTrue(0 < len(vis) < 100, len(vis))
            w = ce.width()
            for t, _k, _row, _h in vis:
                x = ce._sec_to_x(t)
                self.assertTrue(-ce.SEL_DRAW_MARGIN <= x <= w + ce.SEL_DRAW_MARGIN)
            ce.set_selection({("note", Fraction(8))})
            self.assertEqual(len(ce._sel_draw_lists()[0]), 1)    # 選び直せば作り直す
            ce.repaint()


if __name__ == "__main__":
    unittest.main()
