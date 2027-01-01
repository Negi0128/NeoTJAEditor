"""Player は誰でもランチャーから開ける(鍵は v16.3 で外した)。

実行: アプリのフォルダで `PYTHONPATH=. .venv/Scripts/python.exe tests/test_player_lock.py`
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gui_support import editor_session, real_qt_test  # noqa: E402

SHOT = os.environ.get('NEOTJA_SHOT')


class LockTests(unittest.TestCase):
    @real_qt_test
    def test_launcher_opens_player(self):
        from neotja import settings
        self.assertNotIn('player_unlocked', settings.default_settings())
        with editor_session() as (win, _root):
            win.config_data['player_unlocked'] = False      # 前の版の設定が残っていても
            win.show()
            sc = win.start_screen
            self.assertFalse(hasattr(sc, 'btn_dani'))
            if SHOT:
                win.resize(1600, 900)
                from PySide6.QtTest import QTest
                QTest.qWait(200)
                win.start_screen.grab().save(SHOT)
            sc.btn_player.click()
            self.assertTrue(win.is_player_visible())
            win._leave_player()


if __name__ == '__main__':
    unittest.main()
