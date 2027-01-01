"""難易度選択の試聴(DEMOSTART から流してループ)。音声デバイスには頼らない。

実行: アプリのフォルダで `PYTHONPATH=. .venv/Scripts/python.exe tests/test_player_preview.py`
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neotja import settings  # noqa: E402

_TMP = tempfile.mkdtemp(prefix='neotja-preview-test-')
_CFG = Path(_TMP) / 'settings.json'
settings.settings_path = lambda: _CFG
settings._primary_settings_path = lambda: _CFG
settings._fallback_settings_path = lambda: _CFG

from gui_support import real_qt_test  # noqa: E402


def _chart(folder, name, demostart=None, wave=True):
    folder.mkdir(parents=True, exist_ok=True)
    lines = ['TITLE:' + name, 'BPM:120']
    if wave:
        (folder / (name + '.ogg')).write_bytes(b'not really audio')
        lines.append('WAVE:%s.ogg' % name)
    if demostart is not None:
        lines.append('DEMOSTART:%s' % demostart)
    lines += ['COURSE:Oni', 'LEVEL:9', '#START', '1111,', '#END']
    p = folder / (name + '.tja')
    p.write_text('\n'.join(lines), encoding='cp932')
    return str(p)


# ----------------------------------------------------------------------
# PlayerCore の予約・折り返しを、音声エンジンの代わりの偽物で確かめる
# ----------------------------------------------------------------------
class FakeAudio:
    def __init__(self):
        self.calls = []
        self.pos = 0

    def seek(self, ms):
        self.calls.append(('seek', ms))
        self.pos = ms

    def play(self):
        self.calls.append(('play',))

    def pause(self):
        self.calls.append(('pause',))

    def position(self):
        return self.pos


class FakeDock:
    def __init__(self, duration=60.0):
        self.audio = FakeAudio()
        self.duration = duration
        self.decoding = None
        self.loaded = []

    def load_wave_only(self, path):
        if not path or not os.path.exists(path):
            return False
        self.loaded.append(path)
        self.decoding = path
        return True

    def is_decoding(self, wave_path=None):
        return self.decoding is not None and (wave_path is None or wave_path == self.decoding)

    def duration_seconds(self):
        return self.duration

    def set_audition(self, on):
        pass

    def set_volume(self, v):
        pass

    def set_master_volume(self, v):
        pass

    def cancel_predecode(self):
        pass


class FakeTimer:
    def __init__(self):
        self.running = False

    def start(self, ms):
        self.running = True

    def stop(self):
        self.running = False


def _core(duration=60.0):
    from neotja.player.core import PlayerCore
    core = PlayerCore.__new__(PlayerCore)      # PreviewDock は作らない
    core.cfg = {}
    core._loop = None
    core._pending = None
    core._ready = None
    core._loop_timer = FakeTimer()
    core.dock = FakeDock(duration)
    return core


def _ready(core, path):
    core.dock.decoding = None
    core._on_song_ready(path)


class CoreDemoTests(unittest.TestCase):
    def test_video_shorter_loops_audio_at_shared_end(self):
        with tempfile.TemporaryDirectory() as d:
            path = _chart(Path(d), 'demo', 12.5)
            core = _core(60.0)
            core.play_demo(path, 12.5)
            core.set_demo_video_duration(20.0)
            self.assertFalse(core.demo_ready())
            _ready(core, os.path.join(d, 'demo.ogg'))
            self.assertTrue(core.demo_ready())
            self.assertEqual(core.demo_start(), 12.5)
            core.dock.audio.calls.clear()
            core.dock.audio.pos = 19980
            core._tick_loop()
            self.assertEqual(core.dock.audio.calls, [('seek', 12500), ('play',)])
            self.assertEqual(core.demo_position(), 12.5)

    def test_video_duration_before_and_after_audio_ready_corrects_start(self):
        for early in (False, True):
            with self.subTest(early=early), tempfile.TemporaryDirectory() as d:
                path = _chart(Path(d), 'demo', 40.0)
                core = _core(60.0)
                core.play_demo(path, 40.0)
                if early:
                    core.set_demo_video_duration(30.0)
                _ready(core, os.path.join(d, 'demo.ogg'))
                if not early:
                    core.set_demo_video_duration(30.0)
                self.assertEqual(core.demo_start(), 0.0)
                self.assertEqual(core.demo_position(), 0.0)
                self.assertEqual(core.dock.audio.calls[-2:], [('seek', 0), ('play',)])

    def test_short_audio_and_new_demo_ignore_previous_video_length(self):
        with tempfile.TemporaryDirectory() as d:
            path = _chart(Path(d), 'demo', 5)
            core = _core(15.0)
            core.play_demo(path, 5)
            core.set_demo_video_duration(100)
            _ready(core, os.path.join(d, 'demo.ogg'))
            core.dock.audio.calls.clear()
            core.dock.audio.pos = 14980
            core._tick_loop()
            self.assertEqual(core.dock.audio.calls, [('seek', 5000), ('play',)])
            core.set_demo_video_duration(2)
            core.play_demo(path, 5)
            _ready(core, os.path.join(d, 'demo.ogg'))
            self.assertEqual(core.demo_start(), 5.0)
            self.assertIsNone(core._demo_video_duration)
            core.stop_audio()
            self.assertFalse(core.demo_ready())
            self.assertFalse(core.restart_demo())
            self.assertFalse(core._loop_timer.running)

    def test_video_duration_ignored_for_selection_bgm(self):
        with tempfile.TemporaryDirectory() as d:
            wave = Path(d) / 'bgm.ogg'
            wave.write_bytes(b'audio')
            core = _core(60.0)
            core._start_audio(str(wave), 0, loop=True)
            core.set_demo_video_duration(10)
            _ready(core, str(wave))
            core.dock.audio.calls.clear()
            core.dock.audio.pos = 11000
            core._tick_loop()
            self.assertEqual(core.dock.audio.calls, [])
            self.assertFalse(core.demo_ready())
            self.assertFalse(core.restart_demo())

    def test_removing_video_duration_keeps_continuous_intro_audio(self):
        with tempfile.TemporaryDirectory() as d:
            path = _chart(Path(d), 'demo', 40)
            core = _core(60.0)
            core.play_demo(path, 40)
            core.set_demo_video_duration(30)
            _ready(core, os.path.join(d, 'demo.ogg'))
            self.assertEqual(core.demo_start(), 0.0)
            core.dock.audio.pos = 7000
            core.dock.audio.calls.clear()
            core.set_demo_video_duration(None)
            self.assertEqual(core.dock.audio.calls, [])
            self.assertEqual(core.demo_position(), 7.0)
            self.assertEqual(core.demo_start(), 0.0)
            self.assertIsNone(core._demo_video_duration)

    def test_demostart_parse(self):
        from neotja.player.core import demo_start_seconds
        self.assertEqual(demo_start_seconds('DEMOSTART:12.5\n'), 12.5)
        self.assertEqual(demo_start_seconds('DEMOSTART:abc\n'), 0.0)     # 読めない
        self.assertEqual(demo_start_seconds('DEMOSTART:-5\n'), 0.0)      # 負
        self.assertEqual(demo_start_seconds('TITLE:x\n'), 0.0)           # 無い

    def test_starts_at_demostart_after_ready_and_loops_back(self):
        with tempfile.TemporaryDirectory() as d:
            a = _chart(Path(d) / 'a', 'a', 12.5)
            core = _core(60.0)
            wave = os.path.join(os.path.dirname(a), 'a.ogg')
            core.play_demo(a, 12.5)
            self.assertEqual(core.dock.audio.calls, [])      # 読み終わるまで鳴らさない
            _ready(core, wave)
            self.assertEqual(core.dock.audio.calls, [('seek', 12500), ('play',)])
            self.assertTrue(core._loop_timer.running)
            # 音源の終わり(の 0.05 秒手前)まで来たら DEMOSTART へ戻る。
            core.dock.audio.calls.clear()
            core.dock.audio.pos = 59980
            core._tick_loop()
            self.assertEqual(core.dock.audio.calls, [('seek', 12500), ('play',)])

    def test_demostart_beyond_length_starts_from_zero(self):
        with tempfile.TemporaryDirectory() as d:
            a = _chart(Path(d) / 'a', 'a', 999)
            core = _core(30.0)
            core.play_demo(a, 999)
            _ready(core, os.path.join(os.path.dirname(a), 'a.ogg'))
            self.assertEqual(core.dock.audio.calls, [('seek', 0), ('play',)])
            self.assertEqual(core._loop[0], 0.0)

    def test_negative_demostart_is_zero(self):
        with tempfile.TemporaryDirectory() as d:
            a = _chart(Path(d) / 'a', 'a')
            core = _core()
            core.play_demo(a, -3)
            _ready(core, os.path.join(os.path.dirname(a), 'a.ogg'))
            self.assertEqual(core.dock.audio.calls[0], ('seek', 0))

    def test_stale_ready_of_previous_song_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            a = _chart(Path(d) / 'a', 'a', 5)
            b = _chart(Path(d) / 'b', 'b', 7)
            wa = os.path.join(os.path.dirname(a), 'a.ogg')
            wb = os.path.join(os.path.dirname(b), 'b.ogg')
            core = _core()
            core.play_demo(a, 5)
            core.stop_audio()
            core.play_demo(b, 7)
            _ready(core, wa)                          # 前の曲の知らせが遅れて届く
            self.assertNotIn(('play',), core.dock.audio.calls)
            _ready(core, wb)
            self.assertIn(('seek', 7000), core.dock.audio.calls)
            # 止めたあとに届いた知らせでも鳴らさない。
            core.dock.audio.calls.clear()
            core.play_demo(a, 5)
            core.stop_audio()
            _ready(core, wa)
            self.assertEqual(core.dock.audio.calls, [('pause',)])


# ----------------------------------------------------------------------
# PlayerHost: どの出口でも試聴が止まるか
# ----------------------------------------------------------------------
class FakeCore:
    instances = []

    def __init__(self, cfg):
        self.cfg = cfg
        self.log = []
        self.dock = FakeDock()
        FakeCore.instances.append(self)

    def play_demo(self, path, demo):
        self.log.append(('play', os.path.basename(path), demo))

    def stop_audio(self):
        self.log.append(('stop',))

    def shutdown(self):
        self.log.append(('shutdown',))

    def predecode(self, path):
        self.log.append(('predecode', os.path.basename(path)))

    def chart_ready(self):
        return False

    def load(self, path, course_key=None, play_mode=None):
        self.log.append(('load', course_key))
        return True

    def play_chart(self, at=0.0):
        self.log.append(('play_chart', at))


class HostPreviewTests(unittest.TestCase):
    def setUp(self):
        from neotja.player.host import PlayerHost
        FakeCore.instances.clear()
        self._orig = PlayerHost.core_factory
        PlayerHost.core_factory = FakeCore

    def tearDown(self):
        from neotja.player.host import PlayerHost
        PlayerHost.core_factory = self._orig

    @real_qt_test
    def test_preview_starts_and_stops_on_every_exit(self):
        from neotja.player.host import PlayerHost
        with tempfile.TemporaryDirectory() as d:
            a = _chart(Path(d) / 'a', 'a', 12.5)
            b = _chart(Path(d) / 'b', 'b', 'xyz')
            host = PlayerHost({'master_volume': 0.0}, lambda: None)
            host.resize(1600, 900)
            host.show()
            host.on_shown(); host.enter_section()
            self.assertEqual(FakeCore.instances, [])   # 開くまで作らない
            host.library.choose(a)
            core = FakeCore.instances[0]
            self.assertEqual(core.log, [('stop',), ('play', 'a.tja', 12.5)])
            # 別の曲: 先に止めてから。DEMOSTART が読めなければ 0。
            core.log.clear()
            host.library.choose(b)
            self.assertEqual(core.log, [('stop',), ('play', 'b.tja', 0.0)])
            # Play は曲名表示へ進み、試聴はその場では止めない(test_player_intro.py)。
            host.show_difficulty(a)
            core.log.clear()
            host.difficulty.play()
            self.assertNotIn(('stop',), core.log)
            self.assertIs(host.body.currentWidget(), host.intro)
            host.stop_preview()
            for click, name in ((host.difficulty.btn_record, 'record'),):
                host.show_difficulty(a)
                core.log.clear()
                got = []
                host.play_requested.connect(lambda *x: got.append('play'))
                host.record_requested.connect(lambda *x: got.append('record'))
                click.click()
                self.assertEqual(core.log[0], ('stop',), name)
                host.play_requested.disconnect()
                host.record_requested.disconnect()
            # 「戻る」は試聴を止めない(選曲で続きを流す。test_player_library_preview)。
            host.show_difficulty(a)
            core.log.clear()
            host.difficulty.btn_back.click()
            self.assertNotIn(('stop',), core.log)
            self.assertIs(host.body.currentWidget(), host.library)
            host.show_difficulty(a)
            core.log.clear()
            host.shutdown()
            self.assertEqual(core.log, [('stop',), ('shutdown',)])
            self.assertEqual(len(FakeCore.instances), 1)
            host.deleteLater()

    @real_qt_test
    def test_leaving_player_stops_preview(self):
        from gui_support import editor_session
        with tempfile.TemporaryDirectory() as d:
            a = _chart(Path(d) / 'a', 'a', 3)
            with editor_session() as (win, _root):
                win.show()
                win.start_screen.btn_player.click()
                win.player_page.library.choose(a)
                core = FakeCore.instances[0]
                core.log.clear()
                win.player_page.back_requested.emit()    # ランチャーへ
                self.assertEqual(core.log, [('stop',)])
                self.assertFalse(win.is_player_visible())


# ----------------------------------------------------------------------
# 操作音
# ----------------------------------------------------------------------
class FakeMixerCore:
    device_sr = 48000

    def __init__(self):
        self.posts = []

    def post(self, cmd):
        self.posts.append(cmd)


class FakeEngine:
    def __init__(self):
        self.core = FakeMixerCore()
        self.played = []
        self.hit_sounds = type('H', (), {'play_once': lambda _s, k: self.played.append(k)})()


class UiSoundTests(unittest.TestCase):
    def test_don_and_ka_go_through_mixer(self):
        from neotja.player.ui_sound import UiSounds
        eng = FakeEngine()
        snd = UiSounds(lambda: eng)
        snd.play('ka')
        snd.play('don')
        # F1(打音の ON/OFF)を見ない ui_now で鳴らす。
        self.assertEqual(eng.core.posts, [('ui_now', 'ka'), ('ui_now', 'don')])
        UiSounds(lambda: None).don()                              # 道が無くても落ちない

    @real_qt_test
    def test_clicks_make_sounds_without_touching_preview(self):
        from neotja.player.host import PlayerHost
        orig = PlayerHost.core_factory
        PlayerHost.core_factory = FakeCore
        FakeCore.instances.clear()
        try:
            with tempfile.TemporaryDirectory() as d:
                a = _chart(Path(d) / 'a', 'a', 2)
                eng = FakeEngine()
                host = PlayerHost({'master_volume': 0.0}, lambda: None,
                                  audio_provider=lambda: eng)
                host.resize(1600, 900)
                host.show()
                host.on_shown(); host.enter_section()
                host.library.nav_saved.click()
                self.assertEqual([c[0] for c in eng.core.posts], ['ui_now'])
                host.library.choose(a)
                core = FakeCore.instances[0]
                core.log.clear()
                page = host.difficulty
                eng.core.posts.clear()
                # 選んでいるカードを押すと始まる(ドン)。ほかのカードは選ぶだけ(カッ)。
                started = []
                page.play_requested.disconnect()
                page.play_requested.connect(lambda _p, c: started.append(c))
                page.cards['Oni'].clicked.emit('Oni')
                self.assertEqual((eng.core.posts, started), ([('ui_now', 'don')], ['Oni']))
                eng.core.posts.clear()
                page.selected = 'Hard'
                page.cards['Oni'].clicked.emit('Oni')
                self.assertEqual((eng.core.posts, started), ([('ui_now', 'ka')], ['Oni']))
                from PySide6.QtCore import QPoint, Qt
                from PySide6.QtTest import QTest
                QTest.mouseClick(page.cards['Easy'], Qt.LeftButton, pos=QPoint(60, 60))
                self.assertEqual(len(eng.core.posts), 1)         # 無いカードは鳴らない
                page.btn_swap.click()                            # 裏が無いので押されない扱いでも可
                page.btn_settings.click()
                page.settings.switches['player_show_lyric'].click()
                n = len([c for c in eng.core.posts if c[0] == 'ui_now'])
                self.assertGreaterEqual(n, 2)
                self.assertEqual(core.log, [])                   # 試聴は止めない
                host.shutdown()
                host.deleteLater()
        finally:
            PlayerHost.core_factory = orig


if __name__ == '__main__':
    unittest.main()
