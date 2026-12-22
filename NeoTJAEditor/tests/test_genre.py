"""ジャンルは TJA の置き場所(box.def)で決まる。"""
import os
import tempfile
import unittest

from neotja import genre


def _box(d, text):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "box.def"), "wb") as f:
        f.write(text.encode("cp932"))


class GenreTest(unittest.TestCase):
    def test_place_decides(self):
        with tempfile.TemporaryDirectory() as root:
            j = os.path.join(root, "01")
            _box(j, "#TITLE:ポップス\n#GENRE:J-POP\n")
            song = os.path.join(j, "まとめ", "曲")
            os.makedirs(song)
            self.assertEqual(genre.for_path(os.path.join(song, "a.tja")), "J-POP")
            # 内側の box.def が先
            _box(os.path.join(j, "まとめ"), "#TITLE:中\n#GENRE:ボス\n")
            self.assertEqual(genre.for_path(os.path.join(song, "a.tja")), "ボス")
            # #GENRE: が空ならフォルダの題
            _box(os.path.join(root, "97"), "#TITLE:審査員部門\n#GENRE:\n")
            self.assertEqual(
                genre.for_path(os.path.join(root, "97", "a.tja")), "審査員部門")
            alone = os.path.join(root, "x")
            os.makedirs(alone)
            self.assertEqual(genre.for_path(os.path.join(alone, "a.tja")), "未分類")
        self.assertEqual(genre.for_path(None), "未分類")

    def test_plates(self):
        for name, n in (("J-POP", 1), ("ポップス", 1), ("アニメ", 2),
                        ("ゲームミュージック", 3), ("バラエティ", 3),
                        ("ゲーム＆バラエティ", 3), ("ナムコオリジナル", 5),
                        ("クラシック", 6), ("どうよう", 7), ("ボーカロイド", 8),
                        ("ボーカロイド™曲", 8),
                        ("Negi創作譜面", None), ("未分類", None), ("", None)):
            self.assertEqual(genre.plate_number(name), n, name)


if __name__ == "__main__":
    unittest.main()
