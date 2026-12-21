"""譜面分岐を作る(命令パネルの「譜面分岐」→〔作成〕)。

選んだ小節(共通の所)を、#BRANCHSTART … #N … #E … #M … #BRANCHEND で囲んで
3つの系統に分ける。本文の文字だけを扱う純粋な関数で、窓は dialogs/branch_dialog。

友達の第33版(editextra/editor_branch_text)を参考に、Neo の作りで書き直したもの。
"""
from __future__ import annotations

import re

from neotja import note_edit

#: 系統の並び(本文に書く順)と表示名。
ROUTES = (("N", "普通"), ("E", "玄人"), ("M", "達人"))

#: 分岐条件。(表示名, 種類, 単位, 玄人の既定, 達人の既定)。
#: 種類が "N"/"E"/"M" のものは強制分岐(条件を見ずにその系統で流す)。
CONDITIONS = (
    ("精度", "p", "%", "70", "90"),
    ("連打数", "r", "打", "10", "20"),
    ("スコア", "s", "点", "500000", "800000"),
    ("強制分岐（普通）", "N", "", "", ""),
    ("強制分岐（玄人）", "E", "", "", ""),
    ("強制分岐（達人）", "M", "", "", ""),
)

#: 強制分岐の書き方。負の数は必ず満たし、101 は精度では届かない
#: (tja_analyzer._pick_branch と同じ読み方)。
_FORCED = {"N": "p,101,102", "E": "p,-1,101", "M": "p,-2,-1"}

_NUM = re.compile(r"^-?\d+(\.\d+)?$")


def condition_text(kind, x="", y=""):
    """#BRANCHSTART の引数。読めない数なら ValueError。"""
    if kind in _FORCED:
        return _FORCED[kind]
    x, y = str(x).strip(), str(y).strip()
    if not _NUM.match(x) or not _NUM.match(y):
        raise ValueError("玄人と達人のしきい値を数字で入れてください。")
    if float(x) > float(y):
        raise ValueError("達人のしきい値は玄人以上にしてください。")
    return "%s,%s,%s" % (kind, x, y)


def _note_part(line):
    """行の音符の部分(命令・コメント行は空)。"""
    if note_edit._command_name(line) is not None:
        return ""
    return line.split("//", 1)[0]


def _blank(chunk):
    """音符だけを 0 にした写し(命令・改行・カンマはそのまま。時間が変わらない)。"""
    out = []
    for line in chunk.split("\n"):
        code = _note_part(line)
        if code:
            rest = line[len(code):]
            code = re.sub(r"[1-9A-Za-z]", "0", code)
            line = code + rest
        out.append(line)
    return "\n".join(out)


def _notes_of(s):
    return "".join(_note_part(line) for line in s.split("\n"))


def _open_long_after(s, open_):
    """s の音符を順に見て、連打・風船が開いたままかを返す。"""
    for ch in _notes_of(s):
        if ch in "5679":
            open_ = True
        elif ch == "8":
            open_ = False
    return open_


def make_branch(text, course_range, spans, m0, m1, kind, x="", y="",
                copy=("N", "E", "M"), section=False):
    """小節 m0〜m1(spans の番号、0始まり)を分岐にした本文を返す。

    戻り値 (新しい本文, 差し込んだ部分)。できないときは ValueError(理由)。
    copy に入っている系統には今の音符を写し、入っていない系統は空の小節
    (命令は残す)にする。"""
    cond = condition_text(kind, x, y)
    if not spans:
        raise ValueError("小節が見つかりません。")
    if m1 < m0:
        m0, m1 = m1, m0
    if m0 < 0 or m1 >= len(spans):
        raise ValueError("範囲が譜面の外です。")
    body = note_edit.course_body_span(text, course_range)
    if body is None:
        raise ValueError("編集するコースが見つかりません。")
    start, end = spans[m0][0], spans[m1][1]
    chunk = text[start:end]
    if not chunk.rstrip().endswith(","):
        raise ValueError("最後の小節が「,」で閉じていません。")
    # すでにある分岐の中・分岐をまたぐ範囲は作らない。
    state = None
    for line in text[body[0]:start].split("\n"):
        got = note_edit._branch_of_line(line)
        if got is not False:
            state = got
    if state is not None:
        raise ValueError("選んだ小節は、すでにある分岐の中です。")
    for line in chunk.split("\n"):
        if note_edit._branch_of_line(line) is not False:
            raise ValueError("選んだ範囲に、すでにある分岐がかかっています。")
    # 連打・風船が範囲の境目をまたいでいたら作らない(片方の系統で閉じなくなる)。
    before = "".join(text[s:e] for s, e in spans[:m0])
    if _open_long_after(before, False):
        raise ValueError("連打か風船が、範囲の始まりをまたいでいます。")
    if _open_long_after(chunk, False):
        raise ValueError("連打か風船が、範囲の終わりをまたいでいます。")

    if not chunk.endswith("\n"):
        chunk += "\n"
    parts = []
    if section:
        parts.append("#SECTION\n")
    parts.append("#BRANCHSTART %s\n" % cond)
    for key, _name in ROUTES:
        parts.append("#%s\n" % key)
        parts.append(chunk if key in copy else _blank(chunk))
    parts.append("#BRANCHEND\n")
    block = "".join(parts)
    new = text[:start] + block + text[end:]

    # BALLOON: は系統ごとに頭から数える(Neo の解析・TJAPlayer3 系と同じ。
    # 流していない系統の風船は数えない)。3つとも写せばどの系統も同じ並びに
    # なるので BALLOON: はそのまま。どれも写さなければ範囲の打数を抜く。
    # 一部だけ写すと系統ごとに並びが変わり、BALLOON: 1行では書けない。
    k = sum(1 for ch in _notes_of(chunk) if ch in "79")
    n = sum(1 for key, _n in ROUTES if key in copy)
    if k and 0 < n < len(ROUTES):
        raise ValueError("風船・くす玉のある範囲は、3つとも写すか、どれも写さないでください。")
    if k and n == 0:
        idx = sum(1 for ch in _notes_of(text[body[0]:start]) if ch in "79")
        vals = note_edit.balloon_values(text, course_range)
        del vals[idx:idx + k]
        new = note_edit.set_balloon_values(new, course_range, vals)
    return new, block
