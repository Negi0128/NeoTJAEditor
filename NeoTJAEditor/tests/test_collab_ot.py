"""合作「同時に書く」の土台(collab_ot): ずらし方と小節の住所。"""
import random
import unittest

from neotja import collab_ot as O


def _rand_op(rng, text):
    pos = rng.randint(0, len(text))
    rm = rng.randint(0, min(4, len(text) - pos))
    ins = "".join(rng.choice("12,0\n#") for _ in range(rng.randint(0, 3)))
    return O.from_edit(len(text), pos, rm, ins)


class TransformTest(unittest.TestCase):
    def test_two_way_convergence(self):
        rng = random.Random(1)
        for _ in range(3000):
            t = "".join(rng.choice("abc,\n") for _ in range(rng.randint(0, 12)))
            a, b = _rand_op(rng, t), _rand_op(rng, t)
            a2, b2 = O.transform(a, b)
            x = O.apply(O.apply(t, b), a2)
            y = O.apply(O.apply(t, a), b2)
            self.assertEqual(x, y, (t, a, b))
            # 画面用の分解でも同じ本文になる
            z = t
            for pos, rm, ins in O.to_edits(a):
                z = z[:pos] + ins + z[pos + rm:]
            self.assertEqual(z, O.apply(t, a))

    def test_room_converges_with_random_timing(self):
        """ホスト1人+ゲスト3人が好き勝手に書き、届く順もばらばら。"""
        for seed in range(150):
            rng = random.Random(seed)
            start = "#START\n1000,\n2000,\n#END"
            srv = O.Server(start)
            clients = [O.Client(start, 0) for _ in range(3)]
            up = [[] for _ in clients]      # ゲスト → ホスト(順番は守る)
            down = [[] for _ in clients]    # ホスト → ゲスト
            for _step in range(60):
                k = rng.randrange(6)
                i = rng.randrange(len(clients))
                c = clients[i]
                if k == 0:                  # ホストが書く
                    op = _rand_op(rng, srv.text)
                    srv.text = O.apply(srv.text, op)
                    rev = srv.local([op], "host")
                    for q in down:
                        q.append(("op", [op], rev))
                elif k == 1:                # ゲストが書く
                    out = c.local(_rand_op(rng, c.text))
                    if out:
                        up[i].append(out)
                elif k == 2 and up[i]:      # ホストが受ける
                    ops, base = up[i].pop(0)
                    ops2, rev = srv.receive(ops, base, i)
                    for j, q in enumerate(down):
                        q.append(("ack", None, rev) if j == i else ("op", ops2, rev))
                elif k >= 3 and down[i]:    # ゲストが受ける
                    kind, ops, rev = down[i].pop(0)
                    if kind == "ack":
                        out = c.ack(rev)
                        if out:
                            up[i].append(out)
                    else:
                        c.remote(ops, rev)
            # 全部流しきる
            while any(up) or any(down):
                for i, c in enumerate(clients):
                    while up[i]:
                        ops, base = up[i].pop(0)
                        ops2, rev = srv.receive(ops, base, i)
                        for j, q in enumerate(down):
                            q.append(("ack", None, rev) if j == i else ("op", ops2, rev))
                    while down[i]:
                        kind, ops, rev = down[i].pop(0)
                        if kind == "ack":
                            out = c.ack(rev)
                            if out:
                                up[i].append(out)
                        else:
                            c.remote(ops, rev)
            for c in clients:
                self.assertEqual(c.text, srv.text, seed)


