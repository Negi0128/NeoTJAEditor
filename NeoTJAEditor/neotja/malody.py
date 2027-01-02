"""Malody の太鼓譜面(.mc)を TJA の文字列にする。

.mc は JSON で、時刻はすべて [拍, 分子, 分母]。読み方と、Lv. から★への表は
mc2tja(MIT License, Copyright (c) 2023 LuiCat,
https://github.com/Luicat/mc2tja)を参考にした。モバイル版の malody.js と
同じ結果になるようにしてある。片方を直したら、もう片方も直すこと。
"""
# mc2tja の使用許諾
# MIT License
#
# Copyright (c) 2023 LuiCat
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
import bisect
import json
import math
import re
from fractions import Fraction

#: 音符の種類 → TJA の字
_TYPE = {0: "1", 1: "3", 2: "2", 3: "4", 4: "5", 5: "6", 6: "7"}
_NAMES = [
    ("Edit", r"\bura\b|\binner\b|裏|里"),
    ("Oni", r"oni|mania|extreme|extra|おに|鬼|魔王"),
    ("Hard", r"muzu|hard|むずかしい|困难"),
    ("Normal", r"futsu|normal|ふつう|普通"),
    ("Easy", r"kantan|easy|かんたん|简单"),
]
_STARS = {
    "Easy": [0, 2, 3, 4, 5],
    "Normal": [0, 0, 1, 2, 3, 4, 5, 6, 6, 7],
    "Hard": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 5, 6, 6, 7, 7, 8],
    "Oni": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 3, 4, 4, 5, 5, 5, 6, 6, 7, 7,
            8, 8, 9, 9, 10],
}


class MalodyError(ValueError):
    """この譜面は TJA にできない。"""


class Malody:
    """読めた .mc の見出し。"""

    def __init__(self, data):
        song = data["meta"].get("song")
        song = song if isinstance(song, dict) else {}
        self.data = data
        self.title = (_line(song.get("titleorg") or song.get("title"))
                      or "無題")
        self.artist = _line(song.get("artistorg") or song.get("artist"))
        self.version = _line(data["meta"].get("version"))
        self.main = next((n for n in data["note"] if isinstance(n, dict)
                          and n.get("type") == 1 and n.get("sound")), None)
        self.sound = _line(self.main["sound"]) if self.main else ""


def _line(s):
    return re.sub(r"[\r\n]+", " ", str("" if s is None else s)).strip()


def _is_num(x):
    return (isinstance(x, (int, float)) and not isinstance(x, bool)
            and math.isfinite(x))


def _beat(q):
    if _is_num(q):
        return Fraction(round(q * 960), 960)
    if not isinstance(q, list) or not q or not all(_is_num(x) for x in q):
        return None
    d = q[2] if len(q) > 2 and q[2] > 0 else 1
    return Fraction(q[0]) + Fraction(q[1] if len(q) > 1 else 0) / Fraction(d)


def _num(x):
    s = "%.6f" % x
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _course(version):
    m = re.search(r"l(?:v|evel)\s*\.?\s*(\d+)", version, re.I)
    lv = int(m.group(1)) if m else -1
    name = next((k for k, p in _NAMES if re.search(p, version, re.I)), None)
    if name is None:
        name = next((k for k in ("Easy", "Normal", "Hard")
                     if 0 <= lv < len(_STARS[k]) and _STARS[k][lv]), "Oni")
    table = _STARS["Oni" if name == "Edit" else name]
    if lv < 0:
        return name, 10 if name in ("Oni", "Edit") else table[-1]
    return name, max(1, table[min(lv, len(table) - 1)])


def peek(text):
    """.mc の中身を読む。太鼓の譜面でなければ None。"""
    try:
        d = json.loads(text.lstrip("\ufeff"))
    except (ValueError, RecursionError):
        return None
    if (not isinstance(d, dict) or not isinstance(d.get("meta"), dict)
            or d["meta"].get("mode") != 5
            or not isinstance(d.get("note"), list)
            or not isinstance(d.get("time"), list)):
        return None
    return Malody(d)


def _at(items, ok):
    out = []
    for x in items if isinstance(items, list) else []:
        if isinstance(x, dict):
            b = _beat(x.get("beat"))
            if b is not None and ok(x):
                out.append((b, x))
    out.sort(key=lambda t: t[0])
    return out


