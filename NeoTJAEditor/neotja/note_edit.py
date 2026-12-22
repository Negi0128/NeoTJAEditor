"""音符を「小節番号 + スロット番号」で指して書き換える。純ロジック(Qt非依存)。

TJA の音符は連打も風船も例外なく「**ある小節の、あるスロットの1文字**」なので、
グラフィカルな音符入力に必要な操作は結局これ1つに集約できる:

    小節 M のスロット k (分割数 G のとき) に文字 c を書く

画面側はカーソルを「時刻」ではなく (小節, スロット, 分割数) で持てばよく、
時刻との相互変換は小節の開始/終了時刻からの比例計算で済む。

小節の文字範囲の求め方は measure_edit.measure_span と同じ「カンマまで」の
考え方。小節テキストの分解と再構築は measure_math の parse_measure_lines /
convert_notes / render_converted をそのまま使う(命令行を割合位置へ戻す、
コメント・カンマ・インデントを保つ、といった面倒はすべて実装済み)。

書き換えは既存の小節編集(measure_edit)と同じ
    (start, end, 置換文字列, 置換後カーソル位置)
という契約で返す。呼び出し側は QTextCursor で1回置換するだけでよく、Undo も
1操作にまとまる。
"""

from neotja.measure_value import fmt_meter, parse_meter
import bisect
import math

from neotja.measure_math import (DEFAULT_WRAPS, convert_notes, min_len, parse_measure_lines,
                                 render_converted, wrap_width)

# 音符として置ける文字。0 は「消す」。
NOTE_CHARS = "0123456789"

# **エディタで選べる分割ぜんぶ(GRID_CHOICES: 1,2,3,4,6,8,12,16,20,24,32,
# 48,64,96,128,192)の最小公倍数。** どう混ぜても必ず収まる。音の時刻から
# 位置を出すときの丸めにも使う。
GRID_LCM = 1920

# 1小節に書ける文字数の上限。これを超える再分割は要求されても行わない
# (テキストが巨大になるため)。実際に書くのは要る桁数だけ。
#
# 2026-12-19 に 1920 から 262,144 へ上げた(利用者の承認)。BPM をまたいで
# 音符を秒数のまま動かすと、1920 では収まらない小節が出る(例: BPM 997 へ
# 変わる所を越える移動)。上げる前はそれを「上限を超える」で止めていた。
#
# 1920 より前は 256 だった。TJA は1小節を文字列で書くので、16分・20分・24分を
# 同じ小節に混ぜるとその時点で 240 文字になり、そこへ32分を足すには
# lcm(240,32)=480 が要る。256 を超えるので**黙って何も起きず**、キーが
# 効かないように見えていた(利用者の報告 2026-11-07「32分だけ入力が
# 受け付けず、配置することができません」)。48分だけ置けたのは
# lcm(240,48)=240 とたまたま収まるため。
#
# 重さ(実測 200小節・1小節に 20/24/32/128分 を混ぜた最悪の形): 1打あたり
# 3ms 以下。長くなるのは**混ぜた小節だけ**で、ほかの小節は元のまま。
# なお、あとから細かい音符を消しても小節の長さは戻らない(消すのは1文字の
# 書き換えで、割り直しが起きないため)。短くしたいときは「リサイズ」。
MAX_DIVISION = 262144


def _line_starts(text):
    """各行の開始オフセット。

    改行は find で跳ぶ。1文字ずつ回していたころは、1MB の譜面で 1操作あたり
    20ms をここで使っていた(実測 2026-10-03)。"""
    starts = [0]
    app = starts.append
    i = text.find("\n")
    while i >= 0:
        app(i + 1)
        i = text.find("\n", i + 1)
    return starts


def _common_prefix_len(a, b):
    """a と b の先頭から一致している文字数。

    切り出しの比較(C で1回に比べる)で半分ずつ詰める。1文字ずつ Python で
    回すと、28万字の譜面で 1操作あたり 30ms 以上かかっていた(実測 2026-11-14)。"""
    n = min(len(a), len(b))
    if a[:n] == b[:n]:
        return n
    lo, hi = 0, n               # a[:lo] == b[:lo] で、a[:hi] != b[:hi]
    while hi - lo > 32:
        mid = (lo + hi) // 2
        if a[lo:mid] == b[lo:mid]:
            lo = mid
        else:
            hi = mid
    while lo < hi and a[lo] == b[lo]:
        lo += 1
    return lo


def _common_suffix_len(a, b, limit):
    """a と b の末尾から一致している文字数(limit を上限にする)。"""
    la, lb = len(a), len(b)
    n = min(limit, la, lb)
    if n <= 0:
        return 0
    if a[la - n:] == b[lb - n:]:
        return n
    lo, hi = 0, n               # 末尾 lo 字は一致、末尾 hi 字は不一致
    while hi - lo > 32:
        mid = (lo + hi) // 2
        if a[la - mid:la - lo] == b[lb - mid:lb - lo]:
            lo = mid
        else:
            hi = mid
    while lo < hi and a[la - 1 - lo] == b[lb - 1 - lo]:
        lo += 1
    return lo


def text_diff_range(old, new):
    """old → new で変わった所を (p, old_end, new_end) で返す。

    old[:p] == new[:p] で、old[old_end:] == new[new_end:]。先頭の一致を
    いちばん長く取り、残りから末尾の一致を取る(重なりは作らない)。
    同じ本文なら (len, len, len)。"""
    p = _common_prefix_len(old, new)
    s = _common_suffix_len(old, new, min(len(old), len(new)) - p)
    return p, len(old) - s, len(new) - s


# ---------------------------------------------------------------------------
# 本文が少しだけ変わったときに、前の計算を使い回す
# ---------------------------------------------------------------------------
# 作譜の1音は「ある行の中の数文字」しか変えない。小節の範囲・行の頭・
# コースの #START/#END の行番号は、その行が命令でもコメントでもなく、
# 変わった文字にカンマも改行も無ければ、**後ろへずれるだけ**で中身は同じ。
# 28万字の譜面で毎回全部数え直すと、1音あたり 100ms 以上になっていた
# (実測 2026-11-14)。

#: 直前に比べた2つの本文とその結果(同じ組を何度も比べるため)。
_diff_memo = (None, None, None)


def _edit_between(old, new):
    """text_diff_range の結果を、直前の1組だけ覚えておく。"""
    global _diff_memo
    mo, mn, mr = _diff_memo
    if mo is old and mn is new:
        return mr
    r = text_diff_range(old, new)
    _diff_memo = (old, new, r)
    return r


def _line_local_change(old, new, line_forbid=(), piece_forbid="\n"):
    """old → new の変化が**1行の中だけ**なら (p, old_end, new_end) を返す。

    消えた文字と入った文字のどちらにも piece_forbid の字が無く、その行の
    変わる前と後のどちらにも line_forbid の文字列が無いときだけ。そうで
    なければ None(呼び出し側は全部数え直す)。"""
    p, oe, ne = _edit_between(old, new)
    rem = old[p:oe]
    ins = new[p:ne]
    for ch in piece_forbid:
        if ch in rem or ch in ins:
            return None
    if line_forbid:
        ls = old.rfind("\n", 0, p) + 1
        le = old.find("\n", oe)
        if le < 0:
            le = len(old)
        line_old = old[ls:le]
        line_new = new[ls:le + (ne - oe)]
        for f in line_forbid:
            if f in line_old or f in line_new:
                return None
    return p, oe, ne


#: 直前の _line_starts の結果 (本文, 行頭の並び)。
_starts_memo = (None, None)


def _line_starts_cached(text):
    """_line_starts と同じ答え。直前の本文から1行の中だけ変わったなら、
    変わった所より後ろの行頭をずらすだけで済ませる。"""
    global _starts_memo
    mt, ms = _starts_memo
    if mt is text:
        return ms
    starts = None
    if mt is not None:
        if len(mt) == len(text) and mt == text:
            starts = ms
        else:
            ch = _line_local_change(mt, text)
            if ch is not None:
                p, oe, ne = ch
                d = ne - oe
                i = bisect.bisect_right(ms, p)
                starts = ms[:i] + [s + d for s in ms[i:]]
    if starts is None:
        starts = _line_starts(text)
    _starts_memo = (text, starts)
    return starts


def course_body_span(text, course_line_range):
    """course_line_range() が返す (#START行, #END行) を文字オフセットへ。

    戻り値は (body_start, body_end) で、body_start は #START 行の次の行頭、
    body_end は #END 行の行頭。範囲が取れなければ None。"""
    if not course_line_range:
        return None
    start_line, end_line = course_line_range
    starts = _line_starts_cached(text)
    n = len(text)
    # 行番号は1始まり。#START の次の行頭 = starts[start_line]。
    if start_line < 0 or start_line >= len(starts):
        return None
    body_start = starts[start_line]
    body_end = starts[end_line - 1] if 0 <= end_line - 1 < len(starts) else n
    if body_end < body_start:
        return None
    return (body_start, body_end)


# ---------------------------------------------------------------------------
# 譜面分岐(#BRANCHSTART / #N / #E / #M / #BRANCHEND)
# ---------------------------------------------------------------------------
# 分岐は「同じ時間の別案」なので、系統(普通/玄人/達人)ごとに小節が並ぶ。
# プレビューは **選んだ系統だけ** を数える(tja_analyzer.build_preview_timeline)
# ので、作譜ペインの「何小節目」も選んだ系統の中での番号になる。編集する側も
# 同じ数え方にしないと、狙った所と違う小節へ書いてしまう。
#
# そこで measure_spans に系統を渡せるようにして、その系統に属する小節だけを
# 返す。どの系統に属するかの決め方は解析側と同じ:
#   #BRANCHSTART … 次の #N/#E/#M まではどの系統でもない
#   #N / #E / #M  … そこから先はその系統
#   #BRANCHEND    … 共通へ戻る
BRANCH_LEVELS = ("N", "E", "M")
#: 「自動」= 本家と同じく #BRANCHSTART の条件で区間ごとに決まる。どの区間が
#: どの系統になったかは、解析が出す並び(branch_path)で受け取る。
BRANCH_AUTO = "auto"
#: 系統を渡さなかったときに使う値(editing_branch で差し替える)。
_edit_branch = None
#: 自動のときの、区間ごとの系統の並び。
_edit_branch_path = ()
#: measure_spans の level 引数の「渡されなかった」印。None は「分岐を見ない」
#: という**指定**なので、区別できるようにする。
_INHERIT = object()


def editing_branch(level, path=None):
    """この中の編集は、いま流している系統の小節だけを見る、という囲み。

        with note_edit.editing_branch("E"):            # 玄人で固定
        with note_edit.editing_branch("auto", path):  # 区間ごと(本家と同じ)

    path は解析が出す branch_path(区間ごとの系統の並び)で、level が "auto" の
    ときだけ使う。分岐の無い譜面では何も変わらない(全部の小節が共通のため)。"""

    class _Ctx:
        def __enter__(self_inner):
            global _edit_branch, _edit_branch_path
            self_inner.old = (_edit_branch, _edit_branch_path)
            if level in BRANCH_LEVELS:
                _edit_branch = level
            else:
                _edit_branch = BRANCH_AUTO if path else None
            _edit_branch_path = tuple(path or ())
            return self_inner

        def __exit__(self_inner, *exc):
            global _edit_branch, _edit_branch_path
            _edit_branch, _edit_branch_path = self_inner.old
            return False

    return _Ctx()


def _branch_of_line(line):
    """その行が系統を切り替えるなら、切り替え後の状態を返す。

    戻り値は "N"/"E"/"M"(その系統だけ)、"" (どの系統でもない)、
    None(共通へ戻る)、False(系統に関係ない行)。"""
    name = _command_name(line)
    if name in BRANCH_LEVELS:
        return name
    if name == "BRANCHSTART":
        return ""
    if name == "BRANCHEND":
        return None
    return False


#: 直前の measure_spans の結果(本文は1操作のあいだ同じものが何度も渡る)。
#: (text, 引数, 結果)。**text を持っておく**のが肝で、手放すと id が別の
#: 文字列に再利用されて、違う本文の結果を返しかねない。
_spans_memo = (None, None, None)


def measure_spans(text, body, level=_INHERIT, path=None):
    """本文 (body_start, body_end) 内の小節の文字範囲を順に返す。

    measure_edit.measure_span と同じく「カンマまで + 直後の改行1つ」を
    1小節とする。最後のカンマより後ろに文字が残っていれば、それも
    (カンマの無い)小節として1つ返す — 書きかけの末尾小節に音符を置ける
    ようにするため。

    **命令行とコメント行の中のカンマは区切りにしない。** `#BRANCHSTART r,2,3`
    のように命令の引数にカンマが入ることがあり、数えると小節番号がずれる
    (解析側は前から同じ扱いにしている)。

    level に "N"/"E"/"M" を渡すと、その系統に属する小節だけを返す。"auto" なら
    path(区間ごとの系統の並び = 解析の branch_path)に沿って、区間ごとに系統を
    切り替えながら返す — 本家と同じ流れ方で編集するため。None なら分岐を
    見ない(全部返す)。省略したときは editing_branch の値を使う。"""
    if body is None:
        return []
    if level is _INHERIT:
        level = _edit_branch
        if path is None:
            path = _edit_branch_path
    # 1操作のあいだ、同じ本文に対して何度も呼ばれる(chart_items と set_slot
    # の両方から)。3万行の譜面では1回 40ms かかるので、直前の結果を1つだけ
    # 覚えておく(実測 2026-10-03)。
    global _spans_memo
    key = (body, level, tuple(path) if path else None)
    memo_text, memo_key, memo_val = _spans_memo
    if memo_text is text and memo_key == key:
        return memo_val
    spans = None
    if memo_text is not None and memo_key[1:] == key[1:]:
        if memo_key == key and len(memo_text) == len(text) and memo_text == text:
            # 同じ中身の別の文字列(toPlainText は呼ぶたびに作り直す)。
            spans = memo_val
        else:
            # 1行の中だけ変わったのなら、ずらすだけで済む。
            spans = _shift_spans(memo_text, text, memo_key[0], body, memo_val)
    if spans is None:
        spans = _scan_measure_spans(text, body, level, path)
    _spans_memo = (text, key, spans)
    return spans


def _shift_spans(old, new, old_body, body, spans):
    """old の小節範囲 spans から、new の小節範囲を作る。作れなければ None。

    使えるのは、変わったのが**命令でもコメントでもない1行の中**で、消えた
    文字にも入った文字にもカンマと改行が無いときだけ。そのときカンマの
    並びも分岐の切り替えも変わらないので、変わった所より後ろの位置が
    ずれるだけになる。次の場合は安全側に倒して数え直す:
      ・変わった所が本文の外にかかる/本文の頭が動いた
      ・変わった所の直前がカンマ(カンマの直後の改行を小節に含めるか、の
        判定が変わりうる)
      ・最後の小節(またはそれより後ろ)が変わった(カンマの無い書きかけの
        末尾を小節に数えるか、の判定が変わりうる)"""
    if not spans or body[0] != old_body[0]:
        return None
    ch = _line_local_change(old, new, ("#", "/"), "\n,")
    if ch is None:
        return None
    p, oe, ne = ch
    d = ne - oe
    if p < old_body[0] or oe > old_body[1] or body[1] != old_body[1] + d:
        return None
    if p > 0 and old[p - 1] == ",":
        return None
    if p >= spans[-1][0]:
        return None
    # b <= p の小節はそのまま。それより後ろは d だけずらす。
    i = bisect.bisect_right(spans, (p, len(old) + 1))
    while i > 0 and spans[i - 1][1] > p:
        i -= 1
    out = spans[:i]
    out.extend([(a if a <= p else a + d, b + d) for a, b in spans[i:]])
    return out


def _scan_measure_spans(text, body, level, path):
    """measure_spans の中身(本文を頭から数える)。"""
    auto = (level == BRANCH_AUTO)
    bstart, bend = body
    spans = []
    a = bstart
    i = bstart
    active = True            # いまの系統に属する小節かどうか
    want = None if auto else level      # いま流している系統
    sec = -1                 # 何個目の分岐区間か(auto のとき path を引く)
    while i < bend:
        nl = text.find(chr(10), i, bend)
        line_end = bend if nl < 0 else nl
        line = text[i:line_end]
        stripped = line.strip()
        head = stripped[:1]
        if head == "#" or stripped[:2] == "//":
            if level is not None:
                br = _branch_of_line(line)
                if br == "":                 # #BRANCHSTART
                    sec += 1
                    if auto:
                        want = (path[sec] if path and sec < len(path) else "N")
                    active = True
                elif br is None:             # #BRANCHEND
                    active = True
                elif br is not False:        # #N / #E / #M
                    active = (br == want)
            i = line_end + 1
            continue
        code_end = line.find("//")
        if code_end < 0:
            code_end = len(line)
        # カンマは find で跳ぶ。1文字ずつ回していたころは、行の文字数ぶん
        # Python の比較が走っていて、3万行の譜面では 1操作あたり 40ms を
        # ここで使っていた(実測 2026-10-03)。
        j = line.find(",")
        while 0 <= j < code_end:
            b = i + j + 1
            if b < bend and text[b] == "\n":
                b += 1
            if active:
                spans.append((a, b))
            a = b
            j = line.find(",", j + 1)
        i = line_end + 1
    if active and a < bend and text[a:bend].strip():
        spans.append((a, bend))
    return spans


def measure_slots(chunk):
    """小節テキストの分割数(数字の総数)。数字が無ければ 0。"""
    parsed = parse_measure_lines(chunk)
    for p in parsed:
        if p["type"] == "measure":
            return len(p["notes"])
    return 0


def slot_char(text, body, m_index, slot, grid):
    """(小節, スロット) に今ある文字。範囲外・空小節なら None。

    分割数 G のスロット k が、その小節の実際の分割数 L のどこに当たるかは
    k * L / G。割り切れない位置(L が G の倍数でない)は「その位置に音符は
    置けない」ではなく「一番近い手前の枠」を見る — 表示のトグル判定用なので
    厳密である必要はない。"""
    spans = measure_spans(text, body)
    if not (0 <= m_index < len(spans)):
        return None
    a, b = spans[m_index]
    parsed = parse_measure_lines(text[a:b])
    notes = ""
    for p in parsed:
        if p["type"] == "measure":
            notes = p["notes"]
            break
    L = len(notes)
    if L == 0 or grid <= 0:
        return None
    idx = (slot * L) // grid
    if not (0 <= idx < L):
        return None
    return notes[idx]


