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

from collections import deque

from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtGui import QImage, QPainter, QPixmap, QRegion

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
    "clear_chara": "9_End/Clear/Clear_Chara.png",
    "failed_loop": "9_End/ClearFailed/Clear_Failed1.png",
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
#: 開ききった「祝」の扇を、縦だけ 100% ↔ 105% で伸び縮みさせて仰いでいる
#: ように見せる(利用者の指定 2026-12-22)。下端(持ち手)を固定。
#: 0.125秒で1往復(30fps で 3.75コマ)。開ききってから3往復ぶんは止めておく。
FAN_H = 143
FAN_STRETCH = 0.05
FAN_SQUASH_PERIOD = 0.125 * 30.0
FAN_STILL_CYCLES = 3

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
SOUND = {"donda": "9_End/DondaFullCombo.wav", "fullcombo": "9_End/FullCombo.wav",
         "clear": "9_End/Clear.wav", "failed": "9_End/Failed.wav"}
#: 〔クリアボイス〕を切ったとき。どんちゃんの声だけを抜いた音(効果音は鳴らす)。
#: クリアとクリア失敗には、もともと声が入っていない。
SOUND_NO_VOICE = dict(SOUND, donda="9_End/DondaFullCombo_NoVoice.wav",
                      fullcombo="9_End/FullCombo_NoVoice.wav")


def sound_rel(kind, voice=True):
    """演出の音の相対パス。無い種類なら None。"""
    return (SOUND if voice else SOUND_NO_VOICE).get(kind)


#: クリア失敗。TNDE が描き上げてある26コマ(600x230)を30コマ/秒で流し、
#: そのあとは Clear_Failed1(倒れたバチが揺れる3段、各150)を繰り返す。
FAILED_FRAMES = ("9_End/ClearFailed/%d.png", 26)
#: コマの左上(TNDE の座標)。横はレーンの中央、縦は1コマ目の立ったバチの
#: 足元をドンダフルコンボの立ち位置(y=343)に合わせた。
FAILED_X, FAILED_Y = CENTER_X - 300, 145
#: Loop の1段がコマのどこに重なるか(26コマ目と文字が1画素も違わずに重なる位置)。
FAILED_LOOP_DX, FAILED_LOOP_Y, FAILED_LOOP_H = -3, 47, 150
FAILED_LOOP_STEP = 5
#: Loop で文字が通る縦の帯(Loop の1段の座標 x 132..476。3段目の文字は x=474 まで出る)。2・3段目は文字が
#: 下へずれて描かれているので、帯は上下いっぱいに取る。文字は動かさない
#: (利用者の指定 2026-12-22)ので、この帯は26コマ目の止まった絵を出し、
#: Loop からは帯の外の倒れたバチだけを使う。
FAILED_TEXT_X0, FAILED_TEXT_X1 = 132, 476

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


def cached(skin_dir):
    """読み込み済みなら load_cached と同じもの、まだなら None(読みに行かない)。"""
    return _CACHE.get(str(skin_dir))


_NEEDS = {"donda": ("gold", "bachi", "text"), "fullcombo": ("fc",),
          "clear": ("clear_chara", "clear_text"), "failed": ("failed",)}


def prepare(art):
    """重い下ごしらえ(文字を1文字ずつに分ける。約0.15秒)を先に済ませる。
    演出の頭で引っかからないよう、ゲーム画面が手すきのうちに呼ぶ。"""
    if "clear_text" in art and "clear_letters" not in art:
        art["clear_letters"] = split_letters(art["clear_text"])
    if "text" in art and "donda_letters" not in art:
        art["donda_letters"] = split_donda_letters(art["text"], art.get("text_fx"))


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
    elif kind == "clear":
        draw_clear(p, art, el)
    elif kind == "failed":
        draw_failed(p, art, el)


