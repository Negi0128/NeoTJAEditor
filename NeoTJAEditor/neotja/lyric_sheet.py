# -*- coding: utf-8 -*-
"""譜面の #LYRIC を一覧で直すための下書き(画面を持たない)。

元は利用者の仲間のプラグイン「歌詞・ジャケット編集」1.0.0(2026-12-30 に
利用者の指定で取り入れた)。譜面には「反映」を押すまで触らない。

行の番号は 0 始まりで、**開いたときの譜面**の行。足した行は「この行の直前」。
"""
import re
from bisect import bisect_left
from collections import Counter, defaultdict, namedtuple

from neotja.collab_ot import measure_index
from neotja.lyric_jacket import lyric_of_line

#: 歌詞1つ。uid は 0 以上が元からある行(= その行番号)、負が足した行。
Row = namedtuple("Row", "uid line section text time")

_COURSE = {"0": "かんたん", "easy": "かんたん", "1": "ふつう", "normal": "ふつう",
           "2": "むずかしい", "hard": "むずかしい", "3": "おに", "oni": "おに",
           "4": "おに(裏)", "edit": "おに(裏)", "ura": "おに(裏)",
           "5": "タワー", "tower": "タワー", "6": "段位", "dan": "段位"}
_KEYS = ("easy", "normal", "hard", "oni", "edit", "tower", "dan")

UNDO_MAX = 60


def checked(text):
    """歌詞に使える文字か。使えなければ ValueError(その文を画面に出す)。"""
    text = str(text)
    if any(c in text for c in "\n\r\u2028\u2029\x00") or "//" in text:
        raise ValueError("歌詞に改行と「//」は使えません。")
    return text.strip()


def rewrite(source, value):
    """#LYRIC の1行の歌詞だけを替える。字下げ・コメントは残す。

    value が None なら命令を消す。行ごと要らなくなれば None を返す。"""
    left, sep, comment = source.partition("//")
    at = left.index("#LYRIC")
    if value is None:
        return left[:at] + sep + comment if sep else None
    head, tail = left[:at + 6], left[at + 6:]
    old = tail.strip()
    if old == value:
        return source
    if old:
        gap = tail[:len(tail) - len(tail.lstrip())]
        end = tail[len(tail.rstrip()):]
    else:
        gap, end = "", tail
    if value:
        head += (gap or " ") + value
    if sep and not end:
        end = " "
    return head + end + sep + comment


