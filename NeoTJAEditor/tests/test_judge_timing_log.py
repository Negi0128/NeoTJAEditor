# 判定がずれて感じるという報告(2026-12-03)の計測。叩いた音符ごとの
# ずれを覚え、叩き直し/終了で judge_timing.log へ書き出す。
import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from neotja import settings
from neotja.player.play_state import PlayState
from neotja.tja_analyzer import TJACourseAnalyzer

TJA = "TITLE:t\nBPM:120\nOFFSET:0\nCOURSE:Oni\nLEVEL:1\n#START\n1111,\n#END\n"


class JudgeTimingLogTests(unittest.TestCase):
    def test_offsets_recorded_and_dumped(self):
        d = Path(tempfile.mkdtemp())
        with mock.patch.object(settings, "crash_log_path", lambda: d / "crash.log"):
            st = PlayState(TJACourseAnalyzer({}).build_preview_timeline(TJA))
            t = st._times
            st.press(t[0] + 0.020, "don"); st.press(t[1] - 0.010, "don")
            s = st.timing_summary()
            self.assertEqual(s["n"], 2); self.assertAlmostEqual(s["mean"], 5.0, places=3)
            st.reset()
            log = (d / "judge_timing.log").read_text(encoding="utf-8")
            self.assertIn("平均 +5.0ms", log); self.assertIn("+20 -10", log)
            self.assertEqual(st.hit_offsets, [])


if __name__ == "__main__":
    unittest.main()
