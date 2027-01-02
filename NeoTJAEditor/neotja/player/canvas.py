"""1曲を大きく見せる画面の土台(曲名表示・連続再生・プレイリストの照会・TJAを開く)。

Canvas: 1920x1080 の数で置き場所を決め、背景の絵(動画なら1コマずつ)の上に、
動かない絵を1枚にまとめて重ねる(曲名の縁取りが重いので、動画の1コマごとに
描き直さない)。SongColumn: 曲順の列。
"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget

from neotja.player import look, song_lists
from neotja.player.difficulty import (COURSE_COLOR, FALLBACK_MARK, NAVY, SLOT_NAMES,
                                      course_mark, draw_outlined)


def paint_mark(p, course, r):
    """コースのマーク。素材が無ければ色の丸。"""
    pm = course_mark(course) if course in FALLBACK_MARK else None
    if pm is not None:
        p.drawPixmap(r, pm, QRectF(pm.rect()))
        return
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(FALLBACK_MARK.get(course, "#888888")))
    p.drawEllipse(r.center(), r.width() * .4, r.width() * .4)


def stars(level):
    return "★%s" % ("—" if level is None else level)


def paint_course(p, x, cy, course, level, side=92, px=52):
    """マーク・難易度名・★を1行に(縁取り)。右の端を返す。"""
    paint_mark(p, course, QRectF(x, cy - side / 2, side, side))
    x += side + 18
    f = look.song_font(px)
    for text in (SLOT_NAMES.get(course, course), stars(level)):
        draw_outlined(p, text, f, x, cy + px * .36, px * look.EDGE_LEVEL)
        x += QFontMetricsF(f).horizontalAdvance(text) + 34
    return x


def paint_jacket(p, pm, r, px=44):
    """正方形のジャケット(真ん中を切り出す)。無ければ No Image の枠。"""
    if pm is not None and not pm.isNull():
        side = min(pm.width(), pm.height())
        p.drawPixmap(r, pm, QRectF((pm.width() - side) / 2, (pm.height() - side) / 2, side, side))
        p.setPen(QPen(QColor(255, 255, 255, 120), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        return
    p.setPen(QPen(QColor(110, 110, 111), 2))
    p.setBrush(QColor(36, 36, 37))
    p.drawRect(r)
    p.setFont(look.ui_font(px))
    p.setPen(QColor(150, 150, 151))
    p.drawText(r, Qt.AlignCenter, "No\nImage")


class Canvas(QWidget):
    """下地。継いだ側は paint_still(p, over) に 1920x1080 の数で描く。"""

    #: 背景の上にかける暗さ。
    DIM = 150

    def __init__(self, config_data, parent=None):
        super().__init__(parent)
        self.cfg = config_data
        self.title = self.subtitle = ""
        self._jacket = self._bg = self._video_bg = self._bg_scaled = None
        self._still = (None, None)
        self.setFocusPolicy(Qt.StrongFocus)

    def place(self):
        """(倍率, 左のずれ, 上のずれ)。16:9 でない窓では真ん中に置く。"""
        s = max(0.3, min(self.width() / 1920.0, self.height() / 1080.0))
        return s, (self.width() - 1920 * s) / 2, max(0.0, (self.height() - 1080 * s) / 2)

    def map_rect(self, x, y, w, h):
        s, ox, oy = self.place()
        return QRectF(ox + x * s, oy + y * s, w * s, h * s)

    def put(self, button, x, y, w, h):
        """部品を 1920x1080 の数で置く。"""
        button.scale = self.place()[0]
        button.setGeometry(self.map_rect(x, y, w, h).toRect())

    def touch(self):
        """中身が変わった。次に描くときに作り直す。"""
        self._still = (None, None)
        self.update()

    def load_song(self, path):
        """曲名・副題・ジャケット・背景を読む。song_info を返す。"""
        info = song_lists.song_info(path)
        self.title = info.get("title", "")
        self.subtitle = info.get("subtitle", "")

        def load(kind):
            from neotja.player.demo_video import is_video_path
            p = song_lists.existing_art(self.cfg, path, kind)
            if not p or is_video_path(p):
                return None          # 動画は DemoVideo が1コマずつ渡す
            pm = QPixmap(p)
            return None if pm.isNull() else pm
        # 「ジャケット」OFF は再生画面の下のジャケットだけ(利用者の指定 2026-11-20)。
        self._jacket = load("jacket")
        self._bg = load("background")
        self._bg_scaled = None
        self.touch()
        return info

    def set_video_frame(self, image):
        """背景動画の1コマ(PlayerHost の DemoVideo から)。静止画より優先する。"""
        if image is None or image.isNull():
            return
        self._video_bg = image      # QPixmap へ直さずに、そのまま敷く(demo_video.draw_cover)
        self._bg_scaled = None
        if self.cfg.get("player_show_bg", True):
            self.update()

    def clear_video_frame(self):
        if self._video_bg is not None:
            self._video_bg = self._bg_scaled = None
            self.update()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._bg_scaled = None
        self.layout_parts()

    def layout_parts(self):
        """ボタンなどを置く。"""

    def _bg_pixmap(self):
        source = self._bg
        if source is None or not self.cfg.get("player_show_bg", True):
            return None
        size = self.size()
        if self._bg_scaled is None or self._bg_scaled.size() != size:
            sc = source.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self._bg_scaled = sc.copy((sc.width() - size.width()) // 2,
                                      (sc.height() - size.height()) // 2,
                                      size.width(), size.height())
        return self._bg_scaled

    def paintEvent(self, ev):
        from neotja.player import look
        look.own_all(self)
        vid = self._video_bg if self.cfg.get("player_show_bg", True) else None
        bg = self._bg_pixmap() if vid is None else None
        over = bg is not None or vid is not None
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, vid is not None,
               bg.cacheKey() if bg is not None else None, self.moving())
        if self._still[0] != key:
            pm = QPixmap(max(1, round(key[0] * dpr)), max(1, round(key[1] * dpr)))
            pm.setDevicePixelRatio(dpr)
            # 選曲と同じ黒か、背景を暗くしたもの。動画なら暗くする分だけ入れておく。
            dim = QColor(18, 18, 19, self.DIM)
            pm.fill(dim if vid is not None else NAVY)
            q = QPainter(pm)
            if bg is not None:
                q.drawPixmap(0, 0, bg)
                q.fillRect(self.rect(), dim)
            q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            s, ox, oy = self.place()
            q.translate(ox, oy)
            q.scale(s, s)
            self.paint_still(q, over)
            q.end()
            self._still = (key, pm)
        p = QPainter(self)
        if vid is not None:
            from neotja.player.demo_video import draw_cover
            draw_cover(p, self.width(), self.height(), vid)
        p.drawPixmap(0, 0, self._still[1])
        if key[-1]:
            self.paint_moving(p, over)
        p.end()

    def full(self):
        """窓いっぱいを 1920x1080 の数で表した四角(帯や板を端まで伸ばす用)。"""
        s, ox, oy = self.place()
        return QRectF(-ox / s, -oy / s, self.width() / s, self.height() / s)

    def moving(self):
        """出てくる動きの途中か。そのあいだは paint_still の上に paint_moving を描く。"""
        return False

    def paint_moving(self, p, over):
        pass

    def paint_still(self, p, over):
        raise NotImplementedError


# ----------------------------------------------------------------------
class SongBar(QWidget):
    """曲の1行(番号・コースのマーク・曲名・★)。見つからない曲は灰色。

    state: "" / "now"(いまの曲。白) / "done"(終わった曲。暗い)。"""

    H, GAP = 96, 8

    def __init__(self, number, title, course, level, missing=False, parent=None):
        super().__init__(parent)
        self.number, self.title = number, title
        self.course, self.level, self.missing = course, level, bool(missing)
        self.state = ""
        self.scale = 1.0

    def set_state(self, state):
        if state != self.state:
            self.state = state
            self.update()

    def set_course(self, course, level):
        if (course, level) != (self.course, self.level):
            self.course, self.level = course, level
            self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.scale(self.scale, self.scale)
        w, h = self.width() / self.scale, self.H
        now, done = self.state == "now", self.state == "done"
        dim = done or self.missing
        p.fillRect(QRectF(0, 0, w, h), look.SELECT if now else
                   QColor(38, 38, 39) if dim else QColor(52, 52, 53))
        ink = look.TEXT_ON if now else QColor(125, 125, 126) if dim else QColor(225, 225, 226)
        cy = h / 2
        look.text_mid(p, 56, cy, str(self.number), 32, ink, 72)
        if self.missing:
            tag = "ファイルなし"
        else:
            p.fillRect(QRectF(0, 0, 10, h), QColor(COURSE_COLOR.get(self.course, "#888888")))
            p.setOpacity(.4 if done else 1)
            paint_mark(p, self.course, QRectF(100, cy - 35, 70, 70))
            p.setOpacity(1)
            tag = stars(self.level)
        tw = look.text_at(p, w - 24, cy, tag, 24 if self.missing else 32, ink, right=True)
        px, lines = look.fit_text(self.title, look.song_font, 38, w - 24 - max(tw, 76) - 28 - 182,
                                  h - 12)
        look.draw_lines(p, 182, cy - len(lines) * px * look.LINE / 2, lines, px,
                        look.song_font, ink)
        p.end()


class SongColumn(QScrollArea):
    """曲順の列。entries は playlist_overview.entries_of の形。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet(
            "QScrollArea, QWidget#songColumn { background: transparent; border: none; }"
            "QScrollBar:vertical { width: 8px; background: transparent; }"
            "QScrollBar::handle:vertical { background: #5a5a5b; min-height: 30px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }")
        self.viewport().setAutoFillBackground(False)
        inner = QWidget()
        inner.setObjectName("songColumn")
        self._list = QVBoxLayout(inner)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.addStretch(1)
        self.setWidget(inner)
        self.rows = []
        self.scale = 1.0
        self._entries = None
        self._now = None

    def set_entries(self, entries):
        entries = [tuple(e) for e in entries]
        if entries == self._entries:
            return
        self._entries, self._now = entries, None
        for r in self.rows:
            r.hide()
            r.deleteLater()
        self.rows = []
        for e in entries:
            row = SongBar(*e)
            self._list.insertWidget(self._list.count() - 1, row)
            self.rows.append(row)
        self._size_rows()
        self.verticalScrollBar().setValue(0)

    def set_now(self, i):
        """i 番目(0 から)がいまの曲。見える所まで送る。"""
        self._now = i
        for n, r in enumerate(self.rows):
            r.set_state("" if i is None or n > i else "now" if n == i else "done")
        self._reveal()

    def set_scale(self, s):
        self.scale = s
        self._size_rows()

    def _size_rows(self):
        self._list.setSpacing(round(SongBar.GAP * self.scale))
        for r in self.rows:
            r.scale = self.scale
            r.setFixedHeight(max(1, round(SongBar.H * self.scale)))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._reveal()

    def _reveal(self):
        """いまの曲が上から3番目に来るように(前後が見える)。"""
        if self._now is None or not self.rows:
            return
        self._list.activate()
        step = self.rows[0].height() + self._list.spacing()
        high = len(self.rows) * step - self._list.spacing()
        bar = self.verticalScrollBar()
        bar.setRange(0, max(0, high - self.viewport().height()))
        bar.setValue(max(0, self._now - 2) * step)
