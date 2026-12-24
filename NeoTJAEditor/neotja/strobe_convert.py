"""既にある小節の範囲を、長さも音符もそのままストロボへ変える計算(Qt 非依存)。

範囲を約1msの小節に刻み、音符の所だけ小節線を隠して SCROLL を下げる(利用者の
作り方 2026-12-24)。範囲が小節の途中で始まる・終わるときは、その小節を分けて
残りを元の長さのまま残す。位置はどれも全音符を1とした分数で持つ。
"""
import bisect
import math
import re
from fractions import Fraction

from neotja.dialogs.strobe_dialog import CURVES, _same_scroll, draw_divisor
from neotja.easing import curve_value
from neotja.measure_math import parse_measure_lines

BEGIN = "// --- ストロボ開始 ---"
FINISH = "// --- ストロボ終了 ---"
_CMD = re.compile(r"^\s*#\s*([A-Za-z]+)\s*(.*?)\s*$")
#: 刻むときに書き直す命令(音符の位置を決めるのには使わない)。
_OWN = ("SCROLL", "MEASURE", "BARLINEON", "BARLINEOFF")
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


def _names_after(text, pos):
    """pos から次の音符までに書いてある命令の名前(終わりの印も)。"""
    out = set()
    while pos < len(text):
        nl = text.find("\n", pos)
        nl = len(text) if nl < 0 else nl
        line = text[pos:nl].strip()
        pos = nl + 1
        name = _cmd(line)[0]
        if name in _WALLS or (name is None and line and line[:2] != "//"):
            break
        out.add(FINISH if line == FINISH else name)
    return out


class _Block:
    """小節 m0〜m1 を、位置の付いた音符と命令の並びへ開いたもの。"""

    def __init__(self, text, spans, m0, m1):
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
        self._read(lines[skip:])
        #: 次の音符までに、後ろの譜面が自分で書いている命令の名前。
        self.next = _names_after(text, self.end)

    def _read(self, lines):
        """小節を [(位置, 種類, 中身)] へ開く。"""
        st = self.before.copy()
        ev, pos, heads, grids, samples = [], Fraction(0), [], [], []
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
                if n == 1 and i == 0 and item["notes"] == "0":
                    samples.append((at, size, st.scroll))
                if i < n and item["notes"][i] != "0":
                    ev.append((at, "note", item["notes"][i]))
            pos += size
            if item["comment"]:
                ev.append((pos, "cmd", item["comment"]))
        self.after = st
        self._grids = grids
        self._heads, self.total = heads, pos
        self._samples = samples
        self._events = [e for e in ev if e[2] not in (BEGIN, FINISH)]
        #: 頭に、手前のストロボの「終了」の印が付いているか。消さずに残す。
        self._closes = next((e[2] for e in ev if e[2] in (BEGIN, FINISH)),
                            None) == FINISH

    def _second(self, events, pos):
        bpm, at, total = _bpm(self.before.bpm), Fraction(0), 0.0
        for p, k, c in events:
            name, val = _cmd(c) if k == "cmd" else (None, "")
            if name == "BPMCHANGE" and _bpm(val) and p < pos:
                total += float((p - at) * 240 / bpm)
                at, bpm = p, _bpm(val)
        return total + float((pos - at) * 240 / bpm)

    @staticmethod
    def _rows(events, lo, hi, keep_bar, cell):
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
                        name in ("BARLINEON", "BARLINEOFF") and not keep_bar):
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
        return head, out

    def _plain(self, events, lo, hi, keep_bar, cell):
        """_rows に、その長さの #MEASURE を付けたもの。"""
        size = hi - lo
        head, out = self._rows(events, lo, hi, keep_bar, cell)
        return head + ["#MEASURE %d/%d" % (size.numerator, size.denominator)] + out


