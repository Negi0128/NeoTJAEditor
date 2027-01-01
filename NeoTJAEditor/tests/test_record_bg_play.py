"""録画の背景: 見本の再生と、YouTube の画質。"""
import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from gui_support import editor_session, open_test_chart, real_qt_test
from neotja import ytdlp_exe
from neotja.ytdlp_worker import YtDlpDownloadWorker, video_file_name, video_format_options


def _wait(cond, sec=6.0):
    from PySide6.QtTest import QTest
    end = time.monotonic() + sec
    while time.monotonic() < end and not cond():
        QTest.qWait(15)
    return cond()


def make_movie(path, size="640x360", sec=6):
    """左半分が赤 → 3秒で青へ替わる動画。"""
    from neotja import recorder
    subprocess.run([recorder._ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=red:s=%s:r=30:d=3" % size, "-f", "lavfi", "-i",
                    "color=blue:s=%s:r=30:d=%d" % (size, sec - 3),
                    "-filter_complex", "[0][1]concat=n=2", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", path],
                   check=True, timeout=60, **recorder._no_window())


class QualityTest(unittest.TestCase):
    def test_height_reaches_both_ways_of_downloading(self):
        for h in (2160, 1440, 1080, 720):
            o = video_format_options(h)
            self.assertIn("height<=%d" % h, o["format"])
            self.assertIn("bestaudio", o["format"])     # 音は残す(音から推定)
            a = ytdlp_exe.build_args("y", "u", "D", None, want="video", max_height=h)
            self.assertEqual(a[a.index("-f") + 1], o["format"])
            self.assertEqual(a[a.index("-S") + 1], ",".join(o["format_sort"]))
            w = YtDlpDownloadWorker("u", "D", want="video", max_height=h)
            self.assertEqual(w.video_options(None)["format"], o["format"])
            self.assertIn(video_file_name(h), a[a.index("-o") + 1])
        self.assertNotEqual(video_file_name(2160), video_file_name(1080))

    def test_ytdlp_understands_it(self):
        import yt_dlp
        with yt_dlp.YoutubeDL(dict(video_format_options(2160), quiet=True)) as y:
            pick = y.build_format_selector(y.params["format"])
            v = lambda i, h, fps, codec, dr="SDR": dict(
                format_id=i, height=h, width=h * 16 // 9, fps=fps, vcodec=codec,
                acodec="none", ext="webm", url="u", dynamic_range=dr, protocol="https")
            fs = [v("a", 1080, 60, "avc1"), v("b", 2160, 30, "vp9"),
                  v("c", 2160, 60, "vp9"), v("hdr", 2160, 60, "vp9.2", "HDR10"),
                  dict(format_id="s", acodec="mp4a", vcodec="none", ext="m4a",
                       url="u", protocol="https")]
            info = {"formats": fs, "extractor": "youtube"}
            y.sort_formats(info)
            got = list(pick({"formats": info["formats"], "incomplete_formats": False,
                             "has_merged_format": False}))
            self.assertEqual([f["format_id"] for f in got[0]["requested_formats"]],
                             ["c", "s"])


class PlayTest(unittest.TestCase):
    @real_qt_test
    def test_preview_moves_and_stops(self):
        from neotja import recorder
        from neotja.dialogs.record_bg_dialog import RecordBackgroundDialog
        with tempfile.TemporaryDirectory() as d:
            movie = os.path.join(d, "m.mp4")
            make_movie(movie)
            dlg = RecordBackgroundDialog(None, lambda: None, 5.0,
                                         recorder.RecordBackground(movie),
                                         canvas_wh=(1920, 1080))
            try:
                seen = []
                dlg.sl_at.setValue(50)
                dlg._toggle_play()
                dlg._play.shown.connect(
                    lambda im, at: seen.append((at, im.pixelColor(480, 270))))
                self.assertTrue(_wait(lambda: any(c.red() > 200 for _t, c in seen)))
                self.assertEqual(dlg.btn_play.text(), "停止")
                self.assertTrue(_wait(lambda: dlg.sl_at.value() > 80))
                dlg.sl_at.setValue(350)                 # 再生したまま飛ぶ
                self.assertTrue(_wait(lambda: seen[-1][1].blue() > 200))
                dlg.sp_dim.setValue(50)
                self.assertTrue(_wait(lambda: 100 < seen[-1][1].blue() < 150))
                self.assertTrue(_wait(lambda: dlg._play is None))   # 終わりで止まる
                self.assertEqual(dlg.btn_play.text(), "再生")
                dlg._toggle_play()
                self.assertTrue(_wait(lambda: dlg._play._reader is not None))
                proc = dlg._play._reader._proc
                dlg.done(0)
                self.assertIsNone(dlg._play)
                self.assertIsNotNone(proc.poll())       # ffmpeg を残さない
            finally:
                dlg.done(0)
                dlg.deleteLater()

    @real_qt_test
    def test_ask_youtube(self):
        from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLineEdit
        from neotja import recorder
        from neotja.dialogs.record_bg_dialog import RecordBackgroundDialog
        dlg = RecordBackgroundDialog(None, lambda: None, 5.0, recorder.RecordBackground())

        def act(box):
            ok = box.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
            quality = box.findChild(QComboBox)
            self.assertFalse(ok.isEnabled())
            self.assertEqual(quality.currentData(), 1080)
            box.findChild(QLineEdit).setText(" https://youtu.be/x ")
            quality.setCurrentIndex(0)
            self.assertTrue(ok.isEnabled())
            return QDialog.Accepted
        try:
            with mock.patch.object(QDialog, "exec", act), \
                    mock.patch.object(RecordBackgroundDialog, "_yt_height", 1080):
                self.assertEqual(dlg._ask_youtube(), ("https://youtu.be/x", 2160))
        finally:
            dlg.done(0)
            dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