def draw_failed(p, art, el):
    """クリア失敗(魂ゲージがクリアに届かなかった)。el は演出の頭からの秒。"""
    if el < 0:
        return
    frames = art.get("failed")
    if not frames:
        return
    k = int(el * FPS)
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.translate(0, LANE_DY)
    try:
        last = len(frames) - 1
        loop = art.get("failed_loop")
        if k > last and loop is not None:
            row = ((k - last - 1) // FAILED_LOOP_STEP) % 3
            lx, ly = FAILED_X + FAILED_LOOP_DX, FAILED_Y + FAILED_LOOP_Y
            x0 = int(round(lx + FAILED_TEXT_X0))
            x1 = int(round(lx + FAILED_TEXT_X1))
            band = QRect(x0, int(FAILED_Y) - 1, x1 - x0, 232)
            # 文字の帯: 26コマ目のまま(Loop の1段目と1画素も違わない絵)。
            p.save()
            p.setClipRect(band)
            p.drawPixmap(QRectF(FAILED_X, FAILED_Y, 600, 230), frames[last],
                         QRectF(0, 0, 600, 230))
            p.restore()
            # 倒れたバチ: 帯の外だけ。
            p.save()
            outer = QRect(int(round(lx)), int(round(ly)), 600, FAILED_LOOP_H)
            p.setClipRegion(QRegion(outer).subtracted(QRegion(band)))
            p.drawPixmap(QRectF(lx, ly, 600, FAILED_LOOP_H), loop,
                         QRectF(0, row * FAILED_LOOP_H, 600, FAILED_LOOP_H))
            p.restore()
        else:
            p.drawPixmap(QRectF(FAILED_X, FAILED_Y, 600, 230), frames[min(k, last)],
                         QRectF(0, 0, 600, 230))
    finally:
        p.restore()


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
                          ("fc", FC_FRAMES), ("failed", FAILED_FRAMES)):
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

# --- 「クリア成功」を1文字ずつ出す(アーケードの録画を1コマずつ測った) ---------
#: 1文字目が出るコマと、文字の間隔(コマ。約0.04秒)。
_LETTER_F0 = 15.0
_LETTER_STEP = 1.25
#: 1文字の出方。足元を軸に**縦にだけ**引き伸ばされて出て、2コマ後(約0.07秒)に
#: いちばん伸び、7コマ後(約0.23秒)に元の形へ縮んで収まる。アーケードの録画で
#: 文字の上端は約15px(480p)上がるのに下端と幅はほとんど変わらない = 上への
#: 引き伸ばし(利用者の指定 2026-12-22「上に引き伸ばされる感じ」)。
_LETTER_PEAK, _LETTER_SETTLE = 2.0, 7.0
_LETTER_STRETCH = 0.4                  # いちばん伸びたときの縦の倍率 - 1
_LETTER_LIFT = 3.0                     # 足元のわずかな浮き
#: 文字を分ける境目(塗りの色のかたまりの中心の x)。ク|リ|ア|成|功。
_LETTER_CUTS = (60, 125, 187, 257)
_CLEAR_WHITE = (29.0, 34.0)
_CLEAR_OUT = 36.0


#: クリアだけの続き(アーケードの録画から)。文字がそろって約0.4秒後に1回だけ
#: 白く光って戻る。その後は文字のまわりで星が瞬き、バチは軽く上下に揺れ続ける。
_CLEAR_FLASH = (36.0, 38.0, 44.0)       # 光り始め・いちばん白い・戻りきり
_SPARKLE_F = 52.0                        # 星が瞬き始める
_SPARKLE_EVERY = 4                       # 何コマごとに1つ増やすか
_SPARKLE_LIFE = 10                       # 1つの星が出ている長さ(コマ)
_BOB_PERIOD = 21.0                       # バチの揺れの周期(コマ。約0.7秒)
_BOB_PX = 3.0


def _qimage_rgba(img):
    """QImage(ARGB32) を (h, w, 4) の uint8 [B, G, R, A] へ写す。"""
    import numpy as np
    img = img.convertToFormat(QImage.Format_ARGB32)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits(), np.uint8, bpl * h).reshape(h, bpl)
    return buf[:, :w * 4].reshape(h, w, 4).copy()


