"""選んだ音符のコンボ番号: 枠のまとめ方と数字の間引き(2026-12-10)。"""
import unittest

from neotja.combo_labels import merge_runs, pick_labels


class MergeRunsTest(unittest.TestCase):
    def test_touching_consecutive_merge(self):
        runs = merge_runs([(0, 10, 1), (10, 20, 2), (19, 30, 3)])
        self.assertEqual(runs, [(0, 30, 1, 3)])

    def test_gap_or_skip_splits(self):
        # 離れている / 番号が飛んでいる(間の音符を選んでいない)ときは別の枠。
        runs = merge_runs([(0, 10, 1), (15, 25, 2), (25, 35, 4)])
        self.assertEqual(runs, [(0, 10, 1, 1), (15, 25, 2, 2), (25, 35, 4, 4)])


class PickLabelsTest(unittest.TestCase):
    def test_all_when_room(self):
        items = [(i * 40.0, 20.0, i + 1) for i in range(5)]
        self.assertEqual(pick_labels(items, {1, 5}), {1, 2, 3, 4, 5})

    def test_thins_to_multiples_and_keeps_ends(self):
        # 間隔 10px に幅 20px の数字: 1つおきでもぶつかる → 5 の倍数へ。
        items = [(i * 10.0, 20.0, 101 + i) for i in range(30)]   # 101..130
        got = pick_labels(items, {101, 130})
        self.assertIn(101, got)
        self.assertIn(130, got)
        self.assertTrue({105, 110, 115, 120, 125} <= got)
        # 端とぶつかる倍数(130 の隣の 125 は離れているので残る)以外は倍数だけ。
        self.assertTrue(all(n % 5 == 0 or n in (101, 130) for n in got))
        # 出した数字どうしはぶつからない。
        xs = sorted((i * 10.0, n) for i, n in enumerate(range(101, 131)) if n in got)
        for (xa, _a), (xb, _b) in zip(xs, xs[1:]):
            self.assertGreaterEqual(xb - xa, 20.0 + 4.0)

    def test_end_replaces_clashing_multiple(self):
        # 端(11)の隣の 10 はぶつかるので、端を残して 10 を落とす。
        items = [(i * 12.0, 20.0, 1 + i) for i in range(11)]       # 1..11
        got = pick_labels(items, {1, 11})
        self.assertIn(11, got)
        self.assertNotIn(10, got)

    def test_empty(self):
        self.assertEqual(pick_labels([], set()), set())


if __name__ == "__main__":
    unittest.main()
