"""キー設定。上に太鼓、下に4か所の札(1か所に MAX 個まで)。

D・K(←・→)で移り、F・J(Enter)で決める。「＋」で決めると次に押したキーが入り、
キーの上で決めるとそのキーが消える。ほかの場所で使っているキーは、そこから移る。
"""
from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from neotja.player import key_config as kc
from neotja.player import look
from neotja.player.pad_nav import DECIDE, MOVE

KA, DON = QColor("#3fb3d6"), QColor("#f0492f")
COLORS = (KA, DON, DON, KA)
WAIT = QColor("#1f6bd0")
#: 太鼓の中心・縁の外・縁の内(1920x1080 の絵での数)。
DRUM, OUT, IN = (960, 328), 205, 142


class KeyPage(QWidget):
    sound_requested = Signal(str)
    #: 割り当てが変わった(新しい割り当て)。
    changed = Signal(list)
    closed = Signal()

    def __init__(self, cfg, parent):
        super().__init__(parent)
        self.cfg = cfg
        self.setFocusPolicy(Qt.StrongFocus)
        self.pads = kc.default()
        #: 選んでいる所。(場所, 何番目) か ("reset",) か ("back",)。
        self.at = (0, 0)
        self.waiting = False
        self._held = False
        self._back_to = None
        self._show = 1.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(110)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.hide()

    # --- 開く・閉じる ---------------------------------------------------
    def open(self, back_to=None):
        self.pads = kc.load(self.cfg)
        self.at, self.waiting, self._held = (0, 0), False, False
        self._back_to = back_to
        self.setGeometry(self.parentWidget().rect())
        self._show = 0.0
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        self._anim.start()

    def drop(self):
        """すぐに片付ける(画面が替わるとき)。"""
        if self.isHidden():
            return
        self._anim.stop()
        self.waiting = False
        self._back_to = None
        self.hide()
        self.closed.emit()

    def leave(self):
        back = self._back_to
        self.sound_requested.emit("back")
        self.drop()
        try:
            if back is not None and back.isVisible():
                back.setFocus(Qt.OtherFocusReason)
        except RuntimeError:            # 開いているあいだに消えた部品
            pass

    def _on_anim(self, v):
        self._show = float(v)
        self.update()

    # --- 選ぶ ----------------------------------------------------------
    def spots(self):
        """D・K でたどる順。"""
        out = [(i, j) for i, keys in enumerate(self.pads)
               for j in range(min(kc.MAX, len(keys) + 1))]
        return out + [("reset",), ("back",)]

    def _go(self, at):
        if at != self.at and at in self.spots():
            self.at = at
            self.sound_requested.emit("ka")
            self.update()

    def move(self, d):
        spots = self.spots()
        self._go(spots[(spots.index(self.at) + d) % len(spots)])

    def move_row(self, d):
        """↑・↓。"""
        if len(self.at) == 1:
            if d < 0:
                i = 1 if self.at == ("reset",) else 2
                self._go((i, min(2, len(self.pads[i]))))
            return
        i, j = self.at
        if (i, j + 2 * d) in self.spots():
            self._go((i, j + 2 * d))
        elif d > 0:
            self._go(("reset",) if i < 2 else ("back",))

    def decide(self):
        if self.at == ("back",):
            self.leave()
            return
        self.sound_requested.emit("don")
        if self.at == ("reset",):
            self._set(kc.default())
        elif self.at[1] < len(self.pads[self.at[0]]):
            i, j = self.at
            self._set([[k for n, k in enumerate(p) if (m, n) != (i, j)]
                       for m, p in enumerate(self.pads)])
        else:
            self.waiting = True
        self.update()

    def _set(self, pads):
        if pads != self.pads:
            self.pads = pads
            self.changed.emit([list(p) for p in pads])
        self.update()

    def _take(self, code):
        """キー待ちのあいだに押されたキー。"""
        if not kc.allowed(code):
            self.sound_requested.emit("error")
            return
        self.waiting = False
        self._held = True
        i = self.at[0]
        self._set(kc.add(self.pads, i, code))
        self.at = (i, min(len(self.pads[i]), kc.MAX - 1))
        self.sound_requested.emit("don")

    def raw_key(self, _code):
        """キー待ちのあいだは、読み替えずに押したキーのまま受ける。"""
        return self.waiting

    def event(self, ev):
        # F2・F3 などはアプリ全体のショートカットなので、先に名乗る。
        if ev.type() == QEvent.ShortcutOverride and not ev.modifiers():
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        k, again = ev.key(), ev.isAutoRepeat()
        ev.accept()
        if self.waiting:
            if again:
                return
            if k == Qt.Key_Escape:
                self.waiting = False
                self.sound_requested.emit("back")
                self.update()
            else:
                self._take(kc.code_of(ev))
            return
        if again and self._held:        # いま入れたキーを押し続けている
            return
        self._held = False
        if ev.modifiers() & ~Qt.KeypadModifier:
            return
        if k in MOVE or k in (Qt.Key_Left, Qt.Key_Right):
            self.move(MOVE.get(k) or (1 if k == Qt.Key_Right else -1))
        elif k in (Qt.Key_Up, Qt.Key_Down):
            self.move_row(1 if k == Qt.Key_Down else -1)
        elif again:
            return
        elif k in DECIDE or k in (Qt.Key_Return, Qt.Key_Enter):
            self.decide()
        elif k == Qt.Key_Escape:
            self.leave()

    def keyReleaseEvent(self, ev):
        ev.accept()

    def focusNextPrevChild(self, _next):
        return False                    # Tab も割り当てられるように

    def mousePressEvent(self, ev):
        ev.accept()
        s, ox = self._fit()
        x, y = (ev.position().x() - ox) / s, ev.position().y() / s + look.BAND_H
        hit = next((a for a in self.spots() if self.rect_of(a).contains(x, y)), None)
        if self.waiting:
            self.waiting = False
            self.update()
        if hit is not None:
            self.at = hit
            self.decide()

    def wheelEvent(self, ev):
        ev.accept()

    # --- 絵 ------------------------------------------------------------
    def _fit(self):
        s = max(0.3, min(self.width() / 1920.0, self.height() / float(1080 - look.BAND_H)))
        return s, (self.width() - 1920 * s) / 2

    def rect_of(self, at):
        if at == ("reset",):
            return QRectF(500, 930, 440, 72)
        if at == ("back",):
            return QRectF(980, 930, 440, 72)
        i, j = at
        return QRectF(155 + i * 410 + 24 + (j % 2) * 173, 642 + (j // 2) * 110, 159, 96)

    @staticmethod
    def _drum(i):
        """太鼓の i 番目の場所の形。左右で鏡写し。"""
        cx, cy = DRUM
        side = -1 if i < 2 else 1

        def half(r):
            path = QPainterPath()
            path.addEllipse(QPointF(cx, cy), r, r)
            cut = QPainterPath()
            cut.addRect(QRectF(cx - r - 9 if side < 0 else cx + 5, cy - r - 4, r + 4, 2 * r + 8))
            out = path.intersected(cut)
            out.closeSubpath()          # 閉じないと、真ん中の縦の縁だけ線が出ない
            return out
        if i in (1, 2):
            return half(IN - 9)
        hole = QPainterPath()
        hole.addEllipse(QPointF(cx, cy), IN, IN)
        out = half(OUT).subtracted(hole)
        out.closeSubpath()
        return out

    def paintEvent(self, _ev):
        s, ox = self._fit()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self._show)
        p.fillRect(self.rect(), look.BASE)
        p.translate(ox, -look.BAND_H * s)
        p.scale(s, s)
        on = self.at[0] if len(self.at) == 2 else None
        for i in range(4):
            c = COLORS[i]
            p.setBrush(c if i == on else look.mix(look.BASE, c, .3))
            p.setPen(QPen(QColor(255, 255, 255), 5) if i == on else Qt.NoPen)
            p.drawPath(self._drum(i))
        white = QColor(240, 240, 240)
        for i, keys in enumerate(self.pads):
            r = QRectF(155 + i * 410, 560, 380, 318)
            p.fillRect(r, look.PLANE)
            p.fillRect(QRectF(r.x(), r.y(), r.width(), 10), COLORS[i])
            look.text_mid(p, r.center().x(), 605, kc.NAMES[i], 28, white)
            for j in range(min(kc.MAX, len(keys) + 1)):
                self._slot(p, (i, j), kc.text_of(keys[j]) if j < len(keys) else None)
        for at, text in ((("reset",), "初期設定に戻す"), (("back",), "戻る")):
            r, lit = self.rect_of(at), self.at == at
            p.setPen(QPen(QColor(161, 161, 161), 1.5))
            p.setBrush(look.SELECT if lit else QColor("#22506b") if at == ("back",)
                       else QColor(31, 31, 31))
            p.drawRect(r)
            look.text_mid(p, r.center().x(), r.center().y(), text, 27,
                          look.TEXT_ON if lit else white)
        p.end()

    def _slot(self, p, at, text):
        r, lit = self.rect_of(at), self.at == at
        pen = QPen(look.SELECT if lit else QColor(119, 119, 119) if text else QColor(96, 96, 97), 2)
        if text is None and not lit:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(look.SELECT if lit else QColor(31, 31, 32) if text else Qt.NoBrush)
        p.drawRoundedRect(r, 10, 10)
        c = r.center()
        if text is None and lit and self.waiting:
            look.text_mid(p, c.x(), c.y(), "キーを押す", 25, WAIT)
        elif text is None:
            look.draw_icon(p, "add", c.x(), c.y(), 15,
                           look.TEXT_ON if lit else QColor(150, 150, 150))
        else:
            look.text_mid(p, c.x(), c.y(), text, 46 if len(text) < 3 else 30,
                          look.TEXT_ON if lit else QColor(240, 240, 240), width=r.width() - 52)
            if lit:
                look.draw_icon(p, "close", r.right() - 17, r.y() + 17, 10, QColor("#c9331c"))
