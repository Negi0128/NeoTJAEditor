"""スキンも指定も無いときの打音は、同梱のいわさんの音(CC0)。"""
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neotja import audio_engine as ae  # noqa: E402
from neotja import recorder, settings  # noqa: E402
from neotja.mixer_engine import _load_sfx  # noqa: E402


class DefaultHitSoundTests(unittest.TestCase):
    def test_bundled_when_no_skin(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(settings, "skin_sound_paths", lambda *a: ("", "")):
            self.assertEqual(settings.effective_hit_sound_paths({"system_dir": d}), ("", ""))
        for fn, name in ((ae.ensure_don_wav, "don.wav"), (ae.ensure_ka_wav, "ka.wav")):
            path = fn()
            self.assertTrue(path.replace("\\", "/").endswith("assets/hit/" + name), path)
            a = _load_sfx(path, 48000)                         # 再生
            b = recorder._load_hit_pcm("", fn, 48000)          # 録画
            self.assertGreater(float(np.abs(a).max()), 0.1)
            np.testing.assert_allclose(a, b, atol=1e-4)

    def test_synth_when_file_is_missing(self):
        with mock.patch.object(ae, "_bundled_hit_wav", lambda name: ""):
            for fn in (ae.ensure_don_wav, ae.ensure_ka_wav):
                self.assertTrue(os.path.exists(fn()))
                self.assertIn("neotja_hit_", fn())


if __name__ == "__main__":
    unittest.main()
