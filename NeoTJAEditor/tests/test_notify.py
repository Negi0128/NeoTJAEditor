"""録画が終わったときの知らせ: よそを見ているときだけ通知を出す。"""
import unittest

import gui_support  # noqa: F401
from gui_support import real_qt_test


class TellIfAwayTests(unittest.TestCase):
    @real_qt_test
    def test_only_when_away(self):
        from neotja import notify

        class Win:
            def __init__(self, active, small):
                self.a, self.s = active, small

            def isActiveWindow(self):
                return self.a

            def isMinimized(self):
                return self.s
        got = []
        old, old_alert = notify.show, notify.QApplication
        notify.show = lambda *a: got.append(a[1:]) or True
        notify.QApplication = type('A', (), {'alert': staticmethod(lambda _w: None)})
        try:
            self.assertFalse(notify.tell_if_away(Win(True, False), 't', 'x'))
            self.assertFalse(notify.tell_if_away(None, 't', 'x'))
            self.assertTrue(notify.tell_if_away(Win(False, False), 't', 'x'))
            self.assertTrue(notify.tell_if_away(Win(True, True), 't', 'x'))
        finally:
            notify.show, notify.QApplication = old, old_alert
        self.assertEqual(got, [('t', 'x')] * 2)


if __name__ == '__main__':
    unittest.main()
