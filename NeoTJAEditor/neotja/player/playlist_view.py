"""選曲の「プレイリスト」の部品(v15-design/PLAYLIST_SPEC.md)。

一覧の1行(PlaylistRow)・ジャケットの枠(PlaylistJacket)・作成/編集の窓
(PlaylistDialog)。並べる・開くのは LibraryView。
"""

import os

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from neotja.player import playlists, song_lists, thumbs
from neotja.start_screen import ElidedText, GlassCard

#: 一覧の1行の高さと、その中のジャケットの大きさ。
ROW_HEIGHT = 56
JACKET_PX = 44
#: 作成/編集の窓のジャケットの見本の大きさ。
DIALOG_JACKET_PX = 132


def ui_css_family():
    from neotja.player.difficulty import ui_css_family as _f
    return _f()


def _ui_font(px, weight=QFont.DemiBold):
    from neotja.player.difficulty import thin_font
    return thin_font(px, weight)


def load_jacket_pixmap(image_path, px):
    """絵を正方形に切って px の2倍で持つ。同じ (道, 更新日時, 大きさ) は覚えておく。"""
    key = thumbs.thumb_key(image_path)
    if key is None:
        return None
    key = key + ("playlist", px)
    pm = thumbs.CACHE.get(key)
    if pm is None:
        img = thumbs.load_thumb_image(image_path, size=px * 2)
        pm = thumbs.CACHE.put(key, img) if img is not None else None
    return pm


def playlist_jacket_pixmap(pl, cfg, px=JACKET_PX):
    """プレイリストのジャケット。無ければ1曲目のジャケット。どちらも無ければ None。"""
    p = playlists.jacket_path(pl)
    if p:
        pm = load_jacket_pixmap(p, px)
        if pm is not None:
            return pm
    items = (pl or {}).get("items") or []
    if items:
        from neotja.chart_art import existing_art
        try:
            art = existing_art(thumbs.art_snapshot(cfg), items[0]["path"], "jacket")
        except Exception:  # noqa: BLE001
            art = ""
        if art:
            return load_jacket_pixmap(art, px)
    return None


class PlaylistJacket(QWidget):
    """正方形のジャケット。無ければ No Image の枠(難易度選択などと同じ形)。"""

    def __init__(self, px, parent=None):
        super().__init__(parent)
        self.setFixedSize(px, px)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.pixmap = None

    def set_pixmap(self, pm):
        self.pixmap = pm if (pm is not None and not pm.isNull()) else None
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.pixmap is not None:
            p.drawPixmap(r, self.pixmap, QRectF(self.pixmap.rect()))
            p.setPen(QPen(QColor(255, 255, 255, 90), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 150), 1.2))
            p.setBrush(QColor(28, 28, 28, 150))
            p.drawRect(r)
            if self.width() >= 60:          # 小さな枠(一覧の行)は字を入れず枠だけ
                p.setFont(_ui_font(max(9, self.width() * 0.17)))
                p.setPen(QColor(239, 239, 239))
                p.drawText(r, Qt.AlignCenter, "No\nImage")
        p.end()


#: 表の行の地・線・選んだ印の色(選曲の曲の表と同じ)。
_CYAN = QColor(127, 227, 255)


def _secondary():
    from neotja.player.library_view import secondary_color
    return secondary_color()


