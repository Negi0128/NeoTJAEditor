# 「移動の基準」「波形の高さ」を変えたあと、本体が別の設定を保存しても元に戻らない。
import unittest

from gui_support import editor_session, real_qt_test
from neotja import settings


class MoveBasisSavedTests(unittest.TestCase):
    @real_qt_test
    def test_survives_main_window_save(self):
        with editor_session() as (win, root):
            ce = win.preview_dock.chart_edit
            self.assertEqual(ce._move_basis, "grid")
            ce.set_move_basis("time")
            ce.set_wave_gain(2.0)
            win.config_data["editor_zoom_test"] = 1
            settings.save_settings(win.config_data)
            self.assertEqual(
                settings.load_settings()["chart_edit_move_basis"], "time")
            self.assertEqual(
                settings.load_settings()["chart_edit_wave_gain"], 2.0)


if __name__ == "__main__":
    unittest.main()
