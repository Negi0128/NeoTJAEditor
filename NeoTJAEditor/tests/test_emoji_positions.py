"""絵文字のある譜面でも、本文の書き換えが1文字もずれないこと(2026-12-19)。"""
import json
import tempfile
import unittest
from pathlib import Path

from neotja import settings
from neotja.text_pos import from_qt, to_qt
from gui_support import real_qt_test, close_test_editor

EMOJI = '😀🥁'
TEXT = ('TITLE:@\nBPM:120\nCOURSE:oni\nLEVEL:8\n#START\n'
        '10\n#SCROLL 2\n20\n#BPMCHANGE 160\n30\n#SCROLL 3\n40,\n'
        '#LYRIC @\n1111,\n2222,\n0,\n#END\n')


class TextPosTests(unittest.TestCase):
    def test_round_trip(self):
        t = 'あ😀b🥁c'
        self.assertEqual([to_qt(t, i) for i in range(6)], [0, 1, 3, 4, 6, 7])
        for i in range(6):
            self.assertEqual(from_qt(t, to_qt(t, i)), i)


class EmojiEditTests(unittest.TestCase):
    @real_qt_test
    def test_every_edit_matches_the_plain_text(self):
        keep = (settings.settings_path, settings._fallback_settings_path,
                settings._primary_settings_path)
        with tempfile.TemporaryDirectory(prefix='neotja-emoji-') as scratch:
            path = Path(scratch) / 'settings.json'
            cfg = settings.default_settings()
            cfg.update(master_volume=0.0, check_updates_on_startup=False,
                       auto_save_enabled=False, gpu_render=False)
            path.write_text(json.dumps(cfg), encoding='utf-8')
            settings.settings_path = lambda: path
            settings._fallback_settings_path = lambda: path
            settings._primary_settings_path = lambda: path
            from PySide6.QtGui import QTextCursor
            from PySide6.QtWidgets import QApplication
            from neotja.main_window import MainWindow
            app = QApplication.instance() or QApplication([])
            win = MainWindow(app)
            try:
                win.show()
                ed = win.editor

                def cursor_to(needle):
                    ed.setTextCursor(ed.document().find(needle))

                def delete_cmds():
                    win._apply_chart_op({'kind': 'delete_items', 'items': [
                        {'kind': 'cmd', 'name': 'SCROLL', 'pos': (1, 4)},
                        {'kind': 'cmd', 'name': 'SCROLL', 'pos': (3, 4)}]})

                def measure(op, arg=None):
                    cursor_to('1111')
                    win._measure_op(op, arg)

                actions = {
                    'delete': delete_cmds,
                    'place': lambda: win._apply_chart_op(
                        {'kind': 'key', 'a': (1, 4), 'grid': 16, 'char': '2'}),
                    'slot': lambda: win._apply_note_edit(1, 0, 4, '4'),
                    'dup': lambda: measure('dup'),
                    'del': lambda: measure('del'),
                    'ins': lambda: measure('ins'),
                    'move': lambda: measure('move', 'down'),
                }
                for name, act in actions.items():
                    got = []
                    for word in ('x', EMOJI):
                        ed.setPlainText(TEXT.replace('@', word))
                        cursor_to('1111')
                        before = ed.toPlainText()
                        act()
                        after = ed.toPlainText()
                        self.assertNotEqual(before, after, name)
                        cur = ed.textCursor()
                        got.append((after.replace(word, '@'), cur.blockNumber(),
                                    cur.positionInBlock()))
                        ed.undo()
                        self.assertEqual(ed.toPlainText(), before, name)
                    self.assertEqual(got[0], got[1], name)
                ed.setPlainText(TEXT.replace('@', EMOJI))
                end = ed.toPlainText()
                state = win._state_before(to_qt(end, end.index('40,')))
                self.assertEqual((state[0], state[2]), (160.0, 3.0))
            finally:
                close_test_editor(win)
                (settings.settings_path, settings._fallback_settings_path,
                 settings._primary_settings_path) = keep


if __name__ == '__main__':
    unittest.main()
