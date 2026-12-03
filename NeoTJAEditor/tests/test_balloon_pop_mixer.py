"""風船の割れる音を打音と同じミキサーの予定表から鳴らす(利用者の指定 2026-12-04)。

以前は画面側の QSoundEffect が再生位置を見て鳴らしていて、1つの風船で
2〜3 回鳴らし直したり、打音と出口・音量が別になったりしていた。"""
from types import SimpleNamespace
import unittest

import numpy as np


class _Core:
    def __init__(self):
        self.posted = []

    def post(self, cmd):
        self.posted.append(cmd)


class BalloonPopMixerTest(unittest.TestCase):
    def test_pop_mark_goes_to_mixer_as_pop(self):
        from neotja.mixer_engine import _HitSoundAdapter
        eng = SimpleNamespace(core=_Core())
        _HitSoundAdapter(eng).set_schedule(
            [(1.0, "1", 120), (2.0, "P", 0.0), (2.0, "1", 120), (3.0, "2", 120)], 0.5)
        op, times, kinds = eng.core.posted[-1]
        self.assertEqual(op, "hit_sched")
        self.assertEqual(sorted(zip(times, kinds)),
                         [(0.5, "don"), (1.5, "don"), (1.5, "pop"), (2.5, "ka")])

    def test_mixer_sounds_pop_at_its_time(self):
        from neotja.mixer_engine import MixerCore
        sr = 48000
        core = MixerCore(sr, max_block=1024)
        core.post(("song", np.zeros((sr, 2), dtype=np.float32), sr))
        core.post(("sfx", "pop", np.full((200, 2), 0.5, dtype=np.float32)))
        core.post(("hit_sched", [0.5], ["pop"]))
        core.post(("hit_enabled", True))
        core.post(("vol", "sfx", 1.0))
        core.post(("play",))
        out = np.concatenate([core.render(1024).copy() for _ in range(40)])
        loud = np.nonzero(np.abs(out[:, 0]) > 1e-6)[0]
        self.assertTrue(len(loud))
        self.assertAlmostEqual(loud[0] / sr, 0.5, delta=0.001)

    def test_last_hit_has_don_and_pop_together(self):
        from neotja.preview_dock import POP_CHAR, hit_notes_from_preview
        from neotja.tja_analyzer import TJACourseAnalyzer
        text = 'BPM:240\nBALLOON:8\nCOURSE:Oni\n#START\n7008000000000000,\n#END'
        data = TJACourseAnalyzer({'roll_speed': 45}).build_preview_timeline(text)
        notes = hit_notes_from_preview(data)
        dons = sorted(t for t, c, _b in notes if c == "1")
        pops = [t for t, c, _b in notes if c == POP_CHAR]
        self.assertEqual(len(dons), 8)
        self.assertEqual(len(pops), 1)
        self.assertAlmostEqual(pops[0], dons[-1])

    def test_screen_side_stays_silent_when_mixer_plays_pop(self):
        from neotja.chart_preview_widget import ChartPreviewWidget as W
        played = []
        view = SimpleNamespace(_play_state=None, _pop_via_mixer=True, _playing=True,
                               _pop_sound=SimpleNamespace(play=lambda: played.append(1)),
                               _pop_times=[1.0], _last_pop_scan_t=0.99,
                               _current_chart_time=lambda: 1.01, _reveal_time=None,
                               _pop_enabled=True, POP_JUMP_THRESHOLD_SEC=0.5)
        W._scan_balloon_pops(view)
        self.assertEqual(played, [])
        view._pop_via_mixer = False
        view._last_pop_scan_t = 0.99
        W._scan_balloon_pops(view)
        self.assertEqual(played, [1])


if __name__ == "__main__":
    unittest.main()


class BigNoteTwoHitsTest(unittest.TestCase):
    """大音符(連打以外)は同じ音をもう1つ半分の大きさで重ね、1.5倍にする(2026-12-04)。"""

    def test_big_notes_are_doubled_rolls_are_not(self):
        from neotja.mixer_engine import hit_events
        ev = hit_events([(1.0, "3", 120), (2.0, "4", 120), (3.0, "1", 120),
                         (4.0, "2", 120), (5.0, "P", 0.0)], 0.0)
        self.assertEqual(ev, [(1.0, "don"), (1.0, "don_big"), (2.0, "ka"), (2.0, "ka_big"),
                              (3.0, "don"), (4.0, "ka"), (5.0, "pop")])

    def test_recorder_uses_the_same_doubling(self):
        from neotja.recorder import hit_schedule_from_preview
        data = {"notes": [(1.0, "3", 120, 1.0, ""), (2.0, "1", 120, 1.0, "")],
                "rolls": [], "balloons": [], "kusudamas": [], "roll_hit_speed": 45}
        times, kinds = hit_schedule_from_preview(data, 0.0)
        self.assertEqual(list(zip(times, kinds)), [(1.0, "don"), (1.0, "don_big"), (2.0, "don")])

    def test_big_note_is_one_and_a_half_times(self):
        from neotja.mixer_engine import MixerCore, hit_events
        sr = 48000
        core = MixerCore(sr, max_block=1024)
        core.post(("song", np.zeros((sr, 2), dtype=np.float32), sr))
        core.post(("sfx", "don", np.full((200, 2), 0.2, dtype=np.float32)))
        ev = hit_events([(0.1, "1", 120), (0.5, "3", 120)], 0.0)
        core.post(("hit_sched", [t for t, _k in ev], [k for _t, k in ev]))
        core.post(("hit_enabled", True))
        core.post(("vol", "sfx", 1.0))
        core.post(("play",))
        out = np.concatenate([core.render(1024).copy() for _ in range(40)])
        small = out[int(0.1 * sr) + 50, 0]
        big = out[int(0.5 * sr) + 50, 0]
        self.assertAlmostEqual(big / small, 1.5, places=3)


class BalloonHitSpeedTest(unittest.TestCase):
    """風船の速さ: 設定の連打秒速が30未満なら30、それ以上は設定どおり(2026-12-04)。"""

    def test_floor_is_30(self):
        from neotja.tja_analyzer import balloon_hit_speed
        self.assertEqual(balloon_hit_speed(18), 30.0)
        self.assertEqual(balloon_hit_speed(30), 30.0)
        self.assertEqual(balloon_hit_speed(31), 31.0)
        self.assertEqual(balloon_hit_speed(45), 45.0)

    def test_balloon_uses_30_but_roll_keeps_setting(self):
        from neotja.preview_dock import hit_notes_from_preview
        from neotja.tja_analyzer import TJACourseAnalyzer
        text = ('BPM:120\nBALLOON:10\nCOURSE:Oni\n#START\n'
                '7000000000000000,\n0000000000000008,\n'
                '5000000000000000,\n0000000000000008,\n#END')
        data = TJACourseAnalyzer({'roll_speed': 18}).build_preview_timeline(text)
        self.assertEqual(data["roll_hit_speed"], 18.0)
        self.assertEqual(data["balloon_hit_speed"], 30.0)
        notes = hit_notes_from_preview(data)
        b0 = data["balloons"][0][0]
        r0, r1 = data["rolls"][0][0], data["rolls"][0][1]
        bal = sorted(t for t, c, _b in notes if c == "1" and b0 <= t < r0)
        self.assertEqual(len(bal), 10)
        self.assertAlmostEqual(bal[1] - bal[0], 1 / 30.0)
        roll = sorted(t for t, c, _b in notes if c == "1" and r0 <= t < r1)
        self.assertAlmostEqual(roll[1] - roll[0], 1 / 18.0, delta=0.002)
