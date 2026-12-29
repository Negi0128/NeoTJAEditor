"""小節(カンマ区切り)単位の編集。純ロジック(Qt非依存)。

TJA の「1小節」はカンマで区切られたひとかたまり(複数行や #BPMCHANGE 等の
コマンド行を含みうる)。ここではカーソル位置が属する小節の文字範囲を求め、
複製・削除・空小節挿入・前後入れ替えを「1回の置換(start, end, 置換文字列,
置換後カーソル位置)」として返す。main_window はそれを QTextCursor で適用する
だけなので、Undo は1操作にまとまる。

範囲は必ず #START..#END の本文内に収まる。本文の外(ヘッダ等)にカーソルが
あるときは各操作 None を返す(= 何もしない)。
"""


def _body_span(text, pos):
    """pos が属する #START..#END 本文の文字範囲 (body_start, body_end) を返す。
    body_start は #START 行の次の行頭、body_end は #END 行の行頭。本文外なら None。"""
    n = len(text)
    pos = max(0, min(pos, n))
    # 行ごとの開始オフセットと内容。
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    # pos が属する行 index。
    cur_line = 0
    for i in range(len(starts)):
        if starts[i] <= pos:
            cur_line = i
        else:
            break

    def line_text(i):
        a = starts[i]
        b = starts[i + 1] - 1 if i + 1 < len(starts) else n
        return text[a:b]

    # cur_line より前(含む)で最後の #START、その後 pos までに #END が無いこと。
    start_line = None
    for i in range(cur_line, -1, -1):
        s = line_text(i).split("//")[0].strip()
        if s.startswith("#END"):
            return None   # 直近の指令が #END → 本文の外
        if s.startswith("#START"):
            start_line = i
            break
    if start_line is None:
        return None
    # start_line 以降で最初の #END。
    end_line = None
    for i in range(start_line + 1, len(starts)):
        s = line_text(i).split("//")[0].strip()
        if s.startswith("#END"):
            end_line = i
            break
    if end_line is None or cur_line >= end_line:
        return None
    body_start = starts[start_line + 1] if start_line + 1 < len(starts) else n
    body_end = starts[end_line]
    return (body_start, body_end)


def measure_span(text, pos):
    """pos が属する小節(カンマ区切り)の範囲 (a, b) を返す。本文外なら None。

    各小節は「末尾の改行まで」を含む形にそろえる(先頭ではなく末尾に改行を
    付ける)。こうすると全小節が対称になり、複製/削除/入れ替えで改行が
    ずれたり空行が残ったりしない。a は直前小節の末尾改行の次、b は自分の
    末尾カンマ(+その直後の改行1つ)の次。いずれも本文内にクランプ。"""
    body = _body_span(text, pos)
    if body is None:
        return None
    pos = max(body[0], min(pos, body[1]))
    return _find(_spans(text, body), pos)[1]


def _spans(text, body):
    """本文の小節を順に [(a, b, 属する最後の位置)] で返す。

    区切りの数え方は作譜ペインと同じ(note_edit.measure_spans)。命令の引数
    (`#BRANCHSTART p,60,80`)やコメントの中のカンマは区切りにしない。
    カンマの後ろにコメントだけが続く行は、その行の終わりまでを自分のものにする。"""
    from neotja.note_edit import measure_spans
    bend = body[1]
    out = []
    a = body[0]
    for _a, b in measure_spans(text, body, level=None):
        if b <= a:
            continue
        end = b - 1 if text[b - 1] == "\n" else b
        if text[end - 1:end] != ",":
            break                         # カンマの無い最後の塊
        last = end - 1
        if end == b:
            eol = text.find("\n", b, bend)
            stop = bend if eol < 0 else eol
            rest = text[b:stop].strip()
            if not rest or rest.startswith("//"):
                b = stop if eol < 0 else eol + 1
                last = stop if rest else last
        out.append((a, b, last))
        a = b
    out.append((a, bend, bend))
    return out


