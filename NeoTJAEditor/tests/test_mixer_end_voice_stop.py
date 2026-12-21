"""止めた・シークしたら、曲の終わりの声だけ消える(打音の余韻は残る)。"""
import unittest

import numpy as np

from neotja.mixer_engine import MixerCore

SR = 48000


def _core():
    core = MixerCore(SR, max_block=1024)
    core.post(("song", np.zeros((SR * 2, 2), dtype=np.float32), SR))
    core.post(("vol", "sfx", 1.0))
    core.post(("vol", "master", 1.0))
    core.post(("sfx", "end_clear", np.full((SR * 4, 2), 0.3, dtype=np.float32)))
    core.post(("sfx", "don", np.full((SR, 2), 0.2, dtype=np.float32)))
    core.post(("play",))
    core.render(256)
    return core


class EndVoiceStopTest(unittest.TestCase):
    def _after(self, op):
        core = _core()
        core.post(("ui_now", "end_clear"))
        core.render(512)
        core.post(op)
        core.render(1024)               # 5ms のフェードが済む長さ
        return core

    def test_pause_cuts_end_voice(self):
        core = self._after(("pause",))
        self.assertEqual(core.voices, [])
        self.assertFalse(np.any(core.render(512)))

    def test_seek_cuts_end_voice(self):
        core = self._after(("seek", 0))
        self.assertEqual(core.voices, [])

    def test_hit_sound_keeps_ringing_after_pause(self):
        core = _core()
        core.post(("ui_now", "don"))
        core.render(512)
        core.post(("pause",))
        core.render(1024)
        self.assertEqual(len(core.voices), 1)


if __name__ == "__main__":
    unittest.main()
