"""Player の難易度選択(v15-design/PLAYER_IMPLEMENTATION_PLAN.md「難易度選択」、
確定画像は v15-design/player-approved/difficulty-*.png と settings-final.png)。

上は背景を広く見せて、ジャケット・曲名・副題。下の帯に かんたん/ふつう/
むずかしい/おに の4枚と、右に「プレイ」「録画」。上の隅に「戻る」「設定」。

- 譜面に無いコースは暗く、レベルは「—」、選べない。
- おに と 裏 は同じ1枚を分け合う。名前はどちらも「おに」で、マークの色
  (表=桃・裏=紫)で見分ける。裏があるときだけ、カードの右上の角から
  はみ出す丸い「⇔」で切り替える。切り替えるとマーク・★・プレイ/録画の
  対象が一緒に変わる。マークの位置と大きさは動かさない。
- 裏しか無い譜面は、最初から裏を選んでおく。
- 設定は右から半透明で重ねる(後ろの並びは縮めない)。

マークは System 素材(Select_Cards.png = TNDE の Difficulty_Bar)の絵の上側を
切り出して使う。素材が無ければ色の丸で代わりに描く。曲名・副題・難易度名は
FOT-大江戸勘亭流 Std E(System の Kanteiryu.otf)。★・ボタンは細い通常の書体。

いまは音を出さない(DEMOSTART の試聴は次の段)。プレイ/録画は合図を出すだけ。
"""

import os

from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation,
                            QRect, QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontDatabase, QFontMetricsF,
                           QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from neotja import settings as settings_mod
from neotja.player import song_lists
from neotja.player.pad_nav import DECIDE, MOVE, PadNav, is_pad_key
from neotja.theme import COLORS

#: 4枚の並び。最後の1枚は おに と 裏 で分け合う。
SLOTS = ("Easy", "Normal", "Hard", "Oni")
#: カードに出す名前(裏も「おに」)。
SLOT_NAMES = {"Easy": "かんたん", "Normal": "ふつう", "Hard": "むずかしい",
              "Oni": "おに", "Edit": "おに"}
#: 素材がないときのマークの色。
FALLBACK_MARK = {"Easy": "#ff5a3c", "Normal": "#8cc63f", "Hard": "#2fa7c9",
                 "Oni": "#e6248c", "Edit": "#7a3ce6"}

#: Select_Cards.png(Difficulty_Bar)の中のカード(実測)。select_screen.py と同じ数字。
_CARD_X0, _CARD_PITCH = 176, 143.25
_CARD_INDEX = {"Easy": 0, "Normal": 1, "Hard": 2, "Oni": 3, "Edit": 4}
#: カードの中の絵の部分(縁の内側から、名前の上まで)。
_MARK_CROP = (8, 10, 115, 125)

#: 曲名などの書体の候補。読み込んだファミリー名で照合する(ファイル名だけで
#: 決めつけない)。無ければ代わりの太めの書体。
KANTEI_FAMILIES = ("FOT-大江戸勘亭流 Std E", "FOT-OedKtr Std E")
KANTEI_FALLBACK = ("Yu Gothic UI", "Meiryo")
#: ★・ボタン用の細い書体。
UI_FAMILIES = ("Yu Gothic UI", "Segoe UI", "Meiryo")

#: 背景が無いとき・切ったときの地色(濃紺)。
NAVY = QColor(28, 28, 29)
#: 選んでいるカードの縁の色。
SELECT_COLOR = QColor("#7fe3ff")
#: 小さな字の色(選曲の表と同じ)。
SMALL_TEXT = QColor("#a1a1a1")
#: 細い区切り線。
HAIRLINE = QColor(255, 255, 255, 26)

#: 設計の基準の大きさ。窓がこれより小さければ全体を縮める。
BASE_W, BASE_H = 1600, 900

_font_cache = {}


def _available(fams):
    have = set(QFontDatabase.families())
    for f in fams:
        if f in have:
            return f
    return None


def kantei_family():
    """勘亭流のファミリー名。System の Kanteiryu.otf を読み込んでから照合する。"""
    if "kantei" in _font_cache:
        return _font_cache["kantei"]
    fam = _available(KANTEI_FAMILIES)
    if fam is None:
        try:
            f = os.path.join(str(settings_mod.skin_dir()), "Kanteiryu.otf")
            if os.path.exists(f):
                QFontDatabase.addApplicationFont(f)
        except Exception:  # noqa: BLE001
            pass
        fam = _available(KANTEI_FAMILIES)
    _font_cache["kantei"] = fam
    return fam


#: Player の字(勘亭流でないもの)。TNDE の素材の FOT-Seurat Pro B(太字だけ)。
#: Fontworks の市販の書体なので**同梱しない**。利用者の System
#: (TNDE-R/Graphics/FOT-Seurat_Pro_B.otf)から起動中に読むだけ。
SEURAT_FAMILY = "FOT-Seurat Pro"
SEURAT_FILE = "FOT-Seurat_Pro_B.otf"


def _seurat_file():
    """FOT-Seurat_Pro_B.otf の場所。無ければ ""。素材キャッシュ → System の順。"""
    try:
        f = os.path.join(str(settings_mod.skin_dir()), SEURAT_FILE)
        if os.path.exists(f):
            return f
    except Exception:  # noqa: BLE001
        pass
    try:
        from neotja import skin_cache
        sysdir, _s, _u = skin_cache.find_system_dir(settings_mod.load_settings())
        if sysdir:
            f = os.path.join(str(sysdir), "TNDE-R", "Graphics", SEURAT_FILE)
            if os.path.exists(f):
                return f
    except Exception:  # noqa: BLE001
        pass
    return ""


#: 試験で差し替える(書体が無い環境を作る / 決まった場所から読む)。
seurat_file = _seurat_file


def ui_family():
    """Player の字のファミリー名。Seurat が読めればそれ、無ければ Yu Gothic UI。"""
    if "ui" not in _font_cache:
        fam = _available((SEURAT_FAMILY,))
        if fam is None:
            path = ""
            try:
                path = seurat_file() or ""
            except Exception:  # noqa: BLE001
                path = ""
            if path:
                try:
                    QFontDatabase.addApplicationFont(path)
                except Exception:  # noqa: BLE001
                    pass
                fam = _available((SEURAT_FAMILY,))
        _font_cache["ui"] = fam or _available(UI_FAMILIES) or ""
    return _font_cache["ui"]


def ui_css_family():
    """QSS の font-family に書く名前(空にしない)。"""
    return ui_family() or "Yu Gothic UI"


def title_font(px):
    fam = kantei_family()
    f = QFont(fam or (_available(KANTEI_FALLBACK) or ""))
    f.setPixelSize(max(6, int(px)))
    if not fam:
        f.setBold(True)
    return f


def thin_font(px, weight=QFont.DemiBold):
    f = QFont(ui_family())
    f.setPixelSize(max(6, int(px)))
    f.setWeight(weight)
    return f


def outlined_path(text, font, x, baseline):
    path = QPainterPath()
    path.addText(QPointF(x, baseline), font, text)
    return path


