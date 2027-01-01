"""Player の難易度選択(v15-design/PLAYER_IMPLEMENTATION_PLAN.md「難易度選択」、
確定画像は v15-design/player-approved/difficulty-*.png と settings-final.png)。

上は背景を広く見せて、ジャケット・曲名・副題。下の帯に かんたん/ふつう/
むずかしい/おに の4枚と、右に「プレイ」「録画」。上の隅に「戻る」「設定」。

- 譜面に無いコースは暗く、レベルは「—」、選べない。
- おに と 裏 の両方がある譜面は5枚並べる(利用者の指定 2027-01-01)。名前は
  どちらも「おに」で、マークと線の色(表=桃・裏=紫)で見分ける。
- 裏しか無い譜面は4枚のまま、おにの枠に裏を出して最初から選んでおく。
- 設定は右から半透明で重ねる(後ろの並びは縮めない)。

マークは System 素材(Select_Cards.png = TNDE の Difficulty_Bar)の絵の上側を
切り出して使う。素材が無ければ色の丸で代わりに描く。曲名・副題・難易度名は
FOT-大江戸勘亭流 Std E(System の Kanteiryu.otf)。★・ボタンは細い通常の書体。

いまは音を出さない(DEMOSTART の試聴は次の段)。プレイ/録画は合図を出すだけ。
"""

import math
import os
import time

from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation,
                            QRect, QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontDatabase, QFontMetricsF,
                           QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from neotja import settings as settings_mod
from neotja.player import song_lists
from neotja.player.pad_nav import DECIDE, MOVE, PadNav, is_pad_key
from neotja.theme import COLORS

#: 札の並び。Edit(裏)の枠は、おに と 裏 の両方があるときだけ出す。
SLOTS = ("Easy", "Normal", "Hard", "Oni", "Edit")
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
#: 難易度選択は上の帯を出すので、そのぶん低い(設定の板の倍率)。
PANEL_BASE_H = 830

_font_cache = {}


def _available(fams):
    have = set(QFontDatabase.families())
    for f in fams:
        if f in have:
            return f
    return None


def _stand_in(fam):
    """書体に無い字(▴ や ✓ など)の控えを名指ししておく。

    名指ししないと、Qt がその字を持つ書体を PC 中から探し、初回だけ 0.5 秒
    止まる(書体を多く入れている PC ほど長い)。出てくる字は同じ。"""
    if fam and fam != "Yu Gothic UI" and not QFont.substitutes(fam):
        QFont.insertSubstitution(fam, "Yu Gothic UI")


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
    _stand_in(fam)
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
        _stand_in(fam)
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
    # 字の間は書体の値(palt)で詰める。再生画面の曲名と同じ。
    f.setFeature(QFont.Tag("palt"), 1)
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
        f = thin_font(20 * self.scale, QFont.Bold)
        room, wide = self.inner().width() * .94, QFontMetricsF(f).horizontalAdvance(self.text())
        if wide > room:
            f.setPixelSize(max(8, int(f.pixelSize() * room / wide)))
        p.setFont(f)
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
    #: ボタンどうしを離す幅(GAP の何倍か)。
    APART = 0.8
    #: 入りきらないときに詰める限り。これより多ければ、ずらして見せる。
    TIGHT = 0.77

    def __init__(self):
        super().__init__()
        self.scale = 1.0
        self.gap_rows = ()
        #: ボタンが続く行。上のボタンと重ならないように少し離す。
        self.apart_rows = ()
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
        return len(rows), gaps + self.APART * sum(1 for r in self.apart_rows if r in rows)

    def sizeHint(self):
        n, gaps = self._units()
        return QSize(int(430 * self.scale),
                     int((n * self.PITCH + gaps * self.GAP) * self.scale))

    def minimumSize(self):
        return QSize(0, int(self.sizeHint().height() * self.TIGHT))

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
            if row in self.apart_rows:
                y += self.GAP * self.APART * k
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


