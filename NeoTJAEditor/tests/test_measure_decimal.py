"""#MEASURE の分子・分母に小数を書ける(利用者の指定 2026-12-03)。

`#MEASURE 0.25/16` は `1/64` と同じ長さ。以前は解析が「25/16」だけを拾い、
作譜・表示は整数でしか読めなかった。
"""
import unittest
from fractions import Fraction

from neotja.measure_value import fmt_meter, fmt_part, parse_meter
from neotja.tja_analyzer import TJACourseAnalyzer


def tja(meas):
    return ("TITLE:t\nBPM:120\nOFFSET:0\nCOURSE:Oni\nLEVEL:1\n\n#START\n1111,\n"
            "#MEASURE %s\n1,\n1,\n1,\n#MEASURE 4/4\n1111,\n#END\n" % meas)


class ParseTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_meter("0.25/16"), (Fraction(1, 4), Fraction(16)))
        self.assertEqual(parse_meter("#MEASURE 7.5/8 // x"), (Fraction(15, 2), Fraction(8)))
        self.assertEqual(parse_meter(".5 / 4"), (Fraction(1, 2), Fraction(4)))
        for bad in ("0/4", "4/0", "x", "", None):
            self.assertIsNone(parse_meter(bad), bad)
        self.assertIsNone(parse_meter("3/4x", strict=True))

    def test_format(self):
        self.assertEqual(fmt_meter(4, 4), "4/4")
        self.assertEqual(fmt_meter(Fraction(1, 4), 16), "0.25/16")
        self.assertEqual(fmt_meter(0.25, 16.0), "0.25/16")
        self.assertEqual(fmt_part(Fraction(1, 3)), "0.333333333")


class AnalyzerTests(unittest.TestCase):
    def test_same_as_integer_meter(self):
        an = TJACourseAnalyzer({})
        a = an.build_preview_timeline(tja("0.25/16"))
        b = an.build_preview_timeline(tja("1/64"))
        self.assertEqual(a["bar_times"], b["bar_times"])
        self.assertEqual([round(t[0], 6) for t in a["bar_times"]],
                         [0.0, 2.0, 2.03125, 2.0625, 2.09375])
        self.assertEqual(a["measure_changes"][1][1:], (0.25, 16))


class EditTests(unittest.TestCase):
    def test_note_edit(self):
        from neotja import note_edit
        mt = note_edit._parse_meter("0.25/16")
        self.assertEqual(note_edit._meter_beats(mt), Fraction(1, 16))
        self.assertEqual(note_edit._fmt_value("MEASURE", "0.25 / 16"), "0.25/16")
        self.assertEqual(note_edit._fmt_value("MEASURE", "3/4"), "3/4")

    def test_tidy_and_highlight(self):
        from neotja import highlighter, tja_tidy
        self.assertEqual(tja_tidy._meter_of("#MEASURE 0.25/16"), (Fraction(1, 4), Fraction(16)))
        # 0.25/16 の小節は 4/4 の 1/64。1文字は 64分ぶん → よい。
        self.assertTrue(highlighter._measure_count_ok(1, Fraction(1, 4), Fraction(16)))

    def test_panel_value_from_preview(self):
        # 作譜モードの命令パネル・詳細画面の数値へ渡す拍子の字も小数のまま
        from neotja.preview_dock import PreviewDock
        make = PreviewDock._PANEL_VALUE_SRC["measure"][1]
        self.assertEqual(make((1.0, 0.25, 16)), "0.25/16")
        self.assertEqual(make((1.0, 4, 4)), "4/4")

    def test_readout(self):
        from neotja.value_readout import _measure
        self.assertEqual(_measure("0.25/16"), ("0.25", "16"))
        self.assertEqual(_measure("4/4"), ("4", "4"))


class PanelTests(unittest.TestCase):
    def test_panel_fields_take_decimals(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from neotja.command_panel import CommandPanel
        app = QApplication.instance() or QApplication([])
        panel = CommandPanel()
        try:
            panel.set_values(measure="0.25/16")
            self.assertEqual(panel.sp_num.text(), "0.25")
            self.assertEqual(panel.sp_den.text(), "16")
            panel.set_values(measure="4/4")
            self.assertEqual(panel.sp_num.text(), "4")
            # 打った小数がそのまま本文の値になる
            le = panel.sp_num.lineEdit()
            le.selectAll(); le.insert("0.5"); panel.sp_num.interpretText()
            self.assertEqual(fmt_meter(panel.sp_num.value(), panel.sp_den.value()), "0.5/4")
            # 矢印は 1 ずつ。1 より下へは矢印で行かない
            panel.sp_num.setValue(2); panel.sp_num.stepBy(-1); panel.sp_num.stepBy(-1)
            self.assertEqual(panel.sp_num.value(), 1)
            panel.sp_num.setValue(0.25); panel.sp_num.stepBy(1)
            self.assertEqual(panel.sp_num.value(), 1.25)
        finally:
            panel.close()


if __name__ == "__main__":
    unittest.main()
