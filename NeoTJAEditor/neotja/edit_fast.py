"""作譜で1音だけ変えたとき、譜面を解析し直さずに再生用のデータを直す。

音符を1つ置く・消す・ドンとカッを入れ替えるだけなら、変わるのは
「その音符」と「前後の打音表記(ド/コ/ドン…)」だけ。譜面全体を組み直すと
密な譜面で 100ms を超え、置いてすぐ Space を押すと待たされていた。

直せる自信のない場面(連打や風船の中や上・重なった音符)は None を
返し、呼ぶ側は今までどおり全体を組み直す。全体の解析はあとで必ず走るので、
ここで作ったものはそれまでのつなぎ(結果は全体の解析と同じになるよう
試験で比べている)。
"""
import re
from bisect import bisect_left, bisect_right

from . import se_text

#: 同じ時刻とみなす幅(秒)。こちらは分数、解析は Decimal で時刻を出すので
#: 末尾の桁が揃わないことがある。
EPS = 1e-7

#: 打音表記を出し直す範囲(秒)。連続の「ドドン」は最大 0.5 秒まで遡る。
_SPAN = 0.6


def value_at(changes, t, default):
    """変化点の並び [(時刻, 値, ...)] から、時刻 t で効いている値。

    同じ時刻に置いた命令は、その時刻の音符に効く(本文では命令の行が
    音符より先に書かれる)。"""
    i = bisect_right([c[0] for c in changes], t + EPS) - 1
    return changes[i][1] if i >= 0 else default


def _in_long(preview, t):
    for key in ("rolls", "balloons", "kusudamas"):
        for s in preview.get(key) or ():
            if s[0] - EPS <= t <= s[1] + EPS:
                return True
    return False


def _heads(preview, lo, hi):
    """lo〜hi 秒にある連打・風船・くす玉の頭(打音表記の間隔の計算に入る)。

    並べる順は se_text.compute_se_labels と同じ(連打 → 風船 → くす玉)。"""
    out = []
    for r in preview.get("rolls") or ():
        if lo <= r[0] <= hi:
            kind = se_text.KIND_DRUMROLL_BIG if r[2] == "6" else se_text.KIND_DRUMROLL
            out.append((float(r[0]), kind, float(r[3]), float(r[4])))
    for b in preview.get("balloons") or ():
        if lo <= b[0] <= hi:
            out.append((float(b[0]), se_text.KIND_BALLOON, float(b[2]), float(b[3])))
    for k in preview.get("kusudamas") or ():
        if lo <= k[0] <= hi:
            out.append((float(k[0]), se_text.KIND_BALLOON_SPECIAL,
                        float(k[2]), float(k[3])))
    return out


def _labels_in(notes, times, preview, a, b):
    """notes[a:b] と同じ時間帯の長い音符の頭を並べ、打音表記を出す。

    戻りは notes[a:b] の並びの表記。"""
    lo, hi = times[a], times[b - 1]
    seq = [(n[0], se_text.CHAR_KIND.get(n[1]), n[2], n[3], k)
           for k, n in enumerate(notes[a:b], start=a)]
    seq += [h + (None,) for h in _heads(preview, lo, hi)]
    seq.sort(key=lambda e: e[0])            # 安定ソート: 同時刻は音符が先
    types = se_text.compute_se_types([e[:4] for e in seq])
    out = {}
    for ty, e in zip(types, seq):
        if e[4] is not None:
            out[e[4]] = se_text.SE_LABELS.get(ty) if ty else None
    return [out[k] for k in range(a, b)]


def _relabel(notes, preview, t):
    """t のまわりの打音表記を出し直す(notes をその場で書き換える)。

    前後に余白を付けて計算する。余白の外寄りは「途中から計算を始めた」ぶん
    表記がずれるので捨て、内寄り(確かめる帯)の表記が前と同じになったら、
    真ん中は前後の影響を受け切っているとみなす。合わなければ余白を広げ、
    最後は全部を計算する。譜面の頭・終わりまで届いた側は途中から始めて
    いないので、確かめずにそのまま書く。"""
    if not notes:
        return
    times = [n[0] for n in notes]
    n = len(notes)
    i0 = max(0, bisect_left(times, t - _SPAN) - 4)
    i1 = min(n, bisect_right(times, t + _SPAN) + 4)
    for pad in (8, 32, 128):
        a = max(0, bisect_left(times, times[i0] - _SPAN * 3) - pad)
        b = min(n, bisect_right(times, times[i1 - 1] + _SPAN * 3) + pad)
        labels = _labels_in(notes, times, preview, a, b)
        if a == 0:
            lo, check_l = 0, range(0)
        else:
            # 頭から _SPAN 秒と4つぶんは捨てる(ずれていてよい)。
            ca = max(a + 4, bisect_left(times, times[a] + _SPAN))
            lo, check_l = i0, range(min(ca, i0), i0)
        if b == n:
            hi, check_r = n, range(0)
        else:
            cb = min(b - 4, bisect_right(times, times[b - 1] - _SPAN))
            hi, check_r = i1, range(i1, max(cb, i1))
        if (a > 0 and not len(check_l)) or (b < n and not len(check_r)):
            continue                      # 確かめる帯が取れない(余白が狭い)
        if all(labels[k - a] == notes[k][4]
               for k in list(check_l) + list(check_r)):
            for k in range(lo, hi):
                o = notes[k]
                notes[k] = (o[0], o[1], o[2], o[3], labels[k - a])
            return
    labels = se_text.compute_note_se_labels(
        [x[:4] for x in notes], preview.get("rolls") or (),
        preview.get("balloons") or (), preview.get("kusudamas") or ())
    for k, lb in enumerate(labels):
        o = notes[k]
        notes[k] = (o[0], o[1], o[2], o[3], lb)


