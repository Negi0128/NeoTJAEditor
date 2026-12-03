# 判定の自動調整: 譜面とクリック音を書き出し、ずれの平均から InputLagFrame を出す。
import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from neotja import settings
from neotja.player import calibration as c
from neotja.tja_analyzer import TJACourseAnalyzer


class CalibrationTests(unittest.TestCase):
    def test_prepare_writes_chart_and_click(self):
        d = Path(tempfile.mkdtemp())
        with mock.patch.object(settings, "crash_log_path", lambda: d / "crash.log"):
            tja = c.prepare()
        self.assertTrue((tja.parent / "metronome.wav").exists())
        data = TJACourseAnalyzer({}).build_preview_timeline(tja.read_text(encoding="utf-8"))
        self.assertEqual(len(data["notes"]), 66)

    def test_suggest(self):
        self.assertEqual(c.suggest([-0.011] * 30)[0], -11)
        self.assertIsNone(c.suggest([-0.011] * 5)[0])           # 少なすぎ
        self.assertIsNone(c.suggest([-0.1, 0.1] * 20)[0])       # ばらつきすぎ


if __name__ == "__main__":
    unittest.main()
