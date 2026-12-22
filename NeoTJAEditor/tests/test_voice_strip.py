"""曲の終わりの音から声だけを抜く(voice_strip)と、〔クリアボイス〕の使い分け。"""
import unittest

import numpy as np

from neotja import end_effect, skin_map, voice_strip

SR = 44100


def _band(x, lo, hi):
    f = np.fft.rfftfreq(len(x), 1 / SR)
    s = np.abs(np.fft.rfft(x))
    return float(np.sqrt((s[(f > lo) & (f < hi)] ** 2).sum()))


class StripTest(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        t = np.arange(int(3.0 * SR)) / SR
        self.fx = 0.05 * rng.standard_normal(len(t))      # 共通の効果音
        on = ((t > 1.2) & (t < 2.0)).astype(float)
        self.v1 = 0.3 * np.sin(2 * np.pi * 900 * t) * on  # 声(1P / 2P で高さが違う)
        self.v2 = 0.3 * np.sin(2 * np.pi * 1300 * t) * on
        self.two = lambda x: np.stack([x, x], 1).astype(np.float32)

    def test_removes_voice_and_keeps_effects(self):
        a, b = self.two(self.fx + self.v1), self.two(self.fx + self.v2)
        b = np.roll(b, 1500, axis=0)          # 2P は頭が少し遅れている
        out = voice_strip.strip(a, b, SR, 1.0, 1.1, 2.1)
        self.assertEqual(out.shape, a.shape)
        i0, i1 = int(1.3 * SR), int(1.9 * SR)
        self.assertLess(_band(out[i0:i1, 0], 850, 950), 0.05 * _band(a[i0:i1, 0], 850, 950))
        self.assertGreater(_band(out[i0:i1, 0], 3000, 15000),
                           0.5 * _band(a[i0:i1, 0], 3000, 15000))
        # 声の区間の外は1サンプルも変えない。
        np.testing.assert_array_equal(out[:SR], a[:SR])
        np.testing.assert_array_equal(out[int(2.5 * SR):], a[int(2.5 * SR):])

    def test_unrelated_sources_are_refused(self):
        other = 0.05 * np.random.default_rng(2).standard_normal(len(self.fx))
        self.assertIsNone(voice_strip.strip(
            self.two(self.fx + self.v1), self.two(other + self.v2), SR, 1.0, 1.1, 2.1))


class SelectTest(unittest.TestCase):
    def test_voice_off_still_has_a_sound(self):
        for kind in ("donda", "fullcombo", "clear", "failed"):
            on, off = end_effect.sound_rel(kind), end_effect.sound_rel(kind, False)
            self.assertIn(off, skin_map.SKIN_MAP)
            self.assertEqual(on != off, kind in ("donda", "fullcombo"))


if __name__ == "__main__":
    unittest.main()
