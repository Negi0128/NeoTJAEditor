"""zip / mcz / mc から譜面と音源を取り出して開く。"""
import json
import os
import tempfile
import unittest
import zipfile

from neotja import malody
from neotja.chart_pack import Pack, PackError, is_pack


def _mc(version="Oni Lv.20", mode=5, title="試験/の曲", **more):
    d = {"meta": {"mode": mode, "version": version,
                  "song": {"title": "Test", "titleorg": title,
                           "artist": "だれか"},
                  "mode_ext": {"bar_begin": 0}},
         "time": [{"beat": [0, 0, 1], "bpm": 150}],
         "note": [{"beat": [0, 0, 4], "style": 0},
                  {"beat": [1, 2, 4], "style": 2},
                  {"beat": [4, 0, 1], "endbeat": [6, 0, 1], "style": 6,
                   "hits": 7},
                  {"beat": [0, 0, 1], "type": 1, "sound": "1491412240.ogg",
                   "offset": 100}]}
    d.update(more)
    return json.dumps(d)


class ChartPackTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = t.name

    def zip(self, name, files):
        p = os.path.join(self.root, name)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for n, b in files:
                z.writestr(n, b)
        return p

    def out(self, path, i=0):
        with Pack(path) as pack:
            return pack.extract(pack.choices[i])

    def read(self, path, enc="cp932"):
        with open(path, encoding=enc) as f:
            return f.read()

    def test_mcz(self):
        p = self.zip("a.mcz", [("0/1.mc", _mc("4K", 0)), ("0/2.mc", _mc()),
                               ("0/1.jpg", b"x"),
                               ("0/1491412240.ogg", b"OggS1")])
        dst = self.out(p)
        self.assertEqual(dst, os.path.join(self.root, "試験_の曲",
                                           "試験_の曲.tja"))
        self.assertEqual(sorted(os.listdir(os.path.dirname(dst))),
                         ["試験_の曲.ogg", "試験_の曲.tja"])
        with open(dst[:-4] + ".ogg", "rb") as f:
            self.assertEqual(f.read(), b"OggS1")
        self.assertEqual(self.read(dst), (
            "TITLE:試験/の曲\nSUBTITLE:--だれか\nBPM:150\nWAVE:試験_の曲.ogg\n"
            "OFFSET:0.1\nDEMOSTART:0\n\nCOURSE:Oni\nLEVEL:7\nBALLOON:7\n\n"
            "#START\n10020000,\n78,\n#END\n"))
        # もう一度開いても、前に取り出したものは書き換えない
        with open(dst, "w") as f:
            f.write("mine")
        self.assertIn("試験_の曲_2", self.out(p))
        self.assertEqual(self.read(dst), "mine")
        self.assertEqual(len(os.listdir(self.root)), 3)

    def test_mcz_many_and_none(self):
        p = self.zip("a.mcz", [("1.mc", _mc("Hard Lv.13")),
                               ("2.mc", _mc("Taiko Oni"))])
        with Pack(p) as pack:
            self.assertEqual([c.label for c in pack.choices],
                             ["試験/の曲 / Hard Lv.13", "試験/の曲 / Taiko Oni"])
        self.assertIn("COURSE:Hard\nLEVEL:6", self.read(self.out(p)))
        for files in ([("1.mc", _mc("4K", 0))], [("a.txt", b"x")]):
            with self.assertRaises(PackError):
                Pack(self.zip("b.mcz", files))
        bad = os.path.join(self.root, "c.zip")
        with open(bad, "wb") as f:
            f.write(b"PK junk")
        with self.assertRaises(PackError):
            Pack(bad)

    def test_mc_alone(self):
        p = os.path.join(self.root, "x.mc")
        with open(p, "w", encoding="utf-8") as f:
            f.write(_mc(title="한글"))
        for n in ("1491412240.ogg", "別の曲.ogg"):
            with open(os.path.join(self.root, n), "wb") as f:
                f.write(n.encode())
        dst = self.out(p)
        self.assertTrue(os.path.exists(dst[:-4] + ".ogg"))
        # cp932 に無い字の曲名でも消えない
        self.assertIn("TITLE:한글", self.read(dst, "utf-8-sig"))

    def test_zip(self):
        tja = "TITLE:曲\nWAVE:s.ogg\n#START\n1,\n#END\n".encode("cp932")
        p = self.zip("まとめ.zip", [
            ("一/a.tja", tja), ("一/s.ogg", b"1"), ("一/絵/j.png", b"p"),
            ("一/run.exe", b"x"), ("二/b.tja", tja), ("二/s.ogg", b"2")])
        dst = self.out(p, 1)
        self.assertEqual(dst, os.path.join(self.root, "二", "b.tja"))
        self.assertEqual(sorted(os.listdir(os.path.dirname(dst))),
                         ["b.tja", "s.ogg"])
        d = os.path.dirname(self.out(p, 0))
        self.assertEqual(sorted(os.listdir(d)), ["a.tja", "s.ogg", "絵"])
        flat = self.out(self.zip("平ら.zip", [("a.tja", tja), ("s.ogg", b"3")]))
        self.assertEqual(flat, os.path.join(self.root, "平ら", "a.tja"))

    def test_never_leaves_folder(self):
        os.makedirs(os.path.join(self.root, "in"))
        p = self.zip("in/x.zip", [("a.tja", b"1"), ("../../evil.tja", b"2"),
                                  ("C:/evil2.tja", b"3")])
        with Pack(p) as pack:
            for c in pack.choices:
                pack.extract(c)
        self.assertEqual(os.listdir(self.root), ["in"])

    def test_broken_leaves_nothing(self):
        p = self.zip("x.mcz", [("1.mc", _mc()), ("1491412240.ogg", b"A" * 99)])
        with zipfile.ZipFile(p) as z:
            at = z.getinfo("1491412240.ogg").header_offset + 30 + 14
        with open(p, "r+b") as f:
            f.seek(at)
            f.write(b"\xff\xff")
        with self.assertRaises(PackError):
            self.out(p)
        self.assertEqual(os.listdir(self.root), ["x.mcz"])

    def test_names(self):
        for n, ok in (("a.MCZ", 1), ("a.zip", 1), ("a.mc", 1), ("a.tja", 0)):
            self.assertEqual(is_pack(n), bool(ok))


class MalodyTest(unittest.TestCase):
    def test_early_note_and_mid_bar_commands(self):
        d = json.loads(_mc("おに Lv.27"))
        d["meta"]["mode_ext"]["bar_begin"] = 4
        d["time"] = [{"beat": [0, 0, 1], "bpm": 120},
                     {"beat": [6, 1, 2], "bpm": 180.5}]
        d["effect"] = [{"beat": [0, 0, 1], "hs": 1.5},
                       {"beat": [5, 0, 1], "ggt": 1},
                       {"beat": [8, 0, 1], "sign": [3, 1, 2]}]
        d["note"] = [{"beat": [1, 0, 1], "style": 0},
                     {"beat": [8, 0, 1], "endbeat": [9, 0, 1], "style": 4},
                     {"beat": [9, 0, 1], "style": 0}]
        t = malody.convert(malody.peek(json.dumps(d)), "x.ogg")
        self.assertEqual(t[t.index("#START"):], (
            "#START\n#SCROLL 1.5\n0100,\n00\n#GOGOSTART\n000\n"
            "#BPMCHANGE 180.5\n000,\n#MEASURE 7/8\n50081000000000,\n#END\n"))


if __name__ == "__main__":
    unittest.main()
