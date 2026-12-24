# 作譜モードでもどんちゃんを出す。右クリックの「どんちゃんを表示」で
# 出し入れでき、設定に残る(利用者の指定 2026-12-02)。
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEOTJA_USER_DIR", tempfile.mkdtemp(prefix="neotja-user-"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gui_support import editor_session, open_test_chart, real_qt_test  # noqa: E402

SHOT = os.environ.get("NEOTJA_CHARA_SHOT")


class EditModeCharaTests(unittest.TestCase):
    @real_qt_test
    def test_chara_shown_in_edit_mode_and_toggle_saved(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            open_test_chart(win, root)
            dock = win.preview_dock
            gs = dock.game_screen
            dock.set_bottom_mode(dock.MODE_EDIT)
            self.assertTrue(gs.is_compact())
            self.assertTrue(gs._chara_compact)
            menu = dock.chart_edit._build_command_menu()
            from PySide6.QtWidgets import QMenu
            act = [a for sub in menu.findChildren(QMenu)
                   for a in sub.actions() if a.data() == "show_chara"][0]
            self.assertTrue(act.isChecked())
            if SHOT:
                dock.game_preview_window.show()
                QTest.qWait(1500)
                dock.game_preview_window.grab().save(SHOT)
            act.trigger()
            self.assertFalse(gs._chara_compact)
            self.assertFalse(dock.config_data["chart_edit_chara"])
            # ほかのモードでは compact でも描かない
            act.trigger()
            dock.set_bottom_mode(dock.MODE_TITLE)
            self.assertFalse(gs._chara_compact)
            dock.set_bottom_mode(dock.MODE_EDIT)
            self.assertTrue(gs._chara_compact)


if __name__ == "__main__":
    unittest.main()
