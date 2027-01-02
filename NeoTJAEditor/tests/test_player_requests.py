"""配信リクエスト: 板の操作、受け取り口、演奏とのつながり。"""
import datetime
import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
import pathlib
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import gui_support  # noqa: F401
from neotja import user_dirs
from neotja.player.host import PlayerHost
from neotja.player.request_panel import HIGH, LOW, RequestPanel

URL = "https://some-test-name.trycloudflare.com"


class FakeTunnel(QObject):
    ready, failed, waiting = Signal(str), Signal(str), Signal(str, float)

    def start(self, port):
        self.port = port
        return True

    def stop(self):
        self.stopped = True


def chart(title):
    return ("TITLE:%s\nBPM:120\nWAVE:song.ogg\nCOURSE:Oni\nLEVEL:10\n#START\n1111,\n#END\n"
            % title).encode("utf-8")


def zipped(title):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("a/%s.tja" % title, chart(title))
        z.writestr("a/song.ogg", b"OggS" + b"\0" * 60)
    return b.getvalue()


class RequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(user_dirs, "base_override", self.tmp.name)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = {"master_volume": 0.0}
        self.host = PlayerHost(self.cfg, lambda: None)
        self.host._warm_timer.setInterval(10 ** 7)
        self.host.resize(1280, 720)
        self.host.show()
        self.host.activateWindow()
        self.addCleanup(self.host.close)
        self.addCleanup(self.host.shutdown)
        self.req = self.host.requests
        self.req.tunnel_factory = FakeTunnel
        self.panel = self.req.panel
        self.opened = []
        self.host._opened_play = self.opened.append

    def add(self, *titles):
        import threading
        for i, t in enumerate(titles):
            f = os.path.join(self.tmp.name, "in.zip")
            with open(f, "wb") as h:
                h.write(zipped(t))
            self.req.store().receive(f, os.urandom(16).hex(), "送り主%d" % i, threading.Event(), "s")

    def open(self):
        self.host._on_home("requests")
        self.panel.step(1.0)            # 出終わる
        self.panel.step(0.05)
        self.assertTrue(self.panel.is_open())

    def keys(self, *ks):
        for k in ks:
            QTest.keyClick(self.panel, k)

    def titles(self):
        return [r["title"] for r in self.panel.rows]

    def test_opening_makes_no_folder_until_used(self):
        self.open()
        self.assertEqual((self.panel.at, self.panel.rows), ("start", []))
        self.panel.grab()
        self.assertEqual(os.listdir(self.tmp.name), [])
        self.host.toggle_requests()
        self.panel.step(1.0)
        self.assertFalse(self.panel.isVisible())

    def test_play_later_skip_and_restore(self):
        self.add("A", "B", "C")
        self.open()
        self.assertEqual((self.titles(), self.panel.at), (["A", "B", "C"], 0))
        self.assertEqual(self.panel.rows[0]["courses"], [("Oni", 10)])
        self.keys(Qt.Key_J, Qt.Key_K, Qt.Key_J)                 # A を最後に回す
        self.assertEqual(self.titles(), ["B", "C", "A"])
        self.keys(Qt.Key_F, Qt.Key_D, Qt.Key_F)                 # 戻る(左端から回る)
        self.assertEqual((self.titles(), self.panel.act), (["B", "C", "A"], None))
        self.keys(*[Qt.Key_D] * 5)                            # band → auto → start → close → history
        self.assertEqual(self.panel.at, "history")
        at = self.panel.order().index(2)
        self.panel.at = 2
        self.keys(Qt.Key_J, Qt.Key_K, Qt.Key_K, Qt.Key_J)       # A を見送る
        self.assertEqual((self.titles(), self.panel.at), (["B", "C"], 1))
        self.assertGreater(at, 0)
        self.panel.at = "history"
        self.keys(Qt.Key_J)
        self.assertEqual(self.titles(), ["A"])
        self.panel.grab()
        self.panel.at = 0
        self.keys(Qt.Key_J, Qt.Key_J)                           # 受付順に戻す
        self.assertEqual((self.titles(), self.panel.at), ([], "history"))
        self.panel.at = "history"
        self.keys(Qt.Key_J)
        self.assertEqual(self.titles(), ["A", "B", "C"])        # 番号のとおりの場所へ
        self.keys(Qt.Key_Escape)
        self.panel.step(1.0)
        self.assertFalse(self.panel.isVisible())

    def test_song_is_used_when_the_play_starts_and_the_next_follows(self):
        self.add("A", "B")
        self.open()
        self.keys(Qt.Key_J, Qt.Key_J)
        self.assertEqual(len(self.opened), 1)
        self.assertFalse(self.panel.isVisible())
        self.assertEqual(len(self.req.rows()), 2)               # 難易度選択だけでは減らない
        self.host._play_ctx = (self.opened[0], "Oni")
        self.host.play_entering.emit()
        self.assertEqual([r["title"] for r in self.req.rows()], ["B"])
        self.panel.set_state("off")
        self.host.toggle_requests(card=True)                    # 演奏済みは残り、次の曲を選ぶ
        self.assertEqual(([(r["title"], r["ran"]) for r in self.panel.rows], self.panel.at),
                         ([("A", 1), ("B", 0)], 1))
        self.panel.at = 0
        self.assertEqual([a[0] for a in self.panel.actions()], ["play", "undo", "save", ""])
        self.panel.step(1.0)
        self.panel.grab()
        self.keys(Qt.Key_J, Qt.Key_K, Qt.Key_J)                 # 未演奏に戻す
        self.assertEqual([r["title"] for r in self.req.rows()], ["A", "B"])
        self.host.play_entering.emit()
        self.panel.drop()
        self.assertFalse(self.req.advance("C:/other.tja"))      # 別の曲の成績では進まない
        self.host.play_entering.emit()                          # もう一度
        self.host._result_ctx = (self.opened[0], "Oni")
        self.host._on_results_library()
        self.assertEqual(len(self.opened), 2)
        self.assertEqual(self.host.body.currentWidget(), self.host.home)   # 選曲を挟まない
        self.host._play_ctx = (self.opened[1], "Oni")
        self.host.play_entering.emit()
        self.assertFalse(self.req.advance(self.opened[1]))      # もう無い

    def test_band_is_shown_only_while_a_request_is_played(self):
        self.add("A", "B", "C")
        seen = []
        core = mock.MagicMock()
        core.dock.game_screen.set_bottom_band = seen.append
        p = mock.patch.object(self.host, "_core", core)
        p.start()
        self.addCleanup(p.stop)
        rows = self.req.rows()
        self.assertEqual(self.req.genre(str(self.req.store().path(rows[0]))), "配信リクエスト")
        self.assertEqual(self.req.genre("C:/other.tja"), "")
        self.host._play_ctx = ("C:/other.tja", "Oni")
        self.host.play_entering.emit()
        self.assertEqual(seen, [])                              # ふつうの曲では出ない
        self.host._play_ctx = (str(self.req.store().path(rows[0])), "Oni")
        self.host.play_entering.emit()
        names = lambda: [c["title"] for c in seen[-1].cells]    # noqa: E731
        self.assertEqual(names(), ["A", "B", "C"])
        pm = QPixmap(1280, 720)
        q = QPainter(pm)
        seen[-1].paint(q, 1.0)
        q.end()
        self.add("D")
        self.req.arrived.emit()
        QTest.qWait(30)
        self.assertEqual(names(), ["A", "B", "C", "D"])         # 演奏中に届いた曲
        self.req.show_band(False)
        self.assertIsNone(seen[-1])
        self.cfg["player_request_band"] = False
        self.host.play_entering.emit()
        self.assertIsNone(seen[-1])

    def test_auto_next_can_be_off(self):
        self.add("A", "B")
        self.open()
        self.panel.at = "auto"
        self.keys(Qt.Key_F)
        self.assertIs(self.cfg["player_request_auto"], False)
        self.host._play_ctx = (str(self.req.store().path(self.req.rows()[0])), "Oni")
        self.host.play_entering.emit()
        self.assertFalse(self.req.advance(self.host._play_ctx[0]))

    def test_only_tja_and_ogg_and_malody_is_converted(self):
        from neotja.player.request_unpack import unpack
        from test_chart_pack import _mc
        ogg = b"OggS" + b"\0" * 60

        def run(name, files):
            src, dst = (pathlib.Path(self.tmp.name) / (name + e) for e in (".zip", ""))
            with zipfile.ZipFile(src, "w") as z:
                for n, data in files:
                    z.writestr(n, data)
            return dst, unpack(src, dst)
        tja = chart("曲")
        for i, (files, why) in enumerate((
                ([("a.tja", tja)], ".ogg"), ([("song.ogg", ogg)], ".tja"),
                ([("a.tja", tja), ("song.mp3", b"ID3" + b"\0" * 60)], ".ogg"),
                ([("a.mc", _mc("4K", 0)), ("1.ogg", ogg)], "太鼓"),
                ([("a.mc", _mc().replace("20", "9" * 30) if isinstance(_mc(), str)
                   else _mc().replace(b"20", b"9" * 30)), ("1.ogg", ogg)], "読み取れ"))):
            with self.assertRaises(ValueError) as e:
                run("bad%d" % i, files)
            self.assertIn(why, str(e.exception))
        dst, songs = run("mcz", [("0/1.mc", _mc("Hard Lv.13")), ("0/2.mc", _mc("Oni Lv.20")),
                                 ("0/3.mc", _mc("4K", 0)), ("0/1.ogg", ogg), ("0/bg.png", b"x")])
        self.assertEqual([s["title"] for s in songs], ["試験/の曲"])   # 難易度ちがいは1曲
        text = (dst / songs[0]["path"]).read_text("utf-8-sig")
        self.assertEqual([text.count(s) for s in ("COURSE:Hard", "COURSE:Oni", "#START", "WAVE:audio01.ogg")],
                         [1, 1, 2, 1])
        self.assertEqual(sorted(p.name for p in dst.iterdir()), ["audio01.ogg", "chart01.tja"])
        dst, songs = run("twice", [("1.mc", _mc("Oni Lv.20")), ("2.mc", _mc("Oni Lv.25")), ("1.ogg", ogg)])
        self.assertEqual([s["title"] for s in songs], ["試験/の曲", "試験/の曲 Oni Lv.25"])

    def test_save_keeps_a_copy_in_the_song_list(self):
        from neotja.player import song_lists
        self.add("残す曲", "残す曲")
        self.open()
        for want in ("残す曲", "残す曲_2"):
            self.req._on_row("save", self.panel.rows[0])
            f = pathlib.Path(self.panel.rows[0]["saved"])
            self.assertEqual((f.parent.name, sorted(os.listdir(f.parent))),
                             (want, ["残す曲.ogg", "残す曲.tja"]))
            info = f.read_text("cp932")
            self.assertTrue(info.startswith("WAVE:残す曲.ogg"))
            self.assertIn("TITLE:残す曲", info)
            self.panel.grab()
            self.req._on_row("save", self.panel.rows[0])            # 2度目は何もしない
            self.assertEqual(len(os.listdir(f.parent.parent)), 2 if "2" in want else 1)
            # 別の曲が同じ名前のときは _2
            self.add("残す曲")
            self.req._on_row("done", self.panel.rows[0])
        roots = [os.path.basename(e["path"]) for e in song_lists.folders(self.cfg)]
        self.assertEqual(roots.count("リクエストの譜面"), 1)
        self.req.store().clean()
        self.assertTrue(f.is_file())

    def test_receive_over_http(self):
        self.open()
        self.keys(Qt.Key_J)
        self.assertEqual((self.panel.state, self.panel.at), ("wait", "stop"))
        self.assertNotIn("copy", self.panel.order())            # まだ誰も開けない
        self.req.tunnel.ready.emit(URL)
        self.assertEqual(self.panel.state, "open")
        self.assertTrue(self.req.link.startswith(URL + "/r/"))
        base = "http://127.0.0.1:%d" % self.req.box.port
        page = base + self.req.box.route
        self.assertIn("ZIPを選ぶ", urllib.request.urlopen(page, timeout=5).read().decode())
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/", timeout=5)

        def send(data):
            return urllib.request.urlopen(urllib.request.Request(page + "submit", data, {
                "Content-Type": "application/zip", "X-Request-ID": os.urandom(16).hex(),
                "X-Display-Name": "negi",
                "X-Comment": urllib.parse.quote("  大好きな曲\nです‮ " + "あ" * 80)}), timeout=10)
        self.assertEqual(json.load(send(zipped("届いた曲"))), {"first": 1, "total": 1})
        QTest.qWait(50)
        self.assertEqual((self.titles(), self.panel.rows[0]["sender"]), (["届いた曲"], "negi"))
        said = self.panel.rows[0]["comment"]                    # 改行・向きを変える字は消す
        self.assertEqual((said[:9], len(said)), ("大好きな曲 です ", 60))
        with self.assertRaises(urllib.error.HTTPError):
            send(b"not a zip")
        self.panel.grab()
        self.panel.at = "stop"
        self.keys(Qt.Key_J)
        self.assertEqual((self.panel.state, self.req.link, self.req.box), ("off", "", None))
        with self.assertRaises(urllib.error.URLError):
            urllib.request.urlopen(page, timeout=2)
        self.assertEqual(self.titles(), ["届いた曲"])           # 届いた物は残る

    def accept(self):
        self.req.start()
        self.req.tunnel.ready.emit(URL)
        return "http://127.0.0.1:%d%s" % (self.req.box.port, self.req.box.route)

    def send(self, page, title):
        uid = os.urandom(16).hex()
        got = json.load(urllib.request.urlopen(urllib.request.Request(
            page + "submit", zipped(title), {"Content-Type": "application/zip",
                                             "X-Request-ID": uid}), timeout=10))
        QTest.qWait(50)
        return uid, got["first"]

    def queue(self, page, *uids):
        r = urllib.request.Request(page + "queue", headers={"X-Mine": ",".join(uids)})
        return json.load(urllib.request.urlopen(r, timeout=5))

    def cancel(self, page, uid, ticket):
        try:
            return urllib.request.urlopen(urllib.request.Request(
                page + "cancel", b"", {"X-Request-ID": uid, "X-Ticket": str(ticket)}),
                timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    def test_sender_can_cancel_only_what_is_still_waiting(self):
        page = self.accept()
        a, no_a = self.send(page, "A")
        b, no_b = self.send(page, "B")
        self.assertEqual([r["title"] for r in self.queue(page)["rows"]], ["A", "B"])
        self.assertNotIn(a, json.dumps(self.queue(page)))       # 番号(uid)は外へ出さない
        self.assertEqual(self.cancel(page, b, no_a), 403)       # 人の曲
        self.open()
        self.keys(Qt.Key_Space)                                 # A の難易度選択へ
        self.assertEqual(len(self.opened), 1)
        self.assertEqual([r["picked"] for r in self.queue(page)["rows"]], [True, False])
        self.assertEqual(self.cancel(page, a, no_a), 409)
        self.host.body.setCurrentWidget(self.host.library)      # 選ぶのをやめた
        stale = self.req.rows()[0]
        self.assertEqual(self.cancel(page, a, no_a), 200)
        self.assertEqual(self.cancel(page, a, no_a), 200)       # 2回押しても同じ
        self.assertEqual([r["title"] for r in self.req.rows()], ["B"])
        self.assertEqual(self.req.rows(history=True), [])
        self.req.play(stale)                                    # 板が古いまま選んだ
        self.assertEqual(len(self.opened), 1)
        self.assertEqual([r["title"] for r in self.queue(page)["rows"]], ["B"])

    def test_result_and_reply_reach_only_the_sender(self):
        page = self.accept()
        a, _ = self.send(page, "A")
        b, _ = self.send(page, "B")
        path = str(self.req.store().path(self.req.rows()[0]))
        self.host._play_ctx = (path, "Oni")
        self.host.play_entering.emit()
        v = {"score": 1000000, "good": 4, "ok": 0, "bad": 0, "rolls": 0, "max_combo": 4,
             "note_count": 4, "cleared": True}
        self.assertEqual(self.req.finished(path, "Oni", 10, v, True)["sender"], "匿名")
        self.assertIsNone(self.queue(page, a)["mine"][0]["result"])     # オートは送らない
        self.host.results.set_request(self.req.finished(path, "Oni", 10, v, False))
        self.host.results.reply_sent.emit("たのしかった")
        got = self.queue(page, a)["mine"][0]
        self.assertEqual((got["title"], got["reply"]), ("A", "たのしかった"))
        self.assertEqual((got["result"]["score"], got["result"]["crown"]), (1000000, "rainbow"))
        self.assertEqual((self.queue(page, b)["mine"], self.queue(page)["mine"]), ([], []))
        self.req.stop()
        self.assertIsNone(self.req.finished(path, "Oni", 10, v, False))     # もう届かない

    def test_writing_a_comment_on_the_results_screen(self):
        r, sent = self.host.results, []
        r.reply_sent.connect(sent.append)
        self.host.body.setCurrentWidget(r)
        QTest.qWaitForWindowActive(self.host)
        r.set_request(None)
        self.assertEqual((len(r._buttons()), r.btn_reply.isVisible()), (2, False))
        r.set_request({"sender": "a", "comment": "b", "reply": ""})
        r.btn_retry.setFocus()
        QTest.keyClick(r.btn_retry, Qt.Key_D)                   # 左端から回って、コメントへ
        self.assertTrue(r.btn_reply.hasFocus())
        QTest.keyClick(r.btn_reply, Qt.Key_F)
        self.assertTrue(r.edit.hasFocus())
        QTest.keyClicks(r.edit, "dfjk")                         # 太鼓のキーも字になる
        QTest.keyClick(r.edit, Qt.Key_Return)
        self.assertEqual((sent, r.edit.isVisible(), r.btn_reply.hasFocus()), (["dfjk"], False, True))
        r.btn_reply.click()
        r.edit.setText("x")
        QTest.keyClick(r.edit, Qt.Key_Escape)                   # やめたら前のまま
        self.assertEqual((sent, r.request["reply"]), (["dfjk"], "dfjk"))
        self.assertIs(self.host.body.currentWidget(), r)
        r.grab()

    def test_double_click_goes_to_the_song(self):
        self.add("A", "B")
        self.open()
        k, ox = self.panel._k()
        _i, y, _h = self.panel._row_spans()[1]
        at = QPoint(int(ox + 1300 * k), int((y + 30) * k))
        QTest.mouseClick(self.panel, Qt.LeftButton, Qt.NoModifier, at)
        QTest.mouseDClick(self.panel, Qt.LeftButton, Qt.NoModifier, at)
        self.assertEqual([os.path.basename(os.path.dirname(p)) for p in self.opened],
                         [self.req.rows()[1]["folder"]])

    def test_link_says_what_it_is(self):
        self.accept()
        today = datetime.date.today().strftime("%m/%d")
        self.cfg["nameplate_name"] = "Negi"
        self.assertEqual(self.req.link_text(),
                         "Negi %s 配信リクエストURL 【NeoTJAPlayer】\n%s" % (today, self.req.link))
        self.cfg["nameplate_name"] = "どんちゃん"
        self.assertTrue(self.req.link_text().startswith(today))

    def test_f2_and_the_badge_only_while_accepting(self):
        badge = self.req.badge
        self.host.toggle_requests()
        self.assertFalse(self.panel.isVisible())                # 受付前は F2 で出ない
        self.assertFalse(badge.isVisible())
        self.add("前の日の曲")
        self.open()
        self.panel.at = "start"
        self.keys(Qt.Key_J)
        self.assertTrue(badge.isVisible())
        self.assertEqual((badge.state, badge.count), ("wait", 1))
        self.req.tunnel.ready.emit(URL)
        self.assertEqual(badge.state, "open")
        self.host.toggle_requests()
        self.panel.step(1.0)
        rang = []
        self.host.sounds.play = rang.append
        self.add("いま来た曲")
        self.req.arrived.emit()
        QTest.qWait(30)
        self.assertEqual(rang, ["arrive"])
        self.assertEqual((badge.count, badge.note.title), (2, "いま来た曲"))
        self.assertTrue(badge.note.isVisible())
        for page in self.host.request_pages():
            self.host._set_page(page)
            self.assertTrue(badge.isVisible())
            badge.grab()
        badge.note.grab()
        self.assertEqual(self.host.results.title_room, 940)     # 成績の曲名とぶつからない
        self.host._set_page(self.host.intro)
        self.assertFalse(badge.isVisible() or badge.note.isVisible())
        self.req._rang = 0.0
        self.add("演奏中に来た曲")
        self.req.arrived.emit()
        QTest.qWait(30)
        self.assertEqual(rang, ["arrive"])                      # 演奏中は鳴らさない
        self.host._set_page(self.host.home)
        QTest.mouseClick(badge, Qt.LeftButton)
        self.assertTrue(self.panel.is_open())
        self.req.stop()
        self.assertFalse(badge.isVisible())

    def test_clean_history_asks_first_and_keeps_what_is_waiting(self):
        self.add("A", "B", "C")
        rows = self.req.rows()
        folders = [self.req.store().path(r).parent for r in rows]
        self.req.store().change(rows[0]["no"], "ran")
        self.req.store().change(rows[1]["no"], "done")
        self.host.current_song = str(self.req.store().path(rows[1]))   # いま鳴っている
        self.open()
        self.panel.at = "history"
        self.keys(Qt.Key_J)
        self.panel.at = "clean"
        self.keys(Qt.Key_J)
        self.assertEqual((self.panel.order(), self.panel.at), (["keep", "erase"], "keep"))
        self.assertEqual(self.panel._asking[0], 1)
        self.panel.grab()
        self.keys(Qt.Key_J)                                     # やめる
        self.assertTrue(folders[0].exists())
        self.panel.at = "clean"
        self.keys(Qt.Key_J, Qt.Key_K, Qt.Key_J)                 # 削除する
        self.assertEqual([f.exists() for f in folders], [False, True, True])
        self.assertEqual(self.titles(), ["B"])
        self.assertEqual([r["title"] for r in self.req.rows()], ["C"])
        self.assertEqual([n for n in os.listdir(self.req.store().root) if n.startswith(".")], [])

    def test_link_failure_is_told(self):
        self.open()
        self.keys(Qt.Key_J)
        self.req.tunnel.failed.emit("x")
        self.assertEqual(self.panel.state, "off")
        self.assertIn("リンクを作れませんでした", self.panel._note)

    def test_long_list_scrolls_and_mouse_works(self):
        rows = [{"no": i, "ticket": i, "title": "曲 %d" % i, "sender": "x", "courses": [],
                 "comment": "ひとこと" * (i % 2)}
                for i in range(1, 21)]
        w = RequestPanel(self.host)
        w.opening.connect(lambda: w.set_rows(rows, []))
        w.open_panel()
        w.step(1.0)
        for _ in range(12):
            QTest.keyClick(w, Qt.Key_K)
        for _ in range(40):
            w.step(0.05)
        span = {i: (y, h) for i, y, h in w._row_spans()}
        self.assertEqual((w.at, span[12][1]), (12, HIGH + 46))
        self.assertGreaterEqual(span[12][0], w._top())
        self.assertLessEqual(span[12][0] + HIGH + 46, 968)
        self.assertEqual(span[11][1], LOW)
        k, ox = w._k()
        y, h = span[11]
        from PySide6.QtCore import QPoint
        QTest.mouseClick(w, Qt.LeftButton, pos=QPoint(int(1400 * k + ox), int((y + 20) * k)))
        self.assertEqual((w.at, w.act), (11, 0))
        w.grab()
        QTest.mouseClick(w, Qt.LeftButton, pos=QPoint(20, 300))
        w.step(1.0)
        self.assertFalse(w.isVisible())


if __name__ == "__main__":
    unittest.main()
