"""COURSE: の書き方(日本語・裏の別名・コメント付き)を、一覧も譜面も同じに読む。"""
import os
import tempfile
import unittest

from neotja.player import song_lists
from neotja.tja_analyzer import TJACourseAnalyzer


class CourseNameTests(unittest.TestCase):
    def test_list_and_chart_agree(self):
        want = {"おに": "Oni", "鬼": "Oni", "裏": "Edit", "おに裏": "Edit", "鬼（裏）": "Edit",
                "ura oni": "Edit", "むずかしい": "Hard", "ふつう": "Normal", "簡単": "Easy",
                "Edit // 裏": "Edit", "3": "Oni", "oni": "Oni"}
        with tempfile.TemporaryDirectory() as d:
            for i, (name, key) in enumerate(want.items()):
                text = "TITLE:a\nBPM:120\nCOURSE:%s\nLEVEL:9\n#START\n1,\n#END\n" % name
                path = os.path.join(d, "%d.tja" % i)
                with open(path, "w", encoding="utf-8-sig") as f:
                    f.write(text)
                self.assertEqual(song_lists.song_info(path)["courses"], [(key, 9)], name)
                got = TJACourseAnalyzer({}).parse_courses(text)
                self.assertEqual([c["key"] for c in got], [key], name)

    def test_unknown_stays(self):
        from neotja.start_screen import course_name
        self.assertEqual([course_name(v) for v in ("Dan", "6", "なにか")],
                         ["Dan", "Dan", "なにか"])


if __name__ == "__main__":
    unittest.main()
