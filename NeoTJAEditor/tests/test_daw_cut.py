"""DAW のカット: 選んだ範囲を削って詰める。譜面の前を削ったら OFFSET を直す(2026-12-04)。"""
import unittest
from pathlib import Path

from gui_support import editor_session, open_test_chart, real_qt_test


class DawCutTest(unittest.TestCase):
    @real_qt_test
    def test_cut_offset_and_undo(self):
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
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
            # カーソルはつなぎ目(2秒)の2拍手前 = BPM120 で 1 秒。
            wave = d.daw_page.wave
            for _ in range(30):
                QTest.qWait(20)
                if abs(wave.position_sec - wave._wave_lead - 1.0) < 0.02:
                    break
            self.assertAlmostEqual(wave.position_sec - wave._wave_lead, 1.0, delta=0.02)
            # 頭に近いつなぎ目は、音源の頭で止まる。
            self.assertAlmostEqual(d._daw_preroll(0.3), d._pcm_lead_sec)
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
            # ボタンは 削除・コピー・貼り付け だけ(利用者の指定 2026-12-04)。
            page = d.daw_page
            for gone in ("btn_keep", "btn_silence", "btn_gain", "btn_norm",
                         "btn_fade_in", "btn_fade_out", "btn_mute"):
                self.assertFalse(hasattr(page, gone), gone)
            self.assertEqual([page.btn_cut.text(), page.btn_copy.text(),
                              page.btn_paste.text()], ["削除", "コピー", "貼り付け"])
            self.assertFalse(page.btn_paste.isEnabled())       # まだ何も控えていない
            page.wave.set_selection_range((page.wave._wave_lead + 1.0,
                                           page.wave._wave_lead + 2.0))
            page.btn_copy.click()
            self.assertTrue(page.btn_paste.isEnabled())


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
                editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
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

    @real_qt_test
    def test_move_clip(self):
        """「移動」: 波形をドラッグして音源だけをずらす。OFFSET はそのまま。"""
        import numpy as np
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            sr, n0 = d._daw_sr, d._daw_pcm.shape[0]
            ref = d._daw_pcm.copy()
            page = d.daw_page
            wave = page.wave
            self.assertTrue(page.btn_move.isEnabled())
            page.chk_snap.setChecked(False)
            page.btn_move.click()
            self.assertTrue(wave._shift_mode)
            y = wave.height() / 3

            def send(t, x, buttons):
                ev = QMouseEvent(t, QPointF(x, y), QPointF(x, y), Qt.LeftButton,
                                 buttons, Qt.NoModifier)
                QApplication.sendEvent(wave, ev)
            x0 = wave._sec_to_x(wave.view_start + 1.0)
            x1 = wave._sec_to_x(wave.view_start + 1.5)
            send(QEvent.MouseButtonPress, x0, Qt.LeftButton)
            send(QEvent.MouseMove, x1, Qt.LeftButton)
            shift = wave._clip_shift
            self.assertAlmostEqual(shift, 0.5, delta=0.02)
            send(QEvent.MouseButtonRelease, x1, Qt.NoButton)
            k = int(round(shift * sr))
            self.assertEqual(d._daw_pcm.shape[0], n0 + k)
            self.assertEqual(float(abs(d._daw_pcm[:k]).max()), 0.0)
            self.assertTrue(np.array_equal(d._daw_pcm[k:], ref))
            self.assertAlmostEqual(d.spin_offset.value(), 0.0)
            self.assertEqual(wave._clip_shift, 0.0)
            # 左へ: 頭が削れる。
            d.daw_shift(-shift - 0.25)
            self.assertEqual(d._daw_pcm.shape[0], n0 - int(round(0.25 * sr)))
            d._daw_edit("undo")
            d._daw_edit("undo")
            self.assertEqual(d._daw_pcm.shape[0], n0)
            # 移動を切ると、範囲選択に戻る。
            page.btn_move.click()
            self.assertFalse(wave._shift_mode)
            self.assertTrue(wave._range_select)

    @real_qt_test
    def test_play_selection_only(self):
        """範囲を選んで ▶: 範囲の頭から鳴らし、終わりで止まる。"""
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            page = d.daw_page
            wave = page.wave
            lead = wave._wave_lead
            wave.set_selection_range((lead + 2.0, lead + 2.5))
            page.btn_play.click()
            QTest.qWait(150)
            self.assertTrue(d.audio.is_playing())
            self.assertGreaterEqual(wave.position_sec, lead + 2.0 - 0.05)
            for _ in range(60):
                if not d.audio.is_playing():
                    break
                QTest.qWait(30)
            self.assertFalse(d.audio.is_playing())
            # 鳴らし終えたら範囲の頭へ戻る(聞き直しが Space 1回で済む)。
            QTest.qWait(150)
            self.assertAlmostEqual(wave.position_sec, lead + 2.0, delta=0.05)

    @real_qt_test
    def test_loop_selection(self):
        """L: 範囲をくり返し鳴らす。Space で止めると範囲の頭へ戻る。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            wave = d.daw_page.wave
            lead = wave._wave_lead
            wave.set_selection_range((lead + 2.0, lead + 2.5))
            wave.setFocus()
            QTest.keyClick(wave, Qt.Key_L)
            # 範囲(0.5 秒)の3周ぶん待っても鳴り続け、範囲の中にいる。
            seen_wrap, last = False, None
            for _ in range(50):
                QTest.qWait(30)
                p = wave.position_sec
                if last is not None and p < last - 0.2:
                    seen_wrap = True
                last = p
            self.assertTrue(d.audio.is_playing())
            self.assertTrue(seen_wrap)
            self.assertGreaterEqual(wave.position_sec, lead + 2.0 - 0.05)
            self.assertLess(wave.position_sec, lead + 2.5 + 0.15)
            QTest.keyClick(wave, Qt.Key_Space)
            QTest.qWait(150)
            self.assertFalse(d.audio.is_playing())
            self.assertAlmostEqual(wave.position_sec, lead + 2.0, delta=0.05)
            # 次の Space はふつうの範囲再生(終わりで止まる)。
            QTest.keyClick(wave, Qt.Key_Space)
            for _ in range(60):
                QTest.qWait(30)
                if not d.audio.is_playing():
                    break
            self.assertFalse(d.audio.is_playing())

    @real_qt_test
    def test_space_stop_returns_to_start(self):
        """Space で止めると、再生を始めた位置へ戻る(Audacity・REAPER と同じ)。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            wave = d.daw_page.wave
            lead = wave._wave_lead
            d._seek_padded(lead + 1.0)
            QTest.qWait(150)
            wave.setFocus()
            QTest.keyClick(wave, Qt.Key_Space)
            QTest.qWait(700)
            self.assertTrue(d.audio.is_playing())
            self.assertGreater(wave.position_sec, lead + 1.3)
            QTest.keyClick(wave, Qt.Key_Space)
            QTest.qWait(200)
            self.assertFalse(d.audio.is_playing())
            self.assertAlmostEqual(wave.position_sec, lead + 1.0, delta=0.05)
            # 再生中に → で送ったら、そこが戻り先になる。
            QTest.keyClick(wave, Qt.Key_Space)
            QTest.qWait(300)
            QTest.keyClick(wave, Qt.Key_Right)
            target = d.daw_page._play_from
            QTest.qWait(300)
            QTest.keyClick(wave, Qt.Key_Space)
            QTest.qWait(200)
            self.assertAlmostEqual(wave.position_sec, target, delta=0.05)
            # ■ で止めたあとは戻り先を持たない(次の Space はその場から)。
            QTest.keyClick(wave, Qt.Key_Space)
            QTest.qWait(300)
            d._on_stop()
            QTest.qWait(700)
            d.daw_page._refresh()
            self.assertIsNone(d.daw_page._play_from)

    @real_qt_test
    def test_arrow_keys_step_by_quarter(self):
        """← / → でカーソルが 1/4 ずつ動く。1/4 で割り切れない小節(7/8)は、
        余りのぶん次の小節線に止まる。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            # BPM120: 1/4 = 0.5 秒。2小節目が 7/8(1.75 秒)。
            open_test_chart(win, root, body="1111,\n#MEASURE 7/8\n1111111,\n#MEASURE 4/4\n1111,\n")
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            page = d.daw_page
            wave = page.wave
            lead = wave._wave_lead
            pos = lambda: wave.position_sec - lead
            def press(key):
                QTest.keyClick(wave, key)
                for _ in range(30):
                    QTest.qWait(20)
                    if abs(wave.position_sec - want - lead) < 0.02:
                        break
            wave.setFocus()
            d._seek_padded(lead + 0.0)
            QTest.qWait(100)
            got = []
            for want in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 3.75, 4.25):
                press(Qt.Key_Right)
                got.append(round(pos(), 2))
            self.assertEqual(got, [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 3.75, 4.25])
            want = 3.75
            press(Qt.Key_Left)
            self.assertAlmostEqual(pos(), 3.75, delta=0.02)
            want = 3.5
            press(Qt.Key_Left)
            self.assertAlmostEqual(pos(), 3.5, delta=0.02)

    @real_qt_test
    def test_shift_extends_selection(self):
        """Shift+← / → は範囲の動く側の端を 1/4 ずつ送る。Shift+クリックは
        今の範囲を押した所まで広げる(起点は変えない)。"""
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            wave = d.daw_page.wave
            lead = wave._wave_lead
            rel = lambda: tuple(round(v - lead, 2) for v in wave.selection_range())
            wave.setFocus()
            d._seek_padded(lead + 1.0)
            for _ in range(30):
                QTest.qWait(20)
                if abs(wave.position_sec - lead - 1.0) < 0.01:
                    break
            QTest.keyClick(wave, Qt.Key_Right, Qt.ShiftModifier)
            QTest.keyClick(wave, Qt.Key_Right, Qt.ShiftModifier)
            self.assertEqual(rel(), (1.0, 2.0))
            QTest.keyClick(wave, Qt.Key_Left, Qt.ShiftModifier)
            self.assertEqual(rel(), (1.0, 1.5))
            # 起点の左へ越えると、反対側へ伸びる。
            for _ in range(3):
                QTest.keyClick(wave, Qt.Key_Left, Qt.ShiftModifier)
            self.assertEqual(rel(), (0.0, 1.0))
            # Shift+クリック: 起点(1.0)はそのまま、押した所(3.0)まで。
            x = wave._sec_to_x(lead + 3.0)
            QTest.mouseClick(wave, Qt.LeftButton, Qt.ShiftModifier,
                             QPoint(x, wave.height() // 3))
            self.assertEqual(rel(), (1.0, 3.0))
            # 続けて Shift+→ は右端(3.0)を動かす。
            QTest.keyClick(wave, Qt.Key_Right, Qt.ShiftModifier)
            self.assertEqual(rel(), (1.0, 3.5))
            # Shift なしのクリックは今まで通り範囲を消す。
            QTest.mouseClick(wave, Qt.LeftButton, Qt.NoModifier,
                             QPoint(x, wave.height() // 3))
            self.assertIsNone(wave.selection_range())

    @real_qt_test
    def test_drag_range_edge(self):
        """範囲の端を押してドラッグすると、その端だけ動く(グリッドに吸い付く)。"""
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            wave = d.daw_page.wave
            lead = wave._wave_lead
            y = wave.height() // 3
            xs = lambda t: wave._sec_to_x(lead + t)
            rel = lambda: tuple(round(v - lead, 2) for v in wave.selection_range())
            wave.set_selection_range((lead + 1.0, lead + 2.0))

            def drag(t0, t1):
                QTest.mousePress(wave, Qt.LeftButton, Qt.NoModifier, QPoint(xs(t0), y))
                QTest.mouseMove(wave, QPoint(xs(t1) + 1, y))
                QTest.mouseRelease(wave, Qt.LeftButton, Qt.NoModifier, QPoint(xs(t1) + 1, y))

            drag(2.0, 3.0)
            self.assertEqual(rel(), (1.0, 3.0))
            drag(1.0, 0.5)
            self.assertEqual(rel(), (0.5, 3.0))
            # 右端を左端の向こうまで引くと、向きが入れ替わる。
            drag(3.0, 0.0)
            self.assertEqual(rel(), (0.0, 0.5))
            # 端の上ではカーソルが左右矢印になる。
            from PySide6.QtCore import QEvent, QPointF
            from PySide6.QtGui import QMouseEvent

            def hover(t):
                pt = QPointF(xs(t), y)
                wave.mouseMoveEvent(QMouseEvent(
                    QEvent.MouseMove, pt, wave.mapToGlobal(pt), Qt.NoButton,
                    Qt.NoButton, Qt.NoModifier))
            hover(0.5)
            self.assertEqual(wave.cursor().shape(), Qt.SizeHorCursor)
            hover(2.0)
            self.assertEqual(wave.cursor().shape(), Qt.ArrowCursor)

    @real_qt_test
    def test_home_end_and_context_menu(self):
        """Home / End で頭と終わりへ。Shift 付きは範囲をそこまで広げる。
        右クリックは 削除・コピー・貼り付け。範囲の外なら先にカーソルを送る。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            page = d.daw_page
            wave = page.wave
            lead = wave._wave_lead
            dur = wave.mips.duration
            wave.setFocus()

            def wait_pos(want):
                for _ in range(30):
                    QTest.qWait(20)
                    if abs(wave.position_sec - want) < 0.02:
                        break
                return wave.position_sec

            QTest.keyClick(wave, Qt.Key_End)
            self.assertAlmostEqual(wait_pos(lead + dur), lead + dur, delta=0.02)
            QTest.keyClick(wave, Qt.Key_Home)
            self.assertAlmostEqual(wait_pos(lead), lead, delta=0.02)
            d._seek_padded(lead + 1.0)
            wait_pos(lead + 1.0)
            QTest.keyClick(wave, Qt.Key_End, Qt.ShiftModifier)
            rng = wave.selection_range()
            self.assertAlmostEqual(rng[0], lead + 1.0, delta=0.02)
            self.assertAlmostEqual(rng[1], lead + dur, places=6)
            QTest.keyClick(wave, Qt.Key_Home, Qt.ShiftModifier)
            rng = wave.selection_range()
            self.assertAlmostEqual(rng[0], lead, places=6)
            self.assertAlmostEqual(rng[1], lead + 1.0, delta=0.02)

            # 範囲の中で右クリック: 範囲は残り、削除・コピーが使える。
            wave.set_selection_range((lead + 1.0, lead + 2.0))
            menu = page.build_context_menu(wave._sec_to_x(lead + 1.5))
            acts = {a.text(): a for a in menu.actions()}
            self.assertEqual(list(acts), ["削除", "コピー", "貼り付け"])
            self.assertTrue(acts["削除"].isEnabled())
            self.assertFalse(acts["貼り付け"].isEnabled())
            acts["コピー"].trigger()
            menu.deleteLater()
            self.assertIsNotNone(wave.selection_range())
            # 範囲の外で右クリック: 範囲が消え、カーソルがそこへ。貼り付けが使える。
            menu = page.build_context_menu(wave._sec_to_x(lead + 3.0))
            acts = {a.text(): a for a in menu.actions()}
            self.assertIsNone(wave.selection_range())
            self.assertAlmostEqual(wait_pos(lead + 3.0), lead + 3.0, delta=0.05)
            self.assertFalse(acts["削除"].isEnabled())
            self.assertTrue(acts["貼り付け"].isEnabled())
            n0 = d._daw_pcm.shape[0]
            acts["貼り付け"].trigger()
            QTest.qWait(50)
            menu.deleteLater()
            self.assertEqual(d._daw_pcm.shape[0], n0 + round(1.0 * d._daw_sr))

    @real_qt_test
    def test_alt_drag_moves_clip(self):
        """「移動」を押さなくても Alt+ドラッグで音源をずらせる。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            sr, n0 = d._daw_sr, d._daw_pcm.shape[0]
            page = d.daw_page
            wave = page.wave
            self.assertFalse(page.btn_move.isChecked())
            page.chk_snap.setChecked(False)
            y = wave.height() / 3

            def send(t, x, buttons, mods):
                ev = QMouseEvent(t, QPointF(x, y), QPointF(x, y), Qt.LeftButton,
                                 buttons, mods)
                QApplication.sendEvent(wave, ev)
            x0 = wave._sec_to_x(wave.view_start + 1.0)
            x1 = wave._sec_to_x(wave.view_start + 1.5)
            send(QEvent.MouseButtonPress, x0, Qt.LeftButton, Qt.AltModifier)
            send(QEvent.MouseMove, x1, Qt.LeftButton, Qt.AltModifier)
            self.assertIsNone(wave.selection_range())
            shift = wave._clip_shift
            self.assertAlmostEqual(shift, 0.5, delta=0.02)
            send(QEvent.MouseButtonRelease, x1, Qt.NoButton, Qt.AltModifier)
            self.assertEqual(d._daw_pcm.shape[0], n0 + int(round(shift * sr)))
            self.assertFalse(page.btn_move.isChecked())
            self.assertTrue(wave._range_select)
            # Alt なしは今まで通り範囲選択。
            send(QEvent.MouseButtonPress, x0, Qt.LeftButton, Qt.NoModifier)
            send(QEvent.MouseMove, x1, Qt.LeftButton, Qt.NoModifier)
            send(QEvent.MouseButtonRelease, x1, Qt.NoButton, Qt.NoModifier)
            self.assertIsNotNone(wave.selection_range())
            self.assertEqual(d._daw_pcm.shape[0], n0 + int(round(shift * sr)))

    @real_qt_test
    def test_ctrl_drag_ignores_snap(self):
        """ドラッグ中に Ctrl を押している間はグリッドに吸い付かない。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            page = d.daw_page
            wave = page.wave
            lead = wave._wave_lead
            page._zoom_all()
            QTest.qWait(50)
            self.assertTrue(page.chk_snap.isChecked())
            y = wave.height() / 3
            xs = lambda t: wave._sec_to_x(lead + t)

            def drag(t0, t1, mods):
                for typ, t, btn in ((QEvent.MouseButtonPress, t0, Qt.LeftButton),
                                    (QEvent.MouseMove, t1, Qt.LeftButton),
                                    (QEvent.MouseButtonRelease, t1, Qt.NoButton)):
                    pt = QPointF(xs(t), y)
                    QApplication.sendEvent(wave, QMouseEvent(
                        typ, pt, pt, Qt.LeftButton, btn, mods))
                return tuple(v - lead for v in wave.selection_range())

            a, b = drag(1.1, 2.4, Qt.NoModifier)
            self.assertAlmostEqual(a, 1.0, places=6)
            self.assertAlmostEqual(b, 2.5, places=6)
            # 長さはドラッグしている間だけ出る。
            self.assertEqual(wave.range_drag_text(), "")
            pt = QPointF(xs(3.0), y)
            QApplication.sendEvent(wave, QMouseEvent(
                QEvent.MouseButtonPress, pt, pt, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
            pt = QPointF(xs(4.0), y)
            QApplication.sendEvent(wave, QMouseEvent(
                QEvent.MouseMove, pt, pt, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
            self.assertEqual(wave.range_drag_text(), "1.000 秒")
            QApplication.sendEvent(wave, QMouseEvent(
                QEvent.MouseButtonRelease, pt, pt, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
            self.assertEqual(wave.range_drag_text(), "")
            wave.set_selection_range(None)
            a, b = drag(1.1, 2.4, Qt.ControlModifier)
            self.assertAlmostEqual(a, 1.1, delta=0.05)
            self.assertAlmostEqual(b, 2.4, delta=0.05)
            self.assertGreater(abs(b - 2.5), 0.02)

    @real_qt_test
    def test_undo_restores_selection_and_cursor(self):
        """元に戻すと、音といっしょに選んでいた範囲とカーソルも戻る。"""
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            page = d.daw_page
            wave = page.wave
            lead = wave._wave_lead

            def wait_pos(want):
                for _ in range(30):
                    QTest.qWait(20)
                    if abs(wave.position_sec - want) < 0.02:
                        break
                return wave.position_sec

            d._seek_padded(lead + 5.0)
            wait_pos(lead + 5.0)
            wave.set_selection_range((lead + 2.0, lead + 3.0))
            page._on_range_tool("cut")
            self.assertIsNone(wave.selection_range())
            self.assertAlmostEqual(wait_pos(lead + 1.0), lead + 1.0, delta=0.02)
            d._daw_edit("undo")
            rng = wave.selection_range()
            self.assertAlmostEqual(rng[0], lead + 2.0, places=6)
            self.assertAlmostEqual(rng[1], lead + 3.0, places=6)
            self.assertAlmostEqual(wait_pos(lead + 5.0), lead + 5.0, delta=0.02)
            # やり直すと、削ったあとの状態(範囲なし・つなぎ目の手前)へ。
            d._daw_edit("redo")
            self.assertIsNone(wave.selection_range())
            self.assertAlmostEqual(wait_pos(lead + 1.0), lead + 1.0, delta=0.02)

    @real_qt_test
    def test_keys(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            sr, n0 = d._daw_sr, d._daw_pcm.shape[0]
            wave = d.daw_page.wave
            lead = wave._wave_lead
            wave.setFocus()
            QTest.qWait(50)
            # Ctrl+A で全部、Esc で消す。
            QTest.keyClick(wave, Qt.Key_A, Qt.ControlModifier)
            self.assertAlmostEqual(wave.selection_range()[1] - lead, n0 / sr, places=3)
            QTest.keyClick(wave, Qt.Key_Escape)
            self.assertIsNone(wave.selection_range())
            # Delete でカット、Ctrl+Z で戻す、Ctrl+Y でやり直す。
            wave.set_selection_range((lead + 1.0, lead + 2.0))
            QTest.keyClick(wave, Qt.Key_Delete)
            self.assertEqual(d._daw_pcm.shape[0], n0 - sr)
            QTest.keyClick(wave, Qt.Key_Z, Qt.ControlModifier)
            self.assertEqual(d._daw_pcm.shape[0], n0)
            QTest.keyClick(wave, Qt.Key_Y, Qt.ControlModifier)
            self.assertEqual(d._daw_pcm.shape[0], n0 - sr)
            QTest.keyClick(wave, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
            # 譜面のテキストは Ctrl+Z で戻っていない(DAW が受けた)。
            self.assertIn("1111,", win.editor.toPlainText())
            # Ctrl+C → 再生位置なしで範囲を選んで Ctrl+V(置き換え)。
            import numpy as np
            mark = np.random.default_rng(2).uniform(-0.3, 0.3, d._daw_pcm.shape)
            d._daw_apply(mark.astype(np.float32))
            n1 = d._daw_pcm.shape[0]
            wave.set_selection_range((lead + 1.0, lead + 1.5))
            QTest.keyClick(wave, Qt.Key_C, Qt.ControlModifier)
            clip = d._daw_pcm[int(1.0 * sr):int(1.5 * sr)].copy()
            wave.set_selection_range((lead + 4.0, lead + 5.0))
            QTest.keyClick(wave, Qt.Key_V, Qt.ControlModifier)
            self.assertEqual(d._daw_pcm.shape[0], n1 - sr + clip.shape[0])
            i = int(4.0 * sr)
            # 継ぎ目の 10ms は重ねてつなぐので、そこを除けば控えた音のまま。
            w = int(0.011 * sr)
            self.assertTrue(np.array_equal(d._daw_pcm[i + w:i + clip.shape[0] - w],
                                           clip[w:-w]))
            self.assertAlmostEqual(wave.selection_range()[0], lead + 4.0, places=3)
            # Ctrl+X: 控えて削る。譜面より前で貼ると OFFSET が伸びたぶん減る。
            d._daw_edit("undo")
            wave.set_selection_range((lead + 2.0, lead + 2.5))
            QTest.keyClick(wave, Qt.Key_X, Qt.ControlModifier)
            self.assertEqual(d._daw_pcm.shape[0], n1 - clip.shape[0])
            d.spin_offset.setValue(-1.0)
            d.daw_paste(0.5, 0.5)
            self.assertAlmostEqual(d.spin_offset.value(), -1.5, places=3)
            # 音量つまみはダブルクリックで 0 dB。
            page = d.daw_page
            page.sld_gain.setValue(-50)
            QTest.mouseDClick(page.sld_gain, Qt.LeftButton)
            self.assertEqual(page.sld_gain.value(), 0)
            # Ctrl+S: 確かめる窓(差し替え)が1回出る。
            asked = []
            d.daw_confirm_cb = lambda t, m: asked.append(m) or False
            QTest.keyClick(wave, Qt.Key_S, Qt.ControlModifier)
            self.assertEqual(len(asked), 1)

    @real_qt_test
    def test_unsaved_check_before_close(self):
        """DAW の編集が残っていたら、閉じる前に聞く。"""
        import tempfile
        from unittest import mock
        from PySide6.QtTest import QTest
        from neotja import user_dirs
        user = tempfile.mkdtemp()
        with mock.patch.object(user_dirs, "base_override", user), \
                editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            win._mark_saved() if hasattr(win, "_mark_saved") else None
            win.editor.modified_lines.clear()
            self.assertTrue(win._unsaved_check())          # 何もしていない
            d.daw_cut(1.0, 2.0)
            asked = []
            d.daw_unsaved_ask_cb = lambda: asked.append(1) or "cancel"
            self.assertFalse(win._unsaved_check())
            self.assertTrue(d.daw_dirty())
            d.daw_unsaved_ask_cb = lambda: asked.append(1) or "discard"
            self.assertTrue(win._unsaved_check())
            self.assertFalse(d.daw_dirty())
            self.assertFalse(d.daw_page.btn_save.isEnabled())
            d.daw_cut(1.0, 2.0)
            d.daw_unsaved_ask_cb = lambda: asked.append(1) or "save"
            d.daw_confirm_cb = lambda t, m: self.fail("保存の確認は2回目を出さない")
            win.editor.modified_lines.clear()
            with mock.patch("neotja.main_window.QMessageBox.question",
                            return_value=__import__("PySide6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.No):
                self.assertTrue(win._unsaved_check())
            self.assertTrue((root / "test.ogg").exists())
            self.assertFalse(d.daw_dirty())
            self.assertEqual(len(asked), 3)

    @real_qt_test
    def test_track_gain(self):
        import tempfile
        from unittest import mock
        import numpy as np
        from PySide6.QtTest import QTest
        from neotja import user_dirs
        user = tempfile.mkdtemp()
        with mock.patch.object(user_dirs, "base_override", user), \
                editor_session(dispose=True) as (win, root):
            win.config_data["master_volume"] = 0.0
            win.config_data["daw_unlocked"] = True
            win.show()
            open_test_chart(win, root, body="1111,\n" * 4)
            d = win.preview_dock
            d.set_bottom_mode(d.MODE_WAVE)
            for _ in range(100):
                if d._daw_pcm is not None:
                    break
                QTest.qWait(30)
            vols = []
            real = d.audio.set_volume
            d.audio.set_volume = lambda v: (vols.append(v), real(v))
            base = d.volume_slider.value() / 100.0
            page = d.daw_page
            # 音量 -6 dB: 聞く音量が半分、見出しに出る、保存できるようになる。
            page.sld_gain.setValue(-60)
            self.assertAlmostEqual(vols[-1], base * 10 ** (-6 / 20), places=5)
            self.assertEqual(page.lab_gain.text(), "-6.0 dB")
            self.assertTrue(page.btn_save.isEnabled())
            # 上げることはできない(下げるだけ)。
            self.assertEqual(page.sld_gain.maximum(), 0)
            # 曲の音量つまみを動かしても掛かったまま。
            d.volume_slider.setValue(50)
            self.assertAlmostEqual(vols[-1], 0.5 * 10 ** (-6 / 20), places=5)
            # 保存すると音に焼いて、見出しは 0 dB へ戻る。
            ref = d._daw_pcm.copy()
            d.daw_confirm_cb = lambda t, m: True
            self.assertTrue(d.daw_save())
            self.assertTrue(np.allclose(d._daw_pcm, ref * 10 ** (-6 / 20), atol=1e-5))
            self.assertEqual(page.sld_gain.value(), 0)
            self.assertAlmostEqual(vols[-1], 0.5, places=5)
            self.assertFalse(page.btn_save.isEnabled())


if __name__ == "__main__":
    unittest.main()