class InlineText(QWidget):
    """1行の字(長ければ末尾を省略)。後ろに淡い字を同じ行に続けられる。"""

    def __init__(self, text, px=15, bold=True, sub="", sub_px=13, parent=None):
        super().__init__(parent)
        self._text, self.sub, self.px, self.bold, self.sub_px = text, sub, px, bold, sub_px
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def text(self):
        return self._text

    def refresh(self):
        self.update()

    def paintEvent(self, ev):
        from PySide6.QtGui import QFontMetrics
        from neotja.theme import COLORS
        p = QPainter(self)
        r = self.rect()
        f = QFont(self.font())
        f.setPixelSize(self.px)
        f.setBold(self.bold)
        fm = QFontMetrics(f)
        text = fm.elidedText(self._text, Qt.ElideRight, max(10, r.width()))
        p.setFont(f)
        p.setPen(QColor(COLORS["fg_bright"]))
        p.drawText(r, Qt.AlignLeft | Qt.AlignVCenter, text)
        if self.sub and text == self._text:
            used = fm.horizontalAdvance(text) + 14
            if r.width() - used > 30:
                sf = QFont(self.font())
                sf.setPixelSize(self.sub_px)
                p.setFont(sf)
                p.setPen(QColor(_secondary()))
                p.drawText(r.adjusted(used, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                           QFontMetrics(sf).elidedText(" ".join(self.sub.split()),
                                                       Qt.ElideRight, r.width() - used))
        p.end()


class TableRow(QWidget):
    """曲の表と同じ見た目の行(角・隙間なし、下に細い線、乗せると少し明るく、
    キーで選ぶとシアンを薄く塗って左 3px がシアン)。"""

    #: 選んだ帯が滑ってくる途中(帯は RowList が描く)。
    gliding = False

    def __init__(self, height=40, parent=None):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def focusInEvent(self, ev):
        self.update()
        super().focusInEvent(ev)

    def focusOutEvent(self, ev):
        self.update()
        super().focusOutEvent(ev)

    def paintEvent(self, ev):
        p = QPainter(self)
        r = self.rect()
        if self.hasFocus() and not self.gliding:
            c = QColor(_CYAN)
            c.setAlphaF(0.10)
            p.fillRect(r, c)
        elif self._hover:
            p.fillRect(r, QColor(255, 255, 255, 10))
        p.fillRect(QRectF(0, r.height() - 1, r.width(), 1), QColor(255, 255, 255, 18))
        if self.hasFocus() and not self.gliding:
            p.fillRect(QRectF(0, 0, 3, r.height()), _CYAN)
        p.end()


def table_row_layout(row, margins=(10, 0, 6, 0), spacing=14):
    """曲の表と同じ余白・間(列の左がそろう)。"""
    h = QHBoxLayout(row)
    h.setContentsMargins(*margins)
    h.setSpacing(spacing)
    return h


class PlaylistRow(TableRow):
    """プレイリストの1行。押すと開く、右クリックで 編集 / 削除。"""

    opened = Signal(str)
    menu_requested = Signal(str, object)   # (id, 画面の位置)

    def __init__(self, pl, parent=None):
        super().__init__(height=ROW_HEIGHT, parent=parent)
        self.pid = pl["id"]
        self.pl = pl
        self.setObjectName("playlistRow")
        h = table_row_layout(self)
        self.jacket = PlaylistJacket(JACKET_PX)
        h.addWidget(self.jacket, 0, Qt.AlignVCenter)
        # 題と説明は1行(説明は淡く、長ければ省略)。
        self.title = InlineText(pl.get("title") or "", 16, True,
                                sub=pl.get("description") or "")
        self.desc = self.title
        h.addWidget(self.title, 1)
        arrow = QLabel("›")
        arrow.setObjectName("chevron")
        h.addWidget(arrow)
        self.setToolTip(" ".join(pl.get("description", "").split()))

    def matches(self, q):
        q = song_lists.normalize(q).strip()
        return (not q or q in song_lists.normalize(self.pl.get("title", ""))
                or q in song_lists.normalize(self.pl.get("description", "")))

    def refresh_theme(self):
        self.title.refresh()
        self.desc.refresh()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.setFocus()
            self.opened.emit(self.pid)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def contextMenuEvent(self, ev):
        self.menu_requested.emit(self.pid, ev.globalPos())
        ev.accept()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.opened.emit(self.pid)
            ev.accept()
            return
        super().keyPressEvent(ev)


class CourseMarkIcon(QWidget):
    """プレイリストの曲の行の右に出す、保存したコースのマーク(小さく)。"""

    def __init__(self, course, px=34, parent=None):
        super().__init__(parent)
        self.setFixedSize(px, px)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.course = course
        self.setToolTip(SLOT_LABEL.get(course, course or ""))

    def set_course(self, course):
        self.course = course
        self.setToolTip(SLOT_LABEL.get(course, course or ""))
        self.update()

    def paintEvent(self, ev):
        if not self.course:
            return
        from neotja.player.difficulty import FALLBACK_MARK, course_mark
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect())
        pm = course_mark(self.course) if self.course in FALLBACK_MARK else None
        if pm is not None:
            p.drawPixmap(r, pm, QRectF(pm.rect()))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(FALLBACK_MARK.get(self.course, "#888888")))
            p.drawEllipse(r.adjusted(4, 4, -4, -4))
        p.end()


#: コースの呼び名(ツールチップ用。裏は「おに(裏)」)。
SLOT_LABEL = {"Easy": "かんたん", "Normal": "ふつう", "Hard": "むずかしい",
              "Oni": "おに", "Edit": "おに(裏)"}


