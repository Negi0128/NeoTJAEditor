"""段位の演奏: ふすまの時計・条件の数・画面への出し入れ。"""
import os
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage, QPainter, QPixmap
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
        self.assertEqual([round(dan_play.door(t), 2) for t in (0, 1, 3.3, 3.55, 9)], [0, 1, 1, 0, 0])
        self.assertTrue(.7 < dan_play.door(.2) < 1)
        self.assertEqual([dan_play.caption(t) for t in (0, 3.3, 4.5, 6.2)], [0, 0, 1, 0])

    def test_song_info_leaves_with_the_door_and_comes_with_the_music(self):
        stage = dan_play.DanStage(self.dan, "", 100, art={})

        def at(t, done=False):
            stage.elapsed, stage.song_done = t, done
            return round(stage.info(), 2)
        self.assertEqual([at(t) for t in (0, 3.4, 7.2, 7.45, 30)], [0, 0, 0, .5, 1])
        self.assertEqual([at(t, True) for t in (0, .5, 1, 30)], [1, .5, 0, 1])

    def test_going_over_a_limit_fails_the_whole_dan(self):
        screen, _pv = self._screen(True)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        play = screen.chart_preview.play_state()
        play.roll_hits = 99
        stage.past = [dict(stage.song_values(screen), bad=4)]
        play.bad = 2
        self.assertFalse(stage.failed(screen))      # 4+2 は 7 未満
        play.bad = 3
        self.assertTrue(stage.failed(screen))

    def test_end_kind_looks_at_every_song(self):
        screen, pv = self._screen(True)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        play, n = screen.chart_preview.play_state(), len(pv["notes"])
        self.assertEqual(stage.end_kind(screen), "failed")      # 1曲目: 連打を落とした
        stage.to_end = True
        self.assertIsNone(stage.end_kind(screen))               # 最後まで演奏する設定
        stage.to_end = False
        play.roll_hits = 99
        self.assertIsNone(stage.end_kind(screen))               # 途中の曲は、通れば何も出さない
        stage.part, stage.past = 1, [dict(stage.song_values(screen), good=n, rolls=99)]
        play.good, play.roll_hits = n, 99
        self.assertEqual(stage.end_kind(screen), "failed")      # 魂ゲージが足りない
        play._gauge_cap = play._gauge = 1e6
        self.assertEqual(stage.end_kind(screen), "donda")
        stage.past[0].update(good=n - 1, ok=1)
        self.assertEqual(stage.end_kind(screen), "fullcombo")
        stage.past[0].update(ok=0, bad=1)
        self.assertEqual(stage.end_kind(screen), "clear")
        stage.past[0]["rolls"] = 0                              # 前の曲で落とした条件も数える
        self.assertEqual(stage.end_kind(screen), "failed")

    def test_auto_adds_up_over_songs(self):
        screen, pv = self._screen(False)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        n = len(pv["notes"])
        stage.next_song(screen)
        self.assertEqual((stage.part, stage.carry["combo"], stage.carry["gauge"]), (1, n, n))
        # 太鼓の数字も、前の曲から続ける。
        drawn = []
        stage.carry["combo"] = 123
        screen._dan = stage
        with mock.patch.object(screen, "_draw_digits",
                               lambda _p, _s, v, **_k: drawn.append(v)), \
                mock.patch.dict(screen._skin, {k: QPixmap(440, 60) for k in (
                    "combo_white", "combo_silver", "combo_gold")}), \
                mock.patch.object(screen.chart_preview, "game_state", lambda: (0.0, 0, None)):
            screen.draw_combo_front(None)
        stage.carry["combo"] = n
        self.assertEqual(drawn, [123])
        self.assertEqual(stage.percent(screen, 1e9), min(100, 2 * n * stage.gauge.rank // 100))

    def test_old_conditions_fade_out(self):
        """曲が替わると、曲ごとの条件だけ、前の曲の見た目から溶けて替わる。"""
        screen, _pv = self._screen(False)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        now, got = [0.0], []
        stage.clock = lambda: now[0]
        stage.board.paint = lambda _p, _rows, part, _t, old: got.append(
            (part, old and (old[2], round(old[3], 6))))
        stage.paint_board(screen, None, 0.0)
        stage.next_song(screen)
        for now[0] in (5.0, 5.0 + dan_play.ROWS / 2, 6.0):     # 読む時間は数えない
            stage.paint_board(screen, None, 0.0)
        self.assertEqual(got, [(0, None), (1, (0, 1.0)), (1, (0, 0.5)), (1, None)])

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

    def test_long_title_is_whole_and_count_stays_without_genre(self):
        """長い曲名の先頭が切れない。ジャンルが無い曲は「n曲目」が消えない。"""
        screen, _pv = self._screen(False)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        stage.info = lambda: 1.0

        def shot(title, genre, at):
            screen._title, screen._genre, stage.clock = title, genre, lambda: at
            im = QImage(1280, 120, QImage.Format_ARGB32_Premultiplied)
            im.fill(0)
            p = QPainter(im)
            stage.paint_badge(screen, p)
            p.end()
            return im

        def left(im):
            return next(x for x in range(1280)
                        if any(im.pixelColor(x, y).alpha() for y in range(70)))
        # 範囲の端で切れていれば、絵は焼いた範囲の左端ちょうどから始まる。
        self.assertTrue(dan_play.TITLE_AREA.x() + 2 < left(shot("長い曲名" * 12, "", 0)) < 500)
        self.assertEqual(shot("あ", "", 0.5), shot("あ", "", 3.0))
        self.assertEqual(shot("あ", "  ", 0.5), shot("あ", "", 3.0))
        self.assertNotEqual(shot("あ", "アニメ", 0.5), shot("あ", "アニメ", 3.0))

    def test_screen_returns_to_normal(self):
        screen, _pv = self._screen(False)
        before = self._shot(screen, 1.0)
        stage = dan_play.DanStage(self.dan, "", 100, art={})
        screen.set_dan(stage)
        stage.elapsed = 2.0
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
        heard = []
        host.sounds.play = heard.append
        cfg = host.cfg
        cfg.update(player_opt_speed=2.0, player_opt_abekobe=True)   # 段位でも全部のオプションが効く
        self.addCleanup(cfg.update, player_opt_speed=1.0, player_opt_abekobe=False)
        host.start_dan(self.dan)
        host.body._finish_now()
        ses = host._dan
        ses.run()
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
        self.assertEqual((calls, heard), (["ready", "play"], ["dan_door", "menu"]))
        screen, stage, play = core.dock.game_screen, ses.stage, core.dock.chart_preview.play_state()
        self.assertIs(screen._dan, stage)
        self.assertEqual(core.dock._last_preview_data["option_icons"][:2], ["Speed/20", "Mirror"])
        # 1曲目を終える: 曲ごとの条件(連打)は足りていて、コンボが続いている。
        play.combo = play.max_combo = play.song_max_combo = 5
        play.score, play._gauge, play.roll_hits, play.ok = 1000, 0.5, 26, 2
        host.on_play_finished()
        self.assertEqual((ses._closing, ses._ending, stage.song_done), (True, None, True))
        ses._last = time.perf_counter() - dan_play.SWITCH
        ses._tick()
        self.assertEqual((ses.part, stage.part, ses.playing), (1, 1, False))
        nxt = core.dock.chart_preview.play_state()
        self.assertIsNot(nxt, play)
        self.assertEqual((nxt.combo, nxt.score, nxt.gauge_hits(), nxt.ok), (5, 1000, 0.5, 0))
        self.assertEqual(screen._title, self.dan.songs[1].title)
        miss, roll = stage.rows(screen, 0)
        self.assertEqual((roll.value, roll.red, roll.done), (0, 30, False))
        self.assertEqual(roll.past, [(26, 25, 1)])
        # 最後の曲: ふすまは閉まらず、演出を見せてから段位を選ぶ画面へ。
        ses.playing, stage.elapsed = True, 20.0
        self.assertEqual(stage.end_kind(screen), "failed")      # 連打が足りない
        self.assertTrue(screen._end_effect_on())
        ses.song_over()
        self.assertLessEqual(set(heard), {"dan_door", "menu"})  # 条件を落としても音は鳴らさない
        self.assertEqual((ses._closing, stage.all_done, dan_play.door(stage.elapsed)),
                         (False, True, 0))
        ses._last = time.perf_counter() - dan_play.ENDING - .1
        ses._tick()
        host.body._finish_now()
        page = host.dan_result
        self.assertIsNone(host._core.dock.game_screen._dan)
        self.assertIs(host.body.currentWidget(), page)
        self.assertEqual([len(page.result["songs"]), page.result["seal"]], [2, (0, 0)])
        self.assertEqual([r and r.value for r in page.result["rows"][1]], [26, 0])
        self.assertEqual(host.dan_records.get(self.dan)["best"]["Roll"], [26, 0])
        page.back_requested.emit()
        host.body._finish_now()
        self.assertIs(host.body.currentWidget(), host.dan_page)
        self.assertEqual((host._dan, screen._dan), (None, None))
        self.assertNotIn("player_last_file", {k for k, v in cfg.items() if v == self.dan.path})


if __name__ == "__main__":
    unittest.main()
