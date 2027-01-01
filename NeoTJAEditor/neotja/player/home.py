"""Player の入口。やることを選ぶ画面。

札を横に並べ、D・K(←・→)で送り、F・J(Enter)で決める。端まで行くと反対側へ
回る。選んだ札だけ白く大きくなり、下にその説明を出す(文は利用者が決めた
2027-01-01)。
"""
import math
import time

from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRect, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from neotja.player import look
from neotja.player.difficulty import DifficultyPage, SettingsPanel

#: (合図, 名前, 説明の行)
ITEMS = (
    ("open", "TJAを直接開く", ("エクスプローラーから .tja ファイルを選んで、すぐに演奏します。",)),
    ("recent", "最近開いた譜面", ("最近開いた譜面を選べます。",)),
    ("saved", "保存済み譜面", ("保存した譜面を選べます。",)),
    ("folder", "フォルダから選ぶ",
     ("追加したフォルダの譜面をジャンルごとに選びます。",
      "他シミュレーターのジャンルも読みこませることが可能です。")),
    ("playlists", "プレイリスト",
     ("好きな譜面をプレイリストに追加し、続けて再生します。",
      "まとめて録画もできます。鑑賞会などに使えます。")),
    ("dans", "段位道場", ("課題曲を通しで演奏して、段位の合格を目指します。",)),
    ("requests", "配信リクエスト", ("視聴者から届いた譜面を、順番に演奏します。",)),
    ("settings", "設定", ("音量や判定、画面の表示を変えます。",)),
    ("back", "ランチャーに戻る", ("NeoTJAPlayerを閉じて、ランチャーに戻ります。",)),
)

#: 札を送る動き。ばねのように、ふわっと動き出して、ゆっくり止まる(利用者の
#: 指定 2027-01-01)。数が小さいほどやわらかい(1枚送るのにおよそ 5/SOFT 秒)。
SOFT = 13.0
#: 札の大きさ(選んだ札・ほかの札)と間。
BIG, SMALL, GAP = (540, 560), (330, 400), 26


