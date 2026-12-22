"""NeoTJA MultiEditor のロビー(ルームに入っている間だけ出す窓)。

誰が居て、どこを書いているか。招待コードを渡す・zip で持ち帰る・出る。
合作はルームの中だけで完結させる(利用者の指定 2026-12-22)ので、
ルームでやることはここに集める。
"""
from __future__ import annotations

import os
import zipfile

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap, QIcon
from PySide6.QtWidgets import (QApplication, QFileDialog,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from neotja.chat_panel import ChatPanel
from neotja.theme import COLORS, rgba, with_alpha


def _dot(color):
    pm = QPixmap(14, 14)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(1, 1, 12, 12)
    p.end()
    return QIcon(pm)


def where_of(text, pos):
    """文字の位置 → 「おに 12小節」のような居場所。分からなければ空。"""
    from neotja import collab_ot
    try:
        ln = text.count("\n", 0, max(0, min(len(text), int(pos))))
        idx = collab_ot.measure_index(text)
        got = idx[ln] if 0 <= ln < len(idx) else None
    except Exception:  # noqa: BLE001
        return ""
    if not got:
        return ""
    course, measure = got
    return "%s %d小節" % (course or "?", measure)


def export_zip(path, tja_path, text, wave_path=""):
    """譜面(と音源)を zip に入れる。中身は「曲名フォルダ/譜面.tja・音源」。"""
    stem = os.path.splitext(os.path.basename(tja_path or "合作.tja"))[0]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("%s/%s.tja" % (stem, stem),
                    text.encode("cp932", errors="replace"))
        if wave_path and os.path.isfile(wave_path):
            zf.write(wave_path, "%s/%s" % (stem, os.path.basename(wave_path)))


class LobbyRow(QWidget):
    """参加者1人の行。自分以外に「視点追従」、ホストの画面だけ
    「詳細編集を許可」「キック」も付く。"""

    def __init__(self, lobby, who, color, is_host, is_me, can_manage):
        super().__init__()
        # 選んだ行の色が透けるように、文字の後ろは塗らない。
        self.setStyleSheet("QWidget, QLabel { background: transparent; }")
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 3, 6, 3)
        h.setSpacing(8)
        dot = QLabel()
        dot.setPixmap(_dot(color).pixmap(14, 14))
        h.addWidget(dot)
        name = QLabel(who + ("  👑" if is_host else ""))
        # 自分の行は名前を自分の色にして見分ける。
        name.setStyleSheet("font-weight: bold;%s" % (" color: %s;" % color if is_me else ""))
        h.addWidget(name)
        self.lbl_where = QLabel("")
        self.lbl_where.setStyleSheet("color: %s;" % COLORS["fg_dim"])
        h.addWidget(self.lbl_where)
        h.addStretch(1)
        self.btn_follow = self.btn_allow = self.btn_kick = None
        if not is_me:
            self.btn_follow = QPushButton("視点追従")
            self.btn_follow.setCheckable(True)
            self.btn_follow.setToolTip("この人の見ている所と、再生・停止に合わせます")
            self.btn_follow.clicked.connect(
                lambda on: lobby.follow(who if on else ""))
            h.addWidget(self.btn_follow)
        if can_manage:
            self.btn_allow = QPushButton("詳細編集を許可")
            self.btn_allow.setCheckable(True)
            self.btn_allow.setToolTip("BPM・拍子記号・歌詞・小節の増減・文字エディタも書けるようにします")
            self.btn_allow.clicked.connect(lambda on: lobby.allow(who, on))
            h.addWidget(self.btn_allow)
            self.btn_kick = QPushButton("キック")
            self.btn_kick.clicked.connect(lambda: lobby._mw.collab_kick(who))
            h.addWidget(self.btn_kick)
        for b in (self.btn_follow, self.btn_allow, self.btn_kick):
            if b is not None:
                b.setFocusPolicy(Qt.NoFocus)
                b.setStyleSheet("QPushButton { padding: 3px 12px; background: %s; }"
                                "QPushButton:checked { color: %s; background: %s;"
                                " border: 1px solid %s; font-weight: bold; }"
                                % (COLORS["bg"], COLORS["bg"], COLORS["accent"],
                                   COLORS["fg_bright"]))


