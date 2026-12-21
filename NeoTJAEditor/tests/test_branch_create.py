"""譜面分岐の作成(neotja.branch_create)。"""
import unittest

from neotja import branch_create as BC
from neotja import note_edit
from neotja.tja_analyzer import TJACourseAnalyzer

AN = TJACourseAnalyzer({})
BASE = ("TITLE:t\nBPM:120\nCOURSE:Oni\nLEVEL:9\nBALLOON:5,6\n\n#START\n"
        "1111,\n7008,\n#BPMCHANGE 150\n2222,\n7008,\n#END\n")


def _make(text, m0, m1, *a, **k):
    rng = AN.course_line_range(text, "Oni")
    spans = note_edit.measure_spans(text, note_edit.course_body_span(text, rng), None)
    return BC.make_branch(text, rng, spans, m0, m1, *a, **k)


class BranchCreateTest(unittest.TestCase):
    def test_all_routes_keep_time_and_balloons(self):
        new, block = _make(BASE, 1, 2, "p", "70", "90", section=True)
        self.assertTrue(block.startswith("#SECTION\n#BRANCHSTART p,70,90\n#N\n7008,"))
        self.assertIn("BALLOON:5,5,5,6\n", new)
        old = AN.build_preview_timeline(BASE, None, "Oni")
        for lv in "NEM":
            pre = AN.build_preview_timeline(new, None, "Oni", branch_level=lv)
            self.assertEqual([b[0] for b in pre["bar_times"]], [b[0] for b in old["bar_times"]])
            self.assertEqual(pre["balloons"], old["balloons"])

    def test_blank_route_keeps_commands(self):
        new, block = _make(BASE, 2, 2, "s", "1", "2", copy=("M",))
        self.assertIn("#N\n#BPMCHANGE 150\n0000,\n#E\n#BPMCHANGE 150\n0000,\n#M\n#BPMCHANGE 150\n2222,", block)

    def test_forced(self):
        for kind, cond in (("N", "p,101,102"), ("E", "p,-1,101"), ("M", "p,-2,-1")):
            new, _b = _make(BASE, 0, 0, kind)
            self.assertIn("#BRANCHSTART " + cond, new)
            pre = AN.build_preview_timeline(new, None, "Oni")
            self.assertEqual(pre["branch_path"], [kind])

    def test_refusals(self):
        with self.assertRaises(ValueError):
            _make(BASE, 0, 0, "p", "90", "70")          # 玄人 > 達人
        with self.assertRaises(ValueError):
            _make(BASE, 0, 0, "p", "a", "70")
        roll = BASE.replace("7008,\n#BPM", "7000,\n0800,\n#BPM")
        with self.assertRaises(ValueError):
            _make(roll, 1, 1, "p", "1", "2")              # 終わりをまたぐ
        with self.assertRaises(ValueError):
            _make(roll, 2, 2, "p", "1", "2")              # 始まりをまたぐ
        new, _b = _make(BASE, 0, 0, "p", "1", "2")
        with self.assertRaises(ValueError):
            _make(new, 0, 0, "p", "1", "2")               # すでにある分岐

    def test_partial_copy_counts_in_text_order(self):
        new, _b = _make(BASE, 1, 1, "p", "1", "2", copy=("E", "M"))
        self.assertIn("BALLOON:5,5,6\n", new)
        for lv in "NEM":
            pre = AN.build_preview_timeline(new, None, "Oni", branch_level=lv)
            hits = [b[-1] for b in pre["balloons"]]
            self.assertEqual(hits, [6] if lv == "N" else [5, 6], lv)
        # 作譜の「何番目の風船か」も本文の順(達人を流していても普通・玄人を数える)。
        rng = AN.course_line_range(new, "Oni")
        with note_edit.editing_branch("M"):
            items = note_edit.chart_items(new, note_edit.course_body_span(new, rng))
        self.assertEqual([it["ord"] for it in items if it["ord"] is not None], [1, 2])

    def test_no_copy_drops_balloon_counts(self):
        new, _b = _make(BASE, 1, 1, "p", "1", "2", copy=())
        self.assertIn("BALLOON:6\n", new)


if __name__ == "__main__":
    unittest.main()