def convert(mc, wave):
    """Malody を TJA の文字列に。wave は WAVE: に書く名前。"""
    data, meta = mc.data, mc.data["meta"]
    bpms = _at(data["time"], lambda x: _is_num(x.get("bpm")) and x["bpm"] > 0)
    notes = _at(data["note"],
                lambda x: x.get("type") != 1 and x.get("style") in _TYPE)
    effects = _at(data.get("effect"), lambda x: True)
    if not bpms:
        raise MalodyError("BPM がありません")
    signs = []
    for b, x in effects:
        s = _beat(x.get("sign"))
        if s is not None and s > 0:
            signs.append((b, s))
    sign_beats = [b for b, _ in signs]

    def sign_at(beat):
        i = bisect.bisect_right(sign_beats, beat)
        return signs[i - 1][1] if i else Fraction(4)

    def sec(beat):
        t, was, bpm = 0.0, Fraction(0), bpms[0][1]["bpm"]
        for b, x in bpms:
            if b >= beat:
                break
            t += float(b - was) * 60 / bpm
            was, bpm = b, x["bpm"]
        return t + float(beat - was) * 60 / bpm

    ext = meta.get("mode_ext")
    bar = _beat(ext.get("bar_begin", 0)) if isinstance(ext, dict) else None
    bar = Fraction(0) if bar is None else bar
    # 頭の小節より前に音符があれば、その分さかのぼる
    for _ in range(9999):
        if not notes or bar <= notes[0][0]:
            break
        bar -= sign_at(bar - Fraction(1, 960))

    # 音符と終点。長い音符の間の音符は置けないので除き、終わりと同時の音符が
    # あれば少し手前で終える
    put, hits, end = [], [], None
    for b, n in notes:
        if put and put[-1][0] == b:
            continue
        if end:
            stop, start = end
            if b < stop:
                continue
            if b == stop:
                size = stop - start
                stop -= Fraction(1, 4) if size > Fraction(1, 4) else size / 2
            put.append((stop, "8"))
            end = None
        style, e = n["style"], _beat(n.get("endbeat"))
        if style >= 4 and (e is None or e <= b):
            continue
        put.append((b, _TYPE[style]))
        if style >= 4:
            end = (e, b)
        if style == 6:
            h = n.get("hits")
            hits.append(int(h + .5) if _is_num(h) and h > 0 else 5)
    if end:
        put.append((end[0], "8"))

    # 命令。最初の小節より前のものは、最後に効いている値だけを頭に置く
    first, cmds = {}, []

    def say(b, key, value):
        if b <= bar:
            first[key] = value
        else:
            cmds.append((b, key, value))

    for b, x in bpms:
        say(b, "BPMCHANGE", _num(x["bpm"]))
    head = first.pop("BPMCHANGE", None) or _num(bpms[0][1]["bpm"])
    for b, x in effects:
        hs = x.get("hs", x.get("scroll"))
        if _is_num(hs):
            say(b, "SCROLL", _num(hs))
        if x.get("ggt") is not None:
            say(b, "GOGO", "START" if x["ggt"] else "END")
        if x.get("showbar") is not None:
            say(b, "BARLINE", "ON" if x["showbar"] else "OFF")
    for key, plain in (("SCROLL", "1"), ("GOGO", "END"), ("BARLINE", "ON")):
        if first.get(key) == plain:
            del first[key]
    last = put[-1][0] if put else bar
    last = max([last] + [b for b, k, v in cmds if (k, v) == ("GOGO", "END")])
    cmds.sort(key=lambda t: t[0])       # BPM と効果を時刻の順にまぜる
    cmds = [(bar, k, v) for k, v in first.items()] + cmds

    out, begin, was, pi, ci, bars = [], bar, "4/4", 0, 0, 0
    while bar <= last:
        bars += 1
        if bars > 9999:
            raise MalodyError("譜面が長すぎます")
        length = sign_at(bar)
        nxt = bar + length
        here, mark = [], []
        while pi < len(put) and put[pi][0] < nxt:
            here.append(((put[pi][0] - bar) / length, put[pi][1]))
            pi += 1
        while ci < len(cmds) and cmds[ci][0] < nxt:
            b, k, v = cmds[ci]
            mark.append(((b - bar) / length, k, v))
            ci += 1
        size = 1
        for x in here + mark:
            q = x[0].denominator
            size = size * q // math.gcd(size, q)
        size = min(size, 9600)

        def slot(p):
            return min(size - 1, int(p * size + Fraction(1, 2)))
        row = ["0"] * size
        for p, t in here:
            row[slot(p)] = t
        measure = "%d/%d" % (length.numerator, 4 * length.denominator)
        if measure != was:
            out.append("#MEASURE " + measure)
            was = measure
        cut = 0
        for p, k, v in mark:
            s = slot(p)
            if s > cut:
                out.append("".join(row[cut:s]))
                cut = s
            out.append("#%s%s" % (k, v) if k in ("GOGO", "BARLINE")
                       else "#%s %s" % (k, v))
        out.append(("".join(row[cut:]) if here or cut else "0") + ",")
        bar = nxt

    offset = 0.0
    if mc.main:
        o = mc.main.get("offset")
        offset = (sec(_beat(mc.main.get("beat")) or Fraction(0))
                  + (o / 1000 if _is_num(o) else 0) - sec(begin))
    course, star = _course(mc.version)
    demo = meta.get("preview")
    demo = demo / 1000 if _is_num(demo) and demo > 0 else 0
    return "\n".join([
        "TITLE:" + mc.title, "SUBTITLE:--" + mc.artist, "BPM:" + head,
        "WAVE:" + wave, "OFFSET:" + _num(round(offset, 3)),
        "DEMOSTART:" + _num(demo), "", "COURSE:" + course,
        "LEVEL:%d" % star, "BALLOON:" + ",".join(map(str, hits)), "",
        "#START"] + out + ["#END", ""])
