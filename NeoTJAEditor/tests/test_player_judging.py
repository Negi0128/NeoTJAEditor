"""叩いたときの判定: 高速配置で1打ずつずれない・見逃しの順・風船の直後・直近の打の検索。"""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neotja.player.play_state import DON_CHARS, PlayState  # noqa: E402

PlayState.dump_timing = lambda self: None       # 利用者の記録へ書かない


def state(notes, **more):
    return PlayState(dict({"notes": notes}, **more))


def stream(pattern, gap, n=48):
    return [(1 + i * gap, pattern[i % len(pattern)]) for i in range(n)]


def tap(s, t, c):
    s.advance(t)
    return s.press(t, "don" if c in DON_CHARS else "ka")


class JudgingTests(unittest.TestCase):
    def test_steady_lag_stays_on_the_same_note(self):
        for bpm in (150, 180, 200, 240):
            for pattern in ("1", "2", "12", "1122"):
                notes = stream(pattern, 10 / bpm)
                for ms in (-25, 0, 12, 20, 25, 30):
                    s = state(notes)
                    for t, c in notes:
                        tap(s, t + ms / 1000, c)
                    s.advance(99)
                    got = (s.good, s.ok, s.bad, s.max_combo)
                    want = (48, 0, 0, 48) if abs(ms) <= 25 else (0, 48, 0, 48)
                    self.assertEqual(got, want, (bpm, pattern, ms))

    def test_a_real_miss_does_not_shift_the_rest(self):
        for gap in (.075, 10 / 180, .05, 10 / 240):
            for skip in (0, 1, 20):
                notes = stream("1", gap)
                s = state(notes)
                for i, (t, c) in enumerate(notes):
                    if i != skip:
                        tap(s, t + .002, c)
                s.advance(99)
                self.assertEqual((s.good, s.bad), (47, 1), (gap, skip))

    def test_combo_counts_from_after_the_miss(self):
        s = state([(1, "1"), (1.05, "2"), (1.1, "1")])
        tap(s, 1.05, "2")                       # 1つ目は叩かない
        tap(s, 1.1, "1")
        s.advance(9)
        self.assertEqual((s.combo, s.max_combo, s.bad), (2, 2, 1))

    def test_window_edges(self):
        for late, want in ((.025, "good"), (.0251, "ok"), (.075, "ok"), (.0751, "bad")):
            for sign in (-1, 1):
                self.assertEqual(tap(state([(5, "1")]), 5 + sign * late, "1")[2], want)

    def test_other_side_is_left_alone(self):
        s = state([(1, "1")])
        self.assertEqual(tap(s, 1, "2"), ("empty", None))
        self.assertEqual(tap(s, 1, "1"), ("note", 0, "good"))

    def test_note_right_after_a_popped_balloon(self):
        s = state([(2.02, "1")], balloons=[(1, 2, 2)])
        tap(s, 1.1, "1")
        tap(s, 1.2, "1")
        self.assertEqual(tap(s, 1.93, "1"), ("empty", None))    # 余った連打
        self.assertEqual(tap(s, 2.0, "1"), ("note", 0, "good"))
        self.assertEqual((s.roll_hits, s.bad), (2, 0))

    def test_notes_out_of_order_match_the_screen(self):
        s = state([(2., "2"), (1., "1"), (1., "2"), (1., "3")])
        self.assertEqual(s._chars, ["1", "2", "3", "2"])

    def test_hit_notes_keep_chart_order(self):
        rng = random.Random(7)
        notes = stream("1122", .05, 200)
        s = state(notes)
        for t, c in sorted((t + rng.uniform(-.06, .06), c) for t, c in notes
                           if rng.random() > .2):
            tap(s, t, c)
            self.assertEqual(list(s.hit_notes),
                             [i for i, h in enumerate(s._hit_at) if h is not None])
        s.reset()
        self.assertEqual(len(s.hit_notes), 0)

    def test_continue_from_the_last_song(self):
        s = state([(1, "1"), (2, "1")])
        s.start_from(12, 20, 4000, 1, cap=10)
        tap(s, 1, "1")
        self.assertEqual((s.combo, s.max_combo, s.song_max_combo), (13, 20, 1))
        s.advance(9)
        self.assertEqual((s.combo, s._carry), (0, 0))


if __name__ == "__main__":
    unittest.main()
