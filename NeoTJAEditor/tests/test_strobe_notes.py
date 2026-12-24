"""ストロボの中の音符を直接置く・動かす(実験的機能)。"""
import unittest
from fractions import Fraction as F

from gui_support import editor_session, open_test_chart, real_qt_test
from neotja import note_edit
from neotja.dialogs.strobe_dialog import CURVES, MODES, build_strobe
from neotja.strobe_notes import edit, marked_runs
from test_strobe_convert import HEAD, convert, play, spans_of


def rng_of(text):
    lines = text.split("\n")
    return lines.index("#START"), lines.index("#END") + 1


class StrobeNotesTest(unittest.TestCase):
    def setUp(self):
        self.old, self.text, _ = convert("1111,\n1000200010102000,\n1111,\n", 1, 2, 100, 500)
        self.run_ = marked_runs(self.text, spans_of(self.text))[0]

    def at(self, text, q):
        """ストロボの頭から q(全音符の長さ)の位置。"""
        bars = [b[0] for b in play(text)[1]]
        lo, hi = marked_runs(text, spans_of(text))[0]
        t = bars[lo] + float(q) * 240 / 170
        i = max(m for m in range(lo, hi + 1) if bars[m] <= t + 1e-9)
        return i + F(max(0.0, (t - bars[i]) / (bars[i + 1] - bars[i]))).limit_denominator(10 ** 6)

    def notes(self, text):
        return [(round(n[0], 4), n[1], round(float(n[3]), 3)) for n in play(text)[0]]

    def do(self, text, **kw):
        got = edit(text, rng_of(text), **kw)
        return got["text"]

    def test_put_toggle_erase(self):
        want = convert("1111,\n1010200010102000,\n1111,\n", 1, 2, 100, 500)[1]
        new = self.do(self.text, sets=[(self.at(self.text, F(1, 8)), "1", True)])
        self.assertEqual(new, want)
        same = self.do(new, sets=[(self.at(new, F(1, 8)), "3", True)])
        self.assertEqual(same, self.text)               # 同じ色なら消える
        flip = self.do(new, sets=[(self.at(new, F(1, 8)), "2", True)])
        self.assertEqual(flip, convert("1111,\n1020200010102000,\n1111,\n",
                                       1, 2, 100, 500)[1])

    def test_move_inside_and_across(self):
        a, b = self.at(self.text, F(1, 4)), self.at(self.text, F(3, 8))
        new = self.do(self.text, moves=[(a, b)])
        self.assertEqual(self.notes(new), self.notes(convert(
            "1111,\n1000002010102000,\n1111,\n", 1, 2, 100, 500)[1]))
        out = self.do(self.text, moves=[(a, F(1, 8))])
        self.assertEqual(self.notes(out), self.notes(convert(
            "12101010,\n1000000010102000,\n1111,\n", 1, 2, 100, 500)[1]))
        into = self.do(self.text, moves=[(F(1, 4), self.at(self.text, F(1, 8)))])
        self.assertEqual(self.notes(into), self.notes(convert(
            "1011,\n1010200010102000,\n1111,\n", 1, 2, 100, 500)[1]))

    def test_generated_keeps_its_lines(self):
        # 「ストロボ生成」で作ったものの刻みと値は変えない。
        for mode in MODES:
            made = build_strobe(mode, F(170), 120, F(1), 90, 30, CURVES[2], 3)
            text = HEAD + "1111,\n" + made + "\n1111,\n#END\n"
            before = play(text)[1]
            new = self.do(text, sets=[(self.at(text, F(1, 4)), "1", True)])
            after = play(new)[1]
            self.assertEqual(len(play(new)[0]), 9, mode)
            self.assertAlmostEqual(play(new)[0][4][0], 1.25 * 240 / 170, 5)
            self.assertAlmostEqual(before[-1][0], after[-1][0], 6)
            self.assertLess(abs(len(before) - len(after)), len(before) * .3 + 3, mode)

    def test_irregular_keeps_values(self):
        text = self.text.replace("#SCROLL 200.", "#SCROLL -7.")
        new = self.do(text, sets=[(self.at(text, F(1, 8)), "1", True)])
        self.assertGreater(new.count("#SCROLL -7."), text.count("#SCROLL -7.") * .9)


class StrobeNotesGuiTest(unittest.TestCase):
    @real_qt_test
    def test_edit_in_pane(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.resize(1500, 900)
            win.show()
            body = convert("1111,\n1000200010102000,\n1111,\n", 1, 2, 100, 500)[1]
            body = body.split("#START\n")[1].split("#END")[0]
            open_test_chart(win, root, body, bpm=170)
            win.preview_dock.show_chart_edit()
            QTest.qWait(300)
            ce = win.preview_dock.chart_edit
            self.assertFalse(ce._strobe_runs())             # 既定はオフ
            win.config_data["strobe_note_edit"] = True
            ce.forget_strobes()
            run = ce._strobe_runs()[0]
            text = win.editor.toPlainText()
            bar = 240 / 170
            head = ce._bar_time(run["lo"])

            def q():
                return round((ce.cursor_time() - head) / bar * 16, 4)
            ce.set_cursor_address(run["lo"], 0)
            seen = [q()]
            for _ in range(16):
                QTest.keyClick(ce, Qt.Key_Right)
                seen.append(q())
            self.assertEqual(seen, list(range(17)))
            for _ in range(14):
                QTest.keyClick(ce, Qt.Key_Left)
            self.assertEqual(q(), 2)
            QTest.keyClick(ce, Qt.Key_F)
            self.assertEqual(q(), 2)                        # カーソルは動かない
            put = win.editor.toPlainText()
            self.assertNotEqual(put, text)
            # つかんで 1/16 を2つぶん右へ。
            key = min((k for k in ce._objects_by_key if k[0] == "note"),
                      key=lambda k: abs(ce._time_of_pos(k[-1]) - head - bar / 8)) \
                if ce._objects() is not None else None
            ce.set_selection({key})
            dx = bar / 8 / ce._seconds_per_pixel()
            ce._note_drag = {"obj": key, "dx": dx, "anchor": key[-1],
                             "view0": ce.view_start, "ctrl": False}
            ce._finish_note_drag()
            got = [round((ce._time_of_pos(k[-1]) - head) / bar * 16, 3)
                   for k in ce.selection()]
            self.assertEqual([round(x) for x in got], [4])
            win.editor.undo()
            self.assertEqual(win.editor.toPlainText(), put)
            win.editor.undo()
            self.assertEqual(win.editor.toPlainText(), text)


if __name__ == "__main__":
    unittest.main()
