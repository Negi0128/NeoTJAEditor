"""下背景の踊り子: 3体入りの絵の切り分けと、立ち位置への合わせ方。"""
import os
import tempfile
import types
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from neotja import game_screen as gs_mod

app = QApplication.instance() or QApplication([])


def _png(path, w, h, boxes):
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    for x0, y0, x1, y1 in boxes:
        p.fillRect(x0, y0, x1 - x0, y1 - y0, QColor("red"))
    p.end()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)


def _screen(base):
    s = types.SimpleNamespace(_dancer={"base": base})
    s._dancer_cel = types.MethodType(gs_mod._GameScreenBase._dancer_cel, s)
    s._opaque_box = gs_mod._GameScreenBase._opaque_box
    return s


class DancerCelTest(unittest.TestCase):
    def test_set1_is_cut_into_three_and_anchored(self):
        with tempfile.TemporaryDirectory() as d:
            # 3体ぶんの体(足元は 307)。境目はコマ 0 で 275 / 488。
            _png(os.path.join(d, "1", "Normal", "0.png"), 667, 307,
                 [(120, 100, 170, 307), (330, 90, 380, 307), (540, 120, 590, 307)])
            s = _screen(d)
            xs = gs_mod.DANCER_ANCHOR[(1, "Normal")][0]
            for part, left in enumerate((120, 330, 540)):
                pm, dx, dy = s._dancer_cel(1, "Normal", 0, part)
                self.assertEqual(pm.width(), 50)          # 隣の体は入らない
                self.assertEqual(dx, left - xs[part])     # 中心からの x
                self.assertEqual(dy + pm.height(), 0)     # 足元が立ち位置に来る

    def test_missing_frame_is_none_and_remembered(self):
        with tempfile.TemporaryDirectory() as d:
            s = _screen(d)
            self.assertIsNone(s._dancer_cel(2, "In", 5, 0))
            self.assertIn((2, "In", 5, 0), s._dancer)

    def test_every_slot_has_anchor(self):
        for dset, part in gs_mod.DANCER_SLOT_SETS:
            for mode in ("Normal", "In"):
                xs, feet = gs_mod.DANCER_ANCHOR[(dset, mode)]
                self.assertLess(part, len(xs))
                self.assertLess(part, len(feet))


if __name__ == "__main__":
    unittest.main()
