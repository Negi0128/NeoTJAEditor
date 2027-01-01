"""演奏オプション(player/play_options.py)が譜面データをどう作り替えるか。"""
import random
import unittest

from neotja.player import play_options as po

HEAD = "TITLE:t\nBPM:120\nCOURSE:Oni\nLEVEL:5\nBALLOON:5\n#START\n"


def preview(body):
    from neotja.tja_analyzer import TJACourseAnalyzer
    return TJACourseAnalyzer({}).build_preview_timeline(HEAD + body + "#END\n", None, "Oni")


class PlayOptionsTests(unittest.TestCase):
    def test_speeds(self):
        self.assertEqual(po.SPEEDS[:3] + po.SPEEDS[14:], (0.5, 0.6, 0.7, 1.9, 2.0, 2.5, 3.0, 3.5, 4.0))

    def test_speed_multiplies_every_hs_and_keeps_the_source(self):
        pv = preview("#SCROLL 2\n1020,\n#SCROLL 0.5\n5000008000007080,\n")
        keep = repr(pv)
        out = po.apply(pv, {"speed": 1.5})
        self.assertEqual(repr(pv), keep)
        self.assertEqual([n[3] for n in out["notes"]], [3.0, 3.0])
        self.assertEqual(out["rolls"][0][4], 0.75)
        self.assertEqual(out["balloons"][0][3], 0.75)
        self.assertEqual([s[5] for s in out["span_se"]], [0.75] * len(pv["span_se"]))
        self.assertEqual([b[2] for b in out["bar_times"]], [b[2] * 1.5 for b in pv["bar_times"]])
        self.assertEqual([n[4] for n in out["notes"]], [n[4] for n in pv["notes"]])

    def test_abekobe_swaps_notes_and_their_text(self):
        pv = preview("1234,\n")
        out = po.apply(pv, {"abekobe": True})
        self.assertEqual([n[1] for n in out["notes"]], list("2143"))
        self.assertEqual(out["notes"][0][4][0], "カ")
        self.assertEqual(out["notes"][1][4][0], "ド")

    def test_random_rates(self):
        pv = preview("1111111111111111,\n" * 300)
        for rate in (0.2, 0.5):
            out = po.apply(pv, {"random": rate}, random.Random(1))
            got = sum(n[1] == "2" for n in out["notes"]) / len(out["notes"])
            self.assertAlmostEqual(got, rate, delta=0.03)
            back = po.apply(pv, {"random": rate, "abekobe": True}, random.Random(1))
            self.assertTrue(all(a[1] != b[1] for a, b in zip(out["notes"], back["notes"])))

    def test_icons_are_packed_in_order(self):
        cfg = {"player_opt_speed": 4.0, "player_opt_doron": True, "player_opt_abekobe": True,
               "player_opt_random": 2, "player_auto": True}
        self.assertEqual(po.icons(cfg), ["Speed/40", "Doron", "Mirror", "Hyper_Random", "Auto"])
        cfg.update(player_opt_speed=1.0, player_opt_abekobe=False, player_opt_random=1)
        self.assertEqual(po.icons(cfg), ["Doron", "Random", "Auto"])

    def test_every_icon_has_a_source(self):
        from neotja.skin_map import SKIN_MAP
        for v in po.SPEEDS:
            for r in (0, 1, 2):
                for n in po.icons({"player_opt_speed": v, "player_opt_random": r,
                                   "player_opt_doron": True, "player_opt_abekobe": True}):
                    self.assertIn("ModeSymbol/%s.png" % n, SKIN_MAP)

    def test_bad_settings_fall_back(self):
        cfg = {"player_opt_speed": 9, "player_opt_random": "x", "player_auto": False}
        self.assertEqual(po.chosen(cfg), {"speed": 1.0, "doron": False, "abekobe": False, "random": 0.0, "icons": []})
        self.assertEqual(po.badges(cfg), [])


if __name__ == "__main__":
    unittest.main()
