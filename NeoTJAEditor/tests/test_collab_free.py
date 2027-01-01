"""合作「みんな同時に書く」: 本物の窓2つを本物の通信でつなぐ。"""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from gui_support import editor_session, open_test_chart, real_qt_test, close_test_editor


def _wait(cond, sec=8.0):
    from PySide6.QtTest import QTest
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if cond():
            return True
        QTest.qWait(20)
    return cond()


def _type_at(win, needle, text):
    from PySide6.QtGui import QTextCursor
    doc = win.editor.toPlainText()
    pos = doc.index(needle)
    c = win.editor.textCursor()
    c.setPosition(pos)
    win.editor.setTextCursor(c)
    c.insertText(text)


class FreeEditTest(unittest.TestCase):
    def _check_rights(self, host, guest, hs, gs):
        """許可の無い人の制限 → 許可すると外れる(利用者の指定 2026-12-23)。"""
        same = lambda: guest.editor.toPlainText() == host.editor.toPlainText()
        first = host.editor.toPlainText()
        self.assertTrue(guest._collab_limited)
        self.assertTrue(guest.editor.isReadOnly())
        self.assertFalse(guest.fld_title.isEnabled())
        self.assertFalse(host._collab_limited)
        # どの口から来ても(小節の削除・BPM・歌詞)、手元で戻して配らない。
        c = guest.editor.textCursor()
        c.setPosition(first.index("4000,"))
        guest.editor.setTextCursor(c)
        guest._measure_op("del")
        self.assertTrue(_wait(lambda: guest.editor.toPlainText() == first))
        for line in ("#BPMCHANGE 200\n", "#LYRIC あ\n"):
            _type_at(guest, "4000,", line)
            self.assertTrue(_wait(lambda: guest.editor.toPlainText() == first))
        _wait(lambda: False, 0.2)
        self.assertEqual(host.editor.toPlainText(), first)
        # 音符と HS は書ける。
        _type_at(guest, "4000,", "#SCROLL 1.5\n")
        self.assertTrue(_wait(lambda: "#SCROLL 1.5" in host.editor.toPlainText() and same()))
        guest._undo_here(False)
        self.assertTrue(_wait(lambda: host.editor.toPlainText() == first and same()), host.editor.toPlainText() + "|G|" + guest.editor.toPlainText())
        # 作譜モードの「置く」も通る(2026-12-22〜24 はここが落ちていて、
        # 合作でなくても音符や BPM が置けなかった)。命令は許可が要る。
        guest._apply_chart_op({"kind": "key", "a": (3, 1), "grid": 4, "char": "2"})
        self.assertTrue(_wait(lambda: "4200," in host.editor.toPlainText() and same()))
        guest._undo_here(False)
        self.assertTrue(_wait(lambda: host.editor.toPlainText() == first and same()), host.editor.toPlainText() + "|G|" + guest.editor.toPlainText())
        guest._apply_chart_op({"kind": "command", "a": (3, 0), "grid": 4,
                               "name": "BPMCHANGE", "value": 200})
        self.assertTrue(_wait(lambda: guest.editor.toPlainText() == first))
        _wait(lambda: False, 0.2)
        self.assertEqual(host.editor.toPlainText(), first)
        # ゴーゴーは置いた小節の終わりで閉じ、隣に置くと1本につながる。
        ce = guest.preview_dock.chart_edit
        for m, want in ((1, "#GOGOSTART\n2000,\n#GOGOEND\n3000,"),
                        (2, "#GOGOSTART\n2000,\n3000,\n#GOGOEND\n4000,")):
            with mock.patch.object(ce, "_cursor_addr", lambda m=m: (m, 0)):
                ce.toggle_gogo_at_cursor()
            self.assertTrue(_wait(lambda: want in host.editor.toPlainText() and same()),
                            host.editor.toPlainText())
        guest._undo_here(False)
        guest._undo_here(False)
        self.assertTrue(_wait(lambda: host.editor.toPlainText() == first and same()), host.editor.toPlainText() + "|G|" + guest.editor.toPlainText())
        # 手元の歯止めをすり抜けて届いても、ホストが受け取らない。
        guest._collab_limited = False
        _type_at(guest, "4000,", "#BPMCHANGE 200\n")
        guest._collab_limited = True
        self.assertTrue(_wait(lambda: guest.editor.toPlainText() == first))
        self.assertEqual(host.editor.toPlainText(), first)
        # 許可すると全部書ける。
        hs.set_allowed("ゲスト", True)
        self.assertTrue(_wait(lambda: not guest._collab_limited))
        self.assertTrue(guest.fld_title.isEnabled())
        self.assertFalse(guest._collab_revert)

    def _check_steady_typing(self, host, guest):
        """相手が 0.6 秒より短い間隔で書き続けても、音符が画面に出る。"""
        from PySide6.QtGui import QTextCursor

        def drawn():
            d = host.preview_dock._last_preview_data or {}
            return len(d.get("notes") or ())
        before, seen = drawn(), []
        lines = host.editor.toPlainText()
        end = time.monotonic() + 2.0
        i = 0
        while time.monotonic() < end:
            c = guest.editor.textCursor()
            at = guest.editor.toPlainText().rindex(",")
            c.setPosition(at)
            c.insertText("1")
            i += 1
            t = time.monotonic() + 0.1
            _wait(lambda: time.monotonic() > t, 1)
            seen.append(drawn())
        self.assertGreater(seen[-1], before, "書き続けている間も出る")
        c = guest.editor.textCursor()
        at = guest.editor.toPlainText().rindex(",")
        c.setPosition(at - i)
        c.setPosition(at, QTextCursor.KeepAnchor)
        c.removeSelectedText()
        self.assertTrue(_wait(lambda: host.editor.toPlainText() == lines))

    def _check_seek_while_playing(self, host, guest, hs):
        """再生したまま別の所へ飛んでも、追っている側がそろう
        (利用者の報告 2026-12-23)。"""
        hd, gd = host.preview_dock, guest.preview_dock
        gap = lambda: abs(host._collab_sync.position() - guest._collab_sync.position())
        # 音源を渡した形にする(無いと、譜面が変わるたびに無音を作り直して止まる)。
        shutil.copy(hd.wave_path(), os.path.dirname(guest.current_file))
        gd._wave_reload = True
        guest._force_update()
        self.assertTrue(_wait(lambda: gd.wave_path() and gd.audio._loaded))
        _wait(lambda: False, 0.5)
        guest.collab_follow("ホスト")
        hd.seek_to_seconds(0.0)
        self.assertTrue(_wait(lambda: hd.audio.is_playing() and gd.audio.is_playing()))
        _wait(lambda: False, 0.5)
        hd.seek_to_seconds(4.0, play=False)
        self.assertTrue(_wait(lambda: gd.audio.is_playing() and gap() < 0.25
                              and guest._collab_sync.position() > 3.9, 2.0),
                        "ずれ %.2f 秒" % gap())
        hd.set_playback_speed(0.5, save=False)
        self.assertTrue(_wait(lambda: gd.playback_speed() == 0.5, 2.0))
        hd.audio.pause()
        self.assertTrue(_wait(lambda: not gd.audio.is_playing(), 2.0))
        guest.collab_follow("")
        self.assertTrue(_wait(lambda: gd.playback_speed() == 1.0, 1.0))
        hd.set_playback_speed(1.0, save=False)

    def _check_click_follow(self, host, guest):
        """名札を押すと視点追従、もう一度でやめる(利用者の指定 2026-12-24)。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        ed = guest.editor
        c = host.editor.textCursor()
        c.setPosition(host.editor.toPlainText().index("3000,"))
        host.editor.setTextCursor(c)
        self.assertTrue(_wait(lambda: [s.cursor.block().text() for s in ed.extraSelections()] == ["3000,"]))
        with mock.patch.object(guest, "collab_jump_to"):
            ce = guest.preview_dock.chart_edit
            ce.resize(900, 300)
            ce.set_peer_marks([("ホスト", ce.view_start + 0.2, "#7aa2f7"),
                               ("たろう", ce.view_start + 0.2, "#9ece6a")])
            ce.grab()
            tags = dict(ce._peer_tags)
            self.assertFalse(tags["ホスト"].intersects(tags["たろう"]))
            before = ce.cursor_time()
            QTest.mouseClick(ce, Qt.LeftButton, pos=tags["ホスト"].center())
            self.assertEqual(guest.collab_follow_who, "ホスト")
            self.assertEqual(ce.cursor_time(), before)
            # 押すと本物の居場所で描き直されるので、もう一度置く。
            ce.set_peer_marks([("ホスト", ce.view_start + 0.2, "#7aa2f7")], "ホスト")
            ce.grab()
            QTest.mouseClick(ce, Qt.LeftButton,
                             pos=dict(ce._peer_tags)["ホスト"].center())
            self.assertEqual(guest.collab_follow_who, "")
            ce.set_peer_marks(())
        # 追っている人と同じ時刻に立つ(助走の3秒を二重に足していた)。
        guest.collab_follow("")
        guest.collab_follow("ホスト")
        for sec in (0.5, 2.5):
            host.preview_dock.chart_edit.cursorMoved.emit(0.0)
            host.preview_dock.seek_to_seconds(sec, play=False)
            host._collab_send_here()
            theirs = host.preview_dock.chart_edit.cursor_time
            self.assertTrue(_wait(
                lambda: abs(guest.preview_dock.chart_edit.cursor_time() - theirs()) < .02),
                (theirs(), guest.preview_dock.chart_edit.cursor_time()))
        guest.collab_follow("")

    @real_qt_test
    def _check_undo_measure(self, host, guest):
        """置いて消した音符を2回戻しても、小節の字数が変わらない(2026-12-27)。"""
        from PySide6.QtGui import QTextCursor

        def put(win, pos, rm, ins):
            c = QTextCursor(win.editor.document())
            c.setPosition(pos)
            c.setPosition(pos + rm, QTextCursor.KeepAnchor)
            c.insertText(ins)

        same = lambda: guest.editor.toPlainText() == host.editor.toPlainText()
        t0 = guest.editor.toPlainText()
        a = t0.index("3000,")
        time.sleep(1.1)
        put(guest, a, 1, "0")
        time.sleep(1.1)
        put(guest, a, 1, "3")
        guest._undo_here(False)
        guest._undo_here(False)
        self.assertEqual(guest.editor.toPlainText(), t0)
        self.assertTrue(_wait(same))
        # 置いた直後に、相手がすぐ前へ小節を足す
        time.sleep(1.1)
        put(guest, a, 1, "4")
        self.assertTrue(_wait(same))
        put(host, a, 0, "0,\n")
        self.assertTrue(_wait(same))
        guest._undo_here(False)
        self.assertEqual(guest.editor.toPlainText(), t0[:a] + "0,\n" + t0[a:])
        self.assertTrue(_wait(same))

    def test_two_windows_write_at_once_and_lock(self):
        from neotja import collab
        from neotja.main_window import MainWindow
        from PySide6.QtWidgets import QApplication
        with tempfile.TemporaryDirectory() as cdir, \
                mock.patch.object(collab, "collab_dir", lambda: cdir), \
                editor_session() as (host, root):
            open_test_chart(host, root, body="1000,\n2000,\n3000,\n4000,")
            hs = host.collab()
            hs.name = "ホスト"
            code = hs.start_host(port=0)
            self.assertTrue(code)
            guest = MainWindow(QApplication.instance())
            try:
                gs = guest.collab()
                gs.name = "ゲスト"
                gs.join(code)
                self.assertTrue(_wait(lambda: guest.editor.toPlainText()
                                      == host.editor.toPlainText()))
                self.assertTrue(gs.is_free())
                self._check_rights(host, guest, hs, gs)
                # 2人が同時に、別々の小節へ書く(相手の分が届く前に)。
                _type_at(host, "1000,", "#SCROLL 2\n")
                _type_at(guest, "3000,", "#GOGOSTART\n")
                _type_at(guest, "4000,", "// g\n")
                self.assertTrue(_wait(lambda: guest.editor.toPlainText()
                                      == host.editor.toPlainText()
                                      and "#GOGOSTART" in host.editor.toPlainText()
                                      and "#SCROLL 2" in guest.editor.toPlainText()))
                # ホストが書いた1小節目は、ゲストからは3秒間打てない。
                from PySide6.QtGui import QTextCursor
                c = guest.editor.textCursor()
                c.setPosition(guest.editor.toPlainText().index("1000,"))
                guest.editor.setTextCursor(c)
                self.assertTrue(_wait(lambda: guest.editor.isReadOnly(), 2.0))
                # 2小節目は書ける。
                c.setPosition(guest.editor.toPlainText().index("2000,"))
                guest.editor.setTextCursor(c)
                self.assertFalse(guest.editor.isReadOnly())
                # 3秒たてば1小節目も書ける。
                c.setPosition(guest.editor.toPlainText().index("1000,"))
                guest.editor.setTextCursor(c)
                self.assertTrue(_wait(lambda: not guest.editor.isReadOnly(), 5.0))

                # --- 自分の操作だけを元に戻す ---
                _type_at(guest, "2000,", "// mine\n")
                self.assertTrue(_wait(lambda: "// mine" in host.editor.toPlainText()))
                time.sleep(1.1)                  # 別の塊にする
                _type_at(host, "4000,", "// host\n")
                self.assertTrue(_wait(lambda: "// host" in guest.editor.toPlainText()))
                guest._undo_here(False)          # ゲストの Ctrl+Z
                self.assertTrue(_wait(lambda: "// mine" not in host.editor.toPlainText()
                                      and guest.editor.toPlainText() == host.editor.toPlainText()))
                self.assertIn("// host", guest.editor.toPlainText())   # 他人のぶんは残る
                guest._undo_here(True)           # やり直し
                self.assertTrue(_wait(lambda: "// mine" in host.editor.toPlainText()
                                      and guest.editor.toPlainText() == host.editor.toPlainText()))

                self._check_undo_measure(host, guest)
                self._check_steady_typing(host, guest)
                self._check_click_follow(host, guest)
                self._check_seek_while_playing(host, guest, hs)

                # --- 再生を同期: ゲストがホストに合わせる ---
                got = []
                guest.collab_follow_who = "ホスト"
                guest.preview_dock.seek_to_seconds = lambda t, play=False: got.append(t)
                hs.send_play(1.5, False)
                self.assertTrue(_wait(lambda: 1.5 in got))
                # 合わせただけの再生/停止を、自分の操作として送り返さない
                # (互いに追っていると止まらなくなる)。
                sent = []
                with mock.patch.object(gs, "send_play", lambda *a: sent.append(a)):
                    guest._collab_play_changed(False)
                self.assertEqual(sent, [])
                guest.collab_follow_who = ""
                hs.send_play(2.0, False)
                _wait(lambda: False, 0.3)
                self.assertNotIn(2.0, got)                            # 切れば合わせない

                # --- ロビー と zip ---
                host.open_collab_lobby()
                lob = host._collab_lobby
                lob.refresh()
                self.assertEqual(lob.list.count(), 2)
                row = lob.list.itemWidget(lob.list.item(1))
                self.assertTrue(row.btn_allow.isChecked())
                row.btn_follow.click()
                self.assertEqual(host.collab_follow_who, "ゲスト")
                row.btn_follow.click()
                self.assertEqual(host.collab_follow_who, "")
                from neotja.dialogs.collab_lobby import export_zip
                import zipfile
                zp = os.path.join(cdir, "out.zip")
                export_zip(zp, host.current_file or "x.tja", host.editor.toPlainText(),
                           os.path.join(str(root), "test.wav"))
                with zipfile.ZipFile(zp) as zf:
                    names = zf.namelist()
                self.assertTrue(any(n.endswith(".tja") for n in names))
                self.assertTrue(any(n.endswith("test.wav") for n in names))
                # フォルダへそのまま置く(同じ名前があれば聞く)。
                from neotja.dialogs import collab_lobby as cl
                out = os.path.join(cdir, "out"); os.mkdir(out)
                wav = os.path.join(str(root), "test.wav")
                tja = os.path.splitext(os.path.basename(host.current_file))[0] + ".tja"
                with mock.patch.object(cl.QFileDialog, "getExistingDirectory",
                                       lambda *a: out), \
                        mock.patch.object(lob, "_export_source", lambda: (
                            host.current_file, host.editor.toPlainText(), wav)), \
                        mock.patch.object(cl.QMessageBox, "question",
                                          return_value=cl.QMessageBox.No) as ask:
                    lob._export_folder()
                    self.assertFalse(ask.called)
                    self.assertEqual(set(os.listdir(out)), {tja, "test.wav"})
                    with open(os.path.join(out, tja), encoding="cp932") as f:
                        self.assertEqual(f.read(), host.editor.toPlainText())
                    with open(os.path.join(out, tja), "w") as f:
                        f.write("mine")
                    lob._export_folder()            # 断れば上書きしない
                    self.assertTrue(ask.called)
                    with open(os.path.join(out, tja)) as f:
                        self.assertEqual(f.read(), "mine")
                # 音源の名前は WAVE: に合わせる。フォルダの外は指させない。
                name = lambda w: cl.export_files("a.tja", "WAVE:%s\n" % w, wav)[1][0]
                self.assertEqual(name("song.ogg"), "song.ogg")
                self.assertEqual(name("../x.ogg"), "test.wav")
                self.assertEqual(name("C:/x.ogg"), "test.wav")
                self.assertTrue(cl.export_files("a.tja", "TITLE:\U0001f941", "")[0][1]
                                .startswith(b"\xef\xbb\xbf"))

                # --- 送り直しで上書きされる前の手元は「競合-」に逃がす ---
                guest._collab_applying = True    # 配らずに手元だけ変える(ずれを作る)
                try:
                    _type_at(guest, "1000,", "// lost?\n")
                finally:
                    guest._collab_applying = False
                gfile = guest.current_file
                hs.send_full(host.editor.toPlainText())
                self.assertTrue(_wait(lambda: "// lost?" not in guest.editor.toPlainText()))
                d = os.path.dirname(gfile)
                saved = [f for f in os.listdir(d) if f.startswith("競合-")]
                self.assertTrue(saved)
                kept = ""       # 上で断られたぶんのファイルもあるので、全部を見る
                for name in saved:
                    with open(os.path.join(d, name), encoding="utf-8-sig") as f:
                        kept += f.read()
                self.assertIn("// lost?", kept)

                # --- 自動保存 ---
                guest.setWindowModified(True)
                guest._collab_autosave()
                self.assertFalse(guest.isWindowModified())
                with open(gfile, encoding="cp932") as f:
                    self.assertEqual(f.read(), guest.editor.toPlainText())
            finally:
                try:
                    guest._collab.stop()
                except Exception:
                    pass
                hs.stop()
                guest.editor.modified_lines.clear()
                guest.setWindowModified(False)
                close_test_editor(guest)


class WaitingRoomTest(unittest.TestCase):
    """ルームを作成 → 待合室 → 入室 → 開始 → Editor(利用者の指定 2026-12-23)。"""

    @real_qt_test
    def test_create_wait_join_kick_chat_begin(self):
        import os
        from neotja import collab
        from neotja.main_window import MainWindow
        from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
        told = []
        with tempfile.TemporaryDirectory() as cdir, \
                mock.patch.object(collab, "collab_dir", lambda: cdir), \
                mock.patch.object(collab, "local_addresses", lambda: ["127.0.0.1"]), \
                mock.patch.object(MainWindow, "COLLAB_PORT", 0), \
                mock.patch.object(MainWindow, "_collab_start_tunnel", lambda self, cs: None), \
                mock.patch.object(MainWindow, "_collab_tell", lambda self, t: told.append(t)), \
                mock.patch.object(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes), \
                editor_session() as (host, root):
            src_text = open_test_chart(host, root, body="1000,\n2000,")
            src = os.path.join(str(root), "test.tja")
            names = []
            guests = []

            def ask(win, mode, code=""):
                return names.pop(0), (host._collab.code() if mode == "join" else "")

            def join(name, cid):
                g = MainWindow(QApplication.instance())
                guests.append(g)
                g.config_data["collab_id"] = cid
                g._show_start_screen()
                names.append(name)
                g.collab_join()
                return g

            with mock.patch.object(MainWindow, "_collab_ask", ask):
                try:
                    host._show_start_screen()
                    names.append("ホスト")
                    host.start_screen.btn_multi_create.click()
                    hs, page = host._collab, host._collab_wait_page
                    self.assertEqual(hs.role, "host")
                    self.assertIs(host.central_stack.currentWidget(), page)
                    self.assertFalse(page.btn_start.isEnabled())    # TJA がまだ

                    # LAN 用のコードは、入口が作れなかったときだけ出す。
                    self.assertFalse(page.btn_copy.isEnabled())
                    host._collab_tunnel_failed("x")
                    self.assertEqual(host.collab_invite_code(), hs.code())
                    self.assertTrue(page.btn_copy.isEnabled())

                    a = join("たろう", "id-a")
                    self.assertTrue(_wait(lambda: len(hs.people()) == 2))
                    self.assertTrue(_wait(lambda: a._collab.people() == ["ホスト", "たろう"]))
                    self.assertIs(a.central_stack.currentWidget(), a._collab_wait_page)
                    self.assertFalse(a._collab.started)
                    b = join("はなこ", "id-b")
                    self.assertTrue(_wait(lambda: len(a._collab.people()) == 3))
                    # 色は重ならず、どの画面でも同じ。
                    cols = [host._collab_peer_color(n) for n in hs.people()]
                    self.assertEqual(len(set(cols)), 3)
                    self.assertEqual(cols, [a._collab_peer_color(n) for n in hs.people()])

                    # チャットは全員へ1回ずつ。本文は HTML として読まない。
                    a._collab_wait_page.chat.edit.setText("<b>よろしく</b>")
                    a._collab_wait_page.chat.btn_send.click()
                    want = [("たろう", "<b>よろしく</b>")]
                    self.assertTrue(_wait(lambda: b._collab.chat_log == want))
                    self.assertEqual((a._collab.chat_log, hs.chat_log), (want, want))
                    self.assertIn("<b>よろしく</b>", page.chat.log.toPlainText())

                    # キック。同じアプリからは名前を変えても入り直せない。
                    host.collab_kick("はなこ")
                    self.assertTrue(_wait(lambda: not b._collab.is_on()))
                    self.assertTrue(_wait(lambda: hs.people() == ["ホスト", "たろう"]))
                    self.assertTrue(b.is_start_screen_visible())
                    self.assertIn("外されました", told[-1])
                    n = len(told)
                    names.append("べつの名")
                    b.collab_join()
                    self.assertTrue(_wait(lambda: len(told) > n))
                    self.assertIn("外されました", told[-1])
                    self.assertEqual(hs.people(), ["ホスト", "たろう"])

                    # 使う TJA。待合室のまま、曲名が相手にも出る。元は触らない。
                    with mock.patch.object(QFileDialog, "getOpenFileName",
                                           lambda *a, **k: (src, "")):
                        page.btn_pick.click()
                    self.assertIs(host.central_stack.currentWidget(), page)
                    self.assertTrue(collab.in_collab_dir(host.current_file))
                    self.assertTrue(os.path.exists(os.path.join(cdir, "test.wav")))
                    with open(src, encoding="cp932") as f:
                        self.assertEqual(f.read(), src_text)
                    self.assertTrue(_wait(lambda: a._collab.room_info == hs.room_info
                                          and a._collab.room_info))
                    self.assertFalse(a._collab.started)

                    # 開始。全員が Editor に入り、同じ譜面になる。
                    page.btn_start.click()
                    self.assertTrue(_wait(lambda: a._collab.started
                                          and a.editor.toPlainText() == host.editor.toPlainText()))
                    for w in (host, a):
                        self.assertIsNone(w._collab_wait_page)
                        self.assertEqual(w.central_stack.currentIndex(), 1)
                        self.assertFalse(w.toolbar_top.isHidden())
                        self.assertTrue(collab.in_collab_dir(w.current_file))
                        self.assertNotIn(os.path.abspath(w.current_file),
                                         w.config_data.get("recent_files", []))
                    hs.set_allowed("たろう", True)
                    self.assertTrue(_wait(lambda: not a._collab_limited))
                    _type_at(a, "2000,", "// a\n")
                    self.assertTrue(_wait(lambda: "// a" in host.editor.toPlainText()))
                    # チャットは続きから。
                    self.assertTrue(_wait(lambda: a._collab_lobby is not None))
                    self.assertIn("よろしく", a._collab_lobby.chat.log.toPlainText())

                    # ルームの窓は右上のボタンで開け閉めする。閉じている間に
                    # 届いたチャットは数を出し、開けたら消す。
                    self.assertTrue(a._act_room.isVisible())
                    self.assertTrue(a._collab_lobby.isVisible())
                    a.btn_room.click()
                    self.assertFalse(a._collab_lobby.isVisible())
                    hs.send_chat("みて")
                    self.assertTrue(_wait(lambda: a.btn_room.text().endswith("💭1")))
                    self.assertEqual(a.chat_ticker.text(), "ホスト みて")
                    a.btn_room.click()
                    self.assertTrue(a._collab_lobby.isVisible())
                    self.assertEqual(a.btn_room.text(), "ルーム  2人")
                    self.assertEqual(a.chat_ticker.text(), "")
                    self.assertIsNone(a.btn_room.graphicsEffect())

                    # ツールバーの「元に戻す」は自分のぶんだけ戻す。
                    from PySide6.QtWidgets import QPushButton
                    _type_at(host, "1000,", "// h\n")
                    self.assertTrue(_wait(lambda: "// h" in a.editor.toPlainText()))
                    [x for x in a.toolbar_top.findChildren(QPushButton)
                     if x.text() == "元に戻す"][0].click()
                    self.assertTrue(_wait(lambda: "// a" not in host.editor.toPlainText()))
                    self.assertIn("// h", a.editor.toPlainText())

                    # あとから入った人は、そのまま Editor へ。
                    c = join("Ken", "id-c")
                    self.assertTrue(_wait(lambda: c.central_stack.currentIndex() == 1
                                          and c.editor.toPlainText() == host.editor.toPlainText()))

                    # 次の部屋へ。人が居る間は移れない。同じ入口のまま、
                    # 前のコードでは入れず、新しいコードで入れる。
                    old, port = hs.code(), hs.port()
                    host._collab_lobby.refresh()
                    self.assertFalse(host._collab_lobby.btn_next.isEnabled())
                    self.assertTrue(a._collab_lobby.btn_next.isHidden())
                    host.collab_next_room()
                    self.assertTrue(hs.started)
                    a.collab_stop()
                    c.collab_stop()
                    self.assertTrue(_wait(lambda: len(hs.people()) == 1))
                    host._collab_lobby.refresh()
                    host.editor.document().setModified(False)
                    host.editor.modified_lines.clear()
                    host.setWindowModified(False)
                    host._collab_tunnel = mock.Mock(**{
                        "url.return_value": "https://a-b.trycloudflare.com",
                        "is_open.return_value": True})
                    host._collab_lobby.btn_next.click()
                    self.assertFalse(hs.started)
                    self.assertIsNotNone(host._collab_wait_page)
                    self.assertEqual((hs.port(), hs.chat_log), (port, []))
                    self.assertEqual(
                        host.collab_invite_code(),
                        "neotja1:https://a-b.trycloudflare.com/" + hs.room_key)
                    host._collab_tunnel.stop.assert_not_called()
                    n = len(told)
                    with mock.patch.object(hs, "code", lambda: old):
                        names.append("たろう")
                        a.collab_join()
                        self.assertTrue(_wait(lambda: len(told) > n))
                    self.assertIn("終わったルーム", told[-1])
                    self.assertEqual(len(hs.people()), 1)
                    for w, nm in ((a, "たろう"), (c, "Ken")):
                        names.append(nm)
                        w.collab_join()
                    self.assertTrue(_wait(lambda: len(hs.people()) == 3))

                    # ホストが部屋を閉じたら、相手にも伝わる。
                    n = len(told)
                    host.collab_stop()
                    self.assertTrue(_wait(lambda: len(told) == n + 2))
                    self.assertFalse(a._collab.is_on())
                finally:
                    for w in guests + [host]:
                        if w._collab is not None:
                            w.collab_stop()
                    for g in guests:
                        g.editor.modified_lines.clear()
                        g.setWindowModified(False)
                        close_test_editor(g)


class SessionTest(unittest.TestCase):
    @real_qt_test
    def test_room_is_capped(self):
        """10人(ホスト込み)を超えたら入れない。"""
        from neotja import collab
        with mock.patch.object(collab, "local_addresses", lambda: ["127.0.0.1"]):
            h = collab.CollabSession("h")
            h.start_host(0, waiting=True)
            gs, ended = [], []
            try:
                for i in range(collab.MAX_PEOPLE):
                    g = collab.CollabSession("g%d" % i)
                    g.ended.connect(ended.append)
                    g.join(h.code())
                    gs.append(g)
                self.assertTrue(_wait(lambda: ended == ["full"]))
                self.assertEqual(len(h.people()), collab.MAX_PEOPLE)
            finally:
                for g in gs:
                    g.stop()
                h.stop()

    @real_qt_test
    def test_code_can_be_used_before_the_room_opens(self):
        """コードを先に渡せる: 入口が開くまで繋ぎに行かず、開いたら入る。"""
        from neotja import collab, tunnel
        with mock.patch.object(collab, "local_addresses", lambda: ["127.0.0.1"]), \
                mock.patch.object(collab, "tunnel_host", lambda u: "x"), \
                mock.patch.object(tunnel.NameWatch, "_ask", lambda s: None):
            h, g = collab.CollabSession("h"), collab.CollabSession("g")
            try:
                h.start_host(0, waiting=True)
                waited, ended = [], []
                g.joinWaiting.connect(waited.append)
                g.ended.connect(ended.append)
                g.join(h.code())
                self.assertTrue(_wait(lambda: waited, 3))
                self.assertEqual(h.people(), ["h"])
                g._join_watch.ready.emit()
                self.assertTrue(_wait(lambda: len(h.people()) == 2))
                g.stop()                        # 待っている間に退室できる
                g.join(h.code())
                g.stop()
                self.assertIsNone(g._join_watch)
                self.assertFalse(g.is_on())
                with mock.patch.object(collab, "JOIN_WAIT_SEC", 0.5):
                    g.join(h.code())
                    self.assertTrue(_wait(lambda: ended == ["fail"], 3))
            finally:
                g.stop()
                h.stop()
        self.assertEqual(tunnel.host_of("wss://a-b.trycloudflare.com"),
                         "a-b.trycloudflare.com")
        for u in ("ws://192.168.0.2:7391", "wss://a.trycloudflare.com.evil.example",
                  "wss://evil.example/a.trycloudflare.com"):
            self.assertEqual(tunnel.host_of(u), "")

    @real_qt_test
    def test_tunnel_shows_code_first(self):
        from neotja import tunnel
        import sys
        fake = [sys.executable, "-c",
                "import time;print('https://a-b.trycloudflare.com',flush=True);time.sleep(20)"]
        with mock.patch.object(tunnel.NameWatch, "_ask", lambda s: None):
            t = tunnel.Tunnel(cmd=fake)
            got, ready = [], []
            t.waiting.connect(lambda u, s: got.append(u))
            t.ready.connect(ready.append)
            try:
                t.start(1)
                self.assertTrue(_wait(lambda: got, 5))
                self.assertEqual((got[0], ready), ("https://a-b.trycloudflare.com", []))
                t._watch.ready.emit()
                self.assertEqual(ready, ["https://a-b.trycloudflare.com"])
            finally:
                t.stop()

    @real_qt_test
    def test_tunnel_dying_early_is_told(self):
        from neotja import tunnel
        import sys
        fake = [sys.executable, "-c",
                "print('https://a-b.trycloudflare.com',flush=True)"]
        with mock.patch.object(tunnel.NameWatch, "_ask", lambda s: None):
            t = tunnel.Tunnel(cmd=fake)
            bad = []
            t.failed.connect(bad.append)
            t.start(1)
            self.assertTrue(_wait(lambda: bad, 5))
            self.assertEqual((len(bad), t.url()), (1, ""))
            t.stop()

    @real_qt_test
    def test_join_gives_up(self):
        from neotja import collab
        with mock.patch.object(collab, "JOIN_TRIES", 2), \
                mock.patch.object(collab, "JOIN_RETRY_SEC", 0.1):
            g = collab.CollabSession("g")
            ended = []
            g.ended.connect(ended.append)
            g.join("neotja1:127.0.0.1:9")
            self.assertTrue(_wait(lambda: ended == ["fail"], 15))
            self.assertFalse(g.is_on())


if __name__ == "__main__":
    unittest.main()
