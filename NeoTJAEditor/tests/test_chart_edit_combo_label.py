"""作譜: 選んだ音符の横に、何コンボ目かを出す(PeepoDrumKit のように。2026-12-10)。"""
import os
import unittest
from fractions import Fraction
from pathlib import Path

from gui_support import editor_session, open_test_chart, real_qt_test


class ChartEditComboLabelTest(unittest.TestCase):
    @real_qt_test
    def test_selected_note_combo_number(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.show()
            # 1小節目に4つ、2小節目に 1 2 0 4 と連打。連打は数えない。
            open_test_chart(win, root, body="1111,\n1204,\n5000,\n8000,\n1111,\n")
            pd = win.preview_dock
            pd.set_game_preview_visible(True)
            pd.show_chart_edit()
            QTest.qWait(300)
            ce = pd.chart_edit
            ce.set_grid(4)
            key = lambda m, s: ("note", Fraction(m) + Fraction(s, 4))
            ce.set_selection({key(1, 1)})
            got = ce.selected_combo_numbers()
            self.assertEqual([n for _t, n in got], [6])
            # 大音符も1つ。
            ce.set_selection({key(1, 3)})
            self.assertEqual([n for _t, n in ce.selected_combo_numbers()], [7])
            # 連打のあとも続きから数える(連打は入らない)。
            ce.set_selection({key(4, 0)})
            self.assertEqual([n for _t, n in ce.selected_combo_numbers()], [8])
            # たくさん選んだら、ぜんぶに出す。
            ce.set_selection({key(0, s) for s in range(4)} | {key(4, 0), key(4, 1)})
            self.assertEqual([n for _t, n in ce.selected_combo_numbers()], [1, 2, 3, 4, 8, 9])
            # 何も選んでいなければ出さない。
            ce.set_selection(set())
            self.assertEqual(ce.selected_combo_numbers(), [])
            # ゲーム画面のコンボと同じ数え方(その音符の時刻までの数)。
            ce.set_selection({key(1, 3)})
            t, n = ce.selected_combo_numbers()[0]
            self.assertEqual(pd.chart_preview.combo_at(t + ce.offset), n)
            # 上のレーンにも同じ音符が渡る(添字 = 時刻順の番号)。
            ce.set_selection({key(0, 2), key(1, 0), key(1, 1)})
            idx, labels = pd.chart_preview.selected_note_marks()
            self.assertEqual(sorted(idx), [2, 4, 5])
            self.assertEqual(labels, {2: 3, 4: 5, 5: 6})
            # 作譜を出していないときは、レーンには出さない。
            pd.set_bottom_mode(pd.MODE_TITLE)
            self.assertEqual(pd.chart_preview.selected_note_marks()[0], frozenset())
            pd.show_chart_edit()
            self.assertEqual(sorted(pd.chart_preview.selected_note_marks()[0]), [2, 4, 5])
            # 再生しても選択は残る。
            frames = pd.chart_preview.frames_painted
            pd.btn_play.click()
            QTest.qWait(400)
            self.assertTrue(pd.audio.is_playing())
            self.assertGreater(pd.chart_preview.frames_painted, frames)
            self.assertEqual(sorted(pd.chart_preview.selected_note_marks()[0]), [2, 4, 5])
            pd.btn_play.click()
            QTest.qWait(100)
            ce.set_selection(set())
            self.assertEqual(pd.chart_preview.selected_note_marks(), (frozenset(), {}))
            out = os.environ.get("NEOTJA_TEST_OUTPUT")
            if out:
                ce.set_selection({key(1, 0), key(1, 1), key(1, 3)})
                ce.set_cursor_address(1, 0)
                QTest.qWait(400)
                Path(out).mkdir(parents=True, exist_ok=True)
                pd.game_preview_window.grab().save(str(Path(out) / "combo-label.png"))


if __name__ == "__main__":
    unittest.main()
