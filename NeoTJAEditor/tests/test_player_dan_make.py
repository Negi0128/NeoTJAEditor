"""段位を作る: 下書き・書き出し・作る画面・曲選びと保存の流れ。"""
import os
import shutil
import tempfile
import time
import unittest
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gui_support  # noqa: F401
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from neotja import skin_cache, user_dirs
from neotja.player import dan, dan_make
from neotja.player.dan import DanError, Exam
from neotja.player.dan_make import Draft
from neotja.player.host import PlayerHost

SONG = """TITLE:%s
SUBTITLE:--作者, さん
BPM:150
WAVE:%s.ogg
OFFSET:-1.25
COURSE:Edit
LEVEL:10
BALLOON:3
#START
1111,
#END
COURSE:Oni
LEVEL:9
BALLOON:12,30,7
#START
#MEASURE 3/4
1110,
#SCROLL 2
7008,
9008,
#END
"""


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        was = user_dirs.base_override
        user_dirs.base_override = os.path.join(self.tmp, "user")
        self.addCleanup(setattr, user_dirs, "base_override", was)
        self.songs = []
        folder = os.path.join(self.tmp, "songs", "01 ナムコ")
        os.makedirs(folder)
        with open(os.path.join(folder, "box.def"), "w", encoding="cp932") as f:
            f.write("#TITLE:ナムコの曲\n#GENRE:ナムコオリジナル\n")
        for name in "ABC":
            p = os.path.join(folder, name + ".tja")
            with open(p, "w", encoding="cp932") as f:
                f.write(SONG % (name, name))
            with open(p[:-3] + "ogg", "wb") as f:
                f.write(b"OggS" + bytes(60))
            self.songs.append(p)

    def draft(self, **kw):
        return Draft(songs=[dan_make.song_from(p, "Oni") for p in self.songs], **kw)


class Make(Base):
    def test_song(self):
        s = dan_make.song_from(self.songs[0], "Oni")
        self.assertEqual((s.title, s.subtitle, s.genre, s.level, s.course),
                         ("A", "作者, さん", "ナムコオリジナル", 9, "Oni"))
        self.assertEqual(dan_make.body(s)[1], ["12", "30"])     # 余った打数は次の曲へ回さない
        with self.assertRaises(DanError):
            dan_make.song_from(self.songs[0], "Easy")

    def test_exams(self):
        d = Draft()
        self.assertTrue(d.add_exam() and d.add_exam() and d.add_exam())
        self.assertFalse(d.add_exam())
        self.assertEqual(len({e.kind for e in d.exams}), 3)
        d.turn_kind(0, 1)
        self.assertEqual(len({e.kind for e in d.exams}), 3)
        d.exams = [Exam("Good", ((50, 30),))]
        d.turn_per_song(0)
        d.set_limit(0, 1, 0, 20)            # 未満: 合格を厳しくすると金も付いてくる
        self.assertEqual(d.exams[0].limits, ((50, 30), (20, 20), (50, 30)))
        d.set_limit(0, 1, 1, -5)
        self.assertEqual(d.exams[0].limits[1], (20, 1))
        d.set_limit(-1, 0, 1, 80)
        self.assertEqual(d.gauge, (80, 80))
        d.set_limit(-1, 0, 0, 999)
        self.assertEqual(d.gauge, (100, 100))

    def test_both_forms_read_back(self):
        d = self.draft(rank="外伝", caption="裏十段, その2", gauge=(98, 100), exams=[
            Exam("Miss", ((7, 4),)), Exam("Roll", ((1, 2), (3, 4), (5, 6)))])
        d.songs[1].hidden = True
        d.songs[2].title = "A"              # 同じ名前の曲
        pack = dan_make.create_pack("大会")
        got = dan.load(dan_make.save(d, pack))
        out = os.path.join(self.tmp, "x.zip")
        dan_make.export([got, got], "大会", out, "anasoko")
        with zipfile.ZipFile(out) as z:
            z.extractall(os.path.join(self.tmp, "x"))
        other, again = dan.find_sets(os.path.join(self.tmp, "x"))[0].dans
        self.assertEqual((other.number, again.number), (19, 20))
        for g in (got, other):
            self.assertEqual((g.title, g.caption, g.gauge, g.exams),
                             ("外伝", "裏十段, その2", (98, 100), d.exams))
            self.assertEqual([s.hidden for s in g.songs], [False, True, False])
            self.assertEqual([dan_make.body(s)[1] for s in g.songs], [["12", "30"]] * 3)
            self.assertTrue(all(os.path.isfile(s.wave) for s in g.songs))
            self.assertEqual(len({s.wave for s in g.songs}), 3)

    def test_save_replaces_and_moves(self):
        pack = dan_make.create_pack("大会")
        d = self.draft(rank="初段")
        d.path = dan_make.save(d, pack)
        d = dan_make.draft_of(dan.load(d.path))
        d.path = dan_make.save(d, pack)             # 自分の音源を写し直しても消えない
        self.assertEqual(os.listdir(pack), ["06 初段", "box.def"])
        d = dan_make.draft_of(dan.load(d.path))
        d.rank = "達人"
        d.path = dan_make.save(d, pack)
        self.assertEqual(sorted(os.listdir(pack)), ["19 達人", "box.def"])
        self.assertEqual(os.listdir(dan_make.home()), ["大会"])

    def test_failed_save_keeps_the_old(self):
        pack = dan_make.create_pack("大会")
        d = self.draft()
        d.path = dan_make.save(d, pack)
        with mock.patch.object(dan_make, "_copy_audio", side_effect=DanError("x")):
            with self.assertRaises(DanError):
                dan_make.save(d, pack)
        self.assertTrue(os.path.isfile(d.path))
        self.assertEqual(os.listdir(dan_make.home()), ["大会"])
        with open(os.path.join(os.path.dirname(d.path), "A.ogg"), "rb"):
            with mock.patch.object(dan_make.time, "sleep"):
                with self.assertRaisesRegex(DanError, "音源を使っている"):
                    dan_make.save(d, pack)
        self.assertTrue(os.path.isfile(d.path))
        self.assertEqual(os.listdir(dan_make.home()), ["大会"])
        with self.assertRaises(DanError):           # ほかの所の段位は書き換えない
            dan_make.save(d, self.tmp)


