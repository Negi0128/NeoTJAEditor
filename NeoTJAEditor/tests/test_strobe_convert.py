"""ストロボ変換: 長さと音符の位置が変わらないこと、範囲の外が残ること。"""
import os
import unittest
from fractions import Fraction as F

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from neotja import note_edit
from neotja.dialogs.strobe_dialog import CURVES, MODES, build_strobe
from neotja.strobe_convert import (
    StrobeError, StrobeRange, edit_range, marked_runs, release, state_at,
    strobe_run,
)
from neotja.tja_analyzer import TJACourseAnalyzer

app = QApplication.instance() or QApplication([])
HEAD = "TITLE:t\nBPM:170\nCOURSE:Oni\nLEVEL:10\nBALLOON:5\n#START\n"
CURVE = "直線 (Linear)"


def spans_of(text):
    an = TJACourseAnalyzer({})
    rng = an.course_line_range(text, "Oni")
    return note_edit.measure_spans(text, note_edit.course_body_span(text, rng))


def convert(body, a, b, s=90, e=90, ns=(1, 1), tail=False):
    text = HEAD + body + "#END\n"
    r = StrobeRange(text, spans_of(text), F(a), F(b), tail)
    new, core = r.build(s, e, CURVE, 3, ns)
    return text, text[:r.start] + new + text[r.end:], core


def play(text):
    d = TJACourseAnalyzer({}).build_preview_timeline(text, course_key="Oni")
    return [n for n in d["notes"] if n[1] != "0"], d["bar_times"]


