# 録画の背景動画の動き「元の動き / なめらか」(RecordBackground.motion)。
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication, QWidget

from neotja import recorder, settings
from neotja.chart_art import record_background, set_record_background
from neotja.recorder import RecordBackground

W, H = 320, 180


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dir = Path(tmp.name)
        cls.clips = {r: cls._clip(r) for r in (30, 60)}

    @classmethod
    def _clip(cls, rate):
        path = str(cls.dir / ("bg%d.mp4" % rate))
        subprocess.run(
            [recorder._ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
             "testsrc2=s=%dx%d:r=%d:d=2" % (W, H, rate), "-pix_fmt", "yuv420p",
             path], check=True)
        return path

    def _frames(self, bg, fps=60, sec=1.0, start=0.0):
        """画面を透明にして、本番のフィルタを通った背景だけを取り出す。"""
        n = int(sec * fps)
        args, pre = recorder._bg_input_args(bg, start)
        cmd = ([recorder._ffmpeg_exe(), "-v", "error", "-nostdin",
                "-f", "rawvideo", "-pix_fmt", "bgra", "-s", "%dx%d" % (W, H),
                "-r", str(fps), "-i", "-"] + args
               + ["-filter_complex",
                  recorder._bg_filter_complex((W, H), W, H, fps, bg, pre, sec),
                  "-map", "[v]", "-f", "rawvideo", "-pix_fmt", "gray", "-"])
        p = subprocess.run(cmd, input=bytes(W * H * 4 * n),
                           capture_output=True, check=True)
        return np.frombuffer(p.stdout, np.uint8).reshape(-1, H, W).astype(int)

    @staticmethod
    def _still(f):
        """前のコマと同じ絵だったコマの数。"""
        return int((np.abs(np.diff(f, axis=0)).mean(axis=(1, 2)) < 0.2).sum())

    def test_blend_fills_the_repeated_frames(self):
        keep = self._frames(RecordBackground(self.clips[30]))
        blend = self._frames(RecordBackground(self.clips[30], motion="blend"))
        self.assertEqual(len(keep), 60)
        self.assertEqual(len(blend), 60)
        self.assertGreaterEqual(self._still(keep), 28)
        self.assertLessEqual(self._still(blend), 2)
        # 元からあるコマは同じ時刻に同じ絵(背景がずれない)
        self.assertLess(np.abs(keep[10:50:2] - blend[10:50:2]).mean(), 1.5)

    def test_lead_in_black_is_the_same(self):
        for m in ("keep", "blend"):
            f = self._frames(RecordBackground(self.clips[30], motion=m),
                             sec=1.0, start=-0.5)
            self.assertEqual(len(f), 60)
            self.assertLess(f[:29].mean(), 1.0, m)
            self.assertGreater(f[32:].mean(), 20.0, m)

    def test_range_after_the_end_of_the_clip(self):
        # 背景動画が終わったあとの小節だけを録る。最後のコマで止まっているはず。
        for m in ("keep", "blend"):
            f = self._frames(RecordBackground(self.clips[30], motion=m),
                             sec=1.0, start=40.0)
            self.assertEqual(len(f), 60, m)
            self.assertGreater(f[-1].mean(), 20.0, m)

    def test_same_fps_is_not_blended(self):
        bg = RecordBackground(self.clips[60], motion="blend")
        self.assertEqual(recorder._bg_fps_filter(bg, 60), "fps=60")
        self.assertEqual(recorder._bg_fps_filter(bg, 120), 
                         "framerate=fps=120,fps=120")

    def test_default_is_as_before(self):
        self.assertEqual(RecordBackground(self.clips[30]).motion, "keep")
        self.assertEqual(settings.default_settings()["rec_bg_motion"], "keep")

    def test_remembered_per_chart(self):
        tja = str(self.dir / "a.tja")
        cfg = {}
        set_record_background(
            cfg, tja, RecordBackground(self.clips[30], motion="blend"))
        self.assertEqual(record_background(cfg, tja).motion, "blend")

    def test_dialog(self):
        from neotja.dialogs.record_bg_dialog import RecordBackgroundDialog
        host = QWidget()
        d = RecordBackgroundDialog(
            host, lambda: None, 2.0,
            RecordBackground(self.clips[30], motion="blend"))
        try:
            self.assertEqual(d.cb_motion.currentData(), "blend")
            self.assertTrue(d.cb_motion.isEnabled())
            self.assertEqual(d.background().motion, "blend")
            d.cb_motion.setCurrentIndex(0)
            self.assertEqual(d.background().motion, "keep")
            d.ed_path.setText(str(self.dir / "x.png"))
            self.assertFalse(d.cb_motion.isEnabled())
        finally:
            d.done(0)

    def test_crowd_switch(self):
        from neotja.dialogs.record_bg_dialog import RecordBackgroundDialog
        d0 = settings.default_settings()
        self.assertFalse(d0["rec_bg_show_dancers"] or d0["rec_bg_show_mob"])
        tja, cfg = str(self.dir / "b.tja"), {}
        set_record_background(cfg, tja, RecordBackground(
            self.clips[30], show_dancers=False, show_mob=True))
        bg = record_background(cfg, tja)
        self.assertEqual(bg.crowd, (False, True))
        host = QWidget()
        d = RecordBackgroundDialog(host, lambda: None, 2.0, bg)
        try:
            self.assertFalse(d.chk_dancers.isChecked())
            d.chk_mob.setChecked(False)
            self.assertEqual(d.background().crowd,
                             (False, False))
            d.ed_path.setText("")
            self.assertFalse(d.chk_mob.isEnabled())
        finally:
            d.done(0)

        # 何も無ければいつもどおり。ジャケットだけでも既定は出さない。
        self.assertEqual(RecordBackground().crowd, (True, True))
        self.assertEqual(RecordBackground(art=__file__).crowd, (False, False))
        # 前の版の記録(既定が「出す」)は読まない。
        old = {"player_chart_art": {k: {"record_background": {"dancers": True, "mob": True}}
                                    for k in cfg["player_chart_art"]}}
        self.assertEqual((record_background(old, tja).show_dancers,
                          record_background(old, tja).show_mob), (False, False))

        class Screen:
            calls = []

            def set_crowd_visible(self, *a):
                self.calls.append(a)
        s = Screen()
        recorder.set_background_passthrough(s, True, 1.0, False, True)
        recorder.set_background_passthrough(s, False)     # 録り終えたら戻る
        self.assertEqual(s.calls, [(False, True), (True, True)])


if __name__ == "__main__":
    unittest.main()
