"""NeoTJA MultiEditor のロビー(ルームに入っている間だけ出す窓)。

誰が居て、どこを書いているか。招待コードを渡す・書き出して持ち帰る・出る。
合作はルームの中だけで完結させる(利用者の指定 2026-12-22)ので、
ルームでやることはここに集める。
"""
from __future__ import annotations

import os
import re
import shutil
import zipfile

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap, QIcon
from PySide6.QtWidgets import (QApplication, QFileDialog,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QVBoxLayout,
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


def export_files(tja_path, text, wave_path=""):
    """書き出す中身 [(ファイル名, bytes か 元ファイルの場所)]。

    音源の名前は譜面の WAVE: に合わせる(手元の控えの名前が違っていても、
    書き出した先でそのまま鳴るように)。"""
    stem = os.path.splitext(os.path.basename(tja_path or "合作.tja"))[0]
    body = "\r\n".join(text.split("\n"))
    try:
        data = body.encode("cp932")
    except UnicodeEncodeError:      # 絵文字など。「?」に化けさせない
        data = body.encode("utf-8-sig")
    out = [(stem + ".tja", data)]
    if wave_path and os.path.isfile(wave_path):
        m = re.search(r"^\s*WAVE\s*:\s*(.+?)\s*$", text, re.I | re.M)
        name = (m.group(1) if m else "").replace("\\", "/")
        parts = name.split("/")
        if not name or ":" in name or "" in parts or ".." in parts:
            name = os.path.basename(wave_path)
        out.append((name, wave_path))
    return out


def export_zip(path, tja_path, text, wave_path=""):
    """zip に入れる。中身は「曲名フォルダ/譜面.tja・音源」。"""
    files = export_files(tja_path, text, wave_path)
    stem = os.path.splitext(files[0][0])[0]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, src in files:
            if isinstance(src, bytes):
                zf.writestr("%s/%s" % (stem, name), src)
            else:
                zf.write(src, "%s/%s" % (stem, name))


def export_folder(folder, files):
    """選んだフォルダへ、そのまま並べて置く。"""
    for name, src in files:
        dst = os.path.join(folder, *name.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if isinstance(src, bytes):
            with open(dst, "wb") as f:
                f.write(src)
        elif not (os.path.exists(dst) and os.path.samefile(src, dst)):
            shutil.copyfile(src, dst)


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
        self.btn_code = QPushButton("招待リンクをコピー")
        self.btn_code.clicked.connect(self._copy_code)
        self.btn_export = QPushButton("書き出す…")
        menu = QMenu(self.btn_export)
        menu.addAction("zip", self._export_zip)
        menu.addAction("tja と ogg", self._export_folder)
        self.btn_export.setMenu(menu)
        row.addWidget(self.btn_code)
        row.addWidget(self.btn_export)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        self.btn_next = QPushButton("次のルームへ")
        self.btn_next.clicked.connect(self._mw.collab_next_room)
        row2.addWidget(self.btn_next)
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
        self.btn_next.setVisible(cs.role == "host")
        self.btn_next.setEnabled(len(names) == 1)   # 全員が抜けてから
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

    def allow(self, who, on):
        cs = getattr(self._mw, "_collab", None)
        if cs is not None:
            cs.set_allowed(who, on)

    def _copy_code(self):
        code = self._mw.collab_invite_code()
        if code:
            from neotja.collab import invite_link
            QApplication.clipboard().setText(invite_link(code) or code)
            self._mw.statusBar().showMessage("招待リンクをコピーしました", 4000)

    def _export_source(self):
        mw = self._mw
        try:
            wave = mw.preview_dock.wave_path() or ""
        except Exception:  # noqa: BLE001
            wave = ""
        return mw.current_file or "", mw.editor.toPlainText(), wave

    def _export_start(self):
        return (self._mw.config_data.get("last_open_dir", "")
                or os.path.expanduser("~"))

    def _export_zip(self):
        cur, text, wave = self._export_source()
        stem = os.path.splitext(os.path.basename(cur))[0] or "合作"
        path, _f = QFileDialog.getSaveFileName(
            self, "zip で書き出す", os.path.join(self._export_start(), stem + ".zip"),
            "zip (*.zip)")
        if path:
            self._export_run(lambda: export_zip(path, cur, text, wave), path, wave)

    def _export_folder(self):
        cur, text, wave = self._export_source()
        folder = QFileDialog.getExistingDirectory(
            self, "書き出すフォルダ", self._export_start())
        if not folder:
            return
        files = export_files(cur, text, wave)
        same = [n for n, _s in files if os.path.exists(os.path.join(folder, n))]
        if same and QMessageBox.question(
                self, "書き出す", "同じ名前のファイルがあります。上書きしますか?\n\n"
                + "\n".join(same)) != QMessageBox.Yes:
            return
        self._export_run(lambda: export_folder(folder, files), folder, wave)

    def _export_run(self, work, where, wave):
        try:
            work()
        except OSError as e:
            QMessageBox.warning(self, "書き出す", "書き出せませんでした:\n%s" % e)
            return
        self._mw.statusBar().showMessage(
            ("書き出しました: %s" if wave else
             "書き出しました(音源がまだ無いので譜面だけです): %s") % where, 6000)

    def _leave(self):
        if QMessageBox.question(self, "退室", "ルームから出ますか？") != QMessageBox.Yes:
            return
        self._mw.collab_stop()
        self.close()