def _qimage_from(arr):
    h, w = arr.shape[:2]
    import numpy as np
    arr = np.ascontiguousarray(arr)
    return QImage(arr.data, w, h, w * 4, QImage.Format_ARGB32).copy()


def letter_labels(top, fill, cuts, split_at=(), erode=0, pins=()):
    """文字ごとの番号の地図((h, w)、見えない画素は -1)。

    fill は「縁取りの内側の塗り」の (h, w) の真偽。塗りを色のかたまりごとに
    拾い、かたまりの中心の x を cuts で切って文字を決める(クの払いがリの下へ
    入り込むような形でも、かたまりごと持っていけば崩れない)。そのあと縁取り
    など残りの見える画素を「いちばん近い塗りの文字」へ配る。

    - erode: 塗りを先に何画素か削る(隣の文字と細くつながっているのを切る)。
    - split_at: 削ってもつながったままの2文字のかたまり用。かたまりがこの x を
      またいでいたら、そこだけ1画素ずつ x で切り分ける。
    - pins: (x0, y0, x1, y1, 元の番号, 正しい番号)。濁点や小さな点のように
      隣の文字の塗りとつながっていて取られてしまうものを、矩形の中の
      「元の番号」の塗りだけ正しい文字へ戻す。"""
    import numpy as np
    h, w = fill.shape
    fill = fill.copy()
    for _ in range(int(erode)):
        n = fill.copy()
        n[1:] &= fill[:-1]
        n[:-1] &= fill[1:]
        n[:, 1:] &= fill[:, :-1]
        n[:, :-1] &= fill[:, 1:]
        fill = n
    lab = np.full((h, w), -1, np.int32)
    f = fill.tolist()                      # 1画素ずつ触るのはリストのほうが速い
    seen = [[False] * w for _ in range(h)]
    cuts = [float(c) for c in cuts]
    for y0, x0 in zip(*np.nonzero(fill)):
        y0, x0 = int(y0), int(x0)
        if seen[y0][x0]:
            continue
        seen[y0][x0] = True
        comp, i, sx = [(y0, x0)], 0, 0
        while i < len(comp):
            cy, cx = comp[i]
            i += 1
            sx += cx
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < h and 0 <= nx < w and f[ny][nx] and not seen[ny][nx]:
                    seen[ny][nx] = True
                    comp.append((ny, nx))
        cys, cxs = (np.array(v) for v in zip(*comp))
        lo, hi = int(cxs.min()), int(cxs.max())
        if any(lo < c <= hi for c in split_at):
            lab[cys, cxs] = np.searchsorted(cuts, cxs, side="right")
        else:
            lab[cys, cxs] = bisect_right(cuts, sx / len(comp))
    for x0, y0, x1, y1, was, k in pins:
        box = lab[y0:y1, x0:x1]
        box[box == was] = k
    # 縁取りなど残りの見える画素は、近い塗りの文字へ(1画素ずつ広げる)。
    return _grow_labels(lab, top[:, :, 3] > 0)


def cut_letters(lab, layers):
    """lab で layers(同じ大きさの (h, w, 4) の並び)を1文字ずつに切る。

    返り値は文字ごとの ([各 layer の QPixmap], 足元の中心 x, 足元 y)。"""
    import numpy as np
    out = []
    for k in range(int(lab.max()) + 1 if lab.size else 0):
        mask = lab == k
        if not mask.any():
            continue
        ys, xs = np.nonzero(mask)
        pms = []
        for arr in layers:
            one = np.zeros_like(arr)
            one[mask] = arr[mask]
            pms.append(QPixmap.fromImage(_qimage_from(one)))
        out.append((pms, (int(xs.min()) + int(xs.max()) + 1) / 2.0, int(ys.max()) + 1.0))
    return out