class Flow(Base):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        p = mock.patch.object(skin_cache, "find_system_dir", lambda cfg=None: (None, [], None))
        p.start()
        self.addCleanup(p.stop)
        self.host = PlayerHost({"master_volume": 0.0}, lambda: None)
        self.host._warm_timer.setInterval(10 ** 7)
        self.host.resize(1600, 900)
        self.host.show()
        self.host.on_shown()
        self.lib = self.host.library
        self.lib.course_picker = lambda _t, _c, _now: "Oni"
        self.lib.pack_namer = lambda first: first
        self.page = self.host.dan_make

    def tearDown(self):
        end = time.monotonic() + 10
        while self.lib._dan_finder is not None and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.host.shutdown()
        self.host.close()

    def _keys(self, *keys):
        for k in keys:
            QTest.keyClick(self.page, k)
        self.host.body._finish_now()

    def test_make_a_pack_and_a_dan(self):
        host, page, lib = self.host, self.page, self.lib
        host.home.chosen.emit("dans")
        host.body._finish_now()
        lib.create_dan_pack()
        host.body._finish_now()
        self.assertEqual((host.lbl_page.text(), host.dan_page.dans),
                         ("段位パック 1", [None, "作る"]))
        QTest.keyClick(host.dan_page, Qt.Key_F)
        host.body._finish_now()
        self.assertIs(host.body.currentWidget(), page)
        host._on_dan_make("save")                   # 曲が足りない
        self.assertEqual(page.at, ("song", 0))
        for i, path in enumerate(self.songs):
            self.assertEqual(page.at, ("song", i))
            self._keys(Qt.Key_F)
            self.assertIs(host.body.currentWidget(), lib)
            lib.click_song(path)
            host.body._finish_now()
        self.assertEqual(lib._add_target, "")
        page.grab()
        page.go_to(("add",))
        self._keys(Qt.Key_F, Qt.Key_F, Qt.Key_K, Qt.Key_J)      # 足して、種類を1つ送る
        self.assertEqual(page.draft.exams[0].kind, "Miss")
        self._keys(Qt.Key_K, Qt.Key_F, Qt.Key_K)                # 曲ごとにして、次の欄へ
        self.assertEqual(page.at, ("lim", 0, 0, 0))
        self._keys(Qt.Key_8, Qt.Key_F, Qt.Key_K, Qt.Key_F, Qt.Key_D, Qt.Key_F)
        self.assertEqual(page.draft.exams[0].limits, ((8, 4), (10, 5), (10, 5)))
        page.grab()
        page.go_to(("save",))
        self._keys(Qt.Key_F)
        self.assertIs(host.body.currentWidget(), host.dan_page)
        d = host.dan_page.current()
        self.assertEqual((d.title, d.exams), ("十段", page.draft.exams))

    def test_leave_asks_once_and_remove_exam(self):
        self.lib.create_dan_pack()
        self.host.make_dan()
        self.host.body._finish_now()
        page, got = self.page, []
        page.picked.connect(got.append)
        page.go_to(("add",))
        self._keys(Qt.Key_F, Qt.Key_F, Qt.Key_D, Qt.Key_F)      # 左へ送ると「外す」
        self.assertEqual((page.draft.exams, page.at), ([], ("add",)))
        page.draft.caption = "題"
        self._keys(Qt.Key_Escape)
        self.assertEqual((got, page.at), ([], ("cancel",)))
        self._keys(Qt.Key_F)
        self.assertEqual(got, ["cancel"])
        self.assertIs(self.host.body.currentWidget(), self.host.dan_page)

    def test_type_numbers(self):
        """打っている途中の数は入れない(「100」の「1」で、金合格が 1 にならない)。"""
        page = self.page
        page.set_draft(Draft(exams=[Exam("Good", ((50, 30),))]))
        page.at = ("lim", 0, 0, 0)
        QTest.keyClick(page, Qt.Key_Backspace)
        self.assertEqual((page.editing, page._typed), (True, ""))
        for k in (Qt.Key_1, Qt.Key_2, Qt.Key_0, Qt.Key_Backspace, Qt.Key_5):
            QTest.keyClick(page, k)
        self.assertEqual(page.draft.exams[0].limits, ((50, 30),))
        QTest.keyClick(page, Qt.Key_F)
        self.assertEqual((page.editing, page.draft.exams[0].limits), (False, ((125, 30),)))
        QTest.keyClick(page, Qt.Key_Backspace)
        QTest.keyClick(page, Qt.Key_Return)         # 空のまま決めたら、前の数
        self.assertEqual(page.draft.exams[0].limits, ((125, 30),))
        QTest.keyClick(page, Qt.Key_9)
        QTest.keyClick(page, Qt.Key_Escape)
        self.assertEqual((page.editing, page.draft.exams[0].limits), (False, ((125, 30),)))

    def test_pick_cancel_returns(self):
        self.lib.create_dan_pack()
        self.host.make_dan()
        self.host.body._finish_now()
        self._keys(Qt.Key_F)
        self.lib.go_back()
        self.host.body._finish_now()
        self.assertIs(self.host.body.currentWidget(), self.page)
        self.assertEqual(self.page.draft.songs, [None] * 3)

    def _pack(self):
        """段位を1つ入れたパックを開く。"""
        pack = dan_make.create_pack("大会")
        dan_make.save(self.draft(), pack)
        self.host.show_dans(dan_make.pack_set(pack))
        self.host.body._finish_now()
        return self.host.dan_page

    def test_menu_edit_and_delete(self):
        host, page = self.host, self._pack()
        self.assertEqual(page.dans[2:], ["作る", "書き出し"])
        QTest.keyClick(page, Qt.Key_F)
        menu = host.dan_menu
        self.assertEqual([k for k, _t in menu.items], ["play", "", "options", "other"])
        host._on_dan_menu("other", page.current())
        self.assertEqual([k for k, _t in menu.items], ["record", "edit", "export", "delete", ""])
        menu.grab()
        QTest.keyClick(menu, Qt.Key_Escape)
        self.assertFalse(menu.isVisible())
        host._on_dan_menu("edit", page.current())
        host.body._finish_now()
        self.assertEqual([s.title for s in self.page.draft.songs], ["A", "B", "C"])
        self._keys(Qt.Key_Escape)
        with mock.patch.object(dan_make, "trash", side_effect=lambda p: (
                shutil.rmtree(p), True)[1]) as gone:
            host._on_dan_menu("delete", page.current())
            self.assertEqual(menu.items[menu.index][0], "")     # はじめは「戻る」
            QTest.keyClick(menu, Qt.Key_F)
            gone.assert_not_called()
            host._on_dan_menu("delete", page.current())
            QTest.keyClick(menu, Qt.Key_D)
            QTest.keyClick(menu, Qt.Key_F)
            gone.assert_called_once()
        self.assertEqual(page.dans, [None, "作る"])

    def test_record(self):
        from neotja.player import dan_record
        host, page = self.host, self._pack()
        dan, made = page.current(), []

        class Fake(dan_record.DanRecorder):
            def start(self):
                self.running = True
                made.append(self)

            def cancel(self):
                self._done(cancelled=True)
        with mock.patch.object(dan_record, "DanRecorder", Fake), \
                mock.patch("neotja.notify.tell_if_away"):
            host._on_dan_menu("record", dan)
            QTest.keyClick(host.dan_menu, Qt.Key_F)
            self.assertEqual(made, [])                          # 札が無いので、先に知らせる
            host._on_plate_warning("start")
            self.assertEqual(made[0].quality["canvas"], "1080p")
            self.assertTrue(host.library.dan_recording())
            page.set_recording(.4)
            page.grab()
            host._on_dan_menu("record", dan)                    # もう一度で中止
            self.assertEqual((host._dan_rec, page.recording), (None, None))
            host.record_dan(dan, made[0].quality)
            made[1]._done(path=os.path.join(self.tmp, "a.mp4"))
            self.assertEqual(host.dan_menu.title, "録画しました")
            with mock.patch.object(host, "open_folder") as show:
                QTest.keyClick(host.dan_menu, Qt.Key_F)
            show.assert_called_once_with(os.path.join(self.tmp, "a.mp4"))

    def test_record_show(self):
        """仮の時計を進めると、選択 → 3曲 → 成績の2ページになる。"""
        from neotja.player import dan_record
        host, page = self.host, self._pack()
        show = dan_record.DanShow(host.cfg, page.current(), "", "大会")
        plan = show.plan
        self.assertEqual(len(plan.parts), 3)
        self.assertLess(plan.parts[2].over, plan.result_at)
        self.assertEqual(plan.cues[0][1], "ka")
        self.assertEqual(sum(k == "pom" for _t, k in plan.cues), 3 * 4 + 7)   # 曲ごとに4つ、合計で7つ
        show.begin_offline_render()
        seen = []
        for t in (0, 2, plan.parts[0].music, plan.parts[1].music, plan.parts[2].music,
                  plan.result_at + 1, plan.page2 - .01, plan.page2 + .01, plan.end):
            show.set_render_time(t)
            self.assertFalse(show.grab().isNull())
            seen.append((show._at, show._turned))
        self.assertEqual(seen, [(-1, False)] * 2 + [(0, False), (1, False)] + [(2, False)] * 3
                         + [(2, True)] * 2)
        self.assertTrue(show.result._veil.isHidden())           # 1枚目が残らない
        show.end_offline_render()
        show.dispose()

    def test_export_pack(self):
        host, page = self.host, self._pack()
        page.select(3)
        QTest.keyClick(page, Qt.Key_F)
        QTest.keyClick(host.dan_menu, Qt.Key_K)
        QTest.keyClick(host.dan_menu, Qt.Key_F)
        end = time.monotonic() + 10
        while host._exporter is not None and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        out = os.path.join(str(user_dirs.user_dir("dan_exports")), "大会 (Anasoko).zip")
        self.assertTrue(os.path.isfile(out))
        self.assertEqual(host.dan_menu.title, "書き出しました")
        with mock.patch.object(host, "open_folder") as show:
            QTest.keyClick(host.dan_menu, Qt.Key_F)
        show.assert_called_once_with(os.path.dirname(out))

    def test_edit_of_another_place_makes_a_copy(self):
        """ほかの所の段位は書き換えず、自分のパックに入る。"""
        other = os.path.join(self.tmp, "道場", "01 十段")
        os.makedirs(other)
        src = dan_make.write_tnde(self.draft(), other)
        with open(src, "rb") as f:
            was = f.read()
        host = self.host
        host.show_dans(dan.find_sets(os.path.join(self.tmp, "道場"))[0])
        self.assertNotIn("作る", host.dan_page.dans)
        host.edit_dan(host._dan_set.dans[0])
        self.page.draft.gauge = (90, 95)
        host._on_dan_make("save")
        host.body._finish_now()
        self.assertEqual(host.dan_page.current().gauge, (90, 95))
        self.assertTrue(dan_make.is_own(host.dan_page.current().path))
        with open(src, "rb") as f:
            self.assertEqual(f.read(), was)

    def test_trial_comes_back(self):
        self.lib.create_dan_pack()
        host = self.host
        host.make_dan()
        self.page.set_draft(self.draft())
        host.start_dan = lambda d: setattr(host, "_dan", mock.Mock(dan=d))
        host._on_dan_make("try")
        self.assertTrue(host._dan_trial)
        self.assertEqual(len(host._dan.dan.songs), 3)
        host._leave_dan()
        host.body._finish_now()
        self.assertIs(host.body.currentWidget(), self.page)
        self.assertFalse(host._dan_trial)


if __name__ == "__main__":
    unittest.main()