class StrobeRange(_Block):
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
        super().__init__(text, spans, m0, m1)
        self._split(a - m0, b - m0)

    def _split(self, fa, fb):
        ev = self._events
        self.a, self.b = self.where(fa), self.where(fb)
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
        #: 刻みを合わせる相手(書き直す命令は除く)。
        self._keys = [e for e in self._mid
                      if e[1] == "note" or _cmd(e[2])[0] not in _OWN]
        #: 変える範囲に音符があるか。
        self.has_notes = self.has_tail or any(e[1] == "note" for e in self._mid)
        #: 範囲の頭・終わりで効いている値。
        self.head = self.before.copy()
        for _p, k, c in self._pre:
            if k == "cmd":
                self.head.feed(*_cmd(c))
        #: 範囲の頭で小節線を出しているか。頭ちょうどの命令も数える。
        self.head_bar = self.head.bar
        for p, k, c in self._mid:
            if p != self.a or k == "note":
                break
            if _cmd(c)[0] in ("BARLINEON", "BARLINEOFF"):
                self.head_bar = _cmd(c)[0] == "BARLINEON"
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

    def where(self, f):
        """「何小節目 + 小節の中の割合」を、範囲の頭からの長さへ直す。"""
        i = int(f)
        if i >= len(self._heads):
            return self.total
        return self._heads[i][0] + self._heads[i][1] * (f - i)

    # -- 書き出し -------------------------------------------------------
    #: 今の刻みの細かさのまま組み直すか(手で決めた粗い刻みを守る)。
    keep_unit = False
    #: 変換済みのものを組み直しているか。
    redo = False
    #: どのカーブにも乗らないときの、元の値の並び [(時間の割合, 値)]。
    _shape = None

    def forget_shape(self):
        self._shape = None

    def _unit_in(self, lo, hi):
        """lo〜hi でいちばん多い1本の長さ。"""
        sizes = [z for p, z, _v in self._samples if lo <= p < hi]
        return max(sorted(set(sizes)), key=sizes.count) if sizes else hi - lo

    @property
    def unit(self):
        return self._unit_in(self.a, self.b)

    def base_scroll(self):
        """音符が1つも無いときに、流れてくる音符の速さとみなす値。"""
        return self.tail.scroll if not self.has_tail else self.note_scrolls[-1]

    def notes(self):
        """範囲の音符 [(位置, 文字, SCROLL)]。最後の音符(has_tail)は含まない。"""
        return [(e[0], e[2], v) for e, v in zip(
            (e for e in self._mid if e[1] == "note"), self.note_scrolls)]

    def set_notes(self, notes):
        """範囲の音符を入れ替える。命令はそのまま。"""
        last = self.note_scrolls[-1:] if self.has_tail else []
        self.note_scrolls = [n[2] for n in notes] + last
        self.has_notes = bool(self.note_scrolls)
        put = [(p, "note", ch) for p, ch, _v in notes]

        def merge(ev):
            return sorted([e for e in ev if e[1] == "cmd"] + put,
                          key=lambda e: (e[0], e[1] == "note"))
        self._mid, self._keys = merge(self._mid), merge(self._keys)

    def _segments(self):
        """BPM が同じ区間ごとの (頭, 終わり, BPM, N または None)。"""
        cuts = [(self.a, _bpm(self.head.bpm))]
        for p, k, c in self._keys:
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
            for p in [e[0] for e in self._keys if lo <= e[0] < hi] + [hi]:
                d = (p - lo).denominator
                need = need * d // math.gcd(need, d)
            if self.keep_unit:
                out.append((lo, hi, bpm, self._unit_in(lo, hi)))
                continue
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
        out = [] if self.head_bar else ["#BARLINEON"]
        size = scroll = None
        ev, k, done, order = self._keys, 0, 0.0, iter(values)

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
                    else:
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
                    if self._shape:
                        i = bisect.bisect_right(self._shape, (t + 1e-9, "~"))
                        val = self._shape[max(0, i - 1)][1]
                    else:
                        val = "%.*f" % (prec, start + (end - start)
                                        * curve_value(t, curve))
                    write(val, "0,")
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
        elif "SCROLL" in self.next:
            back = []
        return self._plain(post, b, self.total, False, self._grids[-1]) + back

    def build(self, start, end, curve, prec, notes):
        """(差し替える本文, そのうちストロボの部分)。"""
        core = self.core(start, end, curve, prec, notes)
        out = [FINISH] if self._closes else []
        if self.a > 0:
            out += self._plain(self._pre, Fraction(0), self.a, True, self._grids[0])
        if self.head_bar != self.head.bar:
            # 印の外へ残す。あとで元へ戻すときに、ここを見る。
            out.append("#BARLINEON" if self.head_bar else "#BARLINEOFF")
        out += [BEGIN] + core
        if FINISH not in self.next:
            out.append(FINISH)
        last = next(s[8:] for s in reversed(core) if s.startswith("#SCROLL "))
        value = self._note_values[-1] if self.has_tail else self.tail.scroll
        if not _same_scroll(last, value) and not (
                self.b == self.total and "SCROLL" in self.next):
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
        # 後ろに自分で書いた拍子があっても、元の拍子を1行残す。解除のときに
        # 何拍子へ戻すかを、ここから読む。
        if not self.redo or "MEASURE" not in self.next:
            out.append("#MEASURE " + self.after.meter)
        if bar != self.after.bar and not self.next & {"BARLINEON", "BARLINEOFF"}:
            out.append("#BARLINEON" if self.after.bar else "#BARLINEOFF")
        return "\n".join(out), "\n".join(core)

    # -- 変換済みのストロボから値を読む ---------------------------------
    def guess(self):
        """(開始, 終了, 変化カーブ, 小数点以下)。いま書いてある SCROLL から逆算する。

        値をどこかに控えておかないので、手で書いたストロボにも使える。
        """
        pts = [p for p in self._samples if self.a <= p[0] < self.b]
        try:
            ys = [float(p[2]) for p in pts]
        except ValueError:
            ys = []
        if not ys:
            return None
        prec = max(1, min(5, max(len(p[2].partition(".")[2]) for p in pts)))
        if max(ys) == min(ys):
            return ys[0], ys[0], CURVES[0], prec
        tempo = [e for e in self._events if _cmd(e[2])[0] == "BPMCHANGE"]
        base = self._second(tempo, self.a)
        end = self._second(tempo, max(self.a + pts[0][1], self.b - pts[-1][1])) - base
        ts = [min(1.0, (self._second(tempo, p[0]) - base) / max(1e-12, end))
              for p in pts]
        best = None
        for curve in CURVES:
            cs = [curve_value(t, curve) for t in ts]
            mc, my = sum(cs) / len(cs), sum(ys) / len(ys)
            var = sum((x - mc) ** 2 for x in cs)
            if var <= 0:
                continue
            k = sum((x - mc) * (y - my) for x, y in zip(cs, ys)) / var
            s0 = my - k * mc

            def err(a, b):
                return max(abs(a + (b - a) * x - y) for x, y in zip(cs, ys))
            got = err(s0, s0 + k)
            if best is None or got < best[0] - 1e-9:
                # 丸めた値で同じ譜面になるなら、いちばん短い値にする。
                for d in range(prec + 1):
                    a, b = round(s0, d), round(s0 + k, d)
                    if err(a, b) <= 0.5 * 10 ** -prec + 1e-9:
                        break
                best = (got, a, b, curve)
        if best is None or best[0] > 10 ** -prec:
            # どのカーブにも乗らない(手で書いたもの)。両端の値だけ使う。
            self._shape = [(t, p[2]) for t, p in zip(ts, pts)]
            return ys[0], ys[-1], CURVES[0], prec
        return best[1], best[2], best[3], prec


