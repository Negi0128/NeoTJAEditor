"""#MEASURE の値(拍子)の読み書き。

分子・分母に小数も書ける(`#MEASURE 0.25/16`。利用者の指定 2026-12-03)。
以前はあちこちで整数として読んでいて、解析側の `(\\d+)/(\\d+)` は
`0.25/16` の「25/16」だけを拾い、黙って別の拍子にしていた。
"""
import re
from fractions import Fraction

#: 分子・分母1つぶん。「4」「0.25」「.5」「1.」
_PART = r"(?:\d+(?:\.\d*)?|\.\d+)"
#: 「分子/分母」を探す正規表現の文字列(グループ1が分子、2が分母)。
#: Decimal(...) へそのまま渡せる字だけを拾う。
MEASURE_PATTERN = r"(%s)\s*/\s*(%s)" % (_PART, _PART)
MEASURE_RE = re.compile(MEASURE_PATTERN)
_FULL_RE = re.compile(r"^\s*%s\s*$" % MEASURE_PATTERN)


def parse_meter(text, strict=False):
    """「3/4」「0.25/16」→ (Fraction 分子, Fraction 分母)。

    分子・分母が 0 以下なら None。strict なら値の全体が「分子/分母」で
    なければ None(入力欄の確かめ用)。そうでなければ文中から探す
    (`#MEASURE 3/4 // 注記` のような行でも読める)。"""
    if text is None:
        return None
    s = str(text)
    m = (_FULL_RE if strict else MEASURE_RE).search(s)
    if m is None:
        return None
    n, d = Fraction(m.group(1)), Fraction(m.group(2))
    if n <= 0 or d <= 0:
        return None
    return n, d


def fmt_part(x):
    """分子・分母1つを字にする。4 → "4"、Fraction(1, 4) → "0.25"。"""
    # float は字を経由する(0.1 を 2進の端数ごと分数にしない)。
    f = Fraction(repr(x)) if isinstance(x, float) else Fraction(x)
    if f.denominator == 1:
        return str(f.numerator)
    if (10 ** 30) % f.denominator == 0:
        # 小数で書き切れる(分母が 2 と 5 だけ)。
        digits = 0
        while (f * 10 ** digits).denominator != 1:
            digits += 1
        s = ("%d" % (f.numerator * 10 ** digits // f.denominator)).rjust(digits + 1, "0")
        return (s[:-digits] + "." + s[-digits:]) if digits else s
    return ("%.9f" % float(f)).rstrip("0").rstrip(".")


def fmt_meter(n, d):
    """(分子, 分母) → 「n/d」。整数なら今までどおり「4/4」。"""
    return "%s/%s" % (fmt_part(n), fmt_part(d))