class Draft:
    def __init__(self, source, jackets, cursor=0, data=None, offset=0.0):
        self.source = source
        self.original = jackets.copy()
        self.jackets = jackets.copy()
        self.cursor = int(cursor)
        self.lines = source.split("\n")
        #: 行 → 小節番号(1 始まり、作譜ペインと同じ数え方)。譜面の外は 0。
        self.measures = [m[1] if m else 0 for m in measure_index(source)]
        self.rows = []
        #: 区間の番号 → コースの名前
        self.sections = {}
        #: [最初の行, #END の行, 区間の番号, コースの鍵]
        self.ranges = []
        self._undo, self._redo = [], []
        self._next = -1
        self._read()
        self._times(data or {}, float(offset or 0.0))
        self.initial = tuple(self.rows)
        self._recount()

    def _read(self):
        course, current, seen = "", 0, Counter()
        for i, line in enumerate(self.lines):
            word = line.partition("//")[0].strip()
            if not word:
                continue
            if not word.startswith("#"):
                name, sep, val = word.partition(":")
                if sep and not current and name.strip().upper() == "COURSE":
                    course = val.strip()
                continue
            if re.match(r"#START(?:\s|$)", word, re.I):
                key = course.lower() or "oni"
                label = _COURSE.get(key, course or "おに")
                if word[6:].strip():
                    label += " " + word[6:].strip()
                seen[label] += 1
                if seen[label] > 1:
                    label += " (%d)" % seen[label]
                current = len(self.sections) + 1
                self.sections[current] = label
                key = _KEYS[int(key)] if key in tuple("0123456") else key
                self.ranges.append([i + 1, len(self.lines) - 1, current, key])
            elif word.upper() == "#END" and current:
                self.ranges[-1][1] = i
                current = 0
            else:
                text = lyric_of_line(line)
                if text is not None and current:
                    self.rows.append(Row(i, i, current, text, ""))

    def _times(self, data, offset):
        """解析済みの時刻を付ける。コースも歌詞もぴったり同じときだけ
        (分岐などで数が違えば付けない。違う時刻を出すより空のほうがよい)。"""
        key = str(data.get("course_key") or "").lower()
        hit = [r[2] for r in self.ranges if r[3] == key]
        if len(hit) != 1:
            return
        at = [i for i, r in enumerate(self.rows) if r.section == hit[0]]
        lyrics = list(data.get("lyrics") or ())
        if (len(at) != len(lyrics)
                or any(self.rows[i].text != str(v[1]).strip()
                       for i, v in zip(at, lyrics))):
            return
        for i, v in zip(at, lyrics):
            ms = max(0, round((float(v[0]) - offset) * 1000))
            self.rows[i] = self.rows[i]._replace(
                time="%d:%05.2f" % (ms // 60000, ms % 60000 / 1000.0))

    def _recount(self):
        self.count = Counter(r.text for r in self.rows)
        self.by_id = {r.uid: r for r in self.rows}

    def section_at(self, line):
        """その行の直前に歌詞を足せる区間。足せない所は None。"""
        return next((s for a, b, s, _k in self.ranges if a <= line <= b), None)

    def measure_line(self, section, measure):
        """その区間の measure 小節目の最初の行。無ければ None。"""
        for a, b, s, _k in self.ranges:
            if s == section:
                return next((i for i in range(a, b) if self.measures[i] == measure), None)
        return None

    def last_measure(self, section):
        """その区間の最後の小節番号(音符の行があるところまで)。"""
        for a, b, s, _k in self.ranges:
            if s == section:
                return max([1] + [self.measures[i] for i in range(a, b)
                                  if "," in self.lines[i].partition("//")[0]])
        return 1

    def effective(self, text):
        """その歌詞で出る絵(自分の絵 → 基本ジャケット → 無し)。"""
        return self.jackets.image_for(text) or self.jackets.base

    # ---- 直す ----------------------------------------------------------
    def changed(self):
        return tuple(self.rows) != self.initial or self.jackets != self.original

    def can_undo(self):
        return bool(self._undo)

    def can_redo(self):
        return bool(self._redo)

    def _keep(self):
        self._undo.append((list(self.rows), self.jackets.copy()))
        del self._undo[:-UNDO_MAX]
        self._redo.clear()

    def step(self, redo=False):
        src, dst = ((self._redo, self._undo) if redo else (self._undo, self._redo))
        if src:
            dst.append((list(self.rows), self.jackets.copy()))
            self.rows, self.jackets = src.pop()
            self._recount()

    def rename(self, uid, value):
        return bool(self.rename_many([uid], [value]))

    def rename_many(self, ids, values):
        """ids の歌詞を values へ、1回ぶんの操作で替える。替えた数を返す。

        絵は歌詞の文字に付いているので、その文字が1つも残らなくなるときだけ
        新しい文字へ移す(入れ替えも、替える前の対応から引く)。"""
        ids, values = list(ids), list(values)
        if len(ids) != len(values):
            raise ValueError("%d 行ぶんの歌詞が要ります。" % len(ids))
        change = {}
        for i, (uid, value) in enumerate(zip(ids, values), 1):
            try:
                value = checked(value)
            except ValueError as ex:
                if len(ids) == 1:
                    raise
                raise ValueError("%d 行目: %s" % (i, ex)) from None
            if self.by_id[uid].text != value:
                change[uid] = value
        if not change:
            return 0
        self._keep()
        moving = Counter(self.by_id[uid].text for uid in change)
        new = self.jackets.copy()
        gone = {t for t, n in moving.items() if self.count[t] == n}
        for text in gone:
            new.set_image(text, "")
        for uid, value in change.items():
            old = self.by_id[uid].text
            image = self.jackets.image_for(old)
            # 行き先の歌詞がほかの行にもあるなら、そちらの絵(無し)に合わせる。
            if (image and value and self.count[value] <= moving[value]
                    and old in gone and not new.image_for(value)):
                new.set_image(value, image)
        self.rows = [r._replace(text=change[r.uid]) if r.uid in change else r
                     for r in self.rows]
        self.jackets = new
        self._recount()
        return len(change)

    def add(self, line, value):
        """line(0 始まり)の直前に足す。足した行の uid を返す。"""
        value = checked(value)
        section = self.section_at(line)
        if section is None:
            raise ValueError("#START から #END の間の行を指定してください。")
        self._keep()
        row = Row(self._next, line, section, value, "")
        self._next -= 1
        self.rows = list(self.rows)
        # 同じ行の直前へいくつも足したら、足した順に並ぶ。
        at = bisect_left([(r.line, r.uid >= 0) for r in self.rows], (line, True))
        self.rows.insert(at, row)
        self._recount()
        return row.uid

    def remove(self, ids):
        ids = set(ids) & set(self.by_id)
        if not ids:
            return False
        self._keep()
        before = self.count
        self.rows = [r for r in self.rows if r.uid not in ids]
        self._recount()
        for text in before.keys() - self.count.keys():
            self.jackets.set_image(text, "")
        return True

    def assign(self, ids, path):
        """選んだ歌詞の絵を付ける(空なら外す)。変わったら True。"""
        new = self.jackets.copy()
        for uid in ids:
            new.set_image(self.by_id[uid].text, path)
        return self._put(new)

    def set_base(self, path):
        new = self.jackets.copy()
        new.set_base(path)
        return self._put(new)

    def _put(self, new):
        if new == self.jackets:
            return False
        self._keep()
        self.jackets = new
        return True

    # ---- 譜面へ ---------------------------------------------------------
    def edits(self):
        """直す行だけを [(行, 新しい行のリスト)] で、**下から**返す。"""
        add = defaultdict(list)
        for r in self.rows:
            if r.uid < 0:
                add[r.line].append("#LYRIC" + (" " + r.text if r.text else ""))
        fix = {}
        for r in self.initial:
            now = self.by_id.get(r.uid)
            if now is None or now.text != r.text:
                fix[r.line] = rewrite(self.lines[r.line], now.text if now else None)
        out = []
        for line in sorted(set(fix) | set(add), reverse=True):
            val = fix.get(line, self.lines[line])
            out.append((line, add[line] + ([] if val is None else [val])))
        return out

    def edits_for(self, live):
        """合作で、開いている間に本文が live へ進んでいたときの edits()。

        直す行の行き先がはっきりするときだけ移す。ほかの人が同じ歌詞を
        触っていたら ValueError(下書きは残る)。"""
        if live == self.source:
            return self.edits()
        clash = ValueError("ほかの人が同じ所を書き換えました。一覧を開き直してください。")
        now = Draft(live, self.original)
        if ([r.section for r in self.initial] != [r.section for r in now.rows]
                or self.sections != now.sections):
            raise clash
        a, b = self.lines, now.lines
        n = min(len(a), len(b))
        head = next((i for i in range(n) if a[i] != b[i]), n)
        tail = next((i for i in range(n - head) if a[-1 - i] != b[-1 - i]), n - head)
        lyric = {x.line: y.line for x, y in zip(self.initial, now.rows)}
        out = []
        for line, rows in self.edits():
            if line in lyric:
                to = lyric[line]
            elif line < head or len(a) == len(b):
                to = line
            elif line >= len(a) - tail:
                to = line + len(b) - len(a)
            else:
                raise clash
            if a[line] != b[to] or (out and to >= out[-1][0]):
                raise clash
            out.append((to, rows))
        return out

    def result(self):
        """反映したあとの本文(確かめ用)。"""
        rows = list(self.lines)
        for line, new in self.edits():
            rows[line:line + 1] = new
        return "\n".join(rows)
