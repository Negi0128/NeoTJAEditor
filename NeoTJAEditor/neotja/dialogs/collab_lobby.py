"""NeoTJA MultiEditor のロビー(ルームに入っている間だけ出す窓)。

誰が居て、どこを書いているか。招待コードを渡す・zip で持ち帰る・出る。
合作はルームの中だけで完結させる(利用者の指定 2026-12-22)ので、
ルームでやることはここに集める。
"""
from __future__ import annotations

import os
import zipfile

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from neotja.chat_panel import ChatPanel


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


class CollabLobby(QWidget):
    """ルームの窓。main_window の合作の仕組み(collab_*)を呼ぶだけ。"""

    def __init__(self, main_window):
        super().__init__(main_window, Qt.Tool)
        self._mw = main_window
        self.setWindowTitle("ルーム")
        self.resize(420, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        self.lbl_head = QLabel("")
        self.lbl_head.setStyleSheet("font-weight:600;")
        lay.addWidget(self.lbl_head)
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SingleSelection)
        self.list.currentItemChanged.connect(lambda *_: self._sync_buttons())
        lay.addWidget(self.list, 1)

        # 選んだ人について: 位置へ飛ぶ・視点を追う・再生を合わせる(既定は全部切)。
        who_row = QHBoxLayout()
        self.btn_jump = QPushButton("相手の位置へ")
        self.btn_jump.clicked.connect(self._jump)
        self.chk_view = QCheckBox("視点を追従")
        self.chk_view.toggled.connect(self._toggle_view)
        self.chk_play = QCheckBox("再生を同期")
        self.chk_play.toggled.connect(self._toggle_play)
        who_row.addWidget(self.btn_jump)
        who_row.addWidget(self.chk_view)
        who_row.addWidget(self.chk_play)
        who_row.addStretch(1)
        self.btn_kick = QPushButton("キック")
        self.btn_kick.clicked.connect(self._kick)
        who_row.addWidget(self.btn_kick)
        lay.addLayout(who_row)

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
            return
        names = cs.people()
        self.lbl_head.setText("参加者 %d人" % len(names))
        self.btn_code.setEnabled(cs.role == "host")
        text = self._mw.editor.toPlainText()
        here = cs.peers_here()
        my_pos = self._mw.editor.textCursor().position()
        sel = self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None
        self.list.clear()
        for who in names:
            me = who == cs.name
            pos = my_pos if me else (here.get(who, (None,))[0])
            where = where_of(text, pos) if pos is not None else ""
            label = who + (" 👑" if who == cs.host_name() else "")
            if where:
                label += "   " + where
            it = QListWidgetItem(_dot(self._mw._collab_peer_color(who)), label)
            it.setData(Qt.UserRole, who)
            if me:              # 自分の行は名前を自分の色にして見分ける
                it.setForeground(QColor(self._mw._collab_peer_color(who)))
            self.list.addItem(it)
            if who == sel:
                self.list.setCurrentItem(it)
        self._sync_buttons()

    def _selected(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it is not None else ""

    def _sync_buttons(self):
        cs = getattr(self._mw, "_collab", None)
        who = self._selected()
        other = bool(cs is not None and cs.is_on() and who and who != cs.name)
        self.btn_jump.setEnabled(other)
        self.btn_kick.setVisible(cs is not None and cs.role == "host")
        self.btn_kick.setEnabled(other)
        for chk, cur in ((self.chk_view, self._mw.collab_follow_view_who),
                         (self.chk_play, self._mw.collab_sync_play_who)):
            chk.setEnabled(other)
            chk.blockSignals(True)
            chk.setChecked(bool(other and cur == who))
            chk.blockSignals(False)

    def _jump(self):
        who = self._selected()
        if who:
            self._mw.collab_jump_to(who)

    def _toggle_view(self, on):
        who = self._selected()
        self._mw.collab_follow_view_who = who if on else ""
        if on:
            self._mw.collab_jump_to(who)

    def _toggle_play(self, on):
        who = self._selected()
        self._mw.collab_sync_play_who = who if on else ""

    def _say(self, text):
        cs = getattr(self._mw, "_collab", None)
        if cs is not None:
            cs.send_chat(text)

    def add_chat(self, who, text):
        self.chat.add(who, self._mw._collab_peer_color(who), text)

    def _kick(self):
        self._mw.collab_kick(self._selected())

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