class CollabLobby(QWidget):
    """ルームの窓。main_window の合作の仕組み(collab_*)を呼ぶだけ。"""

    def __init__(self, main_window):
        super().__init__(main_window, Qt.Tool)
        self._mw = main_window
        self._shown = None      # いま並べている顔ぶれ(変わったら並べ直す)
        self.setWindowTitle("ルーム")
        self.resize(600, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        self.lbl_head = QLabel("")
        self.lbl_head.setStyleSheet("font-weight:600;")
        lay.addWidget(self.lbl_head)
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.NoSelection)
        self.list.setFocusPolicy(Qt.NoFocus)
        # 人と人の境目に薄い線(利用者の指定 2026-12-24)。
        self.list.setStyleSheet(
            "QListWidget::item { border: none; border-bottom: 1px solid %s; }"
            % rgba(with_alpha(COLORS["fg_dim"], 0.45)))
        lay.addWidget(self.list, 1)

        head = QLabel("CHAT")
        head.setStyleSheet("font-weight: bold; letter-spacing: 3px;")
        lay.addWidget(head)
        self.chat = ChatPanel()
        self.chat.sent.connect(self._say)
        lay.addWidget(self.chat, 1)
        cs = getattr(main_window, "_collab", None)
        if cs is not None:
            for who, text in cs.chat_log:
                self.add_chat(who, text)

        row = QHBoxLayout()
        self.btn_code = QPushButton("招待コードをコピー")
        self.btn_code.clicked.connect(self._copy_code)
        self.btn_zip = QPushButton("zip で書き出す…")
        self.btn_zip.clicked.connect(self._export)
        row.addWidget(self.btn_code)
        row.addWidget(self.btn_zip)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        row2.addStretch(1)
        self.btn_leave = QPushButton("退室")
        self.btn_leave.clicked.connect(self._leave)
        row2.addWidget(self.btn_leave)
        lay.addLayout(row2)
        # 相手の居場所は here が届くたびに変わる。まとめて直す。
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    # ------------------------------------------------------------------
    def refresh(self):
        cs = getattr(self._mw, "_collab", None)
        if cs is None or not cs.is_on():
            self.lbl_head.setText("ルームに入っていません")
            self.list.clear()
            self._shown = None
            return
        names = cs.people()
        self.lbl_head.setText("参加者 %d人" % len(names))
        self.btn_code.setEnabled(cs.role == "host")
        text = self._mw.editor.toPlainText()
        here = cs.peers_here()
        my_pos = self._mw.editor.textCursor().position()
        host = cs.host_name()
        shown = (cs.role, cs.name, host, tuple(names))
        # 0.5秒ごとに来るので、顔ぶれが同じ間は行を作り直さない
        # (作り直すと、押している最中のボタンが消える)。
        if shown != self._shown:
            self._shown = shown
            self.list.clear()
            for who in names:
                row = LobbyRow(self, who, self._mw._collab_peer_color(who),
                               who == host, who == cs.name,
                               cs.role == "host" and who != cs.name)
                it = QListWidgetItem()
                it.setData(Qt.UserRole, who)
                it.setSizeHint(QSize(0, 38))
                self.list.addItem(it)
                self.list.setItemWidget(it, row)
        for i, who in enumerate(names):
            row = self.list.itemWidget(self.list.item(i))
            pos = my_pos if who == cs.name else (here.get(who, (None,))[0])
            row.lbl_where.setText(where_of(text, pos) if pos is not None else "")
            if row.btn_follow is not None:
                row.btn_follow.setChecked(who == self._mw.collab_follow_who)
            if row.btn_allow is not None:
                row.btn_allow.setChecked(who in cs.allowed)

    def _say(self, text):
        cs = getattr(self._mw, "_collab", None)
        if cs is not None:
            cs.send_chat(text)

    def add_chat(self, who, text):
        self.chat.add(who, self._mw._collab_peer_color(who), text)

    def follow(self, who):
        self._mw.collab_follow(who)
        self.refresh()

    def allow(self, who, on):
        cs = getattr(self._mw, "_collab", None)
        if cs is not None:
            cs.set_allowed(who, on)

    def _copy_code(self):
        code = self._mw.collab_invite_code()
        if code:
            QApplication.clipboard().setText(code)
            self._mw.statusBar().showMessage("招待コードをコピーしました", 4000)

    def _export(self):
        mw = self._mw
        cur = mw.current_file or ""
        stem = os.path.splitext(os.path.basename(cur))[0] or "合作"
        start = os.path.join(mw.config_data.get("last_open_dir", "") or
                             os.path.expanduser("~"), stem + ".zip")
        path, _f = QFileDialog.getSaveFileName(self, "zip で書き出す", start, "zip (*.zip)")
        if not path:
            return
        try:
            wave = mw.preview_dock.wave_path() or ""
        except Exception:  # noqa: BLE001
            wave = ""
        try:
            export_zip(path, cur, mw.editor.toPlainText(), wave)
        except OSError as e:
            QMessageBox.warning(self, "zip で書き出す", "書き出せませんでした:\n%s" % e)
            return
        mw.statusBar().showMessage("書き出しました: %s" % path, 6000)

    def _leave(self):
        if QMessageBox.question(self, "退室", "ルームから出ますか？") != QMessageBox.Yes:
            return
        self._mw.collab_stop()
        self.close()
