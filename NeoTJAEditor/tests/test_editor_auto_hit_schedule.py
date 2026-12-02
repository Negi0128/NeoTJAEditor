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


if __name__ == "__main__":
    unittest.main()
