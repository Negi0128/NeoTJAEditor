"""「TJAを開く」(ファイルを選ぶ・落とす)のあとに出す、その曲の画面。

真ん中の1枚の板に、ジャケット・曲名・副題・コースの★と、「すぐに再生」
「保存済みに追加」「戻る」。「すぐに再生」は難易度選択へ(試聴つき)。
「保存済みに追加」を押したら「保存済み」に変えて押せなくし、この画面に
とどまる。「戻る」で選曲へ。説明の文字は足さない。
"""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF

from neotja.player import look, song_lists
from neotja.player.canvas import Canvas, paint_jacket, paint_mark, stars
from neotja.player.difficulty import COURSE_COLOR, FlatButton
from neotja.player.pad_nav import PadNav


class OpenedAction(FlatButton):
    """「保存済みに追加」。済んだら押せなくなり、✓ を付ける。"""

    done = False

    def set_done(self, text):
        self.done = True
        self.setText(text)
        self.setEnabled(False)
        self.update()

    def reset(self, text):
        self.done = False
        self.setText(text)
        self.setEnabled(True)
        self.update()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self.done:
            return
        s = self.scale
        w = QFontMetricsF(look.ui_font(34 * s)).horizontalAdvance(self.text())
        x, cy = self.width() / 2 - w / 2 - 44 * s, self.height() / 2
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#4aa3ff"), 6 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(x, cy), QPointF(x + 10 * s, cy + 11 * s),
                                  QPointF(x + 28 * s, cy - 11 * s)]))
        p.end()


class OpenedPage(Canvas):
    """開いた TJA の画面。set_song で曲を入れる。"""

    back_requested = Signal()
    #: すぐに再生(難易度選択へ)。
    play_requested = Signal(str)
    #: 保存済みに追加。
    add_requested = Signal(str)
    sound_requested = Signal(str)

    ADD_TEXT = "保存済みに追加"
    ADDED_TEXT = "保存済み"
    DIM = 170
    #: 板(1920x1080 のとき)。
    PANEL = QRectF(250, 150, 1420, 780)

    def __init__(self, config_data, parent=None):
        super().__init__(config_data, parent)
        self.setObjectName("openedPage")
        self.path = ""
        self.courses = []
        self.btn_play = FlatButton("すぐに再生", parent=self)
        self.btn_play.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_play.clicked.connect(lambda: self.path and self.play_requested.emit(self.path))
        self.btn_add = OpenedAction(self.ADD_TEXT, parent=self)
        self.btn_add.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_add.clicked.connect(lambda: self.path and self.add_requested.emit(self.path))
        self.btn_back = FlatButton("戻る", True, self)
        self.btn_back.clicked.connect(lambda: self.sound_requested.emit("back"))
        self.btn_back.clicked.connect(self.back_requested)
        self.pad = PadNav(lambda: [self.btn_play, self.btn_add, self.btn_back],
                          self.sound_requested.emit, first=lambda: self.btn_play)

    # ------------------------------------------------------------------
    def set_song(self, path):
        self.path = path
        levels = dict(self.load_song(path).get("courses") or [])
        self.courses = [(k, levels[k]) for k in COURSE_COLOR if k in levels]
        self.set_added(song_lists.is_saved(self.cfg, path))

    def set_added(self, on):
        if on:
            self.btn_add.set_done(self.ADDED_TEXT)
        else:
            self.btn_add.reset(self.ADD_TEXT)

    def is_added(self):
        return self.btn_add.done

    # ------------------------------------------------------------------
    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        self.btn_play.setFocus(Qt.OtherFocusReason)     # 開いたらすぐ叩ける

    def keyPressEvent(self, ev):
        if self.pad.key(ev):
            ev.accept()
            return
        if ev.key() == Qt.Key_Escape:
            self.btn_back.click()
            ev.accept()
            return
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            (self.pad.current() or self.btn_play).click()
            ev.accept()
            return
        super().keyPressEvent(ev)

    # ------------------------------------------------------------------
    def layout_parts(self):
        self.put(self.btn_play, 300, 690, 1320, 92)
        self.put(self.btn_add, 300, 800, 650, 80)
        self.put(self.btn_back, 970, 800, 650, 80)

    def chips(self):
        """コースの札の (名前, ★の字, 四角)。"""
        w = (870 - 4 * 12) / 5.0
        return [(k, stars(lv), QRectF(750 + i * (w + 12), 500, w, 110))
                for i, (k, lv) in enumerate(self.courses)]

    def paint_still(self, p, over):
        r = self.PANEL
        p.fillRect(r, QColor(38, 38, 39, 245) if over else QColor(44, 44, 45))
        p.fillRect(QRectF(r.x(), r.y(), r.width(), 10), QColor("#4aa3ff"))
        paint_jacket(p, self._jacket, QRectF(300, 210, 400, 400))
        look.draw_song(p, 750, 345, 870, 260, self.title, self.subtitle, 110, 38, 1)
        for name, text, c in self.chips():
            p.fillRect(c, QColor(56, 56, 57))
            p.fillRect(QRectF(c.x(), c.y(), c.width(), 8), QColor(COURSE_COLOR[name]))
            paint_mark(p, name, QRectF(c.x() + 8, c.y() + 22, 74, 74))
            look.text_at(p, c.x() + 88, c.y() + 60, text, 32, QColor(240, 240, 241))
