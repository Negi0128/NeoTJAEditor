"""作譜モードで拍子を変えても、同じ位置に #MEASURE が2つ並ばないこと。"""
import unittest
from fractions import Fraction

from neotja import note_edit as edit


def _assert_no_double_measure(tc, text):
    seen = False
    for ln in text.splitlines():
        s = ln.strip()
        if s.upper().startswith("#MEASURE"):
            tc.assertFalse(seen, "#MEASURE が続けて2つ:\n" + text)
            seen = True
        elif s and not s.startswith("#") and not s.startswith("//"):
            seen = False


def _rng(text):
    lines = text.split("\n")
    return (lines.index("#START") + 1, lines.index("#END") + 1)


class MeasureNoDuplicateTests(unittest.TestCase):
    def test_op_measure_mid_measure_twice(self):
        t = "COURSE:oni\n#START\n1111,\n1111,\n1111,\n#END\n"
        r = edit.op_measure(t, _rng(t), 1, "3/4", frac=Fraction(1, 2))
        self.assertIsNotNone(r)
        _assert_no_double_measure(self, r["text"])
        r2 = edit.op_measure(r["text"], _rng(r["text"]), 1, "5/4",
                             frac=Fraction(1, 2))
        self.assertIsNotNone(r2)
        _assert_no_double_measure(self, r2["text"])

    def test_op_measure_replaces_head_measure(self):
        t = "COURSE:oni\n#START\n1111,\n#MEASURE 3/4\n111,\n1111,\n#END\n"
        r = edit.op_measure(t, _rng(t), 1, "2/4")
        self.assertIsNotNone(r)
        _assert_no_double_measure(self, r["text"])
        self.assertNotIn("#MEASURE 3/4", r["text"])

    def test_op_meter_split_with_existing_measure(self):
        # 頭に #MEASURE 3/4 がある小節を、途中の音符から切る。
        t = ("COURSE:oni\n#START\n1111,\n#MEASURE 3/4\n100010001000,\n"
             "1111,\n#END\n")
        items = [{"kind": "note", "pos": (k, 16)} for k in (20, 24)]
        r = edit.op_meter_split(t, _rng(t), items)
        self.assertIsNotNone(r)
        _assert_no_double_measure(self, r["text"])


if __name__ == "__main__":
    unittest.main()
