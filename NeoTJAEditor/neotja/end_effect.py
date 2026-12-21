"""曲の終わりの演出(TNDE の 5_Game/9_End)。

素材は利用者の手元の TNDE スキンから読む(同梱しない)。座標は画面と同じ
1280x720 基準。時刻は演出の頭を 0 とする秒で、同じ時刻なら必ず同じ絵になる
(シーク・録画でも崩れない)。

いまはドンダフルコンボだけ。動きの時刻は TNDE の録画(Baqeela)と1コマずつ
突き合わせて決めた(30コマ/秒の f で書く)。友達の第33版の値は出発点にしただけで、
中身は Neo の作りで書き直してある。
"""
from __future__ import annotations

import math
import os
from bisect import bisect_right

from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainter, QPixmap

#: 演出の中心(レーンの横の真ん中)。BackGold.png の不透明な所 x=331..1280 の中央。
CENTER_X = 805.5
FPS = 30.0

#: skin 内の相対パス(skin_map で TNDE から取り出す先)。
ART = {
    "gold": "9_End/DondaFullCombo/BackGold.png",
    "bachi": "9_End/DondaFullCombo/Bachi.png",
    "god": "9_End/DondaFullCombo/Bachi_God.png",
    "flush": "9_End/DondaFullCombo/Bachi_Flush.png",
    "god_flush": "9_End/DondaFullCombo/Bachi_God_Flush.png",
    "clear_text": "9_End/Clear/Clear_Text_End.png",
    "text": "9_End/DondaFullCombo/Donda_Text.png",
    "text_fx": "9_End/DondaFullCombo/Donda_Text_Effect.png",
    "rainbow": "9_End/DondaFullCombo/Donda_Text_Rainbow_Effect.png",
    "fan_l": "9_End/DondaFullCombo/Fan/L.png",
    "fan_r": "9_End/DondaFullCombo/Fan/R.png",
    "star": "9_End/Clear/Star.png",
    "fc_loop": "9_End/FullCombo/FullCombo_Loop.png",
}

#: バチ(左の子)の動き。(f, 左上 x, 左上 y)。間は直線でつなぐ。
#: 右の子は CENTER_X を軸に左右を入れ替えた位置。
_PATH = (
    (0, 700, 184), (6, 700, 184), (10, 600, 184), (14, 528, 184),
    (18, 494, 184), (20, 490, 184), (23, 490, 184), (24, 468, 184),
    (26, 498, 162), (29, 489, 184), (34, 489, 194), (37, 489, 194),
    (40, 482, 121), (43, 455, 79), (46, 416, 54), (49, 382, 43),
    (52, 354, 46), (55, 320, 74), (58, 294, 132), (60, 290, 186),
    (62, 290, 194), (64, 290, 184),
)
_PATH_F = tuple(k[0] for k in _PATH)
#: バチの絵(Bachi.png の6コマ)をいつ替えるか。
_POSE_AT = (6.5, 23.5, 25.5, 26.5, 28.5, 30.5)
_POSES = (0, 1, 0, 2, 3, 4, 5)
#: 扇が開く6段階の切り替え。
_FAN_AT = (39.2, 39.8, 40.5, 41.5, 42.5)

BACHI_W, BACHI_H = 151, 168
FAN_W = 221

#: 演出の長さ(秒)。この後は最後の絵のまま。
DURATION = 160 / FPS


def _clip(v):
    return 0.0 if v < 0 else 1.0 if v > 1 else v


#: 紙吹雪(Paper)。In は出始めの65コマ、Loop はそのあと繰り返す50コマ。
PAPER_IN = ("9_End/Paper/In/%d.png", 65)
PAPER_LOOP = ("9_End/Paper/Loop/%d.png", 50)
#: 紙吹雪を置く左上。レーンの上に3か所(TNDE の録画から)。
PAPER_POS = ((420, 150), (700, 150), (980, 150))
#: 紙吹雪が出始める f(声の頭から。TNDE の録画で約2.15秒)。
PAPER_F = 65

#: 演出の頭は最後の音符から何秒後か(TNDE の録画で約1.8秒)。
START_DELAY = 1.8


#: 演出の声(skin 内の相対パス。skin_map が TNDE の ogg をデコードして置く)。
SOUND = {"donda": "9_End/DondaFullCombo.wav", "fullcombo": "9_End/FullCombo.wav"}

#: フルコンボ。TNDE が描き上げてある66コマ(950x320)を30コマ/秒で流し、
#: そのあとは最後のコマに Loop(扇と文字だけの3段、各155)を重ねて光らせる。
FC_FRAMES = ("9_End/FullCombo/%d.png", 66)
#: コマの左上(TNDE の座標)。横はレーンの中央(CENTER_X)に、縦はバチの
#: 足元をドンダフルコンボの立ち位置(y=343)に合わせた。
FC_X, FC_Y = CENTER_X - 475, 52
#: Loop の1段がコマのどこに重なるか(66コマ目と突き合わせた)。
FC_LOOP_Y, FC_LOOP_H = 146, 155
#: Loop の1段を何コマ見せるか。
FC_LOOP_STEP = 4