class CoursePicker(QDialog):
    """追加する・変えるときのコース選び。譜面にあるコースだけを、難易度選択と
    同じカード(CourseCard)を小さくして並べる。押したら決まり。"""

    SCALE = 0.62

    def __init__(self, title, courses, current=None, parent=None):
        super().__init__(parent)
        from neotja.player.difficulty import CourseCard
        self.setObjectName("CoursePicker")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setStyleSheet(DIALOG_QSS.replace("PlaylistDialog", "CoursePicker").replace("%UIFAM%", ui_css_family()))
        order = ("Easy", "Normal", "Hard", "Oni", "Edit")
        levels = dict(courses or [])
        self.keys = [k for k in order if k in levels]
        self.course = current if current in levels else default_course_of(courses)
        v = QVBoxLayout(self)
        v.setContentsMargins(26, 20, 26, 18)
        v.setSpacing(0)
        head = ElidedText(title or "", "fg_bright", 17, bold=True, elide=True)
        head.setFixedWidth(max(260, int(236 * self.SCALE + 8) * len(self.keys) - 20))
        v.addWidget(head)
        v.addSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(0)
        self.cards = {}
        for k in self.keys:
            c = CourseCard(k)
            c.scale = self.SCALE
            c.setFixedSize(int(236 * self.SCALE), int(232 * self.SCALE))
            if k == "Edit":
                c.name_override = "おに(裏)"   # 表のおにと見分ける
            c.set_state(k, True, levels.get(k), k == self.course)
            c.setToolTip(SLOT_LABEL.get(k, k))
            c.clicked.connect(self.pick)
            row.addWidget(c)
            self.cards[k] = c
        v.addLayout(row)
        v.addSpacing(8)
        bh = QHBoxLayout()
        bh.addStretch(1)
        self.btn_cancel = QPushButton("キャンセル")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_cancel.setAutoDefault(False)     # 選んでいないのに光って見えるため
        bh.addWidget(self.btn_cancel)
        v.addLayout(bh)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()

    def pick(self, key):
        if key in self.cards:
            self.course = key
            self.accept()

    def _move(self, d):
        if not self.keys:
            return
        i = self.keys.index(self.course) if self.course in self.keys else 0
        self.course = self.keys[max(0, min(len(self.keys) - 1, i + d))]
        for k, c in self.cards.items():
            c.selected = k == self.course
            c.update()

    def _pad_key(self, ev):
        """太鼓のキー。D・K でコース(かんたんの左は「キャンセル」)、F・J で決定。"""
        from neotja.player.pad_nav import DECIDE, MOVE, is_pad_key, sound_of
        if not is_pad_key(ev):
            return False
        play = sound_of(self.parentWidget())
        on_cancel = self.btn_cancel.hasFocus() and self._pad_cancel
        if ev.key() in DECIDE:
            if ev.isAutoRepeat():
                return True
            play("don")
            self.btn_cancel.click() if on_cancel else self.course and self.accept()
            return True
        d = MOVE[ev.key()]
        i = -1 if on_cancel else self.keys.index(self.course)
        j = max(-1, min(len(self.keys) - 1, i + d))
        if j != i:
            play("ka")
            self._pad_cancel = j < 0
            if j < 0:
                self.btn_cancel.setFocus(Qt.TabFocusReason)
            else:
                self.setFocus(Qt.OtherFocusReason)
                self.course = self.keys[j]
            for k, c in self.cards.items():
                c.selected = j >= 0 and k == self.course
                c.update()
        return True

    #: 太鼓のキーで「キャンセル」へ来ているか。
    _pad_cancel = False

    def keyPressEvent(self, ev):
        if self.keys and self._pad_key(ev):
            ev.accept()
            return
        k = ev.key()
        if k in (Qt.Key_Left, Qt.Key_Right):
            self._move(-1 if k == Qt.Key_Left else 1)
            return
        if k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.course:
            self.accept()
            return
        super().keyPressEvent(ev)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 68), 1))
        p.setBrush(QColor("#202020"))
        p.drawRoundedRect(r, 4, 4)
        p.end()


def default_course_of(courses):
    return playlists.default_course(courses)


class AddModeBar(QWidget):
    """「曲を追加」のあいだ右の上に出す帯。追加先の題と「完了」だけ。"""

    done = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("addModeBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(52)
        h = QHBoxLayout(self)
        h.setContentsMargins(40, 0, 40, 0)
        h.setSpacing(14)
        self.plus = QLabel("＋")
        self.plus.setObjectName("addModePlus")
        h.addWidget(self.plus)
        self.title = ElidedText("", "fg_bright", 15, bold=True, elide=True)
        self.title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        h.addWidget(self.title, 1)
        self.btn_done = QPushButton("完了")
        self.btn_done.stage_icon = "check"
        self.btn_done.setObjectName("flat")
        self.btn_done.setCursor(Qt.PointingHandCursor)
        self.btn_done.clicked.connect(self.done)
        h.addWidget(self.btn_done)

    def set_title(self, text):
        self.title._text = text
        self.title.update()


#: 「連続再生」の板の見た目(平ら・暗い半透明・細い薄シアンの縁・ほぼ四角・太い Yu Gothic UI)。
PLAY_PANEL_QSS = """
QFrame#playPanel { background-color: #1f1f1f; border: 1px solid rgba(255, 255, 255, 76);
                   border-radius: 3px; }
#playPanel QWidget { color: #ececec; font-family: "%UIFAM%"; font-size: 14px; font-weight: bold;
                     background: transparent; }
#playPanel QLabel#ppHead { font-size: 17px; color: #ffffff; }
#playPanel QLabel#ppField { color: #d2d2d2; font-size: 13px; }
#playPanel QSpinBox { background: #1d1d1d; border: 1px solid #424242; border-radius: 2px;
                      padding: 4px 0; min-height: 22px; font-size: 15px; }
#playPanel QPushButton#ppStep { padding: 0; min-width: 30px; max-width: 30px; min-height: 30px;
                                max-height: 30px; font-size: 16px; }
#playPanel QSpinBox:focus { border-color: #7fe3ff; }
#playPanel QSpinBox:disabled { color: #747474; border-color: #333333; }
#playPanel QPushButton { background-color: rgba(33, 33, 33, 190); border: 1px solid rgba(255, 255, 255, 54);
                         border-radius: 3px; padding: 7px 16px; }
#playPanel QPushButton:hover { background-color: rgba(52, 52, 52, 215); border-color: #7fe3ff; }
#playPanel QPushButton:checked { background-color: rgba(52, 120, 160, 200); border-color: #7fe3ff; color: #ffffff; }
#playPanel QPushButton#ppBack { padding: 4px 14px; font-size: 13px; }
#playPanel QPushButton#ppStart { font-size: 16px; padding: 9px 16px; border-color: #7fe3ff;
                                 background-color: rgba(53, 53, 53, 220); }
#playPanel QPushButton#ppRecord { font-size: 16px; padding: 9px 16px; }
#playPanel QPushButton#ppRecord:disabled { color: #747474; border-color: #343434; }
#playPanel QComboBox { background: #1d1d1d; border: 1px solid #424242; border-radius: 2px;
                       padding: 5px 8px; min-height: 22px; }
#playPanel QPushButton:focus, #playPanel QPushButton#ppStart:focus,
#playPanel QPushButton#ppRecord:focus, #playPanel QSpinBox:focus { border: 2px solid #7fe3ff; }
#playPanel QSpinBox[padEditing="true"], #playPanel QComboBox[padEditing="true"] {
    background: #2b6a8c; border: 2px solid #7fe3ff; }
#playPanel QComboBox:focus { border-color: #7fe3ff; }
#playPanel QComboBox QAbstractItemView { background: #242424; selection-background-color: #3e3e3e; }
"""


class Toast(QLabel):
    """短い知らせ(「○○ を △△ に入れました」)。親の下のほうの真ん中に出し、
    HOLD_MS 見せてから FADE_MS で消える。続けて出したら前のを置き換える
    (知らせは1つだけ)。押しても後ろへ通す。"""

    HOLD_MS = 2000
    FADE_MS = 450
    MAX_W = 760

    def __init__(self, parent):
        from PySide6.QtCore import QPropertyAnimation
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            # 追加中の帯と同じ青(地 #323232、縁はアクセント)。
            "QLabel#toast { background-color: rgba(50, 50, 50, 235); color: #ffffff;"
            " border: 1px solid rgba(79, 156, 249, 220); border-radius: 3px;"
            " padding: 12px 26px; font-family: '%UIFAM%'; font-size: 15px;"
            " font-weight: bold; }".replace("%UIFAM%", ui_css_family()))
        self._fx = QGraphicsOpacityEffect(self)
        self._fx.setOpacity(1.0)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(self.FADE_MS)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.finished.connect(self.hide)
        from PySide6.QtCore import QTimer
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(self.HOLD_MS)
        self._hold.timeout.connect(self._anim.start)
        self.hide()

    def show_message(self, text):
        self._anim.stop()
        self._hold.stop()
        self.ensurePolished()
        fm = self.fontMetrics()
        self.setText(fm.elidedText(text, Qt.ElideMiddle, self.MAX_W - 60))
        self.adjustSize()
        self._fx.setOpacity(1.0)
        self._place()
        self.show()
        self.raise_()
        self._hold.start()

    def _place(self):
        par = self.parentWidget()
        if par is None:
            return
        w = min(self.sizeHint().width(), self.MAX_W)
        h = self.sizeHint().height()
        self.setGeometry(int((par.width() - w) / 2), int(par.height() - h - 48), w, h)


