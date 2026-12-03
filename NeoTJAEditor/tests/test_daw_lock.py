"""DAW は Player と同じく実験的機能。環境設定で有効にしたときだけ出る(2026-12-04)。"""
import unittest

from gui_support import editor_session, open_test_chart, real_qt_test


class DawLockTest(unittest.TestCase):
    @real_qt_test
    def test_daw_hidden_until_unlocked(self):
        from neotja import settings
        self.assertFalse(settings.default_settings()["daw_unlocked"])
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = False
            win.show()
            open_test_chart(win, root)
            d = win.preview_dock
            # 鍵が掛かっていると DAW へは入れない(作譜へ落ちる)。
            d.set_bottom_mode(d.MODE_WAVE)
            self.assertEqual(d.bottom_stack.currentIndex(), d.MODE_EDIT)
            # モード切替を一周しても DAW を通らない。
            seen = set()
            for _ in range(len(d._mode_names) + 1):
                d.cycle_bottom_mode()
                seen.add(d.bottom_stack.currentIndex())
            self.assertNotIn(d.MODE_WAVE, seen)
            # 有効にすると入れる。
            win.config_data["daw_unlocked"] = True
            d.set_bottom_mode(d.MODE_WAVE)
            self.assertEqual(d.bottom_stack.currentIndex(), d.MODE_WAVE)
            # DAW にいるときに鍵を掛けたら作譜へ戻る。
            win.config_data["daw_unlocked"] = False
            d.apply_daw_lock()
            self.assertEqual(d.bottom_stack.currentIndex(), d.MODE_EDIT)

    @real_qt_test
    def test_settings_checkbox(self):
        from neotja.dialogs.settings_dialog import SettingsDialog
        from neotja import settings
        self.assertIn("daw_unlocked", settings._SETTINGS_KEYS)
        with editor_session() as (win, _root):
            win.config_data["daw_unlocked"] = False
            dlg = SettingsDialog(win)
            try:
                self.assertFalse(dlg.daw_unlock_check.isChecked())
                dlg.daw_unlock_check.setChecked(True)
                dlg._save()
                self.assertTrue(win.config_data["daw_unlocked"])
                self.assertTrue(win.preview_dock.daw_unlocked())
            finally:
                dlg.close()
                dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
