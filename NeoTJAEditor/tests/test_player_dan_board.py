"""段位の演奏画面の絵。"""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

import gui_support  # noqa: F401
from neotja.player import dan, dan_board
from neotja.player.dan_board import GOLD, RED, DanBoard, Row
from test_dan import TJA, put


class DanBoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = put(self.tmp.name, "a/十段.tja", TJA)

    def _shot(self, board, rows=()):
        im = QImage(1280, 720, QImage.Format_RGB32)
        p = QPainter(im)
        board.paint_top(p, 1.0)
        board.paint_gauge(p, 100, 98, 1.0)
        board.paint_badge(p, 1, 3)
        board.paint(p, list(rows), 2, 1.0)
        p.end()
        return im

    def test_plate_file_is_used_when_present(self):
        d, board = dan.load(self.path), DanBoard({})
        board.set_dan(d)
        self.assertEqual(d.plate, "")
        own = self._shot(board).pixelColor(1118, 660)
        file = os.path.join(os.path.dirname(self.path), "Dan_Plate.png")
        im = QImage(400, 800, QImage.Format_ARGB32)
        im.fill(0)
        p = QPainter(im)
        p.fillRect(100, 50, 200, 700, QColor("#00ff00"))
        p.end()
        im.save(file)
        board.set_dan(d)
        got = self._shot(board)
        self.assertEqual(got.pixelColor(1118, 660), QColor("#00ff00"))
        self.assertNotEqual(own, QColor("#00ff00"))
        # まわりの余白は数えず、高さいっぱいに出す。
        self.assertEqual(got.pixelColor(1118, 374), QColor("#00ff00"))

    def test_broken_plate_falls_back(self):
        with open(os.path.join(os.path.dirname(self.path), "Dan_Plate.png"), "wb") as f:
            f.write(b"x")
        board = DanBoard({})
        board.set_dan(dan.load(self.path))
        self.assertIsNone(board._plate_pm)
        self._shot(board)

    def test_less_shows_what_is_left(self):
        row = Row("Miss", 7, True, value=2, grade=GOLD)
        self.assertEqual(row.shown(), (5, 5 / 7, RED))      # 途中は金にしない
        row.done = True
        self.assertEqual(row.shown()[2], GOLD)
        self.assertEqual(Row("Roll", 40, value=50, grade=GOLD).shown(), (50, 1.0, GOLD))

    def test_paints_every_kind_without_assets(self):
        board = DanBoard({})
        board.set_dan(dan.load(self.path))
        for kind in dan_board.TYPES:
            self._shot(board, [Row(kind, 1000000, False, True, 5, 0, False, [(1, 2, 0), (3, 2, 1)]),
                               Row(kind, 7, True, False, 9, 0)])


if __name__ == "__main__":
    unittest.main()