class MeasureIndexTest(unittest.TestCase):
    def test_lines_to_measures(self):
        text = "\n".join([
            "COURSE:Oni", "#START", "1000,", "10", "00,", "#GOGOSTART", "2,",
            "#BRANCHSTART p,1,2", "#N", "1,", "#E", "2,", "#M", "3,",
            "#BRANCHEND", "4,", "#END", "COURSE:Hard", "#START", "1,", "#END"])
        idx = O.measure_index(text)
        self.assertEqual(idx[2], ("Oni", 1))
        self.assertEqual(idx[3], ("Oni", 2))
        self.assertEqual(idx[4], ("Oni", 2))      # 小節の途中の行
        self.assertEqual(idx[6], ("Oni", 3))
        self.assertEqual([idx[9], idx[11], idx[13]], [("Oni", 4)] * 3)
        self.assertEqual(idx[15], ("Oni", 5))
        self.assertEqual(idx[19], ("Hard", 1))
        self.assertIsNone(idx[0])

    def test_measures_touched(self):
        text = "COURSE:Oni\n#START\n1000,\n2000,\n#END"
        pos = text.index("2000")

        self.assertEqual(O.measures_touched(text, pos, 1), {("Oni", 2)})



class UndoHistoryTest(unittest.TestCase):
    def test_undo_only_mine_keeps_others(self):
        t = "AAAA"
        h = O.UndoHistory()
        # 自分: 頭に "x"
        op = O.from_edit(len(t), 0, 0, "x")
        h.record(op, t, now=0.0)
        t = O.apply(t, op)                      # xAAAA
        # 他人: 末尾に "yy"
        r = O.from_edit(len(t), len(t), 0, "yy")
        h.remote(r)
        t = O.apply(t, r)                       # xAAAAyy
        g = h.begin("undo")
        for o in g:
            before = t
            t = O.apply(t, o)
            h.record(o, before, now=1.0)
        h.end()
        self.assertEqual(t, "AAAAyy")           # 他人の yy は残る
        g = h.begin("redo")
        for o in g:
            before = t
            t = O.apply(t, o)
            h.record(o, before, now=2.0)
        h.end()
        self.assertEqual(t, "xAAAAyy")

    def test_quick_typing_is_one_step(self):
        t = ""
        h = O.UndoHistory()
        for i, ch in enumerate("1000,"):
            op = O.from_edit(len(t), len(t), 0, ch)
            h.record(op, t, now=i * 0.2)
            t = O.apply(t, op)
        self.assertEqual(len(h.undo), 1)
        for o in h.begin("undo"):
            t = O.apply(t, o)
        self.assertEqual(t, "")

    def test_random_undo_never_breaks(self):
        rng = random.Random(5)
        for _ in range(300):
            t = "".join(rng.choice("ab,\n") for _ in range(8))
            h = O.UndoHistory()
            for k in range(8):
                op = _rand_op(rng, t)
                if rng.random() < 0.5:
                    h.record(op, t, now=k * 2.0)
                else:
                    h.remote(op)
                t = O.apply(t, op)
            while True:
                g = h.begin("undo")
                if g is None:
                    break
                for o in g:
                    before = t
                    t = O.apply(t, o)       # 長さが合わなければ ValueError で落ちる
                    h.record(o, before)
                h.end()


