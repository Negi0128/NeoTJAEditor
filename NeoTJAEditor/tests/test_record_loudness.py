# 録画の音量「自動」(recorder.prepare_recording の auto_loudness)。
import os
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from neotja import recorder, settings

PV = {"notes": [], "bar_times": []}


class LoudnessTests(unittest.TestCase):
    def _plan(self, amp, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        song = Path(tmp.name) / "s.wav"
        n = 48000 * 6
        x = (amp * np.sin(np.arange(n) * 2 * np.pi * 997 / 48000) * 32767)
        with wave.open(str(song), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(np.repeat(x.astype("<i2")[:, None], 2, 1).tobytes())
        plan = recorder.prepare_recording(
            preview_data=PV, offset=0.0, song_path=str(song), end_sec=6.0,
            hit_sounds=False, song_volume=1.0, **kw)
        self.addCleanup(plan.discard)
        return plan

    def test_gain_only_lowers(self):
        self.assertEqual(recorder.loudness_gain_db(-20.0, -6.0), 0.0)
        self.assertEqual(recorder.loudness_gain_db(-8.0, 1.0), -6.0)
        # 平均は小さくてもピークが上限を超えるなら、そこまでは下げる
        self.assertEqual(recorder.loudness_gain_db(-16.0, 1.5), -2.5)

    def test_loud_song_comes_down(self):
        keep = recorder.measure_loudness(self._plan(0.7).audio_path)
        auto = recorder.measure_loudness(
            self._plan(0.7, auto_loudness=True).audio_path)
        self.assertGreater(keep[0], -10.0)
        self.assertAlmostEqual(auto[0], -14.0, delta=0.2)

    def test_quiet_song_is_untouched(self):
        a = self._plan(0.05)
        b = self._plan(0.05, auto_loudness=True)
        self.assertEqual(Path(a.audio_path).read_bytes(),
                         Path(b.audio_path).read_bytes())

    def test_silence(self):
        self._plan(0.0, auto_loudness=True)

    def test_cancelled_leaves_nothing(self):
        token = recorder.CancelToken()
        before = set(os.listdir(tempfile.gettempdir()))
        real = recorder.measure_loudness

        def stop(path, cancel=None, **kw):
            token.cancel()
            return real(path, cancel=cancel, **kw)
        recorder.measure_loudness = stop
        try:
            with self.assertRaises(recorder.RecordingCancelled):
                self._plan(0.7, auto_loudness=True, cancel=token)
        finally:
            recorder.measure_loudness = real
        left = {n for n in set(os.listdir(tempfile.gettempdir())) - before
                if n.startswith("neotja_rec_")}
        self.assertEqual(left, set())

    def test_setting_is_remembered(self):
        self.assertEqual(settings.default_settings()["record_loudness"], "auto")


if __name__ == "__main__":
    unittest.main()
