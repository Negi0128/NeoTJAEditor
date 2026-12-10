"""止めた位置が音符に重なったら、その音符を叩いた瞬間として見せる(2026-12-10)。

描く時刻は整数ミリ秒へ切り捨てるので、グリッドに合わせて止めても音符より
1ms 弱手前になり、目の前の音符がコンボに数えられていなかった。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class PauseOnNoteTest(unittest.TestCase):
    @real_qt_test
    def test_grid_stop_counts_the_note(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.show()
            # BPM173 の16分は整数ミリ秒に乗らない。
            open_test_chart(win, root, body="1020102010201020,\n" * 8, bpm=173)
            pd = win.preview_dock
            pd.set_game_preview_visible(True)
            pd.show_chart_edit()
            QTest.qWait(300)
            ce = pd.chart_edit
            ce.set_grid(16)
            cp = pd.chart_preview
            ce.set_cursor_address(3, 4)        # 4小節目(0から数えて3)の2つ目の音符 = 27コンボ目
            QTest.qWait(300)
            now, combo, hit = cp.game_state()
            self.assertEqual(combo, 27)
            self.assertEqual(hit, (cp.PAUSE_HIT_PHASE, "1", 27))
            # 音符の無いグリッドでは今まで通り(1つ前の音符から経過した秒数)。
            ce.set_cursor_address(3, 5)
            QTest.qWait(300)
            now, combo, hit = cp.game_state()
            self.assertEqual(combo, 27)
            self.assertGreater(hit[0], 0.05)


if __name__ == "__main__":
    unittest.main()
