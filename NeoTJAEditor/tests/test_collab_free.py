"""合作「みんな同時に書く」: 本物の窓2つを本物の通信でつなぐ。"""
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
    @real_qt_test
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

                # --- 担当: ゲストの担当(3〜4小節)はホストから書けない ---
                hs.set_assign("ゲスト", 3, 4)
                self.assertTrue(_wait(lambda: gs.assign.get("ゲスト") == (3, 4)))
                hc = host.editor.textCursor()
                hc.setPosition(host.editor.toPlainText().index("3000,"))
                host.editor.setTextCursor(hc)
                self.assertTrue(host.editor.isReadOnly())
                gc = guest.editor.textCursor()
                gc.setPosition(guest.editor.toPlainText().index("3000,"))
                guest.editor.setTextCursor(gc)
                self.assertFalse(guest.editor.isReadOnly())             # 本人は書ける
                hs.set_assign("ゲスト", None)
                self.assertTrue(_wait(lambda: not gs.assign))

                # --- 再生を同期: ゲストがホストに合わせる ---
                got = []
                guest.collab_sync_play_who = "ホスト"
                guest.preview_dock.seek_to_seconds = lambda t, play=False: got.append(t)
                hs.send_play(1.5, False)
                self.assertTrue(_wait(lambda: got == [1.5]))
                guest.collab_sync_play_who = ""
                hs.send_play(2.0, False)
                _wait(lambda: False, 0.3)
                self.assertEqual(got, [1.5])                            # 切れば合わせない

                # --- ロビー と zip ---
                host.open_collab_lobby()
                lob = host._collab_lobby
                lob.refresh()
                self.assertEqual(lob.list.count(), 2)
                from neotja.dialogs.collab_lobby import export_zip
                import os, zipfile
                zp = os.path.join(cdir, "out.zip")
                export_zip(zp, host.current_file or "x.tja", host.editor.toPlainText(),
                           os.path.join(str(root), "test.wav"))
                with zipfile.ZipFile(zp) as zf:
                    names = zf.namelist()
                self.assertTrue(any(n.endswith(".tja") for n in names))
                self.assertTrue(any(n.endswith("test.wav") for n in names))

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
                with open(os.path.join(d, saved[0]), encoding="utf-8-sig") as f:
                    self.assertIn("// lost?", f.read())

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


if __name__ == "__main__":
    unittest.main()


class StartScreenRoomTest(unittest.TestCase):
    @real_qt_test
    def test_copy_in_then_guest_joins_from_start_screen(self):
        import os
        from neotja import collab
        from neotja.main_window import MainWindow
        from PySide6.QtWidgets import QApplication, QFileDialog
        with tempfile.TemporaryDirectory() as cdir, \
                mock.patch.object(collab, "collab_dir", lambda: cdir), \
                mock.patch.object(MainWindow, "_collab_start_tunnel", lambda self, cs: None), \
                editor_session() as (host, root):
            src_text = open_test_chart(host, root, body="1000,\n2000,")
            src = os.path.join(str(root), "test.tja")
            host._unsaved_check = lambda: True
            with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a, **k: (src, "")), \
                    mock.patch.object(MainWindow, "_collab_ask",
                                      lambda self, mode: ("ホスト", "")):
                host.multi_copy_room()
            hs = host._collab
            self.assertTrue(hs is not None and hs.role == "host")
            self.assertTrue(collab.in_collab_dir(host.current_file))
            self.assertTrue(os.path.exists(os.path.join(cdir, "test.wav")))  # 音源も写った
            with open(src, encoding="cp932") as f:
                self.assertEqual(f.read(), src_text)                    # 元はそのまま
            self.assertNotIn(os.path.abspath(host.current_file),
                             host.config_data.get("recent_files", []))
            guest = MainWindow(QApplication.instance())
            try:
                code = hs.code().replace("0.0.0.0", "127.0.0.1")
                with mock.patch.object(MainWindow, "_collab_ask",
                                       lambda self, mode: ("ゲスト", code)):
                    guest.collab_join()
                self.assertTrue(_wait(lambda: guest.editor.toPlainText()
                                      == host.editor.toPlainText()))
                self.assertTrue(_wait(lambda: collab.in_collab_dir(guest.current_file or "")))
                self.assertEqual(guest.central_stack.currentIndex(), 1)  # 起動画面から出た
            finally:
                try:
                    guest._collab.stop()
                except Exception:
                    pass
                hs.stop()
                guest.editor.modified_lines.clear()
                guest.setWindowModified(False)
                close_test_editor(guest)
