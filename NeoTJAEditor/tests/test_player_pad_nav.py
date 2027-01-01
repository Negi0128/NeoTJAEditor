"""太鼓のキー(D・K = 選ぶ / F・J = 決定)で、選曲・左の列・音量・難易度選択・
設定パネルを動かす。

実行: アプリのフォルダで `PYTHONPATH="tests;." python -m unittest test_player_pad_nav`
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neotja import settings  # noqa: E402

_TMP = tempfile.mkdtemp(prefix='neotja-padnav-test-')
_CFG = Path(_TMP) / 'settings.json'
_CFG.write_text(json.dumps({'master_volume': 0.0}), encoding='utf-8')
settings.settings_path = lambda: _CFG
settings._primary_settings_path = lambda: _CFG
settings._fallback_settings_path = lambda: _CFG

from gui_support import real_qt_test  # noqa: E402
from test_player_preview import _chart  # noqa: E402


def _until(fn, sec=5):
    from PySide6.QtTest import QTest
    end = time.monotonic() + sec
    while time.monotonic() < end and not fn():
        QTest.qWait(10)
    return bool(fn())


def _tap(host, key, wait=230):
    """いま受けている部品へ1打。同じ縁の2連打にならないだけ待つ。"""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    w = QApplication.focusWidget()
    QTest.keyClick(w if w is not None and (w is host or host.isAncestorOf(w)) else host, key)
    QTest.qWait(wait)


class LibraryPadTests(unittest.TestCase):
    def _host(self, d, **cfg):
        from neotja.player.host import PlayerHost
        c = {'player_folders': [{'simulator': 'x', 'path': d}], 'master_volume': 0.0}
        c.update(cfg)
        host = PlayerHost(c, lambda: None)
        host._warm_timer.setInterval(10 ** 8)
        sounds = []
        host.sounds.play = sounds.append
        host.sounds.don = lambda: sounds.append('don')
        host.library.sound_requested.disconnect()
        host.library.sound_requested.connect(sounds.append)
        host._start_selected_preview = lambda: None
        host.resize(1280, 720)
        host.show()
        host.activateWindow()
        host.on_shown(); host.enter_section()
        return host, sounds

    @real_qt_test
    def test_back_row_goes_up_then_to_sidebar(self):
        from PySide6.QtCore import Qt
        with tempfile.TemporaryDirectory() as d:
            for i in range(3):
                _chart(Path(d) / 'sub' / 'inner' / ('s%d' % i), 's%d' % i, 1)
            host, sounds = self._host(d)
            lib = host.library
            lib.show_section('folder', d)
            self.assertTrue(_until(lambda: len(lib.folder_list.rows()) == 1))
            _tap(host, Qt.Key_K)
            _tap(host, Qt.Key_J)
            self.assertTrue(_until(lambda: lib._folder_dir.endswith('sub')
                                   and len(lib.folder_list.rows()) == 1))
            _tap(host, Qt.Key_K)
            _tap(host, Qt.Key_J)
            self.assertTrue(_until(lambda: len(lib.folder_list.rows()) == 3))
            _tap(host, Qt.Key_K)
            chosen = next(r for r in lib.folder_list.rows() if r._accent)
            _tap(host, Qt.Key_D)                       # 並べ替え
            self.assertTrue(lib.sort_rows[lib.page_folder].hasFocus())
            _tap(host, Qt.Key_D)
            back = lib.folder_list.back
            self.assertTrue(back.hasFocus())
            self.assertTrue(chosen.muted)              # 帯は1つだけ
            _tap(host, Qt.Key_K)
            _tap(host, Qt.Key_K)
            self.assertFalse(chosen.muted)
            _tap(host, Qt.Key_D)
            _tap(host, Qt.Key_D)
            _tap(host, Qt.Key_F)                       # inner → sub
            self.assertTrue(_until(lambda: lib._folder_dir.endswith('sub')))
            self.assertTrue(_until(lambda: len(lib.folder_list.rows()) == 1))
            _tap(host, Qt.Key_K)
            _tap(host, Qt.Key_D)
            _tap(host, Qt.Key_F)                       # sub → いちばん上
            self.assertEqual(os.path.normcase(os.path.normpath(lib._folder_dir)),
                             os.path.normcase(os.path.normpath(d)))
            self.assertTrue(_until(lambda: len(lib.folder_list.rows()) == 1))
            _tap(host, Qt.Key_K)
            _tap(host, Qt.Key_D)
            _tap(host, Qt.Key_F)                       # いちばん上 → フォルダの一覧
            self.assertTrue(next(b for b in lib.folder_navs if b.isChecked()).hasFocus())
            self.assertEqual(set(sounds), {'ka', 'don', 'back'})
            host.shutdown()

    @real_qt_test
    def test_back_rows_in_the_middle(self):
        from PySide6.QtCore import Qt
        with tempfile.TemporaryDirectory() as d:
            for i in range(25):
                _chart(Path(d) / ('s%02d' % i), 's%02d' % i, 1)
            host, _s = self._host(d)
            lib = host.library
            lib.show_section('folder', d)
            lst = lib.folder_list
            self.assertTrue(_until(lambda: len(lst.rows()) == 25))

            def mids():
                return [i for i, r in enumerate(lst.pad_rows()) if lst.is_back(r)]
            self.assertEqual(mids(), [10, 21])
            for _ in range(10):
                _tap(host, Qt.Key_K)
            tenth = lib.selected_path()
            self.assertEqual(tenth, lst.rows()[9].path)
            _tap(host, Qt.Key_K)
            self.assertTrue(lst.is_back(lib._cursor))
            self.assertTrue(lib._cursor.hasFocus())
            self.assertEqual(lib.selected_path(), tenth)
            _tap(host, Qt.Key_K)
            self.assertEqual(lib.selected_path(), lst.rows()[10].path)
            # 続けて2回 = 7曲。途中の「戻る」は数えない。
            for _ in range(4):
                _tap(host, Qt.Key_D)               # 戻る・10・9・8曲目
            self.assertEqual(lib.selected_path(), lst.rows()[7].path)
            _tap(host, Qt.Key_K, 0)
            _tap(host, Qt.Key_K)
            self.assertEqual(lib.selected_path(), lst.rows()[14].path)
            # 絞り込むと置き直し、並べ替えでも間隔は同じ。
            lst.apply_filter('s0')
            self.assertEqual(mids(), [])
            lst.apply_filter('')
            self.assertEqual(mids(), [10, 21])
            lst.sort_songs('title', True)
            self.assertEqual(mids(), [10, 21])
            lst.widget().layout().activate()
            ys = [r.y() for r in lst.pad_rows()]
            self.assertEqual(ys, sorted(ys))
            # 途中の「戻る」で決めると、一覧の外へ。
            self.assertTrue(all(lst.pad_rows()[i].isVisible() for i in mids()))
            lib._cursor = lst.pad_rows()[10]
            lib._cursor.setFocus()
            _tap(host, Qt.Key_F)
            self.assertTrue(lib._on_side)
            host.shutdown()

    @real_qt_test
    def test_same_rim_waits_for_jump_sound(self):
        from PySide6.QtCore import Qt
        with tempfile.TemporaryDirectory() as d:
            for i in range(25):
                _chart(Path(d) / ('s%02d' % i), 's%02d' % i, 1)
            host, sounds = self._host(d)
            lib = host.library
            lib.jump_seconds = lambda: 0.5
            lib.show_section('folder', d)
            self.assertTrue(_until(lambda: len(lib.folder_list.rows()) == 25))
            lib.focus_list()
            sounds.clear()
            for _ in range(6):                         # 鳴っているあいだは進まない
                lib.pad_key(Qt.Key_K)
            self.assertEqual(sounds, ['ka', 'jump'])
            sounds.clear()
            for key in (Qt.Key_D, Qt.Key_K, Qt.Key_K):  # 反対の縁で外れる
                lib.pad_key(key)
            self.assertEqual(sounds, ['ka', 'ka', 'jump'])
            sounds.clear()
            time.sleep(0.55)                           # 鳴り終われば進む
            lib.pad_key(Qt.Key_K)
            self.assertEqual(sounds, ['ka'])
            host.shutdown()

    @real_qt_test
    def test_sidebar_reaches_everything(self):
        from PySide6.QtCore import Qt
        with tempfile.TemporaryDirectory() as d:
            _chart(Path(d) / 's', 's', 1)
            host, _s = self._host(d)
            lib = host.library
            asked, left = [], []
            lib.btn_open_file.clicked.disconnect()
            lib.btn_open_file.clicked.connect(lambda: asked.append('open'))
            lib.btn_add_folder.clicked.disconnect()
            lib.btn_add_folder.clicked.connect(lambda: asked.append('add'))
            host.back_requested.connect(lambda: left.append(1))
            # 履歴なし: 「TJAを開く」。まず見える所を選ぶだけで、開かない。
            lib.pages.currentWidget().setFocus()
            _tap(host, Qt.Key_F)
            self.assertTrue(lib.btn_open_file.hasFocus())
            _tap(host, Qt.Key_F)
            self.assertEqual(asked, ['open'])
            lib.show_folders()
            seen = []
            for _ in range(12):
                w = lib.side_pad.current()
                if w in seen:
                    break
                seen.append(w)
                _tap(host, Qt.Key_K, 20)
            self.assertEqual(set(seen), set(lib._side_items()))
            # 見出しで畳む・開く。
            head = lib.category_labels[0]
            self.assertNotIn(head, lib.side_pad.items())       # 1つだけなら出さない
            head.click()
            self.assertTrue(head.collapsed)
            self.assertIn(head, lib.side_pad.items())
            head.setFocus()
            self.assertNotIn(lib.folder_navs[0], lib.side_pad.items())
            _tap(host, Qt.Key_J)
            _tap(host, Qt.Key_K)
            _tap(host, Qt.Key_J)                       # 登録フォルダを開く
            self.assertIs(lib.pages.currentWidget(), lib.page_folder)
            self.assertFalse(lib._on_side)
            self.assertTrue(_until(lambda: lib.folder_list.rows()))
            _tap(host, Qt.Key_K)
            self.assertTrue(lib.selected_path())
            # 「戻る」: フォルダ → フォルダの一覧 → 入口。
            lib.folder_list.back.setFocus()
            lib._cursor = lib.folder_list.back
            _tap(host, Qt.Key_J)
            self.assertTrue(lib._on_side)
            self.assertEqual(left, [])
            lib.side_back.setFocus()
            _tap(host, Qt.Key_J, 400)                 # 入口へ
            self.assertIs(host.body.currentWidget(), host.home)
            self.assertEqual(left, [])
            _tap(host, Qt.Key_D)                      # 「ランチャーに戻る」
            _tap(host, Qt.Key_J)
            self.assertEqual(left, [1])
            host.shutdown()


class OtherScreensPadTests(unittest.TestCase):
    """開いた曲・プレイリスト・小さな窓・ランチャー。"""

    def _show(self, w):
        w.resize(1280, 720)
        w.show()
        w.activateWindow()
        from PySide6.QtTest import QTest
        QTest.qWaitForWindowActive(w, 3000)
        w.setFocus()
        QTest.qWait(20)
        sounds = []
        if hasattr(w, 'sound_requested'):
            w.sound_requested.connect(sounds.append)
        return sounds

    @real_qt_test
    def test_opened_page(self):
        from PySide6.QtCore import Qt
        from neotja.player.opened import OpenedPage
        with tempfile.TemporaryDirectory() as d:
            _chart(Path(d) / 's', 's', 1)
            page = OpenedPage({})
            page.set_song(str(next(Path(d).rglob('*.tja'))))
            got = []
            page.back_requested.connect(lambda: got.append('back'))
            page.play_requested.connect(lambda _p: got.append('play'))
            page.add_requested.connect(lambda _p: (got.append('add'), page.set_added(True)))
            sounds = self._show(page)
            _tap(page, Qt.Key_F, 10)
            _tap(page, Qt.Key_K, 10)
            _tap(page, Qt.Key_J, 10)               # 保存済みに追加 → 押せなくなる
            page.btn_play.setFocus()
            _tap(page, Qt.Key_D, 10)
            self.assertTrue(page.btn_back.hasFocus())
            _tap(page, Qt.Key_F, 10)
            self.assertEqual(got, ['play', 'add', 'back'])
            self.assertEqual(sounds, ['don', 'ka', 'don', 'ka', 'back'])

    @real_qt_test
    def test_overview_and_playlist_intro(self):
        from PySide6.QtCore import Qt
        from neotja.player.intro import IntroPage
        from neotja.player.playlist_overview import PlaylistOverviewPage
        ov = PlaylistOverviewPage({})
        ov.set_playlist({'title': 'p'}, [(1, 'a', 'Oni', 8, False)])
        got = []
        ov.play_requested.connect(lambda: got.append('play'))
        ov.quit_requested.connect(lambda: got.append('quit'))
        sounds = self._show(ov)
        _tap(ov, Qt.Key_F, 10)
        _tap(ov, Qt.Key_D, 10)
        _tap(ov, Qt.Key_J, 10)
        self.assertEqual(got, ['play', 'quit'])
        self.assertEqual(sounds, ['don', 'ka', 'back'])
        ov.close()

        it = IntroPage({})
        it.course = 'Oni'
        it.set_playlist(1, 2, [('Hard', 5), ('Oni', 8)])
        it.play_requested.connect(lambda: got.append('play'))
        it.quit_requested.connect(lambda: got.append('quit'))
        courses = []
        it.course_changed.connect(courses.append)
        got.clear()
        self._show(it)
        _tap(it, Qt.Key_D, 10)                      # おに
        _tap(it, Qt.Key_D, 10)                      # むずかしい
        _tap(it, Qt.Key_F, 10)
        self.assertEqual(courses, ['Hard'])         # 札へ移ったら選び、叩いたら再生
        self.assertEqual(got, ['play'])
        _tap(it, Qt.Key_K, 10)                      # おに
        _tap(it, Qt.Key_K, 10)                      # 再生する
        _tap(it, Qt.Key_J, 10)
        _tap(it, Qt.Key_K, 10)                      # やめる
        _tap(it, Qt.Key_J, 10)
        self.assertEqual(courses, ['Hard', 'Oni'])
        self.assertEqual(got, ['play', 'play', 'quit'])
        it.set_course('Hard', 5)
        it.btn_play.setFocus()
        _tap(it, Qt.Key_D, 10)                      # 選んでいる札へ入る(変えない)
        self.assertTrue(it._pl_cards['Hard'].hasFocus())
        self.assertEqual(courses, ['Hard', 'Oni'])

    @real_qt_test
    def test_play_panel(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QPushButton, QWidget
        from neotja.player.playlist_view import PlaylistPlayPanel
        top = QWidget()
        anchor = QPushButton('x', top)
        self._show(top)
        pn = PlaylistPlayPanel(5, parent=top)
        got, sounds = [], []
        pn.started.connect(got.append)
        pn.closed.connect(lambda: got.append('closed'))
        pn.sound_requested.connect(sounds.append)
        pn.open_at(anchor)
        self.assertTrue(pn.btn_start.hasFocus())
        for _ in range(20):                         # 上へ、範囲の最後まで
            if pn.sp_to.hasFocus():
                break
            _tap(top, Qt.Key_D, 5)
        self.assertTrue(pn.sp_to.hasFocus())
        _tap(top, Qt.Key_F, 5)
        _tap(top, Qt.Key_D, 5)
        _tap(top, Qt.Key_D, 5)
        _tap(top, Qt.Key_F, 5)
        self.assertEqual(pn.sp_to.value(), 3)
        _tap(top, Qt.Key_K, 5)
        _tap(top, Qt.Key_K, 5)
        self.assertTrue(pn.btn_auto.hasFocus())
        _tap(top, Qt.Key_J, 5)
        self.assertTrue(pn.auto)
        _tap(top, Qt.Key_K, 5)
        self.assertTrue(pn.sp_wait.hasFocus())      # 自動のときだけ止まる
        pn.cb_quality.setFocus()
        q = pn.cb_quality.currentIndex()
        _tap(top, Qt.Key_F, 5)
        _tap(top, Qt.Key_D if q else Qt.Key_K, 5)
        self.assertEqual(pn.cb_quality.currentIndex(), q - 1 if q else 1)
        _tap(top, Qt.Key_F, 5)
        _tap(top, Qt.Key_K, 5)
        _tap(top, Qt.Key_F, 5)
        self.assertEqual(got, ['closed', {'start': 0, 'end': 2, 'auto': True, 'wait': 10}])
        pn.open_at(anchor)
        pn.btn_back.setFocus()
        _tap(top, Qt.Key_J, 5)
        self.assertFalse(pn.isVisible())

    @real_qt_test
    def test_playlist_edit_with_pad(self):
        """編集: 移動・外す・難易度・やめる。保存と番号もそろう。"""
        from PySide6.QtCore import Qt
        from neotja.player import playlists
        with tempfile.TemporaryDirectory() as d:
            paths = [_chart(Path(d) / ('s%d' % i), 's%d' % i, 1) for i in range(13)]
            host, sounds = LibraryPadTests._host(self, d)
            lib = host.library
            st = lib._playlist_store = playlists.PlaylistStore(Path(d) / 'list.json')
            pl = st.create('A', '', None)
            for p in paths:
                st.add_item(pl['id'], str(p), 'Oni')
            lib.show_section('playlist', pl['id'])
            names = lambda: [os.path.basename(i['path'])[:-4] for i in st.get(pl['id'])['items']]
            rows = lib.playlist_song_list.rows
            lib._cursor = lib.btn_pl_edit
            _tap(host, Qt.Key_F)
            self.assertTrue(lib._pl_edit and lib.btn_pl_delete.isVisible())
            self.assertFalse(lib.btn_play_all.isVisible())
            asked = []
            lib.exec_actions = lambda h, a: asked.append([k for k, _t, on in a if on]) or 'move'
            _tap(host, Qt.Key_K)                      # 1曲目
            _tap(host, Qt.Key_J)
            self.assertIs(lib._held, rows()[0])
            for _ in range(11):                       # 途中の「戻る」をまたぐ
                _tap(host, Qt.Key_K)
            self.assertEqual(names()[0], 's0')        # 置くまで保存しない
            _tap(host, Qt.Key_F)
            self.assertIsNone(lib._held)
            self.assertEqual(names()[11], 's0')
            self.assertEqual([r.num.text() for r in rows()], [str(i + 1) for i in range(13)])
            self.assertEqual([os.path.basename(r.path)[:-4] for r in rows()], names())
            before = names()                          # Esc で元の所へ
            _tap(host, Qt.Key_J)
            _tap(host, Qt.Key_D)
            _tap(host, Qt.Key_Escape)
            self.assertEqual([os.path.basename(r.path)[:-4] for r in rows()], before)
            self.assertEqual(names(), before)
            lib.exec_actions = lambda h, a: 'remove'
            _tap(host, Qt.Key_J)
            self.assertNotIn('s0', names())
            self.assertIs(lib._cursor, rows()[11])
            lib.show_section('playlists')
            self.assertFalse(lib._pl_edit)
            host.close()

    @real_qt_test
    def test_playlist_dialog_with_pad(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from neotja.player.playlist_view import PlaylistDialog
        dlg = PlaylistDialog(None, by_pad=True, title='プレイリスト 1')
        dlg.show()
        dlg.activateWindow()
        QTest.qWait(50)
        self.assertIs(dlg.focusWidget(), dlg.btn_ok)
        tap = lambda k: QTest.keyClick(dlg.focusWidget(), k)
        for _ in range(3):
            tap(Qt.Key_D)
        self.assertIs(dlg.focusWidget(), dlg.ed_title)
        self.assertEqual(dlg.ed_title.text(), 'プレイリスト 1')
        tap(Qt.Key_F)                                 # 書き始める
        QTest.keyClicks(dlg.ed_title, 'dfjk')
        self.assertEqual(dlg.ed_title.text(), 'dfjk')
        tap(Qt.Key_Escape)                            # 欄を選んだところへ
        self.assertTrue(dlg.isVisible())
        tap(Qt.Key_D)
        self.assertIs(dlg.focusWidget(), dlg.btn_cancel)
        tap(Qt.Key_D)
        tap(Qt.Key_J)
        self.assertEqual(dlg.result(), 1)
        dlg.deleteLater()

    @real_qt_test
    def test_small_dialogs(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from neotja.player.calibration_dialog import CalibrationResultDialog
        from neotja.player.library_view import ConfirmDialog
        from neotja.player.playlist_view import CoursePicker
        dlg = CalibrationResultDialog(0, 12, 12.0, 30, 8.0)
        self._show(dlg)
        QTest.keyClick(dlg.btn_ok, Qt.Key_F)        # 叩き終わりの1打
        self.assertTrue(dlg.isVisible())
        QTest.qWait(1000)
        dlg.btn_ok.setFocus()
        _tap(dlg, Qt.Key_D, 5)
        self.assertTrue(dlg.btn_cancel.hasFocus())
        _tap(dlg, Qt.Key_F, 5)
        self.assertEqual(dlg.result(), 0)
        self.assertFalse(dlg.isVisible())
        c = ConfirmDialog('削除', '削除')
        self._show(c)
        c.btn_cancel.setFocus()
        _tap(c, Qt.Key_D, 5)
        _tap(c, Qt.Key_J, 5)
        self.assertEqual(c.result(), 1)
        for keys, res, course in (('DF', 1, 'Hard'), ('DDF', 0, 'Hard'), ('DDKF', 1, 'Hard')):
            p = CoursePicker('t', [('Hard', 5), ('Oni', 8)], 'Oni')
            self._show(p)
            for k in keys:
                _tap(p, getattr(Qt, 'Key_' + k), 5)
            self.assertEqual((p.result(), p.course), (res, course), keys)
            self.assertFalse(p.isVisible())

    @real_qt_test
    def test_launcher(self):
        from PySide6.QtCore import Qt
        from neotja.start_screen import StartScreen
        with tempfile.TemporaryDirectory() as d:
            _chart(Path(d) / 's', 's', 1)
            tja = str(next(Path(d).rglob('*.tja')))
            sc = StartScreen()
            sc.set_recent([tja])
            got = []
            sc.player_requested.connect(lambda: got.append('player'))
            sc.recent_activated.connect(got.append)
            sounds = self._show(sc)
            _tap(sc, Qt.Key_F, 5)                   # まず Player を選ぶだけ
            self.assertTrue(sc.btn_player.hasFocus())
            self.assertEqual(got, [])
            _tap(sc, Qt.Key_F, 5)
            _tap(sc, Qt.Key_D, 5)
            self.assertTrue(sc.btn_reveal.hasFocus())
            _tap(sc, Qt.Key_J, 5)
            sc.btn_open.setFocus()
            _tap(sc, Qt.Key_K, 5)
            _tap(sc, Qt.Key_J, 5)
            self.assertEqual(got, ['player', tja])
            self.assertEqual(sounds, ['ka', 'don', 'ka', 'don', 'ka', 'don'])
            sc.set_player_locked(True)
            self.assertNotIn(sc.btn_player, sc._pad_items())


class DifficultyPadTests(unittest.TestCase):
    @real_qt_test
    def test_difficulty_and_settings(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from neotja.player.difficulty import DifficultyPage
        with tempfile.TemporaryDirectory() as d:
            _chart(Path(d) / 's', 's', 1)
            tja = next(Path(d).rglob('*.tja'))
            cfg = {}
            page = DifficultyPage(cfg, lambda: None)
            page.resize(1280, 720)
            page.set_song(str(tja))
            page.show()
            page.activateWindow()
            page.setFocus()
            got, sounds = [], []
            page.back_requested.connect(lambda: got.append('back'))
            page.play_requested.connect(lambda *_: got.append('play'))
            page.record_requested.connect(lambda *_: got.append('record'))
            page.settings.calibrate_requested.connect(lambda: got.append('calib'))
            page.sound_requested.connect(sounds.append)
            _tap(page, Qt.Key_F)
            self.assertEqual(got, ['play'])
            _tap(page, Qt.Key_D, 10)                  # 左の端から反対の端へ
            self.assertTrue(page.btn_record.hasFocus())
            _tap(page, Qt.Key_J)
            for _ in range(3):
                _tap(page, Qt.Key_D, 10)
            self.assertTrue(page.btn_back.hasFocus())
            _tap(page, Qt.Key_J)
            self.assertEqual(got, ['play', 'record', 'back'])
            _tap(page, Qt.Key_K)
            self.assertTrue(page.btn_options.hasFocus())
            _tap(page, Qt.Key_F)
            op = page.options
            self.assertTrue(op.isVisible())
            _tap(page, Qt.Key_J)                      # 一番上がオート
            self.assertEqual(op.items[0].text, 'オート')
            self.assertIs(cfg['player_auto'], False)
            _tap(page, Qt.Key_F1)                     # 板を出していても F1 で切り替わる
            self.assertIs(cfg['player_auto'], True)
            self.assertEqual(op.items[0].index, 1)
            _tap(page, Qt.Key_K)
            _tap(page, Qt.Key_F)                      # はやさ: 決めてから D・K で変える
            _tap(page, Qt.Key_K)
            _tap(page, Qt.Key_K)
            self.assertEqual(cfg['player_opt_speed'], 1.2)
            _tap(page, Qt.Key_F)
            _tap(page, Qt.Key_D)
            _tap(page, Qt.Key_D)                      # 反対の端の「戻る」
            _tap(page, Qt.Key_J)
            self.assertFalse(op.isVisible())
            self.assertTrue(page.btn_options.hasFocus())
            _tap(page, Qt.Key_F1)                     # 板を開かなくても切り替わる
            self.assertIs(cfg['player_auto'], False)
            _tap(page, Qt.Key_K)
            self.assertTrue(page.btn_settings.hasFocus())
            _tap(page, Qt.Key_F, 300)
            pn = page.settings
            self.assertTrue(page.settings_open())
            self.assertTrue(pn.btn_reload.hasFocus())  # 一番上は再読み込み
            reloads = []
            pn.reload_requested.connect(lambda: reloads.append(1))
            _tap(page, Qt.Key_F)
            self.assertEqual(reloads, [1])
            _tap(page, Qt.Key_K)
            self.assertTrue(pn.groups['view'].hasFocus())
            _tap(page, Qt.Key_J)
            sw = pn.switches['player_show_jacket']
            self.assertTrue(sw.hasFocus())
            self.assertNotIn(pn.steppers['roll_speed'], pn.rows())
            on = sw.isChecked()
            _tap(page, Qt.Key_J)
            self.assertEqual(cfg['player_show_jacket'], not on)
            sw.setFocus()
            _tap(page, Qt.Key_D)
            _tap(page, Qt.Key_F)                      # 「戻る」で分類の一覧へ
            self.assertTrue(pn.groups['view'].hasFocus())
            self.assertEqual(sounds[-1], 'back')
            _tap(page, Qt.Key_K)
            _tap(page, Qt.Key_F)
            st = pn.steppers['roll_speed']
            for _ in range(20):
                if st.hasFocus():
                    break
                _tap(page, Qt.Key_K, 10)
            self.assertTrue(st.hasFocus())
            v = st.value()
            _tap(page, Qt.Key_F)
            self.assertTrue(st.pad_editing)
            _tap(page, Qt.Key_K)
            _tap(page, Qt.Key_K)
            self.assertEqual(st.value(), v + 2)
            self.assertEqual(sounds[-1], 'ka')
            _tap(page, Qt.Key_F)
            self.assertFalse(st.pad_editing)
            _tap(page, Qt.Key_Escape)
            self.assertTrue(pn.isVisible())
            self.assertTrue(pn.groups['play'].hasFocus())
            pn.btn_reload.setFocus()
            _tap(page, Qt.Key_D)
            self.assertTrue(pn.btn_close.hasFocus())
            _tap(page, Qt.Key_J, 350)
            self.assertFalse(pn.isVisible())
            self.assertEqual(got, ['play', 'record', 'back'])
            page.deleteLater()


if __name__ == '__main__':
    unittest.main()
