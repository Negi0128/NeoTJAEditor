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
        self.assertTrue((tja.parent / "silence.wav").exists())
        data = TJACourseAnalyzer({}).build_preview_timeline(tja.read_text(encoding="utf-8"))
        self.assertEqual(len(data["notes"]), 66)

    def test_suggest(self):
        self.assertEqual(c.suggest([-0.011] * 30)[0], -11)
        self.assertIsNone(c.suggest([-0.011] * 5)[0])           # 少なすぎ
        self.assertIsNone(c.suggest([-0.1, 0.1] * 20)[0])       # ばらつきすぎ


class ResultDialogTests(unittest.TestCase):
    """結果は Player の見た目の窓で出す(QMessageBox ではない。2026-12-03)。"""

    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])

    def test_value_shown_with_apply(self):
        from PySide6.QtWidgets import QLabel
        from neotja.player.calibration_dialog import CalibrationResultDialog
        d = CalibrationResultDialog(0, -12, -11.6, 42, 18.3)
        texts = [w.text() for w in d.findChildren(QLabel)]
        self.assertIn("0  →  -12", texts)
        self.assertEqual(d.btn_ok.text(), "反映")
        d.btn_ok.click()
        self.assertEqual(d.result(), CalibrationResultDialog.Accepted)

    def test_no_value_only_close(self):
        from neotja.player.calibration_dialog import CalibrationResultDialog
        d = CalibrationResultDialog(0, None, -30.2, 9, 61.0)
        self.assertIsNone(d.btn_cancel)
        d.btn_ok.click()
        self.assertEqual(d.result(), CalibrationResultDialog.Rejected)

    def test_finish_saves_only_when_applied(self):
        from types import SimpleNamespace
        from neotja.player.host import PlayerHost
        for applied, want in ((True, -12), (False, 3)):
            saved = []
            st = SimpleNamespace(hit_offsets=[-0.012] * 30)
            h = SimpleNamespace(
                _calib=("song.tja", "Oni"), cfg={"player_input_lag": 3},
                _core=SimpleNamespace(
                    dock=SimpleNamespace(chart_preview=SimpleNamespace(play_state=lambda: st)),
                    stop_audio=lambda: None),
                _end_play=lambda: None,
                _ask_calibration=lambda *a, ok=applied: ok,
                difficulty=SimpleNamespace(settings=SimpleNamespace(set_values=lambda cfg: None)),
                _save_cb=lambda: saved.append(1),
                show_difficulty=lambda *a, **k: None, show_library=lambda: None)
            PlayerHost._finish_calibration(h)
            self.assertEqual(h.cfg["player_input_lag"], want)
            self.assertEqual(bool(saved), applied)


if __name__ == "__main__":
    unittest.main()
