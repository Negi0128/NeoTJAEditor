"""「難易度を追加」で、既存のコースから BPM・拍子などの命令だけを写す
(利用者の要望 2026-12-10。表譜面をもとに裏譜面を作るときなど)。

元のコースの #START〜#END の中身から、小節の区切りと時間に効く命令だけを
残し、音符は全部 0 にする。Qt を使わない計算だけ。

- いつも写す: #BPMCHANGE / #MEASURE / #DELAY(#DELAY も時間を変えるので、
  外すと譜面がずれる)
- 任意で写す: #SCROLL / ゴーゴー(#GOGOSTART #GOGOEND)/ 小節線の表示
  (#BARLINEOFF #BARLINEON)(利用者の指定 2026-12-10)
- 写さない: 分岐・歌詞などの命令、連打・風船
  (音符と一緒に 0 になる)
- 分岐があるときは、ひとつの系統(既定は達人 #M)の流れだけを写す。
  系統ごとに小節の並びが違うことがあるため。
- 小節の途中に命令がある小節は、その位置を保つため元の桁数のまま 0 を
  並べる。途中に命令が無い小節は `0,` にする。
"""

#: いつも写す命令。
TIME_COMMANDS = ("#BPMCHANGE", "#MEASURE", "#DELAY")
#: 任意で写す命令。
SCROLL_COMMAND = "#SCROLL"
GOGO_COMMANDS = ("#GOGOSTART", "#GOGOEND")
BARLINE_COMMANDS = ("#BARLINEOFF", "#BARLINEON")
#: 分岐の命令。
_BRANCH_MARKS = {"#N": "N", "#E": "E", "#M": "M"}


def _command_name(s):
    return s.split()[0].upper() if s else ""


def skeleton_lines(body, include_scroll=False, branch="M",
                   include_gogo=False, include_barline=False):
    """元のコースの本文(#START と #END の間の文字列)から、写す行の並びを作る。"""
    keep = set(TIME_COMMANDS)
    if include_scroll:
        keep.add(SCROLL_COMMAND)
    if include_gogo:
        keep.update(GOGO_COMMANDS)
    if include_barline:
        keep.update(BARLINE_COMMANDS)
    out = []
    # 作りかけの小節: [("n", 数) | ("c", 命令の行)]
    cur = []
    in_branch = False
    level = None

    def flush_measure():
        notes = sum(v for k, v in cur if k == "n")
        # 先頭(音符より前)の命令は小節の前に出す。途中にあるものは位置を保つ。
        lead = []
        rest = list(cur)
        while rest and rest[0][0] == "c":
            lead.append(rest.pop(0)[1])
        out.extend(lead)
        if not any(k == "c" for k, _v in rest):
            out.append("0," if notes else ",")
        else:
            seg = 0
            for k, v in rest:
                if k == "n":
                    seg += v
                else:
                    out.append("0" * seg)
                    seg = 0
                    out.append(v)
            out.append("0" * seg + ",")
        cur.clear()

    for raw in body.split("\n"):
        s = raw.split("//")[0].strip()
        if not s:
            continue
        if s.startswith("#"):
            name = _command_name(s)
            if name == "#BRANCHSTART":
                in_branch, level = True, None
                continue
            if name == "#BRANCHEND":
                in_branch, level = False, None
                continue
            if name in _BRANCH_MARKS:
                level = _BRANCH_MARKS[name]
                continue
            if in_branch and level != branch:
                continue
            if name in keep:
                cur.append(("c", s))
            continue
        if in_branch and level != branch:
            continue
        for ch in s:
            if ch == ",":
                flush_measure()
            elif not ch.isspace():
                if cur and cur[-1][0] == "n":
                    cur[-1] = ("n", cur[-1][1] + 1)
                else:
                    cur.append(("n", 1))
    # 最後の , のあとに残った命令(#END の手前など)はそのまま置く。
    out.extend(v for k, v in cur if k == "c")
    return out
