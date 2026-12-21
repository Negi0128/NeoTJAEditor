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
            code = hs.start_host(port=0, mode="free")
            self.assertTrue(code)
            guest = MainWindow(QApplication.instance())
            try:
                gs = guest.collab()
                gs.name = "ゲスト"
                gs.join(code)
                self.assertTrue(_wait(lambda: guest.editor.toPlainText()
                                      == host.editor.toPlainText()))
                self.assertEqual(gs.mode, "free")
                self.assertTrue(gs.holds_pen())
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
