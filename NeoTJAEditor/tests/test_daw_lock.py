"""DAW は隠してある。既定はオフで、settings.json の daw_unlocked を手で
true にしたときだけモードに並ぶ(2026-12-04)。"""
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
    def test_hidden_from_settings_and_help(self):
        """いまは隠してある: 環境設定にも、ヘルプの目次にも出さない。"""
        from neotja.dialogs import help_window
        from neotja.dialogs.settings_dialog import SettingsDialog
        self.assertFalse(any("DAW" in k or "DAW" in v
                             for k, v in help_window.CHAPTERS.items()))
        with editor_session() as (win, _root):
            win.config_data["daw_unlocked"] = True       # 手で入れた人のぶん
            dlg = SettingsDialog(win)
            try:
                self.assertFalse(hasattr(dlg, "daw_unlock_check"))
                dlg._save()
                # 保存しても消さない(欄が無いので触らない)。
                self.assertTrue(win.config_data["daw_unlocked"])
            finally:
                dlg.close()
                dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
