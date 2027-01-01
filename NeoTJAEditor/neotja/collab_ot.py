"""合作の「同時に書く」ための土台(利用者の指定 2026-12-22)。

ペン1本(collab.py の元の作り)では書く人が常に1人なので、差し替えを
届いた順に当てるだけでずれなかった。同時に書くと、AさんとBさんが
**同じ本文を見て**別々に差し替えを作るので、後から当てる方の位置が
ずれる。そこで **ホストが順番を決める**(ホストの本文が正):

    ゲスト: 差し替えを作る → 手元に当てる → 「rev 番の本文に対して」と
            添えてホストへ。返事(ack)が来るまで次のぶんは溜めておく。
    ホスト: 届いた差し替えを、それより後にホストが当てたぶんに合わせて
            ずらし(transform)、当てて、番号を1つ進めて全員へ配る。
    ゲスト: 他人の差し替えが届いたら、まだ返事の来ていない自分のぶんと
            互いにずらし合ってから当てる。

1つの差し替えは (位置, 消す数, 入れる文字)。小節ごとの保護(3秒)があるので
同じ所を2人が同時に触ることはまずないが、起きても本文は壊れない
(両方の文字が残る)ようにしてある。
"""
from __future__ import annotations

import re

#: 1つの差し替え(操作)は本文の頭から終わりまでを並べたもの:
#:   正の数 n = n 文字そのまま / 文字列 = そこへ入れる / 負の数 -n = n 文字消す
#: 本文の長さぶんを必ず覆う(そうでないと ずらしの計算が合わない)。


def _push(out, c):
    """隣と同じ種類ならまとめる。"""
    if c == 0 or c == "":
        return
    if out:
        last = out[-1]
        if isinstance(c, str) and isinstance(last, str):
            out[-1] = last + c
            return
        if isinstance(c, int) and isinstance(last, int) and (c > 0) == (last > 0):
            out[-1] = last + c
            return
    out.append(c)


def from_edit(length, pos, rm, ins):
    """「pos から rm 文字を消して ins を入れる」を操作にする。length は前の長さ。"""
    pos = max(0, min(int(pos), length))
    rm = max(0, min(int(rm), length - pos))
    out = []
    _push(out, pos)
    _push(out, -rm)
    _push(out, ins)
    _push(out, length - pos - rm)
    return out


def base_length(op):
    return sum(abs(c) for c in op if isinstance(c, int))


def apply(text, op):
    if base_length(op) != len(text):
        raise ValueError("操作の長さが本文と合いません")
    out, i = [], 0
    for c in op:
        if isinstance(c, str):
            out.append(c)
        elif c > 0:
            out.append(text[i:i + c])
            i += c
        else:
            i -= c
    return "".join(out)


def apply_all(text, ops):
    for op in ops:
        text = apply(text, op)
    return text


def to_edits(op):
    """操作を、前から順に当てる (pos, rm, ins) の並びにする(画面の本文用)。"""
    edits, pos = [], 0
    for c in op:
        if isinstance(c, str):
            edits.append((pos, 0, c))
            pos += len(c)
        elif c > 0:
            pos += c
        else:
            edits.append((pos, -c, ""))
    return edits


def transform(a, b):
    """同じ本文に対する a と b から (a', b') を作る。
    apply(apply(t, a), b') == apply(apply(t, b), a')。同じ位置の挿入は a が前。"""
    a1, b1 = [], []
    ia, ib = iter(a), iter(b)
    x, y = next(ia, None), next(ib, None)
    while x is not None or y is not None:
        if isinstance(x, str):
            _push(a1, x)
            _push(b1, len(x))
            x = next(ia, None)
            continue
        if isinstance(y, str):
            _push(a1, len(y))
            _push(b1, y)
            y = next(ib, None)
            continue
        if x is None or y is None:
            raise ValueError("長さの合わない操作です")
        if x > 0 and y > 0:
            n = min(x, y)
            _push(a1, n)
            _push(b1, n)
            x, y = x - n, y - n
        elif x < 0 and y < 0:
            n = min(-x, -y)
            x, y = x + n, y + n
        elif x < 0 < y:
            n = min(-x, y)
            _push(a1, -n)
            x, y = x + n, y - n
        else:                       # x > 0 > y
            n = min(x, -y)
            _push(b1, -n)
            x, y = x - n, y + n
        if x == 0:
            x = next(ia, None)
        if y == 0:
            y = next(ib, None)
    return a1, b1


