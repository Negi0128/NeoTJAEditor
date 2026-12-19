"""移動の基準(自動・時間・目盛り)と、命令を動かした跡の行。"""
import unittest
from fractions import Fraction as F

from neotja import note_edit as ed
from neotja.note_timing import TimingError


def chart(body, bpm=120):
    return "BPM:%s\nCOURSE:Oni\n#START\n%s\n#END\n" % (bpm, body)


def bounds(text):
    lines = text.splitlines()
    return lines.index("#START") + 1, lines.index("#END") + 1


def label(p, name=None):
    return {"kind": "cmd" if name else "note", "name": name,
            "pos": (p.numerator, p.denominator)}


def move(text, items, steps, basis="auto"):
    res = ed.op_move_items(text, bounds(text), items, steps, 16, None, basis)
    return None if res is None else res["text"]


def body(text):
    return text.split("#START\n", 1)[1].split("\n#END", 1)[0]


DEMO = "1010\n#BPMCHANGE 180\n#SCROLL 1.5\n2020,\n0000100010001000,"
DEMO_ITEMS = [label(F(0)), label(F(1, 4)), label(F(1, 2)), label(F(3, 4)),
              label(F(1, 2), "BPMCHANGE"), label(F(1, 2), "SCROLL")]


class Basis(unittest.TestCase):
    def test_auto_moves_notes_with_tempo_by_grid(self):
        new = move(chart(DEMO), DEMO_ITEMS, 4)
        self.assertEqual(body(new),
                         "011\n#BPMCHANGE 180\n#SCROLL 1.5\n2,\n2111,")

    def test_time_with_tempo_still_stops_and_says_what_to_do(self):
        with self.assertRaisesRegex(TimingError, "目盛り"):
            move(chart(DEMO), DEMO_ITEMS, 4, "time")

    def test_auto_without_tempo_keeps_seconds(self):
        # BPM をまたいで音符だけ動かすときは、今までどおり秒数の間隔を守る。
        text = chart("10100000\n#BPMCHANGE 180\n00000000,\n0,")
        auto = move(text, [label(F(0)), label(F(1, 8))], 8)
        self.assertEqual(auto, move(text, [label(F(0)), label(F(1, 8))], 8, "time"))

    def test_grid_keeps_slot_count_across_tempo(self):
        text = chart("10100000\n#BPMCHANGE 180\n00000000,\n0,")
        new = move(text, [label(F(0)), label(F(1, 8))], 8, "grid")
        self.assertEqual(body(new), "0000\n#BPMCHANGE 180\n1100,\n0,")


class GridSnap(unittest.TestCase):
    def test_grabbed_note_lands_on_the_grid(self):
        # 24分の2つ目(1/24)をつかんで 1/16 のグリッドで動かす。つかんだ音符は
        # 目盛りへ、もう1つは 1/24 の間隔のまま付いていく。
        text = chart("110000000000000000000000,\n0,")
        res = ed.op_move_items(text, bounds(text), [label(F(0)), label(F(1, 24))],
                               4, 16, F(1, 24), "grid")
        self.assertEqual(sorted(res["moved_positions"].values()),
                         [F(13, 48), F(5, 16)])

    def test_24th_stays_24th_across_tempo(self):
        text = chart("110000000000000000000000,\n#BPMCHANGE 230\n0,", 222)
        items = [label(F(0)), label(F(1, 24))]
        res = ed.op_move_items(text, bounds(text), items, 16, 16, F(0), "grid")
        self.assertIn("#BPMCHANGE 230\n110000000000000000000000,", res["text"])


class Overlap(unittest.TestCase):
    def test_landing_on_a_fixed_note_stops(self):
        text = chart(DEMO.replace("0000100010001000", "1000100010001000"))
        with self.assertRaisesRegex(TimingError, "重なる"):
            move(text, DEMO_ITEMS, 4)

    def test_landing_inside_a_roll_stops(self):
        text = chart("10000000,\n500000000000008000000000,")
        with self.assertRaisesRegex(TimingError, "重なる"):
            move(text, [label(F(0))], 20, "grid")


class VacatedLines(unittest.TestCase):
    def test_lines_join_when_the_command_goes_into_the_next_line(self):
        text = chart("1010\n#SCROLL 2\n2020,\n0,")
        self.assertEqual(body(move(text, [label(F(1, 2), "SCROLL")], 2)),
                         "10102\n#SCROLL 2\n020,\n0,")

    def test_own_line_breaks_stay(self):
        text = chart("10001000\n10001000\n#SCROLL 2\n10001000\n10001000,\n0,")
        self.assertEqual(body(move(text, [label(F(1, 2), "SCROLL")], 4)),
                         "10001000\n10001000\n10001000\n#SCROLL 2\n10001000,\n0,")

    def test_break_stays_while_another_command_remains(self):
        text = chart("1010\n#BPMCHANGE 180\n#SCROLL 2\n2020,\n0,")
        new = body(move(text, [label(F(1, 2), "SCROLL")], 2))
        self.assertTrue(new.startswith("1010\n#BPMCHANGE 180\n"), new)

    def test_comment_line_is_not_joined(self):
        text = chart("1010 // A\n#SCROLL 2\n2020,\n0,")
        new = body(move(text, [label(F(1, 2), "SCROLL")], 2))
        self.assertIn("// A\n", new)


if __name__ == "__main__":
    unittest.main()