def split_letters(pm):
    """Clear_Text_End.png(上段が文字、下段が白)を1文字ずつの絵に分ける。

    文字どうしは縁取りでつながっていて縦にまっすぐは切れない(クの払いが
    リの下へ入り込む)ので、橙の塗りのかたまりで文字を決める(letter_labels)。
    返り値は文字ごとの (上段の絵, 下段の白の絵, 足元の中心 x, 足元 y)。"""
    whole = _qimage_rgba(pm.toImage())
    w, h = min(whole.shape[1], CLEAR_W), min(whole.shape[0] // 2, CLEAR_H)
    if w <= 0 or h <= 0:
        return []
    top, white = whole[:h, :w], whole[h:2 * h, :w]
    b, r, a = (top[:, :, i].astype(int) for i in (0, 2, 3))
    fill = (a > 200) & (r > 170) & (b < 140) & (r - b > 80)
    lab = letter_labels(top, fill, _LETTER_CUTS)
    return [(pms[0], pms[1], cx, bottom)
            for pms, cx, bottom in cut_letters(lab, [top, white])]


#: 「ドンダフルコンボ!!」(Donda_Text.png 655x150)を10文字に分ける決め事。
#: 斜体で塗りどうしがつながっているので、塗りを2画素削ってから色のかたまりで
#: 分け、削ってもつながったまま(ダとフの上、コとンの下)は x で切る。濁点・
#: 点は隣の文字に取られるので矩形で戻す(ドの濁点・ダの濁点・2つ目のンの点)。
#: 1文字目が出るコマ(TNDE で文字が出るコマ)。
_DONDA_LETTER_F0 = 37.0
#: ポップの長さ(クリア成功の何倍か)。約0.47秒で収まる(利用者の指定 2026-12-22)。
_DONDA_POP_LENGTH = 2.0
#: いちばん伸びたときの縦の倍率 - 1(クリア成功は 0.4。利用者の指定で控えめに)。
_DONDA_POP_STRETCH = 0.25
_DONDA_CUTS = (90, 155, 205, 290, 357, 432, 480, 563, 594)
_DONDA_SPLIT_AT = (205, 432)
_DONDA_PINS = ((60, 20, 90, 56, 1, 0), (200, 20, 232, 64, 3, 2),
               (190, 55, 215, 85, 3, 2), (410, 24, 438, 56, 5, 6))


def split_donda_letters(text_pm, fx_pm=None):
    """Donda_Text(と同じ形の白い Donda_Text_Effect)を1文字ずつに分ける。
    返り値は文字ごとの ([文字の絵, 白の絵], 足元の中心 x, 足元 y)。"""
    import numpy as np
    top = _qimage_rgba(text_pm.toImage())
    layers = [top]
    if fx_pm is not None:
        fx = _qimage_rgba(fx_pm.toImage())
        if fx.shape == top.shape:
            layers.append(fx)
    b, g, r, a = (top[:, :, i].astype(int) for i in range(4))
    hi = np.maximum(np.maximum(r, g), b)
    lo = np.minimum(np.minimum(r, g), b)
    fill = (a > 200) & (hi > 120) & (hi - lo > 50)
    lab = letter_labels(top, fill, _DONDA_CUTS, split_at=_DONDA_SPLIT_AT,
                        erode=2, pins=_DONDA_PINS)
    # 白い版は文字より少し太い。はみ出したぶんも近い文字へ配る。
    if len(layers) > 1:
        lab = _grow_labels(lab, layers[1][:, :, 3] > 0)
    return cut_letters(lab, layers)


def _grow_labels(lab, visible):
    """まだ番号の無い見える画素へ、となりの番号を広げる。"""
    import numpy as np
    h, w = lab.shape
    for _ in range(64):
        todo = visible & (lab < 0)
        if not todo.any():
            break
        grown = lab.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                src = np.full((h, w), -1, np.int32)
                src[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)] = \
                    lab[max(-dy, 0):h + min(-dy, 0), max(-dx, 0):w + min(-dx, 0)]
                take = todo & (grown < 0) & (src >= 0)
                grown[take] = src[take]
        if (grown == lab).all():
            break
        lab = grown
    return lab


