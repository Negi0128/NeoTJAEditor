"""歌詞とジャケットの一覧。"""
import os
import random
import tempfile
import unittest
from unittest import mock

from gui_support import close_test_editor, editor_session, open_test_chart, real_qt_test
from test_collab_free import _wait
from neotja.lyric_jacket import LyricJackets, lyric_of_line
from neotja.lyric_sheet import Draft

TEXT = ("TITLE:t\nCOURSE:Oni\n#START\n#LYRIC あ // めも\n1000,\n  #LYRIC い\n2000,\n"
        "#LYRIC\n3000,\n#LYRIC あ\n4000,\n#END\nCOURSE:Hard\n#START\n#LYRIC あ\n1,\n#END\n")


def draft(**jk):
    return Draft(TEXT, LyricJackets("", jk))


class DraftTest(unittest.TestCase):
    def test_reads_every_course(self):
        d = draft()
        self.assertEqual([r.text for r in d.rows], ["あ", "い", "", "あ", "あ"])
        self.assertEqual(list(d.sections.values()), ["おに", "むずかしい"])
        self.assertEqual((d.edits(), d.changed()), ([], False))

    def test_touches_only_the_lyric(self):
        d = draft()
        a, b, stop = (r.uid for r in d.rows[:3])
        d.rename(a, "か")
        d.rename(b, "")
        d.remove({stop})
        d.add(4, "ん")
        want = (TEXT.replace("#LYRIC あ // めも\n1000,", "#LYRIC か // めも\n#LYRIC ん\n1000,")
                .replace("  #LYRIC い", "  #LYRIC").replace("#LYRIC\n3000", "3000"))
        self.assertEqual(d.result(), want)
        while d.can_undo():
            d.step()
        self.assertEqual((d.result(), d.changed()), (TEXT, False))

    def test_picture_follows_the_words(self):
        d = draft(**{"い": "i.png", "あ": "a.png"})
        ids = [r.uid for r in d.rows]
        d.rename(ids[1], "き")
        self.assertEqual(d.jackets.lyrics, {"き": "i.png", "あ": "a.png"})
        d.rename(ids[0], "さ")            # ほかの「あ」が残る → 絵も残る
        self.assertEqual(d.jackets.image_for("あ"), "a.png")
        self.assertEqual(d.jackets.image_for("さ"), "")
        d = draft(**{"い": "i.png", "あ": "a.png"})
        d.rename_many([ids[0], ids[1], ids[3], ids[4]], ["い", "あ", "い", "い"])
        self.assertEqual(d.jackets.lyrics, {"い": "a.png", "あ": "i.png"})
        d.step()
        self.assertFalse(d.changed())

    def test_measure_numbers(self):
        d = draft()
        self.assertEqual([d.measures[r.line] for r in d.rows], [1, 2, 3, 4, 1])
        self.assertEqual([d.last_measure(s) for s in d.sections], [4, 1])
        self.assertEqual(d.lines[d.measure_line(1, 3)], "#LYRIC")
        self.assertEqual(d.measure_line(2, 1), d.rows[4].line)
        self.assertIsNone(d.measure_line(1, 5))
        # 分岐は作譜ペインと同じく1回ぶんで数える。
        d = Draft("#START\n1,\n#BRANCHSTART p,1,2\n#N\n#LYRIC a\n1,\n#E\n#LYRIC b\n1,\n"
                  "#M\n1,\n#BRANCHEND\n#LYRIC c\n1,\n#END\n", LyricJackets("", {}))
        self.assertEqual([d.measures[r.line] for r in d.rows], [2, 2, 3])

    @real_qt_test
    def test_add_by_measure(self):
        from neotja.dialogs.lyric_sheet_dialog import LyricSheetDialog, _AddDialog
        ui = LyricSheetDialog(draft(), lambda d: True)
        dlg = _AddDialog(ui, 3)
        try:
            self.assertEqual((dlg.measure.value(), dlg.measure.maximum()), (1, 4))
            dlg.measure.setValue(3)
            self.assertEqual(dlg.spin.value(), 8)
            dlg.spin.setValue(7)                 # 行を変えたら小節も付いてくる
            self.assertEqual((dlg.measure.value(), dlg.spin.value()), (2, 7))
            dlg.spin.setValue(1)
            self.assertFalse(dlg.measure.isEnabled())
        finally:
            dlg.done(0)
            ui.done(0)

    def test_bad_words(self):
        d = draft()
        for bad in ("a//b", "a\nb"):
            with self.assertRaises(ValueError):
                d.rename(d.rows[0].uid, bad)
        with self.assertRaises(ValueError):
            d.add(0, "x")
        with self.assertRaises(ValueError):
            d.rename_many([d.rows[0].uid], ["a", "b"])
        self.assertFalse(d.changed())

    def test_notes_moved_by_others(self):
        d = draft()
        d.rename(d.rows[3].uid, "ら")
        d.add(10, "り")
        live = TEXT.replace("1000,\n", "1111,\n2222,\n")
        rows = live.split("\n")
        for line, new in d.edits_for(live):
            rows[line:line + 1] = new
        self.assertEqual("\n".join(rows),
                         d.result().replace("1000,\n", "1111,\n2222,\n"))
        with self.assertRaises(ValueError):
            d.edits_for(TEXT.replace("3000,\n#LYRIC あ", "3000,\n#LYRIC ろ"))
        with self.assertRaises(ValueError):
            d.edits_for(TEXT.replace("#LYRIC い\n", "い\n"))

    def test_random_edits(self):
        rnd = random.Random(7)
        for _ in range(300):
            d = draft()
            for _k in range(8):
                r = rnd.choice(d.rows) if d.rows else None
                what = rnd.randrange(3)
                if what == 0 and r:
                    d.rename(r.uid, rnd.choice(("", "か", "き", "あ")))
                elif what == 1 and r:
                    d.remove({r.uid})
                else:
                    line = rnd.randrange(len(d.lines))
                    if d.section_at(line):
                        d.add(line, rnd.choice(("", "ん")))
            out = d.result().split("\n")
            self.assertEqual([t for t in map(lyric_of_line, out) if t is not None],
                             [r.text for r in d.rows])
            keep = lambda rows: [x for x in rows if lyric_of_line(x) is None
                                 and not x.strip().startswith("//")]
            self.assertEqual(keep(out), keep(TEXT.split("\n")))