class HomePage(QWidget):
    #: 決めた項目の合図(ITEMS の1つ目。"settings" はこの画面の中で開く)。
    chosen = Signal(str)
    sound_requested = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.index = 0
        #: いま真ん中にある位置(動いているあいだは端数。回るので際限なく増減する)。
        self._pos = 0.0
        self._goal = 0
        #: 動いている速さ(枚/秒)。続けて送っても、速さが途切れない。
        self._speed = 0.0
        self._last = 0.0
        self._move = QTimer(self)
        self._move.setTimerType(Qt.PreciseTimer)
        self._move.setInterval(6)
        self._move.timeout.connect(self._on_move)
        # 設定の板。難易度選択のものと同じ部品で、曲ごとの項目だけ出さない。
        self.settings = SettingsPanel(self)
        self.settings.btn_art.hide()
        self.settings.hide()
        self.settings.closed.connect(lambda: self.sound_requested.emit("back"))
        self.settings.closed.connect(self.close_settings)
        self.settings.sound_requested.connect(self.sound_requested)
        self.settings.changed.connect(lambda *_: self.sound_requested.emit("don"))
        self.settings.calibrate_requested.connect(lambda: self.sound_requested.emit("don"))
        self._anim = QPropertyAnimation(self.settings, b"pos", self)
        self._anim.setDuration(100)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_anim_done)
        self._closing = False
        self._style_s = 0.0
        #: 動かない絵(選んでいない札・説明)の作り置き。大きさが変わったら捨てる。
        self._baked, self._baked_for = {}, None

    def reset(self):
        """いちばん初めの項目へ(Player に入ったとき)。"""
        self._move.stop()
        self.index = self._goal = 0
        self._pos = self._speed = 0.0
        self.update()

    # --- 選ぶ ----------------------------------------------------------
    def current(self):
        return ITEMS[self.index][0]

    def move_by(self, n):
        if not n:
            return
        self.sound_requested.emit("ka")
        self._goal += n
        self.index = self._goal % len(ITEMS)
        if not self._move.isActive():
            self._last = time.perf_counter()
            self._move.start(look.tick_ms(self))

    def _on_move(self):
        now = time.perf_counter()
        self.step(min(0.05, now - self._last))
        self._last = now

    def step(self, dt):
        """dt 秒ぶん進める(行き過ぎないばね。刻みの長さで動きは変わらない)。"""
        d = self._pos - self._goal
        k = self._speed + SOFT * d
        e = math.exp(-SOFT * dt)
        self._pos = self._goal + (d + k * dt) * e
        self._speed = (self._speed - SOFT * k * dt) * e
        if abs(self._pos - self._goal) < 0.0015 and abs(self._speed) < 0.03:
            self._pos, self._speed = float(self._goal), 0.0
            self._move.stop()
        self.update()

    def decide(self):
        kind = self.current()
        self.sound_requested.emit("back" if kind == "back" else "don")
        if kind == "settings":
            self.open_settings()
        else:
            self.chosen.emit(kind)

    def keyPressEvent(self, ev):
        key = ev.key()
        if self.settings_open():
            if key == Qt.Key_Escape:
                self.settings.closed.emit()
                return
            super().keyPressEvent(ev)
            return
        if ev.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(ev)
        elif key in (Qt.Key_D, Qt.Key_Left):
            self.move_by(-1)
        elif key in (Qt.Key_K, Qt.Key_Right):
            self.move_by(1)
        elif key in (Qt.Key_F, Qt.Key_J, Qt.Key_Return, Qt.Key_Enter):
            if not ev.isAutoRepeat():
                self.decide()
        else:
            super().keyPressEvent(ev)

    # --- マウス ----------------------------------------------------------
    def card_at(self, pos):
        """その場所の札(真ん中から何枚目か)。無ければ None。"""
        for off, path in self._cards():
            if path.contains(pos):
                return int(round(off))
        return None

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return
        if self.settings_open():
            self.settings.closed.emit()
            return
        off = self.card_at(ev.position())
        if off == 0:
            self.decide()
        elif off is not None:
            self.move_by(off)

    def mouseMoveEvent(self, ev):
        on = not self.settings_open() and self.card_at(ev.position()) is not None
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

    def wheelEvent(self, ev):
        d = ev.angleDelta().y() or ev.angleDelta().x()
        if d and not self.settings_open():
            self.move_by(-1 if d > 0 else 1)
        ev.accept()

    # --- 設定 ------------------------------------------------------------
    def settings_open(self):
        return self.settings.isVisible() and not self._closing

    def _settings_rect(self):
        w = int(min(self.width() * 0.4, 480 * self._style_s))
        return QRect(self.width() - w, 0, w, self.height())

    def open_settings(self):
        self._scale_settings()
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
            self._closing = False
            self.settings.hide()
            self.setFocus(Qt.OtherFocusReason)

    def _scale_settings(self):
        """設定の板の大きさ(難易度選択と同じ 1600x900 の数で作ってある)。"""
        s = max(0.55, min(self.width() / 1600.0, self.height() / 830.0))
        if abs(s - self._style_s) > 0.001:
            self._style_s = s
            self.setStyleSheet(DifficultyPage._qss(s))
            self.settings.apply_scale(s)

    def hideEvent(self, ev):
        self._anim.stop()
        self._closing = False
        self.settings.hide()
        super().hideEvent(ev)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.settings.isVisible():
            self._scale_settings()
            self.settings.setGeometry(self._settings_rect())

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.FontChange:
            self._baked_for = None
            self.update()

    # --- 描く ------------------------------------------------------------
    def _s(self):
        return max(0.3, min(self.width() / 1920.0,
                            self.height() / float(1080 - look.BAND_H)))

    def _geometry(self, off):
        """真ん中から off 枚目の札 (x, y, w, h, 選ばれ具合 0〜1)。"""
        s = self._s()
        a = abs(off)
        t = max(0.0, 1.0 - a)
        w = SMALL[0] + (BIG[0] - SMALL[0]) * t
        h = SMALL[1] + (BIG[1] - SMALL[1]) * t
        near = BIG[0] / 2 + GAP + SMALL[0] / 2
        d = near * a if a <= 1 else near + (a - 1) * (SMALL[0] + GAP)
        cx = self.width() / 2 + (d if off > 0 else -d) * s
        # 1080 の絵での札の中心 452 から、上の帯のぶんを引く。
        cy = self.height() / 2 + (452 - look.BAND_H - (1080 - look.BAND_H) / 2) * s
        return cx - w * s / 2, cy - h * s / 2, w * s, h * s, t

    def _cards(self):
        """(真ん中からの枚数, 札の形)。"""
        n = len(ITEMS)
        out = []
        for i in range(n):
            off = (i - self._pos + n / 2.0) % n - n / 2.0
            x, y, w, h, _t = self._geometry(off)
            out.append((off, look.slanted(x, y, w, h)))
        return out

    def _bake(self, key, w, h, draw):
        """key の絵(w x h)。無ければ draw(p) で1回だけ描く。"""
        pm = self._baked.get(key)
        if pm is None:
            r = self.devicePixelRatioF()
            pm = QPixmap(math.ceil(w * r), math.ceil(h * r))
            pm.setDevicePixelRatio(r)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            draw(q)
            q.end()
            self._baked[key] = pm
        return pm

    def _draw_card(self, p, i, x, y, w, h, t, moving=False):
        s, (kind, name, _desc) = self._s(), ITEMS[i]
        p.fillPath(look.slanted(x, y, w, h), look.mix(look.CARD, look.SELECT, t))
        ink = look.mix(look.TEXT, look.TEXT_ON, t)
        look.draw_icon(p, kind, x + w / 2, y + h * .40, (68 + 44 * t) * s, ink)
        (look.text_mid_moving if moving else look.text_mid)(
            p, x + w / 2 - 8 * s, y + h * .77, name, (36 + 20 * t) * s, ink, w - 70 * s)

    def paintEvent(self, ev):
        look.own_all(self)
        dpr = self.devicePixelRatioF()
        if self._baked_for != (self.size(), dpr):
            self._baked, self._baked_for = {}, (self.size(), dpr)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), look.BASE)
        s, n = self._s(), len(ITEMS)
        for i in range(n):
            off = (i - self._pos + n / 2.0) % n - n / 2.0
            x, y, w, h, t = self._geometry(off)
            if x > self.width() or x + w < -40 * s:
                continue
            if t > 0:
                self._draw_card(p, i, x, y, w, h, t, self._move.isActive())
                continue
            # 選んでいない札は、どこにあっても同じ絵。画素にそろえて貼る。
            m = math.ceil(h * look.SLANT / 2) + 2
            px, py = (math.floor(v * dpr) / dpr for v in (x, y))
            fy = y - py
            pm = self._bake(("card", i), w + 2 * m, h + 4,
                            lambda q: self._draw_card(q, i, m, 2 + fy, w, h, 0.0))
            p.drawPixmap(QPointF(round(x * dpr) / dpr - m, py - 2), pm)
        # 説明は、いちばん真ん中に近い札のもの。離れるほど薄くして入れ替える。
        near = int(round(self._pos))
        lines = ITEMS[near % n][2]
        p.setOpacity(max(0.0, 1.0 - 2.0 * abs(self._pos - near)))
        mid = self.height() / 2 + (880 - look.BAND_H - (1080 - look.BAND_H) / 2) * s
        dh = 66 * s * len(lines)
        top = math.floor((mid - dh / 2) * dpr) / dpr
        pm = self._bake(("text", near % n), self.width(), dh + 2, lambda q: [
            look.text_mid(q, self.width() / 2,
                          mid - top + (j - (len(lines) - 1) / 2) * 66 * s,
                          line, 42 * s, look.SELECT, self.width() - 120 * s)
            for j, line in enumerate(lines)])
        p.drawPixmap(QPointF(0, top), pm)
        p.end()
