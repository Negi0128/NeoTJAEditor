"""スコアランクは、点が届いた瞬間から少しのあいだだけ出る。"""
import unittest

from neotja import score


class ScoreRankTest(unittest.TestCase):
    def test_rank_of(self):
        # 実機の録画と同じ譜面(満点 1,005,800)。点ではなく満点との割合。
        full = 1_005_800
        for pts, r in ((0, None), (500_080, None), (502_900, 0),
                       (703_120, 1), (704_060, 2), (803_700, 2), (804_640, 3),
                       (904_280, 3), (905_220, 4), (1_004_860, 5),
                       (1_005_800, 6)):
            self.assertEqual(score.rank_of(pts, full), r, pts)
        self.assertIsNone(score.rank_of(0, 0))
        for r in range(7):
            need = score.rank_score(r, full)
            self.assertEqual(score.rank_of(need, full), r)
            self.assertNotEqual(score.rank_of(need - 1, full), r)

    def test_motion(self):
        from neotja.game_screen import RANK_SEC, rank_motion
        self.assertEqual(rank_motion(0.0), (0.0, 13.0, 1.0))
        self.assertEqual(rank_motion(1.0), (1.0, 0.0, 1.0))
        a, dy, s = rank_motion(RANK_SEC)
        self.assertAlmostEqual(a, 0.0)
        self.assertAlmostEqual(dy, -23.0)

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
