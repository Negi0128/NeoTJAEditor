"""Player の WASAPI 排他モード(入れる・戻す・開けないとき)。機器は開かない。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neotja.mixer_engine import MixerAudioEngine  # noqa: E402


class _Stream:
    def __init__(self, sd, kw):
        self.sd, self.kw, self.latency = sd, kw, 0.004
        self.samplerate = kw['samplerate']
        self.active = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        self.sd.open.discard(self)


class FakeSd:
    """排他は、ほかに開いている流れがあると失敗する。"""

    def __init__(self, ok=True):
        self.open, self.ok = set(), ok

    class WasapiSettings:
        def __init__(self, exclusive=False, auto_convert=False):
            self.exclusive = exclusive

    def query_hostapis(self):
        return [{'name': 'Windows WASAPI', 'default_output_device': 0}]

    def query_devices(self, i=None, kind=None):
        d = {'name': 'dev', 'index': 0, 'hostapi': 0, 'max_output_channels': 2,
             'default_samplerate': 48000.0}
        return d if (i is not None or kind) else [d]

    def OutputStream(self, callback=None, **kw):
        ex = getattr(kw.get('extra_settings'), 'exclusive', False)
        if ex and (self.open or not self.ok):
            raise RuntimeError('device in use')
        s = _Stream(self, kw)
        self.open.add(s)
        return s


class ExclusiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _engine(self, sd):
        old = sys.modules.get('sounddevice')
        sys.modules['sounddevice'] = sd
        try:
            e = MixerAudioEngine()
        finally:
            if old is None:
                del sys.modules['sounddevice']
            else:
                sys.modules['sounddevice'] = old
        self.addCleanup(e.close)
        return e

    def _host(self, cfg, ed, eng):
        from neotja.player.host import PlayerHost

        class H:
            _engine_of = PlayerHost._engine_of
            _sound_engine = PlayerHost._sound_engine
            sync_exclusive = PlayerHost.sync_exclusive
            release_exclusive = PlayerHost.release_exclusive
            _leaving = False
            _exclusive_on = False
        h = H()
        h.cfg = cfg
        h._editor_audio = lambda: ed
        h._core = type('C', (), {'dock': type('D', (), {'audio': eng})()})()
        return h

    def test_on_and_back(self):
        sd = FakeSd()
        ed, eng = self._engine(sd), self._engine(sd)
        cfg = {'player_wasapi_exclusive': False}
        h = self._host(cfg, ed, eng)
        self.assertTrue(h.sync_exclusive())
        self.assertIs(h._sound_engine(), ed)
        cfg['player_wasapi_exclusive'] = True
        self.assertTrue(h.sync_exclusive())
        self.assertTrue(eng.is_exclusive())
        self.assertEqual(len(sd.open), 1)              # Editor の流れは手放した
        self.assertIs(h._sound_engine(), eng)
        self.assertFalse(ed._health_timer.isActive())  # 監視が開き直さない
        h.release_exclusive()                          # ランチャーへ
        self.assertFalse(eng.is_exclusive())
        self.assertEqual(len(sd.open), 2)
        self.assertTrue(ed._health_timer.isActive())
        self.assertIs(h._sound_engine(), ed)
        h._leaving = False                             # また Player へ
        self.assertTrue(h.sync_exclusive())
        self.assertTrue(eng.is_exclusive())

    def test_falls_back_to_shared(self):
        sd = FakeSd(ok=False)
        ed, eng = self._engine(sd), self._engine(sd)
        h = self._host({'player_wasapi_exclusive': True}, ed, eng)
        self.assertFalse(h.sync_exclusive())
        self.assertFalse(eng.is_exclusive())
        self.assertEqual(len(sd.open), 2)
        self.assertIs(h._sound_engine(), ed)
        self.assertTrue(all(s.active for s in sd.open))

    def test_setting_is_saved_and_off_by_default(self):
        from neotja import settings
        self.assertIs(settings.default_settings()['player_wasapi_exclusive'], False)


if __name__ == '__main__':
    unittest.main()