def patch_place(preview, t, char, bpm, scroll):
    """時刻 t の音符を char(0〜4。0 は消す)にした再生用データを返す。

    直せない場面は None(呼ぶ側が全体を組み直す)。preview は書き換えない。"""
    # 分岐のある譜面も扱える。流す系統は連打の打数だけで決まり(tja_analyzer.
    # _pick_branch)、ここでは連打の上・中は触らないので、系統は変わらない。
    if not preview or char not in "01234":
        return None
    if _in_long(preview, t):
        return None
    notes = preview.get("notes") or []
    times = [n[0] for n in notes]
    i = bisect_left(times, t - EPS)
    hit = i < len(notes) and abs(notes[i][0] - t) <= EPS
    if hit and i + 1 < len(notes) and abs(notes[i + 1][0] - t) <= EPS:
        return None                          # 同じ時刻に2つ(分岐の名残など)
    new = list(notes)
    if char == "0":
        if not hit:
            return None
        del new[i]
    elif hit:
        o = new[i]
        if o[1] == char:
            return None
        new[i] = (o[0], char, o[2], o[3], None)
    else:
        new.insert(i, (float(t), char, float(bpm), float(scroll), None))
    _relabel(new, preview, t)
    out = dict(preview)
    out["notes"] = new
    return out


def add_tail_bar(preview, t, length, line):
    """末尾に空の小節を1つ足した再生用データ。時刻 t に始まる長さ length 秒の
    小節で、本文の line 行目。

    最後の小節より後ろに命令がある・閉じていない連打や分岐の区間が譜面の
    終わりまで伸びている、といった場面は None。閉じていないゴーゴーだけは
    よくある(書いている途中)ので、終わりを新しい小節の後ろへ延ばす。"""
    bars = preview.get("bar_times") or []
    if not bars or preview.get("open_spans"):
        return None
    last = bars[-1][0]
    for key in ("bpm_changes", "scroll_changes", "measure_changes",
                "region_marks", "lyrics"):
        for c in preview.get(key) or ():
            if c[0] > last + EPS:
                return None
    for key in ("rolls", "balloons", "kusudamas", "branch_regions"):
        for s in preview.get(key) or ():
            if abs(s[1] - t) <= EPS:
                return None
    out = dict(preview)
    out["gogo_regions"] = [(s, t + length) if abs(e - t) <= EPS else (s, e)
                           for s, e in preview.get("gogo_regions") or ()]
    b = bars[-1]
    out["bar_times"] = list(bars) + [(float(t), b[1], b[2], b[3])]
    out["bar_lines"] = list(preview.get("bar_lines") or []) + [int(line)]
    return out


def _same(x, y):
    if isinstance(x, float) and isinstance(y, float):
        return abs(x - y) <= 1e-6
    if isinstance(x, (list, tuple)) and isinstance(y, (list, tuple)):
        return len(x) == len(y) and all(_same(p, q) for p, q in zip(x, y))
    return x == y


def same_preview(a, b):
    """2つの再生用データが同じ譜面を表しているか(時刻の末尾の誤差は見ない)。

    全体の解析が届いたとき、速い道で作ったものと同じなら貼り直さない
    (再生中に 50ms 止まるのを避ける)。"""
    if a is None or b is None or a.keys() != b.keys():
        return False
    return all(a[k] == b[k] or _same(a[k], b[k]) for k in a)


