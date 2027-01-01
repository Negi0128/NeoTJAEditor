"""合作が途中で切れたとき・相手の回線が遅いとき・人の音符をすぐ出すとき。"""
import os
import random
import tempfile
import unittest
from unittest import mock

from gui_support import real_qt_test
from test_collab_free import _wait
from test_edit_fast import AN, _chart, _why


class AwayTest(unittest.TestCase):
    def _room(self, text="1000,\n", waiting=False):
        from neotja import collab
        self.text = {"h": text, "g": ""}
        h, g = collab.CollabSession("ホスト"), collab.CollabSession("ねぎ")
        self.addCleanup(g.stop)
        self.addCleanup(h.stop)
        h.read_text = lambda: self.text["h"]
        g.read_text = lambda: self.text["g"]
        g.fullTextReceived.connect(lambda t, _r: self.text.update(g=t))
        self.ended, self.away, self.chat = [], [], []
        g.ended.connect(self.ended.append)
        g.awayChanged.connect(self.away.append)
        g.chatReceived.connect(lambda w, t: self.chat.append(t))
        h.start_host(0, waiting=waiting)
        g.join("neotja1:127.0.0.1:%d" % h.port())
        self.assertTrue(_wait(lambda: h._peers and g._roster and (waiting or self.text["g"])))
        return h, g

    @staticmethod
    def _cut(h):
        for sock in list(h._peers):
            sock.abort()

    @real_qt_test
    def test_comes_back_to_the_same_room(self):
        from neotja import collab
        with mock.patch.object(collab, "AWAY_RETRY_SEC", 0.1):
            h, g = self._room()
            h.send_chat("やあ")
            self.assertTrue(_wait(lambda: self.chat == ["やあ"]))
            for n in range(2):                       # 何度切れても戻る
                self._cut(h)
                self.assertTrue(_wait(g.is_away))
                self.text["h"] = "2000,\n" * (n + 1)  # 切れている間に進んだ
                self.assertTrue(_wait(lambda: not g.is_away()))
                self.assertEqual(self.text["g"], self.text["h"])
            h.send_chat("おかえり")
            self.assertTrue(_wait(lambda: "おかえり" in self.chat))
            self.assertEqual((self.chat, self.ended), (["やあ", "おかえり"], []))
            self.assertEqual((self.away, g.name), ([True, False] * 2, "ねぎ"))

    @real_qt_test
    def test_comes_back_in_the_waiting_room(self):
        from neotja import collab
        with mock.patch.object(collab, "AWAY_RETRY_SEC", 0.1):
            h, g = self._room(waiting=True)
            self._cut(h)
            self.assertTrue(_wait(g.is_away))
            self.assertTrue(_wait(lambda: not g.is_away()))
            h.begin()
            self.assertTrue(_wait(lambda: self.text["g"] == self.text["h"]))

    @real_qt_test
    def test_closed_or_kicked_does_not_retry(self):
        h, g = self._room()
        h.kick("ねぎ")
        self.assertTrue(_wait(lambda: self.ended == ["kicked"], 3))
        h, g = self._room()
        h.stop()
        self.assertTrue(_wait(lambda: self.ended == ["lost"], 3))
        self.assertEqual(self.away, [])

    @real_qt_test
    def test_gives_up_when_the_host_is_gone(self):
        from neotja import collab
        with mock.patch.object(collab, "AWAY_RETRY_SEC", 0.1), \
                mock.patch.object(collab, "AWAY_SEC", 1.0):
            h, g = self._room()
            h._door.close()
            self._cut(h)
            self.assertTrue(_wait(lambda: self.ended == ["lost"], 12))
            self.assertFalse(g.is_on())


class SongTest(unittest.TestCase):
    @real_qt_test
    def test_slow_receiver_is_not_flooded(self):
        from neotja import collab
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.ogg")
            with open(path, "wb") as f:
                f.write(b"x" * (collab.SONG_CHUNK * 3 + 5))
            s = collab.CollabSession("h")
            s.role, s._song_path = "host", path
            sock = mock.Mock()
            sock.isValid.return_value = True
            sock.bytesToWrite.return_value = collab.SONG_CHUNK
            s._peers[sock] = "g"
            s._start_song_send(sock)
            s._start_song_send(sock)             # 2回押しても1本
            _wait(lambda: False, 0.2)
            sock.sendBinaryMessage.assert_not_called()
            sock.bytesToWrite.return_value = 0
            self.assertTrue(_wait(lambda: not s._send_jobs))
            sent = b"".join(c.args[0] for c in sock.sendBinaryMessage.call_args_list)
            self.assertEqual(len(sent), collab.SONG_CHUNK * 3 + 5)
            self.assertEqual(sock.sendTextMessage.call_count, 2)    # 始めと終わり
            s._peers.clear()


class RemoteNotesTest(unittest.TestCase):
    def test_same_as_full_rebuild(self):
        from neotja import edit_fast, note_edit
        from neotja.note_timing import timing_for
        rnd = random.Random(1230)
        fast = 0
        for _ in range(150):
            text = _chart(rnd, 8)
            pre = AN.build_preview_timeline(text, None, "Oni")
            path = pre["branch_path"]
            with note_edit.editing_branch(note_edit.BRANCH_AUTO, path):
                timing = timing_for(AN, text, "Oni", note_edit.BRANCH_AUTO, path)
                for _k in range(8):
                    rows = text.split("\n")
                    at = [i for i, r in enumerate(rows) if r.endswith(",") and r[0].isdigit()]
                    for i in rnd.sample(at, rnd.choice((1, 1, 2, 3))):
                        body = list(rows[i][:-1])
                        if rnd.random() < 0.2:                # 刻みを倍に
                            body = [c for b in body for c in (b, "0")]
                        body[rnd.randrange(len(body))] = rnd.choice("01234")
                        rows[i] = "".join(body) + ","
                    after = "\n".join(rows)
                    got = edit_fast.after_remote(pre, timing, text, after)
                    if got is None:
                        continue
                    fast += 1
                    want = AN.build_preview_timeline(after, None, "Oni")
                    self.assertTrue(edit_fast.same_preview(got, want), _why(got, want))
        self.assertGreater(fast, 100)

    def test_anything_else_is_left_to_the_analyser(self):
        from neotja import edit_fast, note_edit
        from neotja.note_timing import timing_for
        text = "BPM:120\nCOURSE:Oni\n#START\n1000,\n#SCROLL 1\n10\n20,\n7008,\n#END\n"
        pre = AN.build_preview_timeline(text, None, "Oni")
        timing = timing_for(AN, text, "Oni", note_edit.BRANCH_AUTO, pre["branch_path"])
        for a, b in (("#SCROLL 1", "#SCROLL 2"), ("10\n20,", "11\n20,"), ("7008,", "7000,"),
                     ("1000,", "1000,\n2000,"), ("1000,", "1000"), ("BPM:120", "BPM:121")):
            self.assertIsNone(edit_fast.after_remote(pre, timing, text, text.replace(a, b)), b)


if __name__ == "__main__":
    unittest.main()
