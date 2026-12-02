"""作譜ペインの追従窓の幅: 下限 0.1 秒、上限は曲の長さ(無ければ 60 秒)。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class FollowWindowRangeTests(unittest.TestCase):
    def test_bounds(self):
        from PySide6.QtWidgets import QApplication
        from neotja.waveform_widget import WaveformWidget
        _app = QApplication.instance() or QApplication([])
        w = WaveformWidget()
        self.assertEqual(w.follow_window_max(), 60.0)
        self.assertEqual(WaveformWidget.FOLLOW_WINDOW_MIN, 0.1)
        self.assertEqual(w.clamp_follow_window(0.01), 0.1)
        self.assertEqual(w.clamp_follow_window(500), 60.0)
        w.duration = 240.0
        self.assertEqual(w.follow_window_max(), 240.0)
        self.assertEqual(w.clamp_follow_window(200), 200.0)
        self.assertEqual(w.clamp_follow_window(1000), 240.0)


if __name__ == "__main__":
    unittest.main()
