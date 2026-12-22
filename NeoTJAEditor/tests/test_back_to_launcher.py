"""メニューの「ランチャーに戻る」。"""
import unittest
from unittest import mock

from gui_support import editor_session, real_qt_test
from PySide6.QtWidgets import QMessageBox

TJA = "TITLE:a\nBPM:120\nCOURSE:Oni\nLEVEL:1\n#START\n1111,\n#END\n"


class BackToLauncherTest(unittest.TestCase):
    @real_qt_test
    def test_back(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.show()
            p = root / "a.tja"
            p.write_text(TJA, encoding="cp932")
            win._open_path(str(p))
            QTest.qWait(50)
            self.assertFalse(win.is_start_screen_visible())
            self.assertTrue(win.act_launcher.isVisible())

            # 未保存があれば聞く。やめたら何も変わらない。
            win.editor.setFocus()
            QTest.keyClicks(win.editor, "x")
            self.assertTrue(win.editor.modified_lines)
            with mock.patch.object(QMessageBox, "question",
                                   return_value=QMessageBox.Cancel) as q:
                win.act_launcher.trigger()
            self.assertEqual(q.call_count, 1)
            self.assertFalse(win.is_start_screen_visible())
            self.assertEqual(win.current_file, str(p))

            # 保存しないで戻る。元のファイルはそのまま、譜面は閉じる。
            with mock.patch.object(QMessageBox, "question",
                                   return_value=QMessageBox.No):
                win.act_launcher.trigger()
            self.assertTrue(win.is_start_screen_visible())
            self.assertFalse(win.toolbar_top.isVisible())
            self.assertFalse(win.act_launcher.isVisible())
            self.assertIsNone(win.current_file)
            self.assertFalse(win.isWindowModified())
            self.assertEqual(p.read_text(encoding="cp932"), TJA)

            # 戻ったあと、もう一度聞かれずに開ける。
            with mock.patch.object(QMessageBox, "question") as q:
                self.assertTrue(win._unsaved_check())
            q.assert_not_called()
            win._open_path(str(p))
            self.assertFalse(win.is_start_screen_visible())
            self.assertTrue(win.toolbar_top.isVisible())


if __name__ == "__main__":
    unittest.main()
