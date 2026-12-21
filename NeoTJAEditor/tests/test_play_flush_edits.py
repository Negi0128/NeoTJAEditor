"""編集してすぐ再生しても、その編集がレーンに入っている。"""
import unittest
from unittest.mock import patch

from gui_support import editor_session, open_test_chart, real_qt_test


class PlayFlushEditsTests(unittest.TestCase):
    def _edit(self, win):
        """テキスト欄で2小節目の頭を 1 に打ち換える(作譜の1音と違って
        速い道を通らないので、反映は再生の前か少し後の解析になる)。"""
        from PySide6.QtGui import QTextCursor
        text = win.editor.toPlainText()
        p = text.index("0000,", text.index("#START"))
        tc = win.editor.textCursor()
        tc.setPosition(p)
        tc.setPosition(p + 1, QTextCursor.KeepAnchor)
        tc.insertText("1")

    @real_qt_test
    def test_play_entries_flush_pending_edit(self):
        with editor_session() as (win, root):
            open_test_chart(win, root, '1000,\n0000,\n0000,')
            pd = win.preview_dock
            lane = pd.chart_preview
            win.config_data["play_reflect_edits"] = True
            self.assertEqual(len(lane._note_times), 1)
            for entry in (lambda: lane.toggle_play(),
                          lambda: pd._toggle_play_pause(),
                          lambda: pd.seek_to_seconds(0.0),
                          lambda: lane.play_from_current_measure(fade=True)):
                win._force_update()
                n0 = len(lane._note_times)
                self._edit(win)
                self.assertTrue(win._heavy_timer.isActive())
                self.assertEqual(len(lane._note_times), n0)
                with patch.object(pd.audio, 'play') as play, \
                        patch.object(pd.audio, 'toggle_play_pause') as toggle, \
                        patch.object(pd.audio, 'is_playing', return_value=False):
                    entry()
                    self.assertEqual(play.call_count + toggle.call_count, 1)
                self.assertEqual(len(lane._note_times), n0 + 1)
                self.assertFalse(win._heavy_timer.isActive())
                # 消して次へ(同じ所に打ち直すため)。
                win.editor.undo()

    @real_qt_test
    def test_setting_off_keeps_old_behaviour(self):
        with editor_session() as (win, root):
            open_test_chart(win, root, '1000,\n0000,\n0000,')
            pd = win.preview_dock
            lane = pd.chart_preview
            win.config_data["play_reflect_edits"] = False
            self._edit(win)
            with patch.object(pd.audio, 'play') as play, \
                    patch.object(pd.audio, 'is_playing', return_value=False):
                lane.toggle_play()
                self.assertEqual(play.call_count, 1)
            self.assertEqual(len(lane._note_times), 1)
            self.assertTrue(win._heavy_timer.isActive())

    @real_qt_test
    def test_settings_dialog_checkbox(self):
        from neotja import settings
        from neotja.dialogs.settings_dialog import SettingsDialog
        self.assertIn("play_reflect_edits", settings._SETTINGS_KEYS)
        # 既定は入(利用者 2026-12-21)。1音の編集は速い道で入るので待たない。
        self.assertTrue(settings.default_settings()["play_reflect_edits"])
        with editor_session() as (win, root):
            dlg = SettingsDialog(win)
            try:
                self.assertTrue(dlg.play_flush_check.isChecked())
                dlg.play_flush_check.setChecked(False)
                dlg._save()
                self.assertFalse(win.config_data["play_reflect_edits"])
                self.assertFalse(win.preview_dock.config_data["play_reflect_edits"])
            finally:
                dlg.close()
                dlg.deleteLater()

    @real_qt_test
    def test_nothing_pending_does_nothing(self):
        with editor_session() as (win, root):
            open_test_chart(win, root, '1000,\n0000,')
            win._force_update()
            with patch.object(win, '_force_update') as force, \
                    patch.object(win, '_preview_tick') as tick:
                win.flush_pending_preview()
                force.assert_not_called()
                tick.assert_not_called()


    @real_qt_test
    def test_single_note_goes_in_without_reanalysis(self):
        """作譜で1音置いたら、解析し直さずにレーンへ入る(edit_fast)。"""
        with editor_session() as (win, root):
            open_test_chart(win, root, '1000,\n1000,\n0000,')
            win._force_update()
            pd = win.preview_dock
            lane = pd.chart_preview
            n0 = len(lane._note_times)
            with patch.object(win, '_force_update') as force, \
                    patch.object(pd, 'refresh_from_content') as full:
                res = win._apply_chart_op({"kind": "place", "a": (1, 2), "grid": 4,
                                           "char": "2"})
                self.assertEqual(res.get("visual"), [])
                self.assertEqual(len(lane._note_times), n0 + 1)
                win.flush_pending_preview()
                force.assert_not_called()
                full.assert_not_called()
            # 少し後の全体の解析は走るが、同じ譜面なので貼り直さない。
            self.assertTrue(win._heavy_timer.isActive())
            with patch.object(pd, 'refresh_from_content') as full, \
                    patch.object(win, '_apply_preview_payload',
                                 wraps=win._apply_preview_payload) as pasted:
                win._heavy_timer.stop()
                win._heavy_tasks()
                for _ in range(200):
                    if not win._analysis_inflight and win._pending_preview is None:
                        break
                    from PySide6.QtTest import QTest
                    QTest.qWait(20)
                if win._pending_preview is not None:
                    win._preview_tick()
                pasted.assert_called()
                full.assert_not_called()
            self.assertEqual(len(lane._note_times), n0 + 1)


if __name__ == '__main__':
    unittest.main()
