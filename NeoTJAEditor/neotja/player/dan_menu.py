"""段位の画面の真ん中に出す、縦に選ぶ板(演奏・録画・編集…、書き出しの形、確かめ)。"""
from PySide6.QtCore import QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from neotja.player import look
from neotja.player.pad_nav import DECIDE, MOVE

ROW, GAP, TOP, WIDE = 60, 10, 112, 660
#: 行の左に出す印(look.draw_icon)。
MARKS = {"play": "play", "options": "wrench", "other": "more", "record": "record", "edit": "edit",
         "export": "export", "delete": "trash", "yes": "trash", "open": "folder", "": "back"}


class DanMenu(QWidget):
    """D・K(↑・↓)で選び、F・J(Enter)で決める。「戻る」と Esc は閉じるだけ。"""

    sound_requested = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.title, self.items, self.index = "", (), 0
        self.badges = []
        self._done = self._back_to = None
        self._rects = []
        self.hide()

    def open(self, title, items, done, back_to=None, index=0, back="戻る", back_at=None,
             badges=()):
        """items は (鍵, 字) の並び(「戻る」は自分で足す)。決めたら done(鍵)。

        back・back_at は「戻る」の字と場所、badges は「演奏オプション」の行に出す
        効いているオプションの印。"""
        items = list(items)
        items.insert(len(items) if back_at is None else back_at, ("", back))
        self.title, self.items, self.index = title, tuple(items), index
        self.badges = list(badges)
        self._done, self._back_to = done, back_to
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        self.update()

    def close_menu(self):
        back, self._back_to = self._back_to, None
        self._done = None
        self.hide()
        if back is not None and back.isVisible():
            back.setFocus(Qt.OtherFocusReason)

    def decide(self, key=None):
        key = self.items[self.index][0] if key is None else key
        done = self._done
        self.sound_requested.emit("don" if key else "back")
        self.close_menu()
        if key and done is not None:
            done(key)

    def _move(self, n):
        self.index = (self.index + n) % len(self.items)
        self.sound_requested.emit("ka")
        self.update()

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in MOVE or k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            self._move(MOVE.get(k) or (1 if k in (Qt.Key_Right, Qt.Key_Down) else -1))
        elif not ev.isAutoRepeat():
            if k in DECIDE or k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self.decide()
            elif k == Qt.Key_Escape:
                self.decide("")
        ev.accept()

    def mousePressEvent(self, ev):
        i = next((i for i, r in enumerate(self._rects) if r.contains(ev.position())), None)
        if i is not None:
            self.index = i
            self.decide()
        ev.accept()

    def wheelEvent(self, ev):
        ev.accept()

    def paintEvent(self, _ev):
        s = max(0.3, min(self.width() / 1920.0, self.height() / 988.0))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 150))
        w, h = WIDE * s, (TOP + len(self.items) * (ROW + GAP) + 30) * s
        r = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        p.fillRect(r, QColor(31, 31, 31))
        p.setPen(QPen(QColor(161, 161, 161, 150), 1.3))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        look.text_mid(p, r.center().x(), r.y() + 58 * s, self.title, 46 * s, QColor("#ffffff"),
                      width=w - 60 * s, font=look.song_font)
        self._rects = []
        for i, (_k, text) in enumerate(self.items):
            b = QRectF(r.x() + 40 * s, r.y() + (TOP + i * (ROW + GAP)) * s, w - 80 * s, ROW * s)
            self._rects.append(b)
            on = i == self.index
            p.fillRect(b, look.SELECT if on else QColor(58, 58, 59))
            look.text_mid(p, b.center().x(), b.center().y(), text, 28 * s,
                          look.TEXT_ON if on else QColor(235, 235, 235))
            mark = "close" if _k == "" and text != "戻る" else MARKS.get(_k)
            if mark:
                look.draw_icon(p, mark, b.x() + 42 * s, b.center().y(), 17 * s,
                               look.TEXT_ON if on else QColor(235, 235, 235), fill=mark == "play")
            if _k == "options" and self.badges:
                from neotja.player.difficulty import paint_option_icons
                side = 44 * s
                paint_option_icons(p, b.right() - 10 * s - len(self.badges) * (side + 6 * s),
                                   b.center().y(), self.badges, side, s)
        p.end()


class Exporter(QThread):
    """段位を裏で ZIP にする。終わったら done(できた道, わけ)。"""

    done = Signal(str, str)

    def __init__(self, dans, name, form, parent=None):
        super().__init__(parent)
        self.dans, self.name, self.form = list(dans), name, form

    def run(self):
        import os
        from neotja import user_dirs
        from neotja.player import dan_make
        from neotja.player.dan import DanError
        try:
            base = "%s (%s)" % (dan_make.safe_name(self.name),
                                "Anasoko" if self.form == "anasoko" else "TNDE")
            folder, n = str(user_dirs.user_dir("dan_exports")), 2
            out = os.path.join(folder, base + ".zip")
            while os.path.exists(out):
                out, n = os.path.join(folder, "%s %d.zip" % (base, n)), n + 1
            dan_make.export(self.dans, self.name, out, self.form)
        except (DanError, OSError) as exc:
            self.done.emit("", str(exc))
        else:
            self.done.emit(out, "")
