"""背景動画の追従・古い通知破棄・Player画面退出時の停止。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from neotja import settings
_TMP = tempfile.mkdtemp(prefix="neotja-video-test-")
_CFG = Path(_TMP) / "settings.json"
_CFG.write_text('{"master_volume":0.0}', encoding="utf-8")
settings.settings_path = lambda: _CFG
settings._primary_settings_path = lambda: _CFG
settings._fallback_settings_path = lambda: _CFG
from gui_support import real_qt_test


class Core:
    def __init__(self):
        self.ready, self.pos, self.duration, self.durations, self.restarts = True, 2.0, None, [], 0
    def demo_ready(self): return self.ready
    def demo_playing(self): return self.ready
    def demo_position(self): return self.pos
    def set_demo_video_duration(self, d): self.duration = d; self.durations.append(d)
    def restart_demo(self): self.restarts += 1


class Reader:
    """ffmpeg を起こさない読み手。頼んだ時刻までのいちばん新しいコマをすぐ返す。"""
    made = []
    def __init__(self, path, start, w, h, fps, **_kw):
        import time
        self.start, self.size, self.fps, self.n, self.eof = start, (w, h), fps, 0, False
        self.started_at, self.closed = time.monotonic(), False
        self.made.append(self)
    def take(self, t):
        from PySide6.QtGui import QImage
        n = int((t - self.start) * self.fps + .5) + 1
        if n <= self.n:
            return None
        self.n, buf = n, bytearray(64)
        return self.start + (n - 1) / self.fps, QImage(buf, 4, 4, 16, QImage.Format_RGB32), buf
    def close(self): self.closed = True


def _wait(ms):
    """アプリと同じイベントループで待つ(QTest.qWait は GIL を離さず、裏のスレッドが止まる)。"""
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _video(case, core, frames, clear=lambda: None, free=False, info=(1920, 1080, 30.0, 10.0)):
    """調べ終わって流れ始めた DemoVideo(タイマーは止めてあり、_tick は試験が呼ぶ)。"""
    from unittest.mock import patch
    from neotja.player import backdrop
    from neotja.player.demo_video import DemoVideo
    Reader.made = []
    pa = patch.object(backdrop, "FrameReader", Reader)
    pa.start(); case.addCleanup(pa.stop)
    v = DemoVideo(core, frames.append, clear)
    v.free, v._found = free, [info]
    return v


class VideoSyncTests(unittest.TestCase):
    @real_qt_test
    def test_clock_wrap_pause_and_stale_duration(self):
        c, got = Core(), []
        v = _video(self, c, got)
        v._tick()
        self.assertEqual(c.duration, 10.0)
        self.assertEqual([r.start for r in Reader.made], [2.0])
        c.pos = 2.5; v._tick()
        self.assertAlmostEqual(v._at, 2.5, delta=1 / 30)        # いまの音に合うコマ
        n = len(got); v._tick(); self.assertEqual(len(got), n)  # 止まっている間は増えない
        # 末尾からDEMOSTARTへ戻ったら、その位置から読み直す。
        c.pos = 2.0; v._tick()
        self.assertEqual([r.start for r in Reader.made], [2.0, 2.0])
        self.assertTrue(Reader.made[0].closed)
        c.pos = 7.0; v._tick()                                  # 大きく先へ
        self.assertEqual(Reader.made[-1].start, 7.0)
        c.ready = False; c.pos = 0.0; v._tick()                 # 音源の用意待ち
        self.assertEqual(len(Reader.made), 3)
        c.ready, c.pos = True, 10.1; v._tick()                  # 動画が先に終わった
        self.assertEqual(c.restarts, 1)
        v.stop(); self.assertTrue(Reader.made[-1].closed); self.assertIsNone(c.duration)
        v.deleteLater()

    @real_qt_test
    def test_unreadable_video_stops(self):
        cleared = []
        v = _video(self, Core(), [], lambda: cleared.append(1), info=None)
        v._tick()
        self.assertEqual((Reader.made, cleared), ([], [1]))
        v.deleteLater()

    @real_qt_test
    def test_video_released_on_library_and_setting_off(self):
        from unittest.mock import patch
        from PySide6.QtCore import QObject
        from neotja.player.host import PlayerHost
        from neotja.player import demo_video, song_lists
        from test_player_preview import FakeCore, _chart
        class Video(QObject):
            made=[]
            def __init__(self,core,frame,clear,parent=None):
                super().__init__(parent);self.stopped=False;self.made.append(self)
                self._clear_callback=clear;self.frame=frame;self.free=False;self.path=''
            def start(self,path,free=False): self.path=path;self.free=free
            def stop(self): self.stopped=True
            def set_targets(self,frame,clear): self.frame=frame;self._clear_callback=clear
            def free_run(self): self.free=True
        with tempfile.TemporaryDirectory() as folder:
            path=_chart(Path(folder),'song',1)
            movie=Path(folder)/'bg.mp4';movie.write_bytes(b'fake')
            cfg={'master_volume':0.0}
            song_lists.set_chart_art(cfg,path,background=str(movie))
            with patch.object(PlayerHost,'core_factory',FakeCore), patch.object(demo_video,'DemoVideo',Video):
                host=PlayerHost(cfg,lambda:None);host.show();host.on_shown(); host.enter_section()
                try:
                    host.show_difficulty(path)
                    video=host._demo_video;self.assertIsNotNone(video)
                    host.show_library()
                    self.assertTrue(video.stopped);self.assertIsNone(host._demo_video)
                    host.show_difficulty(path)
                    video=host._demo_video
                    host._on_demo_setting('player_show_bg',False)
                    self.assertTrue(video.stopped);self.assertIsNone(host._demo_video)
                    host._on_demo_setting('player_show_bg',True)
                    video=host._demo_video
                    # 曲名表示へは止めずに引き継ぐ(test_intro_keeps_video_running)。
                    host.start_intro(path, 'Oni')
                    self.assertFalse(video.stopped);self.assertIs(host._demo_video,video)
                    self.assertEqual(video.frame,host.intro.set_video_frame)
                    self.assertFalse(video.free)
                    host._seq._stop_demo()            # 5秒目: 試聴を止める
                    self.assertTrue(video.free)       # 絵は自分の時計で流し続ける
                    host.show_difficulty(path)
                    self.assertTrue(video.stopped)
                    video=host._demo_video
                    host.shutdown()
                    self.assertTrue(video.stopped);self.assertIsNone(host._demo_video)
                finally:
                    host.shutdown();host.close();host.deleteLater()

class FreeRunTests(unittest.TestCase):
    @real_qt_test
    def test_free_run_loops_without_audio_clock(self):
        import time
        from neotja.player.demo_video import DemoVideo
        core, got_a, got_b, cleared = Core(), [], [], []
        v = _video(self, core, got_a, lambda: cleared.append('a'))
        v._tick()
        self.assertEqual(len(got_a), 1)
        # 引き継ぎ: 最後の絵をすぐ新しい先へ。
        v.set_targets(got_b.append, lambda: cleared.append('b'))
        self.assertEqual(len(got_b), 1)
        # 試聴が止まった(音源の時計が無い)→ 今の位置から自分で流し続ける。
        core.ready = False
        v.free_run()
        self.assertTrue(v.free)
        v._zero -= 1.0                # 1秒たった
        v._tick()
        self.assertAlmostEqual(v._at, 3.0, delta=.1)
        self.assertEqual(len(Reader.made), 1)
        v._zero = time.monotonic() - 10.0      # 終わり → 頭へ
        v._tick()
        self.assertEqual(Reader.made[-1].start, 0.0)
        core.durations.clear()
        v.stop()
        self.assertEqual(cleared, ['b'])
        self.assertEqual(core.durations, [])      # 自分の時計のときは試聴へ触らない
        self.assertIsNone(v.last_image)
        # 音源の時計が無い使い方(結果画面): core=None でも落ちない。
        w = DemoVideo(None, got_a.append, lambda: None)
        w.free = True
        w.stop()
        w.deleteLater()
        v.deleteLater()

    @real_qt_test
    def test_real_video_free_mode_plays_muted_and_loops(self):
        """本物の動画(短い H264 を作れるときだけ)を free で流す。"""
        import shutil
        import subprocess
        from neotja.player.demo_video import DemoVideo
        try:
            import imageio_ffmpeg
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001
            self.skipTest('ffmpeg が無い')
        with tempfile.TemporaryDirectory() as d:
            movie = os.path.join(d, 'bg.mp4')
            r = subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-f', 'lavfi', '-i',
                                'testsrc=size=160x90:rate=30:duration=1', '-pix_fmt', 'yuv420p',
                                movie], capture_output=True)
            if r.returncode != 0 or not os.path.exists(movie):
                self.skipTest('動画を作れない')
            frames = []
            v = DemoVideo(None, frames.append, lambda: None)
            v.start(movie, free=True)
            from PySide6.QtTest import QTest
            for _ in range(500):
                _wait(10)
                if len(frames) > 45:
                    break
            self.assertGreater(len(frames), 45)        # 1秒の動画が止まらずに回る
            v.stop()
            v.deleteLater()
            QTest.qWait(50)


class DriftTests(unittest.TestCase):
    @real_qt_test
    def test_real_h264_follows_clock_within_a_frame(self):
        """本物の H264(キーフレーム間隔 250)を、DEMOSTART 7.3 秒からの時計に
        追従させる。3 秒後からのずれの平均が 20ms 未満。"""
        import statistics
        import subprocess
        import time as _t
        from PySide6.QtTest import QTest
        from neotja.player.demo_video import DemoVideo
        try:
            import imageio_ffmpeg
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001
            self.skipTest('ffmpeg が無い')
        with tempfile.TemporaryDirectory() as d:
            movie = os.path.join(d, 'bg.mp4')
            r = subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-f', 'lavfi', '-i',
                                'testsrc2=size=960x540:rate=30:duration=20',
                                '-f', 'lavfi', '-i', 'sine=frequency=440:duration=20',
                                '-pix_fmt', 'yuv420p', '-g', '250', '-shortest', movie],
                               capture_output=True)
            if r.returncode != 0 or not os.path.exists(movie):
                self.skipTest('動画を作れない')

            class Clock:
                start = None
                def demo_ready(self): return True
                def demo_playing(self): return self.start is not None
                def demo_position(self):
                    return 7.3 + (_t.monotonic() - self.start) if self.start else 7.3
                def set_demo_video_duration(self, dd): pass
                def restart_demo(self): pass

            clock = Clock()
            errs = []

            def frame(_image):
                if clock.start is not None and _t.monotonic() - clock.start > 3.0:
                    errs.append(v._at - clock.demo_position())
            v = DemoVideo(clock, frame, lambda: None)
            v.start(movie)
            clock.start = _t.monotonic()
            end = _t.monotonic() + 6.0
            while _t.monotonic() < end:
                _wait(5)
            v.stop()
            v.deleteLater()
            QTest.qWait(50)
            self.assertGreater(len(errs), 40)
            mean = statistics.mean(errs)
            self.assertLess(abs(mean), 0.02, 'mean drift %.1fms' % (mean * 1000))


if __name__=='__main__': unittest.main()
