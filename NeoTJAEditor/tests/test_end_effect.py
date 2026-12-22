"""曲の終わりの演出(end_effect)と、ゲーム画面からの呼び出し。"""
import os
import tempfile
import time
import types
import unittest
from unittest import mock

from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from neotja import end_effect, skin_map
from neotja import game_screen as gs_mod

_app = QApplication.instance() or QApplication([])


def _dummy_art():
    """絵の中身は問わない(大きさだけそれらしい)。"""
    def pm(w, h):
        p = QPixmap(w, h)
        p.fill(QColor(200, 150, 50, 255))
        return p
    art = {k: pm(1280, 720) if k == "gold" else pm(906, 336) for k in end_effect.ART}
    art["fc"] = [pm(950, 320)] * 4
    art["failed"] = [pm(600, 230)] * 4
    art["paper_in"] = [pm(214, 175)] * 3
    art["paper_loop"] = [pm(214, 175)] * 2
    return art


class SkinMapTest(unittest.TestCase):
    def test_every_asset_is_extracted_from_tnde(self):
        for rel in list(end_effect.ART.values()) + list(end_effect.SOUND.values()):
            self.assertIsNotNone(skin_map.lookup(rel), rel)
        for pat, n in (end_effect.PAPER_IN, end_effect.PAPER_LOOP,
                       end_effect.FC_FRAMES, end_effect.FAILED_FRAMES):
            for i in range(n):
                self.assertIsNotNone(skin_map.lookup(pat % i), pat % i)


