"""オート OFF ではクリア背景を叩いた結果のゲージで切り替える(2026-12-04)。

以前は譜面から求めたオートのクリア時刻を使っていて、届いていなくても
その時刻を過ぎるとクリア背景・脈打ち・5体目の踊り子が出ていた。"""
from types import SimpleNamespace
import unittest


class _Gauge:
    def cleared(self, hits):
        return hits >= 10


def _screen(play):
    from neotja.game_screen import _GameScreenBase as GameScreen
    s = SimpleNamespace(_clear_time=5.0, _gauge=_Gauge(), _play_clear=(None, None),
                        chart_preview=SimpleNamespace(play_state=lambda: play[0]))
    s._reached_t0 = lambda *a: GameScreen._reached_t0(s, *a)
    return s, (lambda now: GameScreen._clear_t0(s, now))


class PlayClearTimeTest(unittest.TestCase):
    def test_auto_keeps_chart_clear_time(self):
        _s, t0 = _screen([None])
        self.assertEqual(t0(8.0), 5.0)

    def test_play_mode_follows_real_gauge(self):
        hits = [0]
        play = [SimpleNamespace(gauge_hits=lambda: hits[0])]
        _s, t0 = _screen(play)
        self.assertIsNone(t0(8.0))          # オートの時刻を過ぎても未クリア
        hits[0] = 10
        self.assertEqual(t0(9.0), 9.0)      # 届いた瞬間から
        self.assertEqual(t0(10.0), 9.0)
        hits[0] = 9
        self.assertIsNone(t0(11.0))         # 落ちたら通常へ
        hits[0] = 12
        self.assertEqual(t0(12.0), 12.0)    # 届き直した時刻から

    def test_new_play_state_starts_over(self):
        hits = [10]
        play = [SimpleNamespace(gauge_hits=lambda: hits[0])]
        _s, t0 = _screen(play)
        self.assertEqual(t0(9.0), 9.0)
        play[0] = SimpleNamespace(gauge_hits=lambda: hits[0])
        self.assertEqual(t0(3.0), 3.0)


if __name__ == "__main__":
    unittest.main()


class PlayJoinTimeTest(unittest.TestCase):
    """4体目の踊り子も叩いた結果のゲージで跳び出す(2026-12-04)。"""

    def test_join_follows_real_gauge(self):
        from neotja.game_screen import _GameScreenBase as G, DANCER_JOIN_RATIO
        hits = [0]
        play = SimpleNamespace(gauge_hits=lambda: hits[0])
        g = SimpleNamespace(ratio=lambda h: h / 100.0)
        s = SimpleNamespace(_dancer_join_time=2.0, _gauge=g, _play_join=(None, None),
                            chart_preview=SimpleNamespace(play_state=lambda: play))
        s._reached_t0 = lambda *a: G._reached_t0(s, *a)
        t0 = lambda now: G._join_t0(s, now)
        self.assertIsNone(t0(5.0))
        hits[0] = int(DANCER_JOIN_RATIO * 100) + 1
        self.assertEqual(t0(6.0), 6.0)
        self.assertEqual(t0(7.0), 6.0)
