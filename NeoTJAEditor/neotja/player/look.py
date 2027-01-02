"""Player の画面で共通の色・字・形(黒と灰色、選んだものだけ白)。

画面は 1920x1080 の数で決めて、倍率 s を掛けて描く。
勘亭流(difficulty.title_font)は曲名まわりと、ジャンル・フォルダ・プレイリストの
名前。それ以外の字はスーラ
(difficulty.ui_family。スキンに無ければ Yu Gothic UI)。利用者の指定 2027-01-01。
"""
import math
import time
from functools import lru_cache

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QTextLayout, QTextOption)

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


def own_all(w):
    """この部品は自分の四角を全部塗る、と Qt に言う(paintEvent の頭で呼ぶ)。

    言わないと、塗るたびに後ろの画面の背景まで塗り直される(1080p で 1.4ms)。
    __init__ で言うだけでは、窓の QSS が当たるときに消される。"""
    if not w.testAttribute(Qt.WA_OpaquePaintEvent):
        w.setAttribute(Qt.WA_OpaquePaintEvent)


def tick_ms(w):
    """動きを描き直す間隔。画面の書き換えより細かく描いても見えないので、
    60Hz の画面(ノートPC の多く)では間を空ける。"""
    screen = w.screen()
    hz = screen.refreshRate() if screen is not None else 60.0
    return 6 if hz > 90 else 10


@lru_cache(maxsize=64)
def _outline(text, family):
    """100px で組んだ字の輪郭と、幅・上下。"""
    f = ui_font(100)
    fm = QFontMetricsF(f)
    path = QPainterPath()
    path.addText(QPointF(0, 0), f, text)
    return path, fm.horizontalAdvance(text), fm.ascent(), fm.descent()


def text_mid_moving(p, cx, cy, text, px, color, width=None):
    """text_mid と同じ1行を輪郭で描く。大きさが毎コマ変わる字に使う
    (字の絵は大きさごとに作り直しになって重い)。"""
    from neotja.player.difficulty import ui_family
    path, w, up, down = _outline(text, ui_family())
    k = px / 100.0
    if width and w * k > width:
        k = width / w
    p.save()
    p.translate(cx - w * k / 2, cy + (up - down) * k / 2)
    p.scale(k, k)
    p.fillPath(path, color)
    p.restore()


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
    def wrench():
        """斜めに置いた片口のスパナ。"""
        head = [math.radians(a) for a in range(158, 34, -12)]
        arc = [(.52 + .44 * math.cos(a), .44 * math.sin(a)) for a in head]
        pts = (arc + [(.46, .2), (.46, -.2)] + [(x, -y) for x, y in reversed(arc)]
               + [(-.8, -.17), (-.96, 0), (-.8, .17)])
        pts.append(pts[0])
        c = math.sqrt(.5)
        return [((x + y) * c, (y - x) * c) for x, y in pts]
    return {
        "wrench": [wrench()],
        "add": [[(-.7, 0), (.7, 0)], [(0, -.7), (0, .7)]],
        "play": [[(-.5, -.75), (.75, 0), (-.5, .75), (-.5, -.75)]],
        "edit": [[(-.85, .85), (-.7, .3), (.45, -.85), (.85, -.45), (-.3, .7), (-.85, .85)],
                 [(.15, -.55), (.55, -.15)]],
        "trash": [[(-.75, -.6), (.75, -.6)], [(-.25, -.6), (-.25, -.9), (.25, -.9), (.25, -.6)],
                  [(-.55, -.6), (-.45, .9), (.45, .9), (.55, -.6)],
                  [(-.17, -.25), (-.13, .55)], [(.17, -.25), (.13, .55)]],
        "image": [[(-.85, -.7), (.85, -.7), (.85, .7), (-.85, .7), (-.85, -.7)],
                  [(-.85, .45), (-.3, -.1), (.1, .3), (.4, .05), (.85, .45)]],
        "check": [[(-.7, .05), (-.2, .55), (.75, -.55)]],
        "close": [[(-.6, -.6), (.6, .6)], [(-.6, .6), (.6, -.6)]],
        "export": [[(-.3, -.35), (-.75, -.35), (-.75, .85), (.75, .85), (.75, -.35), (.3, -.35)],
                   [(0, .35), (0, -.9)], [(-.35, -.55), (0, -.9), (.35, -.55)]],
        "open": [[(-.6, -.85), (.25, -.85), (.65, -.45), (.65, .85), (-.6, .85), (-.6, -.85)],
                 [(.25, -.85), (.25, -.45), (.65, -.45)], [(-.25, .2), (.3, .2)],
                 [(-.25, .5), (.3, .5)]],
        "recent": [[(0, -.5), (0, 0), (.38, .22)]],
        "saved": [star],
        "folder": [[(-.9, .65), (-.9, -.6), (-.25, -.6), (0, -.35), (.9, -.35), (.9, .65),
                    (-.9, .65)]],
        "playlists": [[(-.3, y), (.85, y)] for y in (-.55, 0, .55)],
        "dans": [[(-.34, -.95), (.34, -.95), (.55, -.74), (.55, .74), (.34, .95), (-.34, .95),
                  (-.55, .74), (-.55, -.74), (-.34, -.95)],
                 [(-.28, -.1), (.28, -.1)], [(0, -.5), (0, .5)]],
        "requests": [[(0, -.95), (0, .3)], [(-.4, -.1), (0, .3), (.4, -.1)],
                     [(-.9, .1), (-.9, .8), (.9, .8), (.9, .1)]],
        "settings": [gear],
        "back": [[(.85, 0), (-.8, 0)], [(-.25, -.55), (-.8, 0), (-.25, .55)]],
    }


