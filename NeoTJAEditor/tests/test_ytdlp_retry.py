"""音源の取り込み: 通信の途切れだけ、少し待ってやり直す(2026-12-23)。"""
import unittest
from unittest import mock

from neotja import ytdlp_worker as yw

NET = "ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>"
OK = ("a.ogg", "t", "u", "")


class RetryTest(unittest.TestCase):
    def run_with(self, results, url="https://soundcloud.com/a/b", on_text=None):
        """results: 1回ごとの結果(例外の文字か OK)。最後のものを繰り返す。"""
        w = yw.YtDlpDownloadWorker(url, ".")
        calls, texts, got, bad = [], [], [], []

        def attempt(_y, _f, client):
            r = results[min(len(calls), len(results) - 1)]
            calls.append(client)
            if r is not OK:
                raise RuntimeError(r)
            return r
        w._attempt_download = attempt
        w.progress.connect(texts.append)
        if on_text:
            w.progress.connect(lambda _t: on_text(w))
        w.finished_ok.connect(lambda *a: got.append(a))
        w.failed.connect(bad.append)
        with mock.patch.object(yw, "RETRY_WAITS", (0.1, 0.1)):
            w.run()
        return calls, texts, got, bad

    def test_drop_is_retried(self):
        calls, texts, got, bad = self.run_with([NET, NET, OK])
        self.assertEqual((len(calls), got, bad), (3, [OK], []))
        self.assertIn("(2/2)", texts[-1])

    def test_gives_up_after_two(self):
        calls, _t, got, bad = self.run_with([NET])
        self.assertEqual((len(calls), got, len(bad)), (3, [], 1))

    def test_youtube_retries_are_shared_by_all_clients(self):
        calls, _t, _g, bad = self.run_with([NET], "https://youtu.be/aaaaaaaaaaa")
        self.assertEqual(calls, [None, None, None, "android", "tv", "ios"])
        self.assertIn("インターネット", bad[0])

    def test_refusal_is_not_retried(self):
        for m in ("ERROR: Private video", "HTTP Error 429: Too Many Requests",
                  "Unable to download webpage: HTTP Error 403: Forbidden",
                  "Requested format is not available", "HTTP Error 404: Not Found"):
            calls, _t, _g, bad = self.run_with([m])
            self.assertEqual((len(calls), len(bad)), (1, 1), m)
        self.assertIn("断られました", yw.youtube_failure_hint(
            "ERROR: unable to download video data: HTTP Error 403: Forbidden"))

    def test_transient_messages(self):
        for m in (NET, "The read operation timed out", "HTTP Error 503: Service Unavailable",
                  "[WinError 10054] existing connection was forcibly closed",
                  "[WinError 10061] refused", "Connection reset by peer", "IncompleteRead(10 bytes read)",
                  "Remote end closed connection without response"):
            self.assertTrue(yw.is_transient(m), m)
        for m in ("", None, "ffmpeg not found", "No space left on device"):
            self.assertFalse(yw.is_transient(m), m)

    def test_cancel_while_waiting(self):
        calls, _t, got, bad = self.run_with([NET], on_text=lambda w: w.cancel())
        self.assertEqual((len(calls), got, bad), (1, [], ["キャンセルされました。"]))


if __name__ == "__main__":
    unittest.main()
