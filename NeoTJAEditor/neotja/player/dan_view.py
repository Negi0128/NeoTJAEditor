"""段位を選ぶ画面の絵。

上に段位の札、左に大きい札と合格の印・名札、右に課題曲と合格条件(AC の並び)。
札と印は手元の TNDE の素材(同梱しない)。板の色と面は成績の画面に合わせて、
黒と灰色だけにする。1920x1080 の数で描く。
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen, QPolygonF

from neotja.player import look
from neotja.player.dan import RANKS
from neotja.player.difficulty import FALLBACK_MARK, course_mark
from neotja.player.results import _kantei

PANEL = QRectF(430, 322, 1440, 728)
HEAD, SUB, DARK = QColor(82, 82, 83), QColor(62, 62, 63), QColor(24, 24, 25)
RED, GOLD, WHITE = "#ff6a55", "#ffd84a", "#ffffff"
#: 1〜3曲目の字と、地・縁の色(AC)。
ORDER = (("1st", "#a6f06a", "#1f7a2e"), ("2nd", "#7fdcf0", "#15608f"),
         ("3rd", "#f5949c", "#a02c40"))
#: 札の横の間・大きさと、一度に出す枚数。
PITCH, TAB_W, TAB_H, SHOWN = 88, 82, 196, 20
TAB_Y = 108
#: Plate.png の札(左の端, 幅, 上, 高さ)。並びは TAB_KIND の番号、最後は選んだ枠。
CELL = (12, 68, 4, 161)
CELL_PITCH = 80
BLACK, AMBER, REDS, TEAL, SILVER, GOLDS, CREAM, FRAME = range(8)
#: 素材が無いときの色。
FLAT = ("#262627", "#f5bf62", "#f4512f", "#378896", "#d5deec", "#f2c431", "#fbe6c3")


def short(name):
    """札に書く名前。決まった段位が入っていればそれだけ。"""
    return next((r for r in RANKS if r in name), name)


def tab_kind(name):
    name = short(name)
    if name not in RANKS:
        return CREAM
    i = RANKS.index(name)
    return (AMBER if i < 5 else TEAL if i < 10 else REDS if i < 15
            else SILVER if i < 18 else GOLDS if i == 18 else BLACK)


def _vertical(p, r, text, px, edge, color=WHITE):
    """勘亭流を縦に。高さに入らなければ縮める。"""
    text = text.replace("ー", "｜")
    n = max(1, len(text))
    px = min(px, r.height() / n / 1.04, r.width() * .92)
    step = px * 1.04
    y = r.center().y() - step * (n - 1) / 2
    for ch in text:
        _kantei(p, r.center().x(), y, ch, px, edge * px / 60, color, .5)
        y += step


def _board(p, r, kind, sheet):
    """札の地。素材があれば Plate.png、無ければ同じ色の面。"""
    if sheet is not None and not sheet.isNull():
        x, w, y, h = CELL
        p.drawPixmap(r, sheet, QRectF(x + CELL_PITCH * kind - 1, y, w + 2, h))
    elif kind == FRAME:
        p.setPen(QPen(look.SELECT, 7))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r.adjusted(3, 3, -3, -3))
    else:
        p.fillRect(r, QColor(0, 0, 0))
        p.fillRect(r.adjusted(5, 5, -5, -5), QColor(FLAT[kind]))


#: 左の大きい板の色(明るい所, 地, 暗い所)。並びは札の種類。
WOOD = (("#5c5c60", "#38383b", "#1e1e20"), ("#ffe3a6", "#f3b856", "#c27f26"),
        ("#ff8a66", "#ea4a2c", "#a9250f"), ("#6cc0cb", "#2f8796", "#175562"),
        ("#ffffff", "#ccd6e2", "#8796aa"), ("#fff0a0", "#f1c02c", "#b67a0c"),
        ("#fff6e4", "#f2dab2", "#c49f6a"))
#: 板の輪郭(250x566 の中の点)。木を割ったような、少し不ぞろいの上下。
EDGE = ((10, 22), (64, 8), (118, 16), (150, 6), (238, 14), (243, 120), (236, 262), (241, 410),
        (238, 548), (176, 560), (130, 550), (84, 561), (14, 552), (8, 430), (13, 284), (7, 140))
#: 木目(始まりの x, 途中のずれ, 終わりの x)。
GRAIN = ((42, 16, 50), (74, -12, 66), (108, 20, 112), (146, -16, 138), (178, 10, 186),
         (208, -10, 202))


def paint_plate(p, r, name):
    """左の大きい板。TNDE の System に絵が無いので自前で描く。"""
    light, base, dark = (QColor(c) for c in WOOD[tab_kind(name)])
    p.save()
    p.translate(r.center().x() - 125, r.y())
    p.scale(r.height() / 566, r.height() / 566)
    shape = QPainterPath()
    shape.addPolygon(QPolygonF([QPointF(*v) for v in EDGE]))
    shape.closeSubpath()
    p.setBrush(Qt.NoBrush)
    p.strokePath(shape, QPen(QColor("#0c0c0d"), 14, Qt.SolidLine, Qt.SquareCap, Qt.RoundJoin))
    g = QLinearGradient(0, 0, 60, 566)
    for at, c in ((0, light), (.28, base), (.62, base), (1, dark)):
        g.setColorAt(at, c)
    p.fillPath(shape, g)
    p.setClipPath(shape)
    for i, (a, mid, b) in enumerate(GRAIN):
        line = QPainterPath(QPointF(a, -4))
        line.cubicTo(QPointF(a + mid, 180), QPointF(b - mid, 360), QPointF(b, 570))
        c = QColor(dark)
        c.setAlpha(110 if i % 2 else 70)
        p.strokePath(line, QPen(c, 4 if i % 2 else 2.5))
    # 節
    for k in range(3):
        c = QColor(dark)
        c.setAlpha(110 - 25 * k)
        p.setPen(QPen(c, 3))
        p.drawEllipse(QPointF(194, 424), 7 + 8 * k, 15 + 14 * k)
    # 左上の面取りの光と、右下の影。
    for dx, dy, c, a in ((5, 5, QColor("#ffffff"), 150), (-7, -7, dark, 210)):
        c.setAlpha(a)
        edge = QPainterPath()
        edge.addRect(QRectF(-20, -20, 300, 620))
        p.fillPath(edge.subtracted(shape).united(shape.subtracted(shape.translated(dx, dy))), c)
    p.restore()
    _vertical(p, QRectF(r.center().x() - 100, r.y() + 46, 200, r.height() - 236), short(name), 120,
              7.5)


def paint_seal(p, cx, cy, size, seal, sheet):
    """合格の印。seal は (合格, 種類): 合格 1 = 赤・2 = 金、種類 0〜2 = 輪の色。"""
    if not seal or not seal[0]:
        return
    grade, ring = seal
    r = QRectF(cx - size / 2, cy - size / 2, size, size)
    if sheet is not None and not sheet.isNull():
        w = sheet.width() / 6
        p.drawPixmap(r, sheet, QRectF((ring * 2 + grade - 1) * w, 0, w, sheet.height()))
        return
    p.setPen(QPen(QColor(("#c8ccd2", "#e6b92c", "#8fe0ff")[ring]), size * .07))
    p.setBrush(DARK)
    p.drawEllipse(r.adjusted(size * .06, size * .06, -size * .06, -size * .06))
    _kantei(p, cx, cy, "合格", size * .36, size * .05, GOLD if grade == 2 else RED, .5)


def paint_tabs(p, names, index, seals, art):
    """上の段位の札。None は「戻る」。札の (番目, 矩形) を返す。"""
    n = len(names)
    first = max(0, min(index - SHOWN // 2, n - SHOWN))
    shown = names[first:first + SHOWN]
    left = 960 - PITCH * len(shown) / 2
    rects = []
    sheet = art.get("plates")
    for i, name in enumerate(shown):
        k = first + i
        on = k == index
        r = QRectF(left + i * PITCH + (PITCH - TAB_W) / 2, TAB_Y + (12 if on else 0), TAB_W, TAB_H)
        rects.append((k, r))
        kind = BLACK if name is None else tab_kind(name)
        _board(p, r, kind, sheet)
        # 字は AC と同じ黒。黒い札だけ白。
        _vertical(p, r.adjusted(10, 58, -10, -18), "戻る" if name is None else short(name),
                  43, 0, WHITE if kind == BLACK else "#121213")
        if on:
            _board(p, r.adjusted(-2, -2, 2, 2), FRAME, sheet)
        paint_seal(p, r.center().x(), r.y() + 30, 84, seals[k], art.get("seals"))
    return rects


def _songs(p, dan, x, y, w):
    for i, s in enumerate(dan.songs[:3]):
        cy = y + 52 + i * 104
        p.fillRect(QRectF(x, cy - 50, w, 100), look.CARD if i % 2 else QColor(54, 54, 55))
        _order(p, x + 58, cy, i, 42)
        mark = course_mark(s.course)
        mx, my = x + 162, cy - 16
        if mark is not None:
            p.drawPixmap(QRectF(mx - 32, my - 32, 64, 64), mark, QRectF(mark.rect()))
        else:
            p.setBrush(QColor(FALLBACK_MARK.get(s.course, "#e6248c")))
            p.drawEllipse(QPointF(mx, my), 29, 29)
        if s.level is not None:
            _kantei(p, mx, cy + 32, "★%d" % s.level, 30, 5, align=.5)
        look.draw_song(p, x + 236, cy, w - 270, 92, "？？？" if s.hidden else s.title, "",
                       50, 22, 1.)


def _order_text(p, cx, cy, text, px, edge, color):
    """色の縁取りの字(1st・2nd・3rd)。"""
    from PySide6.QtGui import QFontMetricsF
    from neotja.player.difficulty import draw_outlined, title_font
    f = title_font(px)
    fm = QFontMetricsF(f)
    draw_outlined(p, text, f, cx - fm.horizontalAdvance(text) / 2,
                  cy + (fm.ascent() - fm.descent()) / 2, edge, fill=WHITE, outline=color)


def _order(p, cx, cy, i, r):
    """1st・2nd・3rd の丸。"""
    name, fill, edge = ORDER[i % 3]
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(fill))
    p.drawEllipse(QPointF(cx, cy), r, r)
    _order_text(p, cx, cy, name, r * .9, r * .19, edge)


def _cell(p, r, limit, best, song=None, left=False):
    """条件1つ。上に合格の条件、下に自己ベスト。song は曲ごとの条件の曲の番目。
    left は数字を左へ寄せる(通しの条件)。"""
    top = QRectF(r.x(), r.y(), r.width(), r.height() * .56)
    p.fillRect(r, DARK)
    p.fillRect(top, SUB)
    x = r.x() + 14
    if song is not None:
        _order(p, x + 23, top.center().y(), song, 23)
    low = (top.bottom() + r.bottom()) / 2
    look.text_at(p, x, low, "自己ベスト", 20, QColor("#bdbdbd"))
    if left:
        _kantei(p, x, top.center().y(), limit, 36, 6)
        look.text_at(p, x + 124, low, best, 28, QColor(WHITE), font=look.song_font)
    else:
        _kantei(p, r.right() - 16, top.center().y(), limit, 36, 6, align=1)
        look.text_at(p, r.right() - 16, low, best, 28, QColor(WHITE), font=look.song_font,
                     right=True)


def _conditions(p, dan, best, x, y, w, h):
    p.fillRect(QRectF(x, y, w, 46), HEAD)
    _kantei(p, x + 20, y + 23, "合格条件", 30, 5)
    y, h = y + 58, h - 58
    gw = 330
    fmt = "{:,}".format

    def value(kind, song=0, unit=""):
        v = (best or {}).get(kind)
        if isinstance(v, (list, tuple)):
            v = v[song] if song < len(v) else None
        return "－" if v is None else fmt(v) + unit

    def label(r, text):
        p.fillRect(r, HEAD)
        look.text_mid(p, r.center().x(), r.center().y(), text, 32, QColor(WHITE), r.width() - 16,
                      font=look.song_font)

    rows = max(1, len(dan.exams))
    gap = 10
    high = min(104, (h - gap * (rows - 1)) / rows)
    label(QRectF(x, y, gw, 44), "魂ゲージ")
    _cell(p, QRectF(x, y + 44, gw, 104), "%d%%以上" % dan.gauge[0], value("Gauge", unit="%"))
    ex, ew = x + gw + 16, w - gw - 16
    for j, e in enumerate(dan.exams):
        yy = y + j * (high + gap)
        label(QRectF(ex, yy, 170, high), e.name)
        # 曲ごとの条件は横に並べ、通しの条件は右の端まで使う。
        n = len(e.limits)
        cw = (ew - 178 - 8 * (n - 1)) / n
        for i, lim in enumerate(e.limits):
            _cell(p, QRectF(ex + 178 + i * (cw + 8), yy, cw, high),
                  fmt(lim[0]) + ("未満" if e.less else "以上"), value(e.kind, i),
                  i if e.per_song else None, left=not e.per_song)


def paint_nameplate(p, pm):
    """左の下の名札。"""
    if pm is not None:
        k = min(350 / pm.width(), 112 / pm.height())
        w, h = pm.width() * k, pm.height() * k
        p.drawPixmap(QRectF(220 - w / 2, 1050 - h, w, h), pm, QRectF(pm.rect()))


def paint_body(p, dan, seal, best, art):
    """左の大きい札と、右の課題曲・合格条件。

    art は {"plates": Plate.png, "seals": DanRank.png}(無いものは自前の絵)。"""
    r = PANEL
    p.fillRect(r, look.PLANE)
    paint_plate(p, QRectF(70, 322, 300, 570), dan.title)
    paint_seal(p, 220, 800, 280, seal, art.get("seals"))
    _songs(p, dan, r.x() + 20, r.y() + 20, r.width() - 40)
    _conditions(p, dan, best, r.x() + 20, r.y() + 348, r.width() - 40, r.height() - 360)
