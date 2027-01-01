"""段位パネル(札)の画像。どれを使うかと、無いときの警告。

使う順は、設定で選んだ画像 → 段位のフォルダの Dan_Plate.png。選んだ画像は
段位の名前で覚えるので、どの段位道場の「十段」にも同じものが出る。
"""
import os

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImageReader, QPainter, QPen
from PySide6.QtWidgets import QWidget

from neotja.player import look
from neotja.player.pad_nav import DECIDE, MOVE

KEY = "player_dan_plates"
FILTER = "画像 (*.png *.webp *.jpg *.jpeg *.bmp)"


def name_of(dan):
    """段位の呼び名。外伝は、題があれば題(いくつもあるので)。"""
    from neotja.player.dan import GAIDEN
    from neotja.player.dan_view import short
    name = short(dan.title)
    return dan.caption if name == GAIDEN and dan.caption else name


def chosen(cfg, dan):
    """設定で選んだ画像の道。選んでいなければ ""。"""
    table = cfg.get(KEY)
    if not isinstance(table, dict):
        return ""
    return str(table.get(name_of(dan), table.get(_shared(dan))) or "")


def _shared(dan):
    """題の無い外伝と共通の名前(前の版はこちらで覚えた)。"""
    from neotja.player.dan_view import short
    return short(dan.title)


def choose(cfg, dan, path):
    """選んだ画像を覚える。path が "" なら外す。"""
    table = dict(cfg.get(KEY) or {})
    if path:
        table[name_of(dan)] = os.path.normpath(path)
    elif name_of(dan) != _shared(dan) and table.get(_shared(dan)):
        table[name_of(dan)] = ""            # 共通のほうは残す
    else:
        table.pop(name_of(dan), None)
    cfg[KEY] = table


def readable(path):
    return bool(path) and os.path.isfile(path) and QImageReader(path).canRead()


def find(cfg, dan):
    """演奏画面に出す札の画像。無ければ ""。"""
    return next((p for p in (chosen(cfg, dan), dan.plate) if readable(p)), "")


class PlateWarning(QWidget):
    """札の画像が無い段位を開くときに、真ん中に出す板。"""

    sound_requested = Signal(str)
    #: "pick"(画像を選ぶ)/ "go"(このまま始める)。戻るは自分で閉じる。
    picked = Signal(str)

    ITEMS = (("pick", "画像を選ぶ"), ("go", "このまま始める"), ("back", "戻る"))

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.name, self.index, self.broken = "", 0, False
        self._back_to = None
        self._rects = []
        self.hide()

    def open_for(self, dan, broken=False):
        """broken は、選んだファイルが画像として読めなかったとき。"""
        from PySide6.QtWidgets import QApplication
        self.name, self.index, self.broken = name_of(dan), 0, broken
        if not self.isVisible():
            self._back_to = QApplication.focusWidget()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        self.sound_requested.emit("error")
        self.update()

    def close_warning(self):
        back, self._back_to = self._back_to, None
        try:
            if back is not None and back.isVisible():
                back.setFocus(Qt.OtherFocusReason)
        except RuntimeError:
            pass
        self.hide()

    def _move(self, n):
        self.index = (self.index + n) % len(self.ITEMS)
        self.sound_requested.emit("ka")
        self.update()

    def _decide(self, kind=None):
        kind = kind or self.ITEMS[self.index][0]
        self.sound_requested.emit("back" if kind == "back" else "don")
        if kind != "pick":          # 選ぶあいだは後ろに残す(取り消したら戻れる)
            self.close_warning()
        if kind != "back":
            self.picked.emit(kind)

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in MOVE or k in (Qt.Key_Left, Qt.Key_Right):
            self._move(MOVE.get(k) or (1 if k == Qt.Key_Right else -1))
        elif not ev.isAutoRepeat():
            if k in DECIDE or k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self._decide()
            elif k == Qt.Key_Escape:
                self._decide("back")
        ev.accept()

    def mousePressEvent(self, ev):
        i = next((i for i, r in enumerate(self._rects) if r.contains(ev.position())), None)
        if i is not None:
            self.index = i
            self._decide()
        ev.accept()

    def wheelEvent(self, ev):
        ev.accept()

    def paintEvent(self, ev):
        s = max(0.3, min(self.width() / 1920.0, self.height() / 988.0))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 150))
        w, h = 1040 * s, 372 * s
        r = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        p.fillRect(r, QColor(31, 31, 31))
        p.setPen(QPen(QColor(161, 161, 161, 150), 1.3))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        cx, room = r.center().x(), w - 80 * s
        head = ("画像を読み込めませんでした" if self.broken
                else "「%s」の段位パネルの画像がありません" % self.name)
        px, _ = look.fit_text(head, look.ui_font, 36 * s, room, 50 * s)
        look.text_mid(p, cx, r.top() + 82 * s, head, px, QColor(245, 245, 245))
        look.text_mid(p, cx, r.top() + 144 * s, "このまま始めると、デフォルトのパネルで表示します",
                      25 * s, QColor(190, 190, 190))
        look.text_mid(p, cx, r.top() + 186 * s,
                      "（TaikoNijiiroDonderEXで使用する段位パネルの画像が使用できます）",
                      22 * s, QColor(160, 160, 160))
        self._rects = []
        bw, gap = 296 * s, 20 * s
        x = cx - (bw * 3 + gap * 2) / 2
        for i, (_k, text) in enumerate(self.ITEMS):
            b = QRectF(x + i * (bw + gap), r.bottom() - 108 * s, bw, 66 * s)
            self._rects.append(b)
            on = i == self.index
            p.fillRect(b, look.SELECT if on else QColor(58, 58, 59))
            look.text_mid(p, b.center().x(), b.center().y(), text, 27 * s,
                          look.TEXT_ON if on else QColor(235, 235, 235))
        p.end()
