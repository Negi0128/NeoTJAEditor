"""1/40 のグリッド: 選べる・置ける・「!」が付かない・リサイズの候補に出る。"""
import unittest

from neotja import note_edit
from neotja.constants import VALID_MEASURE_COUNTS
from neotja.highlighter import _measure_count_ok
from neotja.measure_math import BASE, parse_measure_lines, valid_targets


def _apply(text, body, edit):
    a, b, s, _ = edit
    return text[:a] + s + text[b:]


class Grid40Test(unittest.TestCase):
    def test_choice_sits_between_32_and_48(self):
        from neotja.chart_edit_widget import GRID_CHOICES, GRID_COLORS
        i = GRID_CHOICES.index(40)
        self.assertEqual(GRID_CHOICES[i - 1:i + 2], [32, 40, 48])
        self.assertIn(40, GRID_COLORS)

    def test_place_on_40_and_mix_with_16(self):
        text = "#START\n1000,\n#END\n"
        body = (text.index("1000"), text.index("#END"))
        t = _apply(text, body, note_edit.set_slot(text, body, 0, 1, 40, "2"))
        self.assertIn("1200000000" + "0" * 30 + ",", t.replace("\n", ""))
        body = (t.index("1"), t.index("#END"))
        t2 = _apply(t, body, note_edit.set_slot(t, body, 0, 1, 16, "1"))
        digits = "".join(c for c in t2.split("#START")[1].split(",")[0] if c.isdigit())
        self.assertEqual(len(digits), 80)
        self.assertEqual((digits[0], digits[2], digits[5]), ("1", "2", "1"))

    def test_highlighter_accepts_40_and_80(self):
        self.assertIn(40, VALID_MEASURE_COUNTS)
        self.assertTrue(_measure_count_ok(40, 4, 4))
        self.assertTrue(_measure_count_ok(80, 4, 4))
        self.assertFalse(_measure_count_ok(41, 4, 4))

    def test_resize_offers_40(self):
        self.assertIn(40, BASE)
        parsed = parse_measure_lines("1020000000" * 4 + ",\n")
        self.assertIn(40, valid_targets(parsed, False))


if __name__ == "__main__":
    unittest.main()
