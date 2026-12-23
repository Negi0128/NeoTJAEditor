"""小さい窓でも、道具・コース名・作譜ペインの行・設定欄が見えていること。"""

import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class SmallWindowLayoutTests(unittest.TestCase):
    @real_qt_test
    def test_fits(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.resize(1536, 785)
            win.show()
            open_test_chart(win, root)
            pd = win.preview_dock
            pd.set_bottom_mode(pd.MODE_EDIT)
            QTest.qWait(200)
            self.assertEqual((win.width(), win.height()), (1536, 785))
            self.assertFalse(win._bottom_stacked)
            self._check(win)
            # 半分の幅: 設定欄が下へ回る。
            win.resize(960, 1000)
            QTest.qWait(200)
            self.assertEqual(win.width(), 960)
            self.assertTrue(win._bottom_stacked)
            self._check(win)
            # 広げて戻すと、並びも高さも元に戻る。
            win.resize(1700, 1000)
            QTest.qWait(200)
            self.assertFalse(win._bottom_stacked)
            win.resize(1536, 785)
            QTest.qWait(200)
            self.assertEqual((win.width(), win.height()), (1536, 785))
            self._check(win)

    def _check(self, win):
        from PySide6.QtGui import QFontMetrics
        from neotja.ui_scale import px
        pd = win.preview_dock
        # 道具は 6 つとも入れ物の中。
        bar = win.toolbar_bottom
        self.assertEqual(len(bar._items), 6)
        for b in bar._items:
            self.assertTrue(bar.rect().contains(b.geometry()), b.text())
        # コース名: 余白の指定が効いていて、字が高さに入る。
        c = pd.course_button
        self.assertTrue(c.styleSheet().startswith("QPushButton {"))
        self.assertIn("padding: 0px", c.styleSheet())
        self.assertLessEqual(QFontMetrics(c.font()).ascent(), c.height())
        # 作譜ペインは段に収まり、いちばん下の行まで見える。
        room = pd._bh(pd._bottom_h_stack) - 2 * px(8, pd._bottom_scale)
        self.assertLessEqual(pd.chart_edit.height(), room)
        y, h = pd.chart_edit._row_rects()["gogo"]
        self.assertLessEqual(y + h, pd.chart_edit.height())
        # 左下の字は切れていない(offscreen は字体が無く幅が倍になるので見ない)。
        from PySide6.QtGui import QGuiApplication
        real = QGuiApplication.platformName() == "windows"
        for w in (win.encoding_label, win.btn_theme, win.lbl_scale) if real else ():
            self.assertGreaterEqual(w.width(), w.sizeHint().width(), w.text())
        # 下の段は右ペインの中。
        self.assertGreaterEqual(win.bottom_row.height(), win._bottom_min_h())
        self.assertLessEqual(win.bottom_row.geometry().bottom(),
                             win.right_pane.height())


if __name__ == "__main__":
    unittest.main()
