"""段位を作る画面。並びは段位を選ぶ画面と同じで、その場で書き換える。

D・K(←・→)で所を移り、F・J(Enter)で決める。段位・条件の種類・数は、決めると
「直しているあいだ」に入り、D・K で替えて、もう一度決めると終わる。
中身は dan_make.Draft、絵は dan_view と同じ部品で描く。
"""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLineEdit, QWidget

from neotja.player import dan_view as V
from neotja.player import look
from neotja.player.dan import RANKS
from neotja.player.dan_make import EXAMS, SONGS, Draft
from neotja.player.dan_page import DECIDE, MOVE
from neotja.player.results import _kantei, _skin_pm

INK, GREY, LINE = "#121213", "#cfcfd0", QColor(92, 92, 94)
#: 右の板・曲の行・条件の行の置き方(1920x1080 の数)。
PANEL = QRectF(430, 322, 1440, 648)
LEFT, WIDE = 450, 1400
SONG_Y, EXAM_Y = (342, 90), (650, 106)
BUTTONS = (("try", "試しに演奏"), ("save", "保存"), ("cancel", "やめる"))


class DanMakePage(QWidget):
    sound_requested = Signal(str)
    #: 曲を選びに行く(何曲目か)。
    song_requested = Signal(int)
    #: "plate" / "try" / "save" / "cancel"。
    picked = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.draft = Draft()
        #: 保存してあるときの中身(違えば、やめるときに聞き直す)。
        self._saved = ""
        self.at = ("song", 0)
        #: 直しているあいだか / 直す前の中身 / 続けて送った回数 / 打っている数字
        #: (打っていなければ None。決めるまで中身には入れない)。
        self.editing = False
        self._before = None
        self._run = 0
        self._typed = None
        #: 条件の種類で「外す」を出しているか / 「やめる」をもう一度待っているか。
        self._off = self._sure = False
        self._rects = {}
        self._plate = None
        self.box = QLineEdit(self)
        self.box.setMaxLength(60)
        self.box.hide()
        self.box.returnPressed.connect(self._end_text)
        self.box.editingFinished.connect(self._end_text)

    # --- 中身 ------------------------------------------------------------
    def set_draft(self, draft):
        self.draft = draft
        self._saved = repr(draft)
        self.editing = self._off = self._sure = False
        self.box.hide()
        self.at = ("song", next((i for i, s in enumerate(draft.songs) if s is None), 0))
        self.set_plate(draft.plate)

    def set_plate(self, path):
        self.draft.plate = path
        self._plate = QPixmap(path) if path else None
        self.update()

    def dirty(self):
        return repr(self.draft) != self._saved

    def mark_saved(self):
        self._saved = repr(self.draft)

    def go_to(self, item):
        self._finish()
        self.at = item
        self.update()

    def items(self):
        """たどる順。"""
        out = [("rank",), ("caption",)]
        for i, s in enumerate(self.draft.songs):
            out += [("song", i)] + ([("hide", i)] if s else [])
        out += [("lim", -1, 0, 0), ("lim", -1, 0, 1)]
        for j, e in enumerate(self.draft.exams):
            out += [("kind", j), ("per", j)]
            out += [("lim", j, k, w) for k in range(len(e.limits)) for w in (0, 1)]
        if len(self.draft.exams) < EXAMS:
            out.append(("add",))
        return out + [("plate",)] + [(k,) for k, _t in BUTTONS]

    # --- 動かす ----------------------------------------------------------
    def move(self, n, repeat=False):
        if self.editing:
            self._run = self._run + 1 if repeat else 0
            self._turn(n)
            return
        items = self.items()
        i = items.index(self.at) if self.at in items else 0
        self._go(items[(i + n) % len(items)])

    def _go(self, item):
        if item == self.at:
            return
        self.at = item
        self._typed, self._sure = None, False
        self.sound_requested.emit("ka")
        self.update()

    def move_row(self, way):
        """↑・↓。近い所にある部品へ。"""
        here = self._rects.get(self.at)
        if here is None or self.editing:
            return
        best = None
        for item, r in self._rects.items():
            dy = (r.center().y() - here.center().y()) * way
            if dy > 12:
                score = dy + abs(r.center().x() - here.center().x()) * .35
                if best is None or score < best[0]:
                    best = score, item
        if best:
            self._go(best[1])

    def _turn(self, n):
        d, kind = self.draft, self.at[0]
        if kind == "rank":
            d.rank = RANKS[(RANKS.index(d.rank) + n) % len(RANKS)]
        elif kind == "kind":
            j = self.at[1]
            kinds = d.free_kinds(d.exams[j].kind)
            k = kinds.index(d.exams[j].kind)
            if self._off:               # 「外す」は並びの端にある
                self._off = False
                if (k != 0) if n > 0 else (k != len(kinds) - 1):
                    d.turn_kind(j, n)
            elif (k == len(kinds) - 1) if n > 0 else (k == 0):
                self._off = True
            else:
                d.turn_kind(j, n)
        else:
            self._put_typed()
            v = self._value()
            step = (1 if self._run < 8 else 5 if self._run < 24 else 10 if self._run < 50 else 50)
            if self._kind_of_lim() == "Score":
                step *= 1000
            v = v + n * step
            if step > 1:                # 速く送るあいだは、きりのよい数にそろえる
                v = round(v / step) * step
            self._set_value(v)
        self.sound_requested.emit("ka")
        self.update()

    def _kind_of_lim(self):
        return "Gauge" if self.at[1] < 0 else self.draft.exams[self.at[1]].kind

    def _value(self):
        _n, j, k, w = self.at
        return (self.draft.gauge if j < 0 else self.draft.exams[j].limits[k])[w]

    def _set_value(self, v):
        _n, j, k, w = self.at
        self.draft.set_limit(j, k, w, v)

    def _finish(self):
        """直し終える。"""
        if not self.editing:
            return
        self._put_typed()
        self.editing = False
        if self._off:
            self._off = False
            j = self.at[1]
            del self.draft.exams[j]
            self.at = ("kind", j) if j < len(self.draft.exams) else ("add",)
        self.update()

    def _revert(self):
        import copy
        self.draft.rank, self.draft.gauge = self._before[0], self._before[1]
        self.draft.exams = copy.copy(self._before[2])
        self.editing = self._off = False
        self._typed = None
        self.update()

    def decide(self):
        kind = self.at[0]
        if self.editing:
            self.sound_requested.emit("don")
            self._finish()
            return
        if kind == "cancel":
            self.leave()
            return
        self.sound_requested.emit("don")
        d = self.draft
        if kind in ("rank", "kind", "lim"):
            self._before = (d.rank, d.gauge, list(d.exams))
            self.editing, self._run = True, 0
        elif kind == "song":
            self.song_requested.emit(self.at[1])
        elif kind == "hide":
            s = d.songs[self.at[1]]
            s.hidden = not s.hidden
        elif kind == "per":
            d.turn_per_song(self.at[1])
        elif kind == "add":
            if d.add_exam():
                self.at = ("kind", len(d.exams) - 1)
        elif kind == "caption":
            self._begin_text()
        else:
            self.picked.emit(kind)
        self.update()

    def leave(self):
        """やめる。保存していないことがあれば、もう一度押すまで待つ。"""
        if self.dirty() and not self._sure:
            self._finish()
            self.at, self._sure = ("cancel",), True
            self.sound_requested.emit("error")
            self.update()
            return
        self.sound_requested.emit("back")
        self.picked.emit("cancel")

    # --- 段位タイトル ------------------------------------------------------
    def _begin_text(self):
        s = self._s()
        r = self._map(QRectF(1180, V.CAPTION[1] - 24, 690, 48))
        self.box.setGeometry(r.toRect())
        f = look.song_font(max(11, 26 * s))
        self.box.setStyleSheet(
            'QLineEdit { background: #f0f0f1; color: #121213; border: 3px solid #0c0c0d;'
            ' border-radius: %dpx; padding: 0 %dpx; font-family: "%s"; font-size: %dpx; }'
            % (int(23 * s), int(18 * s), f.family(), f.pixelSize()))
        self.box.setText(self.draft.caption)
        self.box.show()
        self.box.setFocus(Qt.OtherFocusReason)
        self.box.selectAll()

    def _end_text(self):
        if self.box.isHidden():
            return
        self.draft.caption = self.box.text().strip()
        self.box.hide()
        self.setFocus(Qt.OtherFocusReason)
        self.update()

    # --- キーとマウス -------------------------------------------------------
    def keyPressEvent(self, ev):
        k = ev.key()
        if not self.box.isHidden():
            if k == Qt.Key_Escape:          # 書いた字は捨てる
                self.box.setText(self.draft.caption)
                self._end_text()
            ev.accept()
            return
        if ev.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(ev)
            return
        if k in MOVE:
            self.move(MOVE[k], ev.isAutoRepeat())
        elif k in (Qt.Key_Up, Qt.Key_Down):
            if self.editing:
                self.move(1 if k == Qt.Key_Up else -1, ev.isAutoRepeat())
            else:
                self.move_row(1 if k == Qt.Key_Down else -1)
        elif k in DECIDE:
            if not ev.isAutoRepeat():
                self.decide()
        elif k == Qt.Key_Escape:
            if self.editing:
                self.sound_requested.emit("back")
                self._revert()
            elif not ev.isAutoRepeat():
                self.leave()
        elif self.at[0] == "lim" and (Qt.Key_0 <= k <= Qt.Key_9 or k == Qt.Key_Backspace):
            self._type("" if k == Qt.Key_Backspace else chr(k))
        elif k == Qt.Key_Delete and self.at[0] in ("kind", "per", "lim") and self.at[1:2] != (-1,):
            self.sound_requested.emit("don")
            self.at = ("kind", self.at[1])
            self.editing = self._off = True
            self._finish()
        else:
            super().keyPressEvent(ev)
            return
        ev.accept()

    def raw_key(self, code):
        """数を打つ所では、数字を太鼓のキーに割り当てていても数字のまま受ける。"""
        k = code & 0x1fffffff
        return self.at[0] == "lim" and (Qt.Key_0 <= k <= Qt.Key_9 or k == Qt.Key_Backspace)

    def _type(self, ch):
        """数字を打つ。Backspace は、まず今の数を消して空にする。"""
        if not self.editing:
            self.decide()
        now = self._typed or ""
        self._typed = now[:-1] if not ch else (now + ch).lstrip("0")[:7] or "0"
        self.update()

    def _put_typed(self):
        """打った数字を入れる。空のままなら、前の数に戻る。"""
        text, self._typed = self._typed, None
        if text:
            self._set_value(int(text))

    def _s(self):
        return max(0.3, min(self.width() / 1920.0, self.height() / float(1080 - look.BAND_H)))

    def _map(self, r):
        s = self._s()
        ox = (self.width() - 1920 * s) / 2
        return QRectF(ox + r.x() * s, (r.y() - look.BAND_H) * s, r.width() * s, r.height() * s)

    def _hit(self, pos):
        s = self._s()
        x = (pos.x() - (self.width() - 1920 * s) / 2) / s
        y = pos.y() / s + look.BAND_H
        # 小さいものが上に載っている(曲の行の中の「曲名を隠す」など)。
        hits = [(r.width() * r.height(), item, x, r) for item, r in self._rects.items()
                if r.contains(x, y)]
        return min(hits, key=lambda h: h[0]) if hits else None

    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return
        self._end_text()
        self.setFocus(Qt.MouseFocusReason)
        got = self._hit(ev.position())
        if got is None:
            self._finish()
            return
        _a, item, x, r = got
        if self.editing and item == self.at and item[0] != "rank":
            # 直しているもの: 左の端で戻す、右の端で進める、間は決める。
            if x < r.x() + r.width() * .3 or x > r.right() - 40:
                self._run = 0
                self._turn(1 if x > r.center().x() else -1)
            else:
                self.decide()
            return
        self._finish()
        if item[0] == "rank":
            s = self._s()
            y = ev.position().y() / s + look.BAND_H
            i = next((i for i, t in self._tabs if t.contains(x, y)), None)
            self.at = item
            if i is not None:
                self.draft.rank = RANKS[i]
                self.sound_requested.emit("don")
            self.update()
            return
        if item in self.items():
            self._sure = self._sure and item == self.at
            self.at = item
            self.decide()

    def wheelEvent(self, ev):
        got, n = self._hit(ev.position()), 1 if ev.angleDelta().y() > 0 else -1
        if got and ev.angleDelta().y() and got[1] == self.at and self.editing:
            self._run = 0
            self._turn(n if got[1][0] == "lim" else -n)
        ev.accept()

    # --- 描く ------------------------------------------------------------
    def paintEvent(self, _ev):
        look.own_all(self)
        s = self._s()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)
        p.fillRect(self.rect(), look.BASE)
        p.translate((self.width() - 1920 * s) / 2, -look.BAND_H * s)
        p.scale(s, s)
        self._rects = {}
        self._paint_rank(p)
        V._round(p, PANEL, look.PLANE, 18)
        for i in range(SONGS):
            self._paint_song(p, i)
        self._paint_caption(p)
        look.text_at(p, LEFT + 6, 629, "合格条件", 26, QColor("#ffffff"), font=look.song_font)
        y, step = EXAM_Y
        self._paint_exam(p, QRectF(LEFT, y, 322, 102), -1)
        for j in range(EXAMS):
            r = QRectF(LEFT + 340, y + j * step, WIDE - 340, 102)
            if j < len(self.draft.exams):
                self._paint_exam(p, r, j)
            elif j == len(self.draft.exams):
                self._paint_add(p, r)
        w = (PANEL.width() - 36) / 3
        for k, (key, text) in enumerate(BUTTONS):
            if key == "cancel" and self._sure:
                text = "保存せずにやめる"
            self._button(p, (key,), QRectF(PANEL.x() + k * (w + 18), 990, w, 58), text)
        p.end()

    def _on(self, item):
        return item == self.at

    def _button(self, p, item, r, text):
        self._rects[item] = r
        on = self._on(item)
        p.setPen(QPen(QColor("#a0a0a2"), 2))
        p.setBrush(look.SELECT if on else QColor(28, 28, 29))
        p.drawRect(r)
        look.text_mid(p, r.center().x(), r.center().y(), text, 29,
                      look.TEXT_ON if on else QColor("#ffffff"))

    def _paint_rank(self, p):
        d = self.draft
        art = {"plates": _skin_pm("Dan_Select_Plate.png"), "seals": None}
        self._tabs = V.paint_tabs(p, list(RANKS), RANKS.index(d.rank), [None] * len(RANKS), art)
        on = self._tabs[RANKS.index(d.rank)][1]
        whole = QRectF(self._tabs[0][1].x(), V.TAB_Y, self._tabs[-1][1].right()
                       - self._tabs[0][1].x(), V.TAB_H + 14)
        self._rects[("rank",)] = whole
        if self._on(("rank",)):
            if self.editing:
                for x, t, way in ((on.x() - 8, "◀", 1), (on.right() + 8, "▶", 0)):
                    look.text_at(p, x, on.center().y(), t, 34, QColor("#ffffff"), right=bool(way))
            else:
                p.setPen(QPen(look.SELECT, 4))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(whole.adjusted(-12, -8, 12, 6), 14, 14)
        r = QRectF(107.5, 322, 225, 513)
        if self._plate is not None and not self._plate.isNull():
            pm = self._plate
            k = min(r.width() / pm.width(), r.height() / pm.height())
            w, h = pm.width() * k, pm.height() * k
            p.drawPixmap(QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h), pm,
                         QRectF(pm.rect()))
        else:
            V.paint_plate(p, r, d.rank)
        self._button(p, ("plate",), QRectF(70, 870, 300, 52), "パネル画像")

    def _paint_song(self, p, i):
        top, step = SONG_Y
        r = QRectF(LEFT, top + i * step, WIDE, 82)
        item, song = ("song", i), self.draft.songs[i]
        on, cy = self._on(item), r.center().y()
        self._rects[item] = r
        if song is None:
            V._round(p, r, look.SELECT if on else QColor(54, 54, 55), 14)
            V._order(p, LEFT + 56, cy, i, 31)
            _kantei(p, LEFT + 150, cy, "＋ 曲を選ぶ", 34, 0 if on else 6, INK if on else GREY)
            return
        room = WIDE - 486
        if not i:                       # 段位タイトルのブロックの手前まで
            left = V.caption_box(self.draft.caption or "段位タイトル", *V.CAPTION)[0].x()
            room = min(room, left - 20 - (LEFT + 236))
        V._song_row(p, song, i, LEFT, r.y(), WIDE, room, show=True)
        if on:
            p.setPen(QPen(look.SELECT, 5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(2, 2, -2, -2), 13, 13)
        item = ("hide", i)
        b = QRectF(r.right() - 232, r.y() + 37, 214, 38)
        self._rects[item] = b
        p.setPen(QPen(look.SELECT if self._on(item) else QColor("#8a8a8c"),
                      5 if self._on(item) else 2))
        p.setBrush(QColor("#d9d9da") if song.hidden else Qt.NoBrush)
        p.drawRoundedRect(b, 19, 19)
        look.text_mid(p, b.center().x(), b.center().y(), "曲名を隠す", 19,
                      QColor(INK if song.hidden else GREY))

    def _paint_caption(self, p):
        text, item = self.draft.caption, ("caption",)
        r, _px = V.caption_box(text or "段位タイトル", *V.CAPTION)
        self._rects[item] = r
        if text:
            V.paint_caption(p, text, *V.CAPTION)
        else:
            V._round(p, r.adjusted(-5, -5, 5, 5), QColor("#0c0c0d"), 26)
            V._round(p, r, QColor(54, 54, 55), 21)
            _kantei(p, r.center().x(), r.center().y(), "段位タイトル", 26, 0, "#9a9a9c", .5)
        if self._on(item):
            p.setPen(QPen(QColor("#7fe3ff") if text else look.SELECT, 4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 21, 21)

    def _paint_add(self, p, r):
        item = ("add",)
        b = r.adjusted(1, 15, -1, -1)
        self._rects[item] = b
        on = self._on(item)
        p.setPen(QPen(LINE, 2, Qt.DashLine))
        p.setBrush(look.SELECT if on else Qt.NoBrush)
        p.drawRoundedRect(b, 14, 14)
        _kantei(p, b.center().x(), b.center().y(), "＋ 条件を足す", 26, 0 if on else 5,
                INK if on else GREY, .5)

    def _pill(self, p, item, r, text):
        """見出しの札。選べるもの(item)は、選ぶと白くなる。"""
        on = item is not None and self._on(item)
        V._round(p, r, look.SELECT if on else QColor(104, 104, 106), 15)
        _kantei(p, r.center().x(), r.center().y(), text, 20, 0 if on else 4,
                INK if on else "#ffffff", .5)
        if on and self.editing:
            look.text_at(p, r.x() + 9, r.center().y(), "◀", 17, QColor(INK))
            look.text_at(p, r.right() - 9, r.center().y(), "▶", 17, QColor(INK), right=True)
        if item is not None:
            self._rects[item] = r

    def _paint_exam(self, p, r, j):
        V._round(p, r.adjusted(0, 15, 0, 0), QColor(54, 54, 55), 14, LINE)
        if j < 0:
            self._pill(p, None, QRectF(r.x(), r.y(), 200, 30), "魂ゲージ")
            self._cell(p, QRectF(r.x() + 10, r.y() + 33, 300, 66), j, 0, self.draft.gauge, "%以上")
            return
        e = self.draft.exams[j]
        off = self._off and self.at == ("kind", j)
        self._pill(p, ("kind", j), QRectF(r.x(), r.y(), 200, 30), "外す" if off else e.name)
        self._pill(p, ("per", j), QRectF(r.x() + 212, r.y(), 120, 30),
                   "個別" if e.per_song else "共通")
        w = (r.width() - 20 - 36) / 3
        if off:
            p.setOpacity(.3)
        for k, lim in enumerate(e.limits):
            self._cell(p, QRectF(r.x() + 10 + k * (w + 18), r.y() + 33, w, 66), j, k, lim,
                       "未満" if e.less else "以上", e.per_song)
        p.setOpacity(1.0)

    def _cell(self, p, r, j, k, lim, unit, per=False):
        if per:
            V._order(p, r.x() + 22, r.y() + 33, k, 20)
        else:
            V._whole(p, r.x() + 22, r.y() + 33, 20)
        for w, (name, color) in enumerate((("合格", V.RED), ("金合格", V.GOLD))):
            item = ("lim", j, k, w)
            q = QRectF(r.x() + 52, r.y() + w * 35, r.width() - 52, 31)
            self._rects[item] = q
            on, cy = self._on(item), q.center().y()
            V._round(p, q, look.SELECT if on else V.DARK, 15.5)
            look.text_at(p, q.x() + 16, cy, name, 17, QColor(INK if on else color))
            right = q.right() - 30
            if on and self.editing:
                look.text_at(p, q.x() + 76, cy, "◀", 17, QColor(INK))
                look.text_at(p, q.right() - 8, cy, "▶", 17, QColor(INK), right=True)
            ink, edge = (INK, 0) if on else ("#ffffff", 1)
            _kantei(p, right, cy + 1, unit, 20, 4 * edge, ink, 1)
            text = "{:,}".format(lim[w])
            if on and self._typed is not None:
                text = "{:,}".format(int(self._typed)) if self._typed else ""
                p.fillRect(QRectF(right - 54, cy - 11, 2.5, 22), QColor(INK))
            _kantei(p, right - 56, cy, text, 27, 5 * edge, ink, 1)
