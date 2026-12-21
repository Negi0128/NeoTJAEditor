"""作譜の1音の速い道(edit_fast)が、全体を解析し直した結果と同じになるか。"""
import random
import unittest
from fractions import Fraction

from neotja import edit_fast, note_edit
from neotja.note_timing import NoteTiming
from neotja.tja_analyzer import TJACourseAnalyzer

AN = TJACourseAnalyzer({"roll_speed": 45})


def _chart(rnd, measures=40):
    """命令・連打・風船・BPM 変化の混じった譜面をでたらめに作る。"""
    body = []
    for m in range(measures):
        r = rnd.random()
        if r < 0.08:
            body.append("#BPMCHANGE %d" % rnd.choice((120, 150, 180, 222)))
        elif r < 0.14:
            body.append("#SCROLL %s" % rnd.choice(("0.5", "1", "1.5", "2")))
        elif r < 0.18:
            body.append(rnd.choice(("#GOGOSTART", "#GOGOEND", "#BARLINEOFF", "#BARLINEON")))
        elif r < 0.21:
            body.append("#MEASURE %s" % rnd.choice(("3/4", "4/4", "7/8")))
        n = rnd.choice((4, 8, 12, 16, 24, 32, 48))
        digits = [rnd.choice("0001122234") for _ in range(n)]
        if rnd.random() < 0.12 and n >= 8:          # 連打・風船
            a = rnd.randrange(0, n - 4)
            digits[a] = rnd.choice("567")
            for k in range(a + 1, a + 3):
                digits[k] = "0"
            digits[a + 3] = "8"
        if rnd.random() < 0.1 and n >= 8:            # 小節の途中の命令
            k = n // 2
            body.append("".join(digits[:k]))
            body.append("#BPMCHANGE %d" % rnd.choice((100, 160, 200))
                        if rnd.random() < .5 else "#SCROLL %s" % rnd.choice(("0.75", "3")))
            body.append("".join(digits[k:]) + ",")
        elif rnd.random() < 0.08:                    # 分岐(3系統とも1小節)
            cond = rnd.choice(("p,50,80", "r,2,6", "r,0,1", "s,100,200"))
            body.append("#BRANCHSTART " + cond)
            for lv in rnd.sample("NEM", rnd.choice((2, 3))):
                body.append("#" + lv)
                body.append("".join(rnd.choice("0001122234") for _ in range(n)) + ",")
            body.append("#BRANCHEND")
        else:
            body.append("".join(digits) + ",")
    balloons = ",".join(str(rnd.randint(3, 20)) for _ in range(measures))
    return ("TITLE:t\nBPM:%d\nOFFSET:0\nBALLOON:%s\nCOURSE:Oni\nLEVEL:9\n\n#START\n%s\n#END\n"
            % (rnd.choice((120, 150, 190)), balloons, "\n".join(body)))


def _one(test, text, rnd):
    rng = AN.course_line_range(text, "Oni")
    preview = AN.build_preview_timeline(text, None, "Oni")
    path = preview["branch_path"]
    with note_edit.editing_branch(note_edit.BRANCH_AUTO, path):
        return _one_in_branch(test, text, rnd, rng, preview, path)


def _one_in_branch(test, text, rnd, rng, preview, path):
    from neotja.note_timing import timing_for
    body = note_edit.course_body_span(text, rng)
    spans = note_edit.measure_spans(text, body)
    timing = timing_for(AN, text, "Oni", note_edit.BRANCH_AUTO, path)
    m = rnd.randrange(len(spans))
    grid = rnd.choice((4, 8, 16, 12, 24, 32, 40, 48))
    slot = rnd.randrange(grid)
    if rnd.random() < 0.5:                      # F/D/J/K(同じ色なら消える)
        res = note_edit.run_op(text, rng, {"kind": "key", "a": (m, slot),
                                           "grid": grid, "char": rnd.choice("1234")})
    else:                                       # 数字キー
        res = note_edit.op_place(text, rng, m, slot, grid, rnd.choice("012341234"))
    if res is None or res.get("reparse") or len(res.get("visual") or []) != 1:
        return None
    m, slot, grid, char = res["visual"][0]
    after = res["text"]
    rng2 = (rng[0], rng[1] + after.count("\n") - text.count("\n"))
    final = note_edit.ensure_trailing_measure(after, rng2) or after
    got = edit_fast.after_place(preview, timing, text, after, final, m, slot, grid, char)
    if got is None:
        return False
    want = AN.build_preview_timeline(final, None, "Oni")
    test.assertTrue(edit_fast.same_preview(got, want),
                    _why(got, want) + "\n" + repr((m, slot, grid, char)))
    return True


