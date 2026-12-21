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


if __name__ == "__main__":
    unittest.main()
