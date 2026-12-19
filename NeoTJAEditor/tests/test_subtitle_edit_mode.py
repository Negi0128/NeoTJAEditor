# 作譜モードのサブタイトルと、上へ移した「戻す / 進む」(利用者の指定 2026-12-20)。
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test
from neotja.tja_analyzer import _subtitle


class SubtitleTextTests(unittest.TestCase):
    def test_marks_are_removed(self):
        self.assertEqual(_subtitle("SUBTITLE:--Laur\n"), "Laur")
        self.assertEqual(_subtitle("SUBTITLE:++ Laur\n"), "Laur")
        self.assertEqual(_subtitle("SUBTITLE:Laur -x-\n"), "Laur -x-")
        self.assertEqual(_subtitle("SUBTITLE:\nTITLE:a"), "")
        self.assertEqual(_subtitle("TITLE:a"), "")


class EditModeTests(unittest.TestCase):
    @real_qt_test
    def test_subtitle_and_undo_buttons(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root, "0,\n0,\n0,", bpm=150)
            pd = win.preview_dock
            pd.set_game_preview_visible(True)
            pd.show_chart_edit()
            QTest.qWait(50)
            gs, undo, redo = pd.game_screen, pd.undo_button, pd.redo_button

            # ヘッダを書き換えると画面の文字も変わる。
            text = win.editor.toPlainText()
            self.assertNotIn("SUBTITLE:--", text)
            win.editor.setPlainText(text.replace("BPM:", "SUBTITLE:--Laur\nBPM:", 1))
            for _ in range(40):
                if gs._subtitle == "Laur":
                    break
                QTest.qWait(100)
            self.assertEqual(gs._subtitle, "Laur")
            self.assertTrue(gs._subtitle_on)

            # ボタンは作譜モードだけ。どの倍率・長いコース名でも重ならない。
            for label in ("おに", "むずかしい(とても長い名前)"):
                pd.course_button.setText("コース: " + label)
                pd._fit_course_button()
                for scale in (0.5, 0.75, 1.0, 1.5):
                    pd.apply_preview_scale(scale)
                    others = [w for w, _b, _g in pd._lane_overlays
                              if not w.isHidden()] + [pd.command_panel]
                    for b in (undo, redo):
                        self.assertFalse(b.isHidden())
                        for w in others:
                            self.assertFalse(
                                b.geometry().intersects(w.geometry()),
                                (label, scale, b.text()))
                    self.assertFalse(undo.geometry().intersects(redo.geometry()))
            pd.apply_preview_scale(1.0)
            pd.set_bottom_mode(pd.MODE_TITLE)
            self.assertTrue(undo.isHidden() and redo.isHidden())
            self.assertFalse(gs._subtitle_on)
            pd.set_bottom_mode(pd.MODE_EDIT)
            self.assertFalse(undo.isHidden() or redo.isHidden())

            # 押すと戻る・進む。
            pd.chart_edit.set_cursor_address(1, 0)
            QTest.qWait(50)
            before = win.editor.toPlainText()
            pd.command_panel.placeMarker.emit("GOGO", "on")
            QTest.qWait(300)
            after = win.editor.toPlainText()
            self.assertNotEqual(before, after)
            QTest.mouseClick(undo, Qt.LeftButton)
            self.assertEqual(win.editor.toPlainText(), before)
            QTest.mouseClick(redo, Qt.LeftButton)
            self.assertEqual(win.editor.toPlainText(), after)

            # 読むだけのときは出さない。
            pd.set_read_only(True)
            self.assertTrue(undo.isHidden() and redo.isHidden())
            pd.set_read_only(False)
            self.assertFalse(undo.isHidden())


if __name__ == "__main__":
    unittest.main()
