"""合作の招待: 案内文からの読み取り、リンクのコピー、入口待ちと試し直し。"""

import unittest
from unittest import mock

from gui_support import real_qt_test

WEB = "neotja1:https://ab-cd.trycloudflare.com/0123456789ab"
LINK = WEB[len("neotja1:"):]
PAGE = "https://negi0128.github.io/NeoTJAEditor/room/#ab-cd/0123456789ab"


class InviteTextTest(unittest.TestCase):
    def test_found_in_a_message(self):
        from neotja.collab import invites_in
        for text in (PAGE, "来て→%s です" % PAGE, "%s %s" % (PAGE, WEB), WEB, LINK, LINK + "/", "合作しよう「%s」です。" % LINK,
                     "部屋→%sに来て" % WEB, "<%s>." % LINK, LINK.upper(),
                     "%s\n%s" % (WEB, LINK), "wss" + LINK[5:]):
            self.assertEqual(invites_in(text), [WEB], text)
        self.assertEqual(invites_in("家の中: neotja1:192.168.0.5:7391/0123456789ab です"),
                         ["neotja1:192.168.0.5:7391/0123456789ab"])

    def test_not_an_invite(self):
        from neotja.collab import invites_in
        for text in ("", None, "こんにちは", "192.168.0.5:7391", "https://example.com/a",
                     "https://ab.trycloudflare.com.example.com/", LINK + "ff",
                     "https://ab.trycloudflare.com/other", "neotja1:",
                     PAGE + "f", PAGE.split("#")[0], PAGE.replace("negi0128", "other")):
            self.assertEqual(invites_in(text), [], text)

    def test_two_rooms(self):
        from neotja.collab import invites_in
        self.assertEqual(len(invites_in(LINK + " " + LINK.replace("ab-cd", "ef"))), 2)

    def test_link(self):
        from neotja.collab import invite_link, parse_code
        self.assertEqual(invite_link(WEB), PAGE)
        self.assertEqual(parse_code(LINK)[0], parse_code(WEB)[0])
        for code in ("", "neotja1:192.168.0.5:7391"):
            self.assertEqual(invite_link(code), "")


class InviteScreenTest(unittest.TestCase):
    @real_qt_test
    def test_join_by_link(self):
        from PySide6.QtWidgets import QApplication
        from neotja.dialogs import collab_enter_dialog as m
        clip = mock.Mock()
        with mock.patch.object(QApplication, "clipboard", lambda: clip):
            d = m.CollabEnterDialog("join", "ねぎ")
            clip.text.return_value = "招待です " + LINK
            d.btn_link.click()
            self.assertEqual((d.result(), d.code()), (1, WEB))
            for text in ("なし", LINK + " " + LINK.replace("ab-cd", "ef")):
                d = m.CollabEnterDialog("join", "ねぎ")
                clip.text.return_value = text
                d.btn_link.click()
                self.assertEqual((d.result(), d.code()), (0, ""))
                self.assertTrue(d._warn.text())
            d = m.CollabEnterDialog("join", "")          # 名前がまだ
            clip.text.return_value = LINK
            d.btn_link.click()
            self.assertEqual((d.result(), d.code()), (0, PAGE))
            d.ed_name.setText("ねぎ")
            d._try_accept()
            self.assertEqual((d.result(), d.code()), (1, WEB))

    @real_qt_test
    def test_pasted_text(self):
        from neotja.dialogs.collab_enter_dialog import CollabEnterDialog
        for text, want in (("来て " + LINK, WEB), ("192.168.0.5", "192.168.0.5"),
                           ("wss://my.example.com", "wss://my.example.com")):
            d = CollabEnterDialog("join", "ねぎ")
            d.ed_code.setText(text)
            d._try_accept()
            self.assertEqual((d.result(), d.code()), (1, want))

    @real_qt_test
    def test_copy_link(self):
        from PySide6.QtWidgets import QApplication
        from neotja.waiting_room import WaitingRoom
        clip = mock.Mock()
        with mock.patch.object(QApplication, "clipboard", lambda: clip):
            page = WaitingRoom(True, 10)
            self.assertFalse(page.btn_copy.isEnabled())
            page.set_code("neotja1:192.168.0.5:7391")
            self.assertEqual(page.lbl_invite.text(), "招待コード")
            page.set_code(WEB, "準備中")
            self.assertEqual((page.lbl_invite.text(), page.lbl_code.text()), ("招待リンク", PAGE))
            page.btn_copy.click()
            clip.setText.assert_called_once_with(PAGE)


