"""曲のジャンル。TJA の中身ではなく、**置いてある場所**で決める。

太鼓シミュの Songs フォルダは、ジャンルごとのフォルダに box.def があり、
その #GENRE: がジャンルの名前になっている(利用者の指定 2026-12-23)。
TJA から上へたどって、最初に見つかった box.def のものを使う。
"""
import os
import unicodedata

from neotja.player.song_lists import parse_box_def

#: box.def がどこにも無いとき。
UNSORTED = "未分類"

#: 上へたどる段数の限り(曲のフォルダ・その親・まとめのフォルダ…で足りる)。
MAX_UP = 8

#: ジャンルの名前 → TNDE の帯の番号(5_Game/13_Genre/<番号>.png)。
#: ゲームとバラエティは、どちらも「ゲーム&バラエティ」の帯(利用者の指定)。
_PLATES = {
    1: ("j-pop", "jpop", "ポップス"),
    2: ("アニメ",),
    3: ("ゲーム&バラエティ", "ゲームバラエティ", "ゲームミュージック",
        "ゲーム", "バラエティ"),
    5: ("ナムコオリジナル",),
    6: ("クラシック",),
    7: ("キッズ", "どうよう", "童謡"),
    8: ("ボーカロイド", "ボーカロイド曲", "ボーカロイド™曲", "vocaloid"),
}


def _norm(name):
    s = unicodedata.normalize("NFKC", name or "").lower()
    return "".join(s.split()).replace("tm曲", "曲")


_NUMBER = {_norm(n): k for k, names in _PLATES.items() for n in names}


def plate_number(name):
    """TNDE に帯の絵があるジャンルならその番号、無ければ None。"""
    return _NUMBER.get(_norm(name))


def for_path(tja_path):
    """TJA の置き場所から決まるジャンルの名前。

    #GENRE: が空の box.def はフォルダの題(#TITLE:)を使う。box.def が無い・
    まだ保存していない譜面は「未分類」。"""
    if not tja_path:
        return UNSORTED
    d = os.path.dirname(os.path.abspath(str(tja_path)))
    for _ in range(MAX_UP):
        box = parse_box_def(d)
        if box is not None:
            return box["genre"].strip() or box["title"].strip() or UNSORTED
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    return UNSORTED
