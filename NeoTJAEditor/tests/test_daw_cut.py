"""DAW のカット: 選んだ範囲を削って詰める。譜面の前を削ったら OFFSET を直す(2026-12-04)。"""
import unittest
from pathlib import Path

from gui_support import editor_session, open_test_chart, real_qt_test


class DawCutTest(unittest.TestCase):
    @real_qt_test
    def test_cut_offset_and_undo(self):
        from PySide6.QtTest import QTest
        with editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            sr = d._daw_sr
            n0 = d._daw_pcm.shape[0]
            # 譜面の中(2〜3秒)を削る: OFFSET はそのまま。
            self.assertTrue(d.daw_cut(2.0, 3.0))
            self.assertEqual(d._daw_pcm.shape[0], n0 - sr)
            self.assertAlmostEqual(d.spin_offset.value(), 0.0)
            # 譜面が 1 秒目から始まるとき、頭の 0〜0.5 秒を削ると OFFSET が 0.5 進む。
            d.spin_offset.setValue(-1.0)
            self.assertTrue(d.daw_cut(0.0, 0.5))
            self.assertAlmostEqual(d.spin_offset.value(), -0.5)
            self.assertIn("OFFSET:-0.500", win.editor.toPlainText())
            # 元に戻すと音も OFFSET も戻る。
            d._daw_edit("undo")
            self.assertAlmostEqual(d.spin_offset.value(), -1.0)
            d._daw_edit("undo")
            self.assertEqual(d._daw_pcm.shape[0], n0)
            d._daw_edit("redo")
            self.assertEqual(d._daw_pcm.shape[0], n0 - sr)
            # 切り出し: 1〜3 秒だけ残す。譜面は 1 秒目からなので OFFSET が 0 へ。
            d._daw_edit("undo")
            d.spin_offset.setValue(-1.0)
            self.assertTrue(d.daw_keep(1.0, 3.0))
            self.assertEqual(d._daw_pcm.shape[0], 2 * sr)
            self.assertAlmostEqual(d.spin_offset.value(), 0.0)
            d._daw_edit("undo")
            self.assertAlmostEqual(d.spin_offset.value(), -1.0)
            # 無音: 長さはそのまま、範囲だけ 0。
            self.assertTrue(d.daw_silence(0.5, 1.5))
            self.assertEqual(d._daw_pcm.shape[0], n0)
            self.assertEqual(float(abs(d._daw_pcm[int(0.5 * sr):int(1.5 * sr)]).max()), 0.0)
            # 音量: -6 dB で半分ほど。窓は出さずに値を渡す。
            import numpy as np
            ref = d._daw_pcm.copy()
            d.daw_gain_ask_cb = lambda: -6.0206
            d._daw_edit("gain", 2.0, 3.0)
            seg = slice(int(2.0 * sr), int(3.0 * sr))
            self.assertTrue(np.allclose(d._daw_pcm[seg], ref[seg] * 0.5, atol=1e-5))
            # フェードイン: 頭が 0、終わりが元の大きさ。
            d._daw_edit("fade_in", 3.0, 4.0)
            i0, i1 = int(3.0 * sr), int(4.0 * sr)
            self.assertEqual(float(abs(d._daw_pcm[i0]).max()), 0.0)
            self.assertTrue(np.allclose(d._daw_pcm[i1 - 1], ref[i1 - 1], atol=1e-4))
            d._daw_edit("fade_out", 3.0, 4.0)
            self.assertEqual(float(abs(d._daw_pcm[i1 - 1]).max()), 0.0)


    @real_qt_test
    def test_save_writes_ogg_and_keeps_backup(self):
        import subprocess
        import tempfile
        from unittest import mock
        import imageio_ffmpeg
        from PySide6.QtTest import QTest
        from neotja import user_dirs
        user = tempfile.mkdtemp()
        with mock.patch.object(user_dirs, "base_override", user), \
                editor_session() as (win, root):
            win.config_data["master_volume"] = 0.0
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            wav = root / "test.wav"
            before = wav.read_bytes()
            self.assertFalse(d.daw_page.btn_save.isEnabled())
            d.daw_cut(1.0, 3.0)
            self.assertTrue(d.daw_page.btn_save.isEnabled())
            asked = []
            d.daw_confirm_cb = lambda t, m: asked.append(m) or True
            self.assertTrue(d.daw_save())
            self.assertEqual(len(asked), 1)
            ogg = root / "test.ogg"
            self.assertTrue(ogg.exists())
            self.assertEqual(wav.read_bytes(), before)        # 元の wav はそのまま
            self.assertIn("WAVE:test.ogg", win.editor.toPlainText())
            backs = list((Path(user) / "音源の控え").iterdir())
            self.assertEqual(len(backs), 1)
            self.assertTrue(backs[0].name.endswith("_test.wav"))
            # 書いた ogg の長さ = 20 秒 - 2 秒。
            out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-i", str(ogg)],
                                 capture_output=True).stderr.decode("utf-8", "replace")
            self.assertIn("Duration: 00:00:18", out)
            self.assertFalse(d.daw_page.btn_save.isEnabled())


if __name__ == "__main__":
    unittest.main()