def added_message(song_title, playlist_title):
    """「曲名 を プレイリスト名 に入れました」。"""
    if playlist_title:
        return "「%s」を「%s」に入れました" % (song_title, playlist_title)
    return "「%s」をプレイリストに入れました" % song_title


class RecordBar(QWidget):
    """プレイリストを録画しているあいだ右の上に出す帯。● 題 N / M・進み・中止。
    終わったら ✓ と、フォルダを開く・閉じる。"""

    cancel_requested = Signal()
    open_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent=None):
        from PySide6.QtWidgets import QProgressBar
        super().__init__(parent)
        self.setObjectName("recordBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(52)
        h = QHBoxLayout(self)
        h.setContentsMargins(40, 0, 40, 0)
        h.setSpacing(14)
        self.dot = QLabel("●")
        self.dot.setObjectName("recDot")
        h.addWidget(self.dot)
        self.title = ElidedText("", "fg_bright", 15, bold=True, elide=True)
        self.title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        h.addWidget(self.title, 1)
        self.count = QLabel("")
        self.count.setObjectName("recCount")
        h.addWidget(self.count)
        self.bar = QProgressBar()
        self.bar.setObjectName("recProgress")
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedSize(220, 8)
        h.addWidget(self.bar)
        self.btn_cancel = QPushButton("中止")
        self.btn_cancel.stage_icon = "close"
        self.btn_open = QPushButton("フォルダを開く")
        self.btn_open.stage_icon = "folder"
        self.btn_close = QPushButton("閉じる")
        self.btn_close.stage_icon = "close"
        for b, sig in ((self.btn_cancel, self.cancel_requested),
                       (self.btn_open, self.open_requested),
                       (self.btn_close, self.close_requested)):
            b.setObjectName("flat")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(sig)
            h.addWidget(b)
        self.set_running("")

    def set_running(self, title):
        self.title._text = title
        self.title.update()
        self.dot.setText("●")
        self.dot.setProperty("done", False)
        self._repolish(self.dot)
        self.count.setText("")
        self.bar.setValue(0)
        self.bar.show()
        self.btn_cancel.show()
        self.btn_open.hide()
        self.btn_close.hide()

    def set_progress(self, i, n, frac):
        self.count.setText("%d / %d" % (i, n))
        self.bar.setValue(int(round(max(0.0, min(1.0, frac)) * 1000)))

    def set_done(self, ok, failed, cancelled):
        """終わった。ok 本数・失敗数。中止なら「中止」。"""
        self.dot.setText("✓" if ok and not cancelled else "■")
        self.dot.setProperty("done", True)
        self._repolish(self.dot)
        if cancelled:
            self.count.setText("中止")
        else:
            self.count.setText("完了" + ("　失敗 %d" % failed if failed else ""))
        self.bar.hide()
        self.btn_cancel.hide()
        self.btn_open.setVisible(bool(ok))
        self.btn_close.show()

    @staticmethod
    def _repolish(w):
        w.style().unpolish(w)
        w.style().polish(w)


class _PadValue:
    """太鼓のキーで値を直せる欄(QSpinBox・QComboBox)の共通部分。

    文字のキーは欄が食べてしまうので、太鼓のキーだけ板(pad_owner)へ回す。"""

    _editing = False
    pad_owner = None

    @property
    def pad_editing(self):
        return self._editing

    @pad_editing.setter
    def pad_editing(self, on):
        self._editing = bool(on)
        self.setProperty("padEditing", self._editing)
        self.style().unpolish(self)
        self.style().polish(self)

    def keyPressEvent(self, ev):
        if self.pad_owner is not None and self.pad_owner.pad.key(ev):
            ev.accept()
            return
        super().keyPressEvent(ev)


class _PadText:
    """太鼓のキーで選べる文字の欄。

    太鼓のキーで来たときは「選んだだけ」(typing=False)で、D・K は次へ、F・J で
    書き始める。マウスや Tab で来たときと、ほかのキーを打ったときはすぐ書ける。"""

    typing = True
    pad_owner = None

    def set_typing(self, on):
        self.typing = bool(on)
        self.setAttribute(Qt.WA_InputMethodEnabled, self.typing)
        self.setProperty("padPicked", not self.typing)
        self.style().unpolish(self)
        self.style().polish(self)

    def click(self):
        self.set_typing(True)
        self.selectAll()

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        if not self.typing:
            self.set_typing(True)

    def mousePressEvent(self, ev):
        if not self.typing:
            self.set_typing(True)
        super().mousePressEvent(ev)

    def keyPressEvent(self, ev):
        if not self.typing:
            if self.pad_owner is not None and self.pad_owner.pad.key(ev):
                ev.accept()
                return
            if ev.text() and ev.text().isprintable():
                self.set_typing(True)
        super().keyPressEvent(ev)


class PadLineEdit(_PadText, QLineEdit):
    pass


class PadPlainTextEdit(_PadText, QPlainTextEdit):
    pass


def _pad_spin():
    from PySide6.QtWidgets import QSpinBox

    class PadSpin(_PadValue, QSpinBox):
        def pad_step(self, d):
            self.stepBy(d)
    return PadSpin()


def _pad_combo():
    from PySide6.QtWidgets import QComboBox

    class PadCombo(_PadValue, QComboBox):
        def value(self):
            return self.currentIndex()

        def pad_step(self, d):
            self.setCurrentIndex(max(0, min(self.count() - 1, self.currentIndex() + d)))
    return PadCombo()


class PlaylistPlayPanel(QWidget):
    """「連続再生」を押すと出る小さな板(窓ではなく選曲の中に重ねる)。
    範囲(何曲目から何曲目まで)・手動/自動・自動の待ち時間・「開始」。"""

    #: 開始 {"start": 0 から, "end": 0 から(含む), "auto": bool, "wait": 秒}。
    started = Signal(object)
    closed = Signal()

    #: 録画 {"start", "end", "mode": "combined"/"each"/"both", "quality": 画質の番号}。
    record_requested = Signal(object)
    sound_requested = Signal(str)

    def __init__(self, count, auto=False, wait=10, wait_range=(3, 60), parent=None,
                 rec_mode="both", rec_quality=None):
        from PySide6.QtWidgets import QFrame
        super().__init__(parent)
        self.setObjectName("playPanelScrim")
        # 板の外を押したら閉じる(後ろは押させない)。
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.frame = QFrame(self)
        self.frame.setObjectName("playPanel")
        self.frame.setStyleSheet(PLAY_PANEL_QSS.replace("%UIFAM%", ui_css_family()))
        v = QVBoxLayout(self.frame)
        v.setContentsMargins(22, 18, 22, 18)
        v.setSpacing(10)
        head = QLabel("連続再生")
        head.setObjectName("ppHead")
        hh = QHBoxLayout()
        hh.addWidget(head)
        hh.addStretch(1)
        self.btn_back = QPushButton("戻る")
        self.btn_back.setObjectName("ppBack")
        self.btn_back.setCursor(Qt.PointingHandCursor)
        self.btn_back.clicked.connect(self.close_panel)
        hh.addWidget(self.btn_back)
        v.addLayout(hh)

        n = max(1, int(count))
        v.addWidget(self._field("範囲"))
        rh = QHBoxLayout()
        rh.setSpacing(8)
        self.sp_from = _pad_spin()
        self.sp_to = _pad_spin()
        for sp in (self.sp_from, self.sp_to):
            sp.setRange(1, n)
            sp.setFixedWidth(56)
            sp.setAlignment(Qt.AlignCenter)
        self.sp_from.setValue(1)
        self.sp_to.setValue(n)
        self.sp_from.valueChanged.connect(lambda x: self.sp_to.setValue(max(x, self.sp_to.value())))
        self.sp_to.valueChanged.connect(lambda x: self.sp_from.setValue(min(x, self.sp_from.value())))
        rh.addWidget(self._stepper(self.sp_from))
        rh.addWidget(QLabel("〜"))
        rh.addWidget(self._stepper(self.sp_to))
        rh.addStretch(1)
        v.addLayout(rh)

        v.addWidget(self._field("再生"))
        mh = QHBoxLayout()
        mh.setSpacing(0)
        self.btn_manual = QPushButton("手動")
        self.btn_auto = QPushButton("自動")
        for b in (self.btn_manual, self.btn_auto):
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumWidth(64)
            mh.addWidget(b)
        self.btn_manual.clicked.connect(lambda: self.set_auto(False))
        self.btn_auto.clicked.connect(lambda: self.set_auto(True))
        mh.addSpacing(16)
        self.sp_wait = _pad_spin()
        lo, hi = wait_range
        self.sp_wait.setRange(int(lo), int(hi))
        try:
            self.sp_wait.setValue(int(wait))
        except (TypeError, ValueError):
            self.sp_wait.setValue(10)
        self.sp_wait.setFixedWidth(66)
        self.sp_wait.setAlignment(Qt.AlignCenter)
        self._wait_box = self._stepper(self.sp_wait)
        self.sp_wait.setMinimumWidth(66)      # 横が詰まっても数字を潰さない
        mh.addWidget(self._wait_box)
        self.lbl_sec = QLabel("秒")
        mh.addSpacing(6)
        mh.addWidget(self.lbl_sec)
        mh.addStretch(1)
        v.addLayout(mh)

        # 録画(まとめて / 曲ごと / 両方・画質)。
        from neotja.dialogs.record_dialog import DEFAULT_QUALITY, QUALITY_PRESETS
        from neotja.player.playlist_record import MODE_LABELS, MODES
        v.addWidget(self._field("録画"))
        rm = QHBoxLayout()
        rm.setSpacing(0)
        self.rec_buttons = {}
        for m in MODES:
            b = QPushButton(MODE_LABELS[m])
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumWidth(64)
            b.clicked.connect(lambda _=False, mode=m: self.set_rec_mode(mode))
            rm.addWidget(b)
            self.rec_buttons[m] = b
        rm.addStretch(1)
        v.addLayout(rm)
        self.cb_quality = _pad_combo()
        for label, q in QUALITY_PRESETS:
            self.cb_quality.addItem(label, q)
        try:
            qi = int(rec_quality if rec_quality is not None else DEFAULT_QUALITY)
        except (TypeError, ValueError):
            qi = DEFAULT_QUALITY
        self.cb_quality.setCurrentIndex(max(0, min(len(QUALITY_PRESETS) - 1, qi)))
        v.addWidget(self.cb_quality)

        v.addSpacing(6)
        bh = QHBoxLayout()
        bh.setSpacing(8)
        self.btn_start = QPushButton("▶  開始")
        self.btn_start.setObjectName("ppStart")
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.clicked.connect(self.start)
        bh.addWidget(self.btn_start, 1)
        self.btn_record = QPushButton("●  録画")
        self.btn_record.setObjectName("ppRecord")
        self.btn_record.setCursor(Qt.PointingHandCursor)
        self.btn_record.clicked.connect(self.record)
        bh.addWidget(self.btn_record, 1)
        v.addLayout(bh)
        self.frame.setFixedWidth(360)   # −・数・＋ が重ならない幅
        self.frame.adjustSize()
        self.set_auto(auto)
        self.set_rec_mode(rec_mode)
        from neotja.player.pad_nav import PadNav
        self.pad = PadNav(self._pad_items, self.sound_requested.emit,
                          first=lambda: self.btn_start)
        for w in (self.sp_from, self.sp_to, self.sp_wait, self.cb_quality):
            w.pad_owner = self
        for b in (self.btn_manual, self.btn_auto, *self.rec_buttons.values()):
            b.clicked.connect(lambda _=False: self.sound_requested.emit("don"))

    def _pad_items(self):
        return ([self.btn_back, self.sp_from, self.sp_to, self.btn_manual, self.btn_auto,
                 self.sp_wait] + list(self.rec_buttons.values())
                + [self.cb_quality, self.btn_start, self.btn_record])

    @staticmethod
    def _stepper(sp):
        """[−][数][＋]。QSpinBox の矢印は数字に重なって読めなかったので
        (2026-11-19)、矢印を消して難易度選択の Stepper と同じ形の −/＋ を並べる。"""
        from PySide6.QtWidgets import QAbstractSpinBox
        sp.setButtonSymbols(QAbstractSpinBox.NoButtons)
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)                  # −・数・＋ の間を同じに
        for text, d in (("−", -1), (None, 0), ("＋", 1)):
            if text is None:
                h.addWidget(sp)
                continue
            b = QPushButton(text)
            b.setObjectName("ppStep")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setAutoRepeat(True)
            b.clicked.connect(lambda _=False, d=d: sp.stepBy(d))
            h.addWidget(b)
        return box

    @staticmethod
    def _field(text):
        lbl = QLabel(text)
        lbl.setObjectName("ppField")
        return lbl

    def set_auto(self, on):
        self.auto = bool(on)
        self.btn_manual.setChecked(not self.auto)
        self.btn_auto.setChecked(self.auto)
        self._wait_box.setEnabled(self.auto)
        self.lbl_sec.setEnabled(self.auto)

    def set_rec_mode(self, mode):
        from neotja.player.playlist_record import MODES
        self.rec_mode = mode if mode in MODES else "both"
        for m, b in self.rec_buttons.items():
            b.setChecked(m == self.rec_mode)

    def set_record_enabled(self, on):
        """録画中は2本目を始めさせない。"""
        self.btn_record.setEnabled(bool(on))

    def options(self):
        return {"start": self.sp_from.value() - 1, "end": self.sp_to.value() - 1,
                "auto": self.auto, "wait": self.sp_wait.value()}

    def record_options(self):
        return {"start": self.sp_from.value() - 1, "end": self.sp_to.value() - 1,
                "mode": self.rec_mode, "quality": self.cb_quality.currentIndex()}

    def start(self):
        self.sound_requested.emit("don")
        self.close_panel(sound=False)       # 先に閉じる(画面が替わると残っていた)
        self.started.emit(self.options())

    def record(self):
        if not self.btn_record.isEnabled():
            return
        self.sound_requested.emit("don")
        self.close_panel(sound=False)
        self.record_requested.emit(self.record_options())

    def open_at(self, anchor):
        """anchor(ボタン)の下に、右をそろえて出す。親いっぱいに広がって外の押下を受ける。"""
        par = self.parentWidget()
        self.setGeometry(par.rect())
        self.frame.adjustSize()
        if anchor is None:          # 真ん中に
            x = (par.width() - self.frame.width()) // 2
            y = (par.height() - self.frame.height()) // 2
        else:
            br = anchor.mapTo(par, anchor.rect().bottomRight())
            x = max(8, min(br.x() - self.frame.width(), par.width() - self.frame.width() - 8))
            y = br.y() + 8
        self.frame.move(int(x), int(y))
        self.show()
        self.raise_()
        self.btn_start.setFocus()

    def close_panel(self, _checked=False, sound=True):
        if self.isVisible():
            if sound:
                self.sound_requested.emit("back")
            self.hide()
            self.closed.emit()

    def mousePressEvent(self, ev):
        if not self.frame.geometry().contains(ev.position().toPoint()):
            self.close_panel()
        ev.accept()

    def keyPressEvent(self, ev):
        if self.pad.key(ev):
            ev.accept()
            return
        if ev.key() == Qt.Key_Escape:
            self.close_panel()
            ev.accept()
            return
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.start()
            ev.accept()
            return
        super().keyPressEvent(ev)


