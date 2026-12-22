"""スコアランクは、点が届いた瞬間から少しのあいだだけ出る。"""
import unittest

from neotja import score


class ScoreRankTest(unittest.TestCase):
    def test_rank_of(self):
        for pts, r in ((0, None), (499_990, None), (500_000, 0), (799_990, 2),
                       (800_000, 3), (950_000, 5), (999_990, 5),
                       (1_000_000, 6), (1_200_000, 6)):
            self.assertEqual(score.rank_of(pts), r, pts)

    def test_reached_when(self):
        tl = score.ScoreTimeline({"notes": [(float(i), "1", 120.0, 1.0)
                                            for i in range(10)]})
        self.assertIsNone(tl.last_rank(3.9))
        self.assertEqual(tl.last_rank(4.0), (4.0, 0))     # 5打目で50万
        self.assertEqual(tl.last_rank(7.5), (7.0, 3))     # 8打目で80万
        self.assertEqual(tl.last_rank(99.0), (9.0, 6))    # 満点で極
        self.assertEqual(tl.last_rank(4.5), (4.0, 0))     # 巻き戻しても同じ


if __name__ == "__main__":
    unittest.main()