def draw_outlined(p, text, font, x, baseline, outline_px, fill="#ffffff",
                  outline="#141414"):
    """白抜き + 黒縁の文字(縁を先に太く描いてから中を塗る)。"""
    path = outlined_path(text, font, x, baseline)
    pen = QPen(QColor(outline), outline_px, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.strokePath(path, pen)
    p.fillPath(path, QColor(fill))


_marks = {}


#: Select_Marks.png(TNDE の Difficulty_Mark.png)の並び。上の段に5つ。
_MARK_SHEET_COLS = 5
#: 1コマの中で使う正方形(1コマ 458px のとき)。5つのマークの不透明な範囲を
#: すべて含む大きさで、どのコースでも同じ所を切るので、おに と 裏 の
#: 位置と大きさがずれない。
_MARK_SQUARE = (48, 50, 362)


def course_mark(key):
    """コースのマーク(背景なしの絵)。正方形。無ければ None。

    System の 3_SongSelect/Difficulty_Select/Difficulty_Mark.png
    (キャッシュの Select_Marks.png)から切り出す。それが無い古いキャッシュでは
    カードの絵(Select_Cards.png)の上側を切ったもの(背景つき)に落ちる。"""
    if key in _marks:
        return _marks[key]
    pm = None
    try:
        sheet = os.path.join(str(settings_mod.skin_dir()), "Select_Marks.png")
        if os.path.exists(sheet):
            full = QPixmap(sheet)
            if not full.isNull():
                cw = full.width() / float(_MARK_SHEET_COLS)
                k = cw / 458.0
                x0, y0, side = _MARK_SQUARE
                pm = full.copy(int(round(_CARD_INDEX[key] * cw + x0 * k)),
                               int(round(y0 * k)), int(round(side * k)),
                               int(round(side * k)))
                pm = None if pm.isNull() else pm
    except Exception:  # noqa: BLE001
        pm = None
    if pm is not None:
        _marks[key] = pm
        return pm
    try:
        src = os.path.join(str(settings_mod.skin_dir()), "Select_Cards.png")
        if os.path.exists(src):
            full = QPixmap(src)
            if not full.isNull():
                x = int(round(_CARD_X0 + _CARD_PITCH * _CARD_INDEX[key]))
                cx, cy, cw, ch = _MARK_CROP
                pm = full.copy(x + cx, cy, cw, ch)
    except Exception:  # noqa: BLE001
        pm = None
    _marks[key] = pm
    return pm


# ----------------------------------------------------------------------
# 部品
# ----------------------------------------------------------------------
class CourseCard(QWidget):
    """難易度の1枚。"""

    clicked = Signal(str)   # 何番目の枠か(SLOTS の名前)
    #: ★レベルの字の大きさ(倍率 1 のとき)。小さく並べる所(曲名表示の右の板)は大きめに。
    LEVEL_PX = 20

    def __init__(self, slot, parent=None):
        super().__init__(parent)
        self.slot = slot
        self.key = slot          # いま見せているコース(おにの枠は Oni / Edit)
        self.level = None
        self.available = False
        self.selected = False
        self._hover = False
        self.scale = 1.0
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_Hover, True)

    def set_state(self, key, available, level, selected):
        self.key, self.available, self.level, self.selected = key, available, level, selected
        self.setCursor(Qt.PointingHandCursor if available else Qt.ArrowCursor)
        self.update()

    def level_text(self):
        return "★%d" % self.level if (self.available and self.level is not None) else "—"

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def click(self):
        if self.available:
            self.clicked.emit(self.slot)

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        self.update()

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        self.update()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.available:
            self.click()
            ev.accept()
            return
        super().mousePressEvent(ev)

    def paintEvent(self, ev):
        s = self.scale
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        # 外側の余白(⇔ の丸がはみ出す場所)。
        pad = 8 * s
        r = QRectF(self.rect()).adjusted(pad, pad, -pad, -pad)
        rad = RADIUS * s
        if not self.available:
            p.setOpacity(0.38)
        paint_glass(p, r, rad, s, lit=self._hover and self.available,
                    selected=self.selected, base_alpha=190)

        # マーク(位置と大きさは表/裏で同じ)
        mw, mh = 112 * s, 112 * s
        mr = QRectF(r.center().x() - mw / 2, r.top() + 10 * s, mw, mh)
        pm = course_mark(self.key)
        if pm is not None and pm.width() == pm.height():
            # 背景なしのマーク(正方形)。そのまま置く。
            p.drawPixmap(mr, pm, QRectF(pm.rect()))
        elif pm is not None:
            # 古いキャッシュ: カードの絵を切ったもの(背景つき)を角丸で。
            clip = QPainterPath()
            clip.addRoundedRect(mr, 12 * s, 12 * s)
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(mr, pm, QRectF(pm.rect()))
            p.restore()
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(FALLBACK_MARK.get(self.key, "#888")))
            d = min(mw, mh) * 0.8
            p.drawEllipse(mr.center(), d / 2, d / 2)

        # 名前(勘亭流・白抜き)
        f = title_font(30 * s)
        name = getattr(self, "name_override", None) or SLOT_NAMES.get(self.key, self.key)
        fm = QFontMetricsF(f)
        x = r.center().x() - fm.horizontalAdvance(name) / 2
        base = mr.bottom() + 36 * s
        draw_outlined(p, name, f, x, base, 5 * s)

        # ★レベル(細い書体・名前より小さく)
        lf = thin_font(self.LEVEL_PX * s, QFont.DemiBold)
        p.setFont(lf)
        p.setPen(QColor(241, 241, 241))
        p.drawText(QRectF(r.left(), base + 5 * s, r.width(), max(28, self.LEVEL_PX * 1.4) * s),
                   Qt.AlignHCenter | Qt.AlignTop, self.level_text())
        if self.hasFocus():     # 太鼓のキーでここへ来ている(選んだ印は水色の縁)
            p.setPen(QPen(QColor(255, 255, 255), 3.5 * s))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(-3 * s, -3 * s, 3 * s, 3 * s), rad, rad)
        p.end()


# ----------------------------------------------------------------------
# ガラスの描き方(この画面のボタン・カード・切り替えを1つの見た目にそろえる)
# ----------------------------------------------------------------------
#: カード・プレイ/録画の角の丸み(倍率 1 のとき)。
RADIUS = 4
#: ボタン(戻る・設定・プレイ・録画)の角。見本どおり、ほぼ四角。
BTN_RADIUS = 3
#: 戻る・設定の縁(薄いシアン)。
TOP_EDGE = QColor(255, 255, 255, 86)
#: 光のために部品の外側へ取っておく余白(倍率 1 のとき)。
GLOW = 10


def _accent():
    return QColor(COLORS["accent"])


def paint_glass(p, r, rad, s, *, lit=False, down=False, focus=False,
                primary=False, selected=False, shadow=False, base_alpha=160,
                edge=None):
    """平らな半透明の板を1枚描く(利用者の見本 2026-11-16 に合わせる)。

    暗い半透明の塗りと細い縁だけ。つや・グラデーション・重い影は使わない。
    乗せたとき: 縁が少し明るく、塗りがわずかに持ち上がる。
    フォーカス: シアンの縁。押しているあいだ: 塗りが少し暗くなる。
    主ボタン(primary): うっすらシアンの塗りと細いシアンの縁。
    フォーカス・選んだカード(selected): 2px のシアンの縁(光は付けない)。
    主ボタンの塗りとフォーカスの縁は別の手段なので、両方が重なっても見分けられる。"""
    r = QRectF(r)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    fill = QColor(29, 29, 29, base_alpha)
    if down:
        fill = QColor(23, 23, 23, min(255, base_alpha + 30))
    elif lit or selected:
        fill = QColor(42, 42, 42, min(255, base_alpha + 15))
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    p.drawRoundedRect(r, rad, rad)
    if primary and not down:
        tint = QColor(SELECT_COLOR)
        tint.setAlpha(58 if lit else 40)
        p.setBrush(tint)
        p.drawRoundedRect(r, rad, rad)
    if focus or selected:
        col, width = QColor(SELECT_COLOR), 2.0 * s
    elif primary:
        col = QColor(SELECT_COLOR)
        col.setAlpha(200 if lit else 150)
        width = 1.2 * s
    else:
        col = QColor(edge) if edge is not None else QColor(255, 255, 255, 120)
        if lit:
            col.setAlpha(min(255, col.alpha() + 80))
        width = 1.2 * s
    p.setPen(QPen(col, width))
    p.setBrush(Qt.NoBrush)
    half = width / 2
    p.drawRoundedRect(r.adjusted(half, half, -half, -half), rad, rad)
    p.restore()
    return r


