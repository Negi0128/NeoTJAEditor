"""F1 でオート OFF のあいだ、譜面が届き直しても打音の予定が戻らないこと。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class EditorAutoHitScheduleTests(unittest.TestCase):
    @real_qt_test
    def test_schedule_stays_empty_after_refresh(self):
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root, "1111,\n1111,")
            pd = win.preview_dock
            seen = []
            orig = pd.hit_sounds.set_schedule
            def spy(notes, offset):
                seen.append(len(notes or []))
                return orig(notes, offset)
            pd.hit_sounds.set_schedule = spy
            win._on_f1()
            self.assertFalse(pd.editor_auto)
            self.assertEqual(seen[-1], 0)
            data = pd._last_preview_data
            self.assertIsNotNone(data)
            pd.set_preview_data(data)
            self.assertEqual(seen[-1], 0)
            win._on_f1()
            self.assertTrue(pd.editor_auto)
            self.assertGreater(seen[-1], 0)

    @real_qt_test
    def test_place_note_then_play_keeps_schedule_empty(self):
        """オート OFF で音符を置き、すぐ再生しても譜面の打音が戻らない。

        置いたあとの読み直し(遅れて届く set_preview_data)が、再生が
        始まってから打音の予定を組み直していた。"""
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.show()
            open_test_chart(win, root, "1111,\n1111,\n0000,\n0000,")
            pd = win.preview_dock
            pd.show_chart_edit()
            win._on_f1()
            self.assertFalse(pd.editor_auto)
            seen = []
            orig = pd.hit_sounds.set_schedule
            def spy(notes, offset):
                seen.append(len(notes or []))
                return orig(notes, offset)
            pd.hit_sounds.set_schedule = spy
            res = win._apply_chart_op(
                {"kind": "key", "a": (2, 4), "grid": 16, "char": "1"})
            self.assertTrue(res)
            pd._play()
            QTest.qWait(1500)
            pd.audio.pause()
            self.assertTrue(seen, "譜面の読み直しが届いていない")
            self.assertEqual(max(seen), 0, seen)


if __name__ == "__main__":
    unittest.main()
