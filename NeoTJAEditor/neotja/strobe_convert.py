"""既にある小節の範囲を、長さも音符もそのままストロボへ変える計算(Qt 非依存)。

範囲を約1msの小節に刻み、音符の所だけ小節線を隠して SCROLL を下げる(利用者の
作り方 2026-12-24)。範囲が小節の途中で始まる・終わるときは、その小節を分けて
残りを元の長さのまま残す。位置はどれも全音符を1とした分数で持つ。
"""
import math
import re
from fractions import Fraction

from neotja.dialogs.strobe_dialog import _same_scroll, draw_divisor
from neotja.easing import curve_value
from neotja.measure_math import parse_measure_lines

BEGIN = "// --- ストロボ開始 ---"
FINISH = "// --- ストロボ終了 ---"
_CMD = re.compile(r"^\s*#\s*([A-Za-z]+)\s*(.*?)\s*$")
_WALLS = {"START", "END", "BRANCHSTART", "BRANCHEND", "N", "E", "M"}
#: 1本の長さ(ミリ秒)として許す幅。上限はストロボ生成の「パフォーマンス」と同じ。
_UNIT_MS = (Fraction(4, 5), Fraction(32, 25))


class StrobeError(ValueError):
    """変換できない範囲。文面はそのまま利用者へ見せる。"""


def _cmd(line):
    m = _CMD.match(line.split("//", 1)[0])
    return (m.group(1).upper(), m.group(2)) if m else (None, "")


def _meter(val):
    try:
        a, b = (Fraction(x) for x in val.replace(" ", "").split("/"))
        return a / b if a > 0 and b > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _bpm(val):
    try:
        v = abs(Fraction(val))
        return v or None
    except (ValueError, ZeroDivisionError):
        return None


class State:
    """そこで効いている値。scroll と meter は譜面に書いてある字のまま。"""

    def __init__(self, bpm="120", meter="4/4", scroll="1", bar=True):
        self.bpm, self.meter, self.scroll, self.bar = bpm, meter, scroll, bar

    def copy(self):
        return State(self.bpm, self.meter, self.scroll, self.bar)

    def feed(self, name, val):
        if name == "BPMCHANGE" and _bpm(val):
            self.bpm = val
        elif name == "MEASURE" and _meter(val):
            self.meter = val.replace(" ", "")
        elif name == "SCROLL" and val:
            self.scroll = val
        elif name in ("BARLINEON", "BARLINEOFF"):
            self.bar = name == "BARLINEON"


def state_at(text, pos):
    """本文 text の pos 文字目の手前で効いている State。"""
    header, st, fork = "120", State(), None
    for line in text[:pos].split("\n"):
        s = line.strip()
        if s[:4].upper() == "BPM:" and _bpm(s[4:].strip()):
            header = s[4:].strip()
            st.bpm = header
            continue
        name, val = _cmd(s)
        if name == "START":
            st, fork = State(header), None
        elif name == "BRANCHSTART":
            fork = st.copy()
        elif name in ("N", "E", "M") and fork is not None:
            st = fork.copy()
        elif name:
            st.feed(name, val)
    return st