class StrobeConvertTest(unittest.TestCase):
    def same(self, old, new, scrolls=True):
        """音符の時刻と種類が同じか。"""
        a, b = play(old)[0], play(new)[0]
        self.assertEqual([n[1] for n in a], [n[1] for n in b])
        for x, y in zip(a, b):
            self.assertAlmostEqual(x[0], y[0], places=6)
        return a, b

    def test_whole_measure(self):
        body = "1111,\n1020112010001020,\n1111,\n0,\n"
        old, new, core = convert(body, 1, 2, 30, 100)
        a, b = self.same(old, new)
        self.assertEqual([n[3] for n in b], [1.0] * 16)
        measures = [s for s in core.split("\n") if s.startswith("#MEASURE")]
        self.assertEqual(measures, ["#MEASURE 1/1408"])     # 音符がぴったり乗る
        sc = [float(s[8:]) for s in core.split("\n") if s.startswith("#SCROLL")]
        self.assertEqual((sc[-1], max(sc)), (100.0, 100.0))
        # 範囲の外の小節線は時刻も数も同じ。
        out = [t[0] for t in play(new)[1]]
        for t in [t[0] for t in play(old)[1]]:
            self.assertTrue(any(abs(t - u) < 1e-6 for u in out))
        # 音符の所には小節線が無く、ほかは見えている。
        bars = play(new)[1]
        notes = [n[0] for n in b if 240 / 170 - 1e-6 < n[0] < 480 / 170 - 1e-6]
        hidden = [t[0] for t in bars if not t[3]]
        self.assertEqual(len(hidden), len(notes))

    def test_state_is_restored(self):
        body = ("#MEASURE 3/4\n#SCROLL -1.5\n111,\n#SCROLL 2\n#BARLINEOFF\n112,\n"
                "1,\n#BARLINEON\n1,\n")
        old, new, _ = convert(body, 1, 2)
        a, b = self.same(old, new)
        self.assertEqual([n[3] for n in b], [-1.5] * 3 + [1.0] * 3 + [2.0] * 2)
        self.assertEqual([t[3] for t in play(new)[1]][-2:],
                         [t[3] for t in play(old)[1]][-2:])

    def test_part_of_measures(self):
        body = "1111,\n1212121212121212,\n#GOGOSTART\n112112112112,\n#GOGOEND\n1,\n"
        for a, b in ((F(5, 4), F(7, 4)), (F(3, 2), F(29, 12)), (F(1, 3), F(7, 3)),
                     (F(1), F(17, 16)), (F(31, 16), F(3))):
            old, new, _ = convert(body, a, b)
            self.same(old, new)
            seen = lambda t: sorted(round(x[0], 6) for x in play(t)[1] if x[3])
            unit = 240 / 170
            out = lambda ts: [t for t in ts
                              if t < a * unit - 1e-6 or t > b * unit + 2e-3]
            self.assertEqual(out(seen(new)), out(seen(old)), (a, b))
            self.assertEqual(new.count("#GOGOSTART"), 1)

    def test_bpm_change_inside(self):
        body = "1111,\n11\n#BPMCHANGE 200.5\n#SCROLL 3\n12,\n1111,\n"
        old, new, core = convert(body, 1, 2)
        _a, b = self.same(old, new)
        r = StrobeRange(old, spans_of(old), F(3, 2), F(2))
        self.assertAlmostEqual(r.seconds[0], 120 / 170)
        self.assertAlmostEqual(r.seconds[1], 120 / 170 + 120 / 200.5)
        self.assertIn("#BPMCHANGE 200.5", core)
        self.assertEqual(b[-1][3], 3.0)

    def test_convert_twice(self):
        body = "1111,\n1212,\n1,\n"
        old, new, _ = convert(body, 1, 2)
        n = len(spans_of(new))
        again = StrobeRange(new, spans_of(new), 1, n - 1)
        got = again.build(40, 40, CURVE, 3, (1, 1))[0]
        self.same(old, new[:again.start] + got + new[again.end:])
        self.assertEqual(got.count("ストロボ開始"), 1)

    CASES = (
        ("1111,\n1020112010001020,\n1111,\n0,\n", 1, 2, False),
        ("1000200010102000,\n1,\n1,\n", 0, 1, True),
        ("1111,\n1212121212121212,\n1111,\n1,\n", F(5, 4), F(7, 4), True),
        ("1111,\n1212121212121212,\n1111,\n1,\n", F(3, 2), F(5, 2), False),
        ("1111,\n1212,\n2222,\n1,\n", F(1, 2), F(5, 2), True),
        ("#MEASURE 3/4\n#SCROLL -1.5\n111,\n#SCROLL 2\n#BARLINEOFF\n112,\n"
         "1,\n#BARLINEON\n1,\n", 1, 2, False),
        ("1111,\n#GOGOSTART\n1111,\n#GOGOEND\n#BPMCHANGE 200\n1111,\n1,\n",
         F(5, 4), F(9, 4), True),
        ("1111,\n1212,\n", 1, 2, False),
        ("1111,\n1212,\n5008,\n1,\n", 1, 2, True),
    )

    def hit(self, text):
        """本文のまんなかのストロボ。"""
        bars = [b[0] for b in play(text)[1]]
        n = len(bars)
        m = next(i for i in range(n - 1) if strobe_run(bars, i)) + 20
        return strobe_run(bars, m), m

    def test_release(self):
        for body, a, b, tail in self.CASES:
            old, new, _ = convert(body, a, b, 100, 500, None, tail)
            s, e, got = release(new, spans_of(new), *self.hit(new))
            back = new[:s] + got + new[e:]
            x, y = self.same(old, back)
            self.assertEqual([n[3] for n in x], [n[3] for n in y], back)
            self.assertNotIn("ストロボ", back)
            # 小節線も元どおり(時刻・見えるか)。
            self.assertEqual([(round(t[0], 6), t[3]) for t in play(old)[1]],
                             [(round(t[0], 6), t[3]) for t in play(back)[1]], back)

    def test_release_is_clean(self):
        old, new, _ = convert("1111,\n1000200010102000,\n1,\n1,\n", 1, 2, tail=True)
        s, e, got = release(new, spans_of(new), *self.hit(new))
        self.assertEqual(new[:s] + got + new[e:],
                         old.replace("1000200010102000", "10201120"))

    def test_edit(self):
        for body, a, b, tail in self.CASES:
            old, new, _ = convert(body, a, b, 100, 500, (1, 3), tail)
            r = edit_range(new, spans_of(new), *self.hit(new))
            self.assertEqual(r.has_tail, tail or body == self.CASES[3][0])
            got = r.guess()
            self.assertEqual(got[:2], (100, 500))
            self.assertEqual(got[2:], (CURVE, 3))
            back = new[:r.start] + r.build(20, 40, CURVE, 3, None)[0] + new[r.end:]
            want = convert(body, a, b, 20, 40, (1, 3), tail)[1]
            x, y = self.same(want, back)
            self.assertEqual([n[3] for n in x], [n[3] for n in y], body)
            self.assertEqual([(round(t[0], 6), t[2], t[3]) for t in play(want)[1]],
                             [(round(t[0], 6), t[2], t[3]) for t in play(back)[1]])
            self.assertEqual(back.count("ストロボ"), 2)

    def test_guess_curves(self):
        for curve in CURVES:
            text = HEAD + "1111,\n1212,\n1,\n#END\n"
            r = StrobeRange(text, spans_of(text), 1, 2)
            new = text[:r.start] + r.build(-3.5, 80, curve, 4, None)[0] + text[r.end:]
            got = edit_range(new, spans_of(new), *self.hit(new)).guess()
            self.assertEqual(got, (-3.5, 80, curve, 4))

    def test_generated_strobe(self):
        # ツールバーの「ストロボ生成」で入れたものも同じように扱える。
        for mode in MODES:
            made = build_strobe(mode, F(170), 120, F(2), 90, 30, CURVES[2], 3)
            text = HEAD + "1111,\n" + made + "\n1111,\n#END\n"
            run, m = self.hit(text)
            r = edit_range(text, spans_of(text), run, m)
            s, e, curve, _p = r.guess()
            self.assertAlmostEqual(s, 90, delta=.01)
            self.assertAlmostEqual(e, 30, delta=.01)
            self.assertEqual(curve, CURVES[2])
            s, e, got = release(text, spans_of(text), run, m)
            self.assertEqual(text[:s] + got + text[e:],
                             HEAD + "1111,\n0,\n0,\n1111,\n#END\n")

    def bars(self, text):
        return [(round(t[0], 6), t[3]) for t in play(text)[1]]

    def test_two_strobes_side_by_side(self):
        _, one, _ = convert("11,\n1212,\n2121,\n11,\n", 1, 2, 100, 500, None)
        hi = marked_runs(one, spans_of(one))[0][1]
        r = StrobeRange(one, spans_of(one), hi + 1, hi + 2)
        two = one[:r.start] + r.build(30, 90, CURVE, 3, None)[0] + one[r.end:]
        runs = marked_runs(two, spans_of(two))
        self.assertEqual(len(runs), 2)
        times = [t[0] for t in play(two)[1]]
        for i, (lo, _hi) in enumerate(runs):
            run = strobe_run(times, lo + 9)
            e = edit_range(two, spans_of(two), run, lo + 9)
            self.assertEqual(e.guess()[:2], ((100, 500), (30, 90))[i])
            new = two[:e.start] + e.build(5, 6, CURVE, 3, None)[0] + two[e.end:]
            self.assertEqual(len(marked_runs(new, spans_of(new))), 2)
            s, z, got = release(two, spans_of(two), run, lo + 9)
            back = two[:s] + got + two[z:]
            self.same(two, back)
            self.assertEqual(len(marked_runs(back, spans_of(back))), 1)

    def test_release_keeps_own_commands(self):
        # 自分で書いた小節線・拍子の命令は、解除しても元の所に残る。
        for body, a, b, tail in (
                ("1111,\n2222\n#BARLINEOFF\n1111,\n1,\n#BARLINEON\n1,\n", F(13, 8), F(9, 4), True),
                ("1111,\n2222,\n#BARLINEOFF\n1111,\n1,\n", 0, 2, False),
                ("1111,\n1111,\n#MEASURE 3/4\n111,\n1,\n", F(3, 4), F(7, 4), True),
                ("1111,\n#BARLINEOFF\n1111,\n#BARLINEON\n1,\n1,\n", F(3, 2), 2, True)):
            old, new, _ = convert(body, a, b, 100, 500, None, tail)
            s, e, got = release(new, spans_of(new), *self.hit(new))
            back = new[:s] + got + new[e:]
            self.assertEqual(self.bars(old), self.bars(back), back)
            self.assertEqual([n[3] for n in play(old)[0]], [n[3] for n in play(back)[0]])

    def test_refuse(self):
        for body, a, b in (("5008,\n1,\n", 0, 1), ("7008,\n", 0, 1),
                           ("1,\n#BRANCHSTART p,1,2\n#N\n1,\n#E\n1,\n#M\n1,\n"
                            "#BRANCHEND\n1,\n", 0, 2)):
            with self.assertRaises(StrobeError):
                convert(body, a, b)

    def test_state_at(self):
        text = HEAD + "#MEASURE 3.5/4\n#SCROLL -2\n1,\n#END\nCOURSE:Edit\n#START\n1,\n"
        st = state_at(text, text.index("1,\n"))
        self.assertEqual((st.bpm, st.meter, st.scroll), ("170", "3.5/4", "-2"))
        self.assertEqual(state_at(text, len(text)).scroll, "1")

    def test_selected_notes(self):
        # 利用者の例(2026-12-24): 6つの音符を選ぶと1小節目がストロボになり、
        # 次の小節は小節線だけ消える。
        body = "1000200010102000,\n1,\n1,\n"
        old, new, core = convert(body, 0, 1, 90, 90, (1, 2), True)
        _a, b = self.same(old, new)
        for n, v in zip(b, (1, 1.25, 1.5, 1.625, 1.75, 2, 1)):
            self.assertAlmostEqual(n[3], v)
        self.assertTrue(new.endswith(
            "// --- ストロボ終了 ---\n#SCROLL 2\n#BARLINEOFF\n#MEASURE 1/1\n1,\n"
            "#SCROLL 1\n#MEASURE 4/4\n#BARLINEON\n1,\n#END\n"), new[-160:])
        # 途中の音符から途中の音符まで。後ろの音符の SCROLL は元のまま。
        for body in ("1111,\n#SCROLL 3\n1212,\n1,\n",
                     "1111,\n12\n#SCROLL 3\n12,\n1,\n"):
            old, new, _ = convert(body, F(1, 2), F(3, 2), 90, 90, (2, 4), True)
            a, b = self.same(old, new)
            self.assertEqual([n[3] for n in b[:2] + b[7:]],
                             [n[3] for n in a[:2] + a[7:]])
            self.assertEqual((b[2][3], b[4][3], b[6][3]), (2, 3, 4))
        old, new, _ = convert("1111,\n5008,\n1,\n", 0, 1, tail=True)
        self.same(old, new)

    def test_note_scroll_is_kept(self):
        body = "1111,\n#SCROLL 1.5\n11\n#SCROLL -2\n11,\n#SCROLL 3\n1,\n1,\n"
        for a, b, tail in ((1, 2, False), (1, 2, True), (F(1, 2), F(7, 4), True)):
            old, new, _ = convert(body, a, b, 100, 500, None, tail)
            x, y = self.same(old, new)
            self.assertEqual([n[3] for n in x], [n[3] for n in y])

    def test_pane_span(self):
        from neotja.chart_edit_widget import ChartEditWaveform
        ce = ChartEditWaveform(show_demo=False, show_stereo=False)
        self.addCleanup(ce.deleteLater)
        ce._measure_grid = lambda m: 16
        self.assertIsNone(ce.strobe_span())
        ce.set_selected_measures([2, 3])
        self.assertEqual(ce.strobe_span(), (2, 4, False))
        ce.set_selected_measures([2, 4])                 # 飛び飛び
        self.assertIsNone(ce.strobe_span())
        ce.set_selected_measures([])
        a, b = (1, F(15, 16)), (2, F(15, 16))
        ce._range_start, ce._range_end = a, b
        self.assertEqual(ce.strobe_span(), (F(31, 16), F(47, 16), False))   # Tab の帯
        ce._drag_range = (a, b, False)        # 小節の少し左から終わりまで囲んだ
        self.assertEqual(ce.strobe_span(), (2, 3, False))
        ce._range_end = (3, F(0))             # 少し行き過ぎた
        ce._drag_range = (a, (3, F(0)), False)
        self.assertEqual(ce.strobe_span(), (2, 3, False))
        ce.clear_range()
        ce.set_selection({("note", F(5, 4)), ("note", F(3, 2))})
        self.assertEqual(ce.strobe_span(), (F(5, 4), F(3, 2), True))
        ce.set_selection({("note", F(5, 4))})
        self.assertEqual(ce.strobe_span(), (F(5, 4), F(21, 16), False))

    def test_dialog_enter_flow(self):
        from neotja.dialogs.convert_preview import PreviewContext
        from neotja.dialogs.strobe_convert_dialog import StrobeConvertDialog
        text = HEAD + "1111,\n1212,\n1,\n#END\n"
        host, got = QWidget(), []
        d = StrobeConvertDialog(host, StrobeRange(text, spans_of(text), 1, 2),
                                got.append, TJACourseAnalyzer({}),
                                PreviewContext("1111,", "1,", 170))
        d.show()
        d.activateWindow()
        QTest.qWait(30)
        self.assertIs(d.focusWidget(), d.ed_start)
        QTest.keyClicks(d.ed_start, "50")
        self.assertEqual(d.ed_end.text(), "500")
        self.assertEqual(d.ed_note.text(), "1")
        d.ed_note.setText("2")                # 打つまでは開始と同じ値
        self.assertEqual(d.ed_note_end.text(), "2")
        QTest.keyClick(d.ed_start, Qt.Key_Return)
        QTest.keyClicks(d.ed_end, "70")
        d._convert()
        d.preview.rebuild()
        cp = d.preview.lane.cp._preview_data_cache
        self.assertEqual(len([n for n in cp["notes"] if n[1] != "0"]), 9)
        self.assertAlmostEqual(d.preview.seek.b - d.preview.seek.a, 240 / 170, 5)
        QTest.keyClick(d.ed_end, Qt.Key_Return)
        self.assertFalse(d.isVisible())
        self.assertIn("#SCROLL 50.014", got[0])     # 頭は音符
        self.assertIn("#SCROLL 70.000", got[0])
        d.deleteLater()
        host.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
