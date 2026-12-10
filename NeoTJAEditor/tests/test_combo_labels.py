"""上のレーンで選んだ音符の枠のまとめ方(2026-12-10)。"""
import unittest

from neotja.combo_labels import merge_runs


class MergeRunsTest(unittest.TestCase):
    def test_touching_consecutive_merge(self):
        runs = merge_runs([(0, 10, 1), (10, 20, 2), (19, 30, 3)])
        self.assertEqual(runs, [(0, 30, 1, 3)])

    def test_gap_or_skip_splits(self):
        # 離れている / 番号が飛んでいる(間の音符を選んでいない)ときは別の枠。
        runs = merge_runs([(0, 10, 1), (15, 25, 2), (25, 35, 4)])
        self.assertEqual(runs, [(0, 10, 1, 1), (15, 25, 2, 2), (25, 35, 4, 4)])


if __name__ == "__main__":
    unittest.main()