def transform_list(ops, other):
    """ops(順に当てる並び)と other を互いにずらす。ops が前。
    返り値: (other のあとに当てる ops', ops のあとに当てる other')"""
    out = []
    for op in ops:
        op2, other = transform(op, other)
        out.append(op2)
    return out, other


def _rev_transform(mine, other):
    """other(先に順番の付いたもの)を前、mine(並び)を後ろにしてずらす。
    返り値: (mine のあとに当てる other', other のあとに当てる mine')"""
    out = []
    for op in mine:
        other2, op2 = transform(other, op)
        out.append(op2)
        other = other2
    return other, out


class Server:
    """ホスト側の順番係。本文(text)と、当てた差し替えの記録を持つ。"""

    def __init__(self, text=""):
        self.text = text
        self.rev = 0
        self.log = []               # [(rev, 書いた人, [ops])]

    def local(self, ops, who=""):
        """ホスト自身が書いた(本文はもう変わっている前提で記録だけ)。"""
        self.rev += 1
        self.log.append((self.rev, who, list(ops)))
        self._trim()
        return self.rev

    def receive(self, ops, base, who):
        """ゲストの ops(base 番の本文に対するもの)をずらして当てる。
        返り値: (当てた ops, 新しい rev)。古すぎて合わせられなければ None。"""
        if base > self.rev:
            return None
        later = [e for e in self.log if e[0] > base]
        if len(later) != self.rev - base:
            return None             # 記録が足りない(古すぎる)→ 丸ごと送り直し
        ops = [list(o) for o in ops]
        for _rev, _who, other_ops in later:
            for other in other_ops:
                # 先に順番の付いた other が前、届いたばかりの ops が後ろ。
                _other2, ops = _rev_transform(ops, other)
        self.text = apply_all(self.text, ops)
        self.rev += 1
        self.log.append((self.rev, who, ops))
        self._trim()
        return ops, self.rev

    def _trim(self, keep=2000):
        if len(self.log) > keep:
            del self.log[:len(self.log) - keep]


class Client:
    """ゲスト側。返事待ち(outstanding)と溜め(buffer)を持つ。"""

    def __init__(self, text="", rev=0):
        self.text = text
        self.rev = rev
        self.outstanding = None     # 送って返事待ちの [ops]
        self.buffer = []            # 返事待ちのあいだに書いたぶん

    def reset(self, text, rev):
        self.text, self.rev = text, rev
        self.outstanding, self.buffer = None, []

    def local(self, op):
        """自分が書いた(手元はもう変わっている)。送るものがあれば (ops, base)。"""
        self.text = apply(self.text, op)
        if self.outstanding is None:
            self.outstanding = [list(op)]
            return list(self.outstanding), self.rev
        self.buffer.append(list(op))
        return None

    def ack(self, rev):
        """自分のぶんが当たった。次に送るものがあれば (ops, base)。"""
        self.rev = rev
        self.outstanding = None
        if self.buffer:
            self.outstanding, self.buffer = self.buffer, []
            return list(self.outstanding), self.rev
        return None

    def remote(self, ops, rev):
        """他人のぶんが届いた。手元に当てる ops を返す。"""
        out = []
        for op in ops:
            op = list(op)
            # ホストで順番が付いた op が前、まだ届いていない自分のぶんが後ろ。
            if self.outstanding:
                op, self.outstanding = _rev_transform(self.outstanding, op)
            if self.buffer:
                op, self.buffer = _rev_transform(self.buffer, op)
            out.append(op)
        self.text = apply_all(self.text, out)
        self.rev = rev
        return out


# ----------------------------------------------------------------------
# 小節の住所(保護・担当で使う)
# ----------------------------------------------------------------------
_COURSE_RE = re.compile(r"^\s*COURSE\s*:\s*(.*?)\s*$", re.I)


def measure_index(text):
    """本文の各行が、どのコースの何小節目か。

    戻り: [(course, measure) or None] を行ごとに。course は COURSE: の値
    (無ければ "")、measure は 1 始まり。#START〜#END の外は None。
    分岐(#N/#E/#M)は Neo の小節番号と同じく1回ぶんで数える。
    """
    return list(_measure_rows(text))


