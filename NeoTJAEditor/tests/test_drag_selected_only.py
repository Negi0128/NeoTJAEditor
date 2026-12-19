# 音符は、押す前から選んであったものだけを引っぱって動かせる。
# 引っぱっているあいだの計算は、つかんだときに1回だけ作る(2026-12-20)。
import json
import tempfile
import unittest
import wave
from fractions import Fraction
from pathlib import Path
from unittest import mock

from gui_support import close_test_editor, real_qt_test
from neotja import note_edit, settings


class DragSelectedOnlyTests(unittest.TestCase):
    @real_qt_test
    def test_drag(self):
        tmp = tempfile.TemporaryDirectory(prefix="neotja-drag-")
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "settings.json"
        cfg = settings.default_settings()
        cfg.update(master_volume=0.0, check_updates_on_startup=False,
                   auto_save_enabled=False, gpu_render=False)
        path.write_text(json.dumps(cfg), encoding="utf-8")
        for name in ("settings_path", "_fallback_settings_path",
                     "_primary_settings_path"):
            p = mock.patch.object(settings, name, lambda: path)
            p.start()
            self.addCleanup(p.stop)
        with wave.open(str(Path(tmp.name) / "t.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(b"\0\0" * 44100 * 10)
        text = ("TITLE:t\nBPM:120\nWAVE:t.wav\nCOURSE:oni\n#START\n"
                "1000000020000000,\n0,\n0,\n#END\n")
        tja = Path(tmp.name) / "t.tja"
        tja.write_text(text, encoding="cp932")

        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from neotja.main_window import MainWindow
        self.app = QApplication.instance() or QApplication([])
        win = MainWindow(self.app)
        try:
            win.show()
            win._open_path(str(tja))
            pd = win.preview_dock
            pd.set_game_preview_visible(True)
            pd.show_chart_edit()
            QTest.qWait(250)
            ce = pd.chart_edit
            ce.set_grid(16)
            ce.set_follow_window(6.0)
            ce.view_start = -0.5
            QTest.qWait(50)
            top, height = ce._row_rects()["note"]
            y = top + (height - int(height * ce.WAVE_FRAC)) // 2

            def x(slot):
                return int(ce._sec_to_x(ce._address_time(0, slot, 16)))

            def drag(a, b, mod=Qt.NoModifier):
                QTest.mousePress(ce, Qt.LeftButton, mod, QPoint(x(a), y))
                for s in range(a + 1, b + 1):
                    QTest.mouseMove(ce, QPoint(x(s), y), delay=30)
                QTest.mouseRelease(ce, Qt.LeftButton, mod, QPoint(x(b), y))
                QTest.qWait(150)

            don, ka = ("note", Fraction(0)), ("note", Fraction(1, 2))
            ce.clear_selection()
            # 選んでいない音符は、引いても動かない。選ばれるだけ。
            drag(8, 11)
            self.assertEqual(win.editor.toPlainText(), text)
            self.assertEqual(ce._sel, {ka})
            self.assertEqual(ce._cursor_addr()[:2], (0, 8))
            # ほかの音符を選んでいても同じ。
            drag(0, 3)
            self.assertEqual(win.editor.toPlainText(), text)
            self.assertEqual(ce._sel, {don})
            # Ctrl で足しながら引いても動かない。
            drag(8, 11, Qt.ControlModifier)
            self.assertEqual(win.editor.toPlainText(), text)
            self.assertEqual(ce._sel, {don, ka})
            # 選んであるものは、まとめて動く。計算を作るのは、引っぱりで1回と
            # 離したとき(本文へ書く)の1回だけ。
            real = note_edit.MovePlanner
            with mock.patch.object(note_edit, "MovePlanner",
                                   side_effect=real) as made:
                drag(8, 11)
            self.assertLessEqual(made.call_count, 2)
            self.assertIn("0001000000020000,", win.editor.toPlainText())
            # 本文が変わったあとは作り直す(古い計算を使わない)。
            drag(11, 12)
            self.assertIn("\n0102,\n", win.editor.toPlainText())
            win.editor.undo()
            win.editor.undo()
            self.assertEqual(win.editor.toPlainText(), text)
        finally:
            close_test_editor(win)


if __name__ == "__main__":
    unittest.main()
