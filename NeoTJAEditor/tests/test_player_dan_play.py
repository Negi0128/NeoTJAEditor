"""段位の演奏: ふすまの時計・条件の数・画面への出し入れ。"""
import os
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

import gui_support  # noqa: F401
from neotja import settings
from neotja.chart_preview_widget import ChartPreviewWidget
from neotja.constants import KIND_DON
from neotja.game_screen import GameScreenWidget
from neotja.player import dan, dan_play
from neotja.player.pause_menu import PauseMenu
from neotja.player.play_state import PlayState
from neotja.tja_analyzer import TJACourseAnalyzer
from test_dan import TJA, put


class DanPlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dan = dan.load(put(self.tmp.name, "a/十段.tja", TJA))

    def test_door_and_caption(self):
        self.assertEqual([dan_play.door(t) for t in (0, 2.3, 2.55, 9)], [1, 1, 0, 0])
        self.assertEqual([dan_play.caption(t) for t in (0, 2.3, 3.5, 5.2)], [0, 0, 1, 0])

    def test_song_text_points_at_the_audio(self):
        song = self.dan.songs[0]
        song.wave = r"C:\x\1\g<0>.ogg"          # 置き換えの記号に読まれない
        self.assertIn("WAVE:C:\\x\\1\\g<0>.ogg\n", dan_play.song_text(song))

    def _screen(self, play):
        song = self.dan.songs[0]
        pv = TJACourseAnalyzer(settings.default_settings()).build_preview_timeline(
            song.text, None, song.course)
        cp = ChartPreviewWidget()
        cp.set_preview_data(pv)
        if play:
            cp.set_play_state(PlayState(pv))
        screen = GameScreenWidget(cp, compact=False)
        screen.set_chart(pv, song.course)
        self.addCleanup(screen.deleteLater)
        return screen, pv

    def _shot(self, screen, t):
        screen.chart_preview.set_render_time(t)
        im = QImage(1280, 720, QImage.Format_RGB32)
        p = QPainter(im)
        screen.paint_screen(p)
        p.end()
        return im

    def test_counts_follow_hits(self):
        screen, pv = self._screen(True)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        play = screen.chart_preview.play_state()
        t = pv["notes"][0][0]
        play.press(t + .05, KIND_DON)               # 可
        play.advance(pv["notes"][-1][0] + 1)        # 残りは見送り
        miss, roll = stage.rows(screen, t + 1)
        self.assertEqual((miss.kind, miss.red, miss.value, miss.less), ("Miss", 7, len(pv["notes"]) - 1, True))
        self.assertEqual((roll.kind, roll.red, roll.value, roll.grade), ("Roll", 25, 0, 0))
        play.roll_hits = 35
        self.assertEqual(stage.rows(screen, t + 1)[1].grade, 2)

    def test_screen_returns_to_normal(self):
        screen, _pv = self._screen(False)
        before = self._shot(screen, 1.0)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        screen.set_dan(stage)
        shut = self._shot(screen, 1.0)
        stage.elapsed = 9.0
        opened = self._shot(screen, 1.0)
        self.assertNotEqual(shut.pixelColor(700, 260), opened.pixelColor(700, 260))
        self.assertNotEqual(before.pixelColor(700, 600), shut.pixelColor(700, 600))
        screen.set_dan(None)
        after = self._shot(screen, 1.0)
        self.assertEqual(before.pixelColor(700, 600), after.pixelColor(700, 600))
        self.assertEqual(before.pixelColor(900, 100), after.pixelColor(900, 100))

    def test_pause_menu_has_no_detail(self):
        menu = PauseMenu()
        menu.set_dan_mode(True)
        self.assertEqual(menu.keys(), ["resume", "restart", "library"])
        menu.set_dan_mode(False)
        self.assertEqual(menu.keys(), ["resume", "restart", "detail", "library"])
        self.assertFalse(menu.item("detail").isHidden())

    def test_session_runs_from_shut_door_to_music_and_back(self):
        from neotja.player.host import PlayerHost
        for n in ("1.ogg", "2.ogg"):
            put(self.tmp.name, "a/" + n, "")
        cfg = dict(settings.default_settings(), master_volume=0.0, player_auto=False)
        host = PlayerHost(cfg, lambda: None)
        self.addCleanup(host.close)
        self.addCleanup(host.shutdown)
        host.resize(1280, 720)
        host.show()
        calls = []
        core = host._ensure_core()
        core.chart_ready = lambda: bool(calls)
        core.play_chart = lambda at=0.0: calls.append("play")
        host.dan_page.set_dans(dan.DanSet("x", self.tmp.name, [self.dan]))
        host.start_dan(self.dan)
        host.body._finish_now()
        ses = host._dan
        self.assertIs(host.body.currentWidget(), host.play_page)
        ses._last = time.perf_counter() - 5
        ses._tick()
        self.assertEqual(dan_play.door(ses.stage.elapsed), 1)     # 音源を待っている
        calls.append("ready")
        host.open_pause_menu()
        self.assertFalse(ses._timer.isActive())
        host._on_menu("resume")
        self.assertTrue(ses._timer.isActive())
        for _ in range(2):
            ses._last = time.perf_counter() - 20
            ses._tick()
            if ses.playing:
                break
        self.assertEqual(calls, ["ready", "play"])
        screen = core.dock.game_screen
        self.assertIs(screen._dan, ses.stage)
        host.on_play_finished()
        host.body._finish_now()
        self.assertIs(host.body.currentWidget(), host.dan_page)
        self.assertEqual((host._dan, screen._dan), (None, None))
        self.assertNotIn("player_last_file", {k for k, v in cfg.items() if v == self.dan.path})


if __name__ == "__main__":
    unittest.main()
