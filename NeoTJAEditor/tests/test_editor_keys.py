"""Editor のキー設定(環境設定の「キー設定」と、作譜・再生での読み替え)。"""
import unittest

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from gui_support import editor_session, real_qt_test
from neotja import editor_keys as ek
from neotja import settings
from neotja.dialogs.key_settings import KeySettings

V, N, X = int(Qt.Key_V), int(Qt.Key_N), int(Qt.Key_X)


class Filter(QObject):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def eventFilter(self, obj, ev):
        return (ev.type() in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride)
                and ek.translate(self.cfg, obj, ev))


class Pane(QWidget):
    def __init__(self, scope, parent=None):
        super().__init__(parent)
        self.editor_key_scope, self.got = scope, []
        self.setFocusPolicy(Qt.StrongFocus)

    def event(self, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.KeyRelease) and ev.key() not in (
                Qt.Key_Alt, Qt.Key_Control):
            if ev.type() == QEvent.KeyPress:
                self.got.append((int(ev.key()), bool(ev.modifiers() & Qt.AltModifier)))
            ev.accept()
            return True
        return super().event(ev)


class EditorKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _pane(self, scope, **keys):
        cfg = {ek.CFG: dict(ek.default(), **keys)}
        f = Filter(cfg)
        self.app.installEventFilter(f)
        self.addCleanup(self.app.removeEventFilter, f)
        w = Pane(scope)
        w.show()
        w.setFocus()
        self.addCleanup(w.close)
        return w

    def test_defaults_match_the_settings_file(self):
        self.assertEqual(settings.default_settings()[ek.CFG], ek.default())
        self.assertEqual(ek.load({}), ek.default())
        self.assertIn(ek.CFG, settings._SETTINGS_KEYS)

    def test_broken_values(self):
        got = ek.load({ek.CFG: {"don": [V, V, "x", True, int(Qt.Key_H)], "ka": 3, "roll": []}})
        self.assertEqual((got["don"], got["ka"], got["roll"]), ([V], ek.default()["ka"], []))
        self.assertEqual(ek.add(ek.default(), "don", int(Qt.Key_W))["flip"], [])

    def test_translate_in_the_edit_pane(self):
        w = self._pane("edit", don=[V, N, X], flip=[int(Qt.Key_Tab)], range=[int(Qt.Key_F)])
        for k in (Qt.Key_V, Qt.Key_N, Qt.Key_X, Qt.Key_J, Qt.Key_Tab, Qt.Key_F, Qt.Key_D, Qt.Key_G):
            QTest.keyClick(w, k)
        want = [Qt.Key_F, Qt.Key_J, Qt.Key_F, Qt.Key_W, Qt.Key_Tab, Qt.Key_D, Qt.Key_G]
        self.assertEqual([k for k, _a in w.got], [int(k) for k in want])     # J は外れた
        w.got.clear()
        QTest.keyClick(w, Qt.Key_V, Qt.AltModifier)                          # 大音符
        QTest.keyClick(w, Qt.Key_V, Qt.ControlModifier)                      # 貼り付けのまま
        self.assertEqual(w.got, [(int(Qt.Key_F), True), (V, False)])

    def test_play_screen_keeps_its_own_tab(self):
        w = self._pane("play", don=[V], range=[X], lyric=[N])
        for k in (Qt.Key_V, Qt.Key_Tab, Qt.Key_L, Qt.Key_X):
            QTest.keyClick(w, k)
        self.assertEqual([k for k, _a in w.got],
                         [int(k) for k in (Qt.Key_F, Qt.Key_Tab, Qt.Key_L, Qt.Key_X)])

    def test_moving_keys(self):
        B, left = int(Qt.Key_B), int(Qt.Key_Left)
        for scope in ("edit", "play"):
            w = self._pane(scope, play=[B], prev=[X], first=[left], gogo=[N])
            for k in (Qt.Key_B, Qt.Key_X, Qt.Key_Left, Qt.Key_Space, Qt.Key_Right):
                QTest.keyClick(w, k)
            self.assertEqual([k for k, _a in w.got], [int(k) for k in (
                Qt.Key_Space, Qt.Key_Left, Qt.Key_Home, Qt.Key_Right)])
            self.doCleanups()
        self.assertEqual(ek.text_of(left), "←")

    @real_qt_test
    def test_play_key_works_with_the_focus_on_a_button(self):
        from PySide6.QtWidgets import QPushButton
        with editor_session() as (win, _root):
            hits, clicks = [], []
            win.preview_dock._toggle_play_pause = lambda: hits.append(1)
            b = QPushButton(win)
            b.clicked.connect(lambda: clicks.append(1))
            win.show()
            b.show()
            win.activateWindow()
            b.setFocus()
            self.app.processEvents()
            if QApplication.focusWidget() is not b:
                self.skipTest("フォーカスが取れない")
            QTest.keyClick(b, Qt.Key_Space)
            self.assertEqual((len(hits), len(clicks)), (1, 0))
            win.config_data[ek.CFG] = dict(ek.default(), play=[V])
            QTest.keyClick(b, Qt.Key_V)
            QTest.keyClick(b, Qt.Key_Space)
            self.assertEqual((len(hits), len(clicks)), (2, 1))

    def test_text_fields_are_untouched(self):
        w = self._pane("edit", don=[V])
        box = QLineEdit(w)
        box.show()
        QTest.keyClicks(box, "vfj")
        self.assertEqual(box.text(), "vfj")

    def _page(self):
        p = KeySettings({})
        p.resize(640, 480)
        p.show()
        p.activateWindow()
        self.addCleanup(p.close)
        return p

    def test_page_adds_moves_removes_and_resets(self):
        p = self._page()
        self.assertEqual([c.text() for c in p.chips("range")], ["Tab"])
        b = p.add_button("don")
        b.click()
        self.assertEqual(b.text(), "キーを押す")
        QTest.keyClick(b, Qt.Key_H)                 # ほかの役目のキーは断る。待ったまま
        self.assertTrue(b.waiting)
        self.assertIn("凡例", p.note.text())
        QTest.keyClick(b, Qt.Key_Tab)               # 範囲選択から移る
        self.assertEqual((p.keys["don"][-1], p.keys["range"]), (int(Qt.Key_Tab), []))
        self.assertEqual(p.note.text(), "")
        b = p.add_button("don")
        b.click()
        QTest.keyClick(b, Qt.Key_Escape)
        self.assertFalse(b.waiting)
        b.click()
        QTest.keyClick(b, Qt.Key_V)
        self.assertIsNone(p.add_button("don"))      # 4つで「＋」は消える
        p.chips("don")[0].click()
        self.assertEqual(p.keys["don"], [int(Qt.Key_J), int(Qt.Key_Tab), V])
        p.reset()
        self.assertEqual(p.keys, ek.default())
        self.assertEqual(len(p.chips("don")), 2)

    @real_qt_test
    def test_saved_keys_place_notes_in_the_real_pane(self):
        from neotja.dialogs.settings_dialog import SettingsDialog
        with editor_session() as (win, _root):
            dlg = SettingsDialog(win)
            self.addCleanup(dlg.deleteLater)
            dlg.key_settings.take("don", V)
            dlg.key_settings.take("flip", X)
            self.assertNotIn(V, win.config_data[ek.CFG]["don"])   # 保存するまで変わらない
            dlg._save()
            self.assertIn(V, win.config_data[ek.CFG]["don"])
            pane, got = win.preview_dock.chart_edit, []
            pane._peepo_note_key = lambda c, mods: got.append((c, bool(mods & Qt.AltModifier)))
            pane._delete_or_transform = got.append
            QTest.keyClick(pane, Qt.Key_V)
            QTest.keyClick(pane, Qt.Key_V, Qt.AltModifier)
            QTest.keyClick(pane, Qt.Key_X)
            self.assertEqual(got, [("1", False), ("1", True), "flip"])


if __name__ == "__main__":
    unittest.main()