BODY = "#LYRIC あ\n1000,\n#LYRIC い\n2000,\n3000,\n#LYRIC\n4000,"


class WindowTest(unittest.TestCase):
    @real_qt_test
    def test_apply_undo_and_picture(self):
        from PySide6.QtGui import QImage
        from neotja.dialogs import lyric_sheet_dialog as mod
        with editor_session() as (win, root):
            open_test_chart(win, root, BODY)
            before = win.editor.toPlainText()
            img = str(root / "p.png")
            pic = QImage(20, 10, QImage.Format_RGB32)
            pic.fill(0xff3366)
            pic.save(img)

            def act(dlg):
                self.assertEqual(dlg.model.rowCount(), 3)
                self.assertRegex(dlg.model.index(1, mod.C_TIME).data(), r"^0:0[1-9]")
                dlg.refresh(select={dlg.draft.rows[1].uid})
                dlg._assign(img)
                dlg.model.setData(dlg.model.index(0, mod.C_TEXT), "か")
                with mock.patch.object(mod.QMessageBox, "warning") as warn:
                    dlg.accept()
                    warn.assert_not_called()
                return dlg.result()
            with mock.patch.object(mod.LyricSheetDialog, "exec", act):
                win.btn_lyrics.click()              # 上の段のボタンから
            after = before.replace("あ", "か")
            self.assertEqual(win.editor.toPlainText(), after)
            self.assertTrue(win.isWindowModified())
            got = win.lyric_jackets.image_for("い")
            self.assertTrue(os.path.isfile(got) and got != img)
            win._jacket_dirty = False               # 閉じるときに聞かれないように
            win.editor.undo()                      # 1回で元どおり
            self.assertEqual(win.editor.toPlainText(), before)

    @real_qt_test
    def test_shared_room(self):
        from neotja.dialogs import lyric_sheet_dialog as mod
        with editor_session() as (host, root):
            open_test_chart(host, root, BODY)
            from neotja.main_window import MainWindow
            from PySide6.QtWidgets import QApplication
            guest = MainWindow(QApplication.instance())
            try:
                with tempfile.TemporaryDirectory() as d:
                    self._shared(host, guest, mod, d)
            finally:
                close_test_editor(guest)

    def _shared(self, host, guest, mod, folder):
        from neotja import collab
        with mock.patch.object(collab, "collab_dir", lambda: folder):
            hs = host.collab()
            hs.name = "ホスト"
            hs.start_host(0)
            gs = guest.collab()
            gs.name = "たろう"
            gs.join("neotja1:127.0.0.1:%d" % hs.port())
            same = lambda: guest.editor.toPlainText() == host.editor.toPlainText()
            self.assertTrue(_wait(lambda: "#LYRIC あ" in guest.editor.toPlainText() and same()))
            self.assertIn("許可", guest._lyric_sheet_locked(gs))
            hs.set_allowed("たろう", True)
            self.assertTrue(_wait(lambda: not guest._lyric_sheet_locked(gs)))

            def act(dlg):
                dlg.model.setData(dlg.model.index(0, mod.C_TEXT), "さ")
                dlg.model.setData(dlg.model.index(1, mod.C_TEXT), "し")
                # 一覧を開いている間に、ホストが間の音符を書き換える。
                c = host.editor.textCursor()
                c.setPosition(host.editor.toPlainText().index("1000,"))
                c.insertText("2")
                self.assertTrue(_wait(lambda: "21000," in guest.editor.toPlainText()))
                with mock.patch.object(mod.QMessageBox, "warning") as warn:
                    dlg.accept()              # ホストが守っている小節
                    first = warn.call_count
                    end = _wait(lambda: not guest._collab_locked_for(
                        guest.editor.toPlainText(),
                        guest.editor.toPlainText().index("21000,"), 1), 6)
                    self.assertTrue(end)
                    if dlg.result() != mod.QDialog.Accepted:
                        self.assertEqual(first, 1)
                        dlg.accept()
                        self.assertEqual(warn.call_count, 1, warn.call_args)
                return dlg.result()
            with mock.patch.object(mod.LyricSheetDialog, "exec", act):
                self.assertTrue(guest.open_lyric_sheet())
            want = "#LYRIC さ\n21000,\n#LYRIC し\n2000,"
            self.assertTrue(_wait(lambda: want in host.editor.toPlainText() and same()),
                            host.editor.toPlainText())
            hs.stop()


if __name__ == "__main__":
    unittest.main()
