"""段位の演奏画面の絵。ゲーム画面(1280x720)へ、段位のぶんだけを描き足す。

置き場所と大きさは TNDE の段位に合わせる。絵は利用者の TNDE の System から
読み(同梱しない)、無いものは同じ役目の面と字で描く。段位の札は System に無いので、
段位のフォルダの Dan_Plate.png(TNDE と同じ決まり)か、自前の札を出す。
"""
import math
from dataclasses import dataclass, field

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPen,
                           QPixmap)

from neotja.game_screen import GENRE_PLATE, GENRE_POS
from neotja.player import look

#: ExamType.png の並び。
TYPES = ("Gauge", "Great", "Good", "Miss", "Score", "Roll", "HitCount", "MaxCombo")
FAIL, RED, GOLD = range(3)
#: 魂ゲージの左の端・上の端・満タンの幅・高さ(1280x720)。
GAUGE = (490.0, 166.0, 1772 / 1.5 - 490, 22.0)
#: 条件の板の上の端と間隔(2つまで / 3つ)。
ROW_Y, ROW_STEP, ROW_STEP3 = 387, 101, 106
#: 札の置き場所(影を除いた、黒い縁の外側)。AC の画面を測った値。
PLATE = QRectF(1038, 371, 158, 328)


@dataclass
class Row:
    """条件1つの今のようす。"""
    kind: str
    red: int
    less: bool = False
    per_song: bool = False
    value: int = 0
    grade: int = FAIL
    #: もう数が変わらない(曲または段位のぶんを叩き終えた)。
    done: bool = False
    #: 前の曲の (値, 合格の条件, 判定)。曲ごとの条件だけ。
    past: list = field(default_factory=list)

    def shown(self):
        """(出す数, 棒の割合, 色)。「未満」は失敗までの残りを出す。"""
        if self.less:
            left = max(0, self.red - self.value)
            return (left, left / self.red if self.red else 0.0,
                    self.grade if self.done else min(self.grade, RED))
        return self.value, min(1.0, self.value / self.red) if self.red else 1.0, self.grade


def _pic(p, pm, x, y, w, h, sx=0, sy=0, sw=None, sh=None):
    if w > 0 and h > 0:
        p.drawPixmap(QRectF(x, y, w, h), pm,
                     QRectF(sx, sy, pm.width() if sw is None else sw, pm.height() if sh is None else sh))


def _box(p, x, y, w, h, color, radius=6, edge=None):
    p.setPen(QPen(QColor(edge), 1.5) if edge else Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(x, y, w, h), radius, radius)


_INK, _INK_MAX = {}, 96


def _ink(p, key, rect, paint):
    """paint(QPainter) の絵を、画面の実寸で1回だけ焼いて rect に貼る。

    演奏画面は GL で描くので、字や丸い角をそのまま描くと縁がギザギザになる。"""
    k = max(0.5, min(4.0, abs(p.deviceTransform().m11())))
    key = key + (round(k, 3), round(rect.width(), 1), round(rect.height(), 1))
    im = _INK.get(key)
    if im is None:
        im = QImage(math.ceil(rect.width() * k), math.ceil(rect.height() * k),
                    QImage.Format_ARGB32_Premultiplied)
        im.fill(Qt.transparent)
        q = QPainter(im)
        q.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                         | QPainter.SmoothPixmapTransform)
        q.scale(k, k)
        q.translate(-rect.topLeft())
        paint(q)
        q.end()
        while len(_INK) >= _INK_MAX:
            _INK.pop(next(iter(_INK)))
        _INK[key] = im
    # 画素の境目に合わせて置く(半端な位置だと、にじむ)。
    x, y = round(rect.x() * k) / k, round(rect.y() * k) / k
    p.drawImage(QRectF(x, y, im.width() / k, im.height() / k), im)


