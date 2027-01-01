"""演奏画面の最初の1枚の支度(play_warm)。条件が外れたら何もしない。"""
import types
import unittest
from unittest import mock

import gui_support  # noqa: F401
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from neotja.player import play_warm


class PlayWarmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _host(self):
        h = QWidget()
        cp = types.SimpleNamespace(_skin_ready=True)
        screen = mock.Mock(spec=["isVisible", "devicePixelRatioF", "_build_static_layer"])
        screen.isVisible.return_value = False
        screen.devicePixelRatioF.return_value = 1.0
        screen._skin_ready, screen._render_scale = True, 1.5
        screen._bg_passthrough, screen.chart_preview = False, cp
        screen.native_screen_window = False
        h._core = types.SimpleNamespace(dock=types.SimpleNamespace(game_screen=screen))
        h._shutting_down, h._dan, h._calib = False, None, None
        h._seq, h._play_ctx = object(), ("a.tja", "Oni")
        h.body, h.play_page = mock.Mock(), None
        self.addCleanup(h.deleteLater)
        return h, screen

    def _run(self, h, start, before=None):
        got = []
        w = play_warm.PlayWarm(h)
        with mock.patch.multiple(play_warm, INTRO_WAIT=0, INTRO_STEP=0, BLACK_STEP=0,
                                 _bake=lambda _s, k, n: got.append((n, k)),
                                 _touch=lambda _s, k, n: got.append((n, k))):
            getattr(w, start)()
            if before:
                before()
            QTest.qWait(60)
        return w, got

    def test_black_builds_the_fixed_part_at_the_real_scale(self):
        h, screen = self._host()
        _w, got = self._run(h, "entering")
        screen._build_static_layer.assert_called_once_with(1.5)
        self.assertEqual(screen._static_layer_dpr, 1.5)
        self.assertEqual([n for n, _k in got], ["plate", "light", "lane", "upload"])

    def test_nothing_after_leaving_or_when_shown(self):
        h, screen = self._host()
        self.assertEqual(self._run(h, "intro", lambda: setattr(h, "_seq", None))[1], [])
        h._dan = object()
        self.assertEqual(self._run(h, "entering")[1], [])
        h._dan = None
        screen.isVisible.return_value = True
        self.assertEqual(self._run(h, "entering")[1], [])
        screen._build_static_layer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
