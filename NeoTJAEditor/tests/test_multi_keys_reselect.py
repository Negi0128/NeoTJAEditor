# 難易度が1つの譜面を挟んだあとの同時再生(利用者の報告 2026-12-23)。
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


def _tja(*courses):
    return "TITLE:動作確認\nBPM:150\nOFFSET:0\nWAVE:test.wav\n" + "".join(
        "COURSE:%s\nLEVEL:8\n#START\n1111,\n1212,\n#END\n" % c for c in courses)


class MultiKeysReselectTests(unittest.TestCase):
    @real_qt_test
    def test_single_course_chart_in_between(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root, "1111,", bpm=150)
            pd = win.preview_dock

            def put(*courses):
                win.editor.setPlainText(_tja(*courses))
                for _ in range(200):
                    QTest.qWait(20)
                    if [c["key"] for c in pd.available_courses()] == list(courses):
                        return
                self.fail("譜面が届かない")

            put("Edit", "Oni")
            pd.set_bottom_mode(pd.MODE_MULTI)
            self.assertEqual(pd.multi_keys(), ["Edit", "Oni"])
            put("Edit")
            self.assertEqual(pd.bottom_stack.currentIndex(), pd.MODE_TITLE)
            put("Edit", "Oni", "Hard")
            pd.set_bottom_mode(pd.MODE_MULTI)
            self.assertEqual(pd.multi_keys(), ["Edit", "Oni", "Hard"])
            self.assertIs(pd.game_preview_window.scaled_host.content(),
                          pd._multi_screen)
            self.assertEqual(pd.course_button.text(), "難易度: 3本")

            # 自分で2つ選んだものは、入り直しても残る。
            pd.set_multi_keys(["Edit", "Hard"])
            pd.set_bottom_mode(pd.MODE_TITLE)
            pd.set_bottom_mode(pd.MODE_MULTI)
            self.assertEqual(pd.multi_keys(), ["Edit", "Hard"])


if __name__ == "__main__":
    unittest.main()
