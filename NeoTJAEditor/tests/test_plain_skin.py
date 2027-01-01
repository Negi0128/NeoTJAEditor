"""素材(System)が無いときの自前の絵(plain_skin)。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gui_support  # noqa: E402,F401
from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from neotja import game_screen as g, plain_skin  # noqa: E402


def ink(pm, x, y, w, h):
    img = pm.toImage()
    return sum(img.pixelColor(i, j).alpha() > 128
               for i in range(x, x + w) for j in range(y, y + h))


class PlainSkinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_same_layout_as_the_real_sheets(self):
        skin = {}
        plain_skin.fill_missing(skin)
        size = {k: (v.width(), v.height()) for k, v in skin.items()}
        self.assertEqual(size["score_digits"], (293, 94))
        self.assertEqual(size["combo_gold"], (400, 48))
        self.assertEqual(size["drum"], (120, 133))
        self.assertEqual(size["gauge"], (700, 68))
        self.assertEqual(size["soul"], (80, 160))
        for i in range(10):
            self.assertGreater(ink(skin["combo_white"], i * 40, 0, 40, 48), 60)
        for y, h in g.COMBO_TEXT_BAND_FALLBACK:
            self.assertGreater(ink(skin["combo_text"], 0, y, 100, h), 60)
        for x, y in g.GAUGE_CLEAR_GLYPH[:2]:
            self.assertGreater(ink(skin["gauge"], x, y, *g.GAUGE_CLEAR_GLYPH[2:]), 60)
        # 赤は下半分だけ、クリア圏は上まで。
        self.assertEqual(ink(skin["gauge"], 10, 0, 400, 20), 0)
        self.assertGreater(ink(skin["gauge"], 560, 3, 100, 15), 1000)

    def test_real_pictures_are_kept(self):
        own = QPixmap(10, 10)
        skin = {"gauge": own}
        plain_skin.fill_missing(skin)
        self.assertIs(skin["gauge"], own)
        self.assertNotIn("gauge_base", skin)     # 組の片方だけ自前にしない
        self.assertIn("drum", skin)

    def test_judges_and_courses_differ(self):
        got = {k: bytes(plain_skin.judge(k).toImage().constBits()) for k in ("good", "ok", "bad")}
        self.assertEqual(len(set(got.values())), 3)
        self.assertIsNotNone(plain_skin.course_symbol("Edit"))
        self.assertIsNone(plain_skin.course_symbol("Dan"))


if __name__ == "__main__":
    unittest.main()