#: 1小節がこれより短ければ(秒)ストロボの1本とみなす。描画の側
#: (ChartPreviewWidget.STROBE_MEASURE_MAX_SEC)と同じ。
_TINY_SEC = 0.05
#: 何本続けばストロボとみなすか。
_MIN_LINES = 8


def strobe_run(bars, m):
    """小節の頭の時刻 bars から、m 小節目を含むストロボの (最初, 最後)。"""
    def tiny(i):
        return 0 <= i < len(bars) - 1 and bars[i + 1] - bars[i] < _TINY_SEC
    if not tiny(m):
        return None
    lo = hi = m
    while tiny(lo - 1):
        lo -= 1
    while tiny(hi + 1):
        hi += 1
    return (lo, hi) if hi - lo + 1 >= _MIN_LINES else None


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


def _trim(text, spans, run, m):
    """つながった細かい小節の中から、m のあるストロボだけを取り出す。"""
    lo, hi = run[0], min(run[1], len(spans) - 1)
    m = min(m, hi)
    for a, b in marked_runs(text, spans):
        if a <= m <= b:
            return a, b
        if b < m:
            lo = max(lo, b + 1)
        elif a > m:
            hi = min(hi, a - 1)
    if hi - lo + 1 < _MIN_LINES:
        # ストロボの隣にある短い切れ端を押した。隣のほうを相手にする。
        near = [r for r in marked_runs(text, spans)
                if run[0] <= r[1] and r[0] <= run[1]]
        if near:
            return min(near, key=lambda r: min(abs(r[0] - m), abs(r[1] - m)))
    return lo, hi


