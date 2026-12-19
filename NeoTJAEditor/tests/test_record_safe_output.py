# 録画の書き出し先(recorder.VideoRecording)。
# 2026-12-20: 上書きの録画を中止・失敗すると、元の動画まで消えていた。
import os
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from neotja import recorder
from neotja.tja_analyzer import TJACourseAnalyzer

OLD = b"old video" * 100


class SafeOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.song = self.dir / "s.wav"
        with wave.open(str(self.song), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(b"\0" * 4 * 48000 * 2)
        self.out = self.dir / "out" / "動画.mp4"
        self.out.parent.mkdir()
        self.out.write_bytes(OLD)
        self.pv = TJACourseAnalyzer({}).build_preview_timeline(
            "TITLE:t\nBPM:240\nCOURSE:Oni\nLEVEL:10\n#START\n1010,\n1010,\n#END\n",
            None, "Oni")

    def _rec(self):
        wd = recorder.make_offline_widget(self.pv, 0.0)
        self.addCleanup(wd.deleteLater)
        return recorder.VideoRecording(
            wd, str(self.out), preview_data=self.pv, song_path=str(self.song),
            end_sec=1.0, fps=30, preset="ultrafast")

    def _files(self):
        return sorted(p.name for p in self.out.parent.iterdir())

    def test_cancel_keeps_old(self):
        r = self._rec()
        r.step(5)
        self.assertEqual(self.out.read_bytes(), OLD)
        r.abort()
        self.assertEqual(self.out.read_bytes(), OLD)
        self.assertEqual(self._files(), ["動画.mp4"])

    def test_failure_keeps_old(self):
        r = self._rec()
        r.step(5)
        r._proc.kill()
        with self.assertRaises(recorder.RecordingError):
            r.finish()
        self.assertEqual(self.out.read_bytes(), OLD)
        self.assertEqual(self._files(), ["動画.mp4"])

    def test_short_video_is_refused(self):
        r = self._rec()
        r.step(5)                       # 途中までしか描いていない
        with self.assertRaisesRegex(recorder.RecordingError, "途中で切れて"):
            r.finish()
        self.assertEqual(self.out.read_bytes(), OLD)
        self.assertEqual(self._files(), ["動画.mp4"])

    def test_success_replaces(self):
        r = self._rec()
        while r.step(30):
            pass
        self.assertEqual(r.finish(), str(self.out))
        self.assertEqual(recorder.check_video(str(self.out), 4.0), "")
        self.assertEqual(self._files(), ["動画.mp4"])

    def test_locked_old_video(self):
        r = self._rec()
        while r.step(30):
            pass
        with open(self.out, "rb"):      # 再生ソフトで開いているつもり
            path = r.finish()
        self.assertEqual(os.path.basename(path), "動画 (2).mp4")
        self.assertEqual(self.out.read_bytes(), OLD)
        self.assertEqual(recorder.check_video(path, 4.0), "")

    def test_space(self):
        out = str(self.out)
        with mock.patch.object(recorder.shutil, "disk_usage",
                               return_value=types.SimpleNamespace(free=10**12)):
            self.assertEqual(recorder.space_shortage(out, 180, 60, "1080p"), [])
        with mock.patch.object(recorder.shutil, "disk_usage",
                               return_value=types.SimpleNamespace(free=10**8)):
            self.assertTrue(recorder.space_shortage(out, 180, 60, "1080p"))


if __name__ == "__main__":
    unittest.main()