#: 直前に数えた本文と答え。1回の書き込みで同じ本文を2〜3回聞かれるため。
_rows_memo = ("", (None,))


def _measure_rows(text):
    """measure_index の中身。書き換えない約束で、覚えてあるものを返す。

    書くたびに譜面の頭から数えるので、行の大半を占める音符の行を先に
    見分けて、文字の変換や正規表現を通さない(実測 2026-12-30: 2.8 万行で
    43ms かかっていた)。"""
    global _rows_memo
    if _rows_memo[0] == text:
        return _rows_memo[1]
    out = []
    add = out.append
    course = ""
    inside = False
    count = 0
    branch_base = branch_max = 0
    in_branch = False
    key = None                 # いまの小節の住所(count が動いたら作り直す)
    for line in text.split("\n"):
        if inside and "#" not in line:
            if key is None:
                key = (course, count + 1)
            add(key)
            if "," in line:
                n = line.partition("//")[0].count(",")
                if n:
                    count += n
                    key = None
            continue
        body = line.partition("//")[0]
        head = body.strip()
        if not inside:
            m = _COURSE_RE.match(body) if ":" in body else None
            if m:
                course = m.group(1)
            elif head[:6].upper() == "#START":
                inside, count, key = True, 0, None
            add(None)
            continue
        up = head.upper()
        if up.startswith("#START"):
            count, key = 0, None
            add(None)
            continue
        if up.startswith("#END"):
            inside = False
            add(None)
            continue
        if up.startswith("#BRANCHSTART"):
            in_branch = True
            branch_base = branch_max = count
        elif up.startswith("#BRANCHEND"):
            in_branch = False
            count, key = max(count, branch_max), None
        elif in_branch and up in ("#N", "#E", "#M"):
            branch_max = max(branch_max, count)
            count, key = branch_base, None
        if key is None:
            key = (course, count + 1)
        add(key)
        if not head.startswith("#"):
            n = body.count(",")
            if n:
                count += n
                key = None
    out = tuple(out)
    _rows_memo = (text, out)
    return out


def measures_touched(text, pos, rm):
    """text の [pos, pos+rm] にかかる小節の住所の集合。"""
    idx = _measure_rows(text)
    a = text.count("\n", 0, max(0, pos))
    b = text.count("\n", 0, max(0, min(len(text), pos + rm)))
    return {k for k in idx[a:b + 1] if k is not None}


# ----------------------------------------------------------------------
# 自分の操作だけを元に戻す(利用者の指定 2026-12-22)
# ----------------------------------------------------------------------
def invert(op, text):
    """op を当てる前の本文 text から、op を打ち消す操作を作る。

    1か所では必ず「消してから入れる」順にする。逆だと、ほかの人が同じ所へ
    足した小節の手前に字が入り、小節の途中で切れる(実測 2026-12-27:
    「0000,」の頭に置いた音符を戻すと「00,」と「000,」に割れた)。"""
    out, i, cut, put = [], 0, 0, ""
    for c in op:
        if isinstance(c, str):
            cut += len(c)
        elif c > 0:
            _push(out, -cut)
            _push(out, put)
            cut, put = 0, ""
            _push(out, c)
            i += c
        else:
            put += text[i:i - c]
            i -= c
    _push(out, -cut)
    _push(out, put)
    return out


def _removed(ops):
    """並びが消す字の数。"""
    return sum(-c for op in ops for c in op if not isinstance(c, str) and c < 0)