def _letter_pose(u, length=1.0, stretch=_LETTER_STRETCH):
    """文字が出てから u コマ目の (不透明度, 縦の倍率, 浮き)。

    length は伸び縮みにかける長さの倍率(出てくるときの薄さは変えない)。"""
    alpha = _clip((u + 1.0) / 1.5)
    u = (u + 1.0) / length - 1.0
    if u <= _LETTER_PEAK:
        env = 0.8 + 0.2 * _clip((u + 1.0) / (_LETTER_PEAK + 1.0))
    else:
        v = _clip((u - _LETTER_PEAK) / (_LETTER_SETTLE - _LETTER_PEAK))
        env = 1.0 - v * v * (3 - 2 * v)
    return alpha, 1.0 + stretch * env, _LETTER_LIFT * env


def _pop_letters(d, letters, f0, f, x, y, fade, over=0.0, over_add=False,
                 step=_LETTER_STEP, length=1.0, stretch=_LETTER_STRETCH):
    """1文字ずつ出す。文字は足元を軸に上へ引き伸ばされてから縮んで収まる。

    letters は ([下の絵, 重ねる絵], 足元の中心 x, 足元 y) の並び。重ねる絵
    (白く光る版)は over の濃さで、over_add なら足し算で重ねる。"""
    p = d.p
    for i, (pms, cx, bottom) in enumerate(letters):
        alpha, sy, lift = _letter_pose(f - (f0 + step * i), length, stretch)
        a = alpha * fade
        if a <= 0:
            continue
        p.save()
        p.translate(QPointF(x + cx, y + bottom - lift))
        p.scale(1.0, sy)
        p.translate(QPointF(-cx, -bottom))
        p.setOpacity(d.base * a)
        p.drawPixmap(0, 0, pms[0])
        if over > 0 and len(pms) > 1:
            p.setOpacity(d.base * a * _clip(over))
            if over_add:
                p.setCompositionMode(QPainter.CompositionMode_Plus)
            p.drawPixmap(0, 0, pms[1])
        p.restore()


def _clear_letters(d, f, x, y, fade, white):
    letters = d.art.get("clear_letters")
    if letters is None:
        letters = d.art["clear_letters"] = split_letters(d.art["clear_text"])
    _pop_letters(d, [([top, wh], cx, bottom) for top, wh, cx, bottom in letters],
                 _LETTER_F0, f, x, y, fade, white)


def _clear_text(d, f, stay=False):
    """stay=True(クリア)は白く1回光ったあと、消えずにそのまま残す。"""
    if f < _LETTER_F0 - 1 or (not stay and f >= _CLEAR_OUT + 2):
        return
    x, y = CENTER_X - CLEAR_W / 2, 212
    fade = 1.0 if stay else _clip((_CLEAR_OUT + 2 - f) / 2)
    if stay:
        a, top, b = _CLEAR_FLASH
        white = _clip((f - a) / (top - a)) * _clip((b - f) / (b - top))
    else:
        white = _clip((f - _CLEAR_WHITE[0]) / (_CLEAR_WHITE[1] - _CLEAR_WHITE[0]))
    if "clear_text" in d.art:
        _clear_letters(d, f, x, y, fade, white)


def _hash01(n, salt):
    """n ごとに決まる 0..1 の値(同じ時刻なら必ず同じ絵になるよう、乱数は使わない)。"""
    v = math.sin(n * 12.9898 + salt * 78.233) * 43758.5453
    return v - math.floor(v)