def division_needed(text, course_range, m_index, grid):
    """その小節へ 1/grid で置くのに要る分割数。分からなければ None。

    上限(MAX_DIVISION)を超えていると置けないので、**なぜ置けないか**を
    伝えるのに使う(利用者の報告 2026-11-07: 黙って何も起きなかった)。
    """
    body = course_body_span(text, course_range)
    if body is None or grid <= 0 or m_index < 0:
        return None
    spans = measure_spans(text, body)
    if m_index >= len(spans):
        return int(grid)
    notes = _measure_notes(text, spans[m_index])
    if not notes:
        return int(grid)
    if len(notes) % grid == 0:
        return len(notes)               # 割り直しが要らない
    m = min_len(notes) or grid
    return int(m * grid // math.gcd(m, grid))


def _measure_digit_positions(chunk):
    """音符だけの文字位置と、命令・コメントのあるスロット境界を返す。"""
    offsets, cuts = [], []
    pos = 0
    for line in chunk.splitlines(True):
        if line.lstrip().startswith(('#', '//')):
            cuts.append(len(offsets))
        else:
            code = line.split('//', 1)[0]
            offsets.extend(pos + i for i, c in enumerate(code) if c in NOTE_CHARS)
            if '//' in line:
                cuts.append(len(offsets))
        pos += len(line)
    return offsets, cuts


def set_slot(text, body, m_index, slot, grid, char):
    """指定位置を編集し、音符・命令・コメントの時刻を保つ最小分割へ畳む。"""
    if char not in NOTE_CHARS or grid <= 0 or m_index < 0 or not 0 <= slot < grid:
        return None
    spans = measure_spans(text, body)
    if m_index >= len(spans):
        return _extend_and_set(text, body, spans, m_index, slot, grid, char)
    a, b = spans[m_index]
    chunk = text[a:b]
    offsets, cuts = _measure_digit_positions(chunk)
    length = len(offsets)
    notes = {Fraction(i, length): chunk[p] for i, p in enumerate(offsets)
             if chunk[p] != "0"}
    position = Fraction(slot, grid)
    if notes.get(position, "0") == char:
        return None
    if char == "0":
        notes.pop(position)
    else:
        notes[position] = char
    target = 1
    for when in notes:
        target = math.lcm(target, when.denominator)
    for cut in cuts:
        if length:
            target = math.lcm(target, Fraction(cut, length).denominator)
    if target > MAX_DIVISION and target != length:
        return None
    if length == target:
        p = a + offsets[int(position * target)]
        return (p, p + 1, char, p + 1)

    digits = ["0"] * target
    for when, note in notes.items():
        digits[int(when * target)] = note
    if not offsets:
        # 数字が無い小節はカンマの直前へ追加する。命令・コメント内の
        # カンマと取り違えないよう、区切りを末尾から探す。
        end = chunk.rstrip()
        if not end.endswith(",") or end.rsplit("\n", 1)[-1].lstrip().startswith(("#", "//")):
            return None
        p = len(end) - 1
        return (a + p, a + p, "".join(digits), a + p + target)

    # 元の各スロットの時間範囲に入る新しい文字だけを書き戻す。
    # 命令、コメント、インデント、改行は元の並びをそのまま使う。
    pieces = []
    prev_end = prev_digit = 0
    for i, p in enumerate(offsets, 1):
        end_digit = (i * target + length - 1) // length
        pieces.append(chunk[prev_end:p])
        pieces.extend(digits[prev_digit:end_digit])
        prev_end, prev_digit = p + 1, end_digit
    pieces.append(chunk[prev_end:])
    replacement = "".join(pieces)
    return (a, b, replacement, a + len(replacement))


def _extend_and_set(text, body, spans, m_index, slot, grid, char):
    """末尾に空小節を足して、その最後の小節に char を置く。

    足す位置は最後の小節の直後(小節が無ければ本文の先頭)。#END 直前の
    空行やコメントには触らない。消去(0)のために小節を増やすのは無意味
    なので、そのときは何もしない。"""
    if body is None or char == "0":
        return None
    if not (0 <= slot < grid) or grid > MAX_DIVISION:
        return None
    ins = spans[-1][1] if spans else body[0]
    need = m_index - len(spans) + 1
    if need <= 0:
        return None

    chunks = ["0,"] * (need - 1)
    position = Fraction(slot, grid)
    digits = ["0"] * position.denominator
    digits[position.numerator] = char
    wrap = _wrap_for(len(digits)) or len(digits)
    lines = ["".join(digits[j:j + wrap]) for j in range(0, len(digits), wrap)]
    chunks.append("\n".join(lines) + ",")
    # 直前が改行で終わっていなければ、まず行を改める。
    prefix = "" if (ins == 0 or text[ins - 1] == "\n") else "\n"
    replacement = prefix + "\n".join(chunks) + "\n"
    return (ins, ins, replacement, ins + len(replacement))


def _wrap_for(target):
    """折り返し文字数。16 の倍数なら 16、12 の倍数なら 12、それ以外は無し。
    既存の「ノーツ間隔リサイズ」の選択肢(measure_math.wrap_options)と同じ
    考え方を、いちいち聞かずに済むよう既定値として固定したもの。"""
    if target > 16 and target % 16 == 0:
        return 16
    if target > 12 and target % 12 == 0:
        return 12
    return 0


def _nth_digit_offset(chunk, n):
    """小節テキスト内で n 番目(0始まり)の音符文字のオフセット。

    命令行(#...)と行コメント(//...)の中の数字は数えない。parse_measure_lines
    が notes を作るときと同じ数え方にそろえる必要がある。"""
    count = 0
    pos = 0
    for line in chunk.split("\n"):
        stripped = line.strip()
        is_cmd = stripped.startswith("#") or stripped.startswith("//")
        if not is_cmd:
            code = line.split("//", 1)[0]
            for i, c in enumerate(code):
                if c in "0123456789":
                    if count == n:
                        return pos + i
                    count += 1
        pos += len(line) + 1     # +1 は改行
    return None


def time_to_address(bar_times, t, grid):
    """時刻 t が (小節番号, スロット番号) のどこに当たるか。

    bar_times は build_preview_timeline の "bar_times"(各小節の開始時刻)。
    範囲外なら None。"""
    if not bar_times or grid <= 0:
        return None
    import bisect
    i = bisect.bisect_right(bar_times, t) - 1
    if i < 0:
        return None
    if i >= len(bar_times) - 1:
        # 最終小節は次の小節線が無いので、直前の小節と同じ長さと見なす。
        if len(bar_times) < 2:
            return (i, 0)
        span = bar_times[-1] - bar_times[-2]
    else:
        span = bar_times[i + 1] - bar_times[i]
    if span <= 0:
        return (i, 0)
    frac = (t - bar_times[i]) / span
    slot = int(round(frac * grid))
    if slot >= grid:
        return (i + 1, 0) if i + 1 < len(bar_times) else (i, grid - 1)
    return (i, max(0, slot))


def address_to_time(bar_times, m_index, slot, grid):
    """(小節番号, スロット番号) の時刻。範囲外なら None。

    小節内は等分と見なす。小節の途中に #BPMCHANGE があると実際とわずかに
    ずれるが、これは配置直後の暫定表示にしか使わず、再解析が届けば正しい
    値に置き換わる。"""
    if not bar_times or grid <= 0 or m_index < 0:
        return None
    if m_index >= len(bar_times):
        return None
    if m_index >= len(bar_times) - 1:
        if len(bar_times) < 2:
            return bar_times[m_index]
        span = bar_times[-1] - bar_times[-2]
    else:
        span = bar_times[m_index + 1] - bar_times[m_index]
    return bar_times[m_index] + span * (slot / grid)


# ---------------------------------------------------------------------------
# PeepoDrumKit 式の操作
# ---------------------------------------------------------------------------
# PeepoDrumKit(0auBSQ 版フォーク, src/peepo_drum_kit/chart_editor_timeline.cpp)
# の音符入力をテキストの上で再現する。向こうは音符を「拍の位置 + 長さ」で持つ
# が、こちらは TJA の文字のまま持つので、位置は (小節, その小節の中の割合) で
# 比べる。割合は Fraction にして、分割数が違っても厳密に等しいかを判定する。
#
# 決まりごと(向こうのソースで確かめたもの):
#   ドン/カッのキー … 何も無ければ置く。同じ色の音符があれば消す。違う色なら
#                    その色に変える。長い音符の頭なら長い音符ごと消す。
#                    長い音符の途中(頭以外)では何もしない。カーソルは進めない。
#   Shift + キー    … 範囲選択の中の空いているグリッドをすべて埋める。
#   連打/風船のキー … 押したところから離したところまでの長い音符を置く。
#                    重なっていた音符は消す。風船の打数は「長さ ÷ 1グリッド」。
#   W / Q           … ドン↔カッ / 大小 を入れ替える。

from fractions import Fraction

LONG_HEADS = "5679"
BALLOON_HEADS = "79"
_INF_KEY = (1 << 30, Fraction(0))
_SMALL = {"1": "1", "3": "1", "2": "2", "4": "2"}
_FLIP = {"1": "2", "2": "1", "3": "4", "4": "3"}
_SIZE = {"1": "3", "3": "1", "2": "4", "4": "2", "5": "6", "6": "5", "7": "9", "9": "7"}


def _key(m, slot, grid):
    return (int(m), Fraction(int(slot), int(grid)))


class _Grids:
    """小節ごとの「いくつに割るか」。

    画面の分割 1/G は**4分音符を基準にした数**なので、1小節に入るグリッドの
    数は拍子で変わる(4/4 なら G、2/4 なら G/2)。範囲の操作をひとつの G で
    通すと、拍子の変わる譜面で位置も打数もずれる — 連打の終端が1小節先へ
    飛び、風船の打数が 1.5倍になっていた(利用者の報告 2026-10-03)。

    呼ぶ側(作譜ペイン)が小節ごとの数を map で渡す。渡っていない小節は
    既定の G を使うので、4/4 だけの譜面では今までと1ビットも変わらない。"""

    __slots__ = ("g", "map")

    def __init__(self, grid, per_measure=None):
        self.g = max(1, int(grid))
        self.map = {}
        for k, v in (per_measure or {}).items():
            if int(v) > 0:
                self.map[int(k)] = int(v)

    def at(self, m):
        return self.map.get(int(m), self.g)

    def key(self, m, slot):
        return _key(m, slot, self.at(m))

    def steps(self, a, b):
        """住所 a から b までグリッドいくつぶんか(符号つき)。

        小節ごとに割る数が違うので引き算では出せない。境目でその小節の数を
        足しながら数える(作譜ペインの _slots_between と同じ考え方)。"""
        (m0, s0), (m1, s1) = a, b
        sign = 1
        if (m1, s1) < (m0, s0):
            (m0, s0), (m1, s1) = (m1, s1), (m0, s0)
            sign = -1
        n = -int(s0)
        for m in range(int(m0), int(m1)):
            n += self.at(m)
        return sign * (n + int(s1))

    def shift(self, pos, steps, snap=False):
        """位置 pos(小節 + 小節の中の割合)を steps グリッドぶんずらす。

        グリッドに乗っていない位置(命令行など)でも、小節の中の端数は割合の
        まま持ち越す。譜面の頭より前へ出てしまうときは None(行き先が無い)。
        ちょうど頭(0)に乗るのは行き先として正しいので None にしない。

        snap=True のときだけ、行き先をその小節の目盛へ丸める。1/12 の音符を
        1/16 のグリッドで1目盛ぶん動かすと 7/48 のような端数が残り、画面の
        どの目盛にも乗らなかった — 「動かしたら今のグリッドに置いてほしい」
        (利用者の指定 2026-10-05)。いちばん近い目盛へ寄せ、ちょうど真ん中なら
        大きいほうへ。既定は False のまま: 命令行の位置や貼り付けなど、端数を
        割合のまま運ぶ今までの経路の挙動を変えないため。"""
        if not isinstance(steps, Fraction):
            steps = int(steps)
        if steps == 0:
            return Fraction(pos)
        m = int(pos)
        g = self.at(m)
        s = (Fraction(pos) - m) * g + steps
        while s >= g:
            s -= g
            m += 1
            g = self.at(m)
        while s < 0:
            if m <= 0:
                return None
            m -= 1
            g = self.at(m)
            s += g
        if snap:
            # 行き先の小節の分割数で丸める。+1/2 して切り捨て = 真ん中は
            # 大きいほう。丸めて小節の端まで来たら次の小節の頭へ送る。
            s = math.floor(s + Fraction(1, 2))
            while s >= g:
                s -= g
                m += 1
                g = self.at(m)
        return m + Fraction(s) / g


def _as_grids(grid):
    """int でも _Grids でも受けられるようにする。"""
    return grid if isinstance(grid, _Grids) else _Grids(grid)


#: 小節の文字列 → その音符列。同じ中身の小節はいくつあっても同じ答え
#: なので、文字列そのものを鍵にして覚える(本文が変わっても、変わって
#: いない小節はそのまま当たる)。密な譜面では chart_items が全小節を読み
#: 直していて、1音あたり 70ms かかっていた(実測 2026-11-14)。
_notes_cache = {}
_NOTES_CACHE_MAX = 200000


def _measure_notes(text, span):
    a, b = span
    chunk = text[a:b]
    got = _notes_cache.get(chunk)
    if got is not None:
        return got
    got = ""
    for p in parse_measure_lines(chunk):
        if p["type"] == "measure":
            got = p["notes"]
            break
    if len(_notes_cache) >= _NOTES_CACHE_MAX:
        _notes_cache.clear()
    _notes_cache[chunk] = got
    return got


def _balloon_bases(text, body, spans):
    """分岐を絞って数えているとき、小節の頭 → そこまでに本文に出てきた
    風船・くす玉の数。絞っていなければ None(頭から数えれば同じ)。"""
    if _edit_branch is None or body is None:
        return None
    global _bases_memo
    memo_text, memo_body, memo_val = _bases_memo
    if memo_text is text and memo_body == body:
        return memo_val
    # measure_spans の覚えは1つだけなので、ここは直に数える(覚えを
    # 上書きすると、次の編集で系統ごとの数え直しが走って重くなる)。
    every = _scan_measure_spans(text, body, None, None)
    if len(every) == len(spans):
        val = None
    else:
        val, n = {}, 0
        for span in every:
            val[span[0]] = n
            notes = _measure_notes(text, span)
            n += notes.count("7") + notes.count("9")
    _bases_memo = (text, body, val)
    return val


#: _balloon_bases の直前の結果 (本文, body, 結果)。
_bases_memo = (None, None, None)


def chart_items(text, body):
    """本文の音符を時間順に返す。0 と終端 8 は項目にしない(8 は長い音符に入る)。

    各項目は dict:
      char  … 音符の文字
      head  … (小節, 位置, その小節の分割数)
      tail  … 長い音符の終端 8 の住所。終端が無ければ None
      k0/k1 … 始まり/終わりの位置キー。普通の音符は k0 == k1
      ord   … 風船・くす玉なら BALLOON: の何番目の値か(0始まり)

    BALLOON: は譜面の頭から本文の順に割り当てる(利用者の指定 2026-12-22)。
    分岐があれば、流していない系統の風船・くす玉も番号を進める。
    """
    items = []
    open_long = None
    ordinal = 0
    spans = measure_spans(text, body)
    bases = _balloon_bases(text, body, spans)
    for m, span in enumerate(spans):
        if bases is not None:
            ordinal = bases.get(span[0], ordinal)
        notes = _measure_notes(text, span)
        if not notes.strip("0"):
            continue                    # 空の小節(0 は項目にしない)
        L = len(notes)
        for i, c in enumerate(notes):
            if c == "0":
                continue
            k = _key(m, i, L)
            if c == "8":
                if open_long is not None:
                    open_long["tail"] = (m, i, L)
                    open_long["k1"] = k
                    open_long = None
                continue
            if c in LONG_HEADS:
                it = {"char": c, "head": (m, i, L), "tail": None,
                      "k0": k, "k1": _INF_KEY, "ord": None}
                if c in BALLOON_HEADS:
                    it["ord"] = ordinal
                    ordinal += 1
                items.append(it)
                open_long = it
            else:
                items.append({"char": c, "head": (m, i, L), "tail": None,
                              "k0": k, "k1": k, "ord": None})
    return items


def _is_long(it):
    return it["char"] in LONG_HEADS


def _apply_writes(text, body, writes):
    """[(小節, スロット, 分割数, 文字), ...] を順に当てる。本文の終わりは置換の
    たびに動くので追いかける。1つも変わらなければ元の text を返す。"""
    bstart, bend = body
    for m, slot, grid, char in writes:
        r = set_slot(text, (bstart, bend), m, slot, grid, char)
        if r is None:
            continue
        a, b, rep, _cur = r
        text = text[:a] + rep + text[b:]
        bend += len(rep) - (b - a)
    return text


def _removal_writes(it):
    out = [(it["head"][0], it["head"][1], it["head"][2], "0")]
    if it["tail"] is not None:
        out.append((it["tail"][0], it["tail"][1], it["tail"][2], "0"))
    return out


# --- BALLOON: ---------------------------------------------------------------

def _balloon_line_index(lines, start_line):
    """コースの BALLOON: 行の番号(0始まり)。無ければ None。

    探すのは #START の直前から、ひとつ前のコースの #END(無ければファイル先頭)
    まで。1コースしか無いファイルでは COURSE: より上に書かれた BALLOON: も
    そのコースのもの。複数あれば #START に近いほうを採る。"""
    start_idx = start_line - 1
    lo = 0
    for i in range(start_idx - 1, -1, -1):
        if lines[i].split("//")[0].strip().startswith("#END"):
            lo = i + 1
            break
    hit = None
    for i in range(lo, start_idx):
        if lines[i].strip().startswith("BALLOON:"):
            hit = i
    return hit


def balloon_values(text, course_range):
    """コースの BALLOON: の値を文字列のリストで返す(無ければ空)。"""
    lines = text.split("\n")
    idx = _balloon_line_index(lines, course_range[0])
    if idx is None:
        return []
    body = lines[idx].split("//", 1)[0].strip()[len("BALLOON:"):]
    return [v.strip() for v in body.split(",") if v.strip()]


def set_balloon_values(text, course_range, values):
    """コースの BALLOON: を書き換える。行が無ければ #START の直前に足す。

    #START より上の行しか触らないので、本文の文字位置は変わらない
    (行が1つ増えると #START の行番号はずれる。呼ぶのは最後にすること)。"""
    lines = text.split("\n")
    idx = _balloon_line_index(lines, course_range[0])
    new_line = "BALLOON:" + ",".join(str(v) for v in values)
    if idx is None:
        if not values:
            return text
        lines.insert(course_range[0] - 1, new_line)
    else:
        parts = lines[idx].split("//", 1)
        indent = parts[0][: len(parts[0]) - len(parts[0].lstrip())]
        lines[idx] = indent + new_line + ((" //" + parts[1]) if len(parts) > 1 else "")
    return "\n".join(lines)


def _update_balloons(text, course_range, removed_ords, insert=None):
    """BALLOON: から removed_ords の値を抜き、insert=(何番目, 打数) を差し込む。"""
    if not removed_ords and insert is None:
        return text
    vals = balloon_values(text, course_range)
    for o in sorted(set(removed_ords), reverse=True):
        if 0 <= o < len(vals):
            del vals[o]
    if insert is not None:
        pos, count = insert
        while len(vals) < pos:
            vals.append("0")       # 足りないぶんは 0 打(解析側と同じ扱い)
        vals.insert(pos, str(int(count)))
    return set_balloon_values(text, course_range, vals)


def balloon_count_at(text, course_range, m, slot, grid):
    """(小節, スロット) から始まる風船・くす玉の (何番目, いまの打数)。

    何番目かは chart_items の ord と同じ数え方(解析側と同じく、選んでいる
    系統の小節だけを数える)。風船が無ければ None。打数が書いていなければ 0。"""
    body = course_body_span(text, course_range)
    if body is None:
        return None
    k = _key(m, slot, grid)
    balloons = [it for it in chart_items(text, body) if it["ord"] is not None]
    hit = next((it for it in balloons if it["k0"] == k), None)
    if hit is None:
        # 画面側の位置は丸めてある(1/192 や 1/1920)。7連符の頭などは丸めた
        # 位置とぴったり合わず、黙って何もしなかった。同じ小節のいちばん
        # 近い頭を拾う(丸めの幅 1/192 の2倍まで)。
        near = [(abs(it["k0"][1] - k[1]), it) for it in balloons
                if it["k0"][0] == k[0]
                and abs(it["k0"][1] - k[1]) <= Fraction(1, 96)]
        if near:
            hit = min(near, key=lambda d: d[0])[1]
    if hit is None:
        return None
    vals = balloon_values(text, course_range)
    o = hit["ord"]
    try:
        cur = int(vals[o]) if o < len(vals) else 0
    except ValueError:
        cur = 0
    return o, cur


def op_balloon_count(text, course_range, m, slot, grid, count):
    """風船・くす玉の打数を BALLOON: の該当の値へ書く(利用者の指定 2026-12-02)。"""
    got = balloon_count_at(text, course_range, m, slot, grid)
    if got is None:
        return None
    o = got[0]
    vals = balloon_values(text, course_range)
    while len(vals) <= o:
        vals.append("0")          # 足りないぶんは 0 打(解析側と同じ扱い)
    vals[o] = str(int(count))
    return _result(text, set_balloon_values(text, course_range, vals),
                   reparse=True)


# --- 操作 ---------------------------------------------------------------------

def _result(old, new, sound=None, visual=None, reparse=False):
    if new == old:
        return None
    return {"text": new, "sound": sound, "visual": visual or [], "reparse": reparse}


def _probe_key(text, body, k):
    """位置 k にある音符と、k が長い音符の中かを、全部の項目を作らずに調べる。

    chart_items と同じ決まりで数える: 長い音符は直後の 8 で閉じ、閉じる前に
    次の頭が来たら前の頭は閉じないまま(譜面の終わりまで続く)。
    戻り値は (項目 or None, 中か)。k に長い音符の頭があるときは項目の
    終端や打数が要るので、chart_items で作り直す。

    F/D を押すたびに全部の音符の項目を作っていて、密な譜面では1回 18ms
    かかっていた(2026-12-21 実測)。"""
    m0 = k[0]
    orphan = False          # 閉じないまま次の頭に追い越された頭がある
    open_ = False           # いちばん新しい頭がまだ閉じていない
    for m, span in enumerate(measure_spans(text, body)):
        if m > m0:
            break
        notes = _measure_notes(text, span)
        if m < m0:
            for c in notes:
                if c in LONG_HEADS:
                    if open_:
                        orphan = True
                    open_ = True
                elif c == "8" and open_:
                    open_ = False
            continue
        L = len(notes)
        for i, c in enumerate(notes):
            if c == "0":
                continue
            ki = _key(m, i, L)
            if ki >= k:
                if ki == k:
                    if c in LONG_HEADS:
                        for it in chart_items(text, body):
                            if it["k0"] == k:
                                return it, orphan or open_
                    if c == "8":
                        return None, True if open_ else orphan
                    return ({"char": c, "head": (m, i, L), "tail": None,
                             "k0": k, "k1": k, "ord": None}, orphan or open_)
                break
            if c in LONG_HEADS:
                if open_:
                    orphan = True
                open_ = True
            elif c == "8" and open_:
                open_ = False
    return None, orphan or open_


def op_key(text, course_range, m, slot, grid, char):
    """ドン/カッのキー(char は 1〜4)。PeepoDrumKit の音符キーと同じ振る舞い。"""
    body = course_body_span(text, course_range)
    if body is None or char not in _SMALL:
        return None
    k = _key(m, slot, grid)
    existing, inside = _probe_key(text, body, k)
    if inside:
        return None                         # 長い音符の途中
    if existing is None:
        new = _apply_writes(text, body, [(m, slot, grid, char)])
        return _result(text, new, sound=char, visual=[(m, slot, grid, char)])
    if _is_long(existing):
        new = _apply_writes(text, body, _removal_writes(existing))
        removed = [existing["ord"]] if existing["ord"] is not None else []
        new = _update_balloons(new, course_range, removed)
        return _result(text, new, sound=existing["char"], reparse=True)
    if _SMALL[existing["char"]] == _SMALL[char]:
        new = _apply_writes(text, body, [(m, slot, grid, "0")])
        return _result(text, new, sound=existing["char"], visual=[(m, slot, grid, "0")])
    new = _apply_writes(text, body, [(m, slot, grid, char)])
    return _result(text, new, sound=char, visual=[(m, slot, grid, char)])


def op_place(text, course_range, m, slot, grid, char):
    """数字キー(1〜4 と 0)でカーソル位置に置く/消す。

    普通の位置は今までどおり set_slot で1文字だけ書き換える。ただし
    **連打・風船の頭**(5/6/7/9)の上なら、終端の 8 ごと消してから書く。
    1文字だけ書き換えていたので終端の 8 が取り残され、風船なら BALLOON: の
    打数も残っていた(利用者の報告 2026-11-13)。F/D(op_key)と同じく
    _removal_writes と _update_balloons で片付ける。0 で頭を消すときも同じ
    (利用者の承認 2026-11-13)。"""
    body = course_body_span(text, course_range)
    if body is None or char not in "01234":
        return None
    k = _key(m, slot, grid)
    head = None
    for it in chart_items(text, body):
        if _is_long(it) and it["k0"] == k:
            head = it
            break
        if it["k0"] > k:
            break
    sound = char if char != "0" else None
    if head is None:
        r = set_slot(text, body, m, slot, grid, char)
        if r is None:
            return None
        a, b, rep, _cur = r
        new = text[:a] + rep + text[b:]
        return _result(text, new, sound=sound, visual=[(m, slot, grid, char)])
    writes = _removal_writes(head)
    if char != "0":
        # 頭の位置へそのまま新しい音符を書く(0 にしてから書くと、間の
        # 畳み直しで小節の分割が無駄に変わることがある)。
        hm, hs, hg = head["head"]
        writes[0] = (hm, hs, hg, char)
    new = _apply_writes(text, body, writes)
    removed = [head["ord"]] if head["ord"] is not None else []
    new = _update_balloons(new, course_range, removed)
    return _result(text, new, sound=sound, visual=[(m, slot, grid, char)],
                   reparse=True)


def _range_keys(a, b, grid):
    """(小節, スロット) 2つを小さい順に並べ替えて返す。

    小節ごとに割る数が違うので、通し番号ではなく**位置**で比べる
    (_Grids 参照)。"""
    G = _as_grids(grid)
    a = (int(a[0]), int(a[1]))
    b = (int(b[0]), int(b[1]))
    return (a, b) if G.key(*a) <= G.key(*b) else (b, a)


def op_long(text, course_range, a, b, grid, char):
    """a から b までの長い音符(char は 5/6/7/9)を置く。重なる音符は消す。"""
    body = course_body_span(text, course_range)
    if body is None or char not in LONG_HEADS:
        return None
    G = _as_grids(grid)
    (m0, s0), (m1, s1) = _range_keys(a, b, G)
    k0, k1 = G.key(m0, s0), G.key(m1, s1)
    if k0 == k1:
        return None
    items = chart_items(text, body)
    writes = []
    removed = []
    for it in items:
        if it["k0"] <= k1 and k0 <= it["k1"]:
            writes.extend(_removal_writes(it))
            if it["ord"] is not None:
                removed.append(it["ord"])
    writes.append((m0, s0, G.at(m0), char))
    writes.append((m1, s1, G.at(m1), "8"))
    new = _apply_writes(text, body, writes)
    insert = None
    if char in BALLOON_HEADS:
        # 新しい風船が何番目か = 残った風船のうち、これより前にあるものの数。
        before = sum(1 for it in items
                     if it["ord"] is not None and it["ord"] not in removed
                     and it["k0"] < k0)
        # 打数は「グリッドいくつぶんか」。拍子が変わる所をまたぐと小節あたりの
        # 数が違うので、1小節ずつ数える(通し番号で引くと多すぎた)。
        insert = (before, G.steps((m0, s0), (m1, s1)))
    new = _update_balloons(new, course_range, removed, insert)
    return _result(text, new, sound=char, reparse=True)


def op_fill(text, course_range, a, b, grid, char):
    """範囲を char(1〜4)で敷き詰める(利用者の指定 2026-10-26)。

    端は両方とも含む。範囲に掛かる長い音符(連打・風船)は**終端ごと**
    先に消す — 途中へ書き込むと終端の 8 だけが取り残されるため。
    小節ごとに割る数が違うので、1小節ずつ歩いて置く。"""
    body = course_body_span(text, course_range)
    if body is None or char not in _SMALL:
        return None
    G = _as_grids(grid)
    (m0, s0), (m1, s1) = _range_keys(a, b, G)
    k0, k1 = G.key(m0, s0), G.key(m1, s1)
    items = chart_items(text, body)
    writes = []
    removed = []
    for it in items:
        if _is_long(it) and it["k0"] <= k1 and k0 <= it["k1"]:
            writes.extend(_removal_writes(it))
            if it["ord"] is not None:
                removed.append(it["ord"])
    m, s = m0, s0
    while m <= m1:
        writes.append((m, s, G.at(m), char))
        if (m, s) == (m1, s1):
            break
        s += 1
        if s >= G.at(m):
            m, s = m + 1, 0
    new = _apply_writes(text, body, writes)
    new = _update_balloons(new, course_range, removed)
    return _result(text, new, sound=char, reparse=True)


def _items_in(items, a, b, grid, single):
    G = _as_grids(grid)
    if single:
        k = G.key(a[0], a[1])
        out = []
        for it in items:
            if it["k0"] == k:
                out.append(it)
            elif _is_long(it) and it["tail"] is not None and it["k0"] < k <= it["k1"]:
                # 長い音符の途中や終端を指していても、その音符ごと当てる。
                # 連打・風船を置いた直後、カーソルは終端にいる。頭だけしか
                # 当たらないと「置いたばかりの連打がその場で消せない」になる。
                # 終端がまだ無い(k1 が無限)ものは頭だけ — そうしないと、後ろの
                # 音符を消したつもりで連打が巻き添えになる。
                out.append(it)
        return out
    (m0, s0), (m1, s1) = _range_keys(a, b, G)
    k0, k1 = G.key(m0, s0), G.key(m1, s1)
    out = []
    for it in items:
        if k0 <= it["k0"] <= k1:
            out.append(it)
        elif _is_long(it) and it["tail"] is not None and k0 <= it["k1"] <= k1:
            out.append(it)
    return out


def op_delete(text, course_range, a, b, grid):
    """範囲(b が None ならカーソルの1点)の音符を消す。長い音符は終端ごと。"""
    body = course_body_span(text, course_range)
    if body is None:
        return None
    single = b is None
    hits = _items_in(chart_items(text, body), a, b if b else a, grid, single)
    if not hits:
        return None
    writes = []
    removed = []
    for it in hits:
        writes.extend(_removal_writes(it))
        if it["ord"] is not None:
            removed.append(it["ord"])
    new = _apply_writes(text, body, writes)
    new = _update_balloons(new, course_range, removed)
    simple = single and not any(_is_long(it) for it in hits)
    visual = [(a[0], a[1], _as_grids(grid).at(a[0]), "0")] if simple else []
    return _result(text, new, visual=visual, reparse=not simple)


#: 開始/終了の命令名 → (種類, which)。範囲を動かすときに使う。
_MARKER_BY_NAME = {"GOGOSTART": ("GOGO", "on"), "GOGOEND": ("GOGO", "off"),
                   "BARLINEOFF": ("BARLINE", "on"), "BARLINEON": ("BARLINE", "off")}


def command_items(text, body):
    """本文の命令行を時間順に [(位置(Fraction), 名前, 値の文字列)] で返す。

    位置は「小節番号 + 小節の中の割合」。音符を全部過ぎたところに書かれた行は
    次の小節の頭と同じ扱い(_region_lines と同じ)。値は名前のうしろの文字列で、
    無ければ None(開始/終了の命令)。"""
    out = []
    for m, (a, b) in enumerate(measure_spans(text, body)):
        chunk = text[a:b]
        L = len(_measure_notes(text, (a, b)))
        for off, line, idx in _chunk_lines(chunk):
            name = _command_name(line)
            if name is None:
                continue
            frac = Fraction(idx, L) if L else Fraction(0)
            pos = (m + 1) + Fraction(0) if frac >= 1 else m + frac
            rest = line.split("//", 1)[0].strip()[1 + len(name):].strip()
            out.append((Fraction(pos), name, rest or None))
    out.sort(key=lambda e: e[0])
    return out


def _move_one_command(text, course_range, pos, name, value, dest):
    """命令1つを pos から dest へ動かす。戻り値は新しい text(だめなら None)。

    行き先を**位置そのもの**で受けるのは、「何グリッドぶん」の長さが小節に
    よって違うため(拍子が変わる譜面。_Grids.shift 参照)。"""
    def addr(p):
        m = int(p)
        frac = p - m
        return m, frac.numerator, frac.denominator

    if dest is None:
        return None                     # 行き先が譜面の外
    m0, s0, g0 = addr(pos)
    m1, s1, g1 = addr(Fraction(dest))
    if m1 < 0:
        return None
    if name in _MARKER_BY_NAME:
        kind, which = _MARKER_BY_NAME[name]
        t1 = set_marker(text, course_range, m0, s0, g0, kind, which, False)
        if t1 is None:
            return None
        rng = (course_range[0], course_range[1] + t1.count(chr(10)) - text.count(chr(10)))
        return set_marker(t1, rng, m1, s1, g1, kind, which, True)
    if name not in COMMAND_NAMES:
        return None                 # 知らない命令は動かさない(#DELAY など)
    t1 = set_command(text, course_range, m0, s0, g0, name, None)
    if t1 is None:
        return None
    rng = (course_range[0], course_range[1] + t1.count(chr(10)) - text.count(chr(10)))
    return set_command(t1, rng, m1, s1, g1, name, value)


def op_move(text, course_range, a, b, grid, delta):
    """範囲選択も、選んだオブジェクトの移動と同じ時間基準を使う。"""
    body = course_body_span(text, course_range)
    if body is None:
        return None
    G = _as_grids(grid)
    selected = _items_in(chart_items(text, body), a, b, G, False)
    items = [{'kind': 'note', 'pos': (_head_pos(it).numerator, _head_pos(it).denominator)}
             for it in selected]
    (m0, s0), (m1, s1) = _range_keys(a, b, G)
    lo, hi = G.key(m0, s0), G.key(m1, s1)
    items.extend({'kind': 'cmd', 'name': name, 'pos': (pos.numerator, pos.denominator)}
                 for pos, name, value in command_items(text, body)
                 if lo <= (int(pos), pos - int(pos)) <= hi
                 and (name in COMMAND_NAMES or name in _MARKER_BY_NAME))
    return op_move_items(text, course_range, items, delta, G)


def _item_pos(it):
    n, d = it["pos"]
    return Fraction(int(n), int(d))


def _head_pos(it):
    return Fraction(it["head"][0]) + Fraction(it["head"][1], it["head"][2])


#: 命令・マーカーの位置を照合するときの許容(1/192 の半分)。
#:
#: 画面側は位置を 1/192 に丸めた分数で持つのに、本文側(command_items)は
#: 「その小節の音符の文字数」で割った分数で出す。文字数が 192 の約数でない
#: 小節(音符10個・20個など。TJA では 20 分割も正当)では 3/10 と 29/96 の
#: ように食い違い、完全一致で探すと**その印だけ黙って動かない**。音符の
#: ほうは画面側も本文側も同じ分母の取り方なので、ここは命令・マーカー
#: だけに使う(利用者の報告 2026-10-05)。
_CMD_POS_TOL = Fraction(1, 384)


#: 選んだ**音符**の位置を照合するときの許容(_CMD_POS_TOL と同じ幅)。
#:
#: 画面側は音符の位置も 1/192 に丸めて持つ(chart_edit_widget.POS_DEN)。
#: 本文側は「その小節の文字数」で割った分数なので、文字数が 192 の約数
#: でない小節(20分割など)では食い違う — 20分割なら i/20 が 1/192 で
#: 表せるのは i=0,5,10,15 の4つだけ。完全一致で照合していたので、残りの
#: 音符は**選んでいるのに操作が効かない**状態だった(利用者の報告
#: 2026-11-07「範囲設定後、Delete を押しても一部消えないノーツがある。
#: 2回押すと消える」。2回目は帯のほうの処理に落ちるので当たる)。
_NOTE_POS_TOL = Fraction(1, 384)


def _snap_wants(all_items, want, get=None):
    """選んだ位置の集合を、本文の音符の位置へ寄せ直す。

    許容(_NOTE_POS_TOL)の中でいちばん近いものを1つずつ取る。1つの音符が
    2つの選択に取られないよう、採ったものは候補から外す。当たらなかった
    位置はそのまま残す(選んだものがもう無い、など)。
    """
    if not want:
        return want
    get = get or _head_pos
    rest = []
    for it in all_items:
        try:
            q = get(it)
        except (TypeError, KeyError):
            q = None
        if q is not None:
            rest.append(q)
    out = set()
    for pos in sorted(want):
        if pos in rest:
            rest.remove(pos)
            out.add(pos)
            continue
        best, bd = None, None
        for q in rest:
            d = abs(q - pos)
            if d <= _NOTE_POS_TOL and (bd is None or d < bd):
                best, bd = q, d
        if best is None:
            out.add(pos)
        else:
            rest.remove(best)
            out.add(best)
    return out


def _match_cmds(cmds, want_cmds, keep=None):
    """本文の命令行 cmds のうち、選ばれた (名前, 位置) に当たるものを拾う。

    名前が同じもののうち、位置が _CMD_POS_TOL より近い**いちばん近い1つ**
    だけを採る。完全一致で照合すると丸めの食い違いで取りこぼすため
    (_CMD_POS_TOL)。1つの行が2つの選択に取られないよう、採ったものは
    候補から外す。keep は名前の絞り込み(COMMAND_NAMES など)。
    戻りは本文と同じ位置順。
    """
    rest = [c for c in cmds if keep is None or keep(c[1])]
    out = []
    for name, pos in sorted(want_cmds, key=lambda wc: (wc[1], wc[0])):
        best, best_d = None, None
        for c in rest:
            if c[1] != name:
                continue
            d = abs(c[0] - pos)
            if d < _CMD_POS_TOL and (best_d is None or d < best_d):
                best, best_d = c, d
        if best is not None:
            rest.remove(best)
            out.append(best)
    out.sort(key=lambda c: c[0])
    return out


#: 選んだものを動かすときの基準(作譜ペインの右クリック「移動の基準」)。
#:   time  … 音符どうしの秒数の間隔を守る。BPM の違う区間へ移すと目盛り数が変わる
#:   grid  … 全部を同じ目盛り数だけずらす。命令(#BPMCHANGE など)ごと動かせる
#:   auto  … 時間の流れを変える命令(TEMPO_COMMANDS)を一緒に選んだときだけ grid、
#:           ほかは time(今までの動きのまま)
#: 音符と #BPMCHANGE を一緒に動かすと、time では BPM の境目も動くので間隔を守れず
#: 中止になっていた。grid はその組み合わせを動かすためのもの(2026-12-19)。
#: 友達の段位版は「2つ以上選べば grid」だったが、それだと BPM をまたいで音符を
#: 動かしたときに秒数の間隔が守られなくなるので、Neo では命令の有無で決める。
MOVE_BASES = (("auto", "自動"), ("time", "時間"), ("grid", "目盛り"))
TEMPO_COMMANDS = ("BPMCHANGE", "MEASURE")


def use_grid_move(basis, items):
    """この基準と選んだもの(items)で、目盛り数でずらすか。"""
    if basis == "grid":
        return True
    return basis == "auto" and any(
        i.get("kind") == "cmd" and str(i.get("name", "")).upper() in TEMPO_COMMANDS
        for i in items)


class MovePlanner:
    """選択を動かす計算のうち、動かす数(steps)によらない所を先に済ませたもの。

    引っぱっているあいだは同じ譜面・同じ選択のまま steps だけが変わる。以前は
    1マス動くたびに譜面全体を読み直していて、音符の多い譜面では1回 0.2〜0.6 秒
    かかっていた(2026-12-20)。つかんだときに1つ作り、plan() だけを呼ぶ。

    **見ている分岐の系統(editing_branch)は作るときに決まる。**"""

    def __init__(self, text, course_range, items, anchor=None, basis="auto"):
        from .note_timing import NoteTiming
        self.empty = True
        self._need = {}
        body = course_body_span(text, course_range)
        if body is None or not items:
            return
        self._text = text
        all_items = chart_items(text, body)
        wanted = _snap_wants(all_items, {_item_pos(i) for i in items
                                         if i.get('kind') == 'note'})
        selected = [it for it in all_items if _head_pos(it) in wanted]
        sources = {_head_pos(it) for it in selected}
        sources.update(_tail_pos(it) for it in selected if it['tail'] is not None)
        commands = _match_cmds(command_items(text, body),
                               {(str(i.get('name', '')).upper(), _item_pos(i))
                                for i in items if i.get('kind') == 'cmd'},
                               lambda n: n in COMMAND_NAMES or n in _MARKER_BY_NAME)
        sources.update(p for p, _n, _v in commands)
        if not sources:
            return
        self.empty = False
        self.selected, self.commands, self._sources = selected, commands, sources
        self._timing = None
        if not selected:
            return
        self._spans = measure_spans(text, body)
        origin = min(sources) if anchor is None else Fraction(anchor)
        self._origin = min(sources, key=lambda p: abs(p - origin))
        if not use_grid_move(basis, items):
            self._timing = NoteTiming(text, body, self._spans)
            self._times = {p: self._timing.time_at(p) for p in sources}
        # 動かさない音符(連打・風船は終端まで)。
        moving = {id(it) for it in selected}
        self._fixed = sorted((_head_pos(it), _tail_pos(it) or _head_pos(it))
                             for it in all_items if id(it) not in moving)

    def _division_of(self, m):
        """その小節の今の中身に要る分割数。行き先になった小節だけを調べる。"""
        if m not in self._need:
            need = 1
            if 0 <= m < len(self._spans):
                a, b = self._spans[m]
                measure = next((p for p in parse_measure_lines(self._text[a:b])
                                if p['type'] == 'measure'), None)
                if measure is not None:
                    size = len(measure['notes'])
                    need = min_len(measure['notes']) or 1
                    for cut, _line in measure['breaks']:
                        den = Fraction(cut, size or 1).denominator
                        need = need * den // math.gcd(need, den)
            self._need[m] = need
        return self._need[m]

    def plan(self, steps, G):
        """全行き先を出して確かめる。動かせないときは TimingError。"""
        from .note_timing import TimingError
        if self.empty:
            return None
        sources, timing, delta = self._sources, self._timing, None
        if timing is None:
            # 目盛り数でずらす(命令だけのときも)。音符は、つかんだものが
            # 今のグリッドに乗るように(利用者の指定 2026-10-05)端数を足し、
            # ほかは同じだけずらす = 選んだものどうしの拍の間隔は変わらない。
            if self.selected and steps:
                raw = G.shift(self._origin, steps)
                if raw is not None:
                    slot = (raw - int(raw)) * G.at(int(raw))
                    steps += math.floor(slot + Fraction(1, 2)) - slot
            positions = {p: G.shift(p, steps) for p in sources}
            if any(p is None for p in positions.values()):
                raise TimingError('譜面の先頭より前へは移動できません。')
            if not self.selected:
                return {'positions': positions, 'timing': None}
        else:
            destination = G.shift(self._origin, steps, snap=True)
            if destination is None:
                raise TimingError('譜面の先頭より前へは移動できません。')
            delta = timing.time_at(destination) - self._times[self._origin]
            positions = {p: timing.position_at(t + delta)
                         for p, t in self._times.items()}
        # 残す音符・命令の境目と全移動先をまとめて確かめる。一部だけの書き込みは
        # 禁止。見るのは行き先の小節だけ(ほかの小節は書き換えない)。
        divisions = {}
        for p in positions.values():
            m = int(p)
            den = (p - m).denominator
            old = divisions[m] if m in divisions else self._division_of(m)
            divisions[m] = old * den // math.gcd(old, den)
        if any(n > MAX_DIVISION for n in divisions.values()):
            raise TimingError('時間間隔を保つには上限の%d分割を超えるため、移動を中止しました。' % MAX_DIVISION)
        note_targets = [positions[_head_pos(it)] for it in self.selected]
        if len(set(note_targets)) != len(note_targets):
            raise TimingError('移動先で音符が重なるため、移動を中止しました。')
        # 動かさない音符(連打・風船は終端まで)に落ちるなら中止。書き込みは
        # 1文字ずつの上書きなので、黙って相手の音符が消えていた。
        fixed = self._fixed
        for it in self.selected:
            a = positions[_head_pos(it)]
            b = positions[_tail_pos(it)] if it['tail'] is not None else a
            j = bisect.bisect_right(fixed, (a, a))
            if (j and fixed[j - 1][1] >= a) or (j < len(fixed) and fixed[j][0] <= b):
                raise TimingError('%d小節目で動かさない音符に重なるため、移動を中止しました。'
                                  % (int(a) + 1))
        return {'positions': positions, 'selected': self.selected,
                'commands': self.commands, 'delta': delta, 'timing': timing}


def plan_move_items(text, course_range, items, steps, grid=16, anchor=None,
                    basis="auto"):
    """選択全体を同じ時間(または同じ目盛り数)だけずらす。本文に触る前に
    全行き先を検証する。"""
    return MovePlanner(text, course_range, items, anchor, basis).plan(
        steps, _as_grids(grid))


def op_move_items(text, course_range, items, steps, grid=16, anchor=None,
                  basis="auto"):
    """基準位置をstepsグリッド動かす。間隔の守り方は basis(MOVE_BASES)。"""
    body = course_body_span(text, course_range)
    G = _as_grids(grid)
    steps = int(steps)
    if body is None or not items or steps == 0:
        return None

    plan = plan_move_items(text, course_range, items, steps, G, anchor, basis)
    if plan is None:
        return None
    def dest(p):
        return plan['positions'][Fraction(p)]
    dest_note = dest
    want_cmds = {(str(i.get("name", "")).upper(), _item_pos(i))
                 for i in items if i.get("kind") == "cmd"}
    all_items = chart_items(text, body)
    want_notes = _snap_wants(
        all_items, {_item_pos(i) for i in items if i.get("kind") == "note"})
    sel = [it for it in all_items if _head_pos(it) in want_notes]
    if any(dest_note(_head_pos(it)) is None for it in sel):
        return None                     # 譜面の頭より前へは出せない
    vals = balloon_values(text, course_range)
    new = text
    if sel:
        writes = []
        for it in sel:
            writes.extend(_removal_writes(it))
        for it in sel:
            moves = [(it["head"], it["char"])]
            if it["tail"] is not None:
                moves.append((it["tail"], "8"))
            for addr, ch in moves:
                p = dest_note(Fraction(addr[0]) + Fraction(addr[1], addr[2]))
                m = int(p)
                frac = p - m
                writes.append((m, frac.numerator, frac.denominator, ch))
        new = _apply_writes(new, body, writes)
    # --- 命令 ---
    if want_cmds:
        body_c = course_body_span(new, course_range)
        found = _match_cmds(command_items(new, body_c) if body_c else [],
                            want_cmds,
                            lambda n: n in COMMAND_NAMES or n in _MARKER_BY_NAME)
        for pos, name, value in sorted(found, key=lambda c: c[0], reverse=steps > 0):
            rng_c = (course_range[0],
                     course_range[1] + new.count(chr(10)) - text.count(chr(10)))
            moved_txt = _move_one_command(new, rng_c, pos, name, value, dest(pos))
            if moved_txt is not None:
                new = moved_txt
        new = _join_vacated_lines(
            text, body, new,
            (course_range[0], course_range[1] + new.count(chr(10)) - text.count(chr(10))),
            [(pos, dest(pos)) for pos, _n, _v in found])
    if new == text:
        return None
    # --- BALLOON: を残った風船に合わせて書き直す ---
    moved_ids = {id(it) for it in sel}
    by_pos = {}
    for it in all_items:
        o = it["ord"]
        if o is None or id(it) in moved_ids:
            continue
        by_pos.setdefault(_head_pos(it), vals[o] if o < len(vals) else "5")
    for it in sel:
        o = it["ord"]
        if o is None:
            continue
        by_pos[dest_note(_head_pos(it))] = vals[o] if o < len(vals) else "5"
    body2 = course_body_span(new, course_range)
    out = [by_pos.get(_head_pos(it), "5")
           for it in (chart_items(new, body2) if body2 else [])
           if it["ord"] is not None]
    new = set_balloon_values(new, course_range, out)
    from .note_timing import NoteTiming, TimingError
    final_body = course_body_span(new, (course_range[0], course_range[1] + new.count('\n') - text.count('\n')))
    final_timing = NoteTiming(new, final_body, measure_spans(new, final_body))
    for old, target in plan['positions'].items():
        if plan['timing'] is not None and final_timing.time_at(target) != plan['timing'].time_at(old) + plan['delta']:
            raise TimingError('移動した命令によって時間間隔が変わるため、移動を中止しました。'
                              '「移動の基準」を「目盛り」にすると、命令ごと動かせます。')
    result = _result(text, new, reparse=True)
    if result:
        result['moved_positions'] = plan['positions']
    return result


# --- 命令を動かした跡の行 ---------------------------------------------------

def _note_line_text(line):
    """数字だけの行(末尾の「,」は可)。命令・コメント・空行は False。"""
    code = line.strip()
    if not code or "//" in code:
        return False
    code = code[:-1] if code.endswith(",") else code
    return code.isdigit() and code.isascii()


def _measure_note_lines(text, span):
    """小節 span の中の行を (割合の始まり, 終わり, 行の文字範囲, 数字だけの行か)
    で返す。割合は小節の中の位置(0〜1)。数字の無い行は長さ 0 で並ぶ。"""
    a, b = span
    raw = []
    total = 0
    i = a
    while i < b:
        j = text.find("\n", i, b)
        j = b if j < 0 else j
        line = text[i:j]
        code = line.split("//", 1)[0]
        n = 0 if code.lstrip().startswith("#") else sum(ch.isdigit() for ch in code)
        raw.append((total, total + n, (i, j), _note_line_text(line)))
        total += n
        i = j + 1
    if not total:
        return []
    return [(Fraction(s, total), Fraction(e, total), rng, pure)
            for s, e, rng, pure in raw]


def _join_vacated_lines(old, old_body, new, new_range, moves):
    """命令を動かした跡で、意味なく割れたままの音符の行を1行につなぐ。

    命令は行の途中に書けないので、命令の上下で音符の行は必ず分かれている。
    その命令をよそへ動かすと切れ目だけが残る。動かした先が**その切れ目の
    隣の行の途中**なら、今度はそこでも行が割れて「01」「1」のように細切れに
    なる(友達の段位版で気付いた形 2026-12-19)。その場合だけ跡の切れ目を消す。

    行き先が行の境目のときや、跡の隣の行へ命令が来ないときは、利用者が
    自分で入れた折り返しかもしれないので残す。

    moves は [(元の位置, 行き先), ...](同じ位置の命令は1つずつ並ぶ)。"""
    spans = measure_spans(old, old_body)
    joins = set()
    for pos, dest in moves:
        if dest is None or dest == pos:
            continue
        m = int(pos)
        if not 0 <= m < len(spans):
            continue
        frac = pos - m
        rows = _measure_note_lines(old, spans[m])
        # 跡の上の音符の行(ここで終わる)と、下の音符の行(ここから始まる)。
        # あいだは命令の行だけで、全部が今回動くものでなければならない。
        above = below = None
        for k, (s, e, _r, pure) in enumerate(rows):
            if pure and e == frac and s < e:
                above = k
            if pure and s == frac and s < e and above is not None:
                below = k
                break
        if above is None or below is None:
            continue
        between = rows[above + 1:below]
        if any(s != e or pure for s, e, _r, pure in between):
            continue
        if len(between) != sum(1 for p, _d in moves if p == pos):
            continue                # 動かさない命令が残る — 切れ目は要る
        lo = Fraction(m) + rows[above][0]
        hi = Fraction(m) + rows[below][1]
        if any(d is not None and int(d) == m and lo < d < hi and d != pos
               for _p, d in moves):
            joins.add(pos)
    if not joins:
        return new
    body = course_body_span(new, new_range)
    if body is None:
        return new
    nspans = measure_spans(new, body)
    cuts = []
    for pos in joins:
        m = int(pos)
        if not 0 <= m < len(nspans):
            continue
        rows = _measure_note_lines(new, nspans[m])
        for k in range(len(rows) - 1):
            s0, e0, r0, p0 = rows[k]
            s1, e1, r1, p1 = rows[k + 1]
            if p0 and p1 and e0 == pos - m and s1 == e0 and s0 < e0 < e1 \
                    and not new[r0[0]:r0[1]].rstrip().endswith(","):
                cuts.append((r0[1], r1[0]))     # 上の行の終わり〜下の行の始まり
                break
    for a, b in sorted(cuts, reverse=True):
        new = new[:a].rstrip(" \t\r") + new[b:].lstrip(" \t")
    return new


def _join_deleted_breaks(old, new, course_range, wraps=DEFAULT_WRAPS):
    """命令を消した跡で、割れたままの音符の行を1行につなぐ(2026-12-19)。

    命令を挟むために割れていた行だけをつなぐ。もともと命令を挟まずに
    分かれていた所は、利用者が入れた折り返しなので触らない。命令がちょうど
    折り返しの位置にあったときも残す。折り返しの文字数は、その小節に自分で
    入れた折り返しがあればそれに合わせ、無ければ環境設定の値(wraps)。"""
    if new is None or new == old:
        return new
    body0 = course_body_span(old, course_range)
    rng1 = _shift_range(course_range, old, new)
    body1 = course_body_span(new, rng1)
    if body0 is None or body1 is None:
        return new
    spans0 = list(measure_spans(old, body0))
    spans1 = list(measure_spans(new, body1))
    if len(spans0) != len(spans1):
        return new
    cuts = []
    for (a0, b0), (a1, b1) in zip(spans0, spans1):
        if b1 - a1 == b0 - a0 or old[a0:b0] == new[a1:b1]:
            continue                # 行は減っていない
        rows0 = _measure_note_lines(old, (a0, b0))
        rows1 = _measure_note_lines(new, (a1, b1))
        n0 = [k for k, r in enumerate(rows0) if r[0] < r[1]]
        n1 = [k for k, r in enumerate(rows1) if r[0] < r[1]]
        if len(n0) < 2 or [rows0[k][:2] for k in n0] != [rows1[k][:2] for k in n1]:
            continue                # 小節を組み直した(拍子など)。対応が取れない
        total = len(_measure_notes(old, (a0, b0)))
        at = [int(rows0[k][0] * total) for k in n0]         # 行の頭は何文字目か
        size = [int(rows0[k][1] * total) - p for k, p in zip(n0, at)]
        # 命令を挟まずに分かれていた所 = 自分で入れた折り返し。
        own = [at[i + 1] for i in range(len(n0) - 1) if n0[i + 1] == n0[i] + 1]
        width = wrap_width(total, wraps)
        if own:
            g = total
            for p in own:
                g = math.gcd(g, p)
            if g >= max(size):
                width = g
        if width and max(size) > width:
            width = 0               # 折り返さずに書いている小節
        length = size[0]            # つないだあとの、いまの行の長さ
        for i in range(len(n0) - 1):
            up, low = rows1[n1[i]], rows1[n1[i + 1]]
            vacated = n0[i + 1] > n0[i] + 1 and n1[i + 1] == n1[i] + 1
            joined = length + size[i + 1]
            if (vacated and up[3] and low[3]
                    and (not width or (at[i + 1] % width and joined <= width))):
                cuts.append((up[2][1], low[2][0]))
                length = joined
            else:
                length = size[i + 1]
    for a, b in reversed(cuts):
        new = new[:a].rstrip(" \t\r") + new[b:].lstrip(" \t")
    return new


def _tail_pos(it):
    """連打・風船の終端(8)の位置。終端が無ければ None。"""
    if it["tail"] is None:
        return None
    return Fraction(it["tail"][0]) + Fraction(it["tail"][1], it["tail"][2])


def op_tail_items(text, course_range, items, steps, grid=16):
    """選んだ連打・風船の**終端(8)だけ**を steps ぶん動かす = 長さを変える。

    ゴーゴーの端をつかんだときと同じ考え方(利用者の要望 2026-10-08)。頭は
    動かさないので、複数選んでまとめて伸ばす・縮めることができる。

    行き過ぎは黙って諦める(そのひとつだけ動かさない):
      ・頭に届くか追い越す … 長さ 0 の連打は書けない
      ・次の音符に届く     … 連打の中に音符を飲み込むと譜面が壊れる
    行き先は今のグリッドの目盛へ乗せる(音符を動かすときと同じ)。"""
    body = course_body_span(text, course_range)
    G = _as_grids(grid)
    steps = int(steps)
    if body is None or not items or steps == 0:
        return None
    want = {_item_pos(i) for i in items if i.get("kind") == "tail"}
    if not want:
        return None
    all_items = chart_items(text, body)
    want = _snap_wants(all_items, want, _tail_pos)
    sel = [it for it in all_items if _tail_pos(it) in want]
    if not sel:
        return None
    writes = []
    for it in sel:
        hp, tp = _head_pos(it), _tail_pos(it)
        d = G.shift(tp, steps, snap=True)
        if d is None or d <= hp:
            continue                    # 頭より前へは出せない
        nxt = min((_head_pos(o) for o in all_items
                   if _head_pos(o) > tp and o is not it), default=None)
        if nxt is not None and d >= nxt:
            continue                    # 次の音符を飲み込む
        writes.append((it["tail"][0], it["tail"][1], it["tail"][2], "0"))
        m = int(d)
        frac = d - m
        writes.append((m, frac.numerator, frac.denominator, "8"))
    if not writes:
        return None
    new = _apply_writes(text, body, writes)
    if new == text:
        return None
    return _result(text, new, reparse=True)


def op_delete_items(text, course_range, items, wraps=DEFAULT_WRAPS):
    """選んだオブジェクトを消す(音符は長い音符なら終端ごと、命令は行ごと)。

    命令を消したら、そのために割れていた音符の行もつなぐ。"""
    body = course_body_span(text, course_range)
    if body is None or not items:
        return None
    want_cmds = {(str(i.get("name", "")).upper(), _item_pos(i))
                 for i in items if i.get("kind") == "cmd"}
    all_items = chart_items(text, body)
    want_notes = _snap_wants(
        all_items, {_item_pos(i) for i in items if i.get("kind") == "note"})
    # 終端(8)だけを選んで消したときは、その連打・風船まるごと消す。終端だけ
    # 消えると終わらない連打になってしまう(利用者の要望 2026-10-08)。
    want_tails = _snap_wants(
        all_items, {_item_pos(i) for i in items if i.get("kind") == "tail"},
        _tail_pos)
    sel = [it for it in all_items
           if _head_pos(it) in want_notes or _tail_pos(it) in want_tails]
    new = text
    if sel:
        writes = []
        removed = []
        for it in sel:
            writes.extend(_removal_writes(it))
            if it["ord"] is not None:
                removed.append(it["ord"])
        new = _apply_writes(new, body, writes)
        new = _update_balloons(new, course_range, removed)
    if want_cmds:
        body_c = course_body_span(new, course_range)
        found = _match_cmds(command_items(new, body_c) if body_c else [],
                            want_cmds)
        # 後ろから消す(前の行を消すと後ろの位置がずれるため)
        for pos, name, _value in sorted(found, key=lambda c: c[0], reverse=True):
            m = int(pos)
            frac = pos - m
            rng_c = (course_range[0],
                     course_range[1] + new.count(chr(10)) - text.count(chr(10)))
            if name in _MARKER_BY_NAME:
                kind, which = _MARKER_BY_NAME[name]
                t2 = set_marker(new, rng_c, m, frac.numerator, frac.denominator,
                                kind, which, False)
            elif name == "MEASURE":
                # 拍子は消すときも組み直す。行を消すだけだと、そこから先の
                # 小節が元の拍子に戻って音符の間隔が変わってしまう(実測:
                # 1/1000 を消したら、そのぶんが 2/4 に戻って曲が伸び、音符が
                # 画面から消えたように見えた)。op_measure_remove を参照。
                t2 = op_measure_remove(new, rng_c, m, frac)
            elif name in COMMAND_NAMES:
                t2 = set_command(new, rng_c, m, frac.numerator, frac.denominator,
                                 name, None)
            else:
                t2 = None
            if t2 is not None:
                new = t2
        new = _join_deleted_breaks(text, new, course_range, wraps)
    if new == text:
        return None
    return _result(text, new, reparse=True)


def _addr_of(p):
    """位置(小節単位の分数) → (小節, スロット, 分割数)。"""
    p = Fraction(p)
    m = int(p)
    frac = p - m
    return m, frac.numerator, frac.denominator


def copy_items(text, course_range, items=None, a=None, b=None, grid=16,
               grids=None):
    """選んだもの(または範囲)の**中身**をコピーする。テキストは変えない。

    覚えるのは文字と値、そして**いちばん早いものからの隔たり**。位置を
    そのまま覚えると、貼る先が変わったときに使えない。隔たりは小節単位の
    分数で持つ — 「何グリッドぶん」は拍子が変わると長さが変わるので、
    小節の中の割合で覚えたほうが見た目どおりに貼れる。
    """
    body = course_body_span(text, course_range)
    if body is None:
        return None
    all_items = chart_items(text, body)
    cmds = command_items(text, body)
    vals = balloon_values(text, course_range)
    if items:
        want_notes = _snap_wants(
            all_items,
            {_item_pos(i) for i in items if i.get("kind") == "note"})
        want_cmds = {(str(i.get("name", "")).upper(), _item_pos(i))
                     for i in items if i.get("kind") == "cmd"}
        notes = [it for it in all_items if _head_pos(it) in want_notes]
        picked_cmds = _match_cmds(cmds, want_cmds)
    elif a is not None and b is not None:
        # 拍子が変わる譜面では小節ごとに割る数が違う。
        G = (grid if isinstance(grid, _Grids)
             else _Grids(int(grid), grids))
        notes = _items_in(all_items, a, b, G, False)
        p0 = Fraction(a[0]) + Fraction(a[1], G.at(a[0]))
        p1 = Fraction(b[0]) + Fraction(b[1], G.at(b[0]))
        if p1 < p0:
            p0, p1 = p1, p0
        picked_cmds = [c for c in cmds if p0 <= c[0] <= p1]
    else:
        return None
    out = []
    for it in notes:
        m, i, L = it["head"]
        d = {"kind": "note", "char": it["char"],
             "pos": Fraction(m) + Fraction(i, L), "tail": None,
             "balloon": None}
        if it["tail"] is not None:
            tm, ti, tL = it["tail"]
            d["tail"] = Fraction(tm) + Fraction(ti, tL)
        o = it["ord"]
        if o is not None:
            d["balloon"] = vals[o] if o < len(vals) else "5"
        out.append(d)
    for pos, name, value in picked_cmds:
        out.append({"kind": "cmd", "name": name, "value": value,
                    "pos": Fraction(pos)})
    if not out:
        return None
    base = min(d["pos"] for d in out)
    for d in out:
        d["rel"] = d["pos"] - base
        if d.get("tail") is not None:
            d["tail_rel"] = d["tail"] - base
    return {"base": base, "items": out}


def op_paste_items(text, course_range, clip, dest):
    """コピーしたものを dest(小節単位の分数)から貼る。元のものは残る。

    貼り先が譜面の末尾より後ろでも、足りない小節は set_slot が足してくれる
    (_extend_and_set)。"""
    body = course_body_span(text, course_range)
    if body is None or not clip:
        return None
    items = clip.get("items") or []
    if not items:
        return None
    dest = Fraction(dest)
    if dest < 0:
        return None
    writes = []
    pasted_balloons = {}
    for d in items:
        if d.get("kind") != "note":
            continue
        p = dest + Fraction(d["rel"])
        writes.append(_addr_of(p) + (d["char"],))
        if d.get("tail_rel") is not None:
            writes.append(_addr_of(dest + Fraction(d["tail_rel"])) + ("8",))
        if d.get("balloon") is not None:
            pasted_balloons[p] = d["balloon"]
    # --- 風船の打数は、貼る前の並びを覚えてから書く ---------------------
    vals = balloon_values(text, course_range)
    keep = {}
    for it in chart_items(text, body):
        o = it["ord"]
        if o is None:
            continue
        keep[_head_pos(it)] = vals[o] if o < len(vals) else "5"
    new = _apply_writes(text, body, writes) if writes else text
    # --- 命令 -----------------------------------------------------------
    for d in items:
        if d.get("kind") != "cmd":
            continue
        name = str(d.get("name", "")).upper()
        m, s0, g0 = _addr_of(dest + Fraction(d["rel"]))
        rng_c = (course_range[0],
                 course_range[1] + new.count(chr(10)) - text.count(chr(10)))
        if name in _MARKER_BY_NAME:
            kind, which = _MARKER_BY_NAME[name]
            t2 = set_marker(new, rng_c, m, s0, g0, kind, which, True)
        elif name in COMMAND_NAMES:
            t2 = set_command(new, rng_c, m, s0, g0, name, d.get("value"))
        else:
            t2 = None               # 知らない命令は貼らない(#DELAY など)
        if t2 is not None:
            new = t2
    if new == text:
        return None
    # --- BALLOON: を並べ直す(貼った風船のぶんを挟む) --------------------
    if keep or pasted_balloons:
        keep.update(pasted_balloons)
        body2 = course_body_span(new, course_range)
        out = [keep.get(_head_pos(it), "5")
               for it in (chart_items(new, body2) if body2 else [])
               if it["ord"] is not None]
        new = set_balloon_values(new, course_range, out)
    return _result(text, new, reparse=True)


def op_transform(text, course_range, a, b, grid, mode):
    """範囲(b が None ならカーソルの1点)の音符を W=flip / Q=size で入れ替える。"""
    body = course_body_span(text, course_range)
    table = _FLIP if mode == "flip" else _SIZE if mode == "size" else None
    if body is None or table is None:
        return None
    single = b is None
    hits = _items_in(chart_items(text, body), a, b if b else a, grid, single)
    writes = []
    sound = None
    for it in hits:
        c = table.get(it["char"])
        if c is None:
            continue
        m, i, L = it["head"]
        writes.append((m, i, L, c))
        sound = sound or c
    if not writes:
        return None
    new = _apply_writes(text, body, writes)
    visual = []
    if single and len(writes) == 1 and writes[0][3] in _SMALL:
        visual = [(a[0], a[1], _as_grids(grid).at(a[0]), writes[0][3])]
    return _result(text, new, sound=sound, visual=visual, reparse=not visual)


def op_transform_items(text, course_range, items, mode):
    """**選んだ音符**を W=flip / Q=size で入れ替える(帯ではなく選択が相手)。

    消す操作(op_delete_items)は前から選んだ音符を見ていたのに、反転と
    大小の切り替えは帯しか見ていなかった。クリックで音符を選んだだけ
    (帯が張られていない)ときに、カーソルの1個しか変わらなかった
    (利用者の選択 2026-11-07)。
    """
    body = course_body_span(text, course_range)
    table = _FLIP if mode == "flip" else _SIZE if mode == "size" else None
    if body is None or table is None or not items:
        return None
    all_items = chart_items(text, body)
    want = _snap_wants(
        all_items, {_item_pos(i) for i in items if i.get("kind") == "note"})
    if not want:
        return None
    writes = []
    sound = None
    for it in all_items:
        if _head_pos(it) not in want:
            continue
        c = table.get(it["char"])
        if c is None:
            continue                    # 連打・風船は入れ替えない
        m, i, L = it["head"]
        writes.append((m, i, L, c))
        sound = sound or c
    if not writes:
        return None
    new = _apply_writes(text, body, writes)
    return _result(text, new, sound=sound, reparse=True)


def append_measures(text, course_range, count, grid=16):
    """譜面の末尾に、空の小節を count 個足す(利用者の希望 2026-11-06)。

    「終了位置の設定」= 赤い線の所まで敷き詰める、の中身。足す小節の
    分割は、いまの最後の小節に合わせる — 16分で書いてきた譜面に 4分の
    小節が混ざると、あとで打ち込むときに割り直しが要るため。

    count が 0 以下なら何もしない(None)。
    """
    count = int(count)
    if count <= 0:
        return None
    body = course_body_span(text, course_range)
    if body is None:
        return None
    spans = measure_spans(text, body)
    if not spans:
        return None
    # 分割は**中身のある最後の小節**に合わせる。末尾の塊が #END だけ、の
    # ように音符の無い所を掴むと、呼ばれたときの grid へ落ちてしまう。
    g = int(grid)
    for sp in reversed(spans):
        notes = _measure_notes(text, sp)
        if notes:
            g = len(notes)
            break
    new, _n = _append_empty_measures(text, body, spans, count, g)
    return new if new != text else None


def ensure_trailing_measure(text, course_range, grid=16):
    """譜面の末尾に、空の小節を**常に1つ**用意しておく(利用者の指定
    2026-10-04)。

    最後の小節がもう空なら何もしない — 書くたびに1つずつ増えてしまう。
    末尾より先へ打てること自体は前からできる(set_slot が足りない小節を
    足す)が、打つ場所が見えていないと狙えない。
    """
    body = course_body_span(text, course_range)
    if body is None:
        return None
    spans = measure_spans(text, body)
    if not spans:
        return None
    notes = _measure_notes(text, spans[-1])
    if not notes or set(notes) == {"0"}:
        return None                 # もう空の小節が末尾にある
    new, _n = _append_empty_measures(text, body, spans, 1, int(grid))
    return new if new != text else None


# ---------------------------------------------------------------------------
# 選んだ音符にまとめて付ける(スクロール / BPM / ゴーゴー / 小節線)
# ---------------------------------------------------------------------------
# 「選んだ音符すべてに」という指定(利用者 2026-10-04)。間に選んでいない音符を
# 挟まないものを**ひとかたまり**として扱い、かたまりごとに1回だけ書く。
#   10001000 の両方を選んでゴーゴー → 10/00/10/00 と ON/OFF が切り替わる

def _runs_of_items(text, body, items):
    """選んだ音符のかたまり [(頭の住所, 終わりの住所)]。住所は (小節, 位置, 分割数)。

    **隙間があればそこで切れる。** 10001000 の両方を選んだら、ひとつながりでは
    なく2つのかたまりになる — 利用者の指定どおり 10/00/10/00 と ON/OFF が
    切り替わる(2026-10-04)。連打・風船は終端(8)までをひとつと見る。"""
    want = {_item_pos(i) for i in items if i.get("kind") == "note"}
    if not want:
        return []
    all_items = chart_items(text, body)
    want = _snap_wants(all_items, want)
    runs = []
    cur = None
    for it in all_items:
        if _head_pos(it) not in want:
            continue
        tail = it["tail"] or it["head"]
        if cur is not None and it["head"] == _next_addr(text, body, cur[1]):
            cur[1] = tail           # 隙間なく続いている
        else:
            if cur is not None:
                runs.append((cur[0], cur[1]))
            cur = [it["head"], tail]
    if cur is not None:
        runs.append((cur[0], cur[1]))
    return runs


def _addr_pos(addr):
    """住所 (小節, 位置, 分割数) → 位置(小節単位の分数)。"""
    m, i, L = addr
    return Fraction(int(m)) + Fraction(int(i), int(L) or 1)


def _picked_notes(text, body, items):
    """選んだ音符を譜面の順に [(頭の住所, 終わりの住所)]。

    連打・風船は終端(8)までをひとつと見る(_runs_of_items と同じ)。"""
    want = {_item_pos(i) for i in items if i.get("kind") == "note"}
    if not want:
        return []
    all_items = chart_items(text, body)
    want = _snap_wants(all_items, want)
    out = []
    for it in all_items:
        if _head_pos(it) in want:
            out.append((it["head"], it["tail"] or it["head"]))
    return out


def _gap_after(text, body, picked_one):
    """その音符から**次の音符**までの隔たり。次が無ければ 0。

    1つだけ選んだときの帯の長さを決めるのに使う(選んだものの中には
    「次」が無いため)。"""
    head, tail = picked_one
    here = _addr_pos(head)
    end = _addr_pos(tail)
    for it in chart_items(text, body):
        p = _head_pos(it)
        if p > end:
            return p - here
    return Fraction(0)


def _off_cover(text, body, kind, nxt):
    """外すときの終わり。そこがまだ帯の途中なら、**その帯の終わりまで**伸ばす。

    「音符ごとに半分」で付けた帯は最後の音符より後ろまで続くので、選んだ
    音符の範囲だけで外すと、後ろに短いゴーゴーが取り残されていた。"""
    lines = _region_lines(text, body, kind)
    # 位置キーは (小節, 小節の中の割合)。通し分数ではないので揃えて比べる。
    k1 = _key(nxt[0], nxt[1], nxt[2])
    if not _state_through(lines, k1):
        return nxt
    ends = [k for k, on, _s, _e in lines if k >= k1 and not on]
    if not ends:
        return nxt
    m, frac = min(ends)
    return (m, frac.numerator, frac.denominator)


def _bands_cover(text, body, picked):
    """選んだものを覆う1本の帯。終わりは**次の音符**か、その手前に小節線が
    来るならその小節線の位置(利用者の指定 2026-10-08)。

    「ゴーゴー開始」を押したときの覆い方。帯の終わりが次の音符にぴったり
    重なるので、ゴーゴーの炎が次の音符まで続いて見える。小節をまたぐ所では
    小節線で切る — 小節の頭からゴーゴーが始まるほうが譜面として読みやすい。"""
    head, tail = picked[0][0], picked[-1][1]
    end_pos = _addr_pos(tail)
    nxt = None
    for it in chart_items(text, body):
        p = _head_pos(it)
        if p > end_pos:
            nxt = p
            break
    bar = Fraction(int(end_pos) + 1)        # 次の小節線
    if nxt is None or bar <= nxt:
        # 小節線のほうが先(または次の音符が無い)。
        n_measures = len(measure_spans(text, body))
        if bar > n_measures:
            return [(head, _next_addr(text, body, tail))]
        return [(head, (int(bar), 0, 1))]
    return [(head, _addr_of(nxt))]


def _bands_span(text, body, picked):
    """選んだものの**最初から最後まで**を1本の帯に(利用者の指定 2026-10-08)。"""
    return [(picked[0][0], _next_addr(text, body, picked[-1][1]))]


def _bands_each(text, body, picked):
    """音符ごとに「次の音符との隔たりの半分」の帯(利用者の指定 2026-10-08)。

    10001000 を両方選べば 10/00/10/00 と ON/OFF が切り替わる。いちばん
    後ろの音符は「次」が無いので、1つ前と同じ隔たりを使う(等間隔に選んだ
    ときに最後だけ長さが変わらないため)。1つだけ選んだときは譜面の次の
    音符までを見る。

    連打・風船は、半分が終端(8)より手前に来ても**その音符ぶんは必ず**帯に
    入れる — 途中でゴーゴーが切れると連打の後半だけ色が変わる。"""
    heads = [_addr_pos(h) for h, _t in picked]
    gaps = [heads[i + 1] - heads[i] for i in range(len(heads) - 1)]
    if gaps:
        gaps.append(gaps[-1])
    else:
        gaps = [_gap_after(text, body, picked[0])]
    out = []
    for (h, t), p, d in zip(picked, heads, gaps):
        least = _next_addr(text, body, t)
        end = _addr_of(p + d / 2) if d > 0 else least
        if t != h:
            # 連打・風船は終端(8)まで必ず入れる。
            if _addr_pos(end) <= _addr_pos(least):
                end = least
        elif _addr_pos(end) <= p:
            # ふつうの音符は、半分が文字1つぶんより短くてもそのまま細かく
            # 割って置く(小節を割り直す)。長さ 0 だけは避ける。
            end = least
        out.append((h, end))
    return out


def _next_addr(text, body, addr):
    """住所の「次の位置」。小節の終わりなら次の小節の頭。"""
    m, i, L = addr
    if i + 1 < L:
        return (m, i + 1, L)
    spans = measure_spans(text, body)
    if m + 1 >= len(spans):
        return (m + 1, 0, L)        # 譜面の外。set_region 側で落ちる
    nL = len(_measure_notes(text, spans[m + 1])) or L
    return (m + 1, 0, nL)


def _shift_range(course_range, old, new):
    return (course_range[0],
            course_range[1] + new.count(chr(10)) - old.count(chr(10)))


def op_command_items(text, course_range, items, name, value):
    """選んだ音符**すべて**の前に命令を置く(#SCROLL / #BPMCHANGE)。

    かたまりの頭だけに1行、という作りだった(2026-10-04)が、利用者の指定で
    選んだ1つ1つの前に入れる形に変えた(2026-10-05)。「もうその値で効いて
    いるから書かない」という間引きもやめ — 選んだ所に行が見えないと、後から
    値を変えるときにどこを触ればよいか分からない。
    同じ位置に同じ命令が既にあるときは set_command が書き換えるので、二重に
    は増えない。ゴーゴー / 小節線(op_region_items)は帯で囲う話なので、
    かたまりのままにしてある(利用者が「GOGO は別」と明言)。"""
    body = course_body_span(text, course_range)
    name = str(name or "").upper()
    if body is None or not items or name not in COMMAND_NAMES:
        return None
    # 連打・風船の終端(8)は chart_items が項目にしないので、頭だけが残る。
    want = {_item_pos(i) for i in items if i.get("kind") == "note"}
    if not want:
        return None
    all_items = chart_items(text, body)
    want = _snap_wants(all_items, want)
    targets = [it["head"] for it in all_items
               if _head_pos(it) in want]
    if not targets:
        return None
    new = text
    # 後ろの音符から書く(前へ入れると後ろの行がずれる)
    for head in sorted(targets, reverse=True):
        r = set_command(new, _shift_range(course_range, text, new),
                        head[0], head[1], head[2], name, value)
        if r is not None:
            new = r
    if new == text:
        return None
    return _result(text, new, reparse=True)


def op_region_items(text, course_range, items, kind, on, mode="runs"):
    """選んだ音符を帯で囲む(ゴーゴー / 小節線)。

    囲うのは [頭, 終わりの次) — 音符そのものだけが帯に入り、後ろの空きは
    入らない。mode で帯の切り方を選ぶ:

      "span"  … 選んだものの最初から最後までを1本に(ゴーゴーの既定)
      "cover" … span と同じだが、終わりを**次の音符**(その手前に小節線が
                来るならその小節線)まで伸ばす(「ゴーゴー開始」ボタン)
      "each"  … 音符ごとに「次の音符との隔たりの半分」ずつ
      "runs"  … 隙間で切る(小節線の隠す/出す。2026-10-04 の作り)
    """
    body = course_body_span(text, course_range)
    kind = str(kind or "").upper()
    if body is None or not items or kind not in REGION_COMMANDS:
        return None
    if mode in ("span", "each", "cover"):
        picked = _picked_notes(text, body, items)
        if not picked:
            return None
        bands = ({"span": _bands_span, "cover": _bands_cover,
                  "each": _bands_each}[mode])(text, body, picked)
        if not on and mode in ("span", "cover"):
            bands = [(h, _off_cover(text, body, kind, n)) for h, n in bands]
    else:
        # 隙間で切ったかたまりは「終わりの音符」で返るので、終わりの**次**を
        # 帯の切れ目にする(帯は [頭, 終わりの次))。
        bands = [(head, _next_addr(text, body, tail))
                 for head, tail in _runs_of_items(text, body, items)]
    if not bands:
        return None
    new = text
    # 後ろの帯から入れる。前に入れた行で本文の長さが変わっても、住所は
    # 「小節と割合」なので指す場所は動かない。
    for head, nxt in sorted(bands, key=lambda r: _addr_pos(r[0]),
                            reverse=True):
        body_n = course_body_span(new, _shift_range(course_range, text, new))
        if body_n is None:
            break
        # 帯の両端が**同じ小節で違う分母**になることがある(「半分」の帯は
        # 音符より細かい所で終わる)。素直に {小節: 分母} を作ると片方が
        # 上書きで消えて、終わりが小節の外を指していた。小節ごとに最小
        # 公倍数へそろえてから渡す。
        divs = {}
        for m, _i, L in (head, nxt):
            cur = divs.get(m, 1)
            divs[m] = cur * L // math.gcd(cur, L)
        a = (head[0], head[1] * divs[head[0]] // head[2])
        b = (nxt[0], nxt[1] * divs[nxt[0]] // nxt[2])
        G = _Grids(16, divs)
        r = set_region(new, _shift_range(course_range, text, new),
                       a, b, G, kind, bool(on))
        if r is not None:
            new = r
    if new == text:
        return None
    return _result(text, new, reparse=True)


def run_op(text, course_range, op):
    """画面から来た操作 dict を実行する。変化が無ければ None。

    op の形:
      {"kind": "key",    "a": (小節, スロット), "grid": G, "char": "1"〜"4"}
      {"kind": "place",  "a": ..., "grid": G, "char": "0"〜"4"}  (数字キー)
      {"kind": "long",   "a": ..., "b": ..., "grid": G, "char": "5"/"6"/"7"/"9"}
      {"kind": "delete", "a": ..., "b": None か住所, "grid": G}
      {"kind": "transform_items", "items": [...], "mode": "flip"/"size"}
      {"kind": "fill",   "a": ..., "b": 住所, "grid": G, "char": "1"〜"4"}
      {"kind": "flip" / "size", "a": ..., "b": None か住所, "grid": G}

    "grids" を {小節: いくつに割るか} で添えられる。拍子が変わる譜面では
    1小節に入るグリッドの数が小節ごとに違うので、範囲の操作はこちらを見る
    (添えなければ全小節 G。4/4 だけの譜面では結果は変わらない)。
    """
    kind = op.get("kind")
    g = _Grids(int(op.get("grid", 16)), op.get("grids"))
    # 選んだオブジェクトへの操作は住所(a/b)を使わない。下の「a が無ければ
    # 何もしない」より前で受ける。
    if kind == "move_items":
        anchor = op.get('anchor')
        return op_move_items(text, course_range, op.get("items") or [],
                             int(op.get("steps", 0)), g,
                             Fraction(*anchor) if anchor is not None else None,
                             op.get("basis") or "auto")
    if kind == "tail_items":
        return op_tail_items(text, course_range, op.get("items") or [],
                             int(op.get("steps", 0)), g)
    if kind == "append_measures":
        new = append_measures(text, course_range, op.get("count", 0),
                              int(op.get("grid", 16)))
        return None if new is None else {"text": new, "reparse": True}
    if kind == "delete_items":
        return op_delete_items(text, course_range, op.get("items") or [],
                               op.get("wraps") or DEFAULT_WRAPS)
    if kind == "transform_items":
        return op_transform_items(text, course_range, op.get("items") or [],
                                  str(op.get("mode") or "flip"))
    if kind == "paste_items":
        return op_paste_items(text, course_range, op.get("clip"),
                              op.get("dest"))
    if kind == "command_items":
        return op_command_items(text, course_range, op.get("items") or [],
                                op.get("name"), op.get("value"))
    if kind == "region_items":
        return op_region_items(text, course_range, op.get("items") or [],
                               op.get("region"), op.get("on", True),
                               str(op.get("mode") or "runs"))
    if kind == "lyric_end":
        return op_lyric_end(text, course_range, Fraction(*op["head"]), Fraction(*op["dest"]))
    if kind == "command_value":
        p = op.get("pos") or (0, 1)
        return op_command_value(text, course_range, Fraction(int(p[0]), int(p[1])),
                                str(op.get("name", "")).upper(), op.get("value"))
    a = tuple(op["a"]) if op.get("a") is not None else None
    b = tuple(op["b"]) if op.get("b") is not None else None
    if a is None:
        return None
    # 1点だけを指す操作には、その小節の分割数(int)を渡す。範囲の操作には
    # _Grids をそのまま渡して、小節ごとの数を見てもらう。
    ga = g.at(a[0])
    if kind == "key":
        return op_key(text, course_range, a[0], a[1], ga, op["char"])
    if kind == "balloon_count":
        return op_balloon_count(text, course_range, a[0], a[1], ga,
                                int(op["count"]))
    if kind == "place":
        return op_place(text, course_range, a[0], a[1], ga, op["char"])
    if kind == "long" and b is not None:
        return op_long(text, course_range, a, b, g, op["char"])
    if kind == "delete":
        return op_delete(text, course_range, a, b, g)
    if kind == "fill" and b is not None:
        return op_fill(text, course_range, a, b, g, op["char"])
    if kind in ("flip", "size"):
        return op_transform(text, course_range, a, b, g, kind)
    if kind == "move" and b is not None:
        return op_move(text, course_range, a, b, g, int(op.get("delta", 0)))
    if kind == "command":
        return op_command(text, course_range, a[0], a[1], ga, op.get("name", ""),
                          op.get("value"), op.get("wraps") or DEFAULT_WRAPS)
    if kind == "measure_insert":
        return op_measure_insert(text, course_range, a[0], op.get("value"))
    if kind == "meter_split":
        return op_meter_split(text, course_range, op.get("items"))
    if kind == "marker":
        return op_marker(text, course_range, a[0], a[1], ga,
                         str(op.get("region", "")).upper(),
                         str(op.get("which", "on")), bool(op.get("present", True)),
                         op.get("wraps") or DEFAULT_WRAPS)
    if kind == "marker_move" and b is not None:
        return op_marker_move(text, course_range, a, b, g,
                              str(op.get("region", "")).upper(),
                              str(op.get("which", "on")))
    if kind == "region" and b is not None:
        return op_region(text, course_range, a, b, g, str(op.get("region", "")).upper(),
                         bool(op.get("on", True)))
    return None


# ---------------------------------------------------------------------------
# 命令(#BPMCHANGE / #SCROLL)をカーソルの位置に置く
# ---------------------------------------------------------------------------
# 音符と同じ「何小節目の何番目」の住所で、命令の行を1行足す/書き換える/消す。
# テキストの差分は最小にする:
#   ・小節の頭(スロット 0)なら、その小節の最初の音符行の手前に1行足す。
#   ・途中なら、その位置の音符の手前で音符行を2つに割って、間に1行足す。
#   ・位置が今の分割数の文字の切れ目に来ないときだけ、音符と同じやり方で
#     小節を細かく組み直してから足す(既存の命令行は同じ割合の位置に残る)。
# 同じ位置に同じ命令がもうあれば、足さずに値を書き換える(二重に書かない)。

COMMAND_NAMES = ("BPMCHANGE", "SCROLL", "MEASURE", "LYRIC")


def _fmt_number(v):
    """150.0 → "150"、1.25 → "1.25"。小数は6桁まで。"""
    s = ("%.6f" % float(v)).rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _fmt_value(name, value):
    """命令の値を行に書く形へ。おかしな値なら None(置かない)。

    #MEASURE は "7/8" の形、#LYRIC は文字そのまま。ほかは数として書く。"""
    if name == "LYRIC":
        # 歌詞は**文字がそのまま値**(利用者の要望 2026-11-07)。行を壊す
        # 改行とコメント記号だけ落として、あとは手を入れない。
        #
        # **空文字もそのまま通す。** 文字の無い `#LYRIC` は「ここで歌詞を
        # 消す」という立派な命令なので、置けないと困る(利用者の指定
        # 2026-11-07)。命令そのものを消すのは value=None のほう。
        s = str(value).replace(chr(13), " ").replace(chr(10), " ")
        return s.split("//")[0].strip()
    if name == "MEASURE":
        mt = parse_meter(str(value).replace(" ", ""), strict=True)
        return None if mt is None else fmt_meter(*mt)
    try:
        return _fmt_number(value)
    except (TypeError, ValueError):
        return None


def _chunk_lines(chunk):
    """小節テキストの各行を (行頭オフセット, 行, その行より前にある音符の数) で返す。

    数え方は _nth_digit_offset / parse_measure_lines と同じ(命令行と行コメントの
    中の数字は数えない、行末コメントの中も数えない)。"""
    out = []
    count = 0
    pos = 0
    for line in chunk.split("\n"):
        out.append((pos, line, count))
        stripped = line.strip()
        if not (stripped.startswith("#") or stripped.startswith("//")):
            code = line.split("//", 1)[0]
            count += sum(1 for c in code if c in "0123456789")
        pos += len(line) + 1
    return out


def _command_name(line):
    s = line.split("//", 1)[0].strip()
    if not s.startswith("#"):
        return None
    return s.split()[0][1:].upper() if s.split() else None


def _find_command(chunk, L, m_key, name):
    """小節テキストの中で、位置 m_key(割合)にある命令 name の行。
    戻り値 (行頭オフセット, 行) か None。"""
    for off, line, idx in _chunk_lines(chunk):
        if _command_name(line) != name:
            continue
        pos = Fraction(idx, L) if L else Fraction(0)
        if pos == m_key:
            return off, line
    return None


def command_at(text, course_range, m, slot, grid, name):
    """(小節, スロット) にある命令 name の値(文字列)。無ければ None。"""
    body = course_body_span(text, course_range)
    if body is None or grid <= 0:
        return None
    spans = measure_spans(text, body)
    if not (0 <= m < len(spans)):
        return None
    a, b = spans[m]
    chunk = text[a:b]
    L = len(_measure_notes(text, (a, b)))
    hit = _find_command(chunk, L, Fraction(int(slot), int(grid)), name)
    if hit is None:
        return None
    parts = hit[1].split("//", 1)[0].split()
    return parts[1] if len(parts) > 1 else ""


def _append_empty_measures(text, body, spans, count, grid):
    """本文の最後の小節の後ろに、空の小節を count 個足す。"""
    ins = spans[-1][1] if spans else body[0]
    wrap = _wrap_for(grid)
    chunks = []
    for _ in range(count):
        s = "0" * grid
        lines = [s[j:j + wrap] for j in range(0, grid, wrap)] if (wrap and grid > wrap) else [s]
        lines[-1] += ","
        chunks.append("\n".join(lines))
    prefix = "" if (ins == 0 or text[ins - 1] == "\n") else "\n"
    added = prefix + "\n".join(chunks) + "\n"
    return text[:ins] + added + text[ins:], len(added)


def _resubdivide(text, span, slot, grid):
    """小節を、(slot/grid) の位置が文字の切れ目になる分割数へ組み直す。

    set_slot の再分割と同じ考え方(情報を落とさない最小の分割数と grid の
    最小公倍数)。戻り値 (新しい text, 新しい小節の範囲) か None。"""
    a, b = span
    chunk = text[a:b]
    parsed = parse_measure_lines(chunk)
    measure = next((p for p in parsed if p["type"] == "measure"), None)
    if measure is None:
        return None
    notes = measure["notes"]
    L = len(notes)
    if L == 0:
        target = grid
        measure["notes"] = "0" * grid
    else:
        mm = min_len(notes) or grid
        target = mm * grid // math.gcd(mm, grid)
        if target > MAX_DIVISION:
            return None
        converted = convert_notes(notes, target)
        if len(converted) != target:
            return None
        measure["breaks"] = [(min(target, (bi * target) // L), ln)
                             for bi, ln in measure["breaks"]]
        measure["notes"] = converted
    rep = render_converted(parsed, target, _wrap_for(target))
    if chunk.endswith("\n") and not rep.endswith("\n"):
        rep += "\n"
    return text[:a] + rep + text[b:], (a, a + len(rep))


def set_command(text, course_range, m, slot, grid, name, value):
    """(小節, スロット) に命令 name を value で置く。value が None なら消す。

    戻り値は新しい text。変化が無ければ None。"""
    name = str(name).upper()
    if name not in COMMAND_NAMES or grid <= 0 or m < 0 or not (0 <= slot < grid):
        return None
    body = course_body_span(text, course_range)
    if body is None:
        return None
    spans = measure_spans(text, body)
    if m >= len(spans):
        if value is None:
            return None
        # 譜面の末尾より先。足りない小節を空で作ってから置く。
        # course_range は足す前の行番号(#END の行はずれている)なので、
        # 本文の終わりは足した文字数ぶん後ろへ伸ばして使う。
        text, added = _append_empty_measures(text, body, spans, m - len(spans) + 1, grid)
        body = (body[0], body[1] + added)
        spans = measure_spans(text, body)
    a, b = spans[m]
    chunk = text[a:b]
    L = len(_measure_notes(text, (a, b)))
    key = Fraction(int(slot), int(grid))
    if value is None:
        new_line = None
    else:
        v = _fmt_value(name, value)
        if v is None:
            return None
        # 値が空の命令(文字の無い #LYRIC)は名前だけの行にする。
        new_line = ("#%s %s" % (name, v)) if v != "" else ("#" + name)

    # --- 同じ位置に同じ命令があれば、書き換える / 消す ---
    hit = _find_command(chunk, L, key, name)
    if hit is not None:
        off, line = hit
        start = a + off
        end = start + len(line)
        if new_line is None:
            # 行ごと消す(改行も)。
            if end < len(text) and text[end] == "\n":
                end += 1
            return text[:start] + text[end:]
        indent = line[: len(line) - len(line.lstrip())]
        comment = line.split("//", 1)
        rep = indent + new_line + ((" //" + comment[1]) if len(comment) > 1 else "")
        return None if rep == line else text[:start] + rep + text[end:]
    if new_line is None:
        return None
    return _insert_line_at(text, (body[0], body[1]), spans, m, slot, grid, new_line)


def _insert_line_at(text, body, spans, m, slot, grid, new_line):
    """(小節, スロット) の位置に命令の行 new_line を1行差し込む。

    小節は既にあること(末尾より先は呼ぶ側で足しておく)。位置が今の分割数の
    文字の切れ目に来ないときは、音符と同じやり方で小節を組み直してから入れる。
    戻り値は新しい text か None。"""
    if not (0 <= m < len(spans)):
        return None
    a, b = spans[m]
    L = len(_measure_notes(text, (a, b)))
    if L == 0 or (slot * L) % grid != 0:
        r = _resubdivide(text, (a, b), slot, grid)
        if r is None:
            return None
        text, (a, b) = r
        L = len(_measure_notes(text, (a, b)))
    chunk = text[a:b]
    idx = slot * L // grid
    off = _nth_digit_offset(chunk, idx)
    if off is None:
        return None
    line_start = chunk.rfind("\n", 0, off) + 1
    if chunk[line_start:off].strip() == "":
        # 音符行の頭。その行の手前に1行足す(小節の頭もここ)。
        pos = a + line_start
        return text[:pos] + new_line + "\n" + text[pos:]
    # 音符行の途中。そこで行を割って間に入れる。
    pos = a + off
    return text[:pos] + "\n" + new_line + "\n" + text[pos:]


def op_lyric_end(text, course_range, head, dest):
    """歌詞本体の開始位置を保ち、停止行だけを一度の編集で移す。"""
    body = course_body_span(text, course_range)
    if body is None:
        return None
    lyrics = [(p, v) for p, n, v in command_items(text, body) if n == "LYRIC"]
    idx = next((i for i, (p, v) in enumerate(lyrics) if p == head and v), None)
    if idx is None or dest <= head:
        return None
    course_end = Fraction(len(measure_spans(text, body)))
    stop = None
    following = idx + 1
    if following < len(lyrics) and not lyrics[following][1]:
        stop = lyrics[following][0]
        following += 1
    limit = lyrics[following][0] if following < len(lyrics) else course_end
    dest = min(dest, limit)
    if dest == (stop if stop is not None else limit):
        return None
    new, rng = text, course_range
    if stop is not None:
        frac = stop % 1
        new = set_command(text, rng, int(stop), frac.numerator, frac.denominator, "LYRIC", None)
        if new is None:
            return None
        rng = (rng[0], rng[1] + new.count("\n") - text.count("\n"))
    # 次の歌詞・曲末では自然に終わる。隣の歌詞を停止行で上書きしない。
    if dest < limit:
        frac = dest % 1
        new = set_command(new, rng, int(dest), frac.numerator, frac.denominator, "LYRIC", "")
    return None if new is None else _result(text, new, reparse=True)


def op_command(text, course_range, m, slot, grid, name, value,
               wraps=DEFAULT_WRAPS):
    # 拍子は音符の間隔を変えてしまうので、置くだけでなく後ろを組み直す
    # (op_measure の説明を参照)。**カーソルが小節の途中なら、その位置から**
    # 変える(そこで小節を切る)。
    if str(name).upper() == "MEASURE" and value is not None:
        return op_measure(text, course_range, m, value,
                          Fraction(int(slot), int(grid)) if grid else 0)
    new = set_command(text, course_range, m, slot, grid, name, value)
    if new is None:
        return None
    if value is None:
        new = _join_deleted_breaks(text, new, course_range, wraps)
    return _result(text, new, reparse=True)


# ---------------------------------------------------------------------------
# 拍子を変える(後ろを組み直す)
# ---------------------------------------------------------------------------
# TJA の小節は「書いてある文字の数」で等分されるので、拍子(#MEASURE)だけを
# 変えて文字数をそのままにすると、1文字ぶんの長さが変わって音符の間隔が
# 詰まる(4/4 の16文字をそのまま 3/4 にすると 3/4 の速さになる)。
#
# 利用者の指定(2026-09-27)は「拍子をいじっても音符の間隔はそのまま」。
# つまり **音符は1つも動かさず、小節線の位置だけが変わる**(PeepoDrumKit と
# 同じ考え方)。そのためには、入りきらなくなった音符を次の小節へ送る必要が
# あり、それは譜面の終わりまで連鎖する。ここでやっているのはその組み直し:
#
#   1. 変える小節から後ろの中身(音符・命令の行)を、**拍**で拾い直す。
#   2. 新しい拍子で小節を切り直し、各小節に入るものを並べ直す。
#      小節の文字数はその小節に入る位置の分母の最小公倍数(必要なぶんだけ)。
#   3. 譜面の長さ(拍の合計)は変えない。足りないぶんは空小節で埋める。
#
# 拍子は小節の頭にしか置かない。小節の途中に書かれた #MEASURE は、解析側が
# 「その小節の残りの音符だけ」に効かせる形になっていて(tja_analyzer の
# measure_val)、意味が定まらないため。カーソルが小節の途中にあるときは、
# その小節の頭へ寄せる。
_DEFAULT_METER = (4, 4)
#: 組み直しで作る小節の数の上限(暴走よけ)。
_REFLOW_MAX_MEASURES = 100000


def _parse_meter(value):
    """"3/4" → (3, 4)。おかしな値なら None。"""
    return parse_meter(value, strict=True)


def _meter_beats(meter):
    """拍子 → 1小節の長さ(4分音符いくつぶん)。4/4 なら 4。"""
    return Fraction(4) * Fraction(meter[0]) / Fraction(meter[1])


def _command_value_text(line):
    """"#MEASURE 3/4 //ここから" → "3/4"。"""
    s = line.split("//", 1)[0].strip()
    parts = s.split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


def _meters_by_measure(text, spans):
    """小節ごとの拍子を頭から追って [(num, den)] で返す。"""
    out = []
    cur = _DEFAULT_METER
    for a, b in spans:
        for _off, line, _idx in _chunk_lines(text[a:b]):
            if _command_name(line) == "MEASURE":
                mt = _parse_meter(_command_value_text(line))
                if mt:
                    cur = mt
                break
        out.append(cur)
    return out


#: 分岐まわりの命令。これがある譜面では組み直さない(op_measure を参照)。
_BRANCH_COMMANDS = ("BRANCHSTART", "BRANCHEND", "N", "E", "M", "SECTION",
                    "LEVELHOLD")


def _has_branch(text, spans, m0):
    """m0 以降(と、分岐の途中から始めていないかの確認で全体)に分岐があるか。"""
    for a, b in spans:
        for _off, line, _idx in _chunk_lines(text[a:b]):
            if _command_name(line) in _BRANCH_COMMANDS:
                return True
    return False


def _elements_from(text, spans, m0, meters):
    """m0 以降の中身を「m0 の頭からの拍」で拾う。

    戻り値は ([(拍, 種類, 中身)], 拾った拍の合計, 細かさ)。種類は "note"(音符
    1文字)か "line"(命令行・コメント行をそのまま)。休みの 0 は拾わない
    (並べ直すときに埋める)。同じ拍では行が先、音符が後。

    細かさは [(始まりの拍, 終わりの拍, 1拍あたりの文字数)]。元の譜面が
    16分で書いてあったなら並べ直したあとも16分で書きたい — 音符の位置だけ
    から決めると、8分しか無い小節が "111111," のように書き換わってしまい、
    見た目が別物になるため。"""
    out = []
    dens = []
    beat = Fraction(0)
    for m in range(m0, len(spans)):
        a, b = spans[m]
        chunk = text[a:b]
        notes = _measure_notes(text, (a, b))
        span = _meter_beats(meters[m])
        L = len(notes)
        for _off, line, idx in _chunk_lines(chunk):
            s = line.strip()
            if not s.startswith("#") and not s.startswith("//"):
                continue
            frac = Fraction(idx, L) if L else Fraction(0)
            out.append((beat + span * frac, "line", s))
        for i, ch in enumerate(notes):
            if ch != "0":
                out.append((beat + span * Fraction(i, L), "note", ch))
        if L and span > 0:
            dens.append((beat, beat + span, Fraction(L, 1) / span))
        beat += span
    out.sort(key=lambda e: (e[0], 0 if e[1] == "line" else 1))
    return out, beat, dens


def _density_at(dens, start, end):
    """[start, end) に掛かっていた元の小節の「1拍あたりの文字数」の最大。"""
    best = Fraction(0)
    for a, b, d in dens:
        if b > start and a < end and d > best:
            best = d
    return best


def _emit_measures(elements, total_beats, meter, dens=()):
    """拍で持っている中身を、拍子 meter の小節へ並べ直して本文を作る。"""
    out = []
    i = 0
    n = len(elements)
    beat = Fraction(0)
    cur = meter
    while (i < n or beat < total_beats) and len(out) < _REFLOW_MAX_MEASURES:
        # この小節の頭に #MEASURE があれば、この小節から効かせる。
        j = i
        while j < n and elements[j][0] == beat:
            if elements[j][1] == "line" and _command_name(elements[j][2]) == "MEASURE":
                mt = _parse_meter(_command_value_text(elements[j][2]))
                if mt:
                    cur = mt
            j += 1
        span = _meter_beats(cur)
        end = beat + span
        # **小節の途中に #MEASURE が来たら、そこで小節を切る。**
        # 切らずに進むと、その拍子が効かないまま後ろがずれていき、元は別々
        # だった小節が1つに合体する(実測: LAMIA (Laur Remix) の 89 小節目を
        # 1/1000 にすると、4/4 へ戻ったあとの音符行が3小節ぶん 48 文字に
        # 繋がり、#SCROLL が同じ小節に3行重なった)。
        # 切った小節は拍子どおりの長さではないので、その長さの #MEASURE を
        # 頭に足す(#MEASURE n/d = 4*n/d 拍。どんな長さも分数で書ける)。
        for k in range(i, n):
            bt, kind, payload = elements[k]
            if bt <= beat:
                continue
            if bt >= end:
                break
            if kind == "line" and _command_name(payload) == "MEASURE":
                end = bt
                span = end - beat
                break
        take = []
        while i < n and elements[i][0] < end:
            take.append(elements[i])
            i += 1
        # 割る数は、その小節に入るものの位置の分母の最小公倍数。必要なぶん
        # だけ細かくする(全部 4分なら "0000," のまま)。
        L = 1
        fracs = []
        for bt, _kind, _payload in take:
            f = (bt - beat) / span
            fracs.append(f)
            L = L * f.denominator // math.gcd(L, f.denominator)
            # 上限で切り詰めると音符が近くのマスへ黙って寄るので、書かずに止める。
            if L > MAX_DIVISION:
                from .note_timing import TimingError
                raise TimingError('1小節が上限の%d分割を超えるため、変更を中止しました。'
                                  % MAX_DIVISION)
        L = max(1, L)
        # 元の譜面と同じ細かさで書く(16分で書いてあったなら16分のまま)。
        target = span * _density_at(dens, beat, end)
        if target.denominator == 1 and 1 <= target <= MAX_DIVISION:
            t = int(target)
            lc = L * t // math.gcd(L, t)
            if lc <= MAX_DIVISION:
                L = lc
        if not take:
            # 空小節は素直に。3/4 なら "000,"。
            L = int(span) if span.denominator == 1 and span >= 1 else 4
        chars = ["0"] * L
        lines_at = {}
        if span != _meter_beats(cur):
            # 途中で切った小節。長さを分数で書いておく(上の説明を参照)。
            fr = span / 4
            lines_at.setdefault(0, []).append(
                "#MEASURE %d/%d" % (fr.numerator, fr.denominator))
        for (bt, kind, payload), f in zip(take, fracs):
            slot = int(f * L)
            slot = max(0, min(L - 1, slot))
            if kind == "note":
                chars[slot] = payload
            else:
                lines_at.setdefault(slot, []).append(payload)
        # 同じ位置に #MEASURE が2つ以上並ばないようにする。効くのは1つだけ
        # なので、残すのは効くほう: 途中で切った小節なら頭に足した長さの
        # #MEASURE(先頭)、それ以外は最後の1つ。
        cut = span != _meter_beats(cur)
        for slot, ls in lines_at.items():
            mi = [k for k, ln in enumerate(ls)
                  if _command_name(ln) == "MEASURE"]
            if len(mi) > 1:
                keep = mi[0] if (cut and slot == 0) else mi[-1]
                lines_at[slot] = [ln for k, ln in enumerate(ls)
                                  if k == keep or k not in mi]
        if lines_at:
            pieces = []
            prev = 0
            for slot in sorted(lines_at):
                if slot > prev:
                    pieces.append("".join(chars[prev:slot]))
                pieces.extend(lines_at[slot])
                prev = slot
            pieces.append("".join(chars[prev:]) + ",")
            out.append("\n".join(pieces))
        else:
            out.append("".join(chars) + ",")
        beat = end
    return "\n".join(out) + "\n"


def _beats_to_meter(beats):
    """拍の長さ → (分子, 分母)。#MEASURE n/d は 4*n/d 拍。"""
    f = Fraction(beats) / 4
    if f <= 0:
        return None
    return (f.numerator, f.denominator)


def op_meter_split(text, course_range, items):
    """選んだ音符それぞれに小節線が付くように拍子を変える。

    利用者の指定 2026-10-31。
        1000100010101010,   (4/4・16分)
    を選ぶと
        #MEASURE 1/4 / 1, / 1, / #MEASURE 1/8 / 1, / 1, / 1, / 1,
        #MEASURE 4/4        ← 範囲の次の小節から元へ戻す
    になる。音符から次の音符までの隔たりを、そのまま1小節の長さにする。
    最後の音符は、その音符がいる小節の終わりまでを1小節にする。

    音符は1つも動かない(拍の位置はそのまま)。変わるのは小節線の位置と、
    本文の小節の区切り方だけ。"""
    body = course_body_span(text, course_range)
    if body is None or not items:
        return None
    want = {_item_pos(i) for i in items
            if i.get("kind") in ("note", "tail")}
    if not want:
        return None
    # 画面側の 1/192 丸めを本文の音符へ寄せ直す(_snap_wants)。頭でも
    # 終端でも当たればよいので、両方を候補にする。
    _all = chart_items(text, body)
    want = sorted(_snap_wants(
        _all + [{"head": it["tail"], "tail": None} for it in _all
                if it.get("tail") is not None], want))
    spans = measure_spans(text, body)
    if not spans:
        return None
    meters = _meters_by_measure(text, spans)
    m0 = int(want[0])
    if m0 >= len(spans) or _has_branch(text, spans, m0):
        return None

    def beat_of(pos):
        """位置(小節+小節内の割合) → m0 の頭からの拍。"""
        m = int(pos)
        b = Fraction(0)
        for k in range(m0, min(m, len(meters))):
            b += _meter_beats(meters[k])
        if m < len(meters):
            b += _meter_beats(meters[m]) * (Fraction(pos) - m)
        return b

    cuts = []
    for p in want:
        b = beat_of(p)
        if not cuts or b > cuts[-1]:
            cuts.append(b)
    m_last = int(want[-1])
    end_beat = beat_of(Fraction(m_last + 1))
    if end_beat <= cuts[0]:
        return None
    elements, total, _dens = _elements_from(text, spans, m0, meters)
    bounds = cuts + [end_beat]
    adds = []
    # **変わるときだけ書く。** 同じ長さが続くところに毎回 #MEASURE を
    # 並べると本文が読みにくい(利用者の例も、変わり目にだけ書いてある)。
    cur_mt = meters[m0]
    if cuts[0] == 0:
        # m0 の頭の #MEASURE は下で外すので、効いているのは1つ前の小節の拍子。
        cur_mt = meters[m0 - 1] if m0 > 0 else _DEFAULT_METER
    start_mt = cur_mt
    for i, b in enumerate(cuts):
        mt = _beats_to_meter(bounds[i + 1] - b)
        if mt is None:
            return None
        if mt != cur_mt:
            adds.append((b, "line", "#MEASURE " + fmt_meter(*mt)))
            cur_mt = mt
    # 範囲が終わったら元の拍子へ戻す(利用者の指定)。
    # 戻す先は**次の小節**の拍子。次の小節の頭に元から #MEASURE があると
    # (下で end_beat ちょうどの #MEASURE も外すので)、範囲の最後の小節の
    # 拍子を書いてしまうと次の小節が別の長さになり、曲が伸びていた。
    if m_last + 1 < len(meters):
        after = meters[m_last + 1]
    elif m_last < len(meters):
        after = meters[m_last]
    else:
        after = _DEFAULT_METER
    if after != cur_mt:
        adds.append((end_beat, "line", "#MEASURE " + fmt_meter(*after)))
    # 範囲の中に元からあった #MEASURE は、新しいものと喧嘩するので外す。
    keep = [e for e in elements
            if not (e[1] == "line" and _command_name(e[2]) == "MEASURE"
                    and cuts[0] <= e[0] <= end_beat)]
    merged = sorted(keep + adds,
                    key=lambda e: (e[0], 0 if e[1] == "line" else 1))
    head = text[:spans[m0][0]]
    if head and not head.endswith(("\n", "\r")):
        head += "\n"
    # 細かさ(dens)は渡さない。1小節に音符1つなら "1," と短く書きたい
    # (利用者の例のとおり)。
    new = head + _emit_measures(merged, total, start_mt) + text[body[1]:]
    if new == text:
        return None
    return _result(text, new, reparse=True)


def op_measure_insert(text, course_range, m, value):
    """m 小節目の**手前**に、長さ value(例 "3/4")の空の小節を1つ入れる。

    後ろの小節は1つも動かさない。入れた小節のあとで元の拍子へ戻す #MEASURE を
    書くので、2小節目以降の長さも、そこに置いてある音符の位置もそのまま
    (元の拍子と同じ長さを入れるときは #MEASURE そのものを書かない)。

    右クリックの「小節を前に挿入…」から呼ぶ(利用者の指定 2026-10-01)。
    """
    body = course_body_span(text, course_range)
    if body is None:
        return None
    meter = _parse_meter(value)
    if meter is None:
        return None
    spans = measure_spans(text, body)
    m = max(0, int(m))
    if spans:
        at = spans[m][0] if m < len(spans) else spans[-1][1]
    else:
        at = body[0]
    meters = _meters_by_measure(text, spans)
    if m < len(meters):
        prev = meters[m]
    elif meters:
        prev = meters[-1]
    else:
        prev = _DEFAULT_METER
    lines = []
    if meter != prev:
        lines.append("#MEASURE " + fmt_meter(*meter))
    lines.append("0,")
    if meter != prev:
        lines.append("#MEASURE " + fmt_meter(*prev))
    # 直前の行とくっつけない。くっつくと命令が本文の一部として読まれて、
    # 拍子が効かないまま先へ進む(12.4.0 で踏んだのと同じ落とし穴)。
    head = text[:at]
    if head and not head.endswith(("\n", "\r")):
        head += "\n"
    new = head + "\n".join(lines) + "\n" + text[at:]
    return _result(text, new, reparse=True)


def op_measure_remove(text, course_range, m, frac=0):
    """その位置の #MEASURE を**消して**、後ろを組み直す。

    行を消すだけだと、そこから先が1つ前の拍子に戻って音符の間隔が変わる
    (実測: 1/1000 を消したら、そのぶんが 2/4 に戻って曲が伸び、音符が画面
    から消えたように見えた)。消したあとに効く拍子で並べ直せば、音符は
    1つも動かない。戻り値は本文の文字列(消すものが無ければ None)。
    """
    body = course_body_span(text, course_range)
    if body is None or m < 0:
        return None
    spans = measure_spans(text, body)
    if m >= len(spans) or _has_branch(text, spans, m):
        return None
    meters = _meters_by_measure(text, spans)
    frac = Fraction(frac)
    at = _meter_beats(meters[m]) * frac
    # 消したあとに効く拍子。小節の頭にあったものなら1つ前の小節の拍子、
    # 途中にあったものならその小節の拍子がそのまま続く。
    keep = meters[m - 1] if (at == 0 and m > 0) else (
        _DEFAULT_METER if at == 0 else meters[m])
    elements, total, dens = _elements_from(text, spans, m, meters)
    before = len(elements)
    elements = [e for e in elements
                if not (e[0] == at and e[1] == "line"
                        and _command_name(e[2]) == "MEASURE")]
    if len(elements) == before:
        return None                      # そこに #MEASURE が無い
    head = text[:spans[m][0]]
    if head and not head.endswith(("\n", "\r")):
        head += "\n"                     # 前の行と繋げない(op_measure 参照)
    new = head + _emit_measures(elements, total, keep, dens) + text[body[1]:]
    return None if new == text else new


def op_measure(text, course_range, m, value, frac=0):
    """m 小節目から拍子を value にして、後ろを組み直す。

    音符は1つも動かない(拍の位置をそのまま保つ)。小節線の位置と、テキストの
    小節の区切り方だけが変わる。

    frac は「小節の中のどこから変えるか」(0 = 小節の頭、1/2 = 真ん中)。
    途中から変えるときは、そこで小節を切って前半を元の長さのまま残す
    (切った前半の長さは #MEASURE で書く)。カーソルの所から拍子を変えたい、
    という求めに応えるもの(利用者の指定 2026-09-28)。"""
    meter = _parse_meter(value)
    frac = Fraction(frac)
    if frac < 0 or frac >= 1:
        frac = Fraction(0)
    body = course_body_span(text, course_range)
    if body is None or meter is None or m < 0:
        return None
    spans = measure_spans(text, body)
    if m >= len(spans):
        # 譜面の末尾より先。足りない小節を作って置くだけでよい(後ろに
        # 組み直すものが無い)。
        return op_command(text, course_range, m, 0, 16, "MEASURE",
                          fmt_meter(*meter))
    if _has_branch(text, spans, m):
        # 分岐のある譜面は、同じ時間に複数の小節が並ぶ(#N/#E/#M)。ここの
        # 組み直しは小節が1本に並んでいる前提なので、触るとぐちゃぐちゃに
        # なる。置くだけにして、中身はそのままにしておく。
        new = set_command(text, course_range, m, 0, 16, "MEASURE",
                          fmt_meter(*meter))
        return _result(text, new, reparse=True) if new is not None else None
    meters = _meters_by_measure(text, spans)
    elements, total, dens = _elements_from(text, spans, m, meters)
    at = _meter_beats(meters[m]) * frac      # 変え始める拍(小節の頭から)
    # 変える位置にあった古い #MEASURE は捨てる(頭でも途中でも)。残すと
    # 同じ位置に #MEASURE が2つ並ぶ。
    elements = [e for e in elements
                if not (e[0] == at and e[1] == "line"
                        and _command_name(e[2]) == "MEASURE")]
    # 同じ位置にほかの命令があっても、拍子は**その先頭**に置く(小節の切れ目
    # を決める行なので、読んだときに分かりやすい)。
    _idx = next((k for k, e in enumerate(elements) if e[0] >= at), len(elements))
    elements.insert(_idx, (at, "line", "#MEASURE " + fmt_meter(*meter)))
    elements.sort(key=lambda e: (e[0], 0 if e[1] == "line" else 1))
    head = text[:spans[m][0]]
    # 小節の範囲は前の小節のカンマの**直後**から始まる(頭の改行も範囲に入って
    # いる)。組み直した本文はいきなり行で始まるので、そのまま差し込むと
    # 「1,#MEASURE 1/1000」のように前の行と1行に繋がる。そうなると解析側は
    # #MEASURE を命令と読まず、拍子が効かないまま先へ進む(実測: LAMIA で
    # 89 小節目を 1/1000 にしたら、504 小節ぶんが 2/4 のままになって曲が
    # 302 秒伸びた)。切れ目が無ければ改行を1つ足す。
    if head and not head.endswith(("\n", "\r")):
        head += "\n"
    new = (head
           # 途中から変えるときは、そこまでは**元の拍子のまま**で並べる
           # (新しい拍子は at に入れた #MEASURE が効かせる)。
           + _emit_measures(elements, total,
                            meter if at == 0 else meters[m], dens)
           + text[body[1]:])
    if new == text:
        return None
    return _result(text, new, reparse=True)


def op_command_value(text, course_range, pos, name, value):
    """すでに置いてある命令の**値だけ**を書き換える。

    住所(小節, スロット)ではなく位置(Fraction = 小節番号 + 小節の中の割合)で
    指す。命令パネルから選んだ命令を直すときの入口で、今のグリッドに乗って
    いない位置(1/24 の所に置いた #SCROLL など)でも、その行をそのまま
    書き換えられるようにするため。set_command は同じ位置の同じ命令があれば
    値を書き換えるので、置くのと同じ道を通る。"""
    if name not in COMMAND_NAMES:
        return None
    pos = Fraction(pos)
    m = int(pos)
    frac = pos - m
    if m < 0:
        return None
    if name == "MEASURE" and value is not None:
        return op_measure(text, course_range, m, value, frac)
    new = set_command(text, course_range, m, frac.numerator, frac.denominator,
                      name, value)
    if new is None:
        return None
    return _result(text, new, reparse=True)


# ---------------------------------------------------------------------------
# 範囲の命令(ゴーゴー / 小節線の非表示)
# ---------------------------------------------------------------------------
# 「開始の行」と「終了の行」の組で状態が切り替わる命令を、範囲 [a, b) に掛ける・
# 外す。やり方:
#   1. 範囲 [a, b] の中にある、その種類の命令行をいったん全部消す。
#   2. a の直前の状態が望む状態と違えば、a に切り替えの行を入れる。
#   3. b の直後の状態(元の譜面で b の位置の命令まで効いた状態)が望む状態と
#      違えば、b に戻す行を入れる。
# こうすると範囲の外の状態は1つも変わらず、重複した開始/終了も残らない。
# b が譜面の末尾(またはそれより先)なら戻す行は入れない(最後まで続く扱い)。

REGION_COMMANDS = {
    # 種類: (状態を ON にする行, OFF にする行)
    "GOGO": ("GOGOSTART", "GOGOEND"),
    "BARLINE": ("BARLINEOFF", "BARLINEON"),     # ON = 小節線を隠している
}


def _region_lines(text, body, kind):
    """本文にある、その種類の命令行を時間順に [(位置キー, ON か, 行の開始, 行の終わり)]。

    位置キーは (小節, 割合)。小節の音符をすべて過ぎたあとに書かれた行は、次の
    小節の頭 (小節+1, 0) と同じ扱いにする(同じ時刻なので)。"""
    on_name, off_name = REGION_COMMANDS[kind]
    out = []
    for m, (a, b) in enumerate(measure_spans(text, body)):
        chunk = text[a:b]
        L = len(_measure_notes(text, (a, b)))
        for off, line, idx in _chunk_lines(chunk):
            name = _command_name(line)
            if name not in (on_name, off_name):
                continue
            frac = Fraction(idx, L) if L else Fraction(0)
            key = (m + 1, Fraction(0)) if frac >= 1 else (m, frac)
            out.append((key, name == on_name, a + off, a + off + len(line)))
    return out


def _state_before(lines, key):
    """位置 key より前にある命令だけを当てた状態。"""
    st = False
    for k, on, _s, _e in lines:
        if k < key:
            st = on
    return st


def _state_through(lines, key):
    """位置 key の命令まで当てた状態(key の直後の状態)。"""
    st = False
    for k, on, _s, _e in lines:
        if k <= key:
            st = on
    return st


def region_state(text, course_range, a, b, grid, kind):
    """範囲 [a, b) が全部 ON なら True。範囲が空・コースが無ければ None。"""
    body = course_body_span(text, course_range)
    if body is None or kind not in REGION_COMMANDS:
        return None
    G = _as_grids(grid)
    (m0, s0), (m1, s1) = _range_keys(a, b, G)
    k0, k1 = G.key(m0, s0), G.key(m1, s1)
    if k0 == k1:
        return None
    lines = _region_lines(text, body, kind)
    if not _state_through(lines, k0):
        return False
    return not any(k0 < k < k1 and not on for k, on, _s, _e in lines)


def set_region(text, course_range, a, b, grid, kind, on):
    """範囲 [a, b) を ON(on=True)/ OFF にする。変化が無ければ None。"""
    body = course_body_span(text, course_range)
    if body is None or kind not in REGION_COMMANDS:
        return None
    G = _as_grids(grid)
    (m0, s0), (m1, s1) = _range_keys(a, b, G)
    k0, k1 = G.key(m0, s0), G.key(m1, s1)
    if k0 == k1:
        return None
    on_name, off_name = REGION_COMMANDS[kind]
    lines = _region_lines(text, body, kind)
    before = _state_before(lines, k0)
    after = _state_through(lines, k1)
    n_measures = len(measure_spans(text, body))

    # 1. 範囲の中の行を消す(後ろから消せば位置がずれない)。
    new = text
    for k, _on, st, en in sorted(lines, key=lambda x: x[2], reverse=True):
        if k0 <= k <= k1:
            if en < len(new) and new[en] == "\n":
                en += 1
            new = new[:st] + new[en:]
    added = len(new) - len(text)
    body2 = (body[0], body[1] + added)

    # 2. と 3. 切り替えの行。後ろ(b)から入れる。
    if bool(after) != bool(on) and m1 < n_measures:
        spans = measure_spans(new, body2)
        line = "#" + (on_name if after else off_name)
        r = _insert_line_at(new, body2, spans, m1, s1, G.at(m1), line)
        if r is None:
            return None
        body2 = (body2[0], body2[1] + len(r) - len(new))
        new = r
    if bool(before) != bool(on):
        spans = measure_spans(new, body2)
        if m0 >= len(spans):
            return None
        line = "#" + (on_name if on else off_name)
        r = _insert_line_at(new, body2, spans, m0, s0, G.at(m0), line)
        if r is None:
            return None
        new = r
    return None if new == text else new


def op_region(text, course_range, a, b, grid, kind, on):
    new = set_region(text, course_range, a, b, grid, kind, on)
    if new is None:
        return None
    return _result(text, new, reparse=True)


# ---------------------------------------------------------------------------
# 開始・終了の命令を位置に1つずつ置く(ゴーゴー / 小節線)
# ---------------------------------------------------------------------------
# 範囲でまとめて置くのではなく、カーソルの位置に「開始」か「終了」の行を1行
# ずつ置く/消す。1小節ずつ書き進めるとき、終わりの位置は後から決まるため。

def marker_info(text, course_range, m, slot, grid, kind):
    """位置 (小節, スロット) まわりの状態。

    戻り値 dict:
      before … その位置より前の命令だけを当てた状態(ゴーゴー中 / 小節線を隠して
               いる なら True)
      here_on / here_off … その位置に開始の行 / 終了の行がもうあるか
    コースが無ければ None。"""
    body = course_body_span(text, course_range)
    if body is None or kind not in REGION_COMMANDS or grid <= 0:
        return None
    key = _key(m, slot, grid)
    lines = _region_lines(text, body, kind)
    here = [on for k, on, _s, _e in lines if k == key]
    return {"before": _state_before(lines, key),
            "here_on": any(here), "here_off": any(not x for x in here)}


def set_marker(text, course_range, m, slot, grid, kind, which, present):
    """位置に開始(which="on")/終了(which="off")の行を置く(present=True)/消す。

    戻り値は新しい text。変化が無ければ None。"""
    if kind not in REGION_COMMANDS or which not in ("on", "off"):
        return None
    if grid <= 0 or m < 0 or not (0 <= slot < grid):
        return None
    name = REGION_COMMANDS[kind][0 if which == "on" else 1]
    body = course_body_span(text, course_range)
    if body is None:
        return None
    # ゴーゴーの外に #GOGOEND だけ置かせない(利用者の指定 2026-10-24)。
    # 本文には残るのに画面では何も変わらないので、置いたつもりで気づけない。
    if present and kind == "GOGO" and which == "off":
        if not _state_before(_region_lines(text, body, kind),
                             _key(m, slot, grid)):
            return None
    spans = measure_spans(text, body)
    if m >= len(spans):
        if not present:
            return None
        text, added = _append_empty_measures(text, body, spans, m - len(spans) + 1, grid)
        body = (body[0], body[1] + added)
        spans = measure_spans(text, body)
    a, b = spans[m]
    chunk = text[a:b]
    L = len(_measure_notes(text, (a, b)))
    hit = _find_command(chunk, L, Fraction(int(slot), int(grid)), name)
    if present:
        if hit is not None:
            return None
        return _insert_line_at(text, body, spans, m, slot, grid, "#" + name)
    if hit is None:
        return None
    off, line = hit
    start = a + off
    end = start + len(line)
    if end < len(text) and text[end] == "\n":
        end += 1
    return text[:start] + text[end:]


def op_marker(text, course_range, m, slot, grid, kind, which, present,
              wraps=DEFAULT_WRAPS):
    new = set_marker(text, course_range, m, slot, grid, kind, which, present)
    if new is None:
        return None
    if not present:
        new = _join_deleted_breaks(text, new, course_range, wraps)
    return _result(text, new, reparse=True)


# ---------------------------------------------------------------------------
# 合作中の印: 置いた小節の終わりで必ず元に戻す(利用者の指定 2026-12-24)
# ---------------------------------------------------------------------------
# 1人が閉じ忘れると、ほかの人の小節までゴーゴーになってしまう。そこで
# 印は「カーソルから小節の終わりまで」を1つの帯として付け外しする。隣の小節も
# 帯なら、間の終了と開始は残さず1本につながる。ほかの小節の状態は変えない。

def set_marker_closed(text, course_range, m, slot, grid, kind, on):
    """(小節, スロット) からその小節の終わりまでを ON / OFF にする。

    戻り値は新しい text。変化が無ければ None。"""
    if kind not in REGION_COMMANDS:
        return None
    if grid <= 0 or m < 0 or not (0 <= slot < grid):
        return None
    body = course_body_span(text, course_range)
    if body is None:
        return None
    old = text
    spans = measure_spans(text, body)
    if m >= len(spans):
        if not on:
            return None
        text, added = _append_empty_measures(text, body, spans,
                                             m - len(spans) + 1, grid)
        body = (body[0], body[1] + added)
    on_name, off_name = REGION_COMMANDS[kind]
    k0, k1 = _key(m, slot, grid), (m + 1, Fraction(0))
    lines = _region_lines(text, body, kind)
    before, after = _state_before(lines, k0), _state_through(lines, k1)

    new = text
    for k, _on, st, en in sorted(lines, key=lambda x: x[2], reverse=True):
        if k0 <= k <= k1:
            if en < len(new) and new[en] == "\n":
                en += 1
            new = new[:st] + new[en:]
    body = (body[0], body[1] + len(new) - len(text))
    if after != bool(on):
        # 小節のすぐ後ろへ。次の小節の中へ入れる書き方(_insert_line_at)だと、
        # 譜面の最後の小節では入れる先が無い。
        pos = measure_spans(new, body)[m][1]
        line = "#%s\n" % (on_name if after else off_name)
        if pos and new[pos - 1] != "\n":
            line = "\n" + line
        new = new[:pos] + line + new[pos:]
        body = (body[0], body[1] + len(line))
    if before != bool(on):
        new = _insert_line_at(new, body, measure_spans(new, body), m, slot, grid,
                              "#" + (on_name if on else off_name))
    return None if new is None or new == old else new


def open_regions(text, course_range):
    """譜面の終わりまで閉じていない帯の種類。"""
    body = course_body_span(text, course_range)
    if body is None:
        return []
    out = []
    for kind in REGION_COMMANDS:
        lines = _region_lines(text, body, kind)
        if lines and lines[-1][1]:
            out.append(kind)
    return out


class OpenRegionError(ValueError):
    """この操作をすると、終わりの無い帯ができる。"""


def run_op_closed(text, course_range, op):
    """run_op の合作用。帯を開いたままにしない。

    印は小節の終わりで閉じる。選んだ範囲を覆う操作が譜面の最後まで届いた
    ときは最後に閉じる行を足す。それ以外(終わりの印だけを消す・動かす)で
    開いたままになるなら OpenRegionError。"""
    kind = op.get("kind")
    if kind == "marker" and op.get("a") is not None:
        g = _Grids(int(op.get("grid", 16)), op.get("grids"))
        m, slot = op["a"]
        on = (str(op.get("which", "on")) == "on") == bool(op.get("present", True))
        new = set_marker_closed(text, course_range, m, slot, g.at(m),
                                str(op.get("region", "")).upper(), on)
        return None if new is None else _result(text, new, reparse=True)
    res = run_op(text, course_range, op)
    if res is None:
        return None
    new = res["text"]
    rng = _shift_range(course_range, text, new)
    was = open_regions(text, course_range)
    left = [k for k in open_regions(new, rng) if k not in was]
    if not left:
        return res
    if kind not in ("region", "region_items"):
        raise OpenRegionError(left[0])
    for k in left:
        body = course_body_span(new, _shift_range(course_range, text, new))
        pos = body[1]
        line = "#%s\n" % REGION_COMMANDS[k][1]
        if pos and new[pos - 1] != "\n":
            line = "\n" + line
        new = new[:pos] + line + new[pos:]
    return dict(res, text=new)


def op_marker_move(text, course_range, a, b, grid, kind, which):
    """開始/終了の印を a から b へ動かす(帯の端をつかんで動かす操作)。

    消してから置く2手だが、返すのは元テキストとの差分1つなので、書き戻しも
    Undo も1回で済む(呼び出し側が最小の差し替えにするため)。"""
    if a == b:
        return None
    G = _as_grids(grid)
    t1 = set_marker(text, course_range, a[0], a[1], G.at(a[0]), kind, which, False)
    if t1 is None:
        return None
    # 行が1つ減ったので、コースの行範囲もその分ずらす(ずらさないと本文の
    # 終わりが1行手前になり、最後の小節が見えなくなる)。
    delta = t1.count(chr(10)) - text.count(chr(10))
    rng = (course_range[0], course_range[1] + delta)
    t2 = set_marker(t1, rng, b[0], b[1], G.at(b[0]), kind, which, True)
    if t2 is None:
        return None
    return _result(text, t2, reparse=True)
