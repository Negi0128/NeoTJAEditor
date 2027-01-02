"""選曲の絵(player/stage.py): 並び・押した所・戻る・並べ替え・検索の欄。

実行: アプリのフォルダで `PYTHONPATH="tests;." .venv/Scripts/python.exe -m unittest test_player_stage`
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from neotja.player.library_view import LibraryView  # noqa: E402


def wait(ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)


class StageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "ジャンル"
        self.root.mkdir()
        (self.root / "box.def").write_text("#TITLE:ためし\n#BACKCOLOR:#12484c", encoding="utf-8")
        for i in range(6):
            (self.root / ("s%d.tja" % i)).write_text(
                "TITLE:曲%d\nCOURSE:Oni\nLEVEL:%d\n#START\n1,\n#END\n" % (i, i + 1),
                encoding="utf-8")
        self.cfg = {"player_folders": [self.tmp.name], "master_volume": 0.0}
        self.lib = LibraryView(self.cfg, lambda: None)
        self.lib.setAttribute(Qt.WA_DontShowOnScreen)
        self.lib.resize(1280, 658)
        self.lib.show()
        self.st = self.lib.stage
        self.sounds = []
        self.lib.sound_requested.connect(self.sounds.append)

    def tearDown(self):
        self.lib.shutdown()
        self.lib.close()
        self.tmp.cleanup()

    def texts(self):
        return [self.st.describe(w)["text"] for w in self.st.items]

    def click(self, i):
        x, y, h = next((r[1], r[2], r[3]) for r in self.st._rows() if r[0] == i)
        QTest.mouseClick(self.st, Qt.LeftButton, pos=QPointF(x + 60, y + h / 2).toPoint())
        wait(60)

    def open_folder(self):
        self.lib.show_folders()
        wait(300)
        self.assertEqual(self.texts(), ["戻る", "ためし", "フォルダを追加"])
        for _ in range(60):                 # 曲の数は裏で数える
            if self.st.describe(self.st.items[1])["right"]:
                break
            wait(50)
        self.assertEqual(self.st.describe(self.st.items[1])["right"], "6曲")
        self.assertEqual(self.st.describe(self.st.items[1])["chip"].name(), "#12484c")
        self.click(1)
        wait(500)

    def test_click_selects_then_decides(self):
        self.open_folder()
        self.assertEqual(self.texts(), ["戻る", "並び替え"] + ["曲%d" % i for i in range(6)])
        self.assertEqual(self.st.index, -1)
        chosen = []
        self.lib.song_chosen.connect(chosen.append)
        self.click(3)
        self.assertTrue(self.lib.selected_path().endswith("s1.tja"))
        self.assertEqual(self.st.index, 3)
        wait(500)
        self.assertEqual(self.st.describe(self.st.items[3])["right"], "★2")
        self.assertEqual(chosen, [])
        self.click(3)
        self.assertEqual(len(chosen), 1)

    def test_title_size_does_not_depend_on_where_the_row_is(self):
        self.open_folder()
        sizes = []
        fit = self.st._title_fit
        self.st._title_fit = lambda s, d, t: (sizes.append((t, fit(s, d, t))), fit(s, d, t))[1]
        d = dict(self.st.describe(self.st.items[3]), text='とても長い曲名' * 4, right='★10')
        from PySide6.QtGui import QImage, QPainter
        s = self.st._s()
        for x in (500.0, 560.0, 620.0):
            im = QImage(1280, 200, QImage.Format_ARGB32)
            p = QPainter(im)
            self.st._draw_row(p, s, d, x, 0.0, 90.0, 1.0, 1280.0)
            p.end()
        self.assertEqual(len({v for _t, v in sizes}), 1)
        # 選ばれていく途中は、前後のあいだの大きさ。
        a, m, b = (fit(s, d, t)[0] for t in (0.0, 0.5, 1.0))
        self.assertAlmostEqual(m, (a + b) / 2)

    def test_best_score_and_crown(self):
        self.st.best_of = lambda p, c: (1002340, 'gold') if p.endswith('s1.tja') else None
        self.open_folder()
        got = [(d['score'], d['crown']) for d in map(self.st.describe, self.st.items)]
        self.assertEqual(got, [('', None)] * 3 + [('1,002,340', 'gold')] + [('', None)] * 4)
        self.click(3)
        wait(300)
        self.assertFalse(self.st.grab().isNull())

    def test_neighbour_titles_are_made_ahead(self):
        self.open_folder()
        rows = [w for w in self.st.items if hasattr(w, "thumb")]
        self.lib.stage_click(rows[1])
        for _ in range(60):
            wait(50)
            if all(self.st._text_of(w)[0].pm is not None for w in rows[:5]):
                break
        self.assertTrue(all(self.st._text_of(w)[0].pm is not None for w in rows[:5]))
        # ジャケットが届いても、曲名の大きさと場所は変わらない
        from unittest import mock
        from PySide6.QtGui import QPixmap
        row = rows[0]
        self.st._art.pop(row.path, None)
        self.st._jackets.clear()
        with mock.patch("neotja.chart_art.existing_art", return_value="x.png"):
            before = self.st._text_of(row)
        self.st._art[row.path] = (QPixmap(8, 8), None)
        self.assertEqual(before, self.st._text_of(row))
        self.st._art[row.path] = (None, None)
        self.assertNotEqual(before[1], self.st._text_of(row)[1])

    def test_back_goes_up_one_level_each(self):
        self.open_folder()
        home = []
        self.lib.home_requested.connect(lambda: home.append(1))
        self.click(0)
        self.assertEqual(self.texts()[1], "ためし")
        self.assertEqual(home, [])
        self.assertEqual(self.sounds[-1], "back")
        n = self.sounds.count("back")
        self.click(0)
        self.assertEqual(home, [1])
        self.assertEqual(self.sounds.count("back"), n + 1)      # 1回だけ
        self.lib.pad_key(Qt.Key_Escape)
        self.assertEqual(home, [1, 1])
        self.assertEqual(self.sounds.count("back"), n + 2)

    def test_sort_row_and_wheel(self):
        from neotja.player import song_lists
        self.open_folder()
        before = self.st.describe(self.st.items[1])["right"]
        self.click(1)                       # 板が出て、選ぶと閉じる
        wait(300)
        pn = self.lib.sort_panel
        self.assertTrue(pn.isVisible())
        self.assertEqual([i.text for i in pn.items if i.picked], [before])
        pn.move_by(1)
        pn.decide()
        self.assertFalse(pn.isVisible())
        wait(300)
        after = self.st.describe(self.st.items[1])["right"]
        self.assertNotEqual(before, after)
        self.assertIn(after, song_lists.SORT_LABELS.values())
        self.click(4)
        wait(500)
        path, at = self.lib.selected_path(), self.st._view[0]
        self.st._view_goal = 7.0
        self.st._run()
        wait(500)
        self.assertEqual(self.lib.selected_path(), path)
        self.assertNotEqual(self.st._view[0], at)

    def test_long_titles_are_never_cut(self):
        from PySide6.QtGui import QFontMetricsF
        from neotja.player import look
        for text in ("短い", "DESTRUCTION 3,2,1", "OIIA OIIA Dubstep Remix (Spinning Cat Meme)",
                     "とても長い曲名がどこまでも続いていくので一行には入りきらない譜面その弐",
                     "x" * 120):
            for font in (look.song_font, look.ui_font):
                px, lines = look.fit_text(text, font, 112, 690, 200)
                self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))
                self.assertLessEqual(len(lines) * px * look.LINE, 201)
                fm = QFontMetricsF(font(px))
                self.assertTrue(all(fm.horizontalAdvance(v) <= 692 for v in lines))
                if len(text) < 60:
                    self.assertNotIn("…", "".join(lines))
                    self.assertFalse(look._splits([v + " " for v in lines]))

    def test_search_box_filters_the_list(self):
        self.lib.show_folders()
        wait(50)
        self.assertTrue(self.lib.search_box.isHidden())
        self.open_folder()
        self.assertFalse(self.lib.search_box.isHidden())
        self.lib.search_box.setText("曲4")
        wait(900)
        self.assertIn("曲4", self.texts())
        self.assertNotIn("曲1", self.texts())


if __name__ == "__main__":
    unittest.main()