class _GlassButton(QAbstractButton):
    """ガラスのボタンの共通部分(乗せた状態・押せるカーソル)。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scale = 1.0
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def lit(self):
        return self.isEnabled() and self._hover

    def inner(self):
        g = GLOW * self.scale
        return QRectF(self.rect()).adjusted(g, g, -g, -g)


class GlassPill(_GlassButton):
    """上の隅の「戻る」「設定」。丸い端の板に、線で描いた記号と細い字。"""

    def __init__(self, text, icon, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.icon_kind = icon

    def _font(self):
        f = thin_font(22 * self.scale, QFont.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 3 * self.scale)
        return f

    def sizeHint(self):
        s = self.scale
        tw = QFontMetricsF(self._font()).horizontalAdvance(self.text())
        w = 22 * s + 20 * s + 12 * s + tw + 26 * s
        return QSize(int(w + 2 * GLOW * s), int(52 * s + 2 * GLOW * s))

    def paintEvent(self, ev):
        s = self.scale
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = paint_glass(p, self.inner(), BTN_RADIUS * s, s,
                        lit=self.lit(), down=self.isDown(), focus=self.hasFocus(),
                        base_alpha=150, edge=TOP_EDGE)
        cx = r.left() + 22 * s + 10 * s
        cy = r.center().y()
        pen = QPen(QColor(255, 255, 255), 2.2 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if self.icon_kind == "back":
            h = 8 * s
            p.drawPolyline(QPolygonF([QPointF(cx + h * 0.5, cy - h), QPointF(cx - h * 0.5, cy),
                                      QPointF(cx + h * 0.5, cy + h)]))
        else:
            _draw_gear(p, QPointF(cx, cy), 10 * s, s)
        p.setFont(self._font())
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(cx + 10 * s + 12 * s, r.top(), r.width(), r.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, self.text())
        p.end()


def _draw_gear(p, c, rad, s):
    """歯車(線)。8枚の歯と中の穴。"""
    import math
    path = QPainterPath()
    teeth = 8
    for i in range(teeth * 2):
        a0 = math.pi * 2 * i / (teeth * 2)
        a1 = math.pi * 2 * (i + 1) / (teeth * 2)
        rr = rad if i % 2 == 0 else rad * 0.76
        pts = (QPointF(c.x() + rr * math.cos(a0), c.y() + rr * math.sin(a0)),
               QPointF(c.x() + rr * math.cos(a1), c.y() + rr * math.sin(a1)))
        if i == 0:
            path.moveTo(pts[0])
        else:
            path.lineTo(pts[0])
        path.lineTo(pts[1])
    path.closeSubpath()
    p.drawPath(path)
    p.drawEllipse(c, rad * 0.32, rad * 0.32)


class GlassCircle(_GlassButton):
    """丸いガラスのボタン。「⇔」(swap)と「×」(close)。記号は線で描く。"""

    def __init__(self, icon, parent=None):
        super().__init__(parent)
        self.icon_kind = icon

    def paintEvent(self, ev):
        s = self.scale
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ir = self.inner()
        d = min(ir.width(), ir.height())
        ir = QRectF(ir.center().x() - d / 2, ir.center().y() - d / 2, d, d)
        r = paint_glass(p, ir, d / 2, s, lit=self.lit(), down=self.isDown(),
                        focus=self.hasFocus(), base_alpha=225 if self.icon_kind == "swap" else 110,
                        edge=QColor(255, 255, 255, 200) if self.icon_kind == "swap" else TOP_EDGE)
        c = r.center()
        pen = QPen(QColor(255, 255, 255), 2.3 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        if self.icon_kind == "close":
            k = d * 0.17
            p.drawLine(QPointF(c.x() - k, c.y() - k), QPointF(c.x() + k, c.y() + k))
            p.drawLine(QPointF(c.x() - k, c.y() + k), QPointF(c.x() + k, c.y() - k))
        else:
            w = d * 0.28
            h = d * 0.075
            p.drawLine(QPointF(c.x() - w + h, c.y() - h), QPointF(c.x() + w - h, c.y() - h))
            p.drawLine(QPointF(c.x() - w + h, c.y() + h), QPointF(c.x() + w - h, c.y() + h))
            for sgn in (-1, 1):
                tip = QPointF(c.x() + sgn * w, c.y())
                p.drawLine(tip, QPointF(c.x() + sgn * (w - h * 2.6), c.y() - h * 2.6))
                p.drawLine(tip, QPointF(c.x() + sgn * (w - h * 2.6), c.y() + h * 2.6))
        p.end()


class SwapButton(GlassCircle):
    """おに/裏 を切り替える丸い「⇔」。"""

    def __init__(self, parent=None):
        super().__init__("swap", parent)
        self.setToolTip("おに / 裏")
        self.setFocusPolicy(Qt.NoFocus)


class ActionButton(_GlassButton):
    """「▶ プレイ」(主・アクセント色)と「● 録画」(従・ガラスに小さな赤い点)。
    ウィジェットは光のぶん GLOW だけ外側に余白を持つ。"""

    GLOW = GLOW

    def __init__(self, text, icon, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.icon_kind = icon
        self.primary = icon == "play"

    def lit(self):
        return self.isEnabled() and (self._hover or self.hasFocus())

    def paintEvent(self, ev):
        s = self.scale
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        r = paint_glass(p, self.inner(), BTN_RADIUS * s, s, lit=self._hover and self.isEnabled(),
                        down=self.isDown(), focus=self.hasFocus(),
                        primary=self.primary, base_alpha=175,
                        edge=QColor(227, 227, 227, 150))
        px = (28 if self.primary else 25) * s
        f = thin_font(px, QFont.Bold if self.primary else QFont.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, (6 if self.primary else 4) * s)
        fm = QFontMetricsF(f)
        icon_w = (20 if self.primary else 12) * s
        gap = (22 if self.primary else 16) * s
        text_w = fm.horizontalAdvance(self.text())
        x0 = r.center().x() - (icon_w + gap + text_w) / 2
        cy = r.center().y()
        if self.primary:
            h = 11 * s
            tri = QPainterPath()
            tri.moveTo(x0, cy - h)
            tri.lineTo(x0 + icon_w, cy)
            tri.lineTo(x0, cy + h)
            tri.closeSubpath()
            p.setPen(QPen(QColor(255, 255, 255), 2 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(QColor(255, 255, 255))
            p.drawPath(tri)      # 太い丸い縁で角を丸くする
        else:
            c = QPointF(x0 + icon_w / 2, cy)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(236, 34, 34))
            p.drawEllipse(c, 7 * s, 7 * s)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(x0 + icon_w + gap, r.top(), text_w + 20 * s, r.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, self.text())
        p.end()


class ToggleSwitch(_GlassButton):
    """ON/OFF の切り替え。ON はアクセント色の板、OFF はガラス。つまみは白に影。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)

    def sizeHint(self):
        g = GLOW * self.scale
        return QSize(int(92 * self.scale + 2 * g), int(36 * self.scale + 2 * g))

    def paintEvent(self, ev):
        s = self.scale
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        r = QRectF(self.inner())
        p.setPen(QPen(QColor(SELECT_COLOR) if on else QColor(255, 255, 255, 140 if self.lit() else 100),
                      1.3 * s))
        on_fill = QColor(SELECT_COLOR)
        on_fill.setAlpha(80 if not self.lit() else 105)
        p.setBrush(on_fill if on else QColor(29, 29, 29, 150))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 8 * s
        kx = r.right() - 4 * s - d if on else r.left() + 4 * s
        knob = QRectF(kx, r.top() + 4 * s, d, d)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255) if on else QColor(208, 208, 208))
        p.drawEllipse(knob)
        f = thin_font(15 * s, QFont.Bold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.5 * s)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 235 if on else 170))
        tr = QRectF(r.left() + 6 * s, r.top(), kx - r.left() - 6 * s, r.height()) if on else \
            QRectF(knob.right(), r.top(), r.right() - knob.right() - 4 * s, r.height())
        p.drawText(tr, Qt.AlignCenter, "ON" if on else "OFF")
        p.end()