class _Head:
    """小節 i の頭で効いている値と、その小節の手前に書いてある命令。"""

    def __init__(self, text, spans, i):
        self.ok = 0 <= i < len(spans)
        pos = spans[i][0] if self.ok else spans[-1][1]
        self.state = state_at(text, pos)
        self.names, self.first, order = set(), "", []
        first_meter = None
        for line in text[pos:].split("\n"):
            name, val = _cmd(line)
            code = line.split("//", 1)[0].strip()
            if name in _WALLS or (name is None and code):
                self.first = code[:1] if name is None else ""
                break
            if name:
                self.names.add(name)
                order.append(name)
                if name == "MEASURE" and order.count(name) == 1:
                    first_meter = val
                self.state.feed(name, val)
        self.size = _meter(self.state.meter)
        #: 最初に書いてある拍子(変換が書いた「元の拍子」)。
        self.meter = first_meter or self.state.meter
        #: #BARLINEOFF のあとに #MEASURE があるか(変換の書き方)。
        self.cut = ("BARLINEOFF" in order and "MEASURE" in
                    order[order.index("BARLINEOFF"):])


def _bar_before(text, spans, lo):
    """ストロボにする前、小節線が出ていたか(開始の印の手前までを読む)。"""
    pos = spans[lo][0]
    mark = text.find(BEGIN, pos, spans[lo][1])
    return state_at(text, max(pos, mark)).bar


def _is_rest(text, spans, hi):
    """ストロボのすぐ後ろが、変換で小節線を隠した小節なら、その頭。"""
    if hi + 1 >= len(spans) or spans[hi][1] != spans[hi + 1][0]:
        return None
    h = _Head(text, spans, hi + 1)
    # 変換は「隠す → 長さ → 音符 → 長さを戻す」と書く。自分で隠してある
    # ふつうの小節は、この形にならない。
    if h.cut and "MEASURE" in _Head(text, spans, hi + 2).names:
        return h
    return None


def edit_range(text, spans, run, m):
    """変換済みのストロボを、値を変えて作り直すための StrobeRange。"""
    lo, hi = _trim(text, spans, run, m)
    rest = _is_rest(text, spans, hi)
    # 音符を選んで変換したときの、最後の音符。
    tail = rest is not None and rest.first in tuple("12345679")
    rng = StrobeRange(text, spans, lo, hi + 1, tail)
    rng.redo = True
    rng.head_bar = _bar_before(text, spans, lo)     # 刻みの中の命令は数えない
    ms = Fraction(240000) * rng.unit / _bpm(rng.head.bpm)
    rng.keep_unit = not _UNIT_MS[0] <= ms <= _UNIT_MS[1]
    return rng


