# オート OFF の演奏では、連打で飛ぶ音符と風船の割れる絵を
# **実際に叩いた記録**から決める(利用者の指定 2026-12-02)。
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _Sp:
    def __init__(self, start, end, begun=False, pop_t=None):
        self.start, self.end, self.begun, self.pop_t = start, end, begun, pop_t


class _St:
    def __init__(self, presses=(), spans=()):
        self.presses = list(presses)     # [(t, kind, side)]
        self.spans = {round(s.start, 3): s for s in spans}

    def recent_presses(self, now, window):
        out = []
        for t, kind, side in reversed(self.presses):
            el = now - t
            if 0.0 <= el < window:
                out.append((el, kind, side))
        return out

    def span_at_start(self, start):
        return self.spans.get(round(start, 3))


class AutoOffRollBalloonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _lane(self):
        from neotja.chart_preview_widget import ChartPreviewWidget
        lane = ChartPreviewWidget()
        self.addCleanup(lane.deleteLater)
        return lane

    def test_roll_flies_only_actual_presses_with_their_kind(self):
        from neotja.constants import KIND_DON, KIND_KA
        lane = self._lane()
        lane._rolls = [(1.0, 2.0, "5", 20), (3.0, 4.0, "6", 20)]
        lane._span_starts = ([1.0, 3.0], [], [])
        lane._play_state = _St(presses=[(0.5, KIND_DON, 0), (1.2, KIND_DON, 0),
                                        (1.4, KIND_KA, 1), (3.5, KIND_KA, 0)])
        try:
            got = lane.recent_roll_hits(1.5, 1.2)
            self.assertEqual([c for _e, c in got], ["2", "1"])
            self.assertEqual(lane.recent_roll_hits(3.6, 0.5)[0][1], "4")
            self.assertEqual(lane.recent_roll_hits(2.5, 0.3), [])
        finally:
            lane._play_state = None
        # 演奏モードでなければ、これまでどおり等分の自動打
        self.assertTrue(lane.recent_roll_hits(1.5, 0.5))

    def test_balloon_state_follows_play_record(self):
        lane = self._lane()
        lane._balloons = [(1.0, 1.5, "7")]       # 自動なら 1.5 で割れる
        lane._balloon_pops = [True]
        lane._kusudamas, lane._kusudama_pops = [], []
        lane._span_starts = ([], [1.0], [])
        sp = _Sp(1.0, 3.0)
        lane._play_state = _St(spans=[sp])
        try:
            self.assertIsNone(lane.balloon_state(1.2))   # 叩いていない
            sp.begun = True
            self.assertEqual(lane.balloon_state(1.2), "hitting")
            self.assertEqual(lane.balloon_state(1.6), "hitting")  # まだ割れない
            self.assertIsNone(lane.balloon_state(3.1))   # 割れずに終わった
            sp.pop_t = 2.0
            self.assertEqual(lane.balloon_state(2.1), "broke")
            self.assertIsNone(lane.balloon_state(2.0 + lane.BALLOON_BROKE_SEC + 0.01))
        finally:
            lane._play_state = None
        self.assertEqual(lane.balloon_state(1.2), "hitting")


if __name__ == '__main__':
    unittest.main()
