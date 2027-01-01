"""Player の音量(全体・曲・効果音)。

値は Editor と同じ設定のキー(master_volume / preview_volume / sfx_volume)を
そのまま使う。Editor の欄の名前は「マスター」「曲(比率)」「SE(比率)」で、
実際に出る音量は 全体 × 曲 / 全体 × 効果音。

ここにあるのは見た目と操作だけ。値を書き込む・保存する・音へ反映するのは
PlayerHost(set_audio_level)がまとめてやる。

- VolumeSlider: 平らな横棒。左右のドラッグ・ホイール・矢印キーで 0〜100。
- VolumeRows: 名前と横棒の3段(入口の設定・難易度設定・途中メニューで共通)。
"""

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QApplication, QGridLayout,
                               QLabel, QWidget)

from neotja.player.difficulty import (BTN_RADIUS, GLOW, SELECT_COLOR, TOP_EDGE,
                                      paint_glass, thin_font, ui_family)

#: (設定キー, 表記, 既定)。並びはこの順。既定は Editor と同じ。
VOLUME_KEYS = (
    ("master_volume", "全体", 1.0),
    ("preview_volume", "曲", 0.8),
    ("sfx_volume", "効果音", 0.9),
)
DEFAULTS = {k: d for k, _t, d in VOLUME_KEYS}


def level_of(cfg, key):
    """設定の値(0.0〜1.0)。壊れていれば既定。"""
    try:
        v = float(cfg.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        v = DEFAULTS[key]
    return max(0.0, min(1.0, v))


class VolumeSlider(QWidget):
    """0〜100 の横棒。右端に数字。押す・引きずる・ホイール・←→。"""

    valueChanged = Signal(int)

    def __init__(self, parent=None, focusable=True):
        super().__init__(parent)
        self.scale = 1.0
        self._value = 0
        self._drag = False
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFocusPolicy(Qt.StrongFocus if focusable else Qt.NoFocus)

    def value(self):
        return self._value

    def setValue(self, v, emit=False):
        try:
            v = int(round(float(v)))
        except (TypeError, ValueError):
            v = 0
        v = max(0, min(100, v))
        if v == self._value:
            return
        self._value = v
        self.update()
        if emit:
            self.valueChanged.emit(v)

    def sizeHint(self):
        g = GLOW * self.scale
        return QSize(int(190 * self.scale + 2 * g), int(36 * self.scale + 2 * g))

    def inner(self):
        g = GLOW * self.scale
        return QRectF(self.rect()).adjusted(g, g, -g, -g)

    #: 太鼓のキーで直しているあいだ(pad_nav)。
    pad_editing = False

    def pad_step(self, d):
        self.setValue(self._value + 5 * d, emit=True)

    def _track(self):
        r = self.inner()
        s = self.scale
        num_w = 58 * s
        return QRectF(r.left() + 12 * s, r.center().y() - 4 * s,
                      max(10.0, r.width() - num_w - 24 * s), 8 * s)

    def _value_at(self, x):
        t = self._track()
        if t.width() <= 0:
            return self._value
        return round((x - t.left()) / t.width() * 100.0)

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return super().mousePressEvent(ev)
        self._drag = True
        if self.focusPolicy() != Qt.NoFocus:
            self.setFocus(Qt.MouseFocusReason)
        self.setValue(self._value_at(ev.position().x()), emit=True)
        ev.accept()

    def mouseMoveEvent(self, ev):
        if self._drag:
            self.setValue(self._value_at(ev.position().x()), emit=True)
        ev.accept()

    def mouseReleaseEvent(self, ev):
        self._drag = False
        ev.accept()

    def wheelEvent(self, ev):
        # ホイールでは値を変えない(利用者の指定 2026-11-20)。親へ回す。
        ev.ignore()

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Left, Qt.Key_Down):
            self.setValue(self._value - 5, emit=True)
        elif k in (Qt.Key_Right, Qt.Key_Up):
            self.setValue(self._value + 5, emit=True)
        else:
            return super().keyPressEvent(ev)
        ev.accept()

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, ev):
        s = self.scale
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.inner()
        lit = self._hover or self.hasFocus() or self._drag
        p.setPen(QPen(QColor(SELECT_COLOR) if self.hasFocus()
                      else QColor(255, 255, 255, 90 if lit else 55), 1.0 * s))
        fill = QColor(SELECT_COLOR)
        fill.setAlpha(80)
        p.setBrush(fill if self.pad_editing else QColor(29, 29, 29, 150))
        p.drawRoundedRect(r, BTN_RADIUS * s, BTN_RADIUS * s)
        t = self._track()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 46))
        p.drawRect(t)
        fill = QRectF(t.left(), t.top(), t.width() * self._value / 100.0, t.height())
        on = QColor(SELECT_COLOR)
        on.setAlpha(235 if lit else 200)
        p.setBrush(on)
        p.drawRect(fill)
        knob_w, knob_h = 6 * s, 20 * s
        kx = fill.right() - knob_w / 2
        p.setBrush(QColor(255, 255, 255))
        p.drawRect(QRectF(kx, t.center().y() - knob_h / 2, knob_w, knob_h))
        p.setFont(thin_font(21 * s, QFont.Bold))
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(t.right() + 6 * s, r.top(), r.right() - t.right() - 10 * s, r.height()),
                   Qt.AlignRight | Qt.AlignVCenter, str(self._value))
        p.end()


class VolumeRows(QWidget):
    """名前と横棒の3段。changed(設定キー, 0.0〜1.0)。"""

    changed = Signal(str, float)

    def __init__(self, parent=None, focusable=True, label_px=22):
        super().__init__(parent)
        self.scale = 1.0
        self._label_px = label_px
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setColumnStretch(1, 1)
        self.labels = []
        self.sliders = {}
        for i, (key, text, _d) in enumerate(VOLUME_KEYS):
            lbl = QLabel(text)
            lbl.setObjectName("volLabel")
            sl = VolumeSlider(focusable=focusable)
            sl.valueChanged.connect(lambda v, k=key: self.changed.emit(k, v / 100.0))
            self.grid.addWidget(lbl, i, 0)
            self.grid.addWidget(sl, i, 1)
            self.labels.append(lbl)
            self.sliders[key] = sl
        self.apply_scale(1.0)

    def set_values(self, cfg):
        for key, sl in self.sliders.items():
            sl.setValue(level_of(cfg, key) * 100.0)

    def apply_scale(self, s):
        self.scale = s
        self.grid.setHorizontalSpacing(int(18 * s))
        self.grid.setVerticalSpacing(0)
        # 文字の大きさは自分の styleSheet で決める(親の QSS の QLabel の指定に
        # setFont が負けるため)。
        fam = ui_family()
        qss = ("color: #ffffff; background: transparent; font-size: %dpx; font-weight: 700; letter-spacing: 2px;%s"
               % (max(8, int(round(self._label_px * s))),
                  (' font-family: "%s";' % fam) if fam else ""))
        for lbl in self.labels:
            lbl.setFont(thin_font(self._label_px * s, QFont.Bold))
            lbl.setStyleSheet(qss)
        for sl in self.sliders.values():
            sl.scale = s
            sl.setFixedHeight(sl.sizeHint().height())
            sl.setMinimumWidth(int(160 * s))
            sl.update()