def _why(a, b):
    for k in a:
        if a[k] != b.get(k):
            if isinstance(a[k], list) and isinstance(b.get(k), list):
                for i, (p, q) in enumerate(zip(a[k], b[k])):
                    if not edit_fast._same(p, q):
                        return "%s[%d] %r != %r" % (k, i, p, q)
                if len(a[k]) != len(b[k]):
                    return "%s len %d != %d (末尾 %r / %r)" % (
                        k, len(a[k]), len(b[k]), a[k][-2:], b[k][-2:])
                continue
            return "%s: %r != %r" % (k, str(a[k])[:300], str(b.get(k))[:300])
    return "?"


class EditFastTest(unittest.TestCase):
    def test_random_single_edits_match_full_rebuild(self):
        rnd = random.Random(4799)
        fast = fell = 0
        for _ in range(60):
            text = _chart(rnd)
            for _k in range(30):
                r = _one(self, text, rnd)
                if r:
                    fast += 1
                elif r is False:
                    fell += 1
        # ほとんどの1音は速い道で直せること(全部が全体の組み直しに落ちて
        # いたら、速くした意味が無い)。
        self.assertGreater(fast, 1000)
        self.assertLess(fell, fast // 4)

    def test_dense_run_relabels_neighbours(self):
        # 16分のドンの連なりの真ん中を消すと、前後の「ドドン」が組み変わる。
        text = ("TITLE:t\nBPM:200\nOFFSET:0\nCOURSE:Oni\nLEVEL:9\n\n#START\n"
                + "1111111111111111,\n" * 4 + "#END\n")
        rnd = random.Random(1)
        rng = AN.course_line_range(text, "Oni")
        body = note_edit.course_body_span(text, rng)
        timing = NoteTiming(text, body, note_edit.measure_spans(text, body))
        pre = AN.build_preview_timeline(text, None, "Oni")
        for slot in range(16):
            for char in "0234":
                res = note_edit.op_place(text, rng, 1, slot, 16, char)
                got = edit_fast.after_place(pre, timing, text, res["text"],
                                            res["text"], 1, slot, 16, char)
                want = AN.build_preview_timeline(res["text"], None, "Oni")
                self.assertTrue(edit_fast.same_preview(got, want), _why(got, want))

    def test_branch_path_kept(self):
        # 分岐のある譜面でも、流している系統の中の1音を直せる。
        text = ("TITLE:t\nBPM:200\nOFFSET:0\nCOURSE:Oni\nLEVEL:9\n\n#START\n1111,\n"
                "#BRANCHSTART p,50,80\n#N\n1111,\n#E\n2222,\n#M\n1212,\n#BRANCHEND\n1000,\n#END\n")
        pre = AN.build_preview_timeline(text, None, "Oni")
        self.assertTrue(pre["has_branches"])
        got = edit_fast.patch_place(pre, 1.5, "0", 200, 1)
        self.assertEqual(len(got["notes"]), len(pre["notes"]) - 1)


if __name__ == "__main__":
    unittest.main()


def _old_op_key(text, course_range, m, slot, grid, char):
    """速くする前の op_key(全部の項目を作って探す)。"""
    body = note_edit.course_body_span(text, course_range)
    if body is None or char not in note_edit._SMALL:
        return None
    k = note_edit._key(m, slot, grid)
    existing = None
    for it in note_edit.chart_items(text, body):
        if note_edit._is_long(it) and it["k0"] < k <= it["k1"]:
            return None
        if it["k0"] == k:
            existing = it
    return ("found", existing and (existing["char"], existing["head"]))


class ProbeKeyTest(unittest.TestCase):
    def test_probe_matches_full_scan(self):
        rnd = random.Random(2112)
        n = 0
        for _ in range(80):
            text = _chart(rnd, 25)
            # 閉じていない頭・はぐれた 8 も混ぜる。
            if rnd.random() < 0.3:
                text = text.replace("0008", "0000", 1)
            if rnd.random() < 0.3:
                text = text.replace("1000", "8000", 1)
            rng = AN.course_line_range(text, "Oni")
            body = note_edit.course_body_span(text, rng)
            nm = len(note_edit.measure_spans(text, body))
            for _k in range(40):
                m = rnd.randrange(nm + 2)
                grid = rnd.choice((4, 8, 16, 12, 24, 48))
                slot = rnd.randrange(grid)
                want = _old_op_key(text, rng, m, slot, grid, "1")
                it, inside = note_edit._probe_key(text, body, note_edit._key(m, slot, grid))
                got = None if inside else ("found", it and (it["char"], it["head"]))
                self.assertEqual(got, want, (m, slot, grid))
                n += 1
        self.assertGreater(n, 3000)
