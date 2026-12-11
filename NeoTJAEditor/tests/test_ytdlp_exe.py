"""同梱の yt-dlp.exe を呼ぶ部分(通信しない所だけ。2026-12-12)。"""
import sys
import unittest

from neotja import ytdlp_exe


class YtdlpExeTest(unittest.TestCase):
    def test_audio_args(self):
        a = ytdlp_exe.build_args("y.exe", "https://youtu.be/x", "D", "ff.exe",
                                 deno="deno.exe", player_client="tv")
        self.assertEqual(a[0], "y.exe")
        self.assertEqual(a[-2:], ["--", "https://youtu.be/x"])
        self.assertIn("--no-update", a)
        self.assertEqual(a[a.index("--js-runtimes") + 1], "deno:deno.exe")
        self.assertEqual(a[a.index("--extractor-args") + 1], "youtube:player_client=tv")
        self.assertEqual(a[a.index("--audio-format") + 1], "vorbis")
        self.assertEqual(a[a.index("--ffmpeg-location") + 1], "ff.exe")

    def test_video_args_without_deno(self):
        a = ytdlp_exe.build_args("y.exe", "u", "D", None, want="video")
        self.assertNotIn("--js-runtimes", a)
        self.assertNotIn("--extractor-args", a)
        self.assertEqual(a[a.index("--merge-output-format") + 1], "mp4")
        self.assertNotIn("-x", a)

    def test_parse_progress(self):
        P = ytdlp_exe.PROGRESS_TAG
        self.assertEqual(ytdlp_exe.parse_progress(P + " 50 200 NA"), 25.0)
        self.assertEqual(ytdlp_exe.parse_progress(P + " 50 NA 100"), 50.0)
        self.assertEqual(ytdlp_exe.parse_progress(P + " 50 NA NA"), -1.0)
        self.assertIsNone(ytdlp_exe.parse_progress("[download] 5%"))

    def test_parse_done(self):
        d = ytdlp_exe.parse_done(ytdlp_exe.DONE_TAG + ' {"filepath": "a.ogg", "title": "\\u66f2"}')
        self.assertEqual(d, {"filepath": "a.ogg", "title": "曲"})
        self.assertIsNone(ytdlp_exe.parse_done("ERROR: x"))

    def test_run_reports_error_lines(self):
        # yt-dlp の代わりに、ERROR 行を出して終わる Python を動かす。
        code = "print('[youtube] x'); print('ERROR: [youtube] x: nope')"
        with self.assertRaises(RuntimeError) as cm:
            ytdlp_exe.run([sys.executable, "-c", code])
        self.assertIn("ERROR: [youtube] x: nope", str(cm.exception))

    def test_run_returns_done_and_progress(self):
        code = ("print('%s 1 4 NA'); print('%s finished'); "
                "print('%s {\"filepath\": \"a.ogg\"}')"
                % (ytdlp_exe.PROGRESS_TAG, ytdlp_exe.POSTPROC_TAG, ytdlp_exe.DONE_TAG))
        pcts, pp = [], []
        got = ytdlp_exe.run([sys.executable, "-c", code], pcts.append,
                            lambda: pp.append(1))
        self.assertEqual(got, {"filepath": "a.ogg"})
        self.assertEqual(pcts, [25.0])
        self.assertEqual(pp, [1])

    def test_run_cancel_kills(self):
        import time
        t = time.time()
        with self.assertRaises(InterruptedError):
            ytdlp_exe.run([sys.executable, "-c", "import time; time.sleep(30)"],
                          cancelled=lambda: True)
        self.assertLess(time.time() - t, 5)


if __name__ == "__main__":
    unittest.main()
