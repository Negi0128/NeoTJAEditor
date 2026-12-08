"""DAW の継ぎ目: 削除・貼り付けのつなぎ目を短く重ねて、プチッと鳴らさない(2026-12-08)。"""
import unittest

import numpy as np

from neotja import daw_edit as de

SR = 44100


def _sine(sec=2.0, hz=440.0, amp=0.8):
    t = np.arange(int(sec * SR)) / SR
    return np.stack([amp * np.sin(2 * np.pi * hz * t)] * 2, 1).astype(np.float32)


def _worst_step(y):
    """となりのサンプルとの差のいちばん大きいもの(段があると大きくなる)。"""
    return float(np.abs(np.diff(y[:, 0])).max())


class JoinTest(unittest.TestCase):
    def setUp(self):
        self.x = _sine()
        self.normal = _worst_step(self.x)            # 段の無い 440Hz の差
        # 波の途中(0 でない所)で切る位置。
        self.i0, self.i1 = int(0.5 * SR) + 37, int(1.0 * SR) + 11

    def test_plain_cut_has_a_step_and_ours_does_not(self):
        x, i0, i1 = self.x, self.i0, self.i1
        raw = np.concatenate([x[:i0], x[i1:]])
        self.assertGreater(_worst_step(raw), self.normal * 1.8)    # 素のつなぎ: 段
        y = de.cut(x, i0, i1, SR)
        self.assertEqual(y.shape[0], raw.shape[0])                # 長さは同じ
        self.assertLess(_worst_step(y), self.normal * 1.2)
        # 継ぎ目から離れた所は元のまま。
        w = int(0.011 * SR)
        self.assertTrue(np.allclose(y[:i0 - w], x[:i0 - w]))
        self.assertTrue(np.allclose(y[i0 + w:], x[i1 + w:]))

    def test_cut_head_and_tail_fade_the_new_edge(self):
        x, i0, i1 = self.x, self.i0, self.i1
        head = de.cut(x, 0, i0, SR)
        self.assertEqual(head.shape[0], x.shape[0] - i0)
        self.assertLess(abs(float(head[0, 0])), 0.01)              # 0 から立ち上がる
        tail = de.cut(x, i1, x.shape[0], SR)
        self.assertEqual(tail.shape[0], i1)
        self.assertLess(abs(float(tail[-1, 0])), 0.01)             # 0 まで下がる

    def test_paste_in_the_middle_head_and_end(self):
        x, i0, i1 = self.x, self.i0, self.i1
        clip = x[1000:5000]
        n = x.shape[0]
        for at, to, length in ((i0, i0, n + 4000),          # 挟む
                               (i0, i1, n - (i1 - i0) + 4000),  # 置き換え
                               (0, 0, n + 4000),            # 曲の頭へ
                               (n, n, n + 4000)):           # 曲の終わりへ
            y = de.insert(x, at, to, clip, SR)
            self.assertEqual(y.shape[0], length, (at, to))
            self.assertLess(_worst_step(y), self.normal * 1.2, (at, to))

    def test_head_paste_does_not_mix_in_the_old_start(self):
        """曲の頭へ貼ったとき、貼った音の頭に元の曲の頭を混ぜない。"""
        x = self.x
        clip = _sine(0.2, hz=220.0)
        y = de.insert(x, 0, 0, clip, SR)
        w = int(0.011 * SR)
        self.assertTrue(np.allclose(y[w:clip.shape[0] - w], clip[w:-w]))


if __name__ == "__main__":
    unittest.main()
