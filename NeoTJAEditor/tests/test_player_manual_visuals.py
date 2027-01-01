"""自分で叩くときの見え方と、Player の設定の保存・印の使い回し。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gui_support  # noqa: F401
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from neotja import settings
from neotja.chart_preview_widget import ChartPreviewWidget
from neotja.constants import KIND_DON
from neotja.player.play_state import PlayState
from neotja.tja_analyzer import TJACourseAnalyzer

HEAD = "TITLE:t\nBPM:120\nOFFSET:0\nCOURSE:Oni\nLEVEL:1\nBALLOON:20,20\n#START\n"


class ManualVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _lane(self, body):
        pv = TJACourseAnalyzer(settings.default_settings()).build_preview_timeline(
            HEAD + body + "\n#END\n", None, "Oni")
        cp = ChartPreviewWidget()
        self.addCleanup(cp.deleteLater)
        cp._ensure_skin()
        cp._hide_balloon_sprite = cp._hide_hit_fly = True    # Player の画面と同じ
        cp._skin_balloon_seq = [None] * 6
        cp.set_preview_data(pv)
        st = PlayState(pv)
        cp.set_play_state(st)
        return cp, st

    def _paint(self, cp, t):
        """(顔の風船の x, 流れる音符の x, 文字の数)。"""
        cp.set_render_time(t)
        faces, notes, words = [], [], []
        im = QImage(1400, 300, QImage.Format_ARGB32_Premultiplied)
        p = QPainter(im)
        try:
            with mock.patch.object(cp, "_draw_balloon_note", lambda _p, x, _y: faces.append(x)), \
                    mock.patch.object(cp, "_draw_note", lambda _p, x, *_a: notes.append(x)), \
                    mock.patch.object(cp, "_se_scaled", lambda label, *_a: words.append(label)):
                cp.paint_lane(p)
        finally:
            p.end()
        return faces, notes, len(words)

    def test_next_balloon_stays_while_hitting_the_first(self):
        cp, st = self._lane("7008000070080000,")
        a, b = (s.start for s in st._spans)
        self.assertEqual(len(self._paint(cp, a - 0.05)[0]), 2)
        st.press(a + 0.01, KIND_DON)
        faces = self._paint(cp, a + 0.02)[0]
        self.assertEqual(len(faces), 1)                     # 叩いているほうは画面側が描く
        self.assertGreater(faces[0], cp.JUDGE_X)
        self.assertGreater(b, a + 0.02)

    def test_note_hit_early_goes_away_at_once(self):
        cp, st = self._lane("1111,")
        t = st._times[1]
        st.advance(t - 0.02)
        before = self._paint(cp, t - 0.02)
        st.press(t - 0.02, KIND_DON)
        after = self._paint(cp, t - 0.015)
        self.assertEqual((len(before[1]) - len(after[1]), before[2] - after[2]), (1, 1))

    def test_lag_moves_the_judgement_not_the_picture(self):
        for lag in (0.03, -0.03):
            cp, st = self._lane("1111,")
            cp.input_lag_sec = lag
            t = st._times[0]
            cp.set_render_time(t + lag)
            with mock.patch.object(cp, "_current_chart_time", lambda: t + lag):
                cp._queue_press(KIND_DON, 1)
            now = t + lag + 0.01
            self.assertAlmostEqual(st.hit_offsets[0], 0.0)           # 判定は引いた時刻
            self.assertEqual(st.good, 1)
            self.assertAlmostEqual(cp.recent_hits(now, 1)[0][0], 0.01)  # 絵は押した時刻
            self.assertAlmostEqual(cp.recent_drum_hits(now, 1)[0][0], 0.01)
            self.assertAlmostEqual(cp._splash_hit(now)[0], 0.01)
            self.assertAlmostEqual(st.gains_in(-9, 9)[0][0], t + lag)

    def test_late_hits_count_with_a_big_lag(self):
        """インプットラグが大きくても、判定の幅は同じ(先に見送りにならない)。"""
        for lag in (0.0, 0.05, 0.12, 0.2, -0.05):
            for off, want in ((0.0, "good"), (0.07, "ok"), (0.15, None)):
                cp, st = self._lane("1111,")
                cp.input_lag_sec = lag
                real = st._times[0] + lag + off
                for now in (real - 0.02, real):
                    with mock.patch.object(cp, "_current_chart_time", lambda: now):
                        cp._read_game_state()
                with mock.patch.object(cp, "_current_chart_time", lambda: real):
                    cp._queue_press(KIND_DON, 0)
                self.assertEqual((lag, off, st.good, st.ok, st.bad),
                                 (lag, off, want == "good", want == "ok", want is None))


class SettingsTests(unittest.TestCase):
    def test_player_settings_survive_a_restart(self):
        path = Path(tempfile.mkdtemp()) / "settings.json"
        want = {"player_auto": False, "player_show_fps": True,
                "player_input_lag": -12, "player_global_offset": 7}
        with mock.patch.object(settings, "settings_path", lambda: path), \
                mock.patch.object(settings, "_fallback_settings_path", lambda: path), \
                mock.patch.object(settings, "_BASELINE", None):
            cfg = settings.load_settings()
            cfg.update(want)
            self.assertTrue(settings.save_settings(cfg))
            settings._BASELINE = None
            got = settings.load_settings()
        self.assertEqual({k: got.get(k) for k in want}, want)

    def test_every_panel_setting_is_kept(self):
        """設定パネルと演奏オプションの項目は、どれも保存の一覧に載っている。"""
        from neotja.player import play_options
        from neotja.player.difficulty import SettingsPanel
        keys = [o[0] for o in play_options.ITEMS] + list(SettingsPanel.DEFAULT_OFF)
        for name in ("ROWS", "NUMBERS", "AUDIO_ROWS"):
            keys += [o[0] for o in getattr(SettingsPanel, name)]
        base = settings.default_settings()
        for k in keys:
            self.assertIn(k, settings._SETTINGS_KEYS)
            self.assertIn(k, base)

    def test_icons_are_read_once_until_the_file_changes(self):
        from neotja.player import difficulty
        root = Path(tempfile.mkdtemp())
        (root / "ModeSymbol").mkdir()
        f = root / "ModeSymbol" / "Auto.png"
        im = QImage(4, 4, QImage.Format_ARGB32)
        im.fill(0xff00ff00)
        im.save(str(f))
        reads, real = [], difficulty.QPixmap
        with mock.patch.object(difficulty.settings_mod, "skin_dir", lambda: root), \
                mock.patch.object(difficulty, "QPixmap", lambda p: reads.append(p) or real(p)):
            self.assertIsNone(difficulty.option_icon("Doron"))
            for _ in range(3):
                self.assertEqual(difficulty.option_icon("Auto").width(), 4)
            self.assertEqual(len(reads), 1)
            os.utime(f, ns=(1, 1))
            difficulty.option_icon("Auto")
            self.assertEqual(len(reads), 2)


if __name__ == "__main__":
    unittest.main()