_LINES = _lines()
_RINGS = {"record": [(0, 0, .8)], "image": [(.35, -.3, .13)], "recent": [(0, 0, .85)], "settings": [(0, 0, .32)]}
_DOTS = {"record": [(0, 0, .42)], "more": [(x, 0, .17) for x in (-.65, 0, .65)], "playlists": [(-.75, y, .13) for y in (-.55, 0, .55)]}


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


#: 行の送り(字の大きさに対する割合)と、行の上の端から字の基準線まで。
LINE = 1.1
RISE = 0.88


def _lines(text, f, room):
    """room に収まるように折った行。言葉の切れ目を優先し、無ければ字の間で折る。"""
    lay = QTextLayout(text, f)
    opt = QTextOption()
    opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    lay.setTextOption(opt)
    lay.beginLayout()
    out = []
    while True:
        ln = lay.createLine()
        if not ln.isValid():
            break
        ln.setLineWidth(room)
        out.append((ln.textStart(), ln.textLength()))
    lay.endLayout()
    # QTextLayout の番目は UTF-16。
    raw = text.encode("utf-16-le")
    return [raw[a * 2:(a + n) * 2].decode("utf-16-le", "ignore") for a, n in out]


def _in_word(a, b):
    """a と b のあいだで折ると、言葉(英数字・カタカナ)の途中になるか。"""
    def kind(c):
        if "ァ" <= c <= "ヺ" or c == "ー":
            return 2
        return 1 if (c.isalnum() and ord(c) < 0x2000) or c in "'’" else 0
    return kind(a) != 0 and kind(a) == kind(b)


def _splits(lines):
    return any(u and v and _in_word(u[-1], v[0]) for u, v in zip(lines, lines[1:]))


@lru_cache(maxsize=600)
def _fit(text, font, px, room, max_h, keep, floor):
    wide = QFontMetricsF(font(px)).horizontalAdvance(text)
    if wide <= room:
        return px, (text,)
    one = px * room / wide * 0.995
    if one >= px * keep:
        return one, (text,)
    size = px
    while True:
        f = font(size)
        lines = _lines(text, f, room)
        if (len(lines) * size * LINE <= max_h
                and (size < px * 0.4 or not _splits(lines))
                and all(QFontMetricsF(f).horizontalAdvance(v.strip()) <= room + 1
                        for v in lines)):
            break
        if size <= floor:
            break
        size = max(floor, size * 0.95)
    # 折っても大きくならない・1文字だけ次の行へ落ちるなら、折らない
    if one >= size or one >= size * .7 and len(lines[-1].strip()) < 2:
        return one, (text,)
    # 最後の行に1文字だけ残らないように、行の長さをならす。
    w = room
    while len(lines) > 1 and w > room * 0.5:
        w *= 0.94
        more = _lines(text, f, w)
        if len(more) != len(lines) or _splits(more) and not _splits(lines):
            break
        lines = more
    return size, tuple(v.strip() for v in lines)


def fit_text(text, font, px, room, max_h, keep=0.6, floor=8.0):
    """省略せずに全部出すための (字の大きさ, 行)。

    1行に入るなら1行(keep 倍までは縮める)。それでも長ければ折り、高さが
    max_h に収まる中でいちばん大きい字にする。"""
    text = " ".join((text or "").split())
    return _fit(text, font, round(px, 1), round(room), round(max_h), keep, floor)


def draw_lines(p, x, top, lines, px, font, color=None, outline=0.0):
    """折った行を上から描く。outline があれば縁どり。次の行の上の端を返す。"""
    from neotja.player.difficulty import draw_outlined
    f = font(px)
    for v in lines:
        if outline:
            draw_outlined(p, v, f, x, top + px * RISE, outline)
        else:
            p.setFont(f)
            p.setPen(color)
            p.drawText(QPointF(x, top + px * RISE), v)
        top += px * LINE
    return top


