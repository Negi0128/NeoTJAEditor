"""切り出した窓の中に、変換の窓を重ねて出す(利用者の要望 2026-12-24)。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class OverlayDialogTests(unittest.TestCase):
    @staticmethod
    def _edit(pop, bad):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from neotja.dialogs.convert_dialog import ConvertDialog
        dlg = pop.findChildren(ConvertDialog)[0]
        if dlg.windowTitle() != "ストロボの変更" or dlg.ed_end.text() != "4":
            bad.append((dlg.windowTitle(), dlg.ed_end.text()))
        QTest.keyClick(dlg.ed_start, Qt.Key_Return)
        QTest.keyClicks(dlg.ed_end, "7")
        QTest.keyClick(dlg.ed_end, Qt.Key_Return)

    @real_qt_test
    def test_convert_dialog_inside_popout(self):
        from PySide6.QtCore import QPoint, Qt, QTimer
        from PySide6.QtTest import QTest
        from neotja.dialogs.convert_dialog import ConvertDialog
        with editor_session() as (win, root):
            win.resize(1600, 960)
            win.show()
            open_test_chart(win, root, "1111,\n1212,\n1111,", bpm=150)
            pd = win.preview_dock
            pd.show_chart_edit()
            win.toggle_preview_popout()
            QTest.qWait(200)
            pop, ce = win._popout, pd.chart_edit
            text = win.editor.toPlainText()
            seen, bad = [], []

            def run(name, act):
                def go():
                    try:
                        dlg = pop.findChildren(ConvertDialog)[0]
                        act(dlg)
                    except Exception as e:  # noqa: BLE001
                        bad.append(repr(e))
                    finally:
                        for d in pop.findChildren(ConvertDialog):
                            d.reject()
                ce.set_selected_measures([1])
                ce.clear_range()
                if name == "highspeed":
                    ce.set_selected_measures([])
                    ce._range_start, ce._range_end = (1, 0), (2, 0)
                QTimer.singleShot(300, go)
                win.run_chart_tool(name)
                QTest.qWait(50)

            def cancel(dlg):
                self.assertIs(dlg.window(), pop)            # 同じ窓の中
                card = dlg.parentWidget().parentWidget().parentWidget()
                self.assertTrue(pop.rect().contains(
                    card.geometry().translated(card.parentWidget().pos())))
                self.assertIs(pop.focusWidget(), dlg.ed_start)
                # 後ろは触れない: 本文へのキー、窓の ×。
                QTest.keyClicks(win.editor, "999")
                playing = pd.audio.is_playing() if hasattr(pd.audio, "is_playing") else None
                QTest.keyClick(dlg.ed_start, Qt.Key_Space)
                if playing is not None:
                    self.assertEqual(pd.audio.is_playing(), playing)
                pop.close()
                self.assertTrue(win.is_preview_popped())
                self.assertFalse(dlg.isVisible())
                seen.append("cancel")

            def apply(dlg):
                QTest.keyClicks(dlg.ed_start, "2")
                QTest.keyClick(dlg.ed_start, Qt.Key_Return)
                QTest.keyClicks(dlg.ed_end, "4")
                QTest.keyClick(dlg.ed_end, Qt.Key_Return)
                self.assertFalse(dlg.isVisible())
                seen.append("apply")

            run("highspeed", cancel)
            self.assertEqual(win.editor.toPlainText(), text)
            run("highspeed", apply)
            self.assertEqual((seen, bad), (["cancel", "apply"], []))
            self.assertIn("#SCROLL 4", win.editor.toPlainText())
            self.assertFalse(win._overlay_open)
            run("strobe_convert", apply)
            self.assertEqual((seen[2:], bad), (["apply"], []))
            self.assertIn("ストロボ開始", win.editor.toPlainText())
            # 右クリックから、値を変えて、解除して、元の譜面へ戻る。
            QTest.qWait(300)
            ce._strobe_hit = ce.strobe_at(ce._sec_to_x(ce._bar_times[30]))
            self.assertIsNotNone(ce._strobe_hit)
            QTimer.singleShot(300, lambda: self._edit(pop, bad))
            win.run_chart_tool("strobe_edit")
            QTest.qWait(300)
            self.assertEqual(bad, [])
            self.assertIn("#SCROLL 7", win.editor.toPlainText())
            ce._strobe_hit = ce.strobe_at(ce._sec_to_x(ce._bar_times[30]))
            self.assertIsNotNone(ce._strobe_hit)
            win.run_chart_tool("strobe_release")
            self.assertNotIn("ストロボ", win.editor.toPlainText())
            win.toggle_preview_popout()
            # 切り出していなければ、今までどおり別の窓。
            top = []
            from PySide6.QtWidgets import QApplication

            def look():
                d = QApplication.activeModalWidget()
                top.append(d.isWindow())
                d.reject()
            ce.set_selected_measures([0])
            QTimer.singleShot(300, look)
            win.run_chart_tool("strobe_convert")
            self.assertEqual(top, [True])


if __name__ == "__main__":
    unittest.main()