def after_place(preview, timing, before, after, final, m, slot, grid, char):
    """作譜の「置く」操作1回ぶんを、前の再生用データに当てる。

    before … 操作の前の本文(preview と timing はこれから作ったもの)
    after  … 操作の後の本文
    final  … 末尾に空の小節を足した後の本文(足さなければ after と同じ)
    直せなければ None。"""
    from fractions import Fraction
    from .note_edit import text_diff_range
    bars = (preview or {}).get("bar_times") or []
    if timing is None or not bars or not 0 <= m < len(bars):
        return None
    try:
        t = float(timing.time_at(Fraction(m) + Fraction(slot, grid)))
    except (ValueError, ZeroDivisionError):
        return None
    # 作譜の位置計算(NoteTiming)と解析の小節の時刻が食い違っていたら
    # 使わない(分岐の外に書いた命令の効き方など、両者で数え方が違う所がある)。
    try:
        start = float(timing.time_at(Fraction(m)))
        end = float(timing.time_at(Fraction(m + 1)))
    except (ValueError, ZeroDivisionError):
        return None
    if abs(start - bars[m][0]) > 1e-6:
        return None
    if m + 1 < len(bars) and abs(end - bars[m + 1][0]) > 1e-6:
        return None
    if not start - EPS <= t < end - EPS:
        return None                      # DELAY の中など、時刻が小節に収まらない
    bpm = value_at(preview.get("bpm_changes") or [], t, bars[m][1])
    scroll = value_at(preview.get("scroll_changes") or [], t, bars[m][2])
    out = patch_place(preview, t, char, bpm, scroll)
    if out is None:
        return None
    # 小節を書き直すと行が増減することがある(細かく割ると折り返す)。
    # 後ろの小節の開始行をずらす。
    delta = after.count("\n") - before.count("\n")
    if delta:
        lines = list(out.get("bar_lines") or [])
        out["bar_lines"] = lines[:m + 1] + [x + delta for x in lines[m + 1:]]
    if final != after:
        p, _old_end, new_end = text_diff_range(after, final)
        seg = final[p:new_end]
        q = p + (len(seg) - len(seg.lstrip("\r\n")))
        if "#DELAY" in after[after.rfind("#START"):].split("\n#END")[0][-2000:].upper():
            return None
        # 新しい小節は最後の小節の後ろから。長さは最後の小節の拍子と BPM
        # (最後の小節の途中に命令があれば add_tail_bar が断る)。
        last = out["bar_times"][-1]
        meter = value_at([(c[0], c[1] / c[2]) for c in out.get("measure_changes") or []],
                         last[0], 1.0)
        bpm_end = value_at(out.get("bpm_changes") or [], last[0], last[1])
        if not bpm_end or bpm_end <= 0:
            return None
        length = 240.0 * float(meter) / float(bpm_end)
        out = add_tail_bar(out, last[0] + length, length,
                           final.count("\n", 0, q) + 1)
    return out


#: after_remote が見る行の形。1行で1小節、連打や風船の無いもの。
_PLAIN_BAR = re.compile(r"[ \t]*([0-4]+),[ \t]*(//.*)?")
#: 一度に当てる音符の上限。これより多いなら解析し直すほうが早い。
_REMOTE_MAX = 24


def _bar_changes(a, b):
    """1小節ぶんの並び a → b で変わった音符 [(スロット, 刻み, 文字)]。
    刻みが違っても、同じ拍の同じ音符は変わっていないものとして扱う。"""
    from math import gcd

    def notes(s):
        out = {}
        for i, ch in enumerate(s):
            if ch != "0":
                g = gcd(i, len(s))
                out[(i // g, len(s) // g)] = ch
        return out
    old, new = notes(a), notes(b)
    # 消すほうを先に。同じ所の置き換えは1回で済む。
    return [(i, n, new.get((i, n), "0"))
            for i, n in sorted(old.keys() | new.keys(),
                               key=lambda k: ((k in new), k[0] / k[1]))
            if old.get((i, n)) != new.get((i, n))]


def after_remote(preview, timing, before, after):
    """合作で届いた書き込みを、前の再生用データに当てる。

    行数が同じで、変わったのが「1行1小節の普通の音符」だけのときに限る。
    それ以外(命令・分岐・連打・行の増減)は None。"""
    if not preview or timing is None or preview.get("has_branches"):
        return None
    bars = preview.get("bar_lines") or []
    if not bars or len(bars) != len(preview.get("bar_times") or []):
        return None
    old, new = before.split("\n"), after.split("\n")
    if len(old) != len(new):
        return None
    todo = []
    for no, (a, b) in enumerate(zip(old, new), 1):
        if a == b:
            continue
        m = bisect_left(bars, no)
        if (m >= len(bars) or bars[m] != no
                or (m + 1 < len(bars) and bars[m + 1] <= no)):
            return None
        x, y = _PLAIN_BAR.fullmatch(a), _PLAIN_BAR.fullmatch(b)
        if x is None or y is None or x[2] != y[2]:
            return None
        todo += [(m,) + c for c in _bar_changes(x[1], y[1])]
        if len(todo) > _REMOTE_MAX:
            return None
    out = preview
    for m, slot, grid, char in todo:
        out = after_place(out, timing, after, after, after, m, slot, grid, char)
        if out is None:
            return None
    return dict(out) if todo else None