def _find(spans, pos):
    """pos が属する小節の (何番目, (a, b))。"""
    for i, (a, b, last) in enumerate(spans):
        if pos <= last:
            return i, (a, b)
    return len(spans) - 1, spans[-1][:2]


def _slot_count(chunk):
    """小節テキスト内のノーツ枠数(コマンド行を除く数字の総数)。空小節挿入時の
    分解能合わせに使う。0 なら 4 を返す。"""
    count = 0
    for line in chunk.split("\n"):
        s = line.split("//")[0]
        if s.strip().startswith("#"):
            continue
        for c in s:
            if c in "0123456789":
                count += 1
    return count or 4


def op_duplicate(text, pos):
    span = measure_span(text, pos)
    if span is None:
        return None
    a, b = span
    chunk = text[a:b]
    # chunk は末尾に改行を含む(最終小節など含まないこともある)。含まなければ
    # 足して、複製が行として分離するようにする。
    insert = chunk if chunk.endswith("\n") else chunk + "\n"
    cursor = b + len(insert)
    return (b, b, insert, cursor)


def op_delete(text, pos):
    span = measure_span(text, pos)
    if span is None:
        return None
    a, b = span
    return (a, b, "", a)


def op_insert_after(text, pos):
    span = measure_span(text, pos)
    if span is None:
        return None
    a, b = span
    slots = _slot_count(text[a:b])
    insert = ("0" * slots) + ",\n"
    cursor = b   # 挿入した空小節の行頭
    return (b, b, insert, cursor)


def op_move(text, pos, direction):
    """direction: "up"=前の小節と入れ替え / "down"=次の小節と入れ替え。"""
    body = _body_span(text, pos)
    if body is None:
        return None
    spans = _spans(text, body)
    i, (a, b) = _find(spans, max(body[0], min(pos, body[1])))
    j = i + 1 if direction == "down" else i - 1
    if j < 0 or j >= len(spans) or spans[j][0] == spans[j][1]:
        return None                       # 入れ替える相手が無い
    c, d, _last = spans[j]
    if direction == "down":
        return (a, d, text[c:d] + text[a:b], a + (d - c))
    return (c, b, text[a:b] + text[c:d], c)


def balloon_change(text, op, pos, arg=None):
    """小節の操作に合わせて直した BALLOON: の値。直さなくてよければ None。

    戻り値は (コースの行の範囲, 値の並び)。空の小節の挿入では変わらない。"""
    from neotja import note_edit
    body = _body_span(text, pos)
    if body is None or op not in ("dup", "del", "move"):
        return None
    rng = (text.count("\n", 0, body[0]), text.count("\n", 0, body[1]) + 1)
    spans = _spans(text, body)
    i, (a, b) = _find(spans, max(body[0], min(pos, body[1])))
    j = i if op != "move" else (i + 1 if arg == "down" else i - 1)
    if not 0 <= j < len(spans):
        return None
    lo, hi = min(i, j), max(i, j)

    def count(p, q):
        return sum(note_edit._measure_notes(text, s).count(k)
                   for s in note_edit.measure_spans(text, body, level=None)
                   if p <= s[0] < q for k in "79")
    n0 = count(body[0], spans[lo][0])
    n1 = count(spans[lo][0], spans[lo][1])
    vals = note_edit.balloon_values(text, rng)
    if not n1 and not (hi != lo and count(spans[hi][0], spans[hi][1])):
        return None
    if n0 >= len(vals):
        return None                       # 値が書いていない所
    new = list(vals)
    if op == "del":
        del new[n0:n0 + n1]
    else:
        n2 = n1 if op == "dup" else count(spans[hi][0], spans[hi][1])
        need = n0 + (n1 if op == "dup" else n1 + n2)
        new += ["0"] * (need - len(new))  # 足りないぶんは 0 打(解析側と同じ)
        if op == "dup":
            new[n0 + n1:n0 + n1] = new[n0:n0 + n1]
        else:
            new[n0:n0 + n1 + n2] = new[n0 + n1:n0 + n1 + n2] + new[n0:n0 + n1]
    return None if new == vals else (rng, new)