class StrobeRange:
    """変える範囲。build() で値を入れて、差し替える本文を作る。

    spans は note_edit.measure_spans の結果。a, b は「小節番号 + 小節の中の割合」で、
    b はその手前まで。start, end は差し替える本文の文字の位置。

    tail=True は「b にある音符まで選んだ」の意味(利用者の指定 2026-12-24)。
    ストロボは b の手前で終わり、その音符は小節線を隠して音符の SCROLL で流す。
    """

    def __init__(self, text, spans, a, b, tail=False):
        self.has_tail = bool(tail)
        a, b = max(Fraction(0), Fraction(a)), min(Fraction(b), Fraction(len(spans)))
        if b <= a:
            raise StrobeError("ストロボにする小節を選んでください。")
        m0, m1 = int(a), int(b) if tail else math.ceil(b) - 1
        if m1 >= len(spans):
            raise StrobeError("ストロボにする小節を選んでください。")
        for i in range(m0, m1):
            if spans[i][1] != spans[i + 1][0]:
                raise StrobeError("譜面分岐をまたぐ範囲は変換できません。")
        self.start, self.end = spans[m0][0], spans[m1][1]
        while self.end > self.start and text[self.end - 1] in "\r\n":
            self.end -= 1
        body = text[self.start:self.end]
        # 頭に分岐の行などがあれば、それは範囲に入れずに残す。
        skip = 0
        lines = body.split("\n")
        for i, line in enumerate(lines):
            if _cmd(line)[0] in _WALLS:
                skip = i + 1
            code = line.split("//", 1)[0]
            if not code.lstrip().startswith("#"):
                if re.search(r"[A-Za-z]", code):
                    raise StrobeError("数字以外の音符が入っている範囲は変換できません。")
                if code.strip() and skip == i + 1:
                    break
        head = lines[:skip]
        if any("," in s.split("//", 1)[0] for s in head
               if not s.lstrip().startswith("#")):
            raise StrobeError("譜面分岐をまたぐ範囲は変換できません。")
        self.start += sum(len(s) + 1 for s in head)
        self.before = state_at(text, self.start)
        self._read(lines[skip:], a - m0, b - m0)

    def _read(self, lines, fa, fb):
        """小節を [(位置, 種類, 中身)] へ開く。"""
        st = self.before.copy()
        ev, pos, heads, grids = [], Fraction(0), [], []
        for item in parse_measure_lines("\n".join(lines)):
            if item["type"] == "keep":
                if item["text"].strip():
                    ev.append((pos, "cmd", item["text"].strip()))
                    st.feed(*_cmd(item["text"]))
                continue
            n = len(item["notes"])
            for idx, line in item["breaks"]:
                if idx == 0:
                    st.feed(*_cmd(line))
            size = _meter(st.meter)
            heads.append((pos, size))
            grids.append(size / max(1, n))      # 1文字ぶんの長さ
            brk = list(item["breaks"])
            for i in range(n + 1):
                at = pos + size * i / max(1, n)
                while brk and brk[0][0] <= i:
                    line = brk.pop(0)[1].strip()
                    if line:
                        ev.append((at, "cmd", line))
                        st.feed(*_cmd(line))
                if i < n and item["notes"][i] != "0":
                    ev.append((at, "note", item["notes"][i]))
            pos += size
            if item["comment"]:
                ev.append((pos, "cmd", item["comment"]))
        self.after = st
        self._grids = grids

        def where(f):
            i = int(f)
            return pos if i >= len(heads) else heads[i][0] + heads[i][1] * (f - i)
        self.total, self.a, self.b = pos, where(fa), where(fb)
        ev = [e for e in ev if e[2] not in (BEGIN, FINISH)]
        #: 範囲の頭と終わり(差し替える本文の頭からの秒)。
        self.seconds = tuple(self._second(ev, p) for p in (self.a, self.b))
        # 範囲の頭にちょうどある命令は中へ、終わりにちょうどある命令は後ろへ。
        self._pre = [e for e in ev if e[0] < self.a]
        self._mid = [e for e in ev if self.a <= e[0] < self.b]
        self._post = [e for e in ev if e[0] >= self.b]
        if self.has_tail and not any(p == self.b and k == "note"
                                     for p, k, _c in self._post):
            self.has_tail = False       # 位置が合わない。範囲だけで変える
        if any(k == "note" and c not in "1234" for _p, k, c in self._mid):
            raise StrobeError("連打や風船が入っている範囲は変換できません。")
        #: 変える範囲に音符があるか。
        self.has_notes = self.has_tail or any(e[1] == "note" for e in self._mid)
        #: 範囲の頭・終わりで効いている値。
        self.head = self.before.copy()
        for _p, k, c in self._pre:
            if k == "cmd":
                self.head.feed(*_cmd(c))
        self.tail = self.head.copy()
        #: 範囲の音符それぞれに、今かかっている SCROLL(書いてある字のまま)。
        self.note_scrolls = []
        for _p, k, c in self._mid:
            if k == "cmd":
                self.tail.feed(*_cmd(c))
            else:
                self.note_scrolls.append(self.tail.scroll)
        if self.has_tail:
            last = self.tail.copy()
            for p, k, c in self._post:
                if p == self.b and k == "cmd":
                    last.feed(*_cmd(c))
            self.note_scrolls.append(last.scroll)

    def _second(self, events, pos):
        bpm, at, total = _bpm(self.before.bpm), Fraction(0), 0.0
        for p, k, c in events:
            name, val = _cmd(c) if k == "cmd" else (None, "")
            if name == "BPMCHANGE" and _bpm(val) and p < pos:
                total += float((p - at) * 240 / bpm)
                at, bpm = p, _bpm(val)
        return total + float((pos - at) * 240 / bpm)

    # -- 書き出し -------------------------------------------------------
    @staticmethod
    def _plain(events, lo, hi, keep_bar, cell):
        """小節の残り lo〜hi を、元の位置のまま1小節として書く。"""
        size = hi - lo
        # 元の行の文字数(分割)をなるべくそのまま使う。
        n = size / cell
        n = n.numerator if n.denominator == 1 else 1
        for p, _k, _c in events:
            d = ((p - lo) / size).denominator
            n = n * d // math.gcd(n, d)
        out, row = [], ""
        at = {}
        for p, k, c in events:
            at.setdefault(int((p - lo) / size * n), []).append((k, c))
        head = []
        for i in range(n + 1):
            here = at.get(i, [])
            for k, c in here:
                name = _cmd(c)[0] if k == "cmd" else None
                if k == "note" or name == "MEASURE" or (
                        name in ("BARLINEON", "BARLINEOFF")
                        and not (keep_bar and i == 0)):
                    continue
                if row:
                    out.append(row)
                    row = ""
                (out if i else head).append(c)
            if i < n:
                row += next((c for k, c in here if k == "note"), "0")
        if n and out and not row:
            # 末尾の命令の後ろでカンマを打つ。
            out.append(",")
        else:
            out.append(row + ",")
        return head + ["#MEASURE %d/%d" % (size.numerator, size.denominator)] + out

    def _segments(self):
        """BPM が同じ区間ごとの (頭, 終わり, BPM, N または None)。"""
        cuts = [(self.a, _bpm(self.head.bpm))]
        for p, k, c in self._mid:
            name, val = _cmd(c) if k == "cmd" else (None, "")
            if name == "BPMCHANGE" and _bpm(val):
                if cuts[-1][0] == p:
                    cuts.pop()
                cuts.append((p, _bpm(val)))
        out = []
        for i, (lo, bpm) in enumerate(cuts):
            hi = cuts[i + 1][0] if i + 1 < len(cuts) else self.b
            # 音符や命令の位置がぴったり刻みに乗る 1/N を探す。乗れば拍子が
            # 1種類で済み、分母も小さい(分母が大きいと TNDE の fps が落ちる)。
            need = 1
            for p in [e[0] for e in self._mid if lo <= e[0] < hi] + [hi]:
                d = (p - lo).denominator
                need = need * d // math.gcd(need, d)
            n = need * max(1, round(Fraction(240000) / bpm / need))
            if not _UNIT_MS[0] <= Fraction(240000) / (bpm * n) <= _UNIT_MS[1]:
                n = draw_divisor(bpm)
            out.append((lo, hi, bpm, Fraction(1, n)))
        return out

    def core(self, start, end, curve, prec, notes):
        """ストロボの部分だけの行。

        notes は音符の SCROLL の (開始, 終了)。None なら今の値を引き継ぐ。
        """
        segs = self._segments()
        last = segs[-1]
        length = sum(float((hi - lo) / bpm) for lo, hi, bpm, _u in segs)
        # 音符の SCROLL は、最初の音符から最後の音符まで時間で刻む。
        at = [sum(float((min(p, hi) - lo) / bpm) for lo, hi, bpm, _u in segs if lo < p)
              for p, k, _c in self._mid if k == "note"]
        if self.has_tail:
            at.append(length)
        values = [] if notes else list(self.note_scrolls)
        for t in at if notes else ():
            k = (t - at[0]) / (at[-1] - at[0]) if at[-1] > at[0] else 0.0
            v = "%.*f" % (prec, notes[0] + (notes[1] - notes[0]) * k)
            values.append((v.rstrip("0").rstrip(".") if "." in v else v) or "0")
        self._note_values = values
        # 最後の1本で終わりの値になるよう、1本ぶん手前を終点にする。
        length = max(1e-12, length - float(min(last[3], last[1] - last[0]) / last[2]))
        out = [] if self.head.bar else ["#BARLINEON"]
        size = scroll = None
        ev, k, done, order = self._mid, 0, 0.0, iter(values)

        def write(val, row):
            nonlocal scroll
            if val != scroll:
                out.append("#SCROLL " + val)
                scroll = val
            out.append(row)
        for lo, hi, bpm, unit in segs:
            pos = lo
            while pos < hi:
                note = None
                while k < len(ev) and ev[k][0] == pos:
                    if ev[k][1] == "note":
                        note = ev[k][2]
                    elif _cmd(ev[k][2])[0] not in ("SCROLL", "MEASURE", "BARLINEON",
                                                   "BARLINEOFF"):
                        out.append(ev[k][2])
                    k += 1
                m = min(unit, (ev[k][0] if k < len(ev) else hi) - pos, hi - pos)
                if m != size:
                    out.append("#MEASURE %d/%d" % (m.numerator, m.denominator))
                    size = m
                if note:
                    out.append("#BARLINEOFF")
                    write(next(order), note + ",")
                    out.append("#BARLINEON")
                else:
                    t = min(1.0, (done + float((pos - lo) / bpm)) / length)
                    write("%.*f" % (prec, start + (end - start) * curve_value(t, curve)),
                          "0,")
                pos += m
            done += float((hi - lo) / bpm)
        return out

    def _tail_part(self, value):
        """最後に選んだ音符から小節の終わりまで。その音符だけ value で流す。"""
        b, scroll, post = self.b, self.tail.scroll, []
        for e in self._post:
            name, val = _cmd(e[2]) if e[1] == "cmd" else (None, "")
            if e[0] == b and name == "SCROLL":
                scroll = val or scroll       # 音符の後ろへ回す
            else:
                post.append(e)
        # 次の音符の手前で元の値へ戻す。小節の中にもう音符が無ければ、後ろで。
        nxt = next((i for i, e in enumerate(post)
                    if e[0] > b and e[1] == "note" and e[2] != "8"), None)
        own = any(e[0] > b and e[1] == "cmd" and _cmd(e[2])[0] == "SCROLL"
                  for e in post[:nxt])
        back = [] if own or _same_scroll(value, scroll) else ["#SCROLL " + scroll]
        if nxt is not None:
            post[nxt:nxt] = [(post[nxt][0], "cmd", x) for x in back]
            back = []
        return self._plain(post, b, self.total, False, self._grids[-1]) + back

    def build(self, start, end, curve, prec, notes):
        """(差し替える本文, そのうちストロボの部分)。"""
        core = self.core(start, end, curve, prec, notes)
        out = []
        if self.a > 0:
            out += self._plain(self._pre, Fraction(0), self.a, True, self._grids[0])
        out += [BEGIN] + core + [FINISH]
        last = next(s[8:] for s in reversed(core) if s.startswith("#SCROLL "))
        value = self._note_values[-1] if self.has_tail else self.tail.scroll
        if not _same_scroll(last, value):
            out.append("#SCROLL " + value)
        bar = True
        if self.b < self.total:
            # 最後に選んだ音符、または小節の途中から再開する所に小節線は出さない。
            out.append("#BARLINEOFF")
            bar = False
            out += (self._tail_part(value) if self.has_tail else
                    self._plain(self._post, self.b, self.total, False,
                                self._grids[-1]))
        else:
            out += [c for _p, _k, c in self._post
                    if _cmd(c)[0] not in ("MEASURE", "BARLINEON", "BARLINEOFF")]
        out.append("#MEASURE " + self.after.meter)
        if bar != self.after.bar:
            out.append("#BARLINEON" if self.after.bar else "#BARLINEOFF")
        return "\n".join(out), "\n".join(core)
