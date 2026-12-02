# 左の TJA は左端まで畳める。取っ手は残り、右へ引けば開く(利用者の指定 2026-12-02)。
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from gui_support import editor_session, open_test_chart, real_qt_test


class EditorPaneCollapseTests(unittest.TestCase):
    @real_qt_test
    def test_collapse_and_reopen(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            open_test_chart(win, root)
            win.resize(1600, 900)
            win.show()
            QTest.qWait(50)
            sp = win.splitter
            self.assertTrue(sp.isCollapsible(0))
            self.assertFalse(sp.isCollapsible(1))
            win.editor.setFocus()
            sp.moveSplitter(0, 1)
            win._on_splitter_moved()
            QTest.qWait(30)
            self.assertEqual(sp.sizes()[0], 0)
            self.assertTrue(win.editor_collapsed())
            self.assertFalse(win.editor.hasFocus())
            # 取っ手は左端に残っていて、つかめる太さがある
            h = sp.handle(1)
            self.assertTrue(h.isVisible())
            self.assertGreaterEqual(h.width(), 6)
            self.assertLessEqual(h.x(), 1)
            # 右ペインは広がっても幅いっぱいに収まる(原寸が上限)
            self.assertLessEqual(win.preview_dock.game_preview_window.width(),
                                 win.player_host.width())
            # 状態を保存 → 開いて → 戻すと、畳んだまま戻る
            state = sp.saveState()
            sp.moveSplitter(400, 1)
            QTest.qWait(10)
            self.assertGreater(sp.sizes()[0], 0)
            sp.restoreState(state)
            win._apply_splitter_rules()
            self.assertEqual(sp.sizes()[0], 0)
            self.assertTrue(sp.isCollapsible(0))
            sp.moveSplitter(400, 1)
            QTest.qWait(10)
            self.assertFalse(win.editor_collapsed())


if __name__ == "__main__":
    unittest.main()