class Stepper(_GlassButton):
    """数を1つずつ増減する小さな板(ToggleSwitch と同じ作り)。
    左の「−」・右の「＋」を押す(押し続けると連続)、矢印キー・ホイールでも動く。"""

    valueChanged = Signal(int)

    def __init__(self, lo, hi, suffix="", parent=None):
        super().__init__(parent)
        self.lo, self.hi = int(lo), int(hi)
        self.suffix = suffix
        self._value = self.lo
        self._press = 0          # 押している側(-1 / +1)
        self._repeat = QTimer(self)
        self._repeat.timeout.connect(self._on_repeat)

    def value(self):
        return self._value

    def setValue(self, v, emit=False):
        try:
            v = int(round(float(v)))
        except (TypeError, ValueError):
            v = self.lo
        v = max(self.lo, min(self.hi, v))
        if v == self._value:
            return
        self._value = v
        self.update()
        if emit:
            self.valueChanged.emit(v)

    #: 太鼓のキーで直しているあいだ(pad_nav)。
    pad_editing = False

    def pad_step(self, d):
        self.step(d)

    def step(self, d):
        self.setValue(self._value + d, emit=True)

    def sizeHint(self):
        g = GLOW * self.scale
        return QSize(int(176 * self.scale + 2 * g), int(36 * self.scale + 2 * g))

    def _side(self, x):
        r = self.inner()
        zone = r.height() * 1.15
        if x <= r.left() + zone:
            return -1
        if x >= r.right() - zone:
            return 1
        return 0

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return super().mousePressEvent(ev)
        side = self._side(ev.position().x())
        self.setFocus(Qt.MouseFocusReason)
        if side:
            self._press = side
            self._held = 0
            self.step(side)
            self._repeat.start(380)
            self.update()
        ev.accept()

    def mouseReleaseEvent(self, ev):
        self._press = 0
        self._repeat.stop()
        self.update()
        ev.accept()

    def _on_repeat(self):
        if not self._press:
            self._repeat.stop()
            return
        self._repeat.setInterval(55)
        # 押し続けると速くなる(幅の広い ms の設定のため。1秒ほどで5ずつ)。
        self._held = getattr(self, "_held", 0) + 1
        self.step(self._press * (5 if self._held > 18 and self.hi - self.lo > 100 else 1))

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Left, Qt.Key_Down, Qt.Key_Minus):
            self.step(-1)
        elif k in (Qt.Key_Right, Qt.Key_Up, Qt.Key_Plus):
            self.step(1)
        else:
            return super().keyPressEvent(ev)
        ev.accept()

    def wheelEvent(self, ev):
        # ホイールでは値を変えない(パネルを回したつもりで変わってしまう。
        # 利用者の指定 2026-11-20)。親へ回す。
        ev.ignore()

    def paintEvent(self, ev):
        s = self.scale
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.inner())
        lit = self.lit() or self.hasFocus()
        p.setPen(QPen(QColor(SELECT_COLOR) if self.pad_editing
                      else QColor(255, 255, 255, 140 if lit else 100), 1.3 * s))
        fill = QColor(SELECT_COLOR)
        fill.setAlpha(80)
        p.setBrush(fill if self.pad_editing else QColor(29, 29, 29, 150))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        zone = r.height() * 1.15
        pen = QPen(QColor(255, 255, 255), 2.2 * s, Qt.SolidLine, Qt.RoundCap)
        for side in (-1, 1):
            cx = (r.left() + zone / 2) if side < 0 else (r.right() - zone / 2)
            c = QPointF(cx, r.center().y())
            at_end = self._value <= self.lo if side < 0 else self._value >= self.hi
            if self._press == side:
                p.setPen(Qt.NoPen)
                on_fill = QColor(SELECT_COLOR)
                on_fill.setAlpha(110)
                p.setBrush(on_fill)
                p.drawEllipse(c, r.height() / 2 - 3 * s, r.height() / 2 - 3 * s)
            pen.setColor(QColor(255, 255, 255, 80 if at_end else 235))
            p.setPen(pen)
            k = 6 * s
            p.drawLine(QPointF(c.x() - k, c.y()), QPointF(c.x() + k, c.y()))
            if side > 0:
                p.drawLine(QPointF(c.x(), c.y() - k), QPointF(c.x(), c.y() + k))
        p.setFont(thin_font(16 * s, QFont.Bold))
        p.setPen(QColor(255, 255, 255, 235))
        text = "%d%s" % (self._value, (" " + self.suffix) if self.suffix else "")
        p.drawText(QRectF(r.left() + zone, r.top(), r.width() - 2 * zone, r.height()),
                   Qt.AlignCenter, text)
        p.end()


class SettingsAction(_GlassButton):
    """設定パネル内の曲別素材への入口。"""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setText(text)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        paint_glass(p, self.inner(), BTN_RADIUS * self.scale, self.scale,
                    lit=self.lit() and self.isEnabled(), down=self.isDown(),
                    focus=self.hasFocus(), base_alpha=175, edge=QColor(255, 255, 255, 106))
        p.setFont(thin_font(20 * self.scale, QFont.Bold))
        p.setPen(QColor(241, 241, 241))
        p.drawText(self.inner(), Qt.AlignCenter, self.text())
        p.end()


class _SettingGrid(QGridLayout):
    """設定の行。名前・右の部品・選んでいる帯が同じ高さにそろうように、行の
    真ん中を1か所で決めて置く。部品の周りには光のための余白(GLOW)があり、
    ふつうの並べ方では板に入りきらず、名前と部品が別々の高さになっていた。"""

    #: 行の高さと、かたまりの間(1600x830 の絵での数)。
    PITCH = 46
    GAP = 18

    def __init__(self):
        super().__init__()
        self.scale = 1.0
        self.gap_rows = ()
        #: 行 → 真ん中の高さ。pitch は実際の行の高さ。
        self.centers = {}
        self.pitch = float(self.PITCH)

    def _rows(self):
        out = {}
        for i in range(self.count()):
            w = self.itemAt(i).widget()
            if w is not None and not w.isHidden():
                row, col, _rs, span = self.getItemPosition(i)
                out.setdefault(row, []).append((col, span, w))
        return out

    def _units(self):
        rows = self._rows()
        gaps = sum(1 for g in self.gap_rows if any(r > g for r in rows))
        return len(rows), gaps

    def sizeHint(self):
        n, gaps = self._units()
        return QSize(int(430 * self.scale),
                     int((n * self.PITCH + gaps * self.GAP) * self.scale))

    def minimumSize(self):
        return QSize(0, 0)

    def setGeometry(self, r):
        super().setGeometry(r)
        rows = self._rows()
        n, gaps = self._units()
        if not n:
            return
        k = min(self.scale, r.height() / float(n * self.PITCH + gaps * self.GAP))
        self.pitch = self.PITCH * k
        glow = int(GLOW * self.scale)
        right = r.right() + 1 - int(8 * self.scale)     # 区切りの線の右の端
        y, prev = float(r.top()), -1
        self.centers = {}
        for row in sorted(rows):
            if any(prev < g < row for g in self.gap_rows):
                y += self.GAP * k
            prev = row
            cy = y + self.pitch / 2.0
            self.centers[row] = cy
            y += self.pitch
            left = right
            for col, span, w in sorted(rows[row], key=lambda c: -c[0]):
                h = w.height() if w.minimumHeight() == w.maximumHeight() else w.sizeHint().height()
                top = int(round(cy - h / 2.0))
                if span > 1:
                    w.setGeometry(r.left() - glow, top, right - r.left() + 2 * glow, h)
                elif col == 1:
                    left = right + glow - w.width()
                    w.move(left, top)
                else:
                    w.setGeometry(r.left(), top, max(10, left - r.left()), h)