# ----------------------------------------------------------------------
#: 作成/編集の窓の見た目(録画の背景の窓 RecordBackgroundDialog と同じ色・形)。
DIALOG_QSS = """
QDialog#PlaylistDialog { background: #202020; color: #ececec; }
#PlaylistDialog QWidget { color: #ececec; font-family: "%UIFAM%"; font-size: 13px; }
#PlaylistDialog QLabel { background: transparent; border: none; }
#PlaylistDialog QLabel#plHead { font-size: 19px; font-weight: bold; color: #ffffff; }
#PlaylistDialog QLabel#plField { color: #d2d2d2; font-weight: 600; }
#PlaylistDialog QLineEdit, #PlaylistDialog QPlainTextEdit {
    background: #1d1d1d; border: 1px solid #424242; border-radius: 2px;
    padding: 5px 7px; selection-background-color: #356d9b; font-size: 14px;
}
#PlaylistDialog QLineEdit:focus, #PlaylistDialog QPlainTextEdit:focus { border-color: #7fe3ff; }
#PlaylistDialog QLineEdit[padPicked="true"], #PlaylistDialog QPlainTextEdit[padPicked="true"] {
    border: 2px solid #7fe3ff; padding: 4px 6px; }
#PlaylistDialog QPushButton {
    background: #282828; border: 1px solid #54758d; border-radius: 3px;
    padding: 7px 16px; min-height: 20px; font-weight: bold;
}
#PlaylistDialog QPushButton:hover { background: #343434; border-color: #7fe3ff; }
#PlaylistDialog QPushButton:pressed { background: #222222; }
#PlaylistDialog QPushButton:default { border-color: #7fe3ff; background: #353535; }
#PlaylistDialog QPushButton:focus { border: 2px solid #7fe3ff; padding: 6px 15px; }
#PlaylistDialog QPushButton:disabled { color: #747474; border-color: #343434; background: #252525; }
"""


