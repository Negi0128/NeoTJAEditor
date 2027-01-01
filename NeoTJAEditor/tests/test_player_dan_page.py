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
        # ここで見るのは始まる手前まで(演奏は test_player_dan_play)。
        self.host.start_dan = self.host.dan_started.emit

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

    def test_unreadable_dan_shows_why_and_cannot_be_chosen(self):
        put(self.tmp.name, "10 道場/21,/dani.json", "{}")
        page = self._open()
        self.assertEqual([d.title for d in page.dans[1:]], ["十段", "玄人", "達人", "21"])
        row, = self.lib.dans_list.rows()
        self.assertEqual((row.count, row.failed), (3, 1))
        page.select(4)
        got, sounds = [], []
        page.chosen.connect(got.append)
        page.back_requested.connect(lambda: got.append("back"))
        page.sound_requested.connect(sounds.append)
        QTest.keyClick(page, Qt.Key_F)
        self.assertEqual((got, sounds, page.current()), ([], ["error"], None))
        self.assertFalse(page.grab().isNull())
        self.assertIs(self.host.body.currentWidget(), page)

    def test_back_row_of_the_list_goes_home(self):
        self._open()
        self.host.dan_page.go_back()
        self._wait()
        self.lib.dans_list.back.opened.emit()
        self.host.body._finish_now()
        self.assertIs(self.host.body.currentWidget(), self.host.home)

    def test_play_menu_and_options(self):
        page, menu, opts = self._open(), self.host.dan_menu, self.host.dan_options
        QTest.keyClick(page, Qt.Key_F)
        self.assertEqual((menu.title, [t for _k, t in menu.items]),
                         ("十段を演奏します", ["演奏する", "演奏しない", "演奏オプション", "その他"]))
        self.assertFalse(menu.grab().isNull())
        QTest.keyClick(menu, Qt.Key_K)
        QTest.keyClick(menu, Qt.Key_F)                      # 演奏しない
        self.assertTrue(menu.isHidden())
        QTest.keyClick(page, Qt.Key_F)
        for k in (Qt.Key_K, Qt.Key_K, Qt.Key_F):
            QTest.keyClick(menu, k)
        self.assertTrue(opts.isVisible())
        self.assertEqual([i.text for i in opts.items], ["オート", "はやさ", "ドロン", "あべこべ", "ランダム",
                                                          "クリアボイス", "戻る"])
        for k in (Qt.Key_K, Qt.Key_K, Qt.Key_F, Qt.Key_K, Qt.Key_F, Qt.Key_Escape):
            QTest.keyClick(opts, k)
        self.assertTrue(self.cfg["player_opt_doron"])
        self.assertTrue(self.cfg["player_opt_abekobe"])
        self.assertTrue(menu.isVisible())                   # 閉じると演奏の板へ
        self.assertEqual((menu.index, menu.badges), (2, ["Doron", "Mirror", "Auto"]))

    def test_caption_block(self):
        put(self.tmp.name, "10 道場/99 外伝/a.tja", TJA.replace("十段", "夏の特別段位"))
        page = self._open()
        page.move_to(4)
        dan = page.current()
        self.assertEqual((dan.title, dan.caption), ("外伝", "夏の特別段位"))
        page._timer.stop()
        shown = page.grab().toImage()
        dan.caption = ""
        page.refresh()
        self.assertNotEqual(shown, page.grab().toImage())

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

    def _png(self, name="p.png"):
        from PySide6.QtGui import QImage
        im = QImage(20, 40, QImage.Format_ARGB32)
        im.fill(0xff00ff00)
        path = os.path.join(self.tmp.name, name)
        im.save(path)
        return path

    def _ask(self, path):
        p = mock.patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", lambda *a: (path, ""))
        p.start()
        self.addCleanup(p.stop)

    def test_moves_smoothly(self):
        """札の枠は隣へ滑り、お題は丸ごと横へ流れる。隣は先に焼いてある。"""
        page = self._open()
        now = [0.0]
        page._clock = lambda: now[0]
        page.grab()
        while page._next_bake() is not None:
            page._bake_ahead()
        page.select(0)
        with mock.patch.object(page, "_layer") as bake:
            page.move_to(1)
            page.grab()                             # ここから動き出す
            now[0] = .05
            page.grab()
            self.assertTrue(0 < page._pos < 1)
            self.assertTrue(0 < page._x < 1)
            page.move_to(0)                         # 途中で戻っても、その場から
            self.assertEqual(page._was, page._x)
            self.assertTrue(0 < page._from < 1)
            page.grab()
            now[0] = 1.0
            page._tick()
            page.grab()
        bake.assert_not_called()
        self.assertEqual((page._pos, page._timer.isActive()), (0, False))
        page.move_by(-1)                            # 端から反対側へ回っても、押した向きへ
        self.assertEqual((page.index, page._strip), (len(page.dans) - 1, {0: 0, -1: page.index}))

    def _start(self, page):
        """段位を決めて、板の「演奏」を選ぶ。"""
        QTest.keyClick(page, Qt.Key_F)
        QTest.keyClick(self.host.dan_menu, Qt.Key_F)

    def test_warns_before_a_dan_without_plate(self):
        page, got = self._open(), []
        self.host.dan_started.connect(got.append)
        warn = self.host.plate_warning
        self._start(page)
        self.assertEqual((warn.isVisible(), warn.name, got), (True, "十段", []))
        self.assertFalse(warn.grab().isNull())
        QTest.keyClick(warn, Qt.Key_Escape)                 # 戻る
        self.assertEqual((warn.isVisible(), got), (False, []))
        self._start(page)
        QTest.keyClick(warn, Qt.Key_K)
        QTest.keyClick(warn, Qt.Key_J)                      # このまま始める
        self.assertEqual([d.title for d in got], ["十段"])

    def test_pick_from_warning(self):
        page, got = self._open(), []
        self.host.dan_started.connect(got.append)
        warn = self.host.plate_warning
        self._start(page)
        self._ask("")                                       # 取り消し
        QTest.keyClick(warn, Qt.Key_F)
        self.assertEqual((warn.isVisible(), got), (True, []))
        self._ask(os.path.join(self.tmp.name, "10 道場", "十段", "a.tja"))
        QTest.keyClick(warn, Qt.Key_F)                      # 画像ではない
        self.assertEqual((warn.broken, got), (True, []))
        path = self._png()
        self._ask(path)
        QTest.keyClick(warn, Qt.Key_F)
        self.assertEqual(len(got), 1)
        self.assertEqual(self.cfg["player_dan_plates"], {"十段": os.path.normpath(path)})
        self._start(page)                      # もう警告しない
        self.assertEqual((warn.isVisible(), len(got)), (False, 2))
        os.remove(path)
        self._start(page)                      # 消えたら、また知らせる
        self.assertTrue(warn.isVisible())

    def test_plate_in_dan_folder_needs_no_warning(self):
        page, got = self._open(), []
        self.host.dan_started.connect(got.append)
        self._png("10 道場/十段/Dan_Plate.png")
        self._start(page)
        self.assertEqual((self.host.plate_warning.isVisible(), len(got)), (False, 1))

    def test_setting_only_on_dan_page(self):
        panel = self.host.drawer.panel
        page = self._open()
        self.host.toggle_settings()
        self.assertIn("十段", panel.btn_plate.text())
        self.assertIn(panel.sw_dan_end, panel.rows())
        self.assertEqual((panel.btn_plate.isHidden(), panel.btn_plate_off.isHidden()),
                         (False, True))
        self._ask(self._png())
        panel.btn_plate.click()
        self.assertFalse(panel.btn_plate_off.isHidden())
        panel.btn_plate_off.click()
        self.assertEqual(self.cfg["player_dan_plates"], {})
        self.assertTrue(panel.btn_plate_off.isHidden())
        self.host.drawer.drop()
        page.go_back()
        self._wait()
        self.host.toggle_settings()
        self.assertTrue(panel.btn_plate.isHidden())
        self.assertTrue(panel.sw_dan_end.isHidden())     # 段位のとき以外は出さない
        self.assertTrue(self.host.home.settings.sw_dan_end.isHidden())

    def test_colours_follow_rank(self):
        kinds = [dan_view.tab_kind(n) for n in
                 ("五級", "初段", "十段", "玄人", "達人", "外伝", "太鼓神")]
        self.assertEqual(kinds, [dan_view.AMBER, dan_view.TEAL, dan_view.REDS, dan_view.SILVER,
                                 dan_view.GOLDS, dan_view.BLACK, dan_view.CREAM])


if __name__ == "__main__":
    unittest.main()
