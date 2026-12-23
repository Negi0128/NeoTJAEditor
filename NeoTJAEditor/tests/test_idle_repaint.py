"""止めているあいだの塗り直しの間引き(GameScreen._tick_hud)。

以前は再生中と同じ間隔(1ms まで)で塗り続け、譜面を書いているだけでも CPU を
1コア使い切っていた(2026-12-23)。"""
import time
import types
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QWidget

from neotja import game_screen as gs

_app = QApplication.instance() or QApplication([])


class _Screen(gs._GameScreenBase, QWidget):
    def __init__(self, lane_active=False):
        QWidget.__init__(self)
        self.painted = 0
        timer = types.SimpleNamespace(isActive=lambda: lane_active, interval=lambda: 1)
        self.chart_preview = types.SimpleNamespace(_timer=timer)
        self._hud_timer = mock.Mock()
        self._ms = self.IDLE_MS
        self._hud_timer.interval.side_effect = lambda: self._ms
        self._hud_timer.setInterval.side_effect = lambda ms: setattr(self, "_ms", ms)

    def isVisible(self):
        return True


class IdleTest(unittest.TestCase):
    def test_slows_down_when_nothing_changes(self):
        s = _Screen()
        s.update()
        self.assertEqual(s._ms, s.LIVELY_MS)        # 動きがあれば細かく
        s._tick_hud()
        self.assertEqual(s._ms, s.LIVELY_MS)
        s._lively_until = time.monotonic() - 1.0
        s._tick_hud()                               # 自分の塗り直しでは延びない
        s._tick_hud()
        self.assertEqual(s._ms, s.IDLE_MS)

    def test_does_not_repaint_while_the_lane_runs(self):
        s = _Screen(lane_active=True)
        with mock.patch.object(QWidget, "update") as up:
            s._tick_hud()
        up.assert_not_called()


if __name__ == "__main__":
    unittest.main()
