"""ネームプレートの長い称号・名前が、見えている板の中に収まるか。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from neotja import game_screen as gs


class NameplateFitTest(unittest.TestCase):
    BOX = (10, 10, 200, 24)
    SPAN = (52, 200)

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _ink(self, text, span, off=(14, 0)):
        """text を描いて、色の付いた左端と右端を返す。"""
        img = QImage(400, 60, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        gs.NameplateRenderer()._text(p, "t", text, self.BOX, 13, "#000000",
                                     "#000000", 0.0, off, 0, span)
        p.end()
        xs = [x for x in range(img.width()) for y in range(img.height())
              if img.pixelColor(x, y).alpha() > 40]
        return min(xs), max(xs)

    def test_long_text_stays_inside(self):
        left, right = self._ink("W" * 60, self.SPAN)
        self.assertGreaterEqual(left, self.SPAN[0] - 1)
        self.assertLessEqual(right, self.SPAN[1] + 1)

    def test_short_text_is_not_moved(self):
        self.assertEqual(self._ink("WW", None), self._ink("WW", self.SPAN))

    def test_user_offset_moves_the_span(self):
        lay = gs.NAMEPLATE_LAYOUTS["tnde"]
        a = gs.NameplateRenderer._text_span(lay, {}, "titleOff", 51)
        b = gs.NameplateRenderer._text_span(lay, {"titleOff": (6, 0)},
                                            "titleOff", 51)
        self.assertEqual((a[0] + 6, a[1] + 6), b)


if __name__ == "__main__":
    unittest.main()
