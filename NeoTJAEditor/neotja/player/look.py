"""Player の画面で共通の色・字・形(黒と灰色、選んだものだけ白)。

画面は 1920x1080 の数で決めて、倍率 s を掛けて描く。
勘亭流(difficulty.title_font)は曲名まわりだけ。それ以外の字はスーラ
(difficulty.ui_family。スキンに無ければ Yu Gothic UI)。利用者の指定 2027-01-01。
"""
import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen, QPolygonF

#: 地・面・札・選んだ札・上の帯。
BASE, PLANE, CARD = QColor(28, 28, 29), QColor(44, 44, 45), QColor(46, 46, 47)
SELECT, BAND, BAND_LINE = QColor(232, 232, 233), QColor(18, 18, 19), QColor(90, 90, 91)
#: 札の上の字(普段・選んだとき)。
TEXT, TEXT_ON = QColor(215, 215, 216), QColor(18, 18, 19)
#: 上の帯の高さ。
BAND_H = 92
#: 斜めの線の傾き(下へ 1 進むと左へこれだけ)。
SLANT = 0.0785


def mix(a, b, t):
    """色 a から b へ t(0〜1)だけ寄せる。"""
    t = max(0.0, min(1.0, t))
    return QColor(*(int(round(x + (y - x) * t))
                    for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


def ui_font(px):
    from neotja.player.difficulty import thin_font
    return thin_font(px, QFont.Bold)


def text_mid(p, cx, cy, text, px, color, width=None, font=ui_font):
    """(cx, cy) を真ん中に1行。width に入らなければ字を小さくする。"""
    f = font(px)
    fm = QFontMetricsF(f)
    w = fm.horizontalAdvance(text)
    if width and w > width:
        f = font(px * width / w)
        fm = QFontMetricsF(f)
        w = fm.horizontalAdvance(text)
    p.setFont(f)
    p.setPen(color)
    p.drawText(QPointF(cx - w / 2, cy + (fm.ascent() - fm.descent()) / 2), text)


def slanted(x, y, w, h, k=SLANT):
    """左右の辺が斜めの札。(x, y, w, h) は真ん中の高さでの位置。"""
    d = h * k / 2
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x + d, y), QPointF(x + w + d, y),
                               QPointF(x + w - d, y + h), QPointF(x - d, y + h)]))
    path.closeSubpath()
    return path


def _lines():
    star = [((.95 if i % 2 == 0 else .40) * math.sin(i * math.pi / 5),
             -(.95 if i % 2 == 0 else .40) * math.cos(i * math.pi / 5)) for i in range(11)]
    gear = [((.9 if i % 4 in (1, 2) else .66) * math.cos(i * math.pi / 16 + .1),
             (.9 if i % 4 in (1, 2) else .66) * math.sin(i * math.pi / 16 + .1)) for i in range(33)]
    return {
        "open": [[(-.6, -.85), (.25, -.85), (.65, -.45), (.65, .85), (-.6, .85), (-.6, -.85)],
                 [(.25, -.85), (.25, -.45), (.65, -.45)], [(-.25, .2), (.3, .2)],
                 [(-.25, .5), (.3, .5)]],
        "recent": [[(0, -.5), (0, 0), (.38, .22)]],
        "saved": [star],
        "folder": [[(-.9, .65), (-.9, -.6), (-.25, -.6), (0, -.35), (.9, -.35), (.9, .65),
                    (-.9, .65)]],
        "playlists": [[(-.3, y), (.85, y)] for y in (-.55, 0, .55)],
        "settings": [gear],
        "back": [[(.85, 0), (-.8, 0)], [(-.25, -.55), (-.8, 0), (-.25, .55)]],
    }


_LINES = _lines()
_RINGS = {"recent": [(0, 0, .85)], "settings": [(0, 0, .32)]}
_DOTS = {"playlists": [(-.75, y, .13) for y in (-.55, 0, .55)]}


def draw_icon(p, kind, cx, cy, r, color, fill=False):
    """線で描いた印(自前の絵)。fill なら中も塗る。"""
    p.save()
    p.translate(cx, cy)
    p.setBrush(color if fill else Qt.NoBrush)
    p.setPen(QPen(color, r * .13, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for pts in _LINES.get(kind, ()):
        poly = QPolygonF([QPointF(x * r, y * r) for x, y in pts])
        if fill:
            p.drawPolygon(poly)
        else:
            p.drawPolyline(poly)
    for x, y, q in _RINGS.get(kind, ()):
        p.drawEllipse(QPointF(x * r, y * r), q * r, q * r)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    for x, y, q in _DOTS.get(kind, ()):
        p.drawEllipse(QPointF(x * r, y * r), q * r, q * r)
    p.restore()


def song_font(px):
    from neotja.player.difficulty import title_font
    return title_font(px)


def text_at(p, x, cy, text, px, color, width=None, font=ui_font, right=False):
    """(x, cy) から1行(right なら x が右の端)。width を超えたら省略する。幅を返す。"""
    f = font(px)
    fm = QFontMetricsF(f)
    if width is not None:
        text = fm.elidedText(text, Qt.ElideRight, width)
    w = fm.horizontalAdvance(text)
    p.setFont(f)
    p.setPen(color)
    p.drawText(QPointF(x - w if right else x, cy + (fm.ascent() - fm.descent()) / 2), text)
    return w
