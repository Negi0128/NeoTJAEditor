"""景色を送って赤い線が窓の外にあっても、歌詞の欄が見える所に出る(2026-12-12)。

以前は欄を赤い線の真上へ出していたので、窓の外、送った量によっては画面の
外へ出て見えなくなり「歌詞の編集が開かない」ように見えていた。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class LyricPopupOffscreenTest(unittest.TestCase):
    @real_qt_test
    def test_popup_brings_cursor_into_view(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.show()
            open_test_chart(win, root, body="1111,\n" * 40, bpm=120)
            pd = win.preview_dock
            pd.set_game_preview_visible(True)
            pd.show_chart_edit()
            QTest.qWait(500)
            ce = pd.chart_edit
            ce.set_cursor_address(2, 0)
            QTest.qWait(200)
            # 景色だけ先へ送る(赤い線は動かない)。
            ce.scroll_view_to(ce.view_target() + ce._visible_span() * 4, animate=False)
            self.assertLess(ce._sec_to_x(ce.cursor_time()), 0)   # 赤い線は左の外
            popup = ce.open_lyric_popup()
            QTest.qWait(200)
            self.assertIsNotNone(popup)
            x = ce._sec_to_x(ce.cursor_time())
            self.assertTrue(ce.LANE_X0 <= x <= ce.width(), x)
            pane = QRect(ce.mapToGlobal(QPoint(0, 0)), ce.size())
            self.assertTrue(pane.contains(popup.geometry().center()),
                            (pane, popup.geometry()))
            popup.close()


if __name__ == "__main__":
    unittest.main()
