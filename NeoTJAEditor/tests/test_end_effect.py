"""曲の終わりの演出(end_effect)と、ゲーム画面からの呼び出し。"""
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

    def test_missing_art_is_not_ready(self):
        self.assertFalse(end_effect.ready({}))
        self.assertTrue(end_effect.ready(_dummy_art()))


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

    def total_notes(self):
        return len(self._note_times)

    def play_state(self):
        return self._play


def _screen(lane, need=1):
    s = types.SimpleNamespace(chart_preview=lane, _end_fx_prev=None, _end_sound_cb=None,
                              _gauge=_Gauge(need))
    for name in ("_song_end_time", "_end_effect_kind", "_draw_end_effect", "set_end_sound_cb"):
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


if __name__ == "__main__":
    unittest.main()
