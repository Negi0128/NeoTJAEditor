"""ギミック画面のスクロールの線(計算と本文への書き込み)。"""
import unittest
from fractions import Fraction

from neotja import gimmick as gk
from neotja import note_edit

HEAD = "TITLE:t\nBPM:120\nCOURSE:Oni\nLEVEL:1\n#START\n"


def scrolls(text):
    rng = (5, text.count("\n", 0, text.index("#END")) + 1)
    body = note_edit.course_body_span(text, rng)
    return [(p, v) for p, n, v in note_edit.command_items(text, body)
            if n == "SCROLL"]


def run(text, items):
    rng = (5, text.count("\n", 0, text.index("#END")) + 1)
    return note_edit.run_op(text, rng, {
        "kind": "scroll_points", "a": (0, 0),
        "points": [((q.numerator, q.denominator), v) for q, v in items]})


class CurveTest(unittest.TestCase):
    def test_written_curve_reads_back(self):
        """書いた並びは、同じ2点とカーブに戻る。"""
        notes = [(i * 0.125, i) for i in range(33)]
        for curve in (gk.LINEAR, gk.S, gk.IN, gk.OUT):
            for v0, v1 in ((1.0, 3.0), (2.5, -1.25)):
                a, b = gk.Key(0.0, v0, curve), gk.Key(4.0, v1)
                pts = ([(0.0, v0)]
                       + [(notes[i][0], float(s))
                          for i, s in gk.segment(a, b, notes)]
                       + [(4.0, v1)])
                got = gk.detect(pts, [t for t, _i in notes])
                self.assertEqual(got, [(0, curve), (32, gk.STEP)])

    def test_steps_stay_steps(self):
        pts = [(0.0, 1.0), (1.0, 2.0), (2.0, 1.0), (3.0, 1.5)]
        self.assertEqual(gk.detect(pts), [(i, gk.STEP) for i in range(4)])

    def test_gap_without_command_is_not_a_curve(self):
        """途中の音符に命令が無ければ、手で置いた段とみなす。"""
        pts = [(float(i), 1.0 + i) for i in range(4)]
        self.assertEqual(len(gk.detect(pts, [0.0, 0.5, 1.0, 2.0, 3.0])), 4)

    def test_thousands_of_commands_are_quick(self):
        import time
        pts = [(i * 0.001, 1.0 + (i % 60) ** 1.7) for i in range(15000)]
        t = time.perf_counter()
        gk.detect(pts)
        self.assertLess(time.perf_counter() - t, 1.0)


class WriteTest(unittest.TestCase):
    def test_put_change_remove(self):
        text = HEAD + "1111,\n#SCROLL 2\n1111,\n#END\n"
        text = run(text, [(Fraction(1, 2), 1.5), (Fraction(1), -0.5)])["text"]
        self.assertEqual(scrolls(text),
                         [(Fraction(1, 2), "1.5"), (Fraction(1), "-0.5")])
        text = run(text, [(Fraction(1, 2), None), (Fraction(1), None)])["text"]
        self.assertEqual(scrolls(text), [])
        self.assertIn("1111,\n1111,", text)

    def test_duplicate_at_same_place_becomes_one(self):
        text = HEAD + "#SCROLL 2\n#SCROLL 3\n1111,\n#END\n"
        text = run(text, [(Fraction(0), 4)])["text"]
        self.assertEqual(scrolls(text), [(Fraction(0), "4")])

    def test_off_grid_position_splits_measure(self):
        text = run(HEAD + "11,\n#END\n", [(Fraction(1, 3), 2)])["text"]
        self.assertEqual(scrolls(text), [(Fraction(1, 3), "2")])

    def test_nothing_changed(self):
        self.assertIsNone(run(HEAD + "11,\n#END\n", [(Fraction(1, 2), None)]))


if __name__ == "__main__":
    unittest.main()
