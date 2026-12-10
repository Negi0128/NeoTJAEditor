"""難易度を追加: 元にするコースの BPM・拍子を写したひな型を書く(2026-12-10)。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class AddCourseFromSourceTest(unittest.TestCase):
    @real_qt_test
    def test_copies_timing_commands_from_source(self):
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            open_test_chart(win, root, body=(
                "1111,\n#BPMCHANGE 180\n#SCROLL 2\n#GOGOSTART\n2222,\n"
                "#GOGOEND\n#MEASURE 3/4\n12\n#BPMCHANGE 90\n1,"))
            self.assertTrue(win.add_course("Edit", 9, source="Oni", include_scroll=True,
                                           include_gogo=True))
            text = win.editor.toPlainText()
            added = text[text.index("COURSE:Edit"):]
            self.assertEqual(added, "\n".join([
                "COURSE:Edit", "LEVEL:9", "BALLOON:", "SCOREINIT:", "SCOREDIFF:", "",
                "#START", "0,", "#BPMCHANGE 180", "#SCROLL 2", "#GOGOSTART", "0,",
                "#GOGOEND", "#MEASURE 3/4", "00", "#BPMCHANGE 90", "0,", "#END", ""]))
            # 元のコースはそのまま。
            self.assertIn("#GOGOSTART\n2222,", text)
            # カーソルは #START の次の行。
            self.assertEqual(win.editor.textCursor().block().text(), "0,")
            # 1回の undo で消える。
            win.editor.undo()
            self.assertNotIn("COURSE:Edit", win.editor.toPlainText())

    @real_qt_test
    def test_without_source_is_empty_template(self):
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            open_test_chart(win, root, body="#BPMCHANGE 180\n1111,")
            self.assertTrue(win.add_course("Hard", 7))
            text = win.editor.toPlainText()
            self.assertTrue(text.endswith("SCOREDIFF:\n\n#START\n\n#END\n"))
            self.assertEqual(win.editor.textCursor().block().text(), "")


if __name__ == "__main__":
    unittest.main()