class UndoHistory:
    """自分の書き換えだけを積む。他人の書き換えが来たら、積んだものを
    それに合わせてずらす(戻すとき他人のぶんを消さないように)。

    1つの塊(group)は「前から順に当てる打ち消しの並び」。続けて打った
    ぶん(MERGE_SEC 以内)は1つの塊にまとめ、Ctrl+Z 1回で戻す。

    **一番上の塊はいまの本文に、その下は上を戻したあとの本文に当てる形で持つ。**
    全部をいまの本文に合わせて持つと、置いて消した音符を2回戻したときに
    字が余る(「0000,」が「01000,」になった 2026-12-27)。"""

    MERGE_SEC = 1.0
    LIMIT = 300

    def __init__(self):
        self.undo = []
        self.redo = []
        self.mode = "normal"        # "normal" / "undo" / "redo"(いま当てているもの)
        self.lost = False           # begin が、相手に書き直されていて戻せなかった
        self._size = {"undo": [], "redo": []}   # 塊ごとの、積んだときに消す字の数
        self._new_group = True
        self._last_t = -9.0

    def clear(self):
        self.undo, self.redo = [], []
        self._size = {"undo": [], "redo": []}

    @staticmethod
    def _slide(stack, op):
        """op が本文に当たった。上から順に、残りを通しながらずらす。"""
        for i in range(len(stack) - 1, -1, -1):
            stack[i], op = transform_list(stack[i], op)

    def _put(self, name, inv, merge):
        stack, size = getattr(self, name), self._size[name]
        if merge:
            stack[-1] = [inv] + stack[-1]
            size[-1] = size[-1] + _removed([inv])
        else:
            stack.append([inv])
            size.append(_removed([inv]))
        del stack[:-self.LIMIT], size[:-self.LIMIT]

    def record(self, op, before, now=0.0):
        """自分が op を当てた(before はその前の本文)。"""
        inv = invert(op, before)
        if self.mode == "normal":
            merge = bool(not self._new_group and self.undo
                         and now - self._last_t <= self.MERGE_SEC)
            self._last_t = now
            self._new_group = False
            self.redo, self._size["redo"] = [], []
            self._put("undo", inv, merge)
            return
        # 戻している/やり直している最中: 反対側の山へ積む(1回ぶんで1つ)。
        name = "redo" if self.mode == "undo" else "undo"
        self._put(name, inv, not self._new_group and bool(getattr(self, name)))
        self._new_group = False

    def remote(self, op):
        """他人の op が当たった。"""
        self._slide(self.undo, op)
        self._slide(self.redo, op)

    def begin(self, mode, text=None):
        """mode = "undo" / "redo" の1回ぶんを始める。当てる塊を返す(無ければ None)。

        戻す所を相手が書き直していたら、当てると字が余って小節がずれる。
        text(いまの本文)があれば、その塊は当てずに捨てて lost を立てる。"""
        self.lost = False
        src = self.undo if mode == "undo" else self.redo
        if not src:
            return None
        group, size = src.pop(), self._size[mode].pop()
        if text is not None and _removed(group) < size:
            self.lost = True
            self._slide_back(src, group, text)  # 捨てたぶんを、下の塊からも外す
            return None
        self.mode = mode
        self._new_group = True
        return group

    def _slide_back(self, stack, group, text):
        backs = []
        for op in group:
            backs.append(invert(op, text))
            text = apply(text, op)
        for op in reversed(backs):
            self._slide(stack, op)

    def end(self):
        self.mode = "normal"
        self._new_group = True

# ----------------------------------------------------------------------
# 「詳細編集」の許可が要る書き換えか(利用者の指定 2026-12-23)
# ----------------------------------------------------------------------
#: 許可が無くても置ける命令。HS・ゴーゴー・小節線の表示。
FREE_COMMANDS = ("#SCROLL", "#GOGOSTART", "#GOGOEND", "#BARLINEOFF", "#BARLINEON")


def _kept(lines):
    """行の並びから、許可の無い人が変えてはいけないものだけを抜き出す。

    音符・HS・ゴーゴー・小節線の表示・風船の打数・空行は捨て、小節の区切り
    「,」とほかの命令・見出し・コメントを残す。1行ごとに決まるので、変わった
    行だけを比べればよい。"""
    out = []
    for line in lines:
        body, slash, note = line.partition("//")
        head = body.strip()
        up = head.upper()
        if head.startswith("#"):
            if up.split(None, 1)[0] not in FREE_COMMANDS:
                out.append(head)
        elif ":" in head:
            if not up.startswith("BALLOON"):
                out.append(head)
        else:
            # 音符の行。音符として読まない文字(ありえない字)は残す。
            out.extend(ch for ch in head if not (ch.isascii() and ch.isalnum())
                       and not ch.isspace())
        if slash:
            out.append(slash + note.strip())
    return out


def needs_permission(before, after):
    """before → after が、詳細編集の許可の要る書き換えなら True。"""
    a, b = before.split("\n"), after.split("\n")
    i, n = 0, min(len(a), len(b))
    while i < n and a[i] == b[i]:
        i += 1
    j = 0
    while j < n - i and a[-1 - j] == b[-1 - j]:
        j += 1
    return _kept(a[i:len(a) - j]) != _kept(b[i:len(b) - j])
