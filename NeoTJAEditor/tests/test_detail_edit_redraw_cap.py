"""Player の詳細画面では、作譜ペインの塗り直しを 30 回/秒 に絞る(2026-12-03)。

レーン(GPU)と同じ窓のペインは、塗り直すたびに窓全体の合成が走って重い。
おまかせ(-1)のときだけ効き、設定に数を書いていればそちらが勝つ。
"""
import unittest
from types import SimpleNamespace

from neotja.chart_edit_widget import ChartEditWaveform
from neotja.player.core import PlayerCore


def fake(setting, uncoupled=False):
    f = SimpleNamespace(_redraw_setting=setting, _screen_uncoupled=uncoupled,
                        _auto_cap=None, _redraw_fps=0,
                        REDRAW_FPS_COUPLED=ChartEditWaveform.REDRAW_FPS_COUPLED)
    f._apply_redraw_cap = lambda: ChartEditWaveform._apply_redraw_cap(f)
    return f


class AutoCapTests(unittest.TestCase):
    def test_auto_uses_given_cap(self):
        f = fake(-1)
        ChartEditWaveform.set_auto_redraw_cap(f, PlayerCore.DETAIL_EDIT_REDRAW_FPS)
        self.assertEqual(f._redraw_fps, 30)
        ChartEditWaveform.set_auto_redraw_cap(f, None)
        self.assertEqual(f._redraw_fps, ChartEditWaveform.REDRAW_FPS_COUPLED)

    def test_written_setting_wins(self):
        f = fake(90)
        ChartEditWaveform.set_auto_redraw_cap(f, 30)
        self.assertEqual(f._redraw_fps, 90)

    def test_editor_default_unchanged(self):
        f = fake(-1, uncoupled=True)
        ChartEditWaveform._apply_redraw_cap(f)
        self.assertEqual(f._redraw_fps, 0)


if __name__ == "__main__":
    unittest.main()