class _SettingBody(QWidget):
    """設定の行を並べる面。入りきらなければ SettingsPanel の中でずれる。"""

    def __init__(self, panel):
        super().__init__()
        self.panel = panel

    def paintEvent(self, ev):
        self.panel.paint_rows(self)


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
    #: キー設定を開く。
    keys_requested = Signal()
    #: 太鼓のキーの音の合図("ka" 選ぶ / "don" 決定)。
    sound_requested = Signal(str)
    #: 曲の一覧・譜面・ジャケットを読み直す。
    reload_requested = Signal()
    #: 段位パネルの画像を選ぶ・選んだ画像を外す(段位を選ぶ画面だけ)。
    plate_requested = Signal()
    plate_cleared = Signal()

    #: かたまりの見出し。
    HEADS = ("画面表示設定", "プレイ設定", "音声設定")
    RELOAD_TEXT = "曲を再読み込み"

    #: 数の設定 (キー, 名前, 下限, 上限, 既定, 単位)。連打秒速は Editor の
    #: 「連打秒速」(roll_speed)と同じ値を共有する。次に譜面を読むときに効く。
    NUMBERS = (("roll_speed", "連打秒速", 1, 100, 45, "打/s"),
               # 自分で叩くときの入力の遅れ(叩いた時刻からこれだけ引いて判定)。
               ("player_input_lag", "InputLagFrame", -200, 200, 0, "ms"),
               # 音に対する譜面の時刻のずれ(＋で音符が遅く来る)。オートにも効く。
               ("player_global_offset", "全体OFFSET", -200, 200, 0, "ms"))

    #: オートとクリアボイスは演奏オプション(play_options)に置く。
    ROWS = (("player_show_jacket", "ジャケット"),
            ("player_show_bg", "背景"),
            ("player_show_lyric", "LYRIC"),
            ("player_show_fps", "FPS表示"),
            ("player_window_mode", "ウィンドウモード"))
    #: 既定が OFF の項目(ほかは ON)。
    DEFAULT_OFF = ("player_show_fps", "player_wasapi_exclusive", "player_window_mode",
                   "player_dan_to_end")
    #: 音量の上に置く切り替え。
    AUDIO_ROWS = (("player_wasapi_exclusive", "WASAPI Exclusive"),)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("diffSettings")
        self.scale = 1.0
        v = QVBoxLayout(self)
        self._v = v
        head = self._head = QHBoxLayout()
        self.lbl_head = QLabel("設定")
        self.lbl_head.setObjectName("setHead")
        head.addWidget(self.lbl_head)
        head.addStretch(1)
        self.btn_close = GlassPill("戻る", "back")
        self.btn_close.clicked.connect(self.closed)
        head.addWidget(self.btn_close)
        v.addLayout(head)
        # 再読み込み / 画面表示 / プレイ / 音声。全部を1枚に並べ、間を空けて
        # 少し強い線と見出しで分ける(行の間は薄い線)。
        self.grid = _SettingGrid()
        self.body = _SettingBody(self)
        box = QVBoxLayout(self.body)
        self._box = box
        box.setSpacing(0)
        box.addLayout(self.grid)
        box.addStretch(1)
        self.area = QScrollArea()
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setFocusPolicy(Qt.NoFocus)
        self.area.setStyleSheet("background: transparent;")
        self.area.setWidget(self.body)
        v.addWidget(self.area, 1)
        self.labels, self.heads = [], []
        self._gap_rows, self._head_rows = [], []
        self.switches = {}
        self.btn_reload = SettingsAction(self.RELOAD_TEXT)
        self.btn_reload.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_reload.clicked.connect(self.reload_requested)
        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.timeout.connect(lambda: self.set_reload_text(""))
        self.grid.addWidget(self.btn_reload, 0, 0, 1, 2)
        # 段位設定。段位の画面で開いたときだけ出す(set_dan)。
        self.dan_head = QLabel("段位設定")
        self.dan_head.setObjectName("setGroup")
        self.lbl_dan_end = QLabel("不合格でも最後まで演奏")
        self.lbl_dan_end.setObjectName("setLabel")
        self.sw_dan_end = self.switches["player_dan_to_end"] = ToggleSwitch()
        self.sw_dan_end.toggled.connect(lambda on: self.changed.emit("player_dan_to_end", on))
        self.labels.append(self.lbl_dan_end)
        self.btn_plate = SettingsAction("")
        self.btn_plate.clicked.connect(self.plate_requested)
        self.btn_plate_off = SettingsAction("選んだ画像を外す")
        self.btn_plate_off.clicked.connect(self.plate_cleared)
        self.grid.addWidget(self.dan_head, 2, 0)
        self.grid.addWidget(self.lbl_dan_end, 3, 0)
        self.grid.addWidget(self.sw_dan_end, 3, 1, Qt.AlignRight | Qt.AlignVCenter)
        self.grid.addWidget(self.btn_plate, 4, 0, 1, 2)
        self.grid.addWidget(self.btn_plate_off, 5, 0, 1, 2)
        self.grid.apart_rows = (5,)
        row = self._add_head(6)
        for i, (key, text) in enumerate(self.ROWS, start=row):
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
        self._art_row = row + len(self.ROWS)
        self.grid.addWidget(self.btn_art, self._art_row, 0, 1, 2)
        self.steppers = {}
        self._number_defaults = {}
        row = self._add_head(self._art_row + 1)
        self.btn_keys = SettingsAction("キー設定")
        self.btn_keys.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_keys.clicked.connect(self.keys_requested)
        self.grid.addWidget(self.btn_keys, row, 0, 1, 2)
        row += 1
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
        # 音量(全体・曲・効果音)。Editor と同じ設定キー。
        from neotja.player.volume import VOLUME_KEYS, VolumeSlider
        self.volume_sliders = {}
        row = self._add_head(row + len(self.NUMBERS) + 1)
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
        for w in self._all_rows():
            w.installEventFilter(self)
        self.pad = PadNav(lambda: [self.btn_close] + self.rows(),
                          self.sound_requested.emit, first=lambda: self.rows()[0])
        self.set_dan("")

    def set_dan(self, name, picked=False, shown=None):
        """段位設定の対象(段位の名前)。"" ならパネル画像の行は出さない。

        shown は段位設定のかたまりを出すか(省くと、名前があるときだけ)。"""
        shown = bool(name) if shown is None else shown
        if not picked and self.btn_plate_off.hasFocus():
            self.btn_plate.setFocus(Qt.OtherFocusReason)
        self.btn_plate.setText("「%s」のパネル画像を選ぶ" % name)
        for w in (self.dan_head, self.lbl_dan_end, self.sw_dan_end):
            w.setVisible(shown)
        self.btn_plate.setVisible(bool(name))
        self.btn_plate_off.setVisible(bool(name) and picked)
        self.grid.gap_rows = tuple(([1] if shown else []) + self._gap_rows)
        self.grid.invalidate()
        self.btn_plate.update()
        self.body.update()

    def _add_head(self, row):
        """間を空けて見出しを置く。次の行の番号を返す。"""
        lbl = QLabel(self.HEADS[len(self.heads)])
        lbl.setObjectName("setGroup")
        self._gap_rows.append(row)
        self._head_rows.append(row + 1)
        self.grid.addWidget(lbl, row + 1, 0)
        self.heads.append(lbl)
        return row + 2

    def _all_rows(self):
        audio = list(self.audio_switches.values())
        return ([self.btn_reload, self.sw_dan_end, self.btn_plate, self.btn_plate_off]
                + [w for w in self.switches.values() if w not in audio + [self.sw_dan_end]]
                + [self.btn_art, self.btn_keys] + list(self.steppers.values()) + [self.btn_calib] + audio
                + list(self.volume_sliders.values()))

    def rows(self):
        """↑↓ で移る順(上から)。出していない行は飛ばす。"""
        return [w for w in self._all_rows() if not w.isHidden()]

    def set_reload_text(self, text, ms=0):
        """再読み込みのボタンの字。ms を渡すと、そのあと元に戻す。"""
        self._reload_timer.stop()
        self.btn_reload.setText(text or self.RELOAD_TEXT)
        self.btn_reload.update()
        if ms:
            self._reload_timer.start(ms)

    def keyPressEvent(self, ev):
        if not self.pad.key(ev):
            super().keyPressEvent(ev)

    def focus_first(self):
        self.pad.stop_editing()
        self.area.verticalScrollBar().setValue(0)
        self.btn_reload.setFocus(Qt.TabFocusReason)

    def eventFilter(self, obj, ev):
        """↑↓ で行を移る、←→ で値を変える(スイッチは ←=OFF / →=ON)。"""
        if ev.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.body.update()      # 選んでいる行の帯
            if ev.type() == QEvent.FocusIn:
                # 上下の見出し・隣の行も見えるように、少し余分にずらす。
                self.area.ensureWidgetVisible(obj, 0, int(70 * self.scale))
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
            if isinstance(obj, SettingsAction) and k in (Qt.Key_Return, Qt.Key_Enter):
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
        self._v.setContentsMargins(0, int(18 * s), 0, int(6 * s))
        self._v.setSpacing(int(6 * s))
        self._head.setContentsMargins(int(38 * s), 0, int(30 * s), 0)
        self._box.setContentsMargins(int(38 * s), 0, int(30 * s), 0)
        self.grid.scale = s
        f = thin_font(30 * s, QFont.Bold)
        self.lbl_head.setFont(f)
        for lbl in self.labels:
            lbl.setFont(thin_font(20 * s, QFont.DemiBold))
        self.btn_close.scale = s
        self.btn_close.setFixedSize(self.btn_close.sizeHint())
        for lbl in self.heads + [self.dan_head]:
            lbl.setFont(thin_font(23 * s, QFont.Bold))
        for b in (self.btn_art, self.btn_keys, self.btn_calib, self.btn_reload, self.btn_plate,
                  self.btn_plate_off):
            b.scale = s
            b.setFixedHeight(int(60 * s))
            b.update()
        for sw in (list(self.switches.values()) + list(self.steppers.values())
                   + list(self.volume_sliders.values())):
            sw.scale = s
            sw.setFixedSize(sw.sizeHint())

    def paintEvent(self, ev):
        """不透明な紺の板(後ろの背景・Play が透けない)。左の縁に細い線。"""
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(31, 31, 31))
        p.setPen(QPen(TOP_EDGE, 1.3))
        p.drawLine(0, 0, 0, self.height())
        p.end()

    def paint_rows(self, body):
        """行の区切りの線と、選んでいる行の帯。"""
        actions = (self.btn_art, self.btn_keys, self.btn_calib, self.btn_reload, self.btn_plate,
                   self.btn_plate_off)
        p = QPainter(body)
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
            if w.hasFocus() and w not in actions and row_of.get(w) in cy:
                top = cy[row_of[w]] - ph / 2.0
                band = QColor(SELECT_COLOR)
                band.setAlpha(30)
                p.fillRect(QRectF(m / 2, top, self.width() - m, ph), band)
                p.fillRect(QRectF(m / 2, top, 3, ph), QColor(SELECT_COLOR))
        btns = {row_of.get(b) for b in actions}
        rows = sorted(cy)
        for a, b in zip(rows, rows[1:]):
            y = int(round((cy[a] + cy[b]) / 2.0))
            if any(a < g < b for g in self.grid.gap_rows):
                p.setPen(strong)
            elif a in btns or b in btns or a in self._head_rows or a == 2:
                continue
            else:
                p.setPen(thin)
            p.drawLine(m, y, self.width() - m, y)
        p.end()


