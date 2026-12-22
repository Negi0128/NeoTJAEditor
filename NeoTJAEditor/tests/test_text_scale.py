"""焼いた字が、描き先の倍率(録画の1080p・Windowsの表示倍率)に付いてくるか。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtGui import QFont, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication

from neotja import game_screen as gs


class TextScaleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _bake(self, dpr=1.0, zoom=1.0):
        img = QImage(400, 200, QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(0)
        path = QPainterPath()
        f = QFont()
        f.setPixelSize(30)
        path.addText(QPointF(20.3, 60.7), f, "Ab")
        p = QPainter(img)
        p.scale(zoom, zoom)
        try:
            return gs.bake_text(p, {}, "k", path, "#000000", 4.0, "#ffffff")
        finally:
            p.end()

    def test_follows_device_ratio_and_zoom(self):
        # 録画は devicePixelRatio、縮小表示は painter の倍率で効く。どちらも見る。
        self.assertAlmostEqual(self._bake(dpr=1.5)[0].devicePixelRatio(), 1.5)
        self.assertAlmostEqual(self._bake(zoom=2.0)[0].devicePixelRatio(), 2.0)

    def test_sits_on_device_pixels(self):
        for dpr in (1.0, 1.25, 1.5):
            _pm, at = self._bake(dpr=dpr)
            for v in (at.x() * dpr, at.y() * dpr):
                self.assertAlmostEqual(v, round(v), places=6)


if __name__ == "__main__":
    unittest.main()