def _text(p, x, cy, text, px, edge=0.0, color="#ffffff", align=0):
    from neotja.player.difficulty import title_font
    from neotja.player.results import _kantei
    w, pad = QFontMetricsF(title_font(px)).horizontalAdvance(text), px * .25 + edge
    _ink(p, ("text", text, px, edge, str(color)),
         QRectF(x - w * align - pad, cy - px - edge, w + 2 * pad, 2 * (px + edge)),
         lambda q: _kantei(q, x, cy, text, px, edge, color, align))


def _round(p, cx, cy, text, px=17, edge=4.0):
    """丸い字を1つ、白に黒い縁で(帯の絵の字に揃える)。"""
    from neotja.player.difficulty import draw_outlined, ui_family
    f = QFont(ui_family())
    f.setPixelSize(px)
    f.setBold(True)
    fm = QFontMetricsF(f)
    base, w = cy - fm.tightBoundingRect("0").center().y(), fm.horizontalAdvance(text)
    _ink(p, ("round", text, px, edge), QRectF(cx - w / 2 - 6, cy - px, w + 12, 2 * px),
         lambda q: draw_outlined(q, text, f, cx - w / 2, base, edge,
                                 fill="#ffffff", outline="#000000"))


def _solid(im):
    """絵の中で、透けていない所の矩形。"""
    import numpy as np
    im = im.convertToFormat(QImage.Format_ARGB32)
    a = np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())
    ys, xs = np.nonzero(a[:, 3:im.width() * 4:4] > 200)
    if not len(ys):
        return QRectF(im.rect())
    return QRectF(xs.min(), ys.min(), xs.max() - xs.min() + 1, ys.max() - ys.min() + 1)