def release(text, spans, run, m):
    """ストロボを普通の小節へ戻す。(始まり, 終わり, 差し替える本文)。

    音符とその SCROLL は残す。変換のときに途中で分けた小節は、前後とつないで
    元の長さへ戻す。
    """
    lo, hi = _trim(text, spans, run, m)
    rest = _is_rest(text, spans, hi)
    first = _Head(text, spans, lo)
    meter = _Head(text, spans, hi + (2 if rest else 1)).meter
    core = _Block(text, spans, lo, hi)
    if _meter(meter) <= first.size * 2:
        meter = core.before.meter           # 後ろで拍子を戻していない
        if _meter(meter) <= first.size * 2:
            meter = "4/4"
    size = _meter(meter)
    total = core.total + (rest.size if rest else 0)
    join = 0
    if lo > 0 and spans[lo - 1][1] == spans[lo][0]:
        pre = _Head(text, spans, lo - 1)
        if ("MEASURE" in pre.names and pre.size < size
                and (pre.size + total) % size == 0):
            join = 1
    block = _Block(text, spans, lo - join, hi + (1 if rest else 0))
    a = pre.size if join else Fraction(0)
    b = a + core.total
    start, end, final = block.start, block.end, block.after.copy()
    # 変換が後ろへ書いた「元へ戻す命令」も一緒に片付ける。
    left = {"SCROLL", "MEASURE", "BARLINEON" if rest else "BARLINEOFF"}
    while True:
        m2 = re.match(r"\r?\n([^\n]*)", text[end:])
        line = m2.group(1).strip() if m2 else ""
        name, val = _cmd(line)
        if line == FINISH:
            pass
        elif name in left:
            left.discard(name)
            final.feed(name, val)
        else:
            break
        end += m2.end()
    st = block.before.copy()
    # 印の手前に書いてある「小節線を隠す」は、頭の命令として書き直す。
    bar0 = st.bar if join else _bar_before(text, spans, lo)
    bar, mine, lead = bar0, bool(rest), _bar_before(text, spans, lo)
    last, events = st.scroll, []
    for p, k, c in block._events:
        name, val = _cmd(c) if k == "cmd" else (None, "")
        if k == "cmd":
            st.feed(name, val)
        inside = a <= p < b
        if p >= a and lead is not None:
            if lead != bar:             # ストロボの頭にあった命令
                events.append((a, "cmd", "#BARLINEON" if lead else "#BARLINEOFF"))
                bar = lead
            lead = None
        if name in ("BARLINEON", "BARLINEOFF"):
            if inside:
                continue
            if p == b and mine and name == "BARLINEOFF":
                mine = False            # 変換が書いた1本
                continue
            bar = name == "BARLINEON"
        if name == "MEASURE":
            continue
        if name == "SCROLL":
            if inside or (p == b and _same_scroll(last, val)):
                continue
            last = val
        elif k == "note" and c != "8" and not _same_scroll(last, st.scroll):
            events.append((p, "cmd", "#SCROLL " + st.scroll))
            last = st.scroll
        events.append((p, k, c))
    if rest and bar != final.bar:
        # 最後の音符の頭にあった「隠す / 出す」。変換は小節の後ろへ回している。
        events.append((b, "cmd", "#BARLINEON" if final.bar else "#BARLINEOFF"))
        bar = final.bar
    out = [FINISH] if block._closes else []
    if _meter(block.before.meter) != size:
        out.append("#MEASURE " + meter)
    if bar0 != block.before.bar:
        out.append("#BARLINEON" if bar0 else "#BARLINEOFF")
    cur, pos = size, Fraction(0)
    while pos < block.total:
        to = min(pos + size, block.total)
        if to - pos != cur:
            cur = to - pos
            out.append("#MEASURE %d/%d" % (cur.numerator, cur.denominator))
        part = [e for e in events if pos <= e[0] < to
                or (to == block.total and e[0] == to)]
        head, rows = block._rows(part, pos, to, True, to - pos)
        out += head + rows
        pos = to
    following = _names_after(text, end)
    if re.match(r"\s*(#END\b|$)", text[end:]):
        return start, end, "\n".join(out)       # 後ろに譜面が無い。戻す相手も無い
    if not _same_scroll(last, final.scroll) and "SCROLL" not in following:
        out.append("#SCROLL " + final.scroll)
    if cur != _meter(final.meter) and "MEASURE" not in following:
        out.append("#MEASURE " + final.meter)
    if bar != final.bar and not following & {"BARLINEON", "BARLINEOFF"}:
        out.append("#BARLINEON" if final.bar else "#BARLINEOFF")
    return start, end, "\n".join(out)
