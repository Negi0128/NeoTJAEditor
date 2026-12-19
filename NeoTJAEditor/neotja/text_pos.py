"""本文の位置の数え方をそろえる(純ロジック、Qt非依存)。

Qt の文書は UTF-16 で数えるので、絵文字など一部の字は **2** と数える。
Python の文字列では 1。toPlainText() で探した位置をそのまま QTextCursor に
渡すと、手前にある絵文字の数だけずれて別の字を書き換えてしまう
(`1020` になるはずが `120` になった。2026-12-19)。行き来は必ずここを通す。
"""


def to_qt(text, i):
    """Python の文字列の i 文字目 → Qt の文書の位置。"""
    return len(text[:max(0, i)].encode("utf-16-le", "surrogatepass")) // 2


def from_qt(text, pos):
    """Qt の文書の位置 → Python の文字列の何文字目か。"""
    raw = text[:max(0, pos)].encode("utf-16-le", "surrogatepass")[:max(0, pos) * 2]
    return len(raw.decode("utf-16-le", "ignore"))
