"""素材(太鼓さん次郎の System)が無いときに使う、自前で描いた簡単な絵。

素材は同梱しないので、System を指定していない人の画面にはスコア・コンボ・
魂ゲージ・太鼓・コース名が何も出なかった。叩くのに要るものだけを、素材と
**同じ大きさ・同じ並び**で描いて渡す。置き場所や動きは素材と同じ処理のまま。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QPainter, QPainterPath,
                           QPen, QPixmap)

FAMILIES = ("Yu Gothic UI", "Meiryo", "Segoe UI")
#: コース: (色, 字)。色は Player の印と同じ。
COURSES = {"Easy": ("#ff5a3c", "かんたん"), "Normal": ("#8cc63f", "ふつう"),
           "Hard": ("#2fa7c9", "むずかしい"), "Oni": ("#e6248c", "おに"),
           "Edit": ("#8a4fd0", "おに")}
JUDGES = {"good": ("#ffb020", "良"), "ok": ("#ffffff", "可"), "bad": ("#7f9dff", "不可")}


def _sheet(w, h):
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    return pm


def _painter(pm):
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    return p


def _font(px):
    have = set(QFontDatabase.families())
    f = QFont(next((n for n in FAMILIES if n in have), ""))
    f.setPixelSize(max(6, int(px)))
    f.setBold(True)
    return f


def _text(p, rect, text, px, fill, edge=3.0, outline="#141414"):
    """枠の真ん中へ、縁つきの字。入りきらなければ縮める。"""
    path = QPainterPath()
    path.addText(QPointF(0, 0), _font(px), text)
    b = path.boundingRect()
    if b.isEmpty():
        return
    k = min(1.0, (rect.width() - edge) / b.width(), (rect.height() - edge) / b.height())
    p.save()
    p.translate(rect.center())
    p.scale(k, k)
    p.translate(-b.center())
    p.strokePath(path, QPen(QColor(outline), edge, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.fillPath(path, QColor(fill))
    p.restore()


def _digits(w, h, colors, px, edge):
    """0-9 が横に並んだ数字。colors の数だけ段を作る。字の大きさは全部同じ。"""
    pm = _sheet(w, h)
    p = _painter(pm)
    cw, ch = w / 10.0, h / float(len(colors))
    font = _font(px)
    probe = QPainterPath()
    probe.addText(QPointF(0, 0), font, "0123456789")
    base = ch / 2.0 - probe.boundingRect().center().y()
    for row, color in enumerate(colors):
        for i in range(10):
            path = QPainterPath()
            path.addText(QPointF(0, 0), font, str(i))
            path.translate(cw * (i + 0.5) - path.boundingRect().center().x(), ch * row + base)
            p.strokePath(path, QPen(QColor("#141414"), edge, Qt.SolidLine,
                                    Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(path, QColor(color))
    p.end()
    return pm


def _drum():
    pm = _sheet(120, 133)
    p = _painter(pm)
    p.setPen(QPen(QColor("#141414"), 3))
    p.setBrush(QColor("#a8552a"))
    p.drawEllipse(QRectF(5, 11, 110, 110))
    p.setBrush(QColor("#f4e8cf"))
    p.drawEllipse(QRectF(17, 23, 86, 86))
    p.end()
    return pm


def _drum_glow(don):
    """叩いたときの光り。左右の半分ずつ使われる。"""
    pm = _sheet(120, 133)
    p = _painter(pm)
    p.setPen(Qt.NoPen)
    path = QPainterPath()
    if don:
        path.addEllipse(QRectF(19, 25, 82, 82))
    else:
        path.setFillRule(Qt.OddEvenFill)
        path.addEllipse(QRectF(5, 11, 110, 110))
        path.addEllipse(QRectF(17, 23, 86, 86))
    p.fillPath(path, QColor("#f84828" if don else "#5ac8f8"))
    p.end()
    return pm


def _gauge(filled):
    """魂ゲージ(上 44px)と、その下に「クリア」の字2つ(点灯・消灯)。

    左の赤は下半分だけ、クリア圏(x=547 から)は上まである。1本 13.9px。"""
    from neotja import game_screen as g
    pm = _sheet(700, 68)
    p = _painter(pm)
    p.setRenderHint(QPainter.Antialiasing, False)
    step_x, bar_h = g.GAUGE_CLEAR_STEP_X, g.GAUGE_BAR_H
    low = bar_h // 2
    if not filled:
        p.fillRect(QRectF(0, low - 2, step_x, bar_h - low + 2), QColor("#141414"))
        p.fillRect(QRectF(step_x - 6, 0, 700 - step_x + 6, bar_h), QColor("#141414"))
    one = g.GAUGE_FILL_W / float(g.GAUGE_BLOCKS)
    for i in range(g.GAUGE_BLOCKS):
        x0 = int(round(g.GAUGE_FILL_X0 + i * one))
        x1 = int(round(g.GAUGE_FILL_X0 + (i + 1) * one))
        clear = x1 > step_x
        color = (("#ffe04a" if clear else "#ff5a3c") if filled
                 else ("#5a4c14" if clear else "#4a1a14"))
        top = 2 if clear else low
        p.fillRect(QRectF(x0, top, x1 - x0 - 1, bar_h - top - 2), QColor(color))
    p.setRenderHint(QPainter.Antialiasing, True)
    (dx, dy), (lx, ly), gw, gh = g.GAUGE_CLEAR_GLYPH
    _text(p, QRectF(dx, dy, gw, gh), "クリア", 14, "#8c8c8c", 2.5)
    _text(p, QRectF(lx, ly, gw, gh), "クリア", 14, "#ffffff", 2.5)
    p.end()
    return pm


def _soul():
    pm = _sheet(80, 160)
    p = _painter(pm)
    for row, (ring, ink) in enumerate((("#4a4a4a", "#b4b4b4"), ("#ffb020", "#ffffff"))):
        p.setPen(QPen(QColor("#141414"), 3))
        p.setBrush(QColor(ring))
        p.drawEllipse(QRectF(14, row * 80 + 14, 52, 52))
        _text(p, QRectF(18, row * 80 + 18, 44, 44), "魂", 32, ink)
    p.end()
    return pm


def _combo_text():
    pm = _sheet(100, 100)
    p = _painter(pm)
    _text(p, QRectF(0, 26, 100, 23), "コンボ", 17, "#ffffff")
    _text(p, QRectF(0, 76, 100, 23), "コンボ", 17, "#ffe04a")
    p.end()
    return pm


_MAKERS = {
    "score_digits": lambda: _digits(293, 94, ("#ffffff", "#ff8a3c", "#7fd8ff"), 27, 4.0),
    "combo_white": lambda: _digits(400, 48, ("#ffffff",), 44, 5.0),
    "combo_silver": lambda: _digits(400, 48, ("#d4e4f4",), 44, 5.0),
    "combo_gold": lambda: _digits(400, 48, ("#ffe04a",), 44, 5.0),
    "combo_text": _combo_text,
    "drum": _drum,
    "drum_don": lambda: _drum_glow(True),
    "drum_ka": lambda: _drum_glow(False),
    "gauge_base": lambda: _gauge(False),
    "gauge": lambda: _gauge(True),
    "soul": _soul,
}
#: 片方だけ自前だと形がずれるもの。組のどれかが素材にあれば、自前は使わない。
_GROUPS = (("score_digits",), ("combo_white", "combo_silver", "combo_gold", "combo_text"),
           ("drum", "drum_don", "drum_ka"), ("gauge_base", "gauge"), ("soul",))


def fill_missing(skin):
    """素材の辞書 skin に、組ごと無いものだけ自前の絵を足す。"""
    for group in _GROUPS:
        if not any(k in skin for k in group):
            for k in group:
                skin[k] = _MAKERS[k]()


def course_symbol(name):
    """コース記号の代わり(色の丸と名前)。知らないコースは None。"""
    if name not in COURSES:
        return None
    color, text = COURSES[name]
    pm = _sheet(71, 63)
    p = _painter(pm)
    p.setPen(QPen(QColor("#141414"), 2))
    p.setBrush(QColor(color))
    p.drawEllipse(QRectF(17, 1, 37, 37))
    _text(p, QRectF(0, 41, 71, 21), text, 16, "#ffffff")
    p.end()
    return pm


def judge(kind):
    """判定文字(良・可・不可)の代わり。

    使い回しは呼ぶ側(画面)が持つ。モジュールに QPixmap を残すと、終了時に
    QApplication より後で壊れて異常終了することがある。"""
    color, text = JUDGES.get(kind) or JUDGES["good"]
    pm = _sheet(60, 46)
    p = _painter(pm)
    _text(p, QRectF(0, 0, 60, 46), text, 34, color, 5.0)
    p.end()
    return pm
