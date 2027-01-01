"""段位道場の一覧と、段位を選ぶ画面。"""
import os
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import gui_support  # noqa: F401
from neotja import skin_cache
from neotja.player import dan_view
from neotja.player.host import PlayerHost
from test_dan import TJA, put


class DanFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("十段", "玄人", "達人"):
            put(self.tmp.name, "10 道場/%s/a.tja" % name, TJA.replace("十段", name))
        p = mock.patch.object(skin_cache, "find_system_dir", lambda cfg=None: (None, [], None))
        p.start()
        self.addCleanup(p.stop)
        self.cfg = {"master_volume": 0.0}
        self.host = PlayerHost(self.cfg, lambda: None)
        self.host._warm_timer.setInterval(10 ** 7)
        self.host.resize(1600, 900)
        self.host.show()
        self.host.on_shown()
        self.lib = self.host.library

    def tearDown(self):
        self.host.shutdown()
        self.host.close()

    def _wait(self):
        end = time.monotonic() + 10
        while self.lib._dan_finder is not None and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.app.processEvents()
        self.host.body._finish_now()

    def _open(self):
        self.host.home.chosen.emit("dans")
        self.lib.add_dan_folder_path(self.tmp.name)
        self._wait()
        row, = self.lib.dans_list.rows()
        row.opened.emit(row.path)
        self.host.body._finish_now()
        return self.host.dan_page

    def test_list_open_choose_and_back(self):
        page = self._open()
        self.assertIs(self.host.body.currentWidget(), page)
        self.assertEqual((self.host.lbl_page.text(), self.host.lbl_page.isHidden()),
                         ("道場", False))
        self.assertEqual([d.title for d in page.dans[1:]], ["十段", "玄人", "達人"])
        got = []
        page.chosen.connect(got.append)
        QTest.keyClick(page, Qt.Key_K)
        QTest.keyClick(page, Qt.Key_F)
        self.assertEqual([d.title for d in got], ["玄人"])
        for _ in range(2):
            QTest.keyClick(page, Qt.Key_D)
        self.assertIsNone(page.current())
        self.assertFalse(page.grab().isNull())
        QTest.keyClick(page, Qt.Key_J)
        self._wait()
        self.assertIs(self.host.body.currentWidget(), self.lib)
        self.assertEqual(self.lib.current_section(), "dans")
        self.assertTrue(self.host.lbl_page.isHidden())
        self.lib.pad_back()
        self.host.body._finish_now()
        self.assertIs(self.host.body.currentWidget(), self.host.home)

    def test_folder_stays_out_of_song_folders_and_can_be_removed(self):
        self._open()
        self.assertEqual(self.cfg["player_dan_folders"], [os.path.normpath(self.tmp.name)])
        self.assertFalse(self.cfg.get("player_folders"))
        self.lib.remove_dan_folder(self.cfg["player_dan_folders"][0])
        self._wait()
        self.assertEqual(self.lib.dan_sets, [])
        self.assertTrue(os.path.isdir(self.tmp.name))

    def test_mouse_moves_then_decides(self):
        page = self._open()
        page.grab()
        got = []
        page.chosen.connect(got.append)
        s = page._s()
        r = next(r for k, r in page._rects if k == 3)
        at = (r.center() * s).toPoint()
        at.setX(int(at.x() + (page.width() - 1920 * s) / 2))
        at.setY(int(at.y() - 92 * s))
        QTest.mouseClick(page, Qt.LeftButton, pos=at)
        self.assertEqual((page.index, got), (3, []))
        QTest.mouseClick(page, Qt.LeftButton, pos=at)
        self.assertEqual(len(got), 1)

    def test_colours_follow_rank(self):
        kinds = [dan_view.tab_kind(n) for n in
                 ("五級", "初段", "十段", "玄人", "達人", "外伝", "太鼓神")]
        self.assertEqual(kinds, [dan_view.AMBER, dan_view.TEAL, dan_view.REDS, dan_view.SILVER,
                                 dan_view.GOLDS, dan_view.BLACK, dan_view.CREAM])


if __name__ == "__main__":
    unittest.main()
