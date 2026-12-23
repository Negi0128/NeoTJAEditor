"""下背景の踊り子: 3体入りの絵の切り分けと、立ち位置への合わせ方。"""
import os
import tempfile
import time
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

    def test_preload_fills_every_frame_without_drawing(self):
        with tempfile.TemporaryDirectory() as d:
            _png(os.path.join(d, "1", "Normal", "0.png"), 667, 307,
                 [(120, 100, 170, 307), (330, 90, 380, 307), (540, 120, 590, 307)])
            cache = {"base": d}
            gs_mod._GameScreenBase._preload_dancer(None, cache)
            want = sum(len(xs) * (gs_mod.DANCER_IN_FRAMES if mode == "In"
                                  else gs_mod.DANCER_FRAMES)
                       for (_s, mode), (xs, _f) in gs_mod.DANCER_ANCHOR.items())
            end = time.monotonic() + 10
            while len(cache) - 1 < want and time.monotonic() < end:
                app.processEvents()
                time.sleep(0.002)
            self.assertEqual(len(cache) - 1, want)
            for part in range(3):
                pm, dx, dy = cache[(1, "Normal", 0, part)]
                one, ox, oy = _screen(d)._dancer_cel(1, "Normal", 0, part)
                self.assertEqual((dx, dy), (ox, oy))
                self.assertEqual(pm.toImage(), one.toImage())

    def test_every_slot_has_anchor(self):
        for dset, part in gs_mod.DANCER_SLOT_SETS:
            for mode in ("Normal", "In"):
                xs, feet = gs_mod.DANCER_ANCHOR[(dset, mode)]
                self.assertLess(part, len(xs))
                self.assertLess(part, len(feet))


class MobPoseTest(unittest.TestCase):
    def _pose(self, beats):
        return gs_mod._GameScreenBase._mob_pose(None, beats)

    def test_enters_from_bottom_then_bounces_each_beat(self):
        ys, _, _, _ = self._pose(0.0)
        self.assertEqual(ys, (720, 720, 720, 720, 720))   # 画面の下から
        self.assertLess(self._pose(0.4)[0][0], 500)       # 1拍目で上がる
        # 2拍目以降は1拍ごとに同じ姿勢
        for b in (1.0, 1.25, 1.7):
            a, c = self._pose(b), self._pose(b + 3)
            self.assertEqual(a[1:], c[1:])
            for y0, y1 in zip(a[0], c[0]):
                self.assertAlmostEqual(y0, y1, places=6)

    def test_bounce_is_on_song_beats(self):
        f = gs_mod._GameScreenBase._mob_beats
        for b0 in (10.0, 10.3, 10.95):
            self.assertEqual(f(b0, b0), 0.0)               # 飛び込みの始め
            self.assertLess(f(b0, b0 + 0.99), 1.0)         # まだ飛び込み中
            # 着地のあとは、曲の拍の頭(整数)で跳ねの頭(整数)になる
            for head in (12.0, 13.0, 20.0):
                v = f(b0, head)
                self.assertAlmostEqual(v - round(v), 0.0)
                self.assertGreaterEqual(v, 1.0)

    def test_frames_stay_in_range(self):
        for k in range(48):
            _, back, bird, pair = self._pose(k / 12)
            self.assertIn(back, (0, 1))
            self.assertIn(bird, (0, 1, 2))
            self.assertIn(pair, (0, 1))


if __name__ == "__main__":
    unittest.main()
