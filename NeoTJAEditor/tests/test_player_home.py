"""Player の入口(player/home.py): 送る・決める・設定・戻る先。"""
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import gui_support  # noqa: F401
from neotja.player.home import ITEMS, HomePage
from neotja.player.host import PlayerHost


class HomeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.h = HomePage({})
        self.h.resize(1600, 823)
        self.h.show()
        self.sounds, self.got = [], []
        self.h.sound_requested.connect(self.sounds.append)
        self.h.chosen.connect(self.got.append)

    def tearDown(self):
        self.h.close()

    def test_keys_wrap_and_decide(self):
        QTest.keyClick(self.h, Qt.Key_D)
        self.assertEqual(self.h.current(), "back")
        QTest.keyClick(self.h, Qt.Key_J)
        self.assertEqual(self.got, ["back"])
        self.assertEqual(self.sounds, ["ka", "back"])
        for _ in range(len(ITEMS)):
            QTest.keyClick(self.h, Qt.Key_K)
        self.assertEqual(self.h.current(), "back")
        QTest.keyClick(self.h, Qt.Key_Right)
        QTest.keyClick(self.h, Qt.Key_F)
        self.assertEqual(self.got, ["back", "open"])

    def test_move_starts_softly_and_never_overshoots(self):
        self.h.move_by(1)
        self.h._move.stop()
        seen = [0.0]
        for _ in range(60):
            self.h.step(0.01)
            seen.append(self.h._pos)
        self.assertEqual(seen, sorted(seen))
        self.assertLessEqual(seen[-1], 1.0)
        self.assertLess(seen[1], seen[5] - seen[4])     # 動き出しはゆっくり
        self.assertGreater(seen[40], 0.95)              # 0.4 秒でほぼ着く

    def test_mouse_side_card_moves_then_middle_decides(self):
        off, path = next(c for c in self.h._cards() if round(c[0]) == 1)
        QTest.mouseClick(self.h, Qt.LeftButton, pos=path.boundingRect().center().toPoint())
        self.assertEqual((self.h.current(), self.got), ("recent", []))
        self.h.step(5.0)
        self.assertEqual(self.h._pos, 1.0)
        mid = QPointF(self.h.width() / 2, self.h.height() * .4).toPoint()
        QTest.mouseClick(self.h, Qt.LeftButton, pos=mid)
        self.assertEqual(self.got, ["recent"])

    def test_settings_open_and_close_with_drum_keys(self):
        while self.h.current() != "settings":
            self.h.move_by(1)
        QTest.keyClick(self.h, Qt.Key_F)
        self.assertTrue(self.h.settings_open())
        self.assertNotIn(self.h.settings.btn_art, self.h.settings.rows())
        before = self.h.index
        QTest.keyClick(self.app.focusWidget() or self.h.settings, Qt.Key_K)
        self.assertEqual(self.h.index, before)
        self.h.settings.closed.emit()
        self.h._anim.setCurrentTime(1000)
        self.assertFalse(self.h.settings.isVisible())


class HostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tja = os.path.join(self.tmp.name, "a.tja")
        with open(self.tja, "w", encoding="utf-8") as f:
            f.write("TITLE:a\nBPM:120\nCOURSE:Oni\nLEVEL:5\n#START\n1111,\n#END\n")
        self.cfg = {"master_volume": 0.0}
        self.host = PlayerHost(self.cfg, lambda: None)
        self.host._warm_timer.setInterval(10 ** 7)
        self.host.resize(1600, 900)
        self.host.show()
        self.host.on_shown()

    def tearDown(self):
        self.host.shutdown()
        self.host.close()
        self.tmp.cleanup()

    def _done(self):
        self.host.body._finish_now()

    def test_starts_at_home_and_back_returns_there(self):
        h = self.host
        self.assertIs(h.body.currentWidget(), h.home)
        self.assertFalse(h.library.search_box.isVisible())
        for kind in ("recent", "saved", "playlists"):
            h.home.chosen.emit(kind)
            self._done()
            self.assertIs(h.body.currentWidget(), h.library)
            self.assertEqual(h.library.current_section(), kind)
            h.library.pad_back()
            self._done()
            self.assertIs(h.body.currentWidget(), h.home)

    def test_folder_without_folders_points_at_add_button(self):
        self.host.home.chosen.emit("folder")
        self._done()
        self.assertIs(self.host.body.currentWidget(), self.host.library)
        self.assertTrue(self.host.library._on_side)

    def test_f1_settings_on_other_screens(self):
        h = self.host
        h.toggle_settings()                     # 入口: 入口の設定
        self.assertTrue(h.home.settings_open())
        h.toggle_settings()
        self.assertFalse(h.home.settings_open())
        QTest.qWait(200)
        h.enter_section('recent')
        h.toggle_settings()
        QTest.qWait(200)
        self.assertTrue(h.drawer.is_open())
        pn = h.drawer.panel
        self.assertEqual(h.drawer.geometry(), h.body.rect())
        self.assertNotIn(pn.btn_art, pn.rows())
        # 下の一覧へキーが届かない。
        with mock.patch.object(h.library, 'pad_key') as under:
            QTest.keyClick(pn, Qt.Key_K)
            QTest.keyClick(pn, Qt.Key_Right)
            under.assert_not_called()
        pn.changed.emit('player_auto', False)
        self.assertIs(self.cfg['player_auto'], False)
        h.toggle_settings()
        QTest.qWait(250)
        self.assertFalse(h.drawer.isVisible())
        # 画面が替わったら残さない。曲名表示と演奏中は開かない。
        h.toggle_settings()
        h._set_page(h.results)
        self.assertFalse(h.drawer.isVisible())
        for page in (h.intro, h.play_page):
            h._set_page(page)
            h.toggle_settings()
            self.assertFalse(h.drawer.isVisible())

    def test_opened_song_returns_to_home(self):
        h = self.host
        with mock.patch("neotja.player.library_view.QFileDialog.getOpenFileName",
                        return_value=(self.tja, "")):
            h.home.chosen.emit("open")
        self._done()
        self.assertIs(h.body.currentWidget(), h.opened)
        h._opened_back()
        self._done()
        self.assertIs(h.body.currentWidget(), h.home)

    def test_back_card_leaves_player_and_setting_is_saved(self):
        left = []
        self.host.back_requested.connect(lambda: left.append(1))
        self.host.home.chosen.emit("back")
        self.assertEqual(left, [1])
        self.host.home.settings.changed.emit("player_auto", False)
        self.assertIs(self.cfg["player_auto"], False)


if __name__ == "__main__":
    unittest.main()
