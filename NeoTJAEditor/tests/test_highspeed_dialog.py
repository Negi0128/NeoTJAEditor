"""ハイスピ変換の窓: Enter の動線・消した欄・プレビューの譜面。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QWidget

from neotja.dialogs.convert_preview import PreviewContext
from neotja.dialogs.highspeed_dialog import HighSpeedDialog
from neotja.tja_analyzer import TJACourseAnalyzer

app = QApplication.instance() or QApplication([])
BODY = "1111,\n2222,"


class HighSpeedDialogTest(unittest.TestCase):
    def setUp(self):
        self.host = QWidget()
        self.got = []
        self.dlg = None

    def tearDown(self):
        if self.dlg is not None:
            self.dlg.close()
            self.dlg.deleteLater()
        self.host.deleteLater()
        app.processEvents()

    def make(self, body=BODY, **kw):
        kw.setdefault("base_bpm", 120)
        kw.setdefault("base_scroll", 1)
        kw.setdefault("analyzer", TJACourseAnalyzer({}))
        kw.setdefault("context", PreviewContext("", "", 120, (4, 4), 1))
        self.dlg = HighSpeedDialog(self.host, body, self.got.append, **kw)
        self.dlg.show()
        self.dlg.activateWindow()
        QTest.qWait(30)
        return self.dlg

    def test_enter_flow(self):
        d = self.make()
        self.assertIs(d.focusWidget(), d.ed_start)
        self.assertEqual(d.ed_start.selectedText(), "1")
        QTest.keyClicks(d.ed_start, "2")
        QTest.keyClick(d.ed_start, Qt.Key_Return)
        self.assertEqual(self.got, [])
        self.assertIs(d.focusWidget(), d.ed_end)
        QTest.keyClick(d.ed_end, Qt.Key_Return)      # 空のままでは閉じない
        self.assertEqual(self.got, [])
        self.assertTrue(d.isVisible())
        QTest.keyClicks(d.ed_end, "4")
        QTest.keyClick(d.ed_end, Qt.Key_Return)
        self.assertEqual(len(self.got), 1)
        self.assertFalse(d.isVisible())
        self.assertTrue(self.got[0].startswith("#SCROLL 2.000\n1"))
        self.assertIn("#SCROLL 4.000\n2,", self.got[0])

    def test_mode_is_gone(self):
        d = self.make()
        self.assertEqual(d.findChildren(QComboBox), [d.cb_tail])

    def test_preview_follows_numbers(self):
        d = self.make()
        d.ed_end.setText("3")
        d.preview.rebuild()
        notes = d.preview.lane.cp._preview_data_cache["notes"]
        self.assertEqual(len(notes), 8)              # 範囲の音符だけ
        self.assertAlmostEqual(notes[7][3], 3.0)
        self.assertAlmostEqual(d.preview.seek.lo, 2.0)    # 頭の空き1小節のあと
        self.assertAlmostEqual(d.preview.seek.hi, 6.0)
        self.assertAlmostEqual(notes[0][0], 2.0)

    def test_context_fills_cut_measures(self):
        text = ("BPM:120\nCOURSE:Oni\n#START\n3,\n#SCROLL 2\n1122,\n1111,\n"
                "2211,\n#N\n1,\n#END\n")
        at = lambda p: (120, (4, 4), 1)

        def build(a, b):
            c = PreviewContext.from_text(text, a, b, at)
            d, lo, hi = c.build(TJACourseAnalyzer({}), text[a:b])
            return [(round(n[0] - lo, 3), n[1]) for n in d["notes"]
                    if n[1] != "0"], hi - lo
        i = text.index("22,")                        # 小節の途中から途中まで
        notes, span = build(i, text.index("11,\n#N"))
        self.assertEqual([n[0] for n in notes], [1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5])
        self.assertAlmostEqual(span, 6.0)
        i = text.index("1111,")                      # カンマを選び忘れた1小節
        self.assertEqual(build(i, i + 4), build(i, i + 5))
        self.assertAlmostEqual(build(i, i + 5)[1], 2.0)

    def test_state_does_not_leak_between_courses(self):
        from types import SimpleNamespace
        from neotja.main_window import MainWindow
        text = ("BPM:150\nCOURSE:Oni\n#START\n#BPMCHANGE 90\n#SCROLL 3\n1,\n#END\n"
                "COURSE:Hard\n#START\n1,\n#END\n")
        win = SimpleNamespace(_HDR_BPM="BPM:", editor=SimpleNamespace(
            toPlainText=lambda: text))
        at = lambda s: MainWindow._state_before(win, text.rindex(s))
        self.assertEqual(at("1,"), (150.0, (4, 4), None))
        self.assertEqual(MainWindow._state_before(win, text.index("1,")),
                         (90.0, (4, 4), 3.0))


if __name__ == "__main__":
    unittest.main()