# ----------------------------------------------------------------------
#: 難易度の札の上の線の色。
COURSE_COLOR = {"Easy": "#d9472b", "Normal": "#5c9c34", "Hard": "#2f7f88",
                "Oni": "#c2187a", "Edit": "#6a3fc0"}


class StageCard(CourseCard):
    """難易度選択の札。選んでいるものは上へ伸びて白くなる。

    部品は伸びきった大きさのまま動かさず、中の絵だけを t(0〜1)で変える。"""

    #: 札の高さ(普段・選んだとき)と、選んだときに下へ出る長さ。
    LOW, HIGH, DOWN = 280, 360, 10

    def __init__(self, slot, parent=None):
        super().__init__(slot, parent)
        #: 伸び具合と、白さ(コース以外のボタンへ移っているあいだは薄い)。
        self.t = self.lit = 0.0
        #: 自己ベスト (点, 王冠)。選んでいるあいだだけ、いちばん下に出す。
        self.best = None

    def box(self):
        """いまの札の四角(部品の中での場所)。"""
        s = self.scale
        top = (self.HIGH - self.DOWN - self.LOW) * (1.0 - self.t) * s
        h = (self.LOW + (self.HIGH - self.LOW) * self.t) * s
        return QRectF(0, top, self.width(), h)

    def mousePressEvent(self, ev):
        if not self.box().contains(ev.position()):
            ev.ignore()
            return
        super().mousePressEvent(ev)

    def paintEvent(self, ev):
        from neotja.player import look
        s, t = self.scale, self.t
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = self.box()
        base = QColor(62, 62, 63) if self._hover and self.available else QColor(48, 48, 49)
        ink = look.mix(QColor(225, 225, 226), look.TEXT_ON, self.lit * 2 - 1)     # 薄いときも読めるように
        if not self.available:
            base, ink = QColor(36, 36, 37), QColor(110, 110, 111)
        p.fillRect(r, look.mix(base, look.SELECT, self.lit))
        line = QColor(COURSE_COLOR.get(self.key, "#888"))
        if not self.available:
            line = look.mix(line, QColor(36, 36, 37), 0.65)
        p.fillRect(QRectF(r.left(), r.top(), r.width(), 12 * s), line)
        q = (104 + 26 * t) * s
        mr = QRectF(r.center().x() - q / 2, r.top() + 34 * s, q, q)
        pm = course_mark(self.key)
        p.save()
        if not self.available:
            p.setOpacity(0.3)
        if pm is not None:
            p.drawPixmap(mr, pm, QRectF(pm.rect()))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(FALLBACK_MARK.get(self.key, "#888")))
            p.drawEllipse(mr.center(), q * .4, q * .4)
        p.restore()
        y = mr.bottom()
        name = SLOT_NAMES.get(self.key, self.key)
        for text, px, cy in ((name, 38 + 8 * t, y + 42 * s),
                             (self.level_text(), 34 + 10 * t, y + (96 + 6 * t) * s)):
            f = look.ui_font(px * s)
            w = QFontMetricsF(f).horizontalAdvance(text)
            look.text_at(p, r.center().x() - w / 2, cy, text, px * s, ink)
        if self.best is not None and t > .3:
            from neotja.player.results import paint_crown
            score, crown = "{:,}".format(self.best[0]), self.best[1]
            w = QFontMetricsF(look.ui_font(32 * s)).horizontalAdvance(score)
            cw = 64 * s if crown else 0
            x, cy = r.center().x() - (w + cw) / 2, y + 154 * s
            p.setOpacity((t - .3) / .7)
            if crown:
                paint_crown(p, QRectF(x - 6 * s, cy - 28 * s, 60 * s, 55 * s), crown)
            look.text_at(p, x + cw, cy, score, 32 * s, ink)
        p.end()


