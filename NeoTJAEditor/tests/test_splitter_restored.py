# TJA と再生画面の境目の位置が、次の起動でも残る(2026-12-20)。
import unittest

from gui_support import close_test_editor, editor_session, open_test_chart, real_qt_test


class SplitterRestoredTests(unittest.TestCase):
    @real_qt_test
    def test_position_survives_restart(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from neotja import settings
        from neotja.main_window import MainWindow
        with editor_session() as (win, root):
            # 左の幅。0 は TJA を畳んだ状態。
            for left in (350, 600, 0):
                win.resize(1700, 960)
                win.show()
                open_test_chart(win, root, "0,\n0,", bpm=150)
                QTest.qWait(100)
                win.splitter.setSizes([left, 1700 - left])
                QTest.qWait(100)
                want = win.splitter.sizes()
                self.assertEqual(win.editor_collapsed(), left == 0)
                # 1回はプレビューを切り離したまま終える。
                if left == 600:
                    win.toggle_preview_popout()
                    QTest.qWait(100)
                close_test_editor(win)
                settings._BASELINE = None       # 起動し直したのと同じにする
                again = MainWindow(QApplication.instance())
                try:
                    again.show()
                    open_test_chart(again, root, "0,\n0,", bpm=150)
                    QTest.qWait(200)
                    self.assertEqual(again.width(), 1700)
                    for a, b in zip(again.splitter.sizes(), want):
                        self.assertAlmostEqual(a, b, delta=2, msg=str(left))
                    # 畳んだあとも引き直せる。
                    again.splitter.setSizes([500, 1200])
                    self.assertFalse(again.editor_collapsed())
                finally:
                    win = again
            close_test_editor(win)


if __name__ == "__main__":
    unittest.main()
