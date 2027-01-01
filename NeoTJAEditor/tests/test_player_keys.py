"""キー設定(太鼓の4か所のキー)。"""
import unittest

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

import gui_support  # noqa: F401
from neotja.player import key_config as kc
from neotja.player.key_page import KeyPage

D, F, J, K = kc.PADS
C, S = int(Qt.Key_C), int(Qt.Key_S)


class Filter(QObject):
    """MainWindow のアプリ全体のフィルタの代わり。"""

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def eventFilter(self, obj, ev):
        return (ev.type() in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride)
                and kc.translate(self.cfg, obj, ev))


class Box(QWidget):
    def __init__(self, parent=None, take=True):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.got, self.take = [], take

    def keyPressEvent(self, ev):
        self.got.append((ev.key(), ev.isAutoRepeat()))
        ev.setAccepted(self.take)


class KeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.cfg = {}
        self.filter = Filter(self.cfg)
        self.app.installEventFilter(self.filter)
        self.addCleanup(self.app.removeEventFilter, self.filter)

    def _show(self, w, focus=None):
        w.resize(1280, 660)
        w.show()
        w.activateWindow()
        (focus or w).setFocus()
        self.addCleanup(w.close)
        self.app.processEvents()

    def test_load_is_safe(self):
        self.assertEqual(kc.load({}), kc.default())
        for bad in (None, 3, [[D]], "DFJK"):
            self.assertEqual(kc.load({kc.CFG: bad}), kc.default())
        got = kc.load({kc.CFG: [[D, "x", True, int(Qt.Key_Escape)], [F, D], [1 + i + J for i in range(9)], []]})
        self.assertEqual(got[:2] + got[3:], [[D], [F], []])
        self.assertEqual(len(got[2]), kc.MAX)

    def test_add_takes_the_key_from_the_other_pad(self):
        pads = kc.add(kc.default(), 1, C)
        self.assertEqual(pads, [[D], [F, C], [J], [K]])
        self.assertEqual(kc.add(pads, 2, C), [[D], [F], [J, C], [K]])
        self.assertEqual(kc.add(pads, 1, D), [[], [F, C, D], [J], [K]])
        full = [[D], [F, 65, 66, 67], [J], [K]]
        self.assertEqual(kc.add(full, 1, 88), full)

    def test_keys_are_read_as_pads(self):
        w = Box()
        self._show(w)
        QTest.keyClick(w, Qt.Key_F)
        self.assertEqual(w.got, [(F, False)])
        self.cfg[kc.CFG] = [[S, F], [C], [J], []]
        w.got.clear()
        for k in (Qt.Key_S, Qt.Key_F, Qt.Key_C, Qt.Key_J, Qt.Key_K, Qt.Key_D, Qt.Key_Left, Qt.Key_X):
            QTest.keyClick(w, k)
        # K と D は外したので届かない。矢印とほかのキーはそのまま。
        self.assertEqual([k for k, _r in w.got],
                         [D, D, F, J, int(Qt.Key_Left), int(Qt.Key_X)])

    def test_repeat_and_numpad_and_modifiers(self):
        w = Box()
        self._show(w)
        four = int(Qt.Key_4)
        self.cfg[kc.CFG] = [[D], [four | 0x20000000], [J], [K]]
        QTest.keyClick(w, Qt.Key_4)
        QTest.keyClick(w, Qt.Key_4, Qt.KeypadModifier)
        self.app.sendEvent(w, QKeyEvent(QEvent.KeyPress, Qt.Key_4, Qt.KeypadModifier, "4", True))
        QTest.keyClick(w, Qt.Key_D, Qt.ControlModifier)
        got = [g for g in w.got if g[0] != int(Qt.Key_Control)]
        self.assertEqual(got, [(four, False), (F, False), (F, True), (D, False)])

    def test_parent_gets_an_unused_key_once(self):
        top = Box()
        child = Box(top, take=False)
        self._show(top, child)
        self.cfg[kc.CFG] = [[D], [C], [F], [K]]
        QTest.keyClick(child, Qt.Key_C)
        QTest.keyClick(child, Qt.Key_F)
        self.assertEqual((child.got, top.got), ([(F, False), (J, False)],) * 2)

    def test_text_is_typed_as_is(self):
        top = QWidget()
        box = QLineEdit(top)
        self._show(top, box)
        self.cfg[kc.CFG] = [[S], [C], [J], [K]]
        QTest.keyClicks(box, "scdf")
        self.assertEqual(box.text(), "scdf")

    def _page(self):
        top = QWidget()
        self._show(top)
        page = KeyPage(self.cfg, top)
        page.changed.connect(lambda pads: self.cfg.__setitem__(kc.CFG, pads))
        page.sounds = []
        page.sound_requested.connect(page.sounds.append)
        page.open()
        return page

    def test_page_adds_moves_and_removes(self):
        page = self._page()
        tap = lambda *ks: [QTest.keyClick(page, k) for k in ks]  # noqa: E731
        tap(Qt.Key_K, Qt.Key_K, Qt.Key_K)
        self.assertEqual(page.at, (1, 1))           # 左ドンの「＋」
        tap(Qt.Key_F)
        self.assertTrue(page.waiting)
        tap(Qt.Key_Left, Qt.Key_F1)                 # 断るキー。待ったまま
        self.assertEqual((page.waiting, page.sounds[-2:]), (True, ["error"] * 2))
        tap(Qt.Key_D)                               # 左カッから移る
        self.assertEqual(self.cfg[kc.CFG], [[], [F, D], [J], [K]])
        self.assertEqual(page.at, (1, 2))
        tap(Qt.Key_D)                               # もう左ドンなので、次のキー待ち
        self.assertTrue(page.waiting)
        tap(Qt.Key_Escape)
        self.assertEqual((page.waiting, page.isVisible()), (False, True))
        tap(Qt.Key_Left, Qt.Key_Return)             # D の上で決めると消える
        self.assertEqual(self.cfg[kc.CFG], [[], [F], [J], [K]])
        tap(Qt.Key_Down)
        self.assertEqual(page.at, ("reset",))
        tap(Qt.Key_J)
        self.assertEqual(self.cfg[kc.CFG], kc.default())
        tap(Qt.Key_K, Qt.Key_F)
        self.assertFalse(page.isVisible())

    def test_holding_the_new_key_does_nothing(self):
        page = self._page()
        page.at = (3, 1)
        page.decide()
        QTest.keyClick(page, Qt.Key_F)
        at = page.at
        for _ in range(3):
            self.app.sendEvent(page, QKeyEvent(QEvent.KeyPress, Qt.Key_F, Qt.NoModifier, "f", True))
        self.assertEqual(page.at, at)

    def test_four_keys_leave_no_plus(self):
        self.cfg[kc.CFG] = [[D], [F, 65, 66, 67], [J], [K]]
        page = self._page()
        self.assertEqual([a for a in page.spots() if a[0] == 1], [(1, j) for j in range(4)])
        self.assertFalse(page.grab().isNull())

    def test_host_opens_it_from_settings(self):
        from neotja import settings
        from neotja.player.host import PlayerHost
        saved = []
        cfg = {"master_volume": 0.0}
        host = PlayerHost(cfg, lambda: saved.append(1))
        host._warm_timer.setInterval(10 ** 7)
        host.sounds.play = lambda _k: None
        host.resize(1280, 720)
        host.show()
        self.addCleanup(host.shutdown)
        self.addCleanup(host.close)
        host.toggle_settings()
        panel = host.home.settings
        self.assertIn(panel.btn_keys, panel.rows())
        panel.btn_keys.click()
        self.assertEqual((host.key_page.isVisible(), host.lbl_page.text()), (True, "キー設定"))
        host.toggle_settings()                      # 開いているあいだの F1 は何もしない
        self.assertTrue(host.key_page.isVisible())
        saved.clear()
        host.key_page.changed.emit([[S], [F], [J], [K]])
        self.assertEqual((cfg[kc.CFG], saved), ([[S], [F], [J], [K]], [1]))
        host.key_page.leave()
        self.assertFalse(host.key_page.isVisible())
        self.assertFalse(host.lbl_page.isVisible())
        self.assertIn(kc.CFG, settings._SETTINGS_KEYS)
        self.assertEqual(settings.default_settings()[kc.CFG], kc.default())


if __name__ == "__main__":
    unittest.main()
