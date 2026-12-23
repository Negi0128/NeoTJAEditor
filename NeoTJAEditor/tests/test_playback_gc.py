"""再生中だけ gc の全体の後片付けを先送りし、止めたら元へ戻す。"""
import gc
import unittest

from neotja import playback_gc


class _Owner:
    pass


class PlaybackGcTest(unittest.TestCase):
    def test_restored_only_after_everyone_stops(self):
        before = gc.get_threshold()
        a, b = _Owner(), _Owner()
        try:
            playback_gc.set_playing(a, True)
            playback_gc.set_playing(a, True)
            playback_gc.set_playing(b, True)
            self.assertEqual(gc.get_threshold()[:2], before[:2])
            self.assertGreater(gc.get_threshold()[2], 100000)
            playback_gc.set_playing(a, False)
            self.assertGreater(gc.get_threshold()[2], 100000)
        finally:
            playback_gc.set_playing(a, False)
            playback_gc.set_playing(b, False)
        self.assertEqual(gc.get_threshold(), before)
        playback_gc.set_playing(a, False)
        self.assertEqual(gc.get_threshold(), before)


if __name__ == "__main__":
    unittest.main()