class PlaylistDialog(QDialog):
    """プレイリストの作成/編集。タイトル・説明・ジャケット。

    ジャケットの絵を選ぶ口は pick_image(差し替えられる。試験はファイルの
    窓を出さない)。決まった値は values()。"""

    def __init__(self, pl=None, parent=None, cfg=None, by_pad=False, title=""):
        """by_pad: 太鼓のキーで開いた(文字の欄に入らず「作成」から始める)。
        title: 新しく作るときの最初の題。"""
        super().__init__(parent)
        self.setObjectName("PlaylistDialog")
        editing = pl is not None
        self.setWindowTitle("プレイリストを編集" if editing else "プレイリストを作成")
        self.setModal(True)
        self.setStyleSheet(DIALOG_QSS.replace("%UIFAM%", ui_css_family()))
        self.resize(620, 470)
        self._pl = pl
        self._cfg = cfg or {}
        #: 選び直した絵(None なら替えない)・外したか。
        self.jacket_src = None
        self.clear_jacket = False

        v = QVBoxLayout(self)
        v.setContentsMargins(26, 22, 26, 20)
        v.setSpacing(0)
        head = QLabel(self.windowTitle())
        head.setObjectName("plHead")
        v.addWidget(head)
        v.addSpacing(18)

        body = QHBoxLayout()
        body.setSpacing(24)
        v.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self._field("タイトル"))
        self.ed_title = PadLineEdit((pl or {}).get("title", title))
        self.ed_title.setMinimumHeight(34)
        left.addWidget(self.ed_title)
        left.addSpacing(12)
        left.addWidget(self._field("説明"))
        self.ed_desc = PadPlainTextEdit((pl or {}).get("description", ""))
        self.ed_desc.setTabChangesFocus(True)
        left.addWidget(self.ed_desc, 1)
        body.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(6)
        right.addWidget(self._field("ジャケット"))
        self.jacket = PlaylistJacket(DIALOG_JACKET_PX)
        right.addWidget(self.jacket, 0, Qt.AlignLeft)
        right.addSpacing(6)
        self.btn_pick = QPushButton("画像を選択…")
        self.btn_pick.setCursor(Qt.PointingHandCursor)
        self.btn_pick.clicked.connect(self._pick)
        right.addWidget(self.btn_pick)
        self.btn_clear = QPushButton("外す")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.clicked.connect(self._clear)
        right.addWidget(self.btn_clear)
        right.addStretch(1)
        body.addLayout(right)

        v.addSpacing(20)
        bh = QHBoxLayout()
        bh.setSpacing(10)
        bh.addStretch(1)
        self.btn_cancel = QPushButton("キャンセル")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("保存" if editing else "作成")
        self.btn_ok.setCursor(Qt.PointingHandCursor)
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        bh.addWidget(self.btn_ok)
        bh.addWidget(self.btn_cancel)
        v.addLayout(bh)

        self.ed_title.textChanged.connect(self._sync)
        self._sync()
        self._show_jacket()
        from neotja.player.pad_nav import DialogPad, PadNav, sound_of
        self.pad = DialogPad(self)
        self.pad.nav = PadNav(self._pad_items, lambda k: sound_of(self.parentWidget())(k),
                              first=lambda: self.btn_ok)
        self.pad.nav.moved = self.pad_moved
        self.ed_title.pad_owner = self.ed_desc.pad_owner = self
        if by_pad and self.btn_ok.isEnabled():
            self.btn_ok.setFocus()
        else:
            self.ed_title.setFocus()
            self.ed_title.selectAll()

    def _pad_items(self):
        return [self.ed_title, self.ed_desc, self.btn_pick, self.btn_clear,
                self.btn_ok, self.btn_cancel]

    def keyPressEvent(self, ev):
        """太鼓のキーで部品をたどる。文字を書いているあいだは欄が先に受けるので
        ここへは来ない。書いている途中の Esc は、欄を選んだところへ戻るだけ。"""
        cur = self.focusWidget()
        if self.pad.key(ev):
            ev.accept()
            return
        if ev.key() == Qt.Key_Escape and getattr(cur, "typing", False) and self._pad_used:
            cur.set_typing(False)
            ev.accept()
            return
        super().keyPressEvent(ev)

    #: 太鼓のキーで部品を選んだことがあるか。
    _pad_used = False

    def pad_moved(self, w):
        """太鼓のキーで w を選んだ。文字の欄なら、まだ書き始めない。"""
        self._pad_used = True
        if hasattr(w, "set_typing"):
            w.set_typing(False)

    @staticmethod
    def _field(text):
        lbl = QLabel(text)
        lbl.setObjectName("plField")
        return lbl

    # ------------------------------------------------------------------
    def pick_image(self):
        """絵のファイルを選ぶ。やめたら ""。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "ジャケット", "",
            "画像 (%s);;すべてのファイル (*.*)"
            % " ".join("*" + e for e in playlists.IMAGE_EXTS))
        return path

    def set_jacket_source(self, path):
        """絵を選んだ(pick_image の結果。試験からも)。"""
        if not path or not os.path.isfile(path):
            return
        self.jacket_src = path
        self.clear_jacket = False
        self._show_jacket()

    def _pick(self):
        self.set_jacket_source(self.pick_image())

    def _clear(self):
        self.jacket_src = None
        self.clear_jacket = True
        self._show_jacket()

    def _show_jacket(self):
        px = DIALOG_JACKET_PX
        if self.jacket_src:
            pm = load_jacket_pixmap(self.jacket_src, px)
        elif self.clear_jacket or self._pl is None:
            pm = None
        else:
            pm = playlist_jacket_pixmap(self._pl, self._cfg, px)
        self.jacket.set_pixmap(pm)
        has_own = bool(self.jacket_src) or (
            not self.clear_jacket and self._pl is not None
            and bool(playlists.jacket_path(self._pl)))
        self.btn_clear.setEnabled(has_own)

    def _sync(self):
        self.btn_ok.setEnabled(bool(self.ed_title.text().strip()))

    def values(self):
        """(タイトル, 説明, 新しい絵 または None, 絵を外すか)。"""
        return (self.ed_title.text().strip(), self.ed_desc.toPlainText().strip(),
                self.jacket_src, self.clear_jacket)
