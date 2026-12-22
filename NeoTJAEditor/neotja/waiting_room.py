"""合作(NeoTJA MultiEditor)の待合室(利用者の指定 2026-12-23)。

「ルームを作成」「ルームに入室」のあと、Editor に入る前に居る画面。
参加者・招待コード・使う TJA・チャットがここにそろい、ホストが「合作を開始」を
押すと全員が Editor に入る。

起動画面と同じく**並べて合図を出すだけ**で、通信や譜面の用意は MainWindow
の側が行う。見た目の部品(ガラスのカード・背景の光・QSS)も起動画面の
ものをそのまま使う。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QTextEdit,
                               QVBoxLayout, QWidget)

from neotja.settings import icon_path
from neotja.start_screen import (COLUMN_WIDTH, COURSE_COLOR_KEY, ElidedText,
                                 GlassCard, StartScreen, _icon_pixmap)
from neotja.theme import COLORS, glass_colors
from neotja.theme import rgba as _rgba, with_alpha as _c

#: 参加者1人ぶんの行の高さ。10人でも縦に収まる高さにする。
PERSON_ROW_HEIGHT = 44
#: チャット1通の長さの上限(文字)。
CHAT_MAX = 200


def _label(text, name):
    lbl = QLabel(text)
    lbl.setObjectName(name)
    return lbl


class PersonRow(QWidget):
    """参加者1人の行。自分の行だけ、自分の色を敷いて見分ける。"""

    kick_clicked = Signal(str)

    def __init__(self, name, color, is_host, is_me, can_kick, parent=None):
        super().__init__(parent)
        self.name, self.is_me = name, bool(is_me)
        self._color = QColor(color)
        self.setFixedHeight(PERSON_ROW_HEIGHT)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 0, 8, 0)
        h.setSpacing(12)
        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet("background-color: %s; border-radius: 5px;" % color)
        h.addWidget(dot)
        lab = _label(name, "person")
        if self.is_me:
            lab.setStyleSheet("color: %s; font-weight: bold;" % color)
        h.addWidget(lab)
        if is_host:
            h.addWidget(_label("👑", "crown"))
        h.addStretch(1)
        self.btn_kick = None
        if can_kick:
            self.btn_kick = QPushButton("キック")
            self.btn_kick.setObjectName("ghost")
            self.btn_kick.clicked.connect(lambda: self.kick_clicked.emit(self.name))
            h.addWidget(self.btn_kick)

    def paintEvent(self, ev):
        if not self.is_me:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(_c(self._color, 0.16))
        p.drawRoundedRect(self.rect().adjusted(0, 2, 0, -2), 8, 8)
        p.end()


class WaitingRoom(QWidget):
    """待合室。host=True ならホスト用(招待・TJA 選び・開始ができる)。"""

    leave_requested = Signal()
    start_requested = Signal()
    #: 使う TJA: 新しく作る / 手元のものを写して使う
    tja_new_requested = Signal()
    tja_pick_requested = Signal()
    #: この人を外す(名前)。ホストだけ。
    kick_requested = Signal(str)
    #: チャットを送る(本文)
    chat_sent = Signal(str)

    def __init__(self, host=True, max_people=10, parent=None):
        super().__init__(parent)
        self.setObjectName("waitingRoom")
        self._host = bool(host)
        self._max = int(max_people)
        self._code = ""

        outer = QHBoxLayout(self)
        outer.setContentsMargins(32, 34, 32, 28)
        outer.addStretch(0)
        col = QWidget()
        col.setMaximumWidth(COLUMN_WIDTH)
        col.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        outer.addWidget(col, 1)
        outer.addStretch(0)
        v = QVBoxLayout(col)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(12)
        pix = _icon_pixmap(icon_path(False), 26)
        if pix is not None:
            ic = QLabel()
            ic.setPixmap(pix)
            head.addWidget(ic, 0, Qt.AlignVCenter)
        head.addWidget(_label("MULTI", "sideHead"), 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.btn_leave = QPushButton("退室")
        self.btn_leave.clicked.connect(self.leave_requested)
        head.addWidget(self.btn_leave, 0, Qt.AlignVCenter)
        v.addLayout(head)
        v.addSpacing(18)

        body = QHBoxLayout()
        body.setSpacing(28)
        v.addLayout(body, 1)

        # --- 左: 参加者 ----------------------------------------------------
        people = GlassCard(radius=14)
        pv = QVBoxLayout(people)
        pv.setContentsMargins(12, 20, 12, 18)
        pv.setSpacing(0)
        ph = QHBoxLayout()
        ph.setContentsMargins(10, 0, 10, 0)
        ph.addWidget(_label("参加者", "h1"))
        ph.addStretch(1)
        self.lbl_count = _label("", "dim13")
        ph.addWidget(self.lbl_count, 0, Qt.AlignBottom)
        pv.addLayout(ph)
        pv.addSpacing(10)
        self._people = QVBoxLayout()
        self._people.setSpacing(0)
        pv.addLayout(self._people)
        pv.addStretch(1)
        body.addWidget(people, 2)

        # --- 右: 使う TJA → 招待コード → チャット → 開始 --------------------------------
        right = QVBoxLayout()
        right.setSpacing(0)
        tja = GlassCard(radius=14, accent=True)
        tv = QVBoxLayout(tja)
        tv.setContentsMargins(22, 20, 22, 22)
        tv.setSpacing(0)
        tv.addWidget(_label("使用する TJA", "h1"))
        tv.addSpacing(14)
        tl = QHBoxLayout()
        tl.setSpacing(6)
        names = QVBoxLayout()
        names.setSpacing(4)
        self._tja_names = names
        tl.addLayout(names, 1)
        self._tja_chips = QHBoxLayout()
        self._tja_chips.setSpacing(6)
        tl.addLayout(self._tja_chips)
        tv.addLayout(tl)
        self.btn_new = QPushButton("新規作成")
        self.btn_new.clicked.connect(self.tja_new_requested)
        self.btn_pick = QPushButton("TJA を選択…")
        self.btn_pick.clicked.connect(self.tja_pick_requested)
        if self._host:
            tv.addSpacing(18)
            tb = QHBoxLayout()
            tb.setSpacing(10)
            tb.addWidget(self.btn_new)
            tb.addWidget(self.btn_pick)
            tb.addStretch(1)
            tv.addLayout(tb)
        else:
            self.btn_new.hide()
            self.btn_pick.hide()
        right.addWidget(tja)

        self.lbl_code = QLabel("用意しています…")
        self.lbl_code.setObjectName("code")
        self.lbl_code.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.btn_copy = QPushButton("コピー")
        self.btn_copy.setObjectName("small")
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._copy)
        if self._host:
            right.addSpacing(16)
            inv = GlassCard(radius=14)
            iv = QHBoxLayout(inv)
            iv.setContentsMargins(22, 14, 22, 14)
            iv.setSpacing(18)
            iv.addWidget(_label("招待コード", "h1"))
            iv.addWidget(self.lbl_code, 1)
            iv.addWidget(self.btn_copy)
            right.addWidget(inv)
        else:
            self.lbl_code.setParent(self)
            self.lbl_code.hide()
            self.btn_copy.setParent(self)
            self.btn_copy.hide()

        right.addSpacing(16)
        chat = GlassCard(radius=14)
        cv = QVBoxLayout(chat)
        cv.setContentsMargins(22, 18, 22, 18)
        cv.setSpacing(10)
        cv.addWidget(_label("チャット", "h1"))
        self.chat_log = QTextEdit()
        self.chat_log.setObjectName("chatLog")
        self.chat_log.setReadOnly(True)
        self.chat_log.setMinimumHeight(60)
        self.chat_log.document().setDocumentMargin(0)
        cv.addWidget(self.chat_log, 1)
        cr = QHBoxLayout()
        cr.setSpacing(10)
        self.ed_chat = QLineEdit()
        self.ed_chat.setObjectName("chatEdit")
        self.ed_chat.setMaxLength(CHAT_MAX)
        self.ed_chat.returnPressed.connect(self._send_chat)
        cr.addWidget(self.ed_chat, 1)
        self.btn_chat = QPushButton("送信")
        self.btn_chat.clicked.connect(self._send_chat)
        cr.addWidget(self.btn_chat)
        cv.addLayout(cr)
        right.addWidget(chat, 1)
        right.addSpacing(16)
        self.btn_start = QPushButton("合作を開始" if self._host
                                     else "ホストの開始を待っています")
        self.btn_start.setObjectName("playerLaunch")
        self.btn_start.setMinimumHeight(60)
        self.btn_start.clicked.connect(self.start_requested)
        right.addWidget(self.btn_start)
        body.addLayout(right, 3)

        self.set_people([])
        self.set_tja("", "", [])
        self.refresh_theme()

    # ------------------------------------------------------------------
    def set_code(self, code, note=""):
        """招待コードを入れる。まだ無ければ code="" で note だけ出す。"""
        self._code = str(code or "")
        self.lbl_code.setText(self._code or str(note or ""))
        self.lbl_code.setToolTip(self._code)
        self.btn_copy.setEnabled(bool(self._code))

    def _copy(self):
        if self._code:
            QApplication.clipboard().setText(self._code)

    # ------------------------------------------------------------------
    def _send_chat(self):
        text = self.ed_chat.text().strip()
        if text:
            self.ed_chat.clear()
            self.chat_sent.emit(text)

    def add_chat(self, name, color, text):
        """届いた(送った)チャットを足す。本文は文字としてだけ入れる
        (HTML として読ませない。相手の書いたものなので)。"""
        c = QTextCursor(self.chat_log.document())
        c.movePosition(QTextCursor.End)
        if not self.chat_log.document().isEmpty():
            c.insertBlock()
        f = QTextCharFormat()
        f.setForeground(QColor(color))
        f.setFontWeight(700)
        c.insertText(str(name) + "  ", f)
        f = QTextCharFormat()
        f.setForeground(QColor(COLORS["fg"]))
        c.insertText(" ".join(str(text).split())[:CHAT_MAX], f)
        bar = self.chat_log.verticalScrollBar()
        bar.setValue(bar.maximum())

    # ------------------------------------------------------------------
    @staticmethod
    def _empty(layout):
        while layout.count():
            w = layout.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()

    def set_people(self, people):
        """people: [(名前, 色, ホストか, 自分か)]。ホストを先頭に渡す。"""
        self._empty(self._people)
        self.lbl_count.setText("%d / %d" % (len(people), self._max))
        for name, color, is_host, is_me in people:
            row = PersonRow(name, color, is_host, is_me,
                            can_kick=self._host and not is_me)
            row.kick_clicked.connect(self.kick_requested)
            self._people.addWidget(row)

    def set_tja(self, title, subtitle, courses):
        """使う TJA の題名・副題・難易度。決まるまでホストは開始できない。"""
        title, subtitle = str(title or ""), str(subtitle or "")
        self._empty(self._tja_names)
        self._empty(self._tja_chips)
        self._tja_names.addWidget(ElidedText(
            title or "未選択", "fg_bright" if title else "fg_dim", 16,
            bold=bool(title), elide=True))
        if subtitle:
            self._tja_names.addWidget(ElidedText(subtitle, "fg_dim", 13, elide=True))
        for c in courses or []:
            self._tja_chips.addWidget(self._chip(
                c, COLORS.get(COURSE_COLOR_KEY.get(c, "fg_dim"), COLORS["fg_dim"])))
        ready = self._host and bool(title)
        self.btn_start.setEnabled(ready)
        # 押せないときの見た目は、起動画面の鍵つきボタンと同じにする。
        self.btn_start.setProperty("locked", not ready)
        self.btn_start.style().unpolish(self.btn_start)
        self.btn_start.style().polish(self.btn_start)

    @staticmethod
    def _chip(text, color):
        g = glass_colors()
        chip = QLabel(text)
        chip.setFixedHeight(20)
        chip.setStyleSheet(
            "QLabel { color: %s; background-color: %s; border: 1px solid %s;"
            " border-radius: 5px; padding: 0px 7px; font-size: 12px;"
            " font-weight: bold; }"
            % (color, _rgba(_c(color, g["chip_fill_alpha"])),
               _rgba(_c(color, g["chip_border_alpha"]))))
        return chip

    # ------------------------------------------------------------------
    #: 背景は起動画面と同じ光。
    paintEvent = StartScreen.paintEvent

    def refresh_theme(self):
        g = glass_colors()
        self.setStyleSheet(StartScreen._qss() + """
        QLabel#person { color: %s; font-size: 15px; }
        QLabel#code { font-family: Consolas, monospace; font-size: 13px; }
        QLabel#crown { font-family: "Segoe UI Emoji"; font-size: 15px; }
        QTextEdit#chatLog { border: none; font-size: 14px; }
        QLineEdit#chatEdit { background-color: %s; border: 1px solid %s; border-radius: 9px;
                             padding: 8px 12px; font-size: 13px; }
        QLineEdit#chatEdit:focus { border: 1px solid %s; }
        QPushButton#small { padding: 5px 14px; font-size: 12px; border-radius: 7px; }
        QPushButton#small:disabled { color: %s; }
        """ % (COLORS["fg_bright"], _rgba(g["btn_fill"]), _rgba(g["btn_border"]),
               COLORS["accent"], COLORS["fg_dim"]))
        self.update()
