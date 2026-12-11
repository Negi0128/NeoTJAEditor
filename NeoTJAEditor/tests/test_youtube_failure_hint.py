"""YouTube から落とせなかったときの案内を、失敗の中身で出し分ける(2026-12-12)。"""
import unittest

from neotja.ytdlp_worker import youtube_failure_hint


class YoutubeFailureHintTest(unittest.TestCase):
    def test_outdated_ytdlp_is_not_called_bot(self):
        h = youtube_failure_hint("ERROR: [youtube] lK-LmZZcJhc: Requested format is not "
                                 "available. Use --list-formats for a list of available formats")
        self.assertIn("yt-dlp", h)
        self.assertNotIn("BOT", h)

    def test_bot_check(self):
        h = youtube_failure_hint("ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot.")
        self.assertIn("BOT", h)
        self.assertIn("BOT", youtube_failure_hint("HTTP Error 429: Too Many Requests"))

    def test_unavailable_video(self):
        self.assertIn("非公開", youtube_failure_hint("ERROR: [youtube] x: Private video"))
        self.assertIn("非公開", youtube_failure_hint("ERROR: [youtube] x: Video unavailable"))

    def test_network(self):
        self.assertIn("通信", youtube_failure_hint(
            "ERROR: [youtube] x: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>"))

    def test_unknown_gets_no_guess(self):
        self.assertEqual(youtube_failure_hint("ERROR: something else"), "")


if __name__ == "__main__":
    unittest.main()