class DanBoard:
    """art は名前 → QPixmap(System の絵)。無い名前は自前で描く。"""

    def __init__(self, art):
        self.art = art
        self.rainbow = art.get("rainbow") or []
        self._title, self._plate_pm, self._plate_box = "", None, None

    def set_dan(self, dan, plate=None):
        """出す段位。札の絵(plate、無ければ段位のフォルダのもの)はここで1回だけ読む。"""
        plate = dan.plate if plate is None else plate
        self._title, self._plate_pm = dan.title, None
        im = QImage(plate) if plate else QImage()
        if not im.isNull():
            # 大きさも余白も作った人しだいなので、影を除いた板の所を測って置く。
            self._plate_pm, self._plate_box = QPixmap.fromImage(im), _solid(im)

    # --- 上 -----------------------------------------------------------
    def paint_top(self, p, now):
        """上の背景。6段を、段ごとの速さで左へ流す。"""
        pm = self.art.get("Up")
        if pm is None:
            p.fillRect(QRectF(0, 0, 1280, 189), QColor("#1d2f5c"))
            return
        p.fillRect(QRectF(0, 182, 1280, 8), QColor(0, 0, 0))
        for i, ms in enumerate((0, 16.2, 17.1, 18.0, 19.5, 24.0)):
            dx = round(now * 1000 / ms) % 1280 if ms else 0
            _pic(p, pm, -dx, 0, 1280, 184, 0, 184 * i, 1280, 184)
            if dx:
                _pic(p, pm, 1280 - dx, 0, 1280, 184, 0, 184 * i, 1280, 184)

    def paint_gauge(self, p, percent, red, now):
        """魂ゲージ。合格の線(red%)を境に、赤と黄を切り替える。"""
        x, y, w, h = GAUGE
        cut, full = w * red / 100, w * int(percent // 2) / 50
        _box(p, x - 9, y - 7, w + 18, 34, "#060406", 7)
        p.fillRect(QRectF(x - 9, y + 4, w + 18, 23), QColor("#060406"))
        for a, b, name, empty, lit in ((0, cut, "1P_Dan", "#600904", "#fa3913"),
                                       (cut, w, "1P_Dan_Clear", "#675014", "#ffec21")):
            for suffix, end, color in (("_Base", b, empty), ("", min(b, full), lit)):
                if end <= a:
                    continue
                pm = self.art.get(name + suffix)
                if pm is None:
                    p.fillRect(QRectF(x + a, y, end - a, h), QColor(color))
                else:
                    _pic(p, pm, x + a, y, end - a, h, a, h, end - a, h)
        if percent >= 100:
            self._fill(p, x, y, w, h, 1.0, GOLD, now)
            for i in range(49):
                p.fillRect(QRectF(x + 11 + 14 * i, y, 4, h), QColor(44, 14, 11, 104))
        mark, base = x + cut, self.art.get("Gauge_Base")
        if base is not None:
            _pic(p, base, mark - 375, 116, 391, 78)
            self._small(p, red, mark - 97, 123, 19, 28, 14)
        else:
            _box(p, mark - 375, 120, 382, 36, "#fff5d5", 10, "#2b2230")
            _text(p, mark - 360, 138, "魂ゲージ", 22, 0, "#2b2230")
            _text(p, mark - 8, 138, "%d%%以上" % red, 22, 0, "#2b2230", 1)
            p.fillRect(QRectF(mark - 3, y - 3, 6, h + 6), QColor("#ffffff"))

    def paint_badge(self, p, part, total):
        """右上の曲名の下の「n曲目」。"""
        pm = self.art.get("Songs")
        x, y, w, h = GENRE_PLATE            # ジャンルの帯とぴったり重ねる
        if pm is not None:
            p.drawPixmap(GENRE_POS[0], GENRE_POS[1], pm)
            _round(p, x + 42, y + h / 2, str(part + 1))
            _round(p, x + 148, y + h / 2, str(total))
        else:
            _box(p, x, y, w, h, "#c4daf2", h / 2)
            _round(p, x + w / 2, y + h / 2, "%d曲目  %d曲" % (part + 1, total))

    # --- 下 -----------------------------------------------------------
    def paint(self, p, rows, part, now, old=None):
        """old は (見分ける鍵, 前の曲の rows, 前の曲の番目, 進み 0〜1)。曲が替わったとき、
        曲ごとの条件は、前の曲の板が丸ごと消えてから、次の曲の板が丸ごと出る。"""
        p.save()
        p.setClipRect(QRectF(0, 360, 1280, 360), Qt.IntersectClip)
        bg = self.art.get("Background")
        if bg is not None:
            _pic(p, bg, 0, 360, 1280, 360, 0, 360, 1280, 360)
        else:
            p.fillRect(QRectF(0, 360, 1280, 360), QColor("#efe0cf"))
        step = ROW_STEP3 if len(rows) >= 3 else ROW_STEP
        for i, row in enumerate(rows[:3]):
            y = ROW_Y + step * i
            if old is None or not row.per_song:
                self._row(p, y, row, part, now, len(rows) >= 3)
                continue
            key, was, at, u = old
            r, k = (was[i], at) if u < .5 else (row, part)
            a = abs(2 * u - 1)
            p.setOpacity(a * a * (3 - 2 * a))
            _ink(p, ("swap", key, i, k), QRectF(78, (y - 2) // 2 * 2, 1018, 100),
                 lambda q: self._row(q, y, r, k, now, len(rows) >= 3))
            p.setOpacity(1.0)
        self._plate(p)
        p.restore()

    def _plate(self, p):
        pm = self._plate_pm
        if pm is not None:
            r, b = PLATE, self._plate_box
            k = min(r.width() / b.width(), r.height() / b.height())
            _pic(p, pm, r.center().x() - b.center().x() * k, r.center().y() - b.center().y() * k,
                 pm.width() * k, pm.height() * k)
            return
        _ink(p, ("plate", self._title), PLATE, self._default_plate)

    def _default_plate(self, p):
        """自前の札。無地に金の縁。まわりの金の線と色を合わせる。"""
        from neotja.player.dan_view import FLAT, _vertical, short, tab_kind
        r, color = PLATE.adjusted(6, 0, -6, 0), QColor(FLAT[tab_kind(self._title)])
        gold = QLinearGradient(r.topLeft(), r.bottomRight())
        for at, c in ((0, "#fff6a8"), (.35, "#d9b91c"), (.6, "#fff3a0"), (1, "#b8920f")):
            gold.setColorAt(at, QColor(c))
        fill = QLinearGradient(0, r.y(), 0, r.bottom())
        for at, c in ((0, color.lighter(122)), (.5, color), (1, color.darker(135))):
            fill.setColorAt(at, c)
        p.setPen(Qt.NoPen)
        for inset, brush, radius in ((0, QColor("#0c0c0d"), 13), (4, gold, 10),
                                     (10, QColor("#0c0c0d"), 6), (12, fill, 4.5)):
            p.setBrush(brush)
            p.drawRoundedRect(r.adjusted(inset, inset, -inset, -inset), radius, radius)
        _vertical(p, r.adjusted(0, 33, 0, -73), short(self._title), 77, 11)

    def _row(self, p, y, row, part, now, tight):
        """条件1つ。tight は条件が3つのときの置き方(棒が左へ寄り、数が小さい)。"""
        art = self.art
        if "Base" in art:
            _pic(p, art["Base"], 85, y, 1006, 92, 0, 92 * int(row.per_song), 1006, 92)
        else:
            _box(p, 85, y, 1006, 92, "#ebeaeb", 11)
        if "ExamType" in art:
            _pic(p, art["ExamType"], 81 if tight else 82, y - 2, 247, 28, 0, 28 * TYPES.index(row.kind), 247, 28)
        else:
            from neotja.player.dan import KINDS
            _box(p, 82, y - 2, 247, 28, "#f9d399", 13, "#906147")
            _text(p, 205, y + 12, KINDS[row.kind], 20, 0, "#2b2230", .5)
        if row.per_song:
            if "ExamCymbol" in art:
                _pic(p, art["ExamCymbol"], 92, y + (34 if tight else 38), 197, 41, 0, 41 * min(part, 2), 197, 41)
            else:
                from neotja.player.dan_view import _order
                _order(p, 112, y + 58, part, 20)
        if tight:
            self._small(p, row.red, 266, y + 44, 19, 28, 14)
        else:
            self._small(p, row.red, 252, y + 44)
        rx = 267 if tight else 253
        if "ExamRange" in art:
            _pic(p, art["ExamRange"], rx, y + 44, 54, 30, 0, 30 * int(row.less), 54, 30)
        else:
            _text(p, rx + 3, y + 59, "未満" if row.less else "以上", 22, 4)
        w = 428 if row.per_song else 645
        gx, gy = 344, y + 20
        if "Base" not in art:
            _box(p, gx - 2, gy, w + 9, 61, QColor(0, 0, 0, 66))
        if tight:
            # 右端は Base に描いてある枠のまま、左だけ 4px 伸ばす。
            gx, w = 340, w + 4
        if tight or "Base" not in art:
            _box(p, gx - 4, gy - 4, w + 7.5, 61, "#050405")
            p.fillRect(QRectF(gx, gy, w, 54), QColor("#444444"))
        value, ratio, grade = row.shown()
        if grade == FAIL and (row.less or row.done):
            self._failed(p, 340, y + 16, w + 8, 63, row.per_song)
        else:
            self._fill(p, gx, gy, w, 54, ratio, grade, now, reach=True)
            if tight and not value and not row.less:
                p.setOpacity(.5)
            self._count(p, value, gx + 5, gy - 9, w - 10, "Number", 48, 58, 37.5, grade == GOLD)
            p.setOpacity(1.0)
        for i, (v, red, g) in enumerate(row.past[:2]):
            self._past(p, y, i, Row(row.kind, red, row.less, True, v, g, True), tight)

    def _past(self, p, y, i, row, tight):
        """前の曲の結果(右の小さい棒)。虹は流さない。"""
        ty, art = y + 18 + 33 * i, self.art
        # 枠の左端を画素の境目に置き、中は枠の内側の画素から塗る(途中の位置から
        # 塗ると、左の枠が欠ける)。
        k = max(0.5, abs(p.deviceTransform().m11()))
        left = round((828.5 if tight else 831) * k) / k
        gx = left + math.ceil(2 * k) / k
        wide = math.floor(157 * k) / k - (gx - left)
        high = 25 if tight else 23
        if "Small_ExamCymbol" in art:
            _pic(p, art["Small_ExamCymbol"], 800, ty - 3, 30, 28, 0, 28 * i, 30, 28)
        else:
            from neotja.player.dan_view import _order
            _order(p, 815, ty + 11, i, 13)
        if "SmallBase" in art:
            _pic(p, art["SmallBase"], left, ty, 159, high)
        else:
            _box(p, left, ty, 159, high, "#342c32", 3)
        value, ratio, grade = row.shown()
        if grade == FAIL:
            p.fillRect(QRectF(gx, ty + 2, wide, high - 4), QColor("#544f53"))
            _text(p, gx + 77, ty + high / 2, "達成失敗", 15, 3, "#e02a1f", .5)
            return
        top = ty + (high - 19) // 2
        self._fill(p, gx, top, wide, 19, ratio, grade, 0.0)
        self._count(p, value, gx - 1.5, top - 7.5, 156, "MiniNumber", 23, 28, 13.5, grade == GOLD)

    # --- 部品 ---------------------------------------------------------
    def _fill(self, p, x, y, w, h, ratio, grade, now, reach=False):
        w *= max(0.0, min(1.0, ratio))
        if w <= 0:
            return
        if grade == GOLD and self.rainbow:
            pm = self.rainbow[int(now * 1000 / 32.5) % len(self.rainbow)]
        else:
            pm = self.art.get("Gauge_Clear" if grade else
                              "Gauge_Reach" if reach and ratio >= .5 else "Gauge_Normal")
        if pm is not None:
            _pic(p, pm, x, y, w, h, 0, 0, pm.width() * ratio, pm.height())
        else:
            p.fillRect(QRectF(x, y, w, h), QColor(("#f8cb2c", "#fca1b5", "#8fd7ff")[grade]))

    def _failed(self, p, x, y, w, h, per_song):
        pm = self.art.get("Failed")
        if pm is not None:
            _pic(p, pm, x, y, w, h, 0, 63 * int(per_song), w, 63)
        else:
            p.fillRect(QRectF(x + 4, y + 4, w - 8, h - 9), QColor("#534e53"))
            _text(p, x + w / 2, y + h / 2, "達成失敗", 30, 6, "#e02a1f", .5)

    def _count(self, p, value, x, y, room, name, w, h, pitch, gold):
        """棒の上の数。桁が多いときだけ横に詰める。"""
        text, pm = str(value), self.art.get(name)
        if pm is None:
            _text(p, x + 4, y + h / 2, text, h * .8, h * .14, "#ffd84a" if gold else "#ffffff")
            return
        cw, ch = pm.width() / 10, pm.height() / 2
        k = min(1.0, room / (w + pitch * (len(text) - 1)))
        for i, c in enumerate(text):
            _pic(p, pm, x + pitch * i * k, y, w * k, h, int(c) * cw, ch if gold else 0, cw, ch)

    def _small(self, p, value, right, y, w=24, h=29, step=19):
        """合格の条件の数(右ぞろえ)。"""
        text, pm = str(value), self.art.get("Small_Number")
        if pm is None:
            f = look.song_font(26)
            px = 26 * min(1.0, 120 / max(1.0, QFontMetricsF(f).horizontalAdvance(text)))
            _text(p, right, y + 15, text, px, 5, "#ffffff", 1)
            return
        k = min(1.0, 120 / (w + step * (len(text) - 1)))
        for i, c in enumerate(reversed(text)):
            _pic(p, pm, right - (w + step * i) * k, y + h * (1 - k) / 2, w * k, h * k,
                 24 * int(c), 0, 24, 29)