class DrawTest(unittest.TestCase):
    def test_draws_whole_timeline_without_error(self):
        art = _dummy_art()
        img = QImage(1280, 720, QImage.Format_RGB32)
        for i in range(0, int(end_effect.DURATION * 30) + 60, 3):
            img.fill(0)
            p = QPainter(img)
            end_effect.draw_donda(p, art, i / 30.0)
            end_effect.draw_fullcombo(p, art, i / 30.0)
            end_effect.draw_clear(p, art, i / 30.0)
            end_effect.draw_failed(p, art, i / 30.0)
            p.end()

    def test_failed_text_tilts_once_and_stays(self):
        """文字は「かこっ」で2段に傾き、そのまま止まる。"""
        art = _dummy_art()
        loop = art["failed_loop"] = QPixmap(600, 450)
        rows = []
        p = mock.Mock()
        p.drawPixmap.side_effect = lambda dst, pm, src: rows.append(
            int(src.y()) // 150 if pm is loop else 0)
        for k in (0, 25, 69, 70, 71, 72, 300):
            end_effect.draw_failed(p, art, (k + 0.5) / 30.0)
        self.assertEqual(rows, [0, 0, 0, 1, 2, 2, 2])

    def test_missing_art_is_not_ready(self):
        self.assertFalse(end_effect.ready({}))
        self.assertTrue(end_effect.ready(_dummy_art()))


class PreloadTest(unittest.TestCase):
    """絵は曲の終わりぎわではなく、先に裏で読む(初回だけ止まるのを防ぐ)。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.skin = tmp.name
        rels = list(end_effect.ART.values())
        for pat, n in (end_effect.PAPER_IN, end_effect.PAPER_LOOP,
                       end_effect.FC_FRAMES, end_effect.FAILED_FRAMES):
            rels += [pat % i for i in range(n)]
        for rel in rels:
            path = os.path.join(self.skin, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            img = QImage(8, 8, QImage.Format_ARGB32)
            img.fill(QColor(200, 150, 50, 255))
            img.save(path)

    def _wait(self):
        end = time.time() + 10
        while end_effect.loading(self.skin) and time.time() < end:
            _app.processEvents()

    def test_preload_reads_in_background_and_only_what_auto_needs(self):
        end_effect.preload(self.skin)
        self.assertIsNone(end_effect.cached(self.skin))     # 待たせない
        self._wait()
        art = end_effect.cached(self.skin)
        self.assertTrue(end_effect.ready(art, "donda"))
        self.assertIsInstance(art["gold"], QPixmap)
        self.assertIsInstance(art["paper_in"][0], QPixmap)
        self.assertIsInstance(art["donda_letters"][0][0][0], QPixmap)
        self.assertNotIn("fc", art)
        self.assertIsNone(end_effect.cached(self.skin, "fullcombo"))
        end_effect.preload(self.skin, "play")
        self._wait()
        for kind in ("fullcombo", "failed"):
            self.assertTrue(end_effect.ready(end_effect.cached(self.skin, kind), kind))

    def test_load_takes_over_unfinished_preload(self):
        end_effect.preload(self.skin)
        art = end_effect.load_cached(self.skin)
        self.assertTrue(end_effect.ready(art, "donda"))
        self.assertIsInstance(art["paper_loop"][-1], QPixmap)
        self.assertFalse(end_effect.loading(self.skin))
        _app.processEvents()                # あとから届く finished で壊れない
        self.assertIs(end_effect.load_cached(self.skin), art)

    def test_missing_skin_is_not_remembered_by_preload(self):
        with tempfile.TemporaryDirectory() as empty:
            end_effect.preload(empty)
            self.assertFalse(end_effect.loading(empty))
            self.assertIsNone(end_effect.cached(empty))


class _Play:
    def __init__(self, good, ok, bad):
        self.good, self.ok, self.bad = good, ok, bad

    def gauge_hits(self):
        return self.good


class _Gauge:
    """叩いた数が need 以上ならクリア。"""
    def __init__(self, need):
        self.need = need

    def cleared(self, hits):
        return hits >= self.need


class _Lane:
    def __init__(self, notes, rolls=(), play=None, playing=True):
        self._note_times = list(notes)
        self._rolls = list(rolls)
        self._balloons = []
        self._kusudamas = []
        self._play = play
        self._playing = playing
        self._offset = 0.0

    def total_notes(self):
        return len(self._note_times)

    def play_state(self):
        return self._play


def _screen(lane, need=1):
    s = types.SimpleNamespace(chart_preview=lane, _end_fx_prev=None, _end_sound_cb=None,
                              _gauge=_Gauge(need), _compact=False, _lite=False, _end_fx_compact=False,
                              end_effect_anchor="bar")
    for name in ("_song_end_time", "_end_effect_kind", "_draw_end_effect", "set_end_sound_cb",
                 "end_effect_cue", "_end_effect_start", "_end_effect_time", "_end_effect_on"):
        setattr(s, name, types.MethodType(getattr(gs_mod._GameScreenBase, name), s))
    return s


class ScreenTest(unittest.TestCase):
    def test_end_time_includes_roll_tail(self):
        s = _screen(_Lane([1.0, 2.0], rolls=[(2.5, 4.0, 120, 1.0)]))
        self.assertEqual(s._song_end_time(), 4.0)

    def test_kind_auto_and_play(self):
        self.assertEqual(_screen(_Lane([1.0]))._end_effect_kind(), "donda")
        self.assertEqual(_screen(_Lane([1.0, 2.0], play=_Play(2, 0, 0)))._end_effect_kind(), "donda")
        self.assertEqual(_screen(_Lane([1.0, 2.0], play=_Play(1, 1, 0)))._end_effect_kind(), "fullcombo")
        self.assertEqual(_screen(_Lane([1.0, 2.0], play=_Play(1, 0, 1)))._end_effect_kind(), "clear")
        self.assertEqual(_screen(_Lane([1.0, 2.0], play=_Play(1, 0, 1)), need=2)._end_effect_kind(), "failed")
        self.assertIsNone(_screen(_Lane([]))._end_effect_kind())

    def test_edit_mode_shows_only_while_playing(self):
        s = _screen(_Lane([10.0]))
        on = types.MethodType(gs_mod._GameScreenBase._end_effect_on, s)
        s._end_fx_compact = False
        self.assertTrue(on())
        s._compact = s._lite = True
        self.assertFalse(on())              # 軽量・ほかのモード
        s._end_fx_compact = True
        self.assertTrue(on())               # 作譜の再生中
        s.chart_preview._playing = False
        self.assertFalse(on())              # 作譜で止めているとき

    def test_starts_after_delay_and_sounds_once(self):
        lane = _Lane([10.0])
        s = _screen(lane)
        heard, drawn = [], []
        s.set_end_sound_cb(heard.append)
        start = 10.0 + end_effect.START_DELAY
        with mock.patch.object(end_effect, "load_cached", return_value=_dummy_art()), \
                mock.patch.object(end_effect, "draw_donda",
                                  side_effect=lambda p, a, el: drawn.append(el)):
            for now in (start - 0.1, start - 0.02, start + 0.01, start + 0.05, start + 1.0):
                s._draw_end_effect(None, now)
        self.assertEqual(heard, ["donda"])
        self.assertEqual(len(drawn), 3)
        self.assertAlmostEqual(drawn[0], 0.01, places=6)

    def test_seek_into_effect_is_silent(self):
        lane = _Lane([10.0], playing=False)
        s = _screen(lane)
        heard = []
        s.set_end_sound_cb(heard.append)
        start = 10.0 + end_effect.START_DELAY
        with mock.patch.object(end_effect, "load_cached", return_value=_dummy_art()), \
                mock.patch.object(end_effect, "draw_donda"):
            s._draw_end_effect(None, start - 0.1)
            s._draw_end_effect(None, start + 0.1)
        self.assertEqual(heard, [])


class RecordTest(unittest.TestCase):
    """動画の書き出し: 声を置く時刻と、混ぜ方。"""

    def test_cue_is_effect_start_in_audio_time(self):
        lane = _Lane([10.0])
        lane._offset = 0.5                       # 譜面時刻 = 音源時刻 + OFFSET
        kind, at = _screen(lane).end_effect_cue()
        self.assertEqual(kind, "donda")
        self.assertAlmostEqual(at, 10.0 + end_effect.START_DELAY - 0.5)

    def test_no_cue_on_small_screens(self):
        s = _screen(_Lane([10.0]))
        s._lite = True
        self.assertIsNone(s.end_effect_cue())
        self.assertIsNone(s._end_effect_start())

    def test_bars_hide_only_when_art_is_loaded(self):
        s = _screen(_Lane([10.0]))
        with mock.patch.object(end_effect, "cached", return_value=None):
            self.assertIsNone(s._end_effect_start())
        with mock.patch.object(end_effect, "cached", return_value=_dummy_art()):
            self.assertAlmostEqual(s._end_effect_start(), 10.0 + end_effect.START_DELAY)

    def test_mix_places_voice_at_time_and_volume(self):
        import numpy as np
        from neotja import recorder
        sr = recorder.SAMPLE_RATE
        voice = np.ones((100, 2), dtype=np.float32)
        audio = np.zeros((sr * 2, 2), dtype=np.float32)
        with mock.patch.object(recorder, "_load_sfx_or_none", return_value=voice):
            recorder.mix_end_voice(audio, "x.wav", at_sec=-2.0, start_sec=-3.0,
                                   sfx_volume=0.5)
            # 録る範囲からはみ出すぶんは切る(落ちない)。
            recorder.mix_end_voice(audio, "x.wav", at_sec=-1.0 - 50.0 / sr,
                                   start_sec=-3.0, sfx_volume=1.0)
        nz = np.nonzero(audio[:, 0])[0]
        self.assertEqual(nz[0], sr)
        self.assertAlmostEqual(float(audio[sr, 0]), 0.5)
        self.assertEqual(nz[-1], audio.shape[0] - 1)
        self.assertEqual(len(nz), 100 + 50)


    def test_effect_start_from_chart_data(self):
        from neotja import recorder
        data = {"notes": [(5.0, "1", 120, 1.0)], "rolls": [(6.0, 7.5, 120, 1.0)],
                "balloons": [(8.0, 20.0, 120, 1.0, 10)], "balloon_hit_speed": 10}
        # 風船は 10打 ÷ 秒速10 = 1秒で割れる(9.0)。連打の終わり(7.5)より遅い。
        self.assertAlmostEqual(recorder.end_effect_start(data, 0.5),
                               9.0 + end_effect.START_DELAY - 0.5)
        self.assertIsNone(recorder.end_effect_start({"notes": []}, 0.0))

    def test_effect_starts_after_last_bar_by_default(self):
        """既定は最終小節の後。録画では最終ノーツの後(+START_DELAY)も選べる。"""
        from neotja import recorder
        # BPM 120 の 4/4 で最後の小節が 8.0 から → 終わりは 10.0。
        data = {"notes": [(8.5, "1", 120, 1.0)],
                "bar_times": [(0.0, 120.0, 1.0, True), (8.0, 120.0, 1.0, True)]}
        self.assertAlmostEqual(recorder.end_effect_start(data, 0.5), 10.0 - 0.5)
        self.assertAlmostEqual(recorder.end_effect_start(data, 0.5, "note"),
                               8.5 + end_effect.START_DELAY - 0.5)
        # 打つものが最終小節より後ろへはみ出すことは無いが、念のため後ろを取る。
        self.assertAlmostEqual(recorder.end_effect_time(11.0, 10.0, "bar"), 11.0)

    def test_screen_uses_chart_end(self):
        lane = _Lane([8.5])
        lane._chart_end = 10.0
        s = _screen(lane)
        self.assertAlmostEqual(s._end_effect_time(), 10.0)
        s.end_effect_anchor = "note"
        self.assertAlmostEqual(s._end_effect_time(), 8.5 + end_effect.START_DELAY)


if __name__ == "__main__":
    unittest.main()
