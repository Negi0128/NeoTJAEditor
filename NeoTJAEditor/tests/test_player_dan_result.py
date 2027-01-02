"""段位の成績: 数のまとめ・控え・画面の動き。"""
import os
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import gui_support  # noqa: F401
from neotja.player import dan, dan_records, dan_result
from neotja.player.dan_board import Row
from test_dan import TJA, put


def result(d, rolls=(30, None), miss=5, seal=(1, 0), score=900):
    songs = [dict(good=3, ok=1, bad=0, rolls=r, score=450) for r in rolls if r is not None]
    roll = d.exams[1]
    rows = [[Row("Miss", 7, True, False, miss, 1, True)],
            [None if r is None else Row("Roll", roll.limit(i)[0], False, True, r, roll.grade(r, i), True)
             for i, r in enumerate(rolls)]]
    return dict(songs=songs, rows=rows, gauge=(100, 2), score=score, good=6, ok=2, bad=0, rolls=60,
                max_combo=8, hits=68, seal=seal, best_score=None, new=True,
                best={"Gauge": 100, "Miss": miss, "Roll": list(rolls)})


class DanResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dan = dan.load(put(self.tmp.name, "a/十段.tja", TJA))

    def test_records_keep_the_best_of_each(self):
        path = os.path.join(self.tmp.name, "r.json")
        rec = dan_records.DanRecords(path)
        self.assertIsNone(rec.get(self.dan))
        self.assertEqual(rec.add(self.dan, result(self.dan, (30, None), 5, (0, 0), 900)), (None, True))
        self.assertIsNone(rec.get(self.dan)["seal"])
        self.assertEqual(rec.add(self.dan, result(self.dan, (28, 31), 3, (1, 2), 800)), (900, False))
        rec.add(self.dan, result(self.dan, (26, 40), 6, (0, 0), 700))
        # 読み直しても、場所を移しても、同じ段位とわかる。
        moved = dan.load(put(self.tmp.name, "b/x.tja", TJA))
        got = dan_records.DanRecords(path).get(moved)
        self.assertEqual((got["score"], got["seal"]), (900, (1, 2)))
        self.assertEqual(got["best"], {"Gauge": 100, "Miss": 3, "Roll": [30, 40]})
        other = dan.load(put(self.tmp.name, "c/x.tja", TJA.replace("jb,7,4", "jb,6,4")))
        self.assertIsNone(rec.get(other))

    def test_broken_record_file_is_kept_aside(self):
        path = put(self.tmp.name, "r.json", "{")
        self.assertIsNone(dan_records.DanRecords(path).get(self.dan))
        self.assertTrue(os.path.isfile(path + ".broken"))

    def _page(self, res):
        page = dan_result.DanResultPage({})
        self.addCleanup(page.deleteLater)
        page.resize(1280, 659)
        page.show()
        heard, went = [], []
        page.sound_requested.connect(heard.append)
        page.retry_requested.connect(lambda: went.append("retry"))
        page.back_requested.connect(lambda: went.append("back"))
        page.set_result(self.dan, "", res)
        return page, heard, went

    def _later(self, page, sec):
        page._t0 = time.perf_counter() - sec
        page._tick()
        self.assertFalse(page.grab().isNull())

    def test_two_pages_then_buttons(self):
        page, heard, went = self._page(result(self.dan, (30, 40)))
        QTest.keyClick(page, Qt.Key_F)              # 画面が明ける前は効かない
        self.assertEqual((page.page, heard), (0, []))
        page.start()
        self._later(page, 1)
        self._later(page, 3.2)
        self.assertEqual(heard, ["pom"] * 8)        # 2秒ごとに、1曲の4つの数
        self._later(page, 60)
        self.assertEqual(page.page, 0)              # 放っておいても進まない
        page.start()
        QTest.keyClick(page, Qt.Key_F)              # 出ている途中は、残りを出すだけ
        QTest.keyClick(page, Qt.Key_J)              # 続けて叩いた面では進まない
        self.assertEqual((page.page, page.moving()), (0, False))
        heard.clear()
        self._later(page, 60)
        QTest.keyClick(page, Qt.Key_J)
        self.assertEqual((page.page, page.btn_back.isHidden()), (1, False))
        self._later(page, dan_result.TURN / 2)      # 1枚目が溶けていく
        self.assertTrue(0 < page._veil.rate < 1)
        self._later(page, dan_result.TURN)
        self.assertTrue(page._veil.isHidden())
        self._later(page, .5)
        self.assertNotIn("dan_red", heard)
        self._later(page, dan_result.SEAL_AT + .05)
        self._later(page, 5)
        self.assertEqual(heard, ["don"] + ["pom"] * 7 + ["gauge", "dan_red"])
        QTest.keyClick(page.btn_retry, Qt.Key_K)
        self.assertTrue(page._timer.isActive())
        page.btn_back.setFocus()
        QTest.keyClick(page.btn_back, Qt.Key_F)
        QTest.keyClick(page.btn_back, Qt.Key_Escape)
        self.assertEqual(went[-1], "back")

    def test_fail_sound_once_when_skipped(self):
        page, heard, _went = self._page(result(self.dan, (30, None), seal=(0, 0)))
        page.start()
        page.finish()
        page.next_page()
        page.finish()
        self._later(page, 9)
        self.assertEqual(heard.count("dan_fail"), 1)


if __name__ == "__main__":
    unittest.main()