class FlatButton(_GlassButton):
    """下の段のボタン(戻る・設定・録画)。選んでいるものは白。"""

    def __init__(self, text, back=False, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.back = back

    def paintEvent(self, ev):
        from neotja.player import look
        s, on = self.scale, self.hasFocus()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        fill = QColor(0x24, 0x50, 0x6a) if self.back else QColor(36, 36, 37)
        if on:
            fill = look.SELECT
        elif self.lit():
            fill = look.mix(fill, QColor(255, 255, 255), .1)
        if self.isDown():
            fill = look.mix(fill, QColor(0, 0, 0), .15)
        p.fillRect(r, fill)
        if not self.back and not on:
            p.setPen(QPen(QColor(110, 110, 111), max(1.0, 2 * s)))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r.adjusted(1, 1, -1, -1))
        ink = look.TEXT_ON if on else QColor(235, 235, 236)
        if not self.isEnabled():
            ink = QColor(110, 110, 111)
        px = 34 * s
        w = QFontMetricsF(look.ui_font(px)).horizontalAdvance(self.text())
        cx, cy = r.center().x(), r.center().y()
        x = cx - w / 2
        if self.back:
            x += 20 * s
            p.setPen(QPen(ink, 6 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            a = x - 40 * s
            p.drawPolyline(QPolygonF([QPointF(a + 14 * s, cy - 16 * s), QPointF(a - 3 * s, cy),
                                      QPointF(a + 14 * s, cy + 16 * s)]))
        look.text_at(p, x, cy, self.text(), px, ink)
        p.end()


#: 読んだ印 {道: (更新時刻, 絵 or None)}。塗るたびに呼ばれるので使い回す。
_ICONS = {}


def option_icon(name):
    """演奏オプションの印(スキンの ModeSymbol)。素材が無ければ None。"""
    path = os.path.join(str(settings_mod.skin_dir()), "ModeSymbol", name + ".png")
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return None
    got = _ICONS.get(path)
    if got is None or got[0] != stamp:
        pm = QPixmap(path)
        got = _ICONS[path] = (stamp, None if pm.isNull() else pm)
    return got[1]


def paint_option_icons(p, x, cy, names, side, k=1.0):
    """演奏オプションの印を横に並べる。素材が無いものは字の札。"""
    from neotja.player import look, play_options
    for name in names:
        pm = option_icon(name)
        if pm is not None:
            p.drawPixmap(QRectF(x, cy - side / 2, side, side), pm, QRectF(pm.rect()))
            x += side + 6 * k
            continue
        text = play_options.icon_text(name)
        w = QFontMetricsF(look.ui_font(24 * k)).horizontalAdvance(text) + 40 * k
        p.fillRect(QRectF(x, cy - 21 * k, w, 42 * k), QColor(232, 232, 233))
        look.text_mid(p, x + w / 2, cy, text, 24 * k, look.TEXT_ON)
        x += w + 12 * k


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
        self._jacket = None
        self._bg = None
        self._video_bg = None
        self._bg_scaled = None
        self.scale = 1.0
        self.setFocusPolicy(Qt.StrongFocus)

        self.btn_back = FlatButton("戻る", True, self)
        self.btn_back.clicked.connect(lambda: self.sound_requested.emit("back"))
        self.btn_back.clicked.connect(self.back_requested)
        self.btn_options = FlatButton("演奏オプション", parent=self)
        self.btn_options.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_options.clicked.connect(self.open_options)
        self.btn_settings = FlatButton("設定", parent=self)
        self.btn_settings.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_settings.clicked.connect(self.toggle_settings)

        self.cards = {}
        for slot in SLOTS:
            c = StageCard(slot, self)
            # 押せるのは譜面にあるコースだけ(無いカードは clicked を出さない)。
            c.clicked.connect(self._card_clicked)
            self.cards[slot] = c
        self.btn_record = FlatButton("録画", parent=self)
        self.btn_record.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_record.clicked.connect(
            lambda: self.current_course() and self.record_requested.emit(self.path, self.current_course()))
        #: 演奏オプションの板。
        from neotja.player.option_panel import OptionPanel
        self.options = OptionPanel(self)
        self.options.sound_requested.connect(self.sound_requested)
        self.options.changed.connect(self._on_option)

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

        #: 札の伸び縮み。
        self._last = 0.0
        self._move = QTimer(self)
        self._move.setTimerType(Qt.PreciseTimer)
        self._move.setInterval(6)
        self._move.timeout.connect(self._tick)
        for b in (self.btn_back, self.btn_options, self.btn_settings, self.btn_record):
            b.installEventFilter(self)

        self.setStyleSheet(self._qss(1.0))

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self._start_move()
        return super().eventFilter(obj, ev)

    def _targets(self, slot):
        """札の (伸び具合, 白さ) の行き先。"""
        if slot != self.selected:
            return 0.0, 0.0
        off = any(b.hasFocus() for b in (self.btn_back, self.btn_options, self.btn_settings, self.btn_record))
        return 1.0, 0.25 if off else 1.0

    def _start_move(self):
        if not self._move.isActive():
            from neotja.player import look
            self._last = time.perf_counter()
            self._move.start(look.tick_ms(self))

    def _tick(self):
        now = time.perf_counter()
        self.step(min(0.05, now - self._last))
        self._last = now

    def step(self, dt, jump=False):
        """札を行き先へ寄せる。jump ならすぐに。"""
        e = 0.0 if jump else math.exp(-18.0 * dt)
        busy = False
        for slot, c in self.cards.items():
            t, lit = self._targets(slot)
            if c.t == t and c.lit == lit:
                continue
            c.t = t + (c.t - t) * e
            c.lit = lit + (c.lit - lit) * e
            if abs(c.t - t) < .004 and abs(c.lit - lit) < .004:
                c.t, c.lit = t, lit
            else:
                busy = True
            c.update()
        if not busy:
            self._move.stop()

    # ------------------------------------------------------------------
    # 曲
    def set_song(self, path):
        self.options.close_panel()
        self.path = path
        info = song_lists.song_info(path)
        self.title = info.get("title", "")
        self.subtitle = info.get("subtitle", "")
        self.levels = dict(info.get("courses") or [])
        # 最初は おに(裏だけなら裏)。おにの枠が空なら、入っている中で難しいもの。
        have = [s for s in SLOTS if self.slot_available(s)]
        self.selected = "Oni" if "Oni" in have else (have[-1] if have else None)
        self._load_art()
        self.settings.set_values(self.cfg)
        self._sync()
        self.step(0, jump=True)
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
    def has_both(self):
        """おに と 裏 の両方があるか(あれば5枚並べる)。"""
        return "Oni" in self.levels and "Edit" in self.levels

    def slots(self):
        """いま並べる枠。"""
        return SLOTS if self.has_both() else SLOTS[:-1]

    def slot_key(self, slot):
        """枠に出すコース。裏しか無い譜面は、おにの枠に裏を出す。"""
        return "Edit" if slot == "Oni" and "Oni" not in self.levels else slot

    def slot_available(self, slot):
        return slot in self.slots() and self.slot_key(slot) in self.levels

    def current_course(self):
        if self.selected is None or not self.slot_available(self.selected):
            return None
        return self.slot_key(self.selected)

    def select_slot(self, slot):
        if slot == "Edit" and not self.has_both():
            slot = "Oni"        # 裏だけの譜面
        if slot in SLOTS and self.slot_available(slot):
            self.selected = slot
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

    #: (道, コース) → (自己ベストの点, 王冠) か None。PlayerHost が入れる。
    best_of = staticmethod(lambda _path, _course: None)

    def showEvent(self, ev):
        super().showEvent(ev)
        self._sync()                # 叩いて戻ってきたら自己ベストが変わっている

    def _sync(self):
        for slot, card in self.cards.items():
            key = self.slot_key(slot)
            card.setVisible(slot in self.slots())
            card.set_state(key, key in self.levels, self.levels.get(key),
                           slot == self.selected)
            card.best = self.best_of(self.path, key) if key in self.levels else None
        ok = self.current_course() is not None
        self.btn_record.setEnabled(ok)
        self._start_move()

    def keyPressEvent(self, ev):
        k = ev.key()
        if k == Qt.Key_F1 and not ev.modifiers():
            if not ev.isAutoRepeat():
                self.toggle_auto()
            return
        if k == Qt.Key_Escape:
            if self.settings_open():
                self.settings.closed.emit()     # 戻る音と、閉じる動き
            elif not self.settings.isVisible():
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
            # おに ⇔ 裏。
            if self.has_both():
                self.sound_requested.emit("ka")
                self.select_slot("Edit" if self.selected == "Oni" else "Oni")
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
        """太鼓のキーでたどる順(見た目の左から、上の段・下の段)。
        コース・戻る・演奏オプション・設定・録画。端まで行ったら反対の端へ。"""
        return ([s for s in SLOTS if self.slot_available(s)]
                + [b for b in (self.btn_back, self.btn_options, self.btn_settings, self.btn_record)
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
        j = (i + MOVE[ev.key()]) % len(items)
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
            self.setFocus(Qt.OtherFocusReason)

    def _on_setting(self, key, value):
        self.cfg[key] = bool(value)
        try:
            self._save_cb()
        except Exception:  # noqa: BLE001
            pass
        if key == "player_show_bg":
            self._layout()
        self.update()

    # ------------------------------------------------------------------
    # 演奏オプション
    def open_options(self):
        from neotja.player import play_options as po
        from neotja.player.option_panel import Item
        self.options.open("演奏オプション", [
            Item(key, name, values, next(i for i, v in enumerate(values)
                                         if v[0] == po.value(self.cfg, key)))
            for key, name, values, _d in po.ITEMS])

    def _on_option(self, key, value):
        self.cfg[key] = value
        try:
            self._save_cb()
        except Exception:  # noqa: BLE001
            pass
        self.update()

    def toggle_auto(self):
        """F1: 板を開かずにオートを切り替える。"""
        from neotja.player import play_options as po
        on = not po.value(self.cfg, "player_auto")
        self.sound_requested.emit("don")
        self._on_option("player_auto", on)
        self.options.set_value("player_auto", on)

    def event(self, ev):
        # F1 は Editor の「打音の ON/OFF」(アプリ全体)なので、先に名乗る。
        if (ev.type() == QEvent.ShortcutOverride and ev.key() == Qt.Key_F1
                and not ev.modifiers()):
            ev.accept()
            return True
        return super().event(ev)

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
        return max(0.55, min(self.width() / BASE_W, self.height() / PANEL_BASE_H))

    def _k(self):
        """1920x1080 の絵の数に掛ける倍率(上の帯のぶんを除いた高さで)。"""
        from neotja.player import look
        return max(0.3, min(self.width() / 1920.0, self.height() / (1080.0 - look.BAND_H)))

    def _left(self):
        """絵の左の端。横に余る窓では真ん中へ寄せる。"""
        return (self.width() - 1920 * self._k()) / 2

    def jacket_rect(self):
        k = self._k()
        return QRectF(self._left() + 110 * k, 48 * k, 360 * k, 360 * k)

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
        k, x = self._k(), self._left() + 110 * self._k()
        from neotja.player import look
        dy = look.BAND_H
        n = len(self.slots())
        cw = (1700 - 20 * (n - 1)) / n
        for slot in self.slots():
            c = self.cards[slot]
            c.scale = k
            c.setGeometry(QRect(int(x), int((550 - dy) * k), int(cw * k), int(360 * k) + 1))
            x += (cw + 20) * k
        x, bw = self._left() + 110 * k, (1700 - 60) / 4.0
        for b in (self.btn_back, self.btn_options, self.btn_settings, self.btn_record):
            b.scale = k
            b.setGeometry(int(x), int((950 - dy) * k), int(bw * k), int(76 * k))
            x += (bw + 20) * k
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
        """背景の絵を、面に合わせて切って暗くしたもの。"""
        if self._bg is None:
            return None
        size = self.size()
        if self._bg_scaled is None or self._bg_scaled.size() != size:
            scaled = self._bg.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x = (scaled.width() - size.width()) // 2
            y = (scaled.height() - size.height()) // 2
            self._bg_scaled = scaled.copy(x, y, size.width(), size.height())
        return self._bg_scaled

    #: 背景の上に載る動かない絵(下の面・ジャケット・曲名)を1枚にしたもの。
    _still = (None, None)
    DIM = QColor(18, 18, 19, 150)

    def paintEvent(self, ev):
        """曲名の縁取りが重いので、1枚に描いたものを使い回す(動画の背景の
        ときは、背景より上だけ)。演奏オプションの印は切り替えるたびに変わるので
        その上に描く。"""
        from neotja.player import look
        look.own_all(self)
        dpr = self.devicePixelRatioF()
        jacket = self._jacket if self.show_jacket() else None
        vid = self._video_bg if self.show_bg() else None
        bg = self._bg_pixmap() if self.show_bg() and vid is None else None
        key = (self.width(), self.height(), dpr, self.title, self.subtitle,
               jacket.cacheKey() if jacket is not None else None, vid is not None,
               bg.cacheKey() if bg is not None else None)
        if self._still[0] != key:
            pm = QPixmap(max(1, round(key[0] * dpr)), max(1, round(key[1] * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(NAVY if vid is None else self.DIM)      # 選曲と同じ黒・動画を暗くする分
            q = QPainter(pm)
            if bg is not None:
                q.drawPixmap(0, 0, bg)
                q.fillRect(self.rect(), self.DIM)
            self._paint_front(q)
            q.end()
            self._still = (key, pm)
        p = QPainter(self)
        w, h = self.width(), self.height()
        if vid is not None:
            from neotja.player.demo_video import draw_cover
            draw_cover(p, w, h, vid)
        p.drawPixmap(0, 0, self._still[1])
        # 効いている演奏オプション(ジャケットの下の端にそろえる)。
        k, jr = self._k(), self.jacket_rect()
        side = 60 * k
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        paint_option_icons(p, jr.right() + 64 * k, jr.bottom() - side / 2,
                           self._badges(), side, k)
        p.end()

    def _badges(self):
        """効いている演奏オプション(演奏画面と同じ印の名前)。"""
        from neotja.player import play_options
        return play_options.icons(self.cfg)

    def _paint_front(self, p):
        from neotja.player import look
        k, left = self._k(), self._left()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        # 下の面(コースとボタンの段)
        y = (580 - look.BAND_H) * k
        p.fillRect(QRectF(0, y, self.width(), self.height() - y), QColor(28, 28, 29, 235))
        jr = self.jacket_rect()
        if self._jacket is not None and self.show_jacket():
            pm = self._jacket
            side = min(pm.width(), pm.height())
            p.drawPixmap(jr, pm, QRectF((pm.width() - side) / 2, (pm.height() - side) / 2,
                                        side, side))
            p.setPen(QPen(QColor(255, 255, 255, 120), 2 * k))
            p.setBrush(Qt.NoBrush)
            p.drawRect(jr)
        else:                   # 絵が無いとき(利用者の指定)
            p.setPen(QPen(QColor(110, 110, 111), 2 * k))
            p.setBrush(QColor(36, 36, 37))
            p.drawRect(jr)
            p.setFont(look.ui_font(44 * k))
            p.setPen(QColor(150, 150, 151))
            p.drawText(jr, Qt.AlignCenter, "No\nImage")
        x = jr.right() + 64 * k
        foot = (60 + 14) * k        # 印の段。印が無いときも空けておく(曲名が動かないように)
        high = jr.height() - foot
        look.draw_song(p, x, jr.top() + high / 2, left + 1810 * k - x, high,
                       self.title, self.subtitle, 120 * k, 38 * k, k)

    @staticmethod
    def _qss(s):
        ui = ui_family()
        px = lambda v: max(8, int(round(v * s)))
        fam = ('font-family: "%s";' % ui) if ui else ""
        return f"""
        QFrame#diffSettings QLabel {{ color: #ffffff; background: transparent; {fam}
                                     font-size: {px(24)}px; font-weight: 600; }}
        QLabel#setHead {{ font-size: {px(30)}px; letter-spacing: 2px; }}
        QFrame#diffSettings QLabel#setLabel {{ font-size: {px(20)}px; }}
        QFrame#diffSettings QLabel#setGroup {{ font-size: {px(23)}px; color: #6fb6f2; }}
        """
