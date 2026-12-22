# 縮小表示でも作譜ペインをゲーム画面の面の中で描く(ノートPC の fps。2026-12-23)。
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class ScaledPaneHostTests(unittest.TestCase):
    @real_qt_test
    def test_pane_stays_in_screen_when_scaled(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.resize(1600, 960)
            win.show()
            open_test_chart(win, root)
            pd = win.preview_dock
            gs, gpw, ce = pd.game_screen, pd.game_preview_window, pd.chart_edit
            host = gpw.scaled_host
            pd.set_bottom_mode(pd.MODE_EDIT)
            win._fitting_player = True      # 窓の幅に合わせた倍率へ戻させない

            def layout(s):
                pd.apply_preview_scale(s)
                gpw.refit()
                QTest.qWait(80)
                p = ce.mapTo(gpw, QPoint(0, 0))
                return (p.x(), p.y(), ce.width(), ce.height(),
                        gpw.width(), gpw.height())

            # CPU の画面は今までどおり、縮めたら下部パネルへ戻す。
            cpu = {}
            for s in (1.0, 0.94, 0.75, 0.5):
                cpu[s] = layout(s)
                self.assertEqual(gs.pane() is ce, s == 1.0)
            # GPU の画面は倍率を自分で飲む(offscreen では GL を作れないので印だけ)。
            gs.gpu_screen = True
            for s in (0.94, 0.75, 0.5, 1.0, 0.94):
                self.assertEqual(layout(s), cpu[s], s)       # 置き場所は同じ
                self.assertIs(gs.pane(), ce)
                self.assertTrue(ce.isVisible())
                self.assertEqual(host.size(), gs.size())
            # 倍率を変えてもキーの受け先は外れない。
            win.activateWindow()
            ce.setFocus()
            if ce.hasFocus():
                layout(0.75)
                self.assertTrue(ce.hasFocus())
            # ほかのモード・元の倍率へ行って戻れる。
            pd.set_bottom_mode(pd.MODE_TITLE)
            self.assertIsNone(gs.pane())
            pd.set_bottom_mode(pd.MODE_EDIT)
            self.assertIs(gs.pane(), ce)
            gs.gpu_screen = False

    @real_qt_test
    def test_baked_digits_and_frame_state(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter, QPixmap
        with editor_session() as (win, root):
            open_test_chart(win, root)
            gs = win.preview_dock.game_screen
            sheet = QPixmap(300, 40)
            sheet.fill(Qt.transparent)
            q = QPainter(sheet)
            for i in range(10):
                q.fillRect(i * 30 + 3, 4 + i, 22, 20, Qt.GlobalColor(7 + i % 6))
            q.end()

            def shot(value, right, dpr):
                gs._dpr = dpr
                im = QImage(int(300 * dpr), int(80 * dpr),
                            QImage.Format_ARGB32_Premultiplied)
                im.fill(Qt.black)
                p = QPainter(im)
                p.scale(dpr, dpr)
                gs._draw_digits(p, sheet, value, right=right, y=11, scale=0.8,
                                advance=0.93, y_offsets={1: 2, 4: -1})
                p.end()
                return im
            for dpr in (1.0, 1.25, 1.5):
                for right in (250.0, 250.4, 233.7):
                    gs._digit_bakes = None
                    first = shot(1402958, right, dpr)      # 1桁ずつ
                    for _ in range(5):
                        last = shot(1402958, right, dpr)   # 焼いた1枚
                    self.assertTrue(any(isinstance(v, tuple)
                                        for v in gs._digit_bakes.values()))
                    self.assertEqual(first, last, (dpr, right))
            # 1コマの中では現在値を1回しか計算しない。外では毎回読む。
            cp, n = win.preview_dock.chart_preview, [0]
            real = cp._read_game_state

            def count():
                n[0] += 1
                return real()
            cp._read_game_state = count
            cp.begin_frame()
            self.assertIs(cp.game_state(), cp.game_state())
            cp.end_frame()
            self.assertEqual(n[0], 1)
            cp.game_state()
            cp.game_state()
            self.assertEqual(n[0], 3)


if __name__ == "__main__":
    unittest.main()
