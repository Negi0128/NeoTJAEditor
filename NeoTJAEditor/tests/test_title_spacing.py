# 曲名の字間を書体の値(palt)で詰める(利用者の決定 2026-12-24)。
import os
import unittest

from gui_support import editor_session, real_qt_test


class TitleSpacingTests(unittest.TestCase):
    @real_qt_test
    def test_title_is_tighter_but_same_size(self):
        from PySide6.QtGui import QFont, QFontMetricsF
        from neotja import game_screen, settings
        if not os.path.exists(os.path.join(str(settings.skin_dir()),
                                           game_screen.TITLE_FONT_FILE)):
            self.skipTest("勘亭流の書体が無い")
        with editor_session() as (win, _root):
            screen = win.preview_dock.game_screen
            screen._title_family = game_screen.load_title_font()
            f, text, size, _left = screen._fit_title_line("リトルドンカマ", 1240, 37, 16)
            self.assertEqual((text, size), ("リトルドンカマ", 37))
            plain = QFont(screen._title_family)
            plain.setPixelSize(37)
            ratio = (QFontMetricsF(f).horizontalAdvance(text)
                     / QFontMetricsF(plain).horizontalAdvance(text))
            self.assertLess(ratio, 0.95)
            self.assertGreater(ratio, 0.8)


if __name__ == "__main__":
    unittest.main()