class UndoMeasureTest(unittest.TestCase):
    """戻しても小節の字数が変わらないこと(2026-12-27)。"""

    def _edit(self, h, t, pos, rm, ins, mine=True, now=0.0):
        op = O.from_edit(len(t), pos, rm, ins)
        h.record(op, t, now) if mine else h.remote(op)
        return O.apply(t, op)

    def _step(self, h, t, mode="undo"):
        g = h.begin(mode, t)
        if g is None:
            return t
        for op in g:
            before, t = t, O.apply(t, op)
            h.record(op, before)
        h.end()
        return t

    def test_put_and_erase(self):
        h, t = O.UndoHistory(), "0000,"
        t = self._edit(h, t, 0, 1, "1", now=0)
        t = self._edit(h, t, 0, 1, "0", now=5)
        seen = [t]
        for mode in ("undo", "undo", "redo", "redo"):
            t = self._step(h, t, mode)
            seen.append(t)
        self.assertEqual(seen, ["0000,", "1000,", "0000,", "1000,", "0000,"])

    def test_measure_added_before(self):
        h, t = O.UndoHistory(), "0000,\n"
        t = self._edit(h, t, 0, 1, "1")
        t = self._edit(h, t, 0, 0, "0,\n", mine=False)
        self.assertEqual(self._step(h, t), "0,\n0000,\n")

    def test_overwritten_by_other(self):
        h, t = O.UndoHistory(), "0000,"
        t = self._edit(h, t, 2, 1, "2", now=0)
        t = self._edit(h, t, 0, 1, "1", now=5)
        t = self._edit(h, t, 0, 1, "3", mine=False)
        self.assertEqual(self._step(h, t), "3020,")
        self.assertTrue(h.lost)
        self.assertEqual(self._step(h, t), "3000,")     # その前のは戻せる

    def test_random_measures(self):
        """音符の置き換えと、ほかの人の小節の足し引き。全部戻すと元の字。"""
        rng = random.Random(7)
        for _ in range(1500):
            h, ms = O.UndoHistory(), [[i, "0000"] for i in range(5)]
            first, n, now = {i: "0000" for i in range(5)}, 100, 0.0
            t = "".join(m[1] + ",\n" for m in ms)
            for _k in range(10):
                now += rng.choice((0.2, 5.0))
                k = rng.randrange(len(ms))
                if rng.random() < 0.6:
                    x = rng.randrange(len(ms[k][1]))
                    pos = sum(len(m[1]) + 2 for m in ms[:k]) + x
                    ch = rng.choice("01234")
                    t = self._edit(h, t, pos, 1, ch, now=now)
                    ms[k][1] = ms[k][1][:x] + ch + ms[k][1][x + 1:]
                else:
                    pos = sum(len(m[1]) + 2 for m in ms[:k])
                    t = self._edit(h, t, pos, 0, "0,\n", mine=False)
                    ms.insert(k, [n, "0"])
                    first[n] = "0"
                    n += 1
            top = t
            steps = 0
            while h.undo:
                t = self._step(h, t)
                self.assertFalse(h.lost)
                steps += 1
            self.assertEqual(t, "".join(first[m[0]] + ",\n" for m in ms))
            for _k in range(steps):
                t = self._step(h, t, "redo")
            self.assertEqual(t, top)


class PermissionTest(unittest.TestCase):
    """許可の無い人が書けるもの(音符・HS・ゴーゴー・小節線の表示・風船)。"""
    BASE = "TITLE:a\nBPM:120\nBALLOON:5\nCOURSE:Oni\n#START\n1000,\n2000,\n#LYRIC あ\n0,\n#END\n"

    def _need(self, a, b):
        t = self.BASE.replace(a, b, 1)
        self.assertNotEqual(t, self.BASE)
        return O.needs_permission(self.BASE, t)

    def test_free(self):
        for a, b in (("1000", "1020"), ("1000", "10002000"),
                     ("1000,", "#SCROLL 2\n1000,"), ("1000,", "10\n#SCROLL 0.5\n00,"),
                     ("1000,", "#GOGOSTART\n1000,\n#GOGOEND"),
                     ("1000,", "#BARLINEOFF\n1000,\n#BARLINEON"),
                     ("BALLOON:5", "BALLOON:5,12"), ("BALLOON:5\n", "")):
            self.assertFalse(self._need(a, b), (a, b))

    def test_needs(self):
        for a, b in (("1000,", ""), ("1000,", "1000,\n0,"), ("1000,", "1000"),
                     ("1000,", "#BPMCHANGE 200\n1000,"), ("1000,", "#MEASURE 3/4\n1000,"),
                     ("BPM:120", "BPM:130"), ("TITLE:a", "TITLE:b"),
                     ("#LYRIC あ", "#LYRIC い"), ("#LYRIC あ\n", ""),
                     ("1000,", "1000, // x"), ("#END", "#END\nCOURSE:Edit")):
            self.assertTrue(self._need(a, b), (a, b))



if __name__ == "__main__":
    unittest.main()
