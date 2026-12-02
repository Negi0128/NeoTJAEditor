# 作譜モード: 風船を右クリック →「打数…」で BALLOON: の値を直す
# (利用者の指定 2026-12-02)。何番目の値かは解析側と同じ数え方。
import os
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEOTJA_USER_DIR", tempfile.mkdtemp(prefix="neotja-user-"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from neotja import note_edit  # noqa: E402

SHOT = os.environ.get("NEOTJA_BALLOON_SHOT")

BRANCH_TJA = (
    "TITLE:t\nBPM:120\nOFFSET:0\nCOURSE:oni\nBALLOON:5,6,7,8\n#START\n"
    "7008,\n"
    "#BRANCHSTART p,0,0\n"
    "#N\n7008,\n"
    "#E\n7008,\n"
    "#M\n9008,\n"
    "#BRANCHEND\n"
    "7008,\n"
    "#END\n")


def _course_range(text):
    lines = text.split("\n")
    s = next(i for i, l in enumerate(lines) if l.startswith("#START")) + 1
    e = next(i for i, l in enumerate(lines) if l.startswith("#END")) + 1
    return (s, e)


class BalloonCountOpTests(unittest.TestCase):
    def test_sets_the_value_matching_the_analyzer_order(self):
        from neotja.tja_analyzer import TJACourseAnalyzer
        rng = _course_range(BRANCH_TJA)
        for level in ("N", "E", "M"):
            with self.subTest(level=level):
                with note_edit.editing_branch(level):
                    r = note_edit.run_op(BRANCH_TJA, rng, {
                        "kind": "balloon_count", "a": (2, 0), "grid": 4,
                        "count": 99})
                self.assertIsNotNone(r)
                self.assertIn("BALLOON:", r["text"])
                tl = TJACourseAnalyzer({}).build_preview_timeline(
                    r["text"], branch_level=level)
                spans = sorted(tl["balloons"] + tl["kusudamas"])
                self.assertEqual([s[-1] for s in spans][-1], 99)

    def test_not_a_balloon_does_nothing(self):
        rng = _course_range(BRANCH_TJA)
        self.assertIsNone(note_edit.run_op(BRANCH_TJA, rng, {
            "kind": "balloon_count", "a": (0, 1), "grid": 4, "count": 3}))

    def test_rounded_position_still_finds_septuplet_balloon(self):
        # 7連符の頭(1/7)を画面側で 1/192 に丸めた位置(27/192)から呼んでも
        # 黙って何もしない、にならない。
        t = "COURSE:oni\nBALLOON:5\n#START\n0700008,\n#END\n"
        rng = _course_range(t)
        r = note_edit.run_op(t, rng, {"kind": "balloon_count", "a": (0, 27),
                                      "grid": 192, "count": 10})
        self.assertIsNotNone(r)
        self.assertIn("BALLOON:10", r["text"])


class BalloonPopupTests(unittest.TestCase):
    def test_right_click_balloon_sets_count_as_one_undo(self):
        from gui_support import editor_session, real_qt_test

        @real_qt_test
        def run():
            from PySide6.QtTest import QTest
            with editor_session() as (win, root):
                with wave.open(str(root / "test.wav"), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(44100)
                    w.writeframes(b"\x00\x00" * 44100 * 10)
                text = ("TITLE:t\nBPM:120\nOFFSET:0\nWAVE:test.wav\nCOURSE:oni\n"
                        "BALLOON:5,7\n#START\n1111,\n7008,\n1111,\n7008,\n#END\n")
                path = root / "test.tja"
                path.write_text(text, encoding="cp932")
                win._open_path(str(path))
                dock = win.preview_dock
                for _ in range(250):
                    if dock.btn_play.isEnabled() and not dock.is_decoding():
                        break
                    QTest.qWait(20)
                    time.sleep(0.005)
                dock.set_game_preview_visible(True)
                dock.show_chart_edit()
                ce = dock.chart_edit
                ce.set_follow_window(8)
                ce.scroll_view_to(-ce.offset, animate=False)
                QTest.qWait(250)
                top, h = ce._row_rects()["note"]
                bal = [s for s in ce._span_audio if s[2] == "balloon"]
                self.assertEqual(len(bal), 2)
                x = ce._sec_to_x(bal[1][0])
                menu = ce._build_command_menu(x, top + h // 4)
                act = [a for a in menu.actions() if a.data() == "balloon_count"]
                self.assertEqual(len(act), 1)
                act[0].trigger()
                popup = ce._cmd_popup
                self.assertEqual(popup.edit.text(), "7")
                if SHOT:
                    from PySide6.QtGui import QFontDatabase
                    fid = QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\meiryo.ttc")
                    fam = (QFontDatabase.applicationFontFamilies(fid) or [""])[0]
                    popup.setStyleSheet(popup.styleSheet()
                                        + "* { font-family: '%s'; font-size: 13px; }" % fam)
                    popup.edit.deselect()
                    QTest.qWait(100)
                    popup.grab().save(SHOT)
                popup.edit.setText("abc")
                popup.accept()                       # 数でなければ閉じない
                self.assertTrue(popup.isVisible())
                popup.edit.setText("20")
                popup.accept()
                QTest.qWait(50)
                self.assertIn("BALLOON:5,20", win.editor.toPlainText())
                win.editor.undo()
                self.assertIn("BALLOON:5,7", win.editor.toPlainText())
                # 風船でない所では出ない
                x2 = ce._sec_to_x(bal[0][0] - 1.5)   # 1小節目の音符の所
                menu2 = ce._build_command_menu(x2, top + h // 4)
                self.assertFalse([a for a in menu2.actions()
                                  if a.data() == "balloon_count"])
        run()


if __name__ == "__main__":
    unittest.main()
