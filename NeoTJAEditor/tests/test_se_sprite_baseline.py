"""打音表記(ドン/カ/連打…)の素材は、どの字も下端が同じ線に乗ること。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class SeSpriteBaselineTests(unittest.TestCase):
    @real_qt_test
    def test_glyph_bottoms_line_up(self):
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root)
            cp = win.preview_dock.chart_preview
            if not cp._skin_se or not cp._se_ink:
                self.skipTest("SENotes.png が無い環境")
            footer_h, se_y = 26, 100.0
            bottoms = set()
            for label, big in (("ドン", False), ("カ", False),
                               ("カッ", False), ("ド", False), ("れんだ", False),
                               ("ドン", True), ("カッ", True)):
                spr = cp._se_scaled(label, big, footer_h)
                self.assertIsNotNone(spr)
                y = cp._se_draw_y(label, big, footer_h, se_y)
                k = cp._se_scale_k(footer_h)
                idx = cp._se_index(label, big)
                top, bot, base = cp._se_ink[idx]
                # 切り出した絵は字の所まで詰めてある
                self.assertAlmostEqual(spr.height(), (bot - top + 1) * k, delta=1)
                bottoms.add(round(y + (base - top) * k, 3))
            self.assertEqual(len(bottoms), 1, bottoms)
            # 「コ」は素材の段の中の位置のまま(下へ押し下げない。2026-12-12)。
            k = cp._se_scale_k(footer_h)
            top = cp._se_ink[cp._se_index("コ", False)][0]
            self.assertAlmostEqual(cp._se_draw_y("コ", False, footer_h, se_y),
                                   se_y + top * k)
            self.assertLessEqual(cp._se_draw_y("コ", False, footer_h, se_y),
                                 cp._se_draw_y("ド", False, footer_h, se_y) + 2 * k)
            # ドン(大)は括弧が下へはみ出すので、線は段の下端より上にある
            # (以前は括弧の下端で合わせて「ドン」が上へずれていた)。
            top, bot, base = cp._se_ink[cp._se_index("ドン", True)]
            self.assertLess(base, bot)


if __name__ == "__main__":
    unittest.main()
