"""ストロボの中へ、普通の小節と同じように音符を置く・消す・動かす。

ストロボは 1ms ほどの小節の並びなので、1文字だけ書き換えると音符の所で
刻みが乱れる。音符の並びだけを直してから、同じ値でストロボを組み直す。

相手にするのは開始と終了の印があるものだけ。印の無い細かい小節は手で
作り込んだものかもしれないので、今までどおり1文字ずつ書き換える。
Qt に依存しない純ロジック。
"""
import bisect
from fractions import Fraction

from neotja import note_edit
from neotja.strobe_convert import BEGIN, FINISH, StrobeError, edit_range


def marked_runs(text, spans):
    """印のあるストロボの [(最初の小節, 最後の小節)]。"""
    out = []
    if BEGIN not in text or not spans:
        return out
    heads = [s[0] for s in spans]
    pos = text.find(BEGIN, spans[0][0])
    while 0 <= pos < spans[-1][1]:
        nxt = text.find(BEGIN, pos + 1)
        end = text.find(FINISH, pos)
        if end >= 0 and (nxt < 0 or end < nxt):
            lo = bisect.bisect_right(heads, pos) - 1
            # 終わりの印は、次の小節の頭に書いてある。
            hi = (bisect.bisect_right(heads, end) - 2 if end < spans[-1][1]
                  else len(spans) - 1)
            if hi > lo:
                out.append((lo, hi))
        pos = nxt
    return out


def _between(notes, p, base):
    """位置 p に新しく置く音符の SCROLL。前後の音符の値から決める。"""
    prev = next((n for n in reversed(notes) if n[0] < p), None)
    nxt = next((n for n in notes if n[0] > p), None)
    if prev is None or nxt is None:
        return (prev or nxt or (None, None, base))[2]
    try:
        a, b = float(prev[2]), float(nxt[2])
    except ValueError:
        return prev[2]
    if a == b:
        return prev[2]
    v = a + (b - a) * float((p - prev[0]) / (nxt[0] - prev[0]))
    return ("%.3f" % v).rstrip("0").rstrip(".") or "0"


def _rebuild(text, spans, run, cuts, puts):
    """1つのストロボの音符を直して組み直す。

    cuts は消す位置、puts は (位置, 文字, SCROLL か None, 同じ色なら消すか)。
    位置は小節番号 + 小節の中の割合。
    """
    lo, hi = run
    rng = edit_range(text, spans, (lo, hi), lo)
    fit = rng.guess()
    if fit is None:
        raise StrobeError("このストロボの SCROLL を読み取れません。")
    notes = rng.notes()
    near = rng.unit / 2

    def find(p):
        return next((n for n in notes if abs(n[0] - p) < near), None)
    for p in cuts:
        n = find(rng.where(p - lo))
        if n is not None:
            notes.remove(n)
    for p, char, scroll, toggle in puts:
        p = rng.where(p - lo)
        old = find(p)
        if old is not None:
            notes.remove(old)
            if char == "0" or (toggle and (int(old[1]) - int(char)) % 2 == 0):
                continue
            p, scroll = old[0], old[2]
        elif char == "0":
            continue
        notes.append((p, char, scroll if scroll is not None
                      else _between(notes, p, rng.base_scroll())))
        notes.sort()
    rng.set_notes(notes)
    new = rng.build(*fit, None)[0]
    return text[:rng.start] + new + text[rng.end:]


def edit(text, course_range, sets=(), moves=()):
    """音符を置く・動かす。戻りは note_edit.run_op と同じ形。

    sets は [(位置, 文字, 同じ色なら消すか)]。文字 "0" は消す。
    moves は [(元の位置, 行き先か None)]。行き先が無ければ消す。
    ストロボの外の音符が混ざっていてもよい(出し入れできる)。
    """
    body = note_edit.course_body_span(text, course_range)
    if body is None:
        return None
    spans = note_edit.measure_spans(text, body)
    runs = marked_runs(text, spans)

    def run_of(p):
        return next((r for r in runs if r[0] <= p < r[1] + 1), None)
    known = {}
    if moves:
        items = {}
        for it in note_edit.chart_items(text, body):
            items[it["k0"][0] + it["k0"][1]] = it
        keys = sorted(items)
        for src, _dst in moves:
            i = bisect.bisect_left(keys, src)
            got = min(keys[max(0, i - 1):i + 1], key=lambda k: abs(k - src),
                      default=None)
            if got is None or abs(got - src) > Fraction(1, 200):
                raise StrobeError("動かす音符が見つかりません。")
            if items[got]["char"] not in "1234":
                raise StrobeError("連打や風船は、ストロボの音符と一緒に動かせません。")
            known[src] = (got, items[got]["char"])
    work = {r: ([], []) for r in runs}
    writes = []

    def plain(p, char):
        f = p - int(p)
        writes.append((int(p), f.numerator, f.denominator, char))
    scrolls = {}
    for r in {run_of(s) for s, d in moves if d is not None} - {None}:
        rng = edit_range(text, spans, r, r[0])
        for src, _dst in moves:
            if run_of(src) == r:
                q = rng.where(src - r[0])
                scrolls[src] = next((n[2] for n in rng.notes()
                                     if abs(n[0] - q) < rng.unit / 2), None)
    for src, _dst in moves:
        r = run_of(src)
        if r is None:
            plain(known[src][0], "0")
        else:
            work[r][0].append(src)
    for src, dst in moves:
        if dst is None:
            continue
        r = run_of(dst)
        if r is None:
            plain(dst, known[src][1])
        else:
            # 同じストロボの中なら、その音符の速さのまま動かす。
            work[r][1].append((dst, known[src][1],
                               scrolls.get(src) if run_of(src) == r else None, False))
    for p, char, toggle in sets:
        r = run_of(p)
        if r is None:
            plain(p, char)
        else:
            work[r][1].append((p, char, None, toggle))
    new = note_edit._apply_writes(text, body, writes)
    # 後ろから直せば、前の小節の番号は変わらない。
    for r in reversed(runs):
        cuts, puts = work[r]
        if cuts or puts:
            rng = note_edit._shift_range(course_range, text, new)
            spans = note_edit.measure_spans(
                new, note_edit.course_body_span(new, rng))
            new = _rebuild(new, spans, r, cuts, puts)
    sound = next((c for _p, c, _t in sets if c != "0"), None)
    return note_edit._result(text, new, sound=sound, reparse=True)
