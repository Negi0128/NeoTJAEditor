"""ギミック画面(スクロールの線)の計算。画面には触らない。

**本文の #SCROLL がそのまま正。** 線の形を覚えておくための印は譜面へ書かない。
音符ごとに値が変わっていく並びは、下のカーブのどれかにちょうど乗っていれば
「点とカーブ」へ読み戻す(detect)。だからハイスピ変換で作った並びも、あとから
点をつかんで直せる。
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, replace
from fractions import Fraction

#: 点から次の点までの変わり方。
S, LINEAR, IN, OUT, STEP = "s", "linear", "in", "out", "step"
CURVE_NAMES = ((S, "S字"), (LINEAR, "直線"), (IN, "加速"), (OUT, "減速"),
               (STEP, "段"))

#: 値の範囲。
VALUE_MIN, VALUE_MAX = -20.0, 20.0
#: 途中の値の小数の桁。
DECIMALS = 3
#: 読み戻すときに許す差(書いた桁の丸めと、時刻の丸めのぶん)。
FIT_EPS = 0.0016
#: 読み戻しで1つの点から先を見る数と、全体で試す回数の上限。
#: 命令が何千も並ぶ譜面(ストロボ)で止まらないように。
_LOOKAHEAD = 200
_BUDGET = 40000


def ease(curve, u):
    if curve == LINEAR:
        return u
    if curve == IN:
        return u * u
    if curve == OUT:
        return 1.0 - (1.0 - u) ** 2
    if curve == S:
        return 2.0 * u * u if u < 0.5 else 1.0 - (2.0 - 2.0 * u) ** 2 / 2.0
    return 0.0


@dataclass(frozen=True)
class Key:
    """線の上の点。t は譜面時刻、curve は**次の点まで**の変わり方。"""
    t: float
    v: float
    curve: str = STEP
    pos: Fraction = None
    #: 本文に命令が無い(曲の頭の既定値 1)。
    virtual: bool = False


def value_at(keys, t, times=None):
    """時刻 t の値。"""
    if not keys:
        return 1.0
    times = times if times is not None else [k.t for k in keys]
    i = bisect.bisect_right(times, t + 1e-9) - 1
    if i < 0:
        return keys[0].v
    a = keys[i]
    if i + 1 >= len(keys) or a.curve == STEP:
        return a.v
    b = keys[i + 1]
    if b.t <= a.t:
        return a.v
    return a.v + (b.v - a.v) * ease(a.curve, (t - a.t) / (b.t - a.t))


def _covers(note_times, times, i, j):
    """点 i と j のあいだの音符すべてに命令が付いているか。付いていない音符が
    あれば、なめらかな変化ではなく手で置いた段とみなす。"""
    lo = bisect.bisect_right(note_times, times[i] + 1e-6)
    hi = bisect.bisect_left(note_times, times[j] - 1e-6)
    k = i + 1
    for n in range(lo, hi):
        t = note_times[n]
        while k < j and times[k] < t - 1e-6:
            k += 1
        if k >= j or abs(times[k] - t) > 1e-6:
            return False
    return True


def detect(points, note_times=()):
    """[(時刻, 値)] を点へ読み戻す。[(points の番号, カーブ)] を返す。"""
    n = len(points)
    times = [p[0] for p in points]
    vals = [p[1] for p in points]
    out = []
    left = _BUDGET
    i = 0
    while i < n:
        curve, nxt = STEP, i + 1
        if i + 3 < n and vals[i + 1] != vals[i] and left > 0:
            # 上がり続けている(下がり続けている)所までが1本の候補。
            up = vals[i + 1] > vals[i]
            end = i + 1
            while (end + 1 < n and end + 1 - i <= _LOOKAHEAD
                   and vals[end + 1] != vals[end]
                   and (vals[end + 1] > vals[end]) == up):
                end += 1
            j = end
            while j >= i + 3 and left > 0:
                got = _fit(times, vals, i, j)
                left -= got[1]
                if got[0] is not None and _covers(note_times, times, i, j):
                    curve, nxt = got[0], j
                    break
                j -= 1
        out.append((i, curve))
        i = nxt
    return out


def _fit(times, vals, i, j):
    """i〜j がどのカーブに乗っているか。(カーブか None, 試した回数)。"""
    dt, dv = times[j] - times[i], vals[j] - vals[i]
    if dt <= 0:
        return None, 1
    tried = 0
    mid = (i + j) // 2
    for curve in (LINEAR, S, IN, OUT):
        # 真ん中を先に見る(ほとんどはここで外れる)。
        for k in (mid, *range(i + 1, j)):
            tried += 1
            want = vals[i] + dv * ease(curve, (times[k] - times[i]) / dt)
            if abs(want - vals[k]) > FIT_EPS:
                break
        else:
            return curve, tried
    return None, tried


def fmt(v, digits=DECIMALS):
    """命令に書く字。"""
    s = ("%.*f" % (digits, v)).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def segment(a, b, anchors):
    """点 a から b までの途中に置く命令 [(位置, 字)]。anchors は
    [(時刻, 位置)](音符と小節の頭)。"""
    if a.curve == STEP or b.t <= a.t:
        return []
    out = []
    for t, pos in anchors:
        if a.t + 1e-6 < t < b.t - 1e-6:
            u = (t - a.t) / (b.t - a.t)
            out.append((pos, fmt(a.v + (b.v - a.v) * ease(a.curve, u))))
    return out


def clamp(v):
    return max(VALUE_MIN, min(VALUE_MAX, v))


def ticks(a, b, count=4):
    """a〜b の切りのいい目盛り。"""
    w = (b - a) / float(count)
    if w <= 0:
        return []
    m = 10.0 ** math.floor(math.log10(w))
    step = next(k * m for k in (1, 2, 5, 10) if k * m >= w - 1e-12)
    n0 = math.ceil(a / step - 1e-9)
    out = []
    while n0 * step <= b + 1e-9:
        out.append(round(n0 * step, 6) + 0.0)
        n0 += 1
    return out


__all__ = ["Key", "S", "LINEAR", "IN", "OUT", "STEP", "CURVE_NAMES", "ease",
           "value_at", "detect", "segment", "fmt", "clamp", "ticks", "replace"]
