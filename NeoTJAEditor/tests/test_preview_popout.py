# プレビューを別の窓へ切り離す(利用者の希望 2026-12-20)。
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class PopoutTests(unittest.TestCase):
    @real_qt_test
    def test_pop_out_picture_only_and_back(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.resize(1600, 960)
            win.show()
            open_test_chart(win, root, "0,\n0,\n0,", bpm=150)
            pd = win.preview_dock
            gpw = pd.game_preview_window
            pd.show_chart_edit()
            QTest.qWait(200)
            win.splitter.setSizes([500, 1100])
            QTest.qWait(100)
            sizes = win.splitter.sizes()
            scale = gpw.scaled_host.scale()

            QTest.mouseClick(pd.btn_popout, Qt.LeftButton)
            QTest.qWait(200)
            pop = win._popout
            self.assertTrue(win.is_preview_popped() and pop.isVisible())
            self.assertIs(gpw.window(), pop)
            self.assertEqual(win.splitter.orientation(), Qt.Vertical)
            self.assertTrue(pd.command_panel.isVisible())

            # 窓の大きさに中身が付いてくる。はみ出さない。
            for w, h in ((800, 520), (1280, gpw.height()), (1500, 900), (900, 900)):
                pop.resize(w, h)
                QTest.qWait(150)
                self.assertLessEqual(gpw.width(), pop.width() + 1)
                self.assertLessEqual(gpw.height(), pop.height() + 4, (w, h))
                fills = max(gpw.width() / pop.width(), gpw.height() / pop.height())
                self.assertGreater(fills, 0.97, (w, h))
            # 本体の大きさを変えても、こちらの倍率は動かない。
            keep = gpw.scaled_host.scale()
            win.resize(1300, 800)
            QTest.qWait(150)
            self.assertEqual(gpw.scaled_host.scale(), keep)
            win.resize(1600, 960)

            # 絵だけ: 通常再生の 1280x720 ちょうど。モードは切り替わらない。
            size = pop.size()
            QTest.keyClick(pop, Qt.Key_F11)
            QTest.qWait(200)
            self.assertTrue(pop.is_picture_only())
            self.assertEqual((pop.width(), pop.height()), (1280, 720))
            self.assertEqual((gpw.width(), gpw.height()), (1280, 720))
            self.assertFalse(pd.mode_button.isVisible() or pd._speed_row.isVisible()
                             or pd.command_panel.isVisible())
            pd.cycle_bottom_mode()
            self.assertEqual(pd.bottom_stack.currentIndex(), pd.MODE_TITLE)
            QTest.keyClick(pop, Qt.Key_F11)
            QTest.qWait(200)
            self.assertEqual(pd.bottom_stack.currentIndex(), pd.MODE_EDIT)
            self.assertEqual(pop.size(), size)
            self.assertTrue(pd.mode_button.isVisible() and pd._speed_row.isVisible()
                            and pd.command_panel.isVisible() and pd.undo_button.isVisible())

            # 切り離したまま本文が直り、元に戻すも効く。
            before = win.editor.toPlainText()
            pd.chart_edit.set_cursor_address(1, 0)
            pd.command_panel.placeMarker.emit("GOGO", "on")
            QTest.qWait(200)
            self.assertNotEqual(win.editor.toPlainText(), before)
            pd.undo_button.click()
            self.assertEqual(win.editor.toPlainText(), before)

            # 絵だけのまま閉じても、ぜんぶ元どおり。
            pop.set_picture_only(True)
            pop.close()
            QTest.qWait(200)
            self.assertFalse(win.is_preview_popped() or pop.isVisible())
            self.assertTrue(win.isVisible())
            self.assertIs(gpw.window(), win)
            self.assertEqual(win.splitter.orientation(), Qt.Horizontal)
            self.assertEqual(win.splitter.sizes(), sizes)
            self.assertEqual(pd.bottom_stack.currentIndex(), pd.MODE_EDIT)
            # 再生バーなど縮まない部品のぶん、1% 未満の差は出る。
            self.assertAlmostEqual(gpw.scaled_host.scale(), scale, delta=0.01)
            self.assertEqual(win.editor.toPlainText(), before)

            # 2回目も出せる。出したまま起動画面へ移ると、先に戻る。
            win.toggle_preview_popout()
            QTest.qWait(100)
            self.assertTrue(win.is_preview_popped())
            # 本体を最小化したまま閉じると、本体も出てくる。
            win.showMinimized()
            QTest.qWait(100)
            win._popout.close()
            self.assertFalse(win.isMinimized())
            QTest.qWait(100)
            win.toggle_preview_popout()
            win._show_start_screen()
            self.assertFalse(win.is_preview_popped())
            win.toggle_preview_popout()
            self.assertFalse(win.is_preview_popped())

    @real_qt_test
    def test_always_opens_at_1280x720(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.resize(1600, 960)
            win.show()
            open_test_chart(win, root, "1111,\n1111,", bpm=150)
            pd = win.preview_dock
            gpw = pd.game_preview_window
            a = win.screen().availableGeometry()
            if a.width() < 1280 or a.height() < 760:
                self.skipTest("モニタが小さい")
            stack = pd._bottom_h_stack
            for mode in (pd.MODE_TITLE, pd.MODE_LITE, pd.MODE_EDIT):
                pd.set_bottom_mode(mode)
                QTest.qWait(100)
                inside = gpw.size()
                win.toggle_preview_popout()
                QTest.qWait(200)
                pop = win._popout
                self.assertEqual((pop.width(), pop.height()), (1280, 720), mode)
                self.assertEqual((gpw.width(), gpw.height()), (1280, 720), mode)
                self.assertEqual(gpw.scaled_host.scale(), 1.0)
                # 再生バーは見えていて、窓の下端にぴったり付く。
                bar = pd._speed_row
                self.assertTrue(bar.isVisible())
                self.assertEqual(bar.mapTo(pop, bar.rect().bottomLeft()).y(), 719)
                # 出したままモードを替えても同じ大きさ。
                for other in (pd.MODE_EDIT, pd.MODE_TITLE):
                    pd.set_bottom_mode(other)
                    QTest.qWait(100)
                    self.assertEqual((gpw.width(), gpw.height()), (1280, 720))
                pd.set_bottom_mode(mode)
                # 伸ばしたり最大化したりして閉じても、次はいつもの大きさ。
                pop.resize(900, 600)
                QTest.qWait(100)
                if mode == pd.MODE_EDIT:
                    pop.showMaximized()
                    QTest.qWait(200)
                win.toggle_preview_popout()
                QTest.qWait(200)
                self.assertEqual(pd._bottom_h_stack, stack)
                self.assertAlmostEqual(gpw.height(), inside.height(), delta=3)
            win.toggle_preview_popout()
            QTest.qWait(200)
            self.assertFalse(win._popout.isMaximized())
            self.assertEqual((win._popout.width(), win._popout.height()), (1280, 720))
            win.toggle_preview_popout()

    @real_qt_test
    def test_closing_the_app_keeps_the_layout(self):
        from PySide6.QtCore import QByteArray, Qt
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.resize(1600, 960)
            win.show()
            open_test_chart(win, root, "0,\n0,", bpm=150)
            QTest.qWait(100)
            win.toggle_preview_popout()
            QTest.qWait(100)
            win.close()
            self.assertFalse(win._popout.isVisible())
            win.splitter.setOrientation(Qt.Vertical)
            win.splitter.restoreState(QByteArray.fromBase64(
                win.config_data["splitter_state_v15"].encode("ascii")))
            self.assertEqual(win.splitter.orientation(), Qt.Horizontal)
            geo = win.config_data["popout_geometry"]
            self.assertTrue(geo)
            from neotja import settings
            self.assertEqual(settings.load_settings()["popout_geometry"], geo)


if __name__ == "__main__":
    unittest.main()