#: 曲名・副題・★の縁取りの太さ(字の大きさに対する割合)。利用者の指定 2027-01-01。
EDGE_TITLE, EDGE_SUB, EDGE_LEVEL = 0.15, 0.28, 0.165


def song_block(room, high, title, sub, px, sub_px, s):
    """曲名と副題の置き方。(全体の高さ, [(行, 左のずれ, 上の端, 字の大きさ, 縁の太さ)])。

    どちらも省略しない。長ければ縮め、それでも入らなければ折る。"""
    spx, subs = fit_text(sub, song_font, sub_px, room, min(high * .4, sub_px * 4),
                         keep=0.85) if sub else (0, ())
    gap = 8 * s if subs else 0
    sub_h = len(subs) * spx * LINE + gap
    tpx, lines = fit_text(title, song_font, px, room, min(high - sub_h, px * 2.7))
    out, top = [], 0.0
    for v in lines:
        out.append((v, -2 * s, top, tpx, max(6 * s, tpx * EDGE_TITLE)))
        top += tpx * LINE
    top += gap
    for v in subs:
        out.append((v, 0.0, top, spx, spx * EDGE_SUB))
        top += spx * LINE
    return len(lines) * tpx * LINE + sub_h, out


def draw_song(p, x, cy, room, high, title, sub, px, sub_px, s, bold=1.0):
    """曲名と副題のひとかたまりを、高さの真ん中を cy にして描く。bold は縁の太さの倍率。"""
    from neotja.player.difficulty import draw_outlined
    h, lines = song_block(room, high, title, sub, px, sub_px, s)
    for v, dx, top, size, edge in lines:
        draw_outlined(p, v, song_font(size), x + dx, cy - h / 2 + top + size * RISE,
                      edge * bold)


#: 選んだ曲の名前の (幅, 高さ, 曲名の大きさ, 副題の大きさ)。選曲・難易度選択・曲名表示・
#: 開いた曲の画面で同じ。画面が替わっても、大きさと折る所が変わらないように。
HEAD = (690, 208, 112, 34)


def draw_head(p, x, cy, title, sub, s):
    draw_song(p, x, cy, HEAD[0] * s, HEAD[1] * s, title, sub, HEAD[2] * s, HEAD[3] * s, s)


class SongText:
    """draw_song と同じものを1枚の絵にする。縁取りは重い(1曲 14〜45ms)ので、
    work() で1文字ずつ、渡した時刻まで進められる。できたら pm に入る。"""

    def __init__(self, args, dpr):
        self.args, self.dpr, self.pm = args, dpr, None
        self._steps = self._draw()

    def work(self, until=None):
        """until(perf_counter)まで進める。None なら最後まで。できていれば True。"""
        while self.pm is None:
            next(self._steps, None)
            if until is not None and time.perf_counter() >= until:
                break
        return self.pm is not None

    def paint(self, p, x, cy):
        d = self.dpr
        p.drawPixmap(QPointF(round((x - self._pad) * d) / d,
                             round((cy - self._h / 2 - self._pad) * d) / d), self.pm)

    def _draw(self):
        room, s = self.args[0], self.args[-1]
        self._h, lines = song_block(*self.args)
        yield
        pad = self._pad = math.ceil(max([e for *_v, e in lines] or [0]) / 2 + 4 * s + 2)
        img = QImage(max(1, math.ceil((room + 2 * pad) * self.dpr)),
                     max(1, math.ceil((self._h + 2 * pad) * self.dpr)),
                     QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(self.dpr)
        img.fill(Qt.transparent)
        for v, dx, top, size, edge in lines:
            f, y = song_font(size), pad + top + size * RISE
            # 縁を全部描いてから中を塗る(隣の字の縁が上に乗らないように)。
            pen = QPen(QColor("#141414"), edge, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            for run in _glyphs(v, f, pad + dx, y):
                self._on(img, lambda p: p.strokePath(run, pen))
                yield
            path = QPainterPath()
            path.addText(QPointF(pad + dx, y), f, v)
            self._on(img, lambda p: p.fillPath(path, QColor("#ffffff")))
            yield
        self.pm = QPixmap.fromImage(img)

    @staticmethod
    def _on(img, draw):
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        draw(p)
        p.end()


def _glyphs(text, f, x, y):
    """1行を、1文字ずつの形に分ける(字詰めは1行で描いたときのまま)。"""
    lay = QTextLayout(text, f)
    lay.beginLayout()
    ln = lay.createLine()
    ln.setLineWidth(1e6)
    lay.endLayout()
    for run in lay.glyphRuns():
        raw = run.rawFont()
        for g, at in zip(run.glyphIndexes(), run.positions()):
            path = raw.pathForGlyph(g)
            path.translate(x + at.x(), y + at.y() - ln.ascent())
            yield path
