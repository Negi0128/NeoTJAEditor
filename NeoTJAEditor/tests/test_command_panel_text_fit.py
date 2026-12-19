# 命令パネルのボタンの字が、縮めても削れない(利用者の報告 2026-12-20
# 「文字収まってなくない？」)。余白だけが原寸で残り、75% で「追加」が欠けていた。
import unittest

from gui_support import real_qt_test


class CommandPanelTextFitTests(unittest.TestCase):
    @real_qt_test
    def test_text_fits_at_every_scale(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import (QApplication, QPushButton, QStyle,
                                       QStyleOptionButton)
        from neotja.command_panel import CommandPanel
        from neotja.theme import apply_theme
        self.app = QApplication.instance() or QApplication([])
        apply_theme(self.app, "dark")
        panel = CommandPanel()
        try:
            panel.move(-6000, 100)
            panel.show()
            for level, branches in ((None, False), ("auto", True), ("M", True)):
                panel.set_branch(level, branches)
                for s in (1.0, 0.75, 0.6, 0.5, 1.5):
                    panel.set_ui_scale(s)
                    QTest.qWait(30)
                    for b in panel.findChildren(QPushButton):
                        if (not b.text() or not b.isVisible()
                                or b.objectName() == "cmdMark"):
                            continue
                        o = QStyleOptionButton()
                        b.initStyleOption(o)
                        room = b.style().subElementRect(
                            QStyle.SE_PushButtonContents, o, b)
                        fm = b.fontMetrics()
                        at = (s, level, b.text())
                        self.assertGreaterEqual(
                            room.width(), fm.horizontalAdvance(b.text()), at)
                        self.assertGreaterEqual(room.height(), fm.ascent(), at)
                        box = b.parentWidget()
                        self.assertLessEqual(
                            b.geometry().bottom(), box.rect().bottom(), at)
        finally:
            panel.close()
            panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
