"""DAW モード: 波形をドラッグして範囲を選ぶ。端は拍・小節線へ吸い付く(2026-12-04)。"""
import unittest

from gui_support import real_qt_test


class DawRangeTest(unittest.TestCase):
    @real_qt_test
    def test_drag_snaps_and_click_seeks(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from neotja.waveform_widget import WaveformWidget
        wf = WaveformWidget(force_dark=True)
        wf.resize(800, 200)
        wf.set_follow_window(None)
        wf.duration = 10.0
        wf.set_beat_grid(120, 0.0, [(i * 0.5, i % 4 == 0) for i in range(20)])
        wf.set_range_select(True)
        seeks, ranges = [], []
        wf.seekRequested.connect(seeks.append)
        wf.rangeChanged.connect(ranges.append)
        x0, x1 = wf._sec_to_x(1.1), wf._sec_to_x(3.4)
        QTest.mousePress(wf, Qt.LeftButton, Qt.NoModifier, QPoint(x0, 50))
        QTest.mouseMove(wf, QPoint(x0 + 30, 50))
        QTest.mouseMove(wf, QPoint(x1, 50))
        QTest.mouseRelease(wf, Qt.LeftButton, Qt.NoModifier, QPoint(x1, 50))
        self.assertEqual(wf.selection_range(), (1.0, 3.5))
        self.assertEqual(seeks, [])
        # 押しただけなら選択を消して、その位置へ送る。
        QTest.mouseClick(wf, Qt.LeftButton, Qt.NoModifier, QPoint(wf._sec_to_x(6.0), 50))
        self.assertIsNone(wf.selection_range())
        self.assertEqual(len(seeks), 1)
        self.assertIsNone(ranges[-1])
        wf.deleteLater()


if __name__ == "__main__":
    unittest.main()
