"""段位道場の読み込み(TNDE の段位TJA と Anasoko の dani.json)。"""
import json
import os
import tempfile
import unittest

from neotja.player import dan

TJA = """TITLE:十段
COURSE:Dan
LEVEL:10
BPM:150
WAVE:
BALLOON:5,7,9
EXAM1:g,98,100,m
EXAM2:jb,7,4,l
#START
#NEXTSONG 曲1,--だれか,アニメ,1.ogg,0,0
EXAM3:r,25,35,m
#DELAY 0.5
#BPMCHANGE 200
1070000080000000,
#NEXTSONG A\\, B,,ゲーム,2.ogg,0,0,Edit,9,true
EXAM3:r,30,40,m
7008,
9008,
#END
"""
SONG = "TITLE:%s\nSUBTITLE:--S\nBPM:120\nWAVE:a.ogg\nCOURSE:Edit\nLEVEL:9\n#START\n2,\n#END\n" \
       "COURSE:Oni\nLEVEL:8\n#START\n1,\n#END\n"


def put(folder, name, text, enc="utf-8"):
    path = os.path.join(folder, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding=enc) as f:
        f.write(text)
    return path


class DanLoad(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def test_tnde(self):
        d = dan.load(put(self.dir, "x/十段.tja", TJA, "cp932"))
        self.assertEqual((d.title, d.gauge), ("十段", (98, 100)))
        self.assertEqual([(s.title, s.subtitle, s.course, s.level, s.hidden) for s in d.songs],
                         [("曲1", "だれか", "Oni", 10, False), ("A, B", "", "Edit", 9, True)])
        self.assertEqual(d.exams, [dan.Exam("Miss", ((7, 4),)),
                                   dan.Exam("Roll", ((25, 35), (30, 40)))])
        # 風船の数は曲ごとに分け、BPM は前の曲から続く。
        self.assertIn("BALLOON:5\n", d.songs[0].text)
        self.assertIn("BALLOON:7,9\n", d.songs[1].text)
        self.assertIn("BPM:200\n", d.songs[1].text)

    def test_caption(self):
        def tja(where, title):
            d = dan.load(put(self.dir, where + "/a.tja", TJA.replace("十段", title)))
            return d.title, d.caption
        self.assertEqual(tja("1", "十段"), ("十段", ""))
        self.assertEqual(tja("1", "外伝 夏"), ("外伝", "外伝 夏"))
        self.assertEqual(tja("06 外伝", "夏の陣"), ("外伝", "夏の陣"))
        self.assertEqual(tja("7", "挑戦！フルコンボ"), ("外伝", "挑戦！フルコンボ"))
        self.assertEqual(tja("x", "夏の陣"), ("外伝", "夏の陣"))
        for name, want in (("CBK段位道場 十段", "十段"), ("十段 2026夏", "十段"), ("十段（表）", "十段"),
                           ("挑戦！CBK段位十段 Part2（まる）", "外伝"), ("初段階の練習", "外伝")):
            self.assertEqual(tja("7", name), (want, name))
        put(self.dir, "s/20,挑戦！CBK段位十段 Part2/a.tja", SONG % "歌")
        d = dan.load(self._json("s/20,挑戦！CBK段位十段 Part2", ["a.tja"]))
        self.assertEqual((d.title, d.caption), ("外伝", "挑戦！CBK段位十段 Part2"))
        put(self.dir, "s/19, 外伝/a.tja", SONG % "歌")
        d = dan.load(self._json("s/19, 外伝", ["a.tja"], title="ランダム段位"))
        self.assertEqual((d.title, d.caption), ("外伝", "ランダム段位"))

    def test_ordinary_tja_is_not_dan(self):
        self.assertIsNone(dan.load(put(self.dir, "a.tja", SONG % "A")))

    def test_grade(self):
        miss, roll = dan.Exam("Miss", ((7, 4),)), dan.Exam("Roll", ((25, 35), (30, 40)))
        self.assertEqual([miss.grade(v) for v in (3, 4, 6, 7)], [2, 1, 1, 0])
        self.assertEqual([roll.grade(v, 1) for v in (29, 30, 39, 40)], [0, 1, 1, 2])

    def _json(self, name, paths, **kw):
        d = {"title": "", "tja_Path": paths, "tja_Diff": [3] * len(paths),
             "tja_Genre": ["G"] * len(paths), "tja_Hidden": [False] * len(paths),
             "theme_Genre": ["Good"], "theme_Gauge": {"red": 100.0, "gold": 100.0},
             "theme_Borders": [{"values": [{"red": 20, "gold": 15}]}]}
        d.update(kw)
        return put(self.dir, name + "/dani.json", json.dumps(d), "utf-8-sig")

    def test_json(self):
        for n in ("2,三級", "14,十段"):
            put(self.dir, "set/%s/fumen/a.tja" % n, SONG % "歌")
            self._json("set/" + n, ["fumen\\a.tja"])
        s, = dan.find_sets(self.dir)
        self.assertEqual((s.name, [d.title for d in s.dans]), ("set", ["三級", "十段"]))
        song = s.dans[0].songs[0]
        self.assertEqual((song.title, song.course, song.level), ("歌", "Oni", 8))
        self.assertNotIn("2,\n", song.text)

    def test_json_problems_are_reported(self):
        put(self.dir, "out.tja", SONG % "X")
        self._json("set/1,a", ["..\\..\\out.tja"])     # 段位のフォルダの外
        self._json("set/2,b", ["fumen\\none.tja"])
        put(self.dir, "set/3,c/dani.json", "{")
        s, = dan.find_sets(self.dir)
        self.assertEqual([(f.title, f.why) for f in s.failed], [
            ("a", "1曲目の場所が段位のフォルダの外です"),
            ("b", "1曲目の譜面が見つかりません: " + os.path.join("fumen", "none.tja")),
            ("c", "dani.json の 1行目の書き方が違います")])

    def test_every_missing_song_is_told(self):
        put(self.dir, "set/21,/fumen/a.tja", SONG % "歌")
        self._json("set/21,", ["fumen\\x.tja", "fumen\\a.tja", "fumen\\a.tja"], tja_Diff=[3, 3, 0])
        self._json("set/22,b", ["fumen\\a.tja"], tja_Diff=None)
        s, = dan.find_sets(self.dir)
        self.assertEqual([f.title for f in s.failed], ["21", "b"])
        self.assertEqual([x.split(":")[0] for x in s.failed[0].why.splitlines()],
                         ["1曲目の譜面が見つかりません", "3曲目の譜面に Easy がありません"])


if __name__ == "__main__":
    unittest.main()