def _sparkles(d, f):
    """文字のまわりで瞬く小さな星。"""
    if f < _SPARKLE_F or "star" not in d.art:
        return
    x0, y0 = CENTER_X - CLEAR_W / 2 - 10, 212 - 6
    first = int((f - _SPARKLE_F - _SPARKLE_LIFE) // _SPARKLE_EVERY) + 1
    last = int((f - _SPARKLE_F) // _SPARKLE_EVERY)
    for n in range(max(0, first), last + 1):
        t = (f - _SPARKLE_F - n * _SPARKLE_EVERY) / _SPARKLE_LIFE
        if not 0.0 < t < 1.0:
            continue
        size = (24 + 12 * _hash01(n, 3)) * math.sin(math.pi * t)
        cx = x0 + (CLEAR_W + 20) * _hash01(n, 1)
        cy = y0 + (CLEAR_H + 12) * _hash01(n, 2)
        d.draw("star", cx - size / 2, cy - size / 2, 2.0 * math.sin(math.pi * t),
               add=True, w=size, h=size)


#: クリアのバチ(Clear_Chara.png、180四方の6コマ×左右2段)。絵の並びは
#: Bachi.png と同じで、頭の2コマだけ入れ替わっている。
CLEAR_CHARA = 180
_CLEAR_POSE = (1, 0, 2, 3, 4, 5)
#: クリアのバチはドンダフルコンボと同じ動きで出てきて、f37 の立ち位置で止まる
#: (その先の跳び上がりは金に変わる演出の一部なので使わない)。
CLEAR_HOLD_F = 37


def _clear_chara(d, f):
    x, y = _bachi_pos(min(f, CLEAR_HOLD_F))
    if f > CLEAR_HOLD_F:
        # 止まったあとは軽く上下に揺れる(沈んで戻る)。
        y += _BOB_PX * (1 - math.cos(2 * math.pi * (f - CLEAR_HOLD_F) / _BOB_PERIOD)) / 2
    pose = _CLEAR_POSE[_POSES[bisect_right(_POSE_AT, f)]]
    alpha = (f + 1) / 6
    # Bachi.png(151x168)と足元・横の中心をそろえる。
    dx, dy = (CLEAR_CHARA - BACHI_W) / 2, CLEAR_CHARA - BACHI_H
    for row, left in ((0, x), (1, 2 * CENTER_X - x - BACHI_W)):
        d.draw("clear_chara", left - dx, y - dy, alpha,
               QRectF(pose * CLEAR_CHARA, row * CLEAR_CHARA, CLEAR_CHARA, CLEAR_CHARA))


def draw_clear(p, art, el):
    """クリア(ノルマに届いたがフルコンボではない)。el は演出の頭からの秒。"""
    if el < 0:
        return
    f = el * FPS
    d = _Painter(p, art)
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.translate(0, LANE_DY)
    try:
        _clear_text(d, f, stay=True)
        _sparkles(d, f)
        _clear_chara(d, f)
    finally:
        p.restore()


def _fan_scale(f):
    """「祝」の扇の縦の倍率。開ききって3往復ぶんは 1.0、そのあと 1.0 ↔ 1.05。"""
    t = f - _FAN_AT[-1] - FAN_STILL_CYCLES * FAN_SQUASH_PERIOD
    if t <= 0:
        return 1.0
    return 1.0 + FAN_STRETCH * (1 - math.cos(2 * math.pi * t / FAN_SQUASH_PERIOD)) / 2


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
            src = QRectF(FAN_W * i, 0, FAN_W, FAN_H)
            h = FAN_H * _fan_scale(f)
            top = 197 + FAN_H - h
            d.draw("fan_l", 380, top, src=src, h=h)
            d.draw("fan_r", 2 * CENTER_X - 380 - FAN_W, top, src=src, h=h)
        if f >= 34:
            tx = CENTER_X - 327.5
            d.draw("rainbow", tx, 184, 0.76 * _clip((f - 34) / 3))
            d.draw("rainbow", tx, 184, 0.25 * _clip((f - 34) / 2), add=True)
            if f >= _DONDA_LETTER_F0 - 1:
                letters = art.get("donda_letters")
                if letters is None:
                    letters = art["donda_letters"] = split_donda_letters(
                        art["text"], art.get("text_fx"))
                bright = _clip((f - 36) / 3) * _clip((55 - f) / 5.5)
                # 「ドンダフルコンボ!!」は全部の文字が一度に、クリア成功と同じ
                # 形(上へ引き伸ばされて縮む)でポップする(利用者の指定 2026-12-22)。
                _pop_letters(d, letters, _DONDA_LETTER_F0, f, tx, 184, 1.0,
                             bright, over_add=True, step=0.0,
                             length=_DONDA_POP_LENGTH,
                             stretch=_DONDA_POP_STRETCH)
                d.draw("rainbow", tx, 184, bright * 0.45, add=True)
        _stars(d, f)
        _bachi(d, f)
    finally:
        p.restore()
