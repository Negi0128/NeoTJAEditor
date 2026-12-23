# 選んでいた難易度が無い譜面でも作譜できる(利用者の報告 2026-12-23)。
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


def _tja(*courses):
    return "TITLE:動作確認\nBPM:150\nOFFSET:0\nWAVE:test.wav\n" + "".join(
        "COURSE:%s\nLEVEL:8\n#START\n1111,\n1212,\n#END\n" % c for c in courses)


class CoursePinTests(unittest.TestCase):
    @real_qt_test
    def test_pinned_course_missing(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root, "1111,", bpm=150)
            pd = win.preview_dock
            pd.show_chart_edit()

            def load(name, *courses):
                path = root / name
                path.write_text(_tja(*courses), encoding="cp932")
                win.editor.modified_lines.clear()
                win.editor.document().setModified(False)
                win._open_path(str(path))
                QTest.qWait(300)

            def can_edit():
                before = win.editor.toPlainText()
                pd.command_panel.placeMarker.emit("GOGO", "on")
                QTest.qWait(200)
                return win.editor.toPlainText() != before

            load("a.tja", "Oni", "Edit")
            win._on_preview_course_selected("Edit")
            # 裏のある譜面なら、開き直しても裏のまま。
            load("b.tja", "Oni", "Edit")
            self.assertEqual(win._preview_course_key(), "Edit")
            # 表だけの譜面: 覚えを消して、表に書ける。
            load("c.tja", "Oni")
            self.assertIsNone(win._preview_course_override)
            self.assertEqual(win._preview_course_key(), "Oni")
            self.assertTrue(can_edit())

            # 裏を選んだまま、本文から裏を消したとき。
            load("d.tja", "Oni", "Edit")
            win._on_preview_course_selected("Edit")
            win.editor.setPlainText(_tja("Oni"))
            QTest.qWait(1000)
            self.assertEqual(win._preview_course_key(), "Oni")
            self.assertTrue(can_edit())


if __name__ == "__main__":
    unittest.main()
