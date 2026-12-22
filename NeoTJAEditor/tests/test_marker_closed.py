"""合作中の印は、置いた小節の終わりで必ず閉じる(利用者の指定 2026-12-24)。"""
import random
import unittest
from unittest import mock

from neotja import note_edit as n

HEAD = "COURSE:Oni\n#START\n"
BODY = "1000,\n2000,\n3000,\n4000,\n"


def rng(text):
    lines = text.split("\n")
    return lines.index("#START") + 1, lines.index("#END") + 1


def put(text, m, s=0, which="on", present=True, kind="GOGO"):
    r = n.run_op_closed(text, rng(text), {
        "kind": "marker", "a": (m, s), "grid": 4, "region": kind,
        "which": which, "present": present})
    return text if r is None else r["text"]


def body(text):
    return text[len(HEAD):-len("#END\n")]


class MarkerClosedTest(unittest.TestCase):
    T = HEAD + BODY + "#END\n"

    def test_closes_at_the_end_of_the_measure(self):
        self.assertEqual(body(put(self.T, 1)),
                         "1000,\n#GOGOSTART\n2000,\n#GOGOEND\n3000,\n4000,\n")
        self.assertEqual(body(put(self.T, 1, kind="BARLINE")),
                         "1000,\n#BARLINEOFF\n2000,\n#BARLINEON\n3000,\n4000,\n")
        self.assertEqual(body(put(self.T, 1, 2)),
                         "1000,\n20\n#GOGOSTART\n00,\n#GOGOEND\n3000,\n4000,\n")
        # 最後の小節でも閉じる。
        self.assertEqual(body(put(self.T, 3)),
                         "1000,\n2000,\n3000,\n#GOGOSTART\n4000,\n#GOGOEND\n")

    def test_neighbours_join(self):
        want = "1000,\n#GOGOSTART\n2000,\n3000,\n#GOGOEND\n4000,\n"
        self.assertEqual(body(put(put(self.T, 1), 2)), want)
        self.assertEqual(body(put(put(self.T, 2), 1)), want)
        self.assertEqual(body(put(put(put(self.T, 0), 2), 1)),
                         "#GOGOSTART\n1000,\n2000,\n3000,\n#GOGOEND\n4000,\n")
        # G は「その場に終わりの印がある」と見て消しに来る。それでも次へ伸びる。
        self.assertEqual(body(put(put(self.T, 1), 2, which="off", present=False)), want)
        self.assertEqual(body(put(put(self.T, 2), 3)),
                         "1000,\n2000,\n#GOGOSTART\n3000,\n4000,\n#GOGOEND\n")

    def test_off_and_remove_stay_in_the_measure(self):
        two = put(put(self.T, 1), 2)
        # 途中で終わらせる → その小節の残りだけ外れる。
        self.assertEqual(body(put(two, 2, 2, "off")),
                         "1000,\n#GOGOSTART\n2000,\n30\n#GOGOEND\n00,\n4000,\n")
        # 開始の印を消す → その小節だけ外れ、隣の人の小節は残る。
        self.assertEqual(body(put(two, 1, present=False)),
                         "1000,\n2000,\n#GOGOSTART\n3000,\n#GOGOEND\n4000,\n")
        self.assertEqual(put(put(self.T, 1), 1, present=False), self.T)

    def test_random_presses_only_change_their_own_measure(self):
        def states(t):
            b = n.course_body_span(t, rng(t))
            ls = n._region_lines(t, b, "GOGO")
            return [n._state_through(ls, n._key(m, s, 4))
                    for m in range(4) for s in range(4)]
        rnd = random.Random(5)
        for _ in range(60):
            t = self.T
            for _ in range(12):
                m, s = rnd.randrange(4), rnd.randrange(4)
                which, present = rnd.choice(("on", "off")), rnd.random() < .7
                on = (which == "on") == present
                want = states(t)
                want[m * 4 + s:m * 4 + 4] = [on] * (4 - s)
                t = put(t, m, s, which, present)
                self.assertEqual(states(t), want)
                self.assertEqual(n.open_regions(t, rng(t)), [])
                ls = [x[1] for x in n._region_lines(
                    t, n.course_body_span(t, rng(t)), "GOGO")]
                self.assertEqual(ls, [True, False] * (len(ls) // 2))    # 重複なし

    def test_cannot_leave_it_open(self):
        t = self.T.replace("2000,", "#GOGOSTART\n2000,\n#GOGOEND")
        r = n.run_op_closed(self.T, rng(self.T), {
            "kind": "region", "a": (2, 0), "b": (4, 0), "grid": 4,
            "region": "GOGO", "on": True})
        self.assertEqual(body(r["text"]),
                         "1000,\n2000,\n#GOGOSTART\n3000,\n4000,\n#GOGOEND\n")
        with self.assertRaises(n.OpenRegionError):
            # 終わりの印だけが消える操作。
            with mock.patch.object(n, "run_op", lambda t, r, o: {
                    "text": t.replace("#GOGOEND\n", "")}):
                n.run_op_closed(t, rng(t), {"kind": "delete_items"})


if __name__ == "__main__":
    unittest.main()
