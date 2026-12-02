# 作譜ペインで ↑ / ↓ を押しっぱなしにすると分割が続けて変わる
# (利用者の報告 2026-12-02)。OS の自動連射に頼らず自前で刻む。
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class GridKeyRepeatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _send(self, w, etype, key, auto=False):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeyEvent
        self.app.sendEvent(w, QKeyEvent(etype, key, Qt.NoModifier, "", auto))

    def test_holding_up_keeps_changing_grid_until_release(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtTest import QTest
        from neotja.chart_edit_widget import ChartEditWaveform, GRID_CHOICES
        ce = ChartEditWaveform(show_demo=False, show_stereo=False)
        self.addCleanup(ce.deleteLater)
        ce.show()
        ce._grid = 1
        self._send(ce, QEvent.KeyPress, Qt.Key_Up)
        self.assertEqual(ce._grid, GRID_CHOICES[1])
        # 自動連射のイベントが来ても二重には進まない
        self._send(ce, QEvent.KeyPress, Qt.Key_Up, auto=True)
        self.assertEqual(ce._grid, GRID_CHOICES[1])
        QTest.qWait(ce.GRID_REPEAT_DELAY_MS + 4 * ce.GRID_REPEAT_INTERVAL_MS + 40)
        held = GRID_CHOICES.index(ce._grid)
        self.assertGreaterEqual(held, 3)
        self._send(ce, QEvent.KeyRelease, Qt.Key_Up, auto=True)   # 連射の離しでは止まらない
        self._send(ce, QEvent.KeyRelease, Qt.Key_Up)
        after = ce._grid
        QTest.qWait(ce.GRID_REPEAT_DELAY_MS + 100)
        self.assertEqual(ce._grid, after)
        # ↓ も同じ。フォーカスが外れたら止まる。
        self._send(ce, QEvent.KeyPress, Qt.Key_Down)
        self.assertEqual(GRID_CHOICES.index(ce._grid), GRID_CHOICES.index(after) - 1)
        ce._stop_grid_repeat()
        self.assertFalse(ce._grid_repeat_timer.isActive())

    def test_releasing_other_key_keeps_repeat(self):
        # ↑ を押したまま ↓ を押し、↑ だけ離す。↓ の連続は止まらない。
        from PySide6.QtCore import QEvent, Qt
        from neotja.chart_edit_widget import ChartEditWaveform
        ce = ChartEditWaveform(show_demo=False, show_stereo=False)
        self.addCleanup(ce.deleteLater)
        ce.show()
        self._send(ce, QEvent.KeyPress, Qt.Key_Up)
        self._send(ce, QEvent.KeyPress, Qt.Key_Down)
        self._send(ce, QEvent.KeyRelease, Qt.Key_Up)
        self.assertEqual(ce._grid_repeat_dir, -1)
        self.assertTrue(ce._grid_repeat_timer.isActive())
        self._send(ce, QEvent.KeyRelease, Qt.Key_Down)
        self.assertFalse(ce._grid_repeat_timer.isActive())


if __name__ == '__main__':
    unittest.main()
