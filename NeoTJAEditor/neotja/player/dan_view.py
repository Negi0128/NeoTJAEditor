"""段位を選ぶ画面の絵。

上に段位の札、左に大きい札と合格の印・名札、右に課題曲と合格条件(AC の並び)。
札と印は手元の TNDE の素材(同梱しない)。板の色と面は成績の画面に合わせて、
黒と灰色だけにする。1920x1080 の数で描く。
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QPen

from neotja.player import look
from neotja.player.dan import RANKS
from neotja.player.difficulty import FALLBACK_MARK, course_mark
from neotja.player.results import _kantei

PANEL = QRectF(430, 322, 1440, 728)
DARK = QColor(24, 24, 25)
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


#: 自分のパックの右端に出す札。段位を作る・パックを書き出す。
MAKE, EXPORT = "作る", "書き出し"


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


def paint_plate(p, r, name):
    """左の大きい板。TNDE の System に絵が無いので、色だけの長方形にする。"""
    _round(p, r, QColor("#0c0c0d"), 20)
    _round(p, r.adjusted(8, 8, -8, -8), QColor(FLAT[tab_kind(name)]), 13)
    _vertical(p, QRectF(r.x(), r.y() + 52, r.width(), 262), short(name), 120, 11)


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


def paint_tab(p, r, name, sheet, failed=False):
    """札1枚(枠と合格の印は別)。failed は読めない段位(灰色の字)。"""
    kind = BLACK if failed or name in (None, MAKE, EXPORT) else tab_kind(name)
    _board(p, r, kind, sheet)
    # 字は AC と同じ黒。黒い札だけ白。
    _vertical(p, r.adjusted(10, 58, -10, -18), "戻る" if name is None else short(name),
              43, 0, "#8b8b8f" if failed else WHITE if kind == BLACK else "#121213")


def paint_frame(p, r, sheet):
    """選んでいる札の枠。"""
    _board(p, r.adjusted(-2, -2, 2, 2), FRAME, sheet)


def tab_row(n, pos):
    """n 枚の札の置き方 (0 枚目の左の端, 左の端に見える番目)。pos は選んでいる所(途中でもよい)。"""
    first = max(0.0, min(pos - SHOWN // 2, float(n - SHOWN)))
    return 960 - PITCH * min(n, SHOWN) / 2 + (PITCH - TAB_W) / 2 - first * PITCH, first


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
        paint_tab(p, r, name, sheet)
        if on:
            paint_frame(p, r, sheet)
        paint_seal(p, r.center().x(), r.y() + 30, 84, seals[k], art.get("seals"))
    return rects


#: 段位の題のブロックの右の端と、真ん中の高さ(1曲目の右上に重なる)。
CAPTION = 1862, 345


def _song_row(p, s, i, x, y, w, room, show=False):
    """課題曲の1行。room は曲名の幅、show は隠す曲でも名前を出すか。"""
    cy = y + 41
    _round(p, QRectF(x, y, w, 82), QColor(54, 54, 55), 14)
    _order(p, x + 56, cy, i, 31)
    mark = course_mark(s.course)
    mx, my = x + 162, cy - 12
    if mark is not None:
        p.drawPixmap(QRectF(mx - 26, my - 26, 52, 52), mark, QRectF(mark.rect()))
    else:
        p.setBrush(QColor(FALLBACK_MARK.get(s.course, "#e6248c")))
        p.drawEllipse(QPointF(mx, my), 23, 23)
    if s.level is not None:
        _kantei(p, mx, cy + 26, "★%d" % s.level, 24, 4.5, align=.5)
    look.draw_song(p, x + 236, cy, room, 76, "？？？" if s.hidden and not show else s.title, "",
                   45, 22, 1., 1.5)


def _songs(p, dan, x, y, w):
    for i, s in enumerate(dan.songs[:3]):
        wide = w - 270
        if dan.caption and not i:       # 題のブロックの手前まで
            wide = caption_box(dan.caption, *CAPTION)[0].x() - 20 - (x + 236)
        _song_row(p, s, i, x, y + i * 90, w, wide)


def _order_text(p, cx, cy, text, px, edge, color):
    """色の縁取りの字(1st・2nd・3rd)。"""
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
    _order_text(p, cx, cy, name, r * .72, r * .16, edge)


def _whole(p, cx, cy, r):
    """通しの条件の丸(1st などの代わり)。三つ巴。"""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffcf4a"))
    p.drawEllipse(QPointF(cx, cy), r, r)
    for i in range(3):
        p.save()
        p.translate(cx, cy)
        p.rotate(i * 120)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#b5730c"))
        p.drawEllipse(QPointF(0, -r * .34), r * .2, r * .2)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#b5730c"), r * .13, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(-r * .64, -r * .64, r * 1.28, r * 1.28), 20 * 16, 75 * 16)
        p.restore()


def _round(p, r, fill, radius, line=None):
    p.setPen(QPen(line, 2) if line is not None else Qt.NoPen)
    p.setBrush(fill)
    p.drawRoundedRect(r, radius, radius)


def _cell(p, r, number, unit, best, song=None):
    """条件1つ。上に合格の条件、下に自己ベスト。song は曲ごとの条件の曲の番目。

    「以上」「未満」は右の端、数字はその左に右ぞろえ。どの行も同じ所に来る。"""
    k = r.height() / 68
    top, rad = r.y() + 18 * k, 17 * k
    # 丸から右へ薄れていく色の帯。
    color = QColor("#ffcf4a" if song is None else ORDER[song % 3][1])
    g = QLinearGradient(r.x(), 0, r.x() + r.width() * .6, 0)
    color.setAlpha(90)
    g.setColorAt(0, color)
    color.setAlpha(0)
    g.setColorAt(1, color)
    _round(p, QRectF(r.x(), top - rad, r.width(), rad * 2), g, rad)
    if song is None:
        _whole(p, r.x() + rad, top, rad)
    else:
        _order(p, r.x() + rad, top, song, rad)
    right = r.right() - 14
    wide = QFontMetricsF(look.song_font(23 * k)).horizontalAdvance(unit) + 10 * k
    _kantei(p, right, top + k, unit, 23 * k, 4.5 * k, align=1)
    _kantei(p, right - max(58 * k, wide), top, number, 31 * k, 5.5 * k, align=1)
    low = QRectF(r.x(), r.y() + 42 * k, r.width(), 26 * k)
    _round(p, low, DARK, low.height() / 2)
    look.text_at(p, low.x() + 16, low.center().y(), "自己ベスト", 16 * k, QColor("#bdbdbd"))
    look.text_at(p, right, low.center().y(), best, 21 * k, QColor(WHITE),
                 font=look.song_font, right=True)


def _box(p, r, text, k=1.):
    """条件の枠と、上の線に載る見出しの札。中身を置く矩形を返す。"""
    tab = 30 * k
    _round(p, QRectF(r.x(), r.y() + tab / 2, r.width(), r.height() - tab / 2), QColor(54, 54, 55),
           14, QColor(92, 92, 94))
    t = QRectF(r.x(), r.y(), 210, tab)
    _round(p, t, QColor(104, 104, 106), tab / 2)
    _kantei(p, t.center().x(), t.center().y(), text, 21 * k, 4 * k, align=.5)
    return QRectF(r.x() + 12, r.y() + tab + 6 * k, r.width() - 24, r.height() - tab - 16 * k)


def _conditions(p, dan, best, x, y, w, h):
    look.text_at(p, x + 6, y + 15, "合格条件", 26, QColor(WHITE), font=look.song_font)
    y, h = y + 40, h - 40
    fmt = "{:,}".format

    def value(kind, song=0, unit=""):
        v = (best or {}).get(kind)
        if isinstance(v, (list, tuple)):
            v = v[song] if song < len(v) else None
        return "－" if v is None else fmt(v) + unit

    gap, rows = 14, max(3, len(dan.exams))
    high = (h - gap * (rows - 1)) / rows
    k = min(1., high / 114)
    gw = 322
    c = _box(p, QRectF(x, y, gw, high), "魂ゲージ", k)
    _cell(p, c, "%d" % dan.gauge[0], "%以上", value("Gauge", unit="%"))
    ex, ew = x + gw + 18, w - gw - 18
    for j, e in enumerate(dan.exams):
        c = _box(p, QRectF(ex, y + j * (high + gap), ew, high), e.name, k)
        # 横を3つに分け、曲ごとの条件は1つずつ、通しの条件はいちばん左に置く。
        n = max(3, len(e.limits))
        cw = (c.width() - 18 * (n - 1)) / n
        for i, lim in enumerate(e.limits):
            _cell(p, QRectF(c.x() + i * (cw + 18), c.y(), cw, c.height()), fmt(lim[0]),
                  "未満" if e.less else "以上", value(e.kind, i), i if e.per_song else None)


def caption_box(text, right, y):
    """段位の題のブロック。(矩形, 字の大きさ)。y は真ん中。"""
    px = 28.0
    wide = QFontMetricsF(look.song_font(px)).horizontalAdvance(text)
    k = min(1.0, 700 / max(1.0, wide))          # 省略はせず、縮める
    return QRectF(right - wide * k - 52, y - 21, wide * k + 52, 42), px * k


def paint_caption(p, text, right, y):
    """右上に重ねる、段位の題。白いブロックに黒い縁。"""
    if text:
        r, px = caption_box(text, right, y)
        _round(p, r.adjusted(-5, -5, 5, 5), QColor("#0c0c0d"), 26)
        _round(p, r, look.SELECT, 21)
        _kantei(p, r.center().x(), y, text, px, 0, "#121213", .5)


def paint_nameplate(p, pm):
    """左の下の名札。"""
    if pm is not None:
        k = min(350 / pm.width(), 112 / pm.height())
        w, h = pm.width() * k, pm.height() * k
        p.drawPixmap(QRectF(220 - w / 2, 1050 - h, w, h), pm, QRectF(pm.rect()))


def paint_failed(p, failed):
    """読めない段位。左に灰色の板、右に読み込めないわけ。"""
    r = PANEL
    _round(p, r, look.PLANE, 18)
    plate = QRectF(107.5, 322, 225, 513)
    _round(p, plate, QColor("#0c0c0d"), 20)
    _round(p, plate.adjusted(8, 8, -8, -8), QColor("#3a3a3c"), 13)
    _vertical(p, QRectF(plate.x(), plate.y() + 52, plate.width(), 262), short(failed.title),
              120, 11, "#b4b4b8")
    x, room = r.x() + 56, r.width() - 112
    look.text_at(p, x, r.y() + 76, "この段位は読み込めません", 44, QColor(RED), font=look.song_font)
    y = r.y() + 168
    for line in failed.why.splitlines()[:5]:
        why, _, where = line.partition(": ")
        _round(p, QRectF(r.x() + 20, y - 44, r.width() - 40, 88), QColor(54, 54, 55), 14)
        look.text_at(p, x, y - 17 if where else y, why, 32, QColor(WHITE), room)
        if where:
            look.text_at(p, x, y + 22, where, 24, QColor("#bdbdbd"), room)
        y += 100
    look.text_at(p, x, r.bottom() - 40, failed.place, 24, QColor("#8b8b8f"), room)


def paint_body(p, dan, seal, best, art):
    """左の大きい札と、右の課題曲・合格条件。

    art は {"plates": Plate.png, "seals": DanRank.png}(無いものは自前の絵)。"""
    r = PANEL
    _round(p, r, look.PLANE, 18)
    paint_plate(p, QRectF(107.5, 322, 225, 513), dan.title)
    paint_seal(p, 220, 722, 252, seal, art.get("seals"))
    _songs(p, dan, r.x() + 20, r.y() + 20, r.width() - 40)
    paint_caption(p, dan.caption, *CAPTION)
    _conditions(p, dan, best, r.x() + 20, r.y() + 300, r.width() - 40, r.height() - 318)