class NameWatchTest(unittest.TestCase):
    """本物の名前サーバーへは聞かない(偽の QDnsLookup)。"""

    def _watch(self):
        from neotja import tunnel
        made = []

        class Fake:
            def __init__(self, server):
                self.server, self.err, self.recs = server, None, []
                self.finished = mock.Mock()
                self.finished.connect.side_effect = lambda f: setattr(self, "cb", f)
                self.abort = self.deleteLater = self.lookup = mock.Mock()

            def error(self):
                return self.err

            def hostAddressRecords(self):
                return self.recs

            def answer(self, err, recs=()):
                self.err, self.recs = err, list(recs)
                self.cb()

        def lookup(_self, server):
            made.append(Fake(server))
            return made[-1]
        p = mock.patch.object(tunnel.NameWatch, "_lookup", lookup)
        p.start()
        self.addCleanup(p.stop)
        w = tunnel.NameWatch()
        self.addCleanup(w.stop)
        ready = []
        w.ready.connect(lambda: ready.append(1))
        w.start("ab.trycloudflare.com")
        return w, made, ready, tunnel.QDnsLookup

    @real_qt_test
    def test_asks_both_and_first_answer_wins(self):
        w, made, ready, Q = self._watch()
        self.assertEqual([m.server for m in made], ["8.8.8.8", "1.1.1.1"])
        made[0].answer(Q.NotFoundError)
        w._ask()                       # 黙っている 1.1.1.1 には重ねない
        self.assertEqual([m.server for m in made[2:]], ["8.8.8.8"])
        made[2].answer(Q.NoError, ["1.2.3.4"])
        made[1].answer(Q.NoError, ["1.2.3.4"])
        self.assertEqual(ready, [1])

    @real_qt_test
    def test_own_dns_only_when_both_are_blocked(self):
        w, made, ready, Q = self._watch()
        for _ in range(2):
            for m in made[-2:]:
                m.answer(Q.ServerFailureError)
            w._ask()
        self.assertEqual([m.server for m in made],
                         ["8.8.8.8", "1.1.1.1"] * 2 + [""])
        made[-1].answer(Q.NoError, ["1.2.3.4"])
        self.assertEqual(ready, [1])


class RoomLinkTest(unittest.TestCase):
    APP = "neotja-room://join/ab-cd/0123456789ab"

    def test_only_the_exact_shape(self):
        from neotja import room_link as r
        self.assertEqual(r.code_of(self.APP), WEB)
        self.assertEqual(r.code_of(self.APP + "/"), WEB)
        self.assertEqual(r.code_of("neotja-room://join/ab"), "neotja1:https://ab.trycloudflare.com")
        for bad in ("", None, "neotja-room://join/", self.APP + "f", self.APP + "\n",
                    "neotja-room://join/a.b", "neotja-room://other/ab", "https://a.trycloudflare.com",
                    self.APP + " --x"):
            self.assertEqual(r.code_of(bad), "", bad)
        self.assertEqual(r.link_in(["neotja.exe", "-x", self.APP]), self.APP)
        self.assertEqual(r.link_in([self.APP]), "")

    def test_source_run_never_registers(self):
        from neotja import room_link as r
        self.assertFalse(r.register())

    @real_qt_test
    def test_waits_until_it_can_be_shown(self):
        from neotja import room_link as r
        seen, busy = [], [True, True]

        def show(code):
            seen.append(code)
            return not (busy and busy.pop())
        rec = r.Receiver(show, name="NeoTJA-test-%d" % id(self))
        self.addCleanup(rec.close)
        self.assertFalse(rec.take("https://example.com"))
        self.assertTrue(rec.take(self.APP))
        for _ in range(5):
            rec._try()
        self.assertEqual(seen, [WEB] * 3)
        self.assertFalse(rec._timer.isActive())

    @real_qt_test
    def test_main_window_opens_the_join_screen(self):
        from neotja.main_window import MainWindow
        w = mock.Mock()
        w.isVisible.return_value = False
        self.assertFalse(MainWindow.collab_open_link(w, WEB))      # まだ出せない
        w.isVisible.return_value, w.isMinimized.return_value = True, False
        w._collab.is_on.return_value = True                       # もう部屋に居る
        self.assertTrue(MainWindow.collab_open_link(w, WEB))
        w._collab_tell.assert_called_once()
        w._collab_join_with.assert_not_called()
        w._collab = None
        self.assertTrue(MainWindow.collab_open_link(w, WEB))
        w._collab_join_with.assert_called_once_with(WEB)

    @real_qt_test
    def test_second_app_hands_over(self):
        """本当に別のプロセスから渡す。"""
        import os
        import subprocess
        import sys
        import time
        from PySide6.QtWidgets import QApplication
        from neotja import room_link as r
        name = "NeoTJA-test-%d-%d" % (os.getpid(), id(self))
        code = ("import sys;from PySide6.QtCore import QCoreApplication as A;a=A([]);"
                "from neotja import room_link as r;print(r.send(sys.argv[1],sys.argv[2]))")

        def run(link):
            p = subprocess.Popen([sys.executable, "-c", code, link, name],
                                 stdout=subprocess.PIPE, text=True)
            end = time.time() + 20
            while p.poll() is None and time.time() < end:
                QApplication.processEvents()
                time.sleep(0.005)
            return p.communicate(timeout=5)[0].strip()
        self.assertEqual(run(self.APP), "False")          # 誰も動いていない
        seen = []
        rec = r.Receiver(seen.append, name=name)
        self.addCleanup(rec.close)
        self.assertEqual(run(self.APP), "True")
        rec._try()
        self.assertEqual(seen, [WEB])
        run("bad link")
        self.assertEqual(rec._code, "")


class RetryTest(unittest.TestCase):
    @real_qt_test
    def test_first_retries_are_quick(self):
        from neotja import collab
        waits = []
        s = collab.CollabSession("g")
        with mock.patch.object(collab.QTimer, "singleShot", lambda ms, _f: waits.append(ms)):
            for url, left in (("wss://ab.trycloudflare.com", collab.JOIN_TRIES_TUNNEL),
                              ("ws://127.0.0.1:9", collab.JOIN_TRIES)):
                s._sock, s.role, s._join_url, s._join_left = mock.Mock(), "guest", url, left
                for _ in range(4):
                    s._on_join_error(s._sock)
        s._sock, s.role = None, None
        self.assertEqual(waits, [1000, 2000, 3000, 5000] + [5000] * 4)


if __name__ == "__main__":
    unittest.main()
