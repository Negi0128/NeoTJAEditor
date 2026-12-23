"""合作: 再生したまま飛んだとき、追従側もそろうか(neotja/collab_play.py)。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QCoreApplication, QObject, Signal

from neotja import collab_play as P

app = QCoreApplication.instance() or QCoreApplication([])


class _Session(QObject):
    stateChanged = Signal()
    playPosReceived = Signal(str, float)

    def __init__(self):
        super().__init__()
        self.sent, self.play_rates = [], {}

    def is_on(self):
        return True

    def send_play(self, at, on, rate=None):
        self.sent.append(("play", round(at, 2), rate))

    def send_play_pos(self, at, rate):
        self.sent.append(("pos", round(at, 2), rate))


class _Win(QObject):
    collab_follow_who = ""

    def __init__(self):
        super().__init__()
        self.at, self.playing, self.speed, self.taken = 0.0, True, 1.0, []
        self.preview_dock = SimpleNamespace(
            audio=SimpleNamespace(position=lambda: (self.at + 3.0) * 1000,
                                  is_playing=lambda: self.playing),
            lead_seconds=lambda: 3.0, playback_speed=lambda: self.speed,
            set_playback_speed=self._speed)

    def _speed(self, rate, save=True):
        assert save is False
        self.speed = rate

    def _collab_take_play(self, who, at, on):
        self.taken.append((who, at, on))
        self.at = at


class PlaySyncTest(unittest.TestCase):
    def setUp(self):
        self.win, self.cs, self.now = _Win(), _Session(), 100.0
        self.sync = P.PlaySync(self.win, self.cs)
        p = mock.patch.object(P.time, "monotonic", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def _run(self, sec):
        for _ in range(round(sec * 10)):
            self.now += 0.1
            if self.win.playing:
                self.win.at += 0.1 * self.win.speed
            self.sync.tick()

    def test_seek_while_playing_is_sent_once(self):
        self._run(1.0)
        self.assertEqual(self.cs.sent, [])
        self.win.at = 40.0
        self._run(0.5)
        self.assertEqual(self.cs.sent, [("play", 40.2, 1.0)])

    def test_dragging_sends_only_where_it_settles(self):
        self._run(0.5)
        for at in (10.0, 20.0, 30.0, 50.0):
            self.win.at = at
            self._run(0.1)
        self.assertEqual(self.cs.sent, [])
        self._run(0.2)
        self.assertEqual(self.cs.sent, [("play", 50.2, 1.0)])

    def test_position_every_few_seconds_and_speed_change(self):
        self._run(6.5)
        self.assertEqual([k for k, _a, _r in self.cs.sent], ["pos", "pos"])
        self.cs.sent.clear()
        self.win.speed = 0.5
        self._run(0.5)
        self.assertEqual([(k, r) for k, _a, r in self.cs.sent], [("play", 0.5)])

    def test_slow_audio_is_not_a_seek(self):
        """音が詰まって遅れていくだけなら、飛んだことにしない。"""
        for _ in range(25):
            self.now += 0.1
            self.win.at += 0.04
            self.sync.tick()
        self.assertEqual(self.cs.sent, [])

    def test_follower_and_stopped_do_not_send(self):
        self.win.collab_follow_who = "A"
        self._run(5.0)
        self.win.at = 40.0
        self._run(5.0)
        self.win.collab_follow_who, self.win.playing = "", False
        self.win.at = 5.0
        self._run(5.0)
        self.assertEqual(self.cs.sent, [])

    def test_follower_fixes_only_a_real_gap(self):
        self.win.collab_follow_who = "A"
        self.win.at = 10.0
        for at in (10.1, 10.4, 10.1, 10.4):      # 1回だけの遅れは見逃す
            self.sync.take_pos("A", at)
        self.assertEqual(self.win.taken, [])
        self.sync.take_pos("A", 10.4)
        self.assertEqual(self.win.taken, [("A", 10.4, True)])
        self.sync.take_pos("A", 60.0)            # 大きければすぐ
        self.assertEqual(self.win.taken[-1], ("A", 60.0, True))
        n = len(self.win.taken)
        self.sync.take_pos("B", 5.0)             # 追っていない人
        self.win.playing = False
        self.sync.take_pos("A", 5.0)             # 自分は止めている
        self.assertEqual(len(self.win.taken), n)

    def test_speed_follows_and_comes_back(self):
        self.win.collab_follow_who = "A"
        self.cs.play_rates["A"] = 0.5
        self.sync.match_rate("A")
        self.assertEqual(self.win.speed, 0.5)
        self.win.collab_follow_who = ""
        self._run(0.1)
        self.assertEqual(self.win.speed, 1.0)


if __name__ == "__main__":
    unittest.main()