_CACHE = {}


def load_cached(skin_dir):
    """load() の結果を skin の場所ごとに1回だけ作る(連番120枚あまりを毎回読まない)。"""
    key = str(skin_dir)
    art = _CACHE.get(key)
    if art is None:
        art = _CACHE[key] = load(key)
    return art


_NEEDS = {"donda": ("gold", "bachi", "text"), "fullcombo": ("fc",)}


def ready(art, kind="donda"):
    """その演出に要る絵がそろっているか。そろっていなければ何も出さない。"""
    need = _NEEDS.get(kind)
    return bool(need) and all(k in art for k in need)


def draw(p, art, kind, el):
    """種類ごとの入口。"""
    if kind == "donda":
        draw_donda(p, art, el)
    elif kind == "fullcombo":
        draw_fullcombo(p, art, el)


def draw_fullcombo(p, art, el):
    """フルコンボ。el は演出の頭からの秒。"""
    if el < 0:
        return
    frames = art.get("fc")
    if not frames:
        return
    f = el * FPS
    k = int(f)
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.translate(0, LANE_DY)
    try:
        # 紙吹雪は文字の後ろ(利用者の指定 2026-12-22)。コマは扇・文字・バチを
        # 描き上げた1枚なので、紙吹雪をコマより先に描けばバチも文字も手前になる。
        _paper(p, art, f)
        last = len(frames) - 1
        p.drawPixmap(QRectF(FC_X, FC_Y, 950, 320), frames[min(k, last)],
                     QRectF(0, 0, 950, 320))
        loop = art.get("fc_loop")
        if k > last and loop is not None:
            row = ((k - last) // FC_LOOP_STEP) % 3
            p.drawPixmap(QRectF(FC_X, FC_Y + FC_LOOP_Y, 950, FC_LOOP_H), loop,
                         QRectF(0, row * FC_LOOP_H, 950, FC_LOOP_H))
    finally:
        p.restore()


def load(skin_dir):
    """素材を読む。読めたものだけの dict(何も無ければ空)。"""
    art = {}
    for key, rel in ART.items():
        path = os.path.join(skin_dir, rel)
        if os.path.isfile(path):
            pm = QPixmap(path)
            if not pm.isNull():
                art[key] = pm
    for key, (pat, n) in (("paper_in", PAPER_IN), ("paper_loop", PAPER_LOOP),
                          ("fc", FC_FRAMES)):
        frames = []
        for i in range(n):
            pm = QPixmap(os.path.join(skin_dir, pat % i))
            if pm.isNull():
                frames = []
                break
            frames.append(pm)
        if frames:
            art[key] = frames
    return art


def _paper(p, art, f):
    """紙吹雪。In を1回流してから Loop を繰り返す。"""
    k = int(f - PAPER_F)
    if k < 0:
        return
    seq_in, seq_loop = art.get("paper_in"), art.get("paper_loop")
    if seq_in and k < len(seq_in):
        pm = seq_in[k]
    elif seq_loop:
        pm = seq_loop[(k - len(seq_in or ())) % len(seq_loop)]
    else:
        return
    for x, y in PAPER_POS:
        p.drawPixmap(x, y, pm)


def _bachi_pos(f):
    i = max(0, bisect_right(_PATH_F, f) - 1)
    f0, x, y = _PATH[i]
    if i + 1 < len(_PATH):
        f1, x1, y1 = _PATH[i + 1]
        u = (f - f0) / (f1 - f0)
        x += (x1 - x) * u
        y += (y1 - y) * u
    if f >= 116:
        # 掛け声のあとの小さな跳ね。
        u = _clip((f - 123) / 16)
        y -= 108 * u * (1 - u)
    return x, y


class _Painter:
    def __init__(self, p, art):
        self.p, self.art, self.base = p, art, p.opacity()

    def draw(self, key, x, y, alpha=1.0, src=None, add=False, w=None, h=None):
        pm = self.art.get(key)
        a = _clip(alpha)
        if pm is None or a <= 0:
            return
        p = self.p
        p.save()
        p.setOpacity(self.base * a)
        if add:
            p.setCompositionMode(QPainter.CompositionMode_Plus)
        s = QRectF(pm.rect()) if src is None else src
        p.drawPixmap(QRectF(x, y, w or s.width(), h or s.height()), pm, s)
        p.restore()


def _bachi(d, f):
    x, y = _bachi_pos(f)
    god = f >= 50.5 and "god" in d.art
    key = "god" if god else "bachi"
    pose = 0 if god else _POSES[bisect_right(_POSE_AT, f)]
    alpha = (f + 1) / 6
    glow = _clip((f - 46.5) / 3.5) * _clip((55 - f) / 4)
    for row, left in ((0, x), (1, 2 * CENTER_X - x - BACHI_W)):
        d.draw(key, left, y, alpha, QRectF(pose * BACHI_W, row * BACHI_H, BACHI_W, BACHI_H))
        if glow > 0:
            d.draw("god_flush" if god else "flush", left, y, glow,
                   QRectF(0, row * BACHI_H, BACHI_W, BACHI_H))


def _stars(d, f):
    if f < 35:
        return
    star = d.art.get("star")
    if star is None:
        return
    # 文字の下を左右へ走る光。
    for side in (-1, 1):
        for j in range(4):
            t = (f - 34 - 2.25 * j) / 14
            if 0 < t < 1:
                size = 41 * math.sin(math.pi * t)
                x = CENTER_X + side * (46 + 90 * j + 38 * t)
                d.draw("star", x - size / 2, 304 - size / 2, 2 * math.sin(math.pi * t),
                       add=True, w=size, h=size)
    # 文字の上のきらめき(決まった場所で順に光る)。
    if f > 54:
        for j in range(12):
            ph = ((f - 52 - j * 5.7) % 39) / 8
            if ph < 1:
                size = (28 + 11 * (j % 3)) * math.sin(ph * math.pi)
                x, y = 534 + (j * 149) % 536, 223 + (j * 29) % 73
                d.draw("star", x - size / 2, y - size / 2, 0.56 + 0.44 * math.sin(ph * math.pi),
                       add=True, w=size, h=size)


#: Neo のレーンは TNDE より 4px 下にある(上の縁 193..195 / TNDE 188..191、下の縁も同じだけ)。
#: 演出ごと下げてレーンに合わせる。
LANE_DY = 4
#: 金の背景を描く範囲(TNDE の座標。LANE_DY を足すと Neo の縁の内側 196..355)。
GOLD_TOP, GOLD_BOTTOM = 192, 352

#: 「クリア成功」(Clear_Text_End:上段が文字、下段が白)。左から拭き出し、白く光ってから消える。
CLEAR_W, CLEAR_H = 334, 84
_CLEAR_IN = (15.0, 24.0)
_CLEAR_WHITE = (29.0, 34.0)
_CLEAR_OUT = 36.0


def _clear_text(d, f):
    if not (_CLEAR_IN[0] <= f < _CLEAR_OUT + 2):
        return
    x, y = CENTER_X - CLEAR_W / 2, 212
    wipe = _clip((f - _CLEAR_IN[0]) / (_CLEAR_IN[1] - _CLEAR_IN[0])) * CLEAR_W
    fade = _clip((_CLEAR_OUT + 2 - f) / 2)
    d.draw("clear_text", x, y, fade, QRectF(0, 0, wipe, CLEAR_H), w=wipe, h=CLEAR_H)
    white = _clip((f - _CLEAR_WHITE[0]) / (_CLEAR_WHITE[1] - _CLEAR_WHITE[0])) * fade
    d.draw("clear_text", x, y, white, QRectF(0, CLEAR_H, CLEAR_W, CLEAR_H))


def draw_donda(p, art, el):
    """ドンダフルコンボ。el は演出の頭からの秒。"""
    if el < 0:
        return
    f = el * FPS
    d = _Painter(p, art)
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.translate(0, LANE_DY)
    try:
        # 金はレーンの上下の黒い縁の内側だけ。TNDE も縁が金の上に乗っている。
        d.draw("gold", 0, GOLD_TOP, (f - 34.4) / 6.6, QRectF(0, GOLD_TOP, 1280, GOLD_BOTTOM - GOLD_TOP))
        # 紙吹雪は文字と扇の後ろ、バチは一番手前(利用者の指定 2026-12-22)。
        _paper(p, art, f)
        _clear_text(d, f)
        if f >= 37:
            i = bisect_right(_FAN_AT, f)
            d.draw("fan_l", 380, 197, src=QRectF(FAN_W * i, 0, FAN_W, 143))
            d.draw("fan_r", 2 * CENTER_X - 380 - FAN_W, 197, src=QRectF(FAN_W * i, 0, FAN_W, 143))
        if f >= 34:
            tx = CENTER_X - 327.5
            d.draw("rainbow", tx, 184, 0.76 * _clip((f - 34) / 3))
            d.draw("rainbow", tx, 184, 0.25 * _clip((f - 34) / 2), add=True)
            if f >= 37:
                d.draw("text", tx, 184)
                bright = _clip((f - 36) / 3) * _clip((55 - f) / 5.5)
                d.draw("text_fx", tx, 184, bright, add=True)
                d.draw("rainbow", tx, 184, bright * 0.45, add=True)
        _stars(d, f)
        _bachi(d, f)
    finally:
        p.restore()
