"""mcz / zip を「開く」とドロップの口から開く。"""
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from gui_support import editor_session, real_qt_test
from test_chart_pack import _mc


class OpenPackTest(unittest.TestCase):
    @real_qt_test
    def test_open(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)

        def pack(name, files):
            p = os.path.join(root, name)
            with zipfile.ZipFile(p, "w") as z:
                for n, b in files:
                    z.writestr(n, b)
            return p
        one = pack("1.mcz", [("1.mc", _mc()), ("1491412240.ogg", b"OggS")])
        two = pack("2.mcz", [("1.mc", _mc("Hard Lv.13", title="ふたつ")),
                             ("2.mc", _mc(title="ふたつ"))])
        bad = pack("3.zip", [("a.txt", b"x")])
        with editor_session() as (win, *_rest):
            win.editor.modified_lines.clear()
            win._mark_saved()
            opened = []
            real = win._open_path_impl
            win._open_path_impl = lambda p: (opened.append(p), real(p))[1]
            win._open_dropped(one)
            self.assertEqual(win.current_file, os.path.join(
                root, "試験_の曲", "試験_の曲.tja"))
            self.assertIn("WAVE:試験_の曲.ogg", win.editor.toPlainText())
            self.assertFalse(win.isWindowModified())
            self.assertIn(win.current_file, win.config_data["recent_files"])
            before = win.current_file
            with mock.patch("neotja.main_window.QInputDialog.getItem",
                            return_value=("", False)):
                win._open_path(two)          # やめた
            with mock.patch("neotja.main_window.QMessageBox.warning") as w:
                win._open_path(bad)          # 譜面が無い
            self.assertEqual(w.call_count, 1)
            self.assertEqual((win.current_file, len(opened)), (before, 1))
            with mock.patch("neotja.main_window.QInputDialog.getItem",
                            side_effect=lambda *a: (a[3][0], True)):
                win._open_path(two)
            self.assertIn("COURSE:Hard", win.editor.toPlainText())


if __name__ == "__main__":
    unittest.main()
