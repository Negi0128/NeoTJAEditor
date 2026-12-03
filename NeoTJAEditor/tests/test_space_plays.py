"""窓の中で TJA 欄以外にフォーカスがあるとき、Space で再生/一時停止する(2026-12-04)。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class SpacePlaysTest(unittest.TestCase):
    @real_qt_test
    def test_space_on_button_plays_but_editor_types(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root)
            d = win.preview_dock
            calls = []
            d._toggle_play_pause = lambda: calls.append(1)
            # ボタンにフォーカス → 再生に回る(ボタンは押されない)
            pressed = []
            d.btn_hit_sounds.clicked.connect(lambda *_: pressed.append(1))
            d.btn_hit_sounds.setFocus(); QTest.qWait(50)
            QTest.keyClick(d.btn_hit_sounds, Qt.Key_Space); QTest.qWait(50)
            self.assertEqual(calls, [1])
            self.assertEqual(pressed, [])
            # TJA 欄 → 空白が入る
            win.editor.setFocus(); QTest.qWait(50)
            before = win.editor.toPlainText()
            QTest.keyClick(win.editor, Qt.Key_Space); QTest.qWait(50)
            self.assertEqual(calls, [1])
            self.assertEqual(len(win.editor.toPlainText()), len(before) + 1)


if __name__ == "__main__":
    unittest.main()