class SettingsPanel(QFrame):
    """右から重ねる設定。後ろの並びは動かさない。"""

    closed = Signal()
    changed = Signal(str, bool)   # (設定キー, 値)
    #: 数の設定が変わった (設定キー, 値)。
    number_changed = Signal(str, int)
    #: 音量が変わった (設定キー, 0.0〜1.0)。保存と反映は PlayerHost。
    volume_changed = Signal(str, float)
    art_requested = Signal()
    #: 判定の自動調整(短い譜面を叩いてインプットラグを決める)。
    calibrate_requested = Signal()
    #: 太鼓のキーの音の合図("ka" 選ぶ / "don" 決定)。
    sound_requested = Signal(str)

    #: 数の設定 (キー, 名前, 下限, 上限, 既定, 単位)。連打秒速は Editor の
    #: 「連打秒速」(roll_speed)と同じ値を共有する。次に譜面を読むときに効く。
    NUMBERS = (("roll_speed", "連打秒速", 1, 100, 45, "打/s"),
               # 自分で叩くときの入力の遅れ(叩いた時刻からこれだけ引いて判定)。
               ("player_input_lag", "InputLagFrame", -200, 200, 0, "ms"),
               # 音に対する譜面の時刻のずれ(＋で音符が遅く来る)。オートにも効く。
               ("player_global_offset", "全体OFFSET", -200, 200, 0, "ms"))

    ROWS = (("player_auto", "オート演奏"),
            ("player_show_jacket", "ジャケット"),
            ("player_show_bg", "背景"),
            ("player_show_lyric", "LYRIC"),
            ("player_show_fps", "FPS表示"),
            ("player_window_mode", "ウィンドウモード"))
    #: 既定が OFF の項目(ほかは ON)。
    DEFAULT_OFF = ("player_show_fps", "player_wasapi_exclusive", "player_window_mode")
    #: 音量の上に置く切り替え。
    AUDIO_ROWS = (("player_wasapi_exclusive", "WASAPI Exclusive"),
                  ("player_clear_voice", "クリアボイス"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("diffSettings")
        self.scale = 1.0
        v = QVBoxLayout(self)
        self._v = v
        head = QHBoxLayout()
        self.lbl_head = QLabel("設定")
        self.lbl_head.setObjectName("setHead")
        head.addWidget(self.lbl_head)
        # オート演奏は行(切り替え)にしたので、見出しの横の札は出さない。
        self.lbl_auto = QLabel("オート演奏")
        self.lbl_auto.setObjectName("panelBadge")
        self.lbl_auto.setAlignment(Qt.AlignCenter)
        head.addSpacing(14)
        head.addWidget(self.lbl_auto, 0, Qt.AlignVCenter)
        self.lbl_auto.hide()
        head.addStretch(1)
        self.btn_close = GlassPill("戻る", "back")
        self.btn_close.clicked.connect(self.closed)
        head.addWidget(self.btn_close)
        v.addLayout(head)
        # 表示 / 演奏 / 音量 の3つのかたまり。見出しは足さず、間を空けて
        # 少し強い線で分ける(行の間は薄い線)。
        self.grid = _SettingGrid()
        v.addLayout(self.grid)
        v.addStretch(1)
        self.labels = []
        self.switches = {}
        for i, (key, text) in enumerate(self.ROWS):
            lbl = QLabel(text)
            lbl.setObjectName("setLabel")
            sw = ToggleSwitch()
            sw.toggled.connect(lambda on, k=key: self.changed.emit(k, on))
            self.grid.addWidget(lbl, i, 0)
            self.grid.addWidget(sw, i, 1, Qt.AlignRight | Qt.AlignVCenter)
            self.labels.append(lbl)
            self.switches[key] = sw
        # 表示のかたまりの終わり: 曲別の背景・ジャケット(少し強い縁)。
        self.btn_art = SettingsAction("背景・ジャケットを指定")
        self.btn_art.clicked.connect(self.art_requested)
        self._art_row = len(self.ROWS)
        self.grid.addWidget(self.btn_art, self._art_row, 0, 1, 2)
        self._gap_rows = [self._art_row + 1]
        self.steppers = {}
        self._number_defaults = {}
        row = self._art_row + 2
        for i, (key, text, lo, hi, default, unit) in enumerate(self.NUMBERS, start=row):
            lbl = QLabel(text)
            lbl.setObjectName("setLabel")
            st = Stepper(lo, hi, unit)
            st.valueChanged.connect(lambda v, k=key: self.number_changed.emit(k, v))
            self.grid.addWidget(lbl, i, 0)
            self.grid.addWidget(st, i, 1, Qt.AlignRight | Qt.AlignVCenter)
            self.labels.append(lbl)
            self.steppers[key] = st
            self._number_defaults[key] = default
        self.btn_calib = SettingsAction("判定を自動調整")
        self.btn_calib.clicked.connect(self.calibrate_requested)
        self.grid.addWidget(self.btn_calib, row + len(self.NUMBERS), 0, 1, 2)
        row += 1
        # 音量(全体・曲・効果音)。Editor と同じ設定キー。
        from neotja.player.volume import VOLUME_KEYS, VolumeSlider
        self.volume_sliders = {}
        self._gap_rows.append(row + len(self.NUMBERS))
        row = row + len(self.NUMBERS) + 1
        self.audio_switches = {}
        for i, (key, text) in enumerate(self.AUDIO_ROWS, start=row):
            lbl = QLabel(text)
            lbl.setObjectName("setLabel")
            sw = ToggleSwitch()
            sw.toggled.connect(lambda on, k=key: self.changed.emit(k, on))
            self.grid.addWidget(lbl, i, 0)
            self.grid.addWidget(sw, i, 1, Qt.AlignRight | Qt.AlignVCenter)
            self.labels.append(lbl)
            self.audio_switches[key] = self.switches[key] = sw
        row += len(self.AUDIO_ROWS)
        for i, (key, text, _d) in enumerate(VOLUME_KEYS, start=row):
            lbl = QLabel(text)
            lbl.setObjectName("setLabel")
            sl = VolumeSlider()
            sl.valueChanged.connect(lambda v, k=key: self.volume_changed.emit(k, v / 100.0))
            self.grid.addWidget(lbl, i, 0)
            self.grid.addWidget(sl, i, 1, Qt.AlignRight | Qt.AlignVCenter)
            self.labels.append(lbl)
            self.volume_sliders[key] = sl
        #: 曲ごとの「背景・ジャケットを指定」を出すか(入口の設定では出さない)。
        self.with_art = True
        for w in self.rows():
            w.installEventFilter(self)
        self.pad = PadNav(lambda: [self.btn_close] + self.rows(),
                          self.sound_requested.emit, first=lambda: self.rows()[0])

    def rows(self):
        """↑↓ で移る順(上から)。"""
        audio = list(self.audio_switches.values())
        return ([w for w in self.switches.values() if w not in audio]
                + ([self.btn_art] if self.with_art else [])
                + list(self.steppers.values()) + [self.btn_calib] + audio
                + list(self.volume_sliders.values()))

    def keyPressEvent(self, ev):
        if not self.pad.key(ev):
            super().keyPressEvent(ev)

    def focus_first(self):
        self.pad.stop_editing()
        self.rows()[0].setFocus(Qt.TabFocusReason)

    def eventFilter(self, obj, ev):
        """↑↓ で行を移る、←→ で値を変える(スイッチは ←=OFF / →=ON)。"""
        if ev.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.update()           # 選んでいる行の帯
        if ev.type() == QEvent.KeyPress and obj in self.rows():
            k = ev.key()
            if k in (Qt.Key_Up, Qt.Key_Down):
                rows = self.rows()
                i = rows.index(obj) + (1 if k == Qt.Key_Down else -1)
                if 0 <= i < len(rows):
                    rows[i].setFocus(Qt.TabFocusReason)
                return True
            if obj in self.switches.values() and k in (Qt.Key_Left, Qt.Key_Right):
                on = k == Qt.Key_Right
                if obj.isChecked() != on:
                    obj.click()
                return True
            if obj in (self.btn_art, self.btn_calib) and k in (Qt.Key_Return, Qt.Key_Enter):
                obj.click()
                return True
        return super().eventFilter(obj, ev)

    def set_volume_values(self, cfg):
        from neotja.player.volume import level_of
        for key, sl in self.volume_sliders.items():
            sl.setValue(level_of(cfg, key) * 100.0)

    def set_values(self, cfg):
        for key, sw in self.switches.items():
            sw.blockSignals(True)
            sw.setChecked(bool(cfg.get(key, key not in self.DEFAULT_OFF)))
            sw.blockSignals(False)
            sw.update()
        for key, st in self.steppers.items():
            st.setValue(cfg.get(key, self._number_defaults[key]))
        self.set_volume_values(cfg)

    def apply_scale(self, s):
        self.scale = s
        self._v.setContentsMargins(int(38 * s), int(30 * s), int(30 * s), int(30 * s))
        self._v.setSpacing(int(22 * s))
        self.grid.scale = s
        self.grid.gap_rows = tuple(self._gap_rows)
        f = thin_font(30 * s, QFont.Bold)
        self.lbl_head.setFont(f)
        self.lbl_auto.setFixedSize(int(104 * s), int(30 * s))
        for lbl in self.labels:
            lbl.setFont(thin_font(20 * s, QFont.DemiBold))
        self.btn_close.scale = s
        self.btn_close.setFixedSize(self.btn_close.sizeHint())
        for b in (self.btn_art, self.btn_calib):
            b.scale = s
            b.setFixedHeight(int(60 * s))
            b.update()
        for sw in (list(self.switches.values()) + list(self.steppers.values())
                   + list(self.volume_sliders.values())):
            sw.scale = s
            sw.setFixedSize(sw.sizeHint())

    def paintEvent(self, ev):
        """不透明な紺の板(後ろの背景・Play が透けない)。左の縁に細い線。
        項目のあいだに薄い区切り線。"""
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(31, 31, 31))
        p.setPen(QPen(TOP_EDGE, 1.3))
        p.drawLine(0, 0, 0, self.height())
        # 行の区切りは薄く、かたまりの区切り(空けた行の真ん中)は少し強く。
        # 指定ボタンは自分の縁があるので、その上下には引かない。
        m = int(38 * self.scale)
        thin = QPen(QColor(255, 255, 255, 26), 1)
        strong = QPen(QColor(161, 161, 161, 110), 1)
        # 選んでいる行の帯(選曲の表と同じ)。指定ボタンは自分の縁が光る。
        cy = self.grid.centers
        row_of = {}
        for i in range(self.grid.count()):
            w = self.grid.itemAt(i).widget()
            if w is not None and not w.isHidden():
                row_of[w] = self.grid.getItemPosition(i)[0]
        ph = self.grid.pitch
        for w in self.rows():
            if w.hasFocus() and w not in (self.btn_art, self.btn_calib) and row_of.get(w) in cy:
                top = cy[row_of[w]] - ph / 2.0
                band = QColor(SELECT_COLOR)
                band.setAlpha(30)
                p.fillRect(QRectF(m / 2, top, self.width() - m, ph), band)
                p.fillRect(QRectF(m / 2, top, 3, ph), QColor(SELECT_COLOR))
        btns = {row_of.get(self.btn_art), row_of.get(self.btn_calib)}
        rows = sorted(cy)
        for a, b in zip(rows, rows[1:]):
            y = int(round((cy[a] + cy[b]) / 2.0))
            if any(a < g < b for g in self._gap_rows):
                p.setPen(strong)
            elif a in btns or b in btns:
                continue
            else:
                p.setPen(thin)
            p.drawLine(m, y, self.width() - m, y)
        p.end()


# ----------------------------------------------------------------------
class DifficultyPage(QWidget):
    """難易度選択。set_song で曲を流し込む。"""

    back_requested = Signal()
    play_requested = Signal(str, str)     # (tja, コースキー)
    record_requested = Signal(str, str)
    art_requested = Signal(str, str)
    #: 操作音の合図。"ka"(コースを替える)/ "don"(決定: Play・戻る・設定・録画…)。
    sound_requested = Signal(str)

    def __init__(self, config_data, save_cb, parent=None):
        super().__init__(parent)
        self.setObjectName("difficultyPage")
        self.cfg = config_data
        self._save_cb = save_cb
        self.path = ""
        self.title = ""
        self.subtitle = ""
        self.levels = {}           # コースキー -> レベル(None 可)
        self.selected = None       # SLOTS の名前
        self.oni_side = "Oni"      # おにの枠でいま見せているもの(Oni / Edit)
        self._jacket = None
        self._bg = None
        self._video_bg = None
        self._bg_scaled = None
        self.scale = 1.0
        self.setFocusPolicy(Qt.StrongFocus)

        self.btn_back = GlassPill("戻る", "back", self)
        self.btn_back.clicked.connect(lambda: self.sound_requested.emit("back"))
        self.btn_back.clicked.connect(self.back_requested)
        self.btn_settings = GlassPill("設定", "gear", self)
        self.btn_settings.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_settings.clicked.connect(self.toggle_settings)

        self.cards = {}
        for slot in SLOTS:
            c = CourseCard(slot, self)
            # 押せるのは譜面にあるコースだけ(無いカードは clicked を出さない)。
            c.clicked.connect(self._card_clicked)
            self.cards[slot] = c
        self.btn_swap = SwapButton(self)
        self.btn_swap.clicked.connect(lambda: self.sound_requested.emit("swap"))
        self.btn_swap.clicked.connect(self.toggle_ura)
        self.btn_record = ActionButton("録画", "record", self)
        self.btn_record.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_record.clicked.connect(
            lambda: self.current_course() and self.record_requested.emit(self.path, self.current_course()))
        self.lbl_auto = QLabel("オート演奏", self)
        self.lbl_auto.setObjectName("autoBadge")
        self.lbl_auto.setAlignment(Qt.AlignCenter)

        self.settings = SettingsPanel(self)
        self.settings.hide()
        self.settings.closed.connect(lambda: self.sound_requested.emit("back"))
        self.settings.sound_requested.connect(self.sound_requested)
        self.settings.calibrate_requested.connect(lambda: self.sound_requested.emit("don"))
        self.settings.closed.connect(self.close_settings)
        self.settings.changed.connect(lambda *_: self.sound_requested.emit("don"))
        self.settings.changed.connect(self._on_setting)
        self.settings.number_changed.connect(self._on_number_setting)
        self.settings.art_requested.connect(lambda: self.sound_requested.emit("don"))
        self.settings.art_requested.connect(
            lambda: self.current_course() and self.art_requested.emit(self.path, self.current_course()))
        self._anim = QPropertyAnimation(self.settings, b"pos", self)
        self._anim.setDuration(100)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_anim_done)
        self._closing = False
        self._number_save = QTimer(self)
        self._number_save.setSingleShot(True)
        self._number_save.setInterval(400)
        self._number_save.timeout.connect(self._flush_number_save)

        self.setStyleSheet(self._qss(1.0))

    # ------------------------------------------------------------------
    # 曲
    def set_song(self, path):
        self._sync_auto_badge()
        self._set_song(path)

    def _set_song(self, path):
        self.path = path
        info = song_lists.song_info(path)
        self.title = info.get("title", "")
        self.subtitle = info.get("subtitle", "")
        self.levels = dict(info.get("courses") or [])
        has_oni, has_ura = "Oni" in self.levels, "Edit" in self.levels
        self.oni_side = "Edit" if (has_ura and not has_oni) else "Oni"
        # 最初は おに(裏だけなら裏)。おにの枠が空なら、入っている中で難しいもの。
        if has_oni or has_ura:
            self.selected = "Oni"
        else:
            have = [s for s in SLOTS if s in self.levels]
            self.selected = have[-1] if have else None
        self._load_art()
        self.settings.set_values(self.cfg)
        self._sync()
        self._layout()
        self.update()

    def _load_art(self):
        def load(kind):
            p = song_lists.existing_art(self.cfg, self.path, kind)
            if not p:
                return None
            pm = QPixmap(p)
            return None if pm.isNull() else pm
        self._jacket = load("jacket")
        self._bg = load("background")
        # 背景(絵でも動画でも)が決まっているか。動画のコマが届く前から配置を決める。
        self._has_bg_art = bool(song_lists.existing_art(self.cfg, self.path, "background"))
        self._video_bg = None
        self._bg_scaled = None

    def set_video_frame(self, image):
        """GUIスレッドで受け取った無音動画のフレームを表示する。

        再生時計・音声・古い要求の破棄は呼び出し側が管理する。
        静止画像は残し、動画終了時に同じ背景へ戻せるようにする。
        """
        if image is None or image.isNull():
            return
        # 動画のコマは QPixmap に直さず・縮めた写しも作らず、描くときに
        # QImage のまま1回で敷く(毎コマの直し・なめらかな拡大で、描けるのが
        # 毎秒 4〜7 コマに落ちていた)。
        self._video_bg = image
        self._bg_scaled = None
        if self.show_bg():
            self.update()

    def clear_video_frame(self):
        """動画の表示だけを解除し、読み込み済みの静止背景へ戻す。"""
        if self._video_bg is not None:
            self._video_bg = None
            self._bg_scaled = None
            self.update()

    # ------------------------------------------------------------------
    # コース
    def slot_key(self, slot):
        return self.oni_side if slot == "Oni" else slot

    def slot_available(self, slot):
        return self.slot_key(slot) in self.levels

    def has_ura_toggle(self):
        return "Oni" in self.levels and "Edit" in self.levels

    def current_course(self):
        if self.selected is None or not self.slot_available(self.selected):
            return None
        return self.slot_key(self.selected)

    def select_slot(self, slot):
        if slot in SLOTS and self.slot_available(slot):
            self.selected = slot
            self._sync()

    def toggle_ura(self):
        """おに ⇔ 裏。対象もおにの枠へ移す。"""
        if not self.has_ura_toggle():
            return
        self.oni_side = "Edit" if self.oni_side == "Oni" else "Oni"
        self.selected = "Oni"
        self._sync()

    def _card_clicked(self, slot):
        """選んでいないコースを押したら選ぶ、選んでいるコースなら始める。"""
        if slot == self.selected:
            self.play()
        else:
            self.sound_requested.emit("ka")
            self.select_slot(slot)

    def play(self):
        """選んでいるコースで始める。"""
        course = self.current_course()
        if course is None:
            self.sound_requested.emit("error")
            return
        self.sound_requested.emit("don")
        self.play_requested.emit(self.path, course)

    def _sync(self):
        for slot, card in self.cards.items():
            key = self.slot_key(slot)
            card.set_state(key, key in self.levels, self.levels.get(key),
                           slot == self.selected)
        self.btn_swap.setVisible(self.has_ura_toggle())
        ok = self.current_course() is not None
        self.btn_record.setEnabled(ok)

    def keyPressEvent(self, ev):
        k = ev.key()
        if k == Qt.Key_Escape:
            if self.settings.isVisible():
                self.close_settings()
            else:
                self.sound_requested.emit("back")
                self.back_requested.emit()
            return
        if is_pad_key(ev):
            if self.settings_open():
                self.settings.pad.key(ev)
            else:
                self._pad_key(ev)
            return
        if k in (Qt.Key_Left, Qt.Key_Right):
            have = [s for s in SLOTS if self.slot_available(s)]
            if have:
                i = have.index(self.selected) if self.selected in have else 0
                j = max(0, min(len(have) - 1,
                               i + (1 if k == Qt.Key_Right else -1)))
                if have[j] != self.selected:
                    self.sound_requested.emit("ka")
                    self.select_slot(have[j])
            return
        if k in (Qt.Key_Up, Qt.Key_Down):
            # ⇔ と同じ(表/裏の切り替え)。
            if self.has_ura_toggle():
                self.sound_requested.emit("swap")
                self.toggle_ura()
            return
        if k in (Qt.Key_Return, Qt.Key_Enter):
            if self.settings_open():
                return
            fw = self.focusWidget()
            if (isinstance(fw, QAbstractButton) and fw is not self and fw.isVisible()
                    and fw.isEnabled() and fw.window() is self.window()):
                fw.click()          # フォーカスのあるボタン(録画・戻る…)
            else:
                self.play()
            return
        super().keyPressEvent(ev)

    def _pad_items(self):
        """太鼓のキーでたどる順。戻る・設定・コース・表裏・録画。"""
        return ([self.btn_back, self.btn_settings]
                + [s for s in SLOTS if self.slot_available(s)]
                + [b for b in (self.btn_swap, self.btn_record)
                   if b.isVisible() and b.isEnabled()])

    def _pad_key(self, ev):
        items = self._pad_items()
        cur = next((b for b in items if not isinstance(b, str) and b.hasFocus()), None)
        if cur is None:
            cur = self.selected
        if ev.key() in DECIDE:
            if ev.isAutoRepeat():
                return
            if isinstance(cur, str):
                self.play()
            elif cur is not None:
                cur.click()
            return
        i = items.index(cur) if cur in items else 0
        j = max(0, min(len(items) - 1, i + MOVE[ev.key()]))
        if j == i:
            return
        self.sound_requested.emit("ka")
        if isinstance(items[j], str):
            self.setFocus(Qt.OtherFocusReason)
            self.select_slot(items[j])
        else:
            items[j].setFocus(Qt.TabFocusReason)

    # ------------------------------------------------------------------
    # 設定
    def settings_open(self):
        return self.settings.isVisible() and not self._closing

    def toggle_settings(self):
        if self.settings_open():
            self.close_settings()
        else:
            self.open_settings()

    def open_settings(self):
        self.settings.set_values(self.cfg)
        self._closing = False
        r = self._settings_rect()
        self.settings.setGeometry(r)
        self.settings.show()
        self.settings.raise_()
        # 板の後ろに「設定」・録画が透けないように(押せもしない)。
        self.btn_settings.hide()
        self.btn_record.hide()
        self._anim.stop()
        self._anim.setStartValue(QPoint(self.width(), 0))
        self._anim.setEndValue(r.topLeft())
        self._anim.start()
        self.settings.focus_first()

    def close_settings(self):
        if not self.settings.isVisible():
            return
        self._closing = True
        self._anim.stop()
        self._anim.setStartValue(self.settings.pos())
        self._anim.setEndValue(QPoint(self.width(), 0))
        self._anim.start()

    def _on_anim_done(self):
        if self._closing:
            self.settings.hide()
            self._closing = False
            self.btn_settings.show()
            self.btn_record.show()
            self.setFocus(Qt.OtherFocusReason)

    def _on_setting(self, key, value):
        self.cfg[key] = bool(value)
        try:
            self._save_cb()
        except Exception:  # noqa: BLE001
            pass
        if key == "player_show_bg":
            self._layout()
        self._sync_auto_badge()
        self.update()

    def _sync_auto_badge(self):
        """「オート演奏」の札はオートのときだけ。"""
        self.lbl_auto.setVisible(bool(self.cfg.get("player_auto", True)))

    def _on_number_setting(self, key, value):
        """数の設定(連打秒速)。保存だけして、効くのは次に譜面を読むとき。
        押し続けて連続で変わるあいだは、保存をまとめて1回にする。"""
        self.cfg[key] = int(value)
        self._number_save.start()

    def _flush_number_save(self):
        try:
            self._save_cb()
        except Exception:  # noqa: BLE001
            pass

    def show_jacket(self):
        """難易度選択のジャケットはいつも出す。「ジャケット」OFF
        (player_show_jacket)は再生画面の下のジャケットだけに効く
        (利用者の指定 2026-11-20)。曲別の「表示しない」は別。"""
        return True

    def show_bg(self):
        return bool(self.cfg.get("player_show_bg", True))

    # ------------------------------------------------------------------
    # 配置
    def _s(self):
        return max(0.55, min(self.width() / BASE_W, self.height() / BASE_H))

    #: 下の帯の高さ(倍率 1 のとき)。
    BAND_H = 278

    def has_backdrop(self):
        return bool(getattr(self, "_has_bg_art", False)) and self.show_bg()

    def _header_top(self):
        """ジャケットの上端。背景が見えるときは上に置き、真ん中は背景に空ける。
        背景が無いときは 曲名〜帯 をひとかたまりにして、上のボタンより下の
        真ん中へ寄せる(真ん中に何も無い所を作らない)。"""
        s = self._s()
        if self.has_backdrop():
            return 112 * s
        nav = 92 * s
        group = (190 + 64 + self.BAND_H) * s
        return nav + max(20 * s, (self.height() - nav - group) / 2)

    def panel_top(self):
        s = self._s()
        if self.has_backdrop():
            return self.height() - self.BAND_H * s
        return self._header_top() + (190 + 64) * s

    def panel_bottom(self):
        return self.panel_top() + self.BAND_H * self._s()

    def jacket_rect(self):
        s = self._s()
        return QRectF(80 * s, self._header_top(), 190 * s, 190 * s)

    def _settings_rect(self):
        s = self._s()
        w = int(min(self.width() * 0.4, 480 * s))
        return QRect(self.width() - w, 0, w, self.height())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._layout()

    def _layout(self):
        s = self._s()
        self.scale = s
        w, h = self.width(), self.height()
        top = self.panel_top()
        ph = self.BAND_H * s
        cw, ch = 236 * s, 232 * s
        gap = 18 * s
        x = 84 * s
        y = top + (ph - ch) / 2 + 4 * s
        for slot in SLOTS:
            c = self.cards[slot]
            c.scale = s
            c.setGeometry(QRect(int(x), int(y), int(cw), int(ch)))
            x += cw + gap
        oni = self.cards["Oni"].geometry()
        d = max(48, int(56 * s))   # 押せる大きさは小さい窓でも 48px 以上
        pad = 8 * s
        cx = oni.right() - pad - 6 * s
        cy = oni.top() + pad + 2 * s
        self.btn_swap.scale = s
        # 光のぶん外側に余白を足す(押せる範囲は丸の中 + 余白)。
        gd = int(d + 2 * GLOW * s)
        self.btn_swap.setGeometry(int(cx - gd / 2), int(cy - gd / 2), gd, gd)
        self.btn_swap.raise_()
        # 録画。カードの見えている高さの真ん中にそろえる。光のぶんだけ
        # ウィジェットを外へ広げる。始めるのはコースのカードから。
        bw, h_rec = 260 * s, 68 * s
        g = ActionButton.GLOW * s
        bx = w - 70 * s - bw
        card_mid = y + ch / 2
        b = self.btn_record
        b.scale = s
        b.setGeometry(int(bx - g), int(card_mid - h_rec / 2 - g),
                      int(bw + 2 * g), int(h_rec + 2 * g))
        # 「オート演奏」は曲名・副題の下(ジャケットの右、副題と同じ左端)。
        jr = self.jacket_rect()
        self.lbl_auto.setFont(thin_font(17 * s, QFont.DemiBold))
        self.lbl_auto.setGeometry(int(jr.right() + 36 * s), int(jr.top() + 160 * s),
                                  int(108 * s), int(30 * s))
        gl = GLOW * s
        for b, align in ((self.btn_back, "left"), (self.btn_settings, "right")):
            b.scale = s
            hint = b.sizeHint()
            bx2 = int(28 * s - gl) if align == "left" else int(w - 28 * s + gl - hint.width())
            b.setGeometry(bx2, int(24 * s - gl), hint.width(), hint.height())
        self.settings.apply_scale(s)
        qss = self._qss(s)
        if qss != self.styleSheet():        # 当て直しは 1 回 20ms かかる
            self.setStyleSheet(qss)
        if self.settings.isVisible():
            self.settings.setGeometry(self._settings_rect())
        self.settings.raise_()
        self._bg_scaled = None

    # ------------------------------------------------------------------
    # 描画
    def _bg_pixmap(self):
        source = self._video_bg if self._video_bg is not None else self._bg
        if source is None:
            return None
        size = self.size()
        if self._bg_scaled is None or self._bg_scaled.size() != size:
            scaled = source.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x = (scaled.width() - size.width()) // 2
            y = (scaled.height() - size.height()) // 2
            self._bg_scaled = scaled.copy(x, y, size.width(), size.height())
        return self._bg_scaled

    #: 動かない絵(背景・帯・ジャケット・曲名)を1枚にしたもの (目印, 絵)。
    _still = (None, None)

    def paintEvent(self, ev):
        """選ぶ印が動くたびに全部描くと 1 回 30ms かかる(曲名の縁取りが重い)
        ので、背景が動画でないあいだは1枚に描いたものを使い回す。"""
        if self._video_bg is not None and self.show_bg():
            self._still = (None, None)
            p = QPainter(self)
            self._paint_page(p)
            p.end()
            return
        dpr = self.devicePixelRatioF()
        bg = self._bg_pixmap() if self.show_bg() else None
        jacket = self._jacket if self.show_jacket() else None
        key = (self.width(), self.height(), dpr, self.title, self.subtitle,
               bg.cacheKey() if bg is not None else None,
               jacket.cacheKey() if jacket is not None else None)
        if self._still[0] != key:
            pm = QPixmap(max(1, round(key[0] * dpr)), max(1, round(key[1] * dpr)))
            pm.setDevicePixelRatio(dpr)
            p = QPainter(pm)
            self._paint_page(p)
            p.end()
            self._still = (key, pm)
        p = QPainter(self)
        p.drawPixmap(0, 0, self._still[1])
        p.end()

    def _paint_page(self, p):
        s = self._s()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        vid = self._video_bg if self.show_bg() else None
        bg = None if vid is not None else (self._bg_pixmap() if self.show_bg() else None)
        if vid is not None:
            iw, ih = vid.width(), vid.height()
            k = max(w / float(iw), h / float(ih))
            sw, sh = w / k, h / k
            p.setRenderHint(QPainter.SmoothPixmapTransform, False)
            p.drawImage(QRectF(0, 0, w, h), vid, QRectF((iw - sw) / 2, (ih - sh) / 2, sw, sh))
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            bg = vid
        elif bg is not None:
            p.drawPixmap(0, 0, bg)
        else:
            p.fillRect(self.rect(), NAVY)       # 選曲と同じ黒
        # 上は文字が読めるよう少し暗く
        if bg is not None:
            top = QLinearGradient(0, 0, 0, 360 * s)
            top.setColorAt(0, QColor(0, 0, 0, 120))
            top.setColorAt(1, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0, 0, w, 360 * s), QBrush(top))

        # 下の帯
        pt, pb = self.panel_top(), self.panel_bottom()
        p.fillRect(QRectF(0, pt, w, pb - pt), QColor(31, 31, 31, 240))
        # 細い区切り線(選曲の表と同じ)。帯が下端まで届かないときは下にも。
        p.setPen(QPen(HAIRLINE, 1))
        p.drawLine(QPointF(0, pt + 0.5), QPointF(w, pt + 0.5))
        if pb < h - 1:
            p.drawLine(QPointF(0, pb - 0.5), QPointF(w, pb - 0.5))

        # ジャケット
        jr = self.jacket_rect()
        # ジャケット OFF も、絵が無いときと同じ No Image の枠(利用者の指定)。
        if self._jacket is not None and self.show_jacket():
            shadow = QColor(0, 0, 0, 90)
            p.setPen(Qt.NoPen)
            p.setBrush(shadow)
            p.drawRoundedRect(jr.translated(0, 6 * s), 6 * s, 6 * s)
            p.drawPixmap(jr, self._jacket, QRectF(self._jacket.rect()))
            p.setPen(QPen(QColor(255, 255, 255, 90), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(jr)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 150), 1.6 * s))
            p.setBrush(QColor(28, 28, 28, 150))
            p.drawRect(jr)
            p.setFont(thin_font(30 * s, QFont.DemiBold))
            p.setPen(QColor(239, 239, 239))
            p.drawText(jr, Qt.AlignCenter, "No\nImage")

        # 曲名・副題(ジャケットの有無で位置を変えない)
        tx = jr.right() + 36 * s
        avail = w - tx - 60 * s
        size = 64 * s
        f = title_font(size)
        while QFontMetricsF(f).horizontalAdvance(self.title) > avail and size > 30 * s:
            size -= 2 * s
            f = title_font(size)
        text = QFontMetricsF(f).elidedText(self.title, Qt.ElideRight, avail)
        draw_outlined(p, text, f, tx, jr.top() + 92 * s, 9 * s)
        if self.subtitle:
            sf = title_font(28 * s)
            sub = QFontMetricsF(sf).elidedText(self.subtitle, Qt.ElideRight, avail)
            draw_outlined(p, sub, sf, tx, jr.top() + 142 * s, 5 * s)

    @staticmethod
    def _qss(s):
        ui = ui_family()
        px = lambda v: max(8, int(round(v * s)))
        fam = ('font-family: "%s";' % ui) if ui else ""
        return f"""
        QLabel#autoBadge {{ background-color: rgba(31, 31, 31,200); color: #a1a1a1;
                           border: 1px solid rgba(161, 161, 161,130); border-radius: {px(3)}px; {fam}
                           font-size: {px(15)}px; font-weight: bold; }}
        QFrame#diffSettings QLabel {{ color: #ffffff; background: transparent; {fam}
                                     font-size: {px(24)}px; font-weight: 600; }}
        QLabel#setHead {{ font-size: {px(30)}px; letter-spacing: 2px; }}
        QFrame#diffSettings QLabel#setLabel {{ font-size: {px(20)}px; }}
        QFrame#diffSettings QLabel#panelBadge {{ background-color: rgba(31, 31, 31,200); color: #a1a1a1;
                           border: 1px solid rgba(161, 161, 161,130); border-radius: {px(3)}px;
                           font-size: {px(15)}px; font-weight: bold; }}
        """
