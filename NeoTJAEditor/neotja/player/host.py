"""NeoTJAPlayer の入れ物(v15.5〜)。

ランチャーの「Player を起動」で MainWindow の中央(central_stack)へ差し込む
1ページ。別の窓・別のプロセスにはしない(利用者の確定 — Editor と同じ
NeoTJAEditor.exe に同居させる)。

上の段に「戻る」とワードマーク、その下に画面を重ねる(QStackedWidget)。
選曲(LibraryView)で曲が選ばれたら song_chosen を出し、難易度選択
(DifficultyPage)へ進む。難易度選択は窓いっぱいに背景を見せるので、
そのあいだは上の段を隠す(戻る・設定は難易度選択が自分で持つ)。

設定は MainWindow の config_data と保存の口(save_cb)をそのまま借りる。
自分で別の辞書を持つと、Editor が丸ごと書くたびに Player の値が消えるため。
"""

import os
import time

from PySide6.QtCore import Qt, Signal, QPointF, QRectF, QTimer, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from neotja.player.difficulty import DifficultyPage
from neotja.player.intro import IntroPage, IntroSequence
from neotja.player.opened import OpenedPage
from neotja.player.play_page import PlayPage
from neotja.player import score_store
from neotja.player.results import ResultsPage
from neotja.player.transitions import SLIDE_MS, FadeStack, cancel_slide
from neotja.player.library_view import LibraryView, library_qss
from neotja.start_screen import StartScreen, dropped_tja_path, wordmark_family
from neotja.theme import COLORS, glass_colors
from neotja.theme import with_alpha as _c, rgba as _rgba

#: 黒を挟む切り替え(再生・結果へ)の長さ(ms)。
BLACK_MS = 220


class PlayerHost(QWidget):
    back_requested = Signal()
    #: 設定の「ウィンドウモード」を変えた(窓は MainWindow が持つ)。
    window_mode_changed = Signal()
    song_chosen = Signal(str)
    #: 段位を始めた(dan.Dan)。
    dan_started = Signal(object)
    play_requested = Signal(str, str)     # (tja, コースキー)
    record_requested = Signal(str, str)
    #: 通常プレイで譜面が終わりまで流れた(tja, コースキー)。結果画面の入口。
    play_finished = Signal(str, str)
    #: 再生画面へ入るところ(窓を 16:9 に1回合わせる合図。MainWindow が受ける)。
    play_entering = Signal()

    #: 譜面の終わりを見張る間合い(ms)。
    FINISH_POLL_MS = 100
    #: 選曲で行を選んでから試聴を始めるまでの間(ms)。続けて押したら最後の曲だけ。
    SELECT_PREVIEW_DELAY_MS = 150

    def __init__(self, config_data, save_cb, parent=None, audio_provider=None,
                 editor_audio_cb=None):
        super().__init__(parent)
        self.setObjectName("playerHost")
        #: Player で音量を変えたとき、Editor の音声エンジンと欄へ当て直す口
        #: (MainWindow から。操作音は Editor のエンジンで鳴るので、すぐ要る)。
        self._editor_audio_cb = editor_audio_cb
        # 操作音。鳴らす道は呼び出し側(MainWindow)の音声エンジンを借りる
        # (neotja/player/ui_sound.py の説明)。
        from neotja.player.ui_sound import UiSounds
        self._editor_audio = audio_provider
        #: 排他モードで鳴らしているあいだは、操作音も Player の音声エンジンから
        #: (機器を1つの流れだけが掴むので、Editor のエンジンは手放してある)。
        self._exclusive_on = False
        self.sounds = UiSounds(self._sound_engine, config_data)
        self.setAcceptDrops(True)
        self.cfg = config_data
        self._save_cb = save_cb
        self._art_dialog = None
        self._art_pending = None
        self._demo_video = None
        #: 再生画面の背景・ジャケット(backdrop.ChartBackdrop)。再生中だけ。
        self._backdrop = None
        self._shutting_down = False
        self.current_song = ""

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        top = QWidget()
        self.top_bar = top
        top.setObjectName("playerTop")
        top.setAttribute(Qt.WA_StyledBackground)
        th = QHBoxLayout(top)
        th.setContentsMargins(16, 12, 28, 10)
        th.setSpacing(14)
        self.lbl_name = QLabel()
        self.lbl_name.setObjectName("playerName")
        self.lbl_name.setTextFormat(Qt.RichText)
        th.addWidget(self.lbl_name, 0, Qt.AlignVCenter)
        th.addStretch(1)
        v.addWidget(top)
        rule = QFrame()
        self.top_rule = rule
        rule.setObjectName("playerRule")
        rule.setFixedHeight(1)
        v.addWidget(rule)

        # 画面の切り替えはフェードで(transitions.FadeStack)。
        self.body = FadeStack()
        self.body.set_canvas(self)      # 上の帯も一緒に切り替える
        from neotja.player.play_warm import PlayWarm
        self._play_warm = PlayWarm(self)        # 演奏画面の最初の1枚の支度
        self._warm_timer = QTimer(self)
        self._warm_timer.setSingleShot(True)
        self._warm_timer.setInterval(SLIDE_MS + 60)
        self._warm_timer.timeout.connect(self._warm_core)
        self._warm_next = QTimer(self)          # 支度の2つ目から
        self._warm_next.setSingleShot(True)
        self._warm_next.timeout.connect(self._warm_core)
        v.addWidget(self.body, 1)
        # 入口(やることを選ぶ画面)。
        from neotja.player.home import HomePage
        self.home = HomePage(config_data)
        self.home.chosen.connect(self._on_home)
        self.home.sound_requested.connect(self.sounds.play)
        self.body.addWidget(self.home)
        #: 開いた曲の画面・判定の調整を、入口から始めたか(戻る先)。
        self._opened_from_home = False
        self.library = LibraryView(config_data, save_cb)
        self.library.home_requested.connect(self.show_home)
        th.addWidget(self.library.search_box, 0, Qt.AlignVCenter)
        #: 上の帯の右の字(段位のまとまりの名前)。
        self.lbl_page = QLabel()
        self.lbl_page.setTextFormat(Qt.PlainText)
        self.lbl_page.hide()
        th.addWidget(self.lbl_page, 0, Qt.AlignVCenter)
        # 段位を選ぶ画面。
        from neotja.player.dan_page import DanPage
        self.dan_page = DanPage(config_data)
        self.dan_page.sound_requested.connect(self.sounds.play)
        self.dan_page.back_requested.connect(self._dan_back)
        self.dan_page.chosen.connect(self._open_dan_menu)
        self.library.dan_set_opened.connect(self.show_dans)
        self.body.addWidget(self.dan_page)
        # 段位の成績(合格の印・自己ベストの控えと、その画面)。
        from neotja.player.dan_make_page import DanMakePage
        self.dan_make = DanMakePage(config_data)
        self.dan_make.sound_requested.connect(self.sounds.play)
        self.dan_make.song_requested.connect(self._pick_dan_song)
        self.dan_make.picked.connect(self._on_dan_make)
        self.dan_page.make_requested.connect(self.make_dan)
        self.dan_page.export_requested.connect(
            lambda: self._ask_export(self._dan_set.dans, self._dan_set.name))
        self.library.dan_song_picked.connect(self._on_dan_song)
        self.body.addWidget(self.dan_make)

        from neotja.player.dan_records import DanRecords
        from neotja.player.dan_result import DanResultPage
        self.dan_records = DanRecords()
        self.dan_page.record_of = lambda dan: self.dan_records.get(dan)
        self.dan_result = DanResultPage(config_data)
        self.dan_result.sound_requested.connect(self.sounds.play)
        self.dan_result.retry_requested.connect(self._dan_retry)
        self.dan_result.back_requested.connect(self._leave_dan)
        self.body.addWidget(self.dan_result)
        self.library.song_chosen.connect(self._on_song_chosen)
        # 1回目の押下は選ぶだけで、その曲の DEMOSTART から試聴する(少し待って
        # から。連打で何曲も読みにいかない)。
        self.library.song_selected.connect(self._on_song_selected)
        self._select_timer = QTimer(self)
        self._select_timer.setSingleShot(True)
        self._select_timer.setInterval(self.SELECT_PREVIEW_DELAY_MS)
        self._select_timer.timeout.connect(self._start_selected_preview)
        self._select_path = str()
        self.library.sound_requested.connect(self.sounds.play)
        self.library.jump_seconds = lambda: self.sounds.seconds("jump")
        self.library.record_finished.connect(self._on_list_recorded)
        self.library.dan_recording = lambda: self._dan_rec is not None
        self.library.file_opened.connect(self.show_opened)
        self.library.list_switched.connect(self._on_list_switched)
        self.library.preview_toggled.connect(self._on_preview_toggled)
        self.body.addWidget(self.library)
        # 「TJAを開く」(選ぶ・落とす)のあとの、その曲の画面。
        self.opened = OpenedPage(config_data)
        self.opened.sound_requested.connect(self.sounds.play)
        self.opened.back_requested.connect(self._opened_back)
        self.opened.add_requested.connect(self._opened_add)
        self.opened.play_requested.connect(self._opened_play)
        self.body.addWidget(self.opened)
        self.difficulty = DifficultyPage(config_data, save_cb)
        self.difficulty.back_requested.connect(self.show_library)
        self.difficulty.sound_requested.connect(self.sounds.play)
        self.difficulty.play_requested.connect(self._on_play)
        self.difficulty.record_requested.connect(self._on_record)
        self.difficulty.art_requested.connect(self._on_art)
        self.difficulty.settings.calibrate_requested.connect(self._on_calibrate)
        #: 判定の自動調整中なら、戻る先 (path, course)。
        self._calib = None
        self.difficulty.settings.changed.connect(self._on_demo_setting)
        self.difficulty.settings.changed.connect(self._on_exclusive_setting)
        # 入口の設定。保存の道は難易度選択のものと同じ。
        hs = self.home.settings
        hs.changed.connect(self._on_home_setting)
        hs.changed.connect(self._on_exclusive_setting)
        hs.number_changed.connect(self.difficulty._on_number_setting)
        hs.calibrate_requested.connect(self._on_calibrate)
        hs.volume_changed.connect(self.set_audio_level)
        # F1 の設定(入口・難易度選択・演奏中のほかの画面)。
        from neotja.player.settings_drawer import SettingsDrawer
        self.drawer = SettingsDrawer(config_data, self.body)
        self.drawer.sound_requested.connect(self.sounds.play)
        dp = self.drawer.panel
        dp.changed.connect(self._on_home_setting)
        dp.changed.connect(self._on_exclusive_setting)
        dp.number_changed.connect(self.difficulty._on_number_setting)
        dp.calibrate_requested.connect(self._on_calibrate)
        dp.volume_changed.connect(self.set_audio_level)
        dp.plate_requested.connect(self._on_plate_setting)
        dp.plate_cleared.connect(self._on_plate_cleared)
        self.drawer.closed.connect(self._focus_after_drawer)
        # 段位パネルの画像が無いときの警告。
        from neotja.player.dan_menu import DanMenu
        self.dan_menu = DanMenu(self.body)
        self.dan_menu.sound_requested.connect(self.sounds.play)
        # 段位の演奏オプション(難易度選択と同じ設定)。閉じたら演奏の板へ戻る。
        from neotja.player.option_panel import OptionPanel
        self.dan_options = OptionPanel(self.dan_page)
        self.dan_options.sound_requested.connect(self.sounds.play)
        self.dan_options.changed.connect(self.difficulty._on_option)
        self.dan_options.closed.connect(
            lambda: self.dan_page.current() and self._open_dan_menu(self.dan_page.current(), 2))
        from neotja.player.dan_plate import PlateWarning
        self.plate_warning = PlateWarning(self.body)
        self.plate_warning.sound_requested.connect(self.sounds.play)
        self.plate_warning.picked.connect(self._on_plate_warning)
        for pn in (self.difficulty.settings, hs, dp):
            pn.reload_requested.connect(lambda p=pn: self.reload_songs(p))
            pn.keys_requested.connect(lambda p=pn: self.open_keys(p))
        # キー設定(どの設定の板からも、同じ画面を上に重ねる)。
        from neotja.player.key_page import KeyPage
        self.key_page = KeyPage(config_data, self.body)
        self.key_page.sound_requested.connect(self.sounds.play)
        self.key_page.changed.connect(self._on_keys)
        self.key_page.closed.connect(self._on_keys_closed)
        # 前に読んだときから変わった TJA と、その一覧。
        from neotja.player.reload_notice import ChangeTracker, ReloadNotice
        self.changes = ChangeTracker(self._song_roots, self._single_songs, self)
        self.changes.found.connect(self._on_changes)
        self.library.folder_added.connect(self.changes.remember)
        self.notice = ReloadNotice(self.body)
        self.notice.sound_requested.connect(self.sounds.play)
        self._changed = []
        self._reload_panel = None
        self._reload_timer = QTimer(self)
        self._reload_timer.setInterval(60)
        self._reload_timer.timeout.connect(self._reload_poll)
        #: 試聴を鳴らす係(PlayerCore)。初めて難易度選択を開いたときに作る。
        #: PlayerCore は裏に PreviewDock(音声エンジン一式)を持つので、
        #: 選曲だけで終わる人にまで音声デバイスを開かせない。
        self._core = None
        self.body.addWidget(self.difficulty)
        # 曲名表示(5 秒・飛ばせない)と再生画面。
        self.intro = IntroPage(config_data)
        self.body.addWidget(self.intro)
        # プレイリストの連続再生(曲名表示の右の板から)。
        self.intro.sound_requested.connect(lambda kind: self.sounds.play(kind))
        self.intro.play_requested.connect(self._playlist_play)
        self.intro.quit_requested.connect(self.end_playlist)
        self.intro.course_changed.connect(self._playlist_course_changed)
        self.library.playlist_play_requested.connect(
            lambda pid, opts: self.start_playlist(pid, **(opts or {})))
        #: 連続再生のいま(None なら普段)。{"pid", "items": [{path, course}], "index"}。
        self._pl_session = None
        # 連続再生の最初のプレイリストの照会画面。
        from neotja.player.playlist_overview import PlaylistOverviewPage
        self.playlist_overview = PlaylistOverviewPage(config_data)
        self.playlist_overview.sound_requested.connect(lambda kind: self.sounds.play(kind))
        self.playlist_overview.play_requested.connect(self._playlist_overview_play)
        self.playlist_overview.quit_requested.connect(self.end_playlist)
        self.body.addWidget(self.playlist_overview)
        self.play_page = PlayPage()
        self.body.addWidget(self.play_page)
        self.play_page.esc_pressed.connect(self.open_pause_menu)
        self.play_page.menu.chosen.connect(self._on_menu)
        self.play_page.menu.sound_requested.connect(self.sounds.play)
        # 結果画面(通常プレイで譜面が終わったとき)。
        #: 自分で叩いた成績の控えと、いまの演奏に効いているオプションの印。
        self.scores = score_store.ScoreStore()
        self.library.stage.best_of = self.difficulty.best_of = self.scores.best
        self._play_icons = []
        self.results = ResultsPage(config_data)
        self.body.addWidget(self.results)
        self.results.sound_requested.connect(self.sounds.play)
        self.results.retry_requested.connect(self._on_results_retry)
        self.results.library_requested.connect(self._on_results_library)
        # 配信リクエスト(F2・入口の札)。
        from neotja.player.requests import Requests
        self.requests = Requests(self)
        #: 結果画面に出している曲 (tja, コースキー)。
        self._result_ctx = None
        #: いま進んでいる曲名表示の段取り(IntroSequence)。無ければ None。
        self._seq = None
        #: 再生画面で流している曲 (tja, コースキー)。流していなければ None。
        self._play_ctx = None
        #: 再生画面のモード。"normal"(通常プレイ)/ "detail"(詳細モード)。
        self.play_mode = "normal"
        self._finish_timer = QTimer(self)
        self._finish_timer.setInterval(self.FINISH_POLL_MS)
        self._finish_timer.timeout.connect(self._check_finished)

        # 音量(全体・曲・効果音)。入口の設定・難易度設定・途中メニューの3か所
        # から同じ値を変える。保存は動かし終わってからまとめて1回。
        self.difficulty.settings.volume_changed.connect(self.set_audio_level)
        self.play_page.menu.volume.changed.connect(self.set_audio_level)
        self._volume_save = QTimer(self)
        self._volume_save.setSingleShot(True)
        self._volume_save.setInterval(400)
        self._volume_save.timeout.connect(self._flush_volume_save)
        self._sync_volume_widgets()

        self.refresh_theme()

    # ------------------------------------------------------------------
    def on_shown(self):
        """ランチャーから入ったとき。入口の画面へ。"""
        # Editor 側で変えた音量を、こちらの欄にも出す。
        self._sync_volume_widgets()
        self._leaving = False
        self.sync_exclusive()
        self.sounds.preload()
        self.library.prepare()
        # 音声のコールバックが GUI の描画に待たされないように(core の説明)。
        from neotja.player.core import audio_friendly_gil
        audio_friendly_gil(True)
        self.home.reset()
        self._set_page(self.home)
        self.home.setFocus(Qt.OtherFocusReason)
        self.changes.remember()
        # 試聴の係(音声エンジン一式)は、選曲が出てから裏で用意しておく
        # (起動時には作らない。最初の1曲を押したときに待たせないため)。
        # 入ってくる動きが終わってから(支度は GUI を 1 秒近くふさぐ)。
        self._warm_timer.start()

    # ------------------------------------------------------------------
    # 入口
    def _on_home(self, kind):
        if kind == "back":
            self.back_requested.emit()
        elif kind == "open":
            self.library.open_file()
        elif kind == "requests":
            self.requests.panel.open_panel(sound=False)
        else:
            self.enter_section(kind, fade="cross")

    def enter_section(self, kind=None, fade=None):
        """選曲へ。kind は recent / saved / playlists / folder。None なら
        履歴があれば最近開いた譜面、無ければ TJA を開く。"""
        self.home.close_settings()
        lib = self.library
        if kind is None:
            lib.show_default()
        elif kind != "folder":
            lib.show_section(kind)
        self._set_page(lib, fade=fade)
        if kind == "folder":
            lib.show_folders()
        else:
            lib.focus_list()

    def show_home(self):
        """選曲の「戻る」。試聴を止めて入口へ。"""
        self.stop_preview()
        self.library.set_preview_playing(False)
        self._set_page(self.home, fade="cross",
                       done=lambda: self.home.setFocus(Qt.OtherFocusReason))

    def show_dans(self, dan_set):
        """段位を選ぶ画面へ。"""
        self.stop_preview()
        self.library.set_preview_playing(False)
        from neotja.player import dan_make
        self._dan_set, self._dan_trial = dan_set, False
        self.dan_page.set_dans(dan_set, own=dan_make.is_own(dan_set.path))
        self.lbl_page.setText(dan_set.name)
        self._set_page(self.dan_page, fade="cross",
                       done=lambda: self.dan_page.setFocus(Qt.OtherFocusReason))

    def _dan_back(self):
        """段位を選ぶ画面の「戻る」。段位のまとまりの一覧へ。"""
        self.library.show_section("dans")
        self._set_page(self.library, fade="cross", done=self.library.focus_list)

    def _open_dan_menu(self, dan, index=0):
        """段位を決めた。演奏するか、オプションを変えるかを聞く。"""
        from neotja.player import dan_plate, play_options
        self.dan_menu.open("%sを演奏します" % dan_plate.name_of(dan),
                           [("play", "演奏する"), ("options", "演奏オプション"), ("other", "その他")],
                           lambda key: self._on_dan_menu(key, dan), self.dan_page, index=index,
                           back="演奏しない", back_at=1, badges=play_options.icons(self.cfg))

    def _open_dan_options(self):
        from neotja.player import play_options as po
        from neotja.player.option_panel import Item
        self.dan_options.open("演奏オプション", [
            Item(key, name, values, next(i for i, v in enumerate(values)
                                         if v[0] == po.value(self.cfg, key)))
            for key, name, values, _d in po.ITEMS])

    def _open_dan_other(self, dan):
        """録画・編集・書き出し・削除。"""
        from neotja.player import dan_make, dan_plate
        rec = "録画" if self._dan_rec is None else "録画を中止"
        items = [("record", rec), ("edit", "編集"), ("export", "書き出し")]
        if dan_make.is_own(dan.path):
            items.append(("delete", "削除"))
        self.dan_menu.open(dan_plate.name_of(dan), items,
                           lambda key: self._on_dan_menu(key, dan), self.dan_page)

    def _on_dan_menu(self, key, dan):
        from neotja.player import dan_plate
        name = dan_plate.name_of(dan)
        if key == "play":
            self._on_dan_chosen(dan)
        elif key == "options":
            self._open_dan_options()
        elif key == "other":
            self._open_dan_other(dan)
        elif key == "record":
            self._ask_dan_record(dan)
        elif key == "edit":
            self.edit_dan(dan)
        elif key == "export":
            self._ask_export([dan], dan.caption or name)
        elif key == "delete":
            self.dan_menu.open("%s を削除しますか？" % name, [("yes", "削除")],
                               lambda _k: self._delete_dan(dan), self.dan_page, index=1)

    def _delete_dan(self, dan):
        """自分で作った段位をごみ箱へ。"""
        from neotja.player import dan_make, dan_plate
        if self._core is not None:
            self._core.stop_audio()
        if not dan_make.trash(os.path.dirname(dan.path)):
            self.sounds.play("error")
            self._dan_toast(self.dan_page, "削除できませんでした")
            return
        at = self.dan_page.index
        self.show_dans(dan_make.pack_set(self._dan_set.path))
        self.dan_page.select(at)
        self.library.find_dans()
        self._dan_toast(self.dan_page, "%s をごみ箱へ移しました" % dan_plate.name_of(dan))

    #: 段位を録画している係(dan_record.DanRecorder)。
    _dan_rec = None

    def _ask_dan_record(self, dan):
        """画質を選んで録画を始める。録画中なら中止。"""
        from neotja.dialogs.record_dialog import DEFAULT_QUALITY, QUALITY_PRESETS
        if self._dan_rec is not None:
            self._dan_rec.cancel()
            return
        if self.library.playlist_recording():
            self.sounds.play("error")
            self._dan_toast(self.dan_page, "プレイリストの録画が終わってから録画できます")
            return
        self.dan_menu.open("録画", [(str(i), q[0]) for i, q in enumerate(QUALITY_PRESETS)],
                           lambda i: self._with_plate(
                               dan, lambda: self.record_dan(dan, QUALITY_PRESETS[int(i)][1])),
                           self.dan_page, index=DEFAULT_QUALITY)

    def record_dan(self, dan, quality):
        """段位を1本の動画にする。置き場所は ユーザーデータ/録画/<段位道場の名前>。"""
        from neotja import recorder
        from neotja.player import dan_plate, playlist_record
        from neotja.player.dan_record import DanRecorder
        if self._dan_rec is not None:
            return
        title, name = self._dan_set.name, dan_plate.name_of(dan)
        out = playlist_record.unique_path(os.path.join(
            playlist_record.playlist_out_dir(title), recorder.safe_file_stem(name, "段位") + ".mp4"))
        rec = self._dan_rec = DanRecorder(
            self.cfg, dan, dan_plate.find(self.cfg, dan), title, out, dans=list(self._dan_set.dans),
            record_of=self.dan_records.get, quality=quality, parent=self)
        rec.busy = lambda: self.body.currentWidget() is self.play_page
        rec.progress.connect(self.dan_page.set_recording)
        rec.finished.connect(lambda r: self._on_dan_recorded(name, r))
        self.dan_page.set_recording(0.0)
        rec.start()

    def _on_dan_recorded(self, name, result):
        rec, self._dan_rec = self._dan_rec, None
        if rec is not None:
            rec.deleteLater()
        if self._shutting_down:
            return
        self.dan_page.set_recording(None)
        path = result["combined"]
        if path and self.body.currentWidget() is self.dan_page and not self.dan_menu.isVisible():
            from neotja import notify
            notify.tell_if_away(self.window(), "NeoTJAPlayer", "「%s」の録画が終わりました" % name)
            self.sounds.play("pom")
            self.dan_menu.open("録画しました", [("play", "再生"), ("open", "フォルダを開く")],
                               lambda k: self.open_folder(
                                   path if k == "play" else os.path.dirname(path)), self.dan_page)
        else:
            self._on_list_recorded(name, result)

    #: 書き出している係(dan_menu.Exporter)。
    _exporter = None

    def _ask_export(self, dans, name):
        """書き出す形を選ぶ。"""
        self.dan_menu.open("書き出し", [("tnde", "TNDE"), ("anasoko", "Anasoko")],
                           lambda form: self._export_dans(dans, name, form), self.dan_page)

    def _export_dans(self, dans, name, form):
        from neotja.player.dan_menu import Exporter
        if self._exporter is not None:
            self.sounds.play("error")
            return
        self._dan_toast(self.dan_page, "書き出しています")
        w = self._exporter = Exporter(dans, name, form, self)
        w.done.connect(self._on_exported)
        w.finished.connect(self._export_over)
        w.start()

    def _export_over(self):
        w, self._exporter = self._exporter, None
        if w is not None:
            w.deleteLater()

    def _on_exported(self, path, why):
        if self._shutting_down:
            return
        page = self.body.currentWidget()
        if not path:
            self.sounds.play("error")
            self._dan_toast(page, why)
        elif page is self.dan_page and not self.dan_menu.isVisible():
            self.dan_menu.open("書き出しました", [("open", "フォルダを開く")],
                               lambda _k: self.open_folder(os.path.dirname(path)), page)
        else:
            self._dan_toast(page, "%s を書き出しました" % os.path.basename(path))

    @staticmethod
    def open_folder(path):
        try:
            os.startfile(path)      # noqa: S606
        except OSError:
            pass

    def _on_dan_chosen(self, dan):
        """段位を始める。"""
        self._with_plate(dan, lambda: self.start_dan(dan))

    #: 札の知らせのあとにすること。
    _plate_then = None

    def _with_plate(self, dan, then):
        """then() をする。札の画像が無ければ、その前に知らせる。"""
        from neotja.player import dan_plate
        if dan_plate.find(self.cfg, dan):
            then()
        else:
            self._plate_then = then
            self.plate_warning.open_for(dan)

    def _on_plate_warning(self, kind):
        dan = self.dan_page.current()
        if kind == "pick":
            got = self._pick_plate(dan)
            if got is None:         # 取り消し
                return
            if not got:
                self.plate_warning.open_for(dan, broken=True)
                return
            self.plate_warning.close_warning()
        then, self._plate_then = self._plate_then, None
        if then is not None:
            then()

    # --- 段位を作る ---------------------------------------------------------
    #: 開いている段位のまとまり / 作っている段位を入れるパック("" = 保存するときに
    #: 新しく作る) / 選んでいる曲の番目 / 試しに演奏しているか。
    _dan_set = None
    _dan_pack = ""
    _dan_song = 0
    _dan_trial = False

    def make_dan(self):
        """開いているパックに、新しい段位を作る。"""
        from neotja.player import dan_make
        from neotja.player.dan import RANKS
        last = max((RANKS.index(d.title) for d in self._dan_set.dans if d.title in RANKS),
                   default=RANKS.index("十段") - 1)
        self._show_dan_make(dan_make.Draft(rank=RANKS[min(last + 1, len(RANKS) - 1)]))

    def edit_dan(self, dan):
        """できている段位を直す。ほかの所にある段位は、保存すると自分のパックに入る。"""
        from neotja.player import dan_make, dan_plate
        from neotja.player.dan import DanError
        try:
            draft = dan_make.draft_of(dan)
        except DanError as exc:
            self._dan_toast(self.dan_page, str(exc))
            return
        draft.plate = dan_plate.find(self.cfg, dan)
        self._show_dan_make(draft)

    def _show_dan_make(self, draft):
        from neotja.player import dan_make
        path = self._dan_set.path if self._dan_set is not None else ""
        self._dan_pack = path if path and dan_make.is_own(path) else ""
        self.dan_make.set_draft(draft)
        self._back_to_make()

    def _back_to_make(self, fade="cross", dark=None):
        self.lbl_page.setText(self._dan_set.name if self._dan_set is not None else "")
        self._set_page(self.dan_make, fade=fade, dark=dark,
                       done=lambda: self.dan_make.setFocus(Qt.OtherFocusReason))

    def _dan_toast(self, page, text):
        from neotja.player.playlist_view import Toast
        t = getattr(page, "toast", None)
        if t is None:
            t = page.toast = Toast(page)
        t.show_message(text)

    def _pick_dan_song(self, i):
        self._dan_song = i
        self._set_page(self.library, fade="cross")
        self.library.begin_dan_pick("%d曲目" % (i + 1))

    def _on_dan_song(self, path, course):
        """曲が決まった(やめたら path は "")。"""
        from neotja.player import dan_make
        from neotja.player.dan import DanError
        self.stop_preview()
        draft, i, error = self.dan_make.draft, self._dan_song, ""
        if path:
            try:
                song = dan_make.song_from(path, course)
                song.hidden = bool(draft.songs[i] and draft.songs[i].hidden)
                draft.songs[i] = song
            except (DanError, OSError) as exc:
                error = str(exc)
        if path and not error:          # 次に選ぶ曲へ進めておく
            self.dan_make.go_to(("song", next(
                (k for k, s in enumerate(draft.songs) if s is None), i)))
        self._back_to_make()
        if error:
            self.sounds.play("error")
            self._dan_toast(self.dan_make, error)

    def _on_dan_make(self, kind):
        """作る画面の下のボタン。"""
        from neotja.player import dan_make
        from neotja.player.dan import DanError
        page = self.dan_make
        draft = page.draft
        if kind == "plate":
            self._pick_make_plate()
            return
        if kind == "cancel":
            self.show_dans(self._dan_set)
            return
        try:
            dan_make.check(draft)
            if kind == "try":
                self._dan_trial = True
                self.start_dan(draft.dan())
                if self._dan is None:
                    self._dan_trial = False
                return
            if self._core is not None:
                self._core.stop_audio()
            pack = self._dan_pack or dan_make.create_pack(self._dan_set.name)
            draft.path = dan_make.save(draft, pack)
        except (DanError, OSError) as exc:
            self.sounds.play("error")
            lack = next((i for i, s in enumerate(draft.songs) if s is None), None)
            if lack is not None:
                page.go_to(("song", lack))
            self._dan_toast(page, str(exc) if isinstance(exc, DanError)
                            else "保存できませんでした: %s" % (exc.strerror or exc))
            return
        page.mark_saved()
        self._dan_pack = pack
        dan_set = dan_make.pack_set(pack)
        self.show_dans(dan_set)
        at = next((i for i, d in enumerate(dan_set.dans)
                   if os.path.normcase(d.path) == os.path.normcase(draft.path)), None)
        if at is not None:
            self.dan_page.select(at + 1)
        self.library.find_dans()
        self._dan_toast(self.dan_page, "%s を保存しました" % draft.rank)

    def _pick_make_plate(self):
        from PySide6.QtWidgets import QFileDialog
        from neotja.player import dan_plate
        page = self.dan_make
        was = page.draft.plate
        path, _ = QFileDialog.getOpenFileName(
            self, "「%s」のパネル画像" % page.draft.rank, os.path.dirname(was), dan_plate.FILTER)
        if path and dan_plate.readable(path):
            page.set_plate(os.path.normpath(path))
        elif path:
            self.sounds.play("error")
            self._dan_toast(page, "画像を読み込めませんでした")

    def _dan_plate_of(self, dan):
        from neotja.player import dan_plate
        return self.dan_make.draft.plate if self._dan_trial else dan_plate.find(self.cfg, dan)

    def start_dan(self, dan):
        """段位を始める。1曲目を読んで、黒を挟んで演奏画面へ。"""
        from neotja.player.dan_play import DanSession
        self._abort_sequence()
        core = self._ensure_core()
        core.stop_audio()
        self.dan_started.emit(dan)
        self._dan = DanSession(self, dan, self._dan_plate_of(dan))
        try:
            ok = self._dan.load()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            ok = False
        if not ok:
            self._dan.end()
            self._dan = None
            self.sounds.play("error")
            return
        self.play_page.menu.set_dan_mode(True)
        self._enter_play(dan.path, dan.songs[0].course)

    #: 遊んでいる段位(dan_play.DanSession)。無ければ None。
    _dan = None

    def _leave_dan(self):
        """段位の演奏から、段位を選ぶ画面へ。"""
        end = self._end_dan_play()
        if self._core is not None:
            self._core.stop_audio()
            self.apply_audio_settings()     # 終わりに小さくした音量を戻す
        if self._dan_trial:
            self._dan_trial = False
            self._back_to_make(fade="black", dark=end)
            return
        self.dan_page.refresh()
        self._set_page(self.dan_page, fade="black", dark=end,
                       done=lambda: self.dan_page.setFocus(Qt.OtherFocusReason))

    def _end_dan_play(self):
        """段位の演奏の後片付け。返すのは、画面が真っ黒になってから呼ぶぶん
        (先に呼ぶと、ふつうの演奏の背景が一瞬映る)。"""
        ses, self._dan = self._dan, None
        if ses is not None:
            ses.stop()
            self.play_page.menu.set_dan_mode(False)
        self._end_play()
        return ses.end if ses is not None else None

    def _show_dan_result(self):
        """段位の演奏が終わった。数をしまって、成績の画面へ。"""
        ses = self._dan
        result = ses.stage.result(self._core.dock.game_screen)
        if self.play_page.pad_cb is None or self._dan_trial:    # オート・試しの結果は残さない
            old, new = None, False
        else:
            old, new = self.dan_records.add(ses.dan, result)
        result.update(best_score=old, new=new)
        self.dan_result.set_result(ses.dan, ses.plate, result)
        end = self._end_dan_play()
        self._core.stop_audio()
        self.apply_audio_settings()             # 終わりに小さくした音量を戻す

        def shown():
            self.dan_result.setFocus(Qt.OtherFocusReason)
            self.dan_result.start()
        self._set_page(self.dan_result, fade="black", done=shown, dark=end)

    def _dan_retry(self):
        self.start_dan(self.dan_result.dan)

    def _pick_plate(self, dan):
        """札の画像を選ばせて覚える。取り消しは None、読めない画像は False。"""
        from PySide6.QtWidgets import QFileDialog
        from neotja.player import dan_plate
        was = dan_plate.chosen(self.cfg, dan)
        start = os.path.dirname(was or dan.path)
        path, _ = QFileDialog.getOpenFileName(
            self, "「%s」のパネル画像" % dan_plate.name_of(dan), start, dan_plate.FILTER)
        if not path:
            return None
        if not dan_plate.readable(path):
            return False
        dan_plate.choose(self.cfg, dan, path)
        self._save_settings()
        return True

    def _save_settings(self):
        try:
            self._save_cb()
        except Exception:  # noqa: BLE001
            pass

    def _sync_plate_setting(self):
        """設定の板の「段位設定」を、いま選んでいる段位に合わせる。"""
        from neotja.player import dan_plate
        page = self.body.currentWidget()
        dan = self.dan_page.current() if page is self.dan_page else None
        self.drawer.panel.set_dan(dan_plate.name_of(dan) if dan else "",
                                  bool(dan and dan_plate.chosen(self.cfg, dan)),
                                  shown=page in (self.dan_page, self.dan_result))

    def _on_plate_setting(self):
        self.sounds.play("don")
        dan = self.dan_page.current()
        if dan is not None and self._pick_plate(dan) is False:
            self.sounds.play("error")
        self._sync_plate_setting()

    def _on_plate_cleared(self):
        from neotja.player import dan_plate
        self.sounds.play("don")
        dan = self.dan_page.current()
        if dan is not None:
            dan_plate.choose(self.cfg, dan, "")
            self._save_settings()
        self._sync_plate_setting()

    def reload_songs(self, panel=None):
        """設定の「曲を再読み込み」。足した曲・書き換えた TJA・差し替えた
        ジャケットを、いま見えている画面に出す。"""
        if self._reload_timer.isActive():
            return
        self.library.reload()
        self._changed = []
        self.changes.check()
        page = self.body.currentWidget()
        if page is self.opened and os.path.isfile(self.opened.path or ""):
            self.opened.set_song(self.opened.path)
        elif page is self.difficulty and os.path.isfile(self.difficulty.path or ""):
            course = self.difficulty.current_course()
            self.difficulty.set_song(self.difficulty.path)
            if course in self.difficulty.levels:
                self._select_course(course)
        self._reload_panel = panel
        if panel is not None:
            panel.set_reload_text("読み込み中")
        self._reload_timer.start()

    def _reload_poll(self):
        if self.library.reloading() or self.changes.busy():
            return
        self._reload_timer.stop()
        panel, self._reload_panel = self._reload_panel, None
        if panel is not None:
            panel.set_reload_text("")
            if panel.isVisible():
                self.notice.open_notice(self._changed)

    def _on_changes(self, found):
        self._changed = found

    def _song_roots(self):
        from neotja.player import song_lists
        return [f["path"] for f in song_lists.folders(self.cfg)]

    def _single_songs(self):
        """フォルダの外にもありうる曲(履歴・保存済み・プレイリスト)。"""
        from neotja.player import song_lists
        out = [e["path"] for e in song_lists.recent(self.cfg) + song_lists.saved(self.cfg)]
        for pl in self.library.playlist_store().items:
            out += [i["path"] for i in pl.get("items") or []]
        return list(dict.fromkeys(out))

    def _focus_after_drawer(self):
        """読み直すと選曲の行は作り直されるので、選び直す。"""
        if self.body.currentWidget() is self.library:
            if self.library._on_side:
                self.library.focus_side()
            else:
                self.library.focus_list()

    def open_keys(self, panel):
        """キー設定。上の帯の右は、開いているあいだだけ「キー設定」にする。"""
        self._head_back = (self.lbl_page.text(), self.lbl_page.isVisible(),
                           self.library.search_box.isVisible())
        self.library.search_box.hide()
        self.lbl_page.setText("キー設定")
        self.lbl_page.show()
        self.key_page.open(panel.btn_keys)
        self._style_page_label()

    def _on_keys(self, pads):
        from neotja.player import key_config
        self.cfg[key_config.CFG] = pads
        self._save_settings()

    def _on_keys_closed(self):
        self._style_page_label()
        text, shown, search = self._head_back
        self.lbl_page.setText(text)
        self.lbl_page.setVisible(shown)
        self.library.search_box.setVisible(search)

    def toggle_settings(self):
        """F1: 設定を開く・閉じる。難易度選択の F1 はオートの切り替えなので、
        そちらの画面が先に受ける。曲名表示と演奏のあいだは開かない。"""
        from PySide6.QtWidgets import QApplication
        page = self.body.currentWidget()
        if (QApplication.activeModalWidget() is not None or self.body.is_fading()
                or self.requests.panel.isVisible()):
            return
        if self.notice.isVisible():
            self.notice.close_notice()
            return
        if (self.plate_warning.isVisible() or self.dan_menu.isVisible()
                or self.dan_options.isVisible() or self.key_page.isVisible()):
            return
        if page is self.home:
            if self.home.settings_open():
                self.home.settings.closed.emit()
            else:
                self.sounds.play("don")
                self.home.open_settings()
        elif self.drawer.is_open():
            self.drawer.close_panel()
        elif page in (self.library, self.dan_page, self.dan_make, self.dan_result, self.opened,
                      self.results,
                      self.playlist_overview):
            self._sync_plate_setting()
            self.drawer.open_panel()

    def request_pages(self):
        """配信リクエストの板を開ける画面。"""
        return (self.home, self.library, self.opened, self.difficulty, self.results,
                self.dan_page)

    def toggle_requests(self, card=False):
        """F2: 配信リクエストの板を開く・閉じる。開けるのは受付中だけで、始めるときは
        入口の札(card)から。曲名表示と演奏のあいだは開かない。"""
        from PySide6.QtWidgets import QApplication
        panel = self.requests.panel
        if panel.is_open():
            panel.close_panel()
        elif ((card or self.requests.box is not None)
              and QApplication.activeModalWidget() is None and not self.body.is_fading()
              and self.body.currentWidget() in self.request_pages()
              and not any(w.isVisible() for w in (
                  self.notice, self.plate_warning, self.dan_menu, self.dan_options,
                  self.key_page, self.drawer, self.home.settings, self.difficulty.settings))
              and self._pl_session is None and self._dan is None and self._calib is None
              and self._dan_rec is None):
            panel.open_panel()

    def _on_home_setting(self, key, value):
        self.cfg[key] = bool(value)
        try:
            self._save_cb()
        except Exception:  # noqa: BLE001
            pass

    def _fit_top(self):
        """上の帯。画面の大きさに合わせて 1920x1080 の数を縮める。"""
        from neotja.player import look
        s = max(0.3, min(self.width() / 1920.0, self.height() / 1080.0))
        h = max(44, int(round(look.BAND_H * s)))
        if self.top_bar.height() == h and getattr(self, "_top_h", 0) == h:
            return
        self._top_h = h
        self.top_bar.setFixedHeight(h)
        self.top_bar.layout().setContentsMargins(int(56 * s), 0, int(40 * s), 0)
        box = self.library.search_box
        box.setFixedSize(int(464 * s), max(26, int(52 * s)))
        box.setStyleSheet(
            'QLineEdit { background: #222223; border: 2px solid #78787a; border-radius: 0;'
            ' color: #ececed; padding: 0 %dpx 0 %dpx; font-size: %dpx; font-weight: 600; }'
            'QLineEdit:focus { border-color: #e8e8e9; }' % (int(10 * s), int(48 * s), max(12, int(26 * s))))
        self._style_page_label()
        px = max(18, int(round(48 * s)))
        self.lbl_name.setText(
            '<span style="font-size:%dpx; font-weight:300">NeoTJA</span>'
            '<span style="font-size:%dpx; font-weight:600; color:%s">Player</span>'
            % (px, px, COLORS["accent"]))

    def _style_page_label(self):
        """上の帯の右の字。段位のまとまりの名前は勘亭流、「キー設定」はスーラ。"""
        from neotja.player import look
        s = max(0.3, min(self.width() / 1920.0, self.height() / 1080.0))
        f = (look.ui_font(max(13, 34 * s)) if self.key_page.isVisible()
             else look.song_font(max(14, 42 * s)))
        # 全体の QSS が字を決めているので、ここも QSS で決める。
        self.lbl_page.setStyleSheet(
            'color: #ffffff; background: transparent; font-family: "%s"; font-size: %dpx;'
            ' font-weight: %d;' % (f.family(), f.pixelSize(), 700 if f.bold() else 400))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit_top()
        self.body.fit_canvas()
        if self.requests.panel.isVisible():
            self.requests.panel.setGeometry(self.rect())
        self.requests.sync_badge()
        for w in (self.drawer, self.notice, self.plate_warning, self.dan_menu, self.key_page):
            if w.isVisible():
                w.setGeometry(self.body.rect())

    def keyPressEvent(self, ev):
        """選曲の太鼓のキー(D 前へ / K 次へ / F・J 決定)。ほかの画面は
        それぞれの画面が自分で受ける。検索の欄に打っているあいだは届かない。"""
        box = self.library.search_box
        if (ev.key() == Qt.Key_F and ev.modifiers() == Qt.ControlModifier and box.isVisible()):
            box.setFocus(Qt.ShortcutFocusReason)
            box.selectAll()
            ev.accept()
            return
        if (self.body.currentWidget() is self.library and not ev.modifiers()
                and self.library.pad_key(ev.key(), ev.isAutoRepeat())):
            ev.accept()
            return
        super().keyPressEvent(ev)

    def _warm_core(self):
        """再生の支度。まとめてやると 0.3 秒以上(遅い PC ではもっと)画面が
        止まるので、1つずつ、画面が動いていない隙にやる。"""
        if self._shutting_down or not self.isVisible():
            return
        if self._warm_steps is None:
            if self._core is not None:
                return
            self._warm_steps = self._warm_up()
        page = self.body.currentWidget()
        if page is self.play_page:          # もう再生に入った。音に重ねない
            return
        if any(t is not None and t.isActive() for t in (getattr(page, "_move", None),
                                                        getattr(page, "_timer", None))):
            self._warm_next.start(60)
            return
        if next(self._warm_steps, self) is not self:
            self._warm_next.start(40)

    #: 残っている支度(_warm_up)。まだなら None。
    _warm_steps = None

    def _warm_up(self):
        try:
            core = self._ensure_core()
            yield
            # 再生ウィンドウをいまのうちに再生画面の子にしておく(初回の付け替えは
            # 約 0.7 秒 GUI と GIL をふさぐ。曲名表示の後では試聴・本編の音に
            # 重なるので、まだ何も鳴っていない選曲の入口で済ませる)。
            adopt = getattr(self.play_page, "adopt", None)
            gpw = getattr(getattr(core, "dock", None), "game_preview_window", None)
            if adopt is not None and gpw is not None:
                adopt(gpw)
                yield
                # GL の部品が窓に入ったあとの最初の撮影(フェード)は 90ms ほど
                # 重い。その1回目もここで済ませる。
                self.library.grab()
                yield
                # ゲーム画面の最初の描画(GL の初期化・絵の読み込み 約 0.4 秒)も、
                # 見せずに1枚描いて済ませる(再生へ入る黒の中で止まらない)。
                gs = getattr(core.dock, "game_screen", None)
                warm = getattr(gs, "grabFramebuffer", None)
                if warm is not None:
                    warm()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # 音量(Editor と同じ master_volume / preview_volume / sfx_volume)
    def set_audio_level(self, key, value):
        """音量を1つ変える。設定へ書き、Player と Editor の音へすぐ当て、
        ほかの欄もそろえる。保存は少し待ってまとめて。"""
        from neotja.player.volume import DEFAULTS
        if key not in DEFAULTS:
            return
        try:
            value = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return
        self.cfg[key] = value
        self._sync_volume_widgets()
        self.apply_audio_settings()
        self._volume_save.start()

    def apply_audio_settings(self):
        """設定の音を Player の音声エンジン(あれば)と Editor の両方へ当てる。"""
        core = self._core
        fn = getattr(core, "apply_audio_settings", None) if core is not None else None
        if fn is not None:
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        cb = self._editor_audio_cb
        if cb is not None:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass

    def _sync_volume_widgets(self):
        self.play_page.menu.volume.set_values(self.cfg)
        self.difficulty.settings.set_volume_values(self.cfg)
        self.home.settings.set_volume_values(self.cfg)
        self.drawer.panel.set_volume_values(self.cfg)

    def _flush_volume_save(self):
        self._volume_save.stop()
        try:
            self._save_cb()
        except Exception:  # noqa: BLE001
            pass

    def flush_volume_save(self):
        """Player を離れる・閉じるとき。待たせている保存を今すぐ。"""
        if self._volume_save.isActive():
            self._flush_volume_save()

    def _on_song_selected(self, path):
        """選曲で曲を1回押した。少し待ってから、その曲の DEMOSTART から試聴。"""
        self._select_path = path
        self._select_timer.start()

    def _start_selected_preview(self):
        path, self._select_path = self._select_path, str()
        if (not path or self._shutting_down or not self.isVisible()
                or self.body.currentWidget() is not self.library
                or self.library.selected_path() != path
                or not self.library.preview_playing()):
            return
        # 同じ曲がもう流れていればそのまま(違う曲なら DEMOSTART から)。
        self.start_preview(path, restart=False)

    def _on_list_switched(self):
        """選曲で右の一覧を替えた(ジャンル・カテゴリ・最近/保存済み・検索の
        結果など)。流している試聴は止める(難易度選択から戻ったときは
        一覧を替えないので続いたまま)。"""
        if self.body.currentWidget() is not self.library:
            return
        self._select_timer.stop()
        self._select_path = str()
        self._stop_demo_video()
        if self._core is not None:
            self._core.stop_audio()
        self.library.set_preview_playing(False)

    def _on_preview_toggled(self, path, play):
        """選んでいる行の右の印: 止める / DEMOSTART から流し直す。"""
        if self.body.currentWidget() is not self.library:
            return
        self._select_timer.stop()
        self._select_path = str()
        if play:
            self.start_preview(path, restart=True)
        else:
            self._stop_demo_video()
            if self._core is not None:
                self._core.stop_audio()

    def _sync_library_mark(self):
        """選曲へ戻るとき。選んでいる曲の試聴が流れているかを印へ。"""
        path = self.library.selected_path()
        core = self._core
        on = False
        if path and core is not None:
            fn = getattr(core, "demo_active_for", None)
            try:
                on = bool(fn(path)) if fn is not None else False
            except Exception:  # noqa: BLE001
                on = False
        self.library.set_preview_playing(on)

    def _on_song_chosen(self, path):
        # 選んでいた曲をもう一度押した: 試聴は止めずに難易度選択へ。
        self._select_timer.stop()
        self._select_path = str()
        self.current_song = path
        self.song_chosen.emit(path)
        # プレイリストの曲なら、保存したコースを選んだ状態で。
        self.show_difficulty(path, course=self.library.chosen_course(), restart=False)

    def _set_page(self, page, fade=None, done=None, ms=None, dark=None):
        """画面を替える。fade は None(すぐ)/ "cross"(進むと右から、戻ると
        左から滑ってくる)/ "black"。dark は画面が替わる(真っ黒の)ときに呼ぶ。"""
        self.key_page.drop()
        self.drawer.drop()
        self.notice.drop()
        self.plate_warning.hide()
        self.dan_menu.hide()
        self.dan_options.hide()
        full = page in (self.intro, self.play_page, self.results,
                        self.opened, getattr(self, "playlist_overview", None))

        def bars():
            self.top_bar.setVisible(not full)
            self.top_rule.setVisible(not full)
            self.library.show_search(page is self.library)
            self.lbl_page.setVisible(page in (self.dan_page, self.dan_result, self.dan_make))
            if dark is not None:
                dark()
            if page is self.library:
                self.library.stage.touch()
            self.layout().activate()
            if fade in (None, "cross"):
                self.requests.sync_badge(page)
        if fade not in (None, "cross"):     # 黒を挟むあいだは、受付の札も隠す
            self.requests.badge.drop()
            then = done

            def done():
                self.requests.sync_badge(page)
                if then is not None:
                    then()
        if fade == "cross":
            self.body.fade_to(page, mode=fade, ms=SLIDE_MS, done=done, on_switch=bars,
                              step=self._step_to(page))
        elif fade:
            self.body.fade_to(page, mode=fade, ms=ms or self._black_ms(), done=done, on_switch=bars)
        else:
            self.body.cancel()
            bars()
            self.body.setCurrentWidget(page)

    # ------------------------------------------------------------------
    # 「TJAを開く」のあとの画面
    def show_opened(self, path):
        """開いた(選んだ・落とした)TJA の画面へフェードで。"""
        if not path or not os.path.isfile(path):
            return
        path = os.path.normpath(os.path.abspath(path))
        if self.body.currentWidget() not in (self.library, self.opened):
            # 演奏・難易度選択などの途中で落とされた: 鳴っているものを止める
            # (選曲の試聴はそのまま)。
            self.stop_preview()
        if self.body.currentWidget() is not self.opened:
            self._opened_from_home = self.body.currentWidget() is self.home
        self._select_timer.stop()
        self._select_path = str()
        self._abort_sequence()
        self.opened.set_song(path)
        self._set_page(self.opened, fade="cross",
                       done=lambda: self.opened.setFocus(Qt.OtherFocusReason))

    def _step_to(self, page):
        """滑る向き。奥へ進むなら +1、戻るなら -1。"""
        if page is self.home:
            return -1
        if page is self.library and self.body.currentWidget() is self.dan_make:
            return 1                    # 段位に入れる曲を選びに行く
        if self.body.currentWidget() is self.dan_make or (
                page is self.dan_make and self.body.currentWidget() is self.library):
            return -1
        if page is self.library:
            return 1 if self.body.currentWidget() is self.home else -1
        return 1

    def _opened_back(self):
        if self._opened_from_home:
            self.show_home()
            return
        self.library.refresh_recent()
        self._sync_library_mark()
        self._set_page(self.library, fade="cross")

    def _opened_add(self, path):
        from neotja.player import song_lists
        if song_lists.add_saved(self.cfg, path) or song_lists.is_saved(self.cfg, path):
            try:
                self._save_cb()
            except Exception:  # noqa: BLE001
                pass
            self.opened.set_added(True)
            # 保存済みの一覧は、次に開いたときに作り直される(_fill_saved)。
            if self.library.current_section() == "saved":
                self.library._fill_saved()

    def _opened_play(self, path):
        """すぐに再生: 難易度選択へ(試聴つき)。"""
        self.library.mark_chosen(path)
        self.current_song = path
        self.song_chosen.emit(path)
        self.show_difficulty(path, fade="cross")

    def show_difficulty(self, path, course=None, fade=None, restart=True):
        """難易度選択へ。course を渡すとそのコースを選んだ状態にする
        (演奏から戻ったとき)。fade を渡すとフェードしてから試聴を始める。
        restart=False は選曲から: 同じ曲の試聴が流れていれば続ける。"""
        self._abort_sequence()
        self.difficulty.close_settings()
        self.difficulty.set_song(path)
        if course:
            self._select_course(course)

        def after():
            self.start_preview(path, restart=restart)
            self.difficulty.setFocus()
        if fade:
            self._set_page(self.difficulty, fade=fade, done=after)
        else:
            # 選曲から: 試聴は流れ続けているので、滑らせながらすぐ始める。
            self._set_page(self.difficulty, fade="cross")
            after()

    def _select_course(self, course):
        """難易度選択で course を選んだ状態にする。"""
        d = self.difficulty
        d.select_slot(course)
        d._sync()
        d.update()

    def show_library(self):
        """難易度選択の「戻る」。選曲は作り直さないので、開いていた
        フォルダ・検索・並び・選んだ行はそのまま。**試聴は止めない**(選曲で
        流していた続き。同じ曲をもう一度押すと、そのまま難易度選択へ)。
        背景動画は選曲に出す所が無いので止める。"""
        self._stop_demo_video()
        self._abort_sequence()
        self._end_play()
        self.difficulty.close_settings()
        self.library.refresh_recent()
        self._sync_library_mark()
        self._set_page(self.library, fade="cross")
        self.library.focus_list()

    def shutdown(self):
        """窓を閉じるとき。試聴を止めて、Player の音声デバイスを閉じる。"""
        self._shutting_down = True
        self._warm_timer.stop()
        self._play_warm.stop()
        self._warm_next.stop()
        self._reload_timer.stop()
        self.changes.shutdown()
        self.requests.shutdown()
        if self._dan_rec is not None:
            self._dan_rec.cancel()
        if self._exporter is not None:      # 走ったまま壊すと落ちる
            self._exporter.wait(60000)
        cancel_slide()
        self.body.cancel()
        from neotja.player.core import audio_friendly_gil
        audio_friendly_gil(False)
        self.flush_volume_save()
        self._stop_demo_video()
        self._art_pending = None
        if self._art_dialog is not None:
            self._art_dialog.reject()
        self.library.shutdown()
        self._abort_sequence()
        self._end_play()
        if self._pl_session is not None:
            self._pl_session = None
            self.play_page.menu.set_playlist_mode(False)
            self.intro.clear_playlist()
        self.release_exclusive()
        core, self._core = self._core, None
        if core is not None:
            try:
                core.stop_audio()
                core.shutdown()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    # 難易度選択の試聴(DEMOSTART から流して、音源の終わりでまた DEMOSTART へ)
    #: PlayerCore を作る呼び出し。試験で差し替える。
    core_factory = None

    def _ensure_core(self):
        if self._core is None:
            factory = self.core_factory
            if factory is None:
                from neotja.player.core import PlayerCore
                factory = PlayerCore
            self._core = factory(self.cfg)
            self.sync_exclusive()
        return self._core

    # ------------------------------------------------------------------
    # WASAPI 排他モード(設定「WASAPI Exclusive」)
    def _engine_of(self, core):
        return getattr(getattr(core, "dock", None), "audio", None)

    def _sound_engine(self):
        if self._exclusive_on:
            return self._engine_of(self._core)
        return self._editor_audio() if self._editor_audio is not None else None

    def sync_exclusive(self, visible=None):
        """設定と、Player を出しているかに合わせて排他を入れる・切る。
        頼んだとおりになれば True。開けないときは共有のまま鳴らす。"""
        shown = (not self._leaving) if visible is None else visible
        want = bool(self.cfg.get("player_wasapi_exclusive", False)) and shown
        eng = self._engine_of(self._core)
        if want == self._exclusive_on or not hasattr(eng, "set_exclusive"):
            return want == self._exclusive_on
        try:
            ed = self._editor_audio() if self._editor_audio is not None else None
        except Exception:  # noqa: BLE001
            ed = None
        if ed is eng or not hasattr(ed, "suspend"):
            ed = None
        if want:
            if ed is not None:
                ed.suspend()
            if eng.set_exclusive(True):
                self._exclusive_on = True
                return True
        eng.set_exclusive(False)
        self._exclusive_on = False
        if ed is not None:
            ed.resume()
        return not want

    #: ランチャーへ戻るところ・Player の外にいるか。
    _leaving = False

    def release_exclusive(self):
        """Player を出るとき。機器を手放して、Editor の音を戻す。"""
        self._leaving = True
        self.sync_exclusive()

    def _on_exclusive_setting(self, key, value):
        if key == "player_window_mode":
            self.window_mode_changed.emit()
        if key != "player_wasapi_exclusive":
            return
        # 切り替えの「ドン」が鳴ってから開き直す。
        QTimer.singleShot(150, self._switch_exclusive)

    def _switch_exclusive(self):
        if self._shutting_down or self._leaving:
            return
        self._ensure_core()
        if self.sync_exclusive():
            self.sounds.preload()           # 鳴らすエンジンが替わる
            return
        # 開けなかった: スイッチを戻して知らせる。
        self.cfg["player_wasapi_exclusive"] = False
        self._volume_save.start()
        self.difficulty.settings.set_values(self.cfg)
        self.sounds.play("error")
        self._tell("排他モードで開けませんでした")

    _toast = None

    def _tell(self, text):
        from neotja.player.playlist_view import Toast
        if self._toast is None:
            self._toast = Toast(self)
        self._toast.show_message(text)

    def _on_list_recorded(self, title, result):
        """プレイリストの録画が終わった。Player の中と、よそを見ていれば Windows にも。"""
        if result.get("cancelled") or self._shutting_down:
            return
        ok = bool(result.get("combined") or result.get("songs"))
        text = "「%s」の録画が%s" % (title, "終わりました" if ok else "できませんでした")
        from neotja import notify
        notify.tell_if_away(self.window(), "NeoTJAPlayer", text)

        def inside():
            if self._shutting_down or not self.isVisible():
                return
            if self.body.currentWidget() is self.play_page:
                QTimer.singleShot(1000, self, inside)   # 叩いているあいだは出さない
                return
            self.sounds.play("pom" if ok else "error")
            self._tell(text)
        inside()

    def start_preview(self, path, restart=True):
        """選んだ曲を試聴する。

        restart=True(既定): **必ず DEMOSTART から**始め直す。開き直し・
        録画や設定から戻ったときはこちら。前の曲は必ず先に止める(音源が
        無い曲へ移ったときに前の曲が鳴り続けないように)。
        restart=False: 同じ曲の試聴が続いていれば位置を変えずにそのまま
        (選曲画面から試聴を引き継ぐ場合のための口)。違う曲なら restart と同じ。"""
        from neotja.player import core as core_mod
        try:
            content = core_mod.read_text(path)
        except OSError:
            self.stop_preview()
            return
        core = self._ensure_core()
        # 音の設定(音量・打音・ワイヤレス調整・出力デバイス)は Editor と同じ
        # config_data。Editor で変えられていてもよいように、そのたびに当て直す。
        self.apply_audio_settings()
        demo = core_mod.demo_start_seconds(content)
        if not restart and getattr(core, "demo_active_for", None) and core.demo_active_for(path):
            if self._demo_video is None:
                self._start_demo_video(path)
            return
        self._stop_demo_video()
        core.stop_audio()
        core.play_demo(path, demo)
        self._start_demo_video(path)

    def _stop_demo_video(self):
        video, self._demo_video = self._demo_video, None
        if video is not None:
            video.stop()
            video.deleteLater()

    def _start_demo_video(self, path):
        self._stop_demo_video()
        if not self.cfg.get("player_show_bg", True) or self._core is None:
            return
        from neotja.player.song_lists import existing_art
        from neotja.player.demo_video import DemoVideo, is_video_path
        video_path = existing_art(self.cfg, path, "background")
        if not is_video_path(video_path):
            return
        self._demo_video = self._make_video(
            self.difficulty.set_video_frame, self.difficulty.clear_video_frame)
        self._demo_video.start(video_path)

    def _on_demo_setting(self, key, value):
        if key == "player_show_bg" and self.body.currentWidget() is self.difficulty:
            if value:
                self._start_demo_video(self.difficulty.path)
            else:
                self._stop_demo_video()

    def release_audio_cache(self):
        """Player を出るとき。持っている曲(読み終わった PCM)を手放す。"""
        from neotja.player.core import audio_friendly_gil
        audio_friendly_gil(False)
        fn = getattr(self._core, "release_cache", None) if self._core is not None else None
        if fn is not None:
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def stop_preview(self):
        """鳴っているものを全部止める(試聴・曲名表示の段取り・本編)。"""
        self._select_timer.stop()
        self._select_path = str()
        self._stop_demo_video()
        self._abort_sequence()
        self._end_play()
        if self._core is not None:
            self._core.stop_audio()

    def _on_play(self, path, course):
        # 最近開いた楽曲へ入れるのは、演奏・録画を始めたときだけ。
        self.library.note_played(path)
        self.play_requested.emit(path, course)
        self.start_intro(path, course)

    # ------------------------------------------------------------------
    # 曲名表示 → 再生
    def start_intro(self, path, course):
        """Play のあと。曲名表示へフェードし、試聴は 2 秒そのまま→3 秒で
        0 へ。そのあいだに本編の音源を先読みし、5 秒(間に合わなければ準備が
        できるまで)で再生画面へ。"""
        self._abort_sequence()
        core = self._ensure_core()
        self.intro.clear_playlist()
        self.intro.set_song(path, course, self.difficulty.levels.get(course))
        from neotja.player import play_options
        self.intro.icons = play_options.icons(self.cfg)
        # 背景動画は止めずに曲名表示へ引き継ぐ(難易度選択・結果画面で流して
        # いたもの)。流していなければ、ここから無音で流す。
        prev_clear = self._video_handoff(path, self.intro.set_video_frame,
                                         self.intro.clear_video_frame)
        try:
            core.predecode(path)
        except Exception:  # noqa: BLE001
            pass
        base = float(self.cfg.get("preview_volume", 0.8) or 0.0)
        seq = IntroSequence(
            set_volume=self._set_demo_volume, base_volume=base,
            stop_demo=lambda: self._stop_demo_audio(core),
            begin_load=lambda: self._begin_load(path, course),
            is_ready=core.chart_ready, parent=self)
        seq.finished.connect(lambda: self._enter_play(path, course))
        seq.failed.connect(lambda: self._intro_failed(path))
        self._seq = seq
        self.intro.hold_open()
        self._set_page(self.intro, fade="cross", done=self.intro.start_open)
        if prev_clear is not None:
            # 前の画面の絵は、クロスフェード用に撮ったあとで外す。
            prev_clear()
        self.intro.setFocus()
        seq.start()
        self._play_warm.intro()

    def _stop_demo_audio(self, core):
        """曲名表示の5秒目。試聴を止め、背景動画は自分の時計で流し続ける。"""
        video = self._demo_video
        if video is not None:
            video.free_run()
        core.stop_audio()

    def _bg_video_path(self, path):
        """曲の背景が動画で、背景を出す設定なら、その道。でなければ ""。"""
        if not self.cfg.get("player_show_bg", True):
            return ""
        from neotja.player.song_lists import existing_art
        from neotja.player.demo_video import is_video_path
        p = existing_art(self.cfg, path, "background")
        return p if is_video_path(p) else ""

    #: 背景動画を作る呼び出し(試験で差し替える)。None なら DemoVideo。
    video_factory = None

    def _make_video(self, frame_cb, clear_cb):
        factory = self.video_factory
        if factory is None:
            from neotja.player.demo_video import DemoVideo as factory
        return factory(self._core, frame_cb, clear_cb, self)

    def _video_handoff(self, path, frame_cb, clear_cb):
        """流している背景動画の渡し先を替える。同じ動画でなければ止めて、
        無音・自分の時計で流し直す。前の渡し先の「外す」を返す(無ければ None)。"""
        want = self._bg_video_path(path)
        video = self._demo_video
        if video is not None and want and getattr(video, "path", "") == want:
            prev = getattr(video, "_clear_callback", None)
            video.set_targets(frame_cb, clear_cb)
            return prev
        self._stop_demo_video()
        if want:
            self._demo_video = self._make_video(frame_cb, clear_cb)
            self._demo_video.start(want, free=True)
        return None

    def _set_demo_volume(self, v):
        core = self._core
        if core is None:
            return
        try:
            core.dock.set_volume(max(0.0, min(1.0, float(v))))
        except Exception:  # noqa: BLE001
            pass

    def manual_play(self):
        """自分で叩くか。難易度設定の「オート演奏」(player_auto、既定 ON)が
        OFF のとき。プレイリストはいつもオート(利用者の指定)。"""
        if self._calib is not None:
            return True
        return (self._pl_session is None
                and not bool(self.cfg.get("player_auto", True)))

    def _begin_load(self, path, course):
        from neotja.constants import PLAY_MODE_PLAY, PLAY_MODE_WATCH
        core = self._core
        if core is None:
            return False
        mode = PLAY_MODE_PLAY if self.manual_play() else PLAY_MODE_WATCH
        pl = None
        if self._pl_session is not None:
            pl = self.library.playlist_store().get(self._pl_session["pid"])
        core.genre_name = (pl or {}).get("title", "") or self.requests.genre(path)
        # 演奏オプションは1曲ずつ遊ぶときだけ(連続再生・判定の調整では素のまま)。
        from neotja.player import play_options
        core.play_options = (play_options.chosen(self.cfg)
                             if self._pl_session is None and self._calib is None else None)
        self._play_icons = (core.play_options or {}).get("icons") or []
        try:
            ok = bool(core.load(path, course_key=course, play_mode=mode))
        except Exception:  # noqa: BLE001
            return False
        sig = getattr(core, "score_sig", "")
        if ok and self._calib is None and isinstance(sig, str) and sig:
            self.scores.link(sig, path, course)
        return ok

    def _enter_play(self, path, course):
        """準備ができた。黒を挟んで再生画面へ移り、ふつうの頭から流す
        (助走・OFFSET は Editor のプレビューと同じ決まり。DEMOSTART ではない)。
        黒は再生画面の上で薄くしていき(GL の窓でも、画面自身が黒を描く)、
        **明け切ってから**曲を流す(利用者の指定)。"""
        self._seq = None
        self._stop_demo_video()
        core = self._core
        if core is None:
            return
        dock = core.dock
        try:
            core.use_normal_play_mode()
        except Exception:  # noqa: BLE001
            pass
        try:
            dock.chart_preview.reset_to_start()
        except Exception:  # noqa: BLE001
            pass
        native = bool(getattr(getattr(dock, "game_screen", None), "native_screen_window", False))
        # 通常プレイ: 止める・巻き戻す・飛ばすを締める(キーは再生画面へ回る)。
        self.play_mode = "normal"
        self.play_page.menu.set_detail_mode(False)
        self.play_page.hide_menu()
        self.play_page.attach(dock.game_preview_window, native,
                              screen_fn=lambda: getattr(dock, "game_screen", None))
        # 自分で叩くときは D F J K を打面へ(縁・面・面・縁)。
        cp = getattr(dock, "chart_preview", None)
        if cp is not None:
            from neotja.player.core import input_lag_sec
            cp.input_lag_sec = input_lag_sec(self.cfg)
        self.play_page.pad_cb = (getattr(cp, "_queue_press", None)
                                 if getattr(cp, "play_state", lambda: None)() is not None
                                 else None)
        self._play_ctx = (path, course)
        self._apply_fps_overlay()
        # 曲の背景・ジャケットを録画と同じ見え方で画面の下へ敷く(フェードの
        # 黒が明けたときにはもう出ているよう、切り替える前に)。
        if self._dan is None:
            self._start_backdrop(path)
        # 通常の窓なら、ゲーム画面の部分が 16:9 になるよう窓を1回合わせる
        # (左右の黒い帯を出さない)。
        self.play_entering.emit()

        def go():
            # キーは再生画面(PlayPage)が受ける。ゲーム画面にフォーカスを
            # 渡さない(締めてあるので渡っても再生画面へ回るが、GL の窓だと
            # 窓ごと前に出てしまうため)。
            self.play_page.setFocus(Qt.OtherFocusReason)
            # 曲名表示で下げた音量を戻し、音の設定を当て直してから流す。
            self.apply_audio_settings()
            if self._dan is not None:
                self._dan.run()         # ふすまが開いてから流す
                return
            core.play_chart(0.0)
            self._finish_timer.start()
        self._set_page(self.play_page, fade="black", done=go)
        self._play_warm.entering()

    def _black_ms(self):
        """黒を挟む長さ。連続再生の曲の切り替わりはゆっくり。"""
        return self.PLAYLIST_BLACK_MS if self._pl_session is not None else BLACK_MS

    # ------------------------------------------------------------------
    # 通常プレイの途中メニュー(Esc)と終わり
    def in_play(self):
        return self._play_ctx is not None

    def wants_aspect_lock(self):
        """窓の比を 16:9 に保ちたいか。Player を出しているあいだはずっと
        (選曲・難易度選択・曲名表示・再生・結果・詳細モード。利用者の指定
        2026-11-19)。最大化・全画面かどうかは MainWindow が見る。"""
        return self.isVisible()

    def aspect_widget(self):
        """16:9 に保つ部分。Player 全体(上の段を出す画面と出さない画面で
        窓の大きさが変わらないように)。上の段を隠す再生画面では、これが
        そのままゲーム画面の部分になる。"""
        return self

    def open_pause_menu(self):
        """Esc。音源・譜面の時計をまとめて止めてメニューを出す。"""
        if (self._play_ctx is None or self.play_page.menu_open()
                or self.body.currentWidget() is not self.play_page
                or self.body.is_fading()):
            return
        self._finish_timer.stop()
        core = self._core
        if self._dan is not None:
            self._dan.pause()
        if core is not None and (self._dan is None or self._dan.playing):
            core.pause_chart()
        self.sounds.play("menu")
        self._sync_volume_widgets()
        self.play_page.show_menu(self._game_snapshot())

    def _game_snapshot(self):
        """GL の窓のときだけ、止めた画面を1枚もらう(メニューの後ろに敷く)。"""
        if not self.play_page.native_gl or self._core is None:
            return None
        try:
            img = self._core.dock.game_screen.grabFramebuffer()
            return None if img.isNull() else img
        except Exception:  # noqa: BLE001
            return None

    def _on_menu(self, key):
        ctx = self._play_ctx
        if ctx is None:
            self.play_page.hide_menu()
            return
        path, course = ctx
        if self._dan is not None and key in ("restart", "library"):
            if key == "library":
                self._leave_dan()
            else:
                dan = self._dan.dan
                self._end_play()
                self.start_dan(dan)
            return
        if self._pl_session is not None and key in ("next", "restart", "library"):
            # 連続再生: 次の曲へ / この曲の曲名表示から / プレイリストごとやめる。
            self._end_play()
            if self._core is not None:
                self._core.stop_audio()
            if key == "next":
                self._playlist_advance()
            elif key == "restart":
                self._playlist_intro(self._pl_session["index"], fade="black")
            else:
                self.end_playlist()
            return
        if key == "resume":
            self.play_page.hide_menu()
            if self.play_mode == "detail" and self._core is not None:
                try:
                    self._core.dock.chart_edit.setFocus(Qt.OtherFocusReason)
                except Exception:  # noqa: BLE001
                    self.play_page.setFocus(Qt.OtherFocusReason)
            else:
                self.play_page.setFocus(Qt.OtherFocusReason)
            if self._dan is not None and self._dan.resume():
                return
            if self._core is not None:
                self._core.resume_chart()
            if self.play_mode == "normal":
                self._finish_timer.start()
        elif key == "restart":
            # 暫定方針: 同じコース・表示設定で 5 秒の曲名表示からやり直す。
            # 本編は曲名表示の 5 秒目に読み直す(core.load)ので、譜面の状態・
            # 集計は全部そこで初めからになる。
            self._end_play()
            if self._core is not None:
                self._core.stop_audio()
            self.start_intro(path, course)
        elif key == "detail":
            if self.play_mode == "detail":
                self.switch_to_normal()
            else:
                self.switch_to_detail()
        elif key == "library":
            self._end_play()
            if self._core is not None:
                self._core.stop_audio()
            self.difficulty.close_settings()

            def focus_library():
                try:
                    self.library.pages.currentWidget().setFocus()
                except Exception:  # noqa: BLE001
                    pass
            # 選曲は作り直さないので、開いていたフォルダ・検索・選んだ行は
            # そのまま残っている(最近開いた楽曲だけは演奏した曲を足す)。
            self.library.refresh_recent()
            self._sync_library_mark()
            self._set_page(self.library, fade="black", done=focus_library)

    def switch_to_detail(self):
        """詳細モードへ(メニューの3番目)。

        暫定方針: 位置はそのまま、切り替えた直後は止まったまま(続けるか
        Space で流す)。下に作譜ペインを読むだけで出し、止める・シーク・
        速度・表示の切り替えを許す。譜面を変える道は PlayerCore の
        PreviewDock が最初から set_read_only(True) でふさいでいる。
        終わりまで流れても結果へは進まない(音源が止まる = そこで一時停止)。"""
        if self._play_ctx is None:
            return
        core = self._core
        self._finish_timer.stop()
        self.play_page.hide_menu()
        if core is not None:
            core.pause_chart()
            core.drop_hold()
            try:
                core.use_detail_mode()
            except Exception:  # noqa: BLE001
                pass
        self.play_mode = "detail"
        self.requests.show_band(False)
        self.play_page.set_detail(True)
        self._apply_fps_overlay()
        self._set_value_readout(True)
        if core is not None:
            try:
                core.dock.set_speed_row_visible(True)
            except Exception:  # noqa: BLE001
                pass
            self.play_page._fit()
            try:
                core.dock.chart_edit.setFocus(Qt.OtherFocusReason)
            except Exception:  # noqa: BLE001
                self.play_page.setFocus(Qt.OtherFocusReason)
        else:
            self.play_page.setFocus(Qt.OtherFocusReason)

    def switch_to_normal(self):
        """通常プレイへ戻る(詳細モードのメニューの3番目「通常演奏に移行する」)。
        位置はそのまま、そこから流し直す(通常プレイは止める・流す操作を
        締めているので、止めたままだと続けられなかった。2026-11-20)。

        詳細でシークしたあと通常で終わりまで流したときの結果も、同じ計算の
        「譜面の終わり」の値(on_play_finished)。"""
        if self._play_ctx is None:
            return
        core = self._core
        self.play_page.hide_menu()
        if core is not None:
            core.pause_chart()
            core.drop_hold()
            try:
                core.dock.set_speed_row_visible(False)
            except Exception:  # noqa: BLE001
                pass
            try:
                core.use_normal_play_mode()
            except Exception:  # noqa: BLE001
                pass
        self.play_mode = "normal"
        self.requests.show_band(True)
        self.play_page.set_detail(False)
        self._apply_fps_overlay()
        self._set_value_readout(False)
        self.play_page.setFocus(Qt.OtherFocusReason)
        if core is not None:
            core.resume_chart()
            self._finish_timer.start()

    def _set_value_readout(self, on):
        """詳細モードの右上の数字(BPM・HS・見た目BPM)。"""
        fn = getattr(getattr(self._core, "dock", None), "set_value_readout", None)
        if fn is None:
            return
        try:
            fn(on)
        except Exception:  # noqa: BLE001
            pass
        # 見出し(BPM・拍子…)は小さく #93a3bf にして、値を目立たせる。
        # 枠の形は Editor と同じまま(この見た目は Player だけ)。
        rd = getattr(getattr(self._core, "dock", None), "value_readout", lambda: None)()
        if on and rd is not None and not getattr(rd, "_player_look", False):
            from PySide6.QtGui import QColor
            rd.TITLE_COLOR = QColor("#93a3bf")
            rd.TITLE_PX = 9
            from neotja.player.difficulty import ui_css_family
            rd.FAMILY = ui_css_family()
            rd._relayout()
            rd._player_look = True
            rd.update()

    def _apply_fps_overlay(self):
        """実測 fps の表示。詳細モードでは常に、通常プレイでは設定
        「FPS表示」(player_show_fps、既定 OFF)が ON のときだけ出す。"""
        core = self._core
        fn = getattr(getattr(core, "dock", None), "set_view_fps", None)
        if fn is None:
            return
        on = self.play_mode == "detail" or bool(self.cfg.get("player_show_fps", False))
        try:
            from neotja.player.difficulty import ui_css_family
            core.dock.VIEW_FPS_FAMILY = ui_css_family()
        except Exception:  # noqa: BLE001
            pass
        try:
            fn(on)
        except Exception:  # noqa: BLE001
            pass

    def _check_finished(self):
        core = self._core
        if core is None or self._play_ctx is None:
            self._finish_timer.stop()
            return
        if (self.play_page.menu_open() or self.body.is_fading()
                or self.play_mode != "normal"):
            return
        try:
            done = bool(core.chart_finished())
        except Exception:  # noqa: BLE001
            done = False
        if done:
            self.on_play_finished()

    def on_play_finished(self):
        """通常プレイで譜面が終わった。結果画面へ(黒を挟んで)。

        値は再生画面の HUD と同じ計算を譜面の終わりの時刻で引いたもの
        (game_screen.result_values)。詳細モードでシークしてから通常に戻して
        終わった場合も、同じ計算の「譜面の終わり」の値になる(オートは時刻
        から決まるので、途中を飛ばしても終わりの値は変わらない)。"""
        ctx = self._play_ctx
        if ctx is None:
            return
        path, course = ctx
        if self._dan is not None:
            self._dan.song_over()       # 音源が譜面より先に終わった
            return
        if self._calib is not None:
            self._finish_calibration()
            return
        if self._pl_session is not None:
            # 連続再生では結果画面を出さず、次の曲の曲名表示へ(最後ならプレイリストへ)。
            self._end_play()
            if self._core is not None:
                self._core.stop_audio()
            self.play_finished.emit(path, course)
            self._playlist_advance()
            return
        values = self._collect_results()
        self._end_play()
        if self._core is not None:
            self._core.stop_audio()
        self.play_finished.emit(path, course)
        self._result_ctx = (path, course)
        auto = self.play_page.pad_cb is None
        icons, mine, best = self._play_icons, None, None
        sig = getattr(self._core, "score_sig", "")
        if sig and not auto:        # オートの結果は残さない
            mine, best = self.scores.add(sig, path, course, values, icons)
        self.results.set_result(path, course, self.difficulty.levels.get(course), values,
                                score_store.table(self.scores.plays(sig), mine),
                                best=best, mine=mine, icons=icons)
        self.results.set_request(self.requests.finished(
            path, course, self.difficulty.levels.get(course), values, auto))
        # 背景が動画なら、結果画面でも無音・ループで流す(離れるときに止める)。
        self._video_handoff(path, self.results.set_video_frame,
                            self.results.clear_video_frame)
        self.results.hide_values()

        def shown():
            self.results.btn_retry.setFocus(Qt.OtherFocusReason)
            self.results.start_reveal()
        self._set_page(self.results, fade="black", done=shown)

    def _collect_results(self):
        """結果の値を再生画面からもらう。"""
        gs = getattr(getattr(self._core, "dock", None), "game_screen", None)
        try:
            return dict(gs.result_values())
        except Exception:  # noqa: BLE001
            return {}

    def _on_results_retry(self):
        """もう一度プレイする: 同じコースで 5 秒の曲名表示から(全部初めから)。"""
        ctx = self._result_ctx
        if ctx is None:
            return
        self._result_ctx = None
        self.start_intro(*ctx)

    def _on_results_library(self):
        """選曲画面に戻る(Esc も)。選曲の状態はそのまま。"""
        ctx, self._result_ctx = self._result_ctx, None
        self._stop_demo_video()
        if self._core is not None:
            self._core.stop_audio()
        if ctx and self.requests.advance(ctx[0]):
            return                      # 配信リクエストの次の曲へ

        def focus_library():
            try:
                self.library.pages.currentWidget().setFocus()
            except Exception:  # noqa: BLE001
                pass
        self.library.refresh_recent()
        self._sync_library_mark()
        self._set_page(self.library, fade="black", done=focus_library)

    #: 背景を作る呼び出し(試験で差し替える)。None なら ChartBackdrop。
    backdrop_factory = None

    def _start_backdrop(self, path):
        """再生画面の背景・ジャケット。背景/ジャケットを出す設定と、曲別の
        「表示しない」を守る。どちらも無ければ何も敷かない。"""
        self._stop_backdrop()
        core = self._core
        dock = getattr(core, "dock", None)
        screen = getattr(dock, "game_screen", None)
        if dock is None or screen is None or not hasattr(screen, "set_underlay"):
            return
        from neotja.player.backdrop import ChartBackdrop, player_background
        try:
            bg = player_background(self.cfg, path)
        except Exception:  # noqa: BLE001
            return

        def clock():
            cp = dock.chart_preview
            lead = float(getattr(dock, "_lead_sec", 0.0) or 0.0)
            return (cp._current_audio_time() - lead,
                    bool(getattr(cp, "_playing", False)))
        factory = self.backdrop_factory or ChartBackdrop
        backdrop = factory(clock, self)
        backdrop.configure(bg, show_bg=bool(self.cfg.get("player_show_bg", True)),
                           show_jacket=bool(self.cfg.get("player_show_jacket", True)))
        if not backdrop.active():
            backdrop.stop()
            backdrop.deleteLater()
            return
        backdrop.attach(screen)
        self._backdrop = backdrop

    def _stop_backdrop(self):
        backdrop, self._backdrop = self._backdrop, None
        if backdrop is not None:
            backdrop.stop()
            backdrop.deleteLater()

    def backdrop(self):
        return self._backdrop

    # ------------------------------------------------------------------
    # 判定の自動調整
    def _on_calibrate(self):
        from neotja.player import calibration
        try:
            tja = calibration.prepare()
        except OSError:
            return
        if self.body.currentWidget() is self.home:
            back = (None, None)         # 入口の設定から: 入口へ戻る
        elif self.body.currentWidget() is not self.difficulty:
            back = (None, "library")    # F1 の設定から: 選曲へ戻る
        else:
            back = (self.difficulty.path, self.difficulty.current_course())
        self.start_intro(str(tja), "Oni")
        # start_intro の中で前の再生を片付ける(_end_play が _calib を消す)ので後で入れる。
        self._calib = back
        self.intro.icons = []       # 判定の調整には演奏オプションが効かない
        self.intro.touch()

    def _ask_calibration(self, current, value, mean, n, sd):
        """結果の窓を出す。「反映」なら True。試験はここを差し替える。"""
        from neotja.player.calibration_dialog import CalibrationResultDialog
        dlg = CalibrationResultDialog(current, value, mean, n, sd, self)
        return dlg.exec() == CalibrationResultDialog.Accepted

    def _finish_calibration(self):
        from neotja.player import calibration
        back = self._calib
        offs = []
        core = self._core
        try:
            st = core.dock.chart_preview.play_state()
            offs = list(getattr(st, "hit_offsets", []))
            st.hit_offsets = []   # 調整の打は judge_timing.log に混ぜない
        except Exception:  # noqa: BLE001
            pass
        self._end_play()
        self._calib = None
        if core is not None:
            core.stop_audio()
        value, mean, n, sd = calibration.suggest(offs)
        cur = int(self.cfg.get("player_input_lag", 0) or 0)
        if self._ask_calibration(cur, value, mean, n, sd) and value is not None:
            self.cfg["player_input_lag"] = value
            self.difficulty.settings.set_values(self.cfg)
            try:
                self._save_cb()
            except Exception:  # noqa: BLE001
                pass
        if back and back[0]:
            self.show_difficulty(back[0], back[1], fade="black")
        elif back and not back[1]:
            self.show_home()
        else:
            self.show_library()

    def _end_play(self):
        """再生画面の後片付け(音は止めない — 呼んだ側が止める)。"""
        self._calib = None
        self._finish_timer.stop()
        self._stop_backdrop()
        dan, self._dan = self._dan, None
        if dan is not None:
            dan.end()
            self.play_page.menu.set_dan_mode(False)
        self._play_ctx = None
        self.requests.show_band(False)
        self.play_page.hide_menu()
        self.play_page.unlock()
        if self.play_mode == "detail":
            # 次に再生画面へ入るときは通常プレイから(_enter_play が
            # use_normal_play_mode と set_view_only を当て直す)。
            self.play_mode = "normal"
            self._set_value_readout(False)
            core = self._core
            if core is not None:
                try:
                    core.dock.set_speed_row_visible(False)
                except Exception:  # noqa: BLE001
                    pass

    def _intro_failed(self, path):
        """本編を読めなかった。難易度選択へ戻す(連続再生なら次の曲へ)。"""
        self._seq = None
        if self._pl_session is not None:
            self._playlist_advance()
            return
        self.sounds.play("error")
        self.show_difficulty(path)

    # ------------------------------------------------------------------
    # プレイリストの連続再生(今は手動だけ: 毎曲、曲名表示で「再生する」を待つ)
    #: 「再生する」を押してから試聴を 0 まで下げる長さ(秒)。
    PLAYLIST_FADE_SEC = 1.0
    #: 連続再生で曲が切り替わるときの、黒を挟む長さ(ms)。試聴の音も同じ長さで入る。
    PLAYLIST_BLACK_MS = 600

    def playlist_session(self):
        return self._pl_session

    #: 自動のときの待ち(秒)の既定と幅。
    PLAYLIST_WAIT_DEFAULT = 10
    PLAYLIST_WAIT_RANGE = (3, 60)

    def start_playlist(self, pid, start=0, end=None, auto=False, wait=None):
        """プレイリストの start 番目から end 番目まで(0 から数える、end を含む。
        None なら最後まで)を順に。見つからない曲は飛ばす。auto は完全オート
        (曲名表示で wait 秒待って自分で進む)。始めたら True。"""
        store = self.library.playlist_store()
        pl = store.get(pid)
        if pl is None:
            return False
        stop = len(pl["items"]) if end is None else max(0, int(end)) + 1
        items = [dict(i) for i in pl["items"][max(0, int(start)):stop]
                 if os.path.isfile(i.get("path") or "")]
        if not items:
            return False
        if wait is None:
            wait = self.cfg.get("player_playlist_wait", self.PLAYLIST_WAIT_DEFAULT)
        lo, hi = self.PLAYLIST_WAIT_RANGE
        try:
            wait = max(lo, min(hi, int(wait)))
        except (TypeError, ValueError):
            wait = self.PLAYLIST_WAIT_DEFAULT
        self._select_timer.stop()
        self._select_path = str()
        self._abort_sequence()
        self._end_play()
        self._pl_session = {"pid": pid, "items": items, "index": 0,
                            "auto": bool(auto), "wait": wait,
                            "range": (max(0, int(start)), stop), "picked": {}}
        self.play_page.menu.set_playlist_mode(True)
        # 最初にプレイリストの照会画面(自動でも自分では進まない。利用者の指定)。
        self._stop_demo_video()
        if self._core is not None:
            self._core.stop_audio()
        self.library.set_preview_playing(False)
        self._show_playlist_overview(pl, max(0, int(start)), stop)
        return True

    def _show_playlist_overview(self, pl, start, stop, finished=False):
        from neotja.player.playlist_overview import entries_of
        from neotja.player.playlist_view import playlist_jacket_pixmap
        entries = entries_of(pl["items"][start:stop], start + 1)
        self.playlist_overview.set_playlist(pl, entries,
                                            playlist_jacket_pixmap(pl, self.cfg, px=520))
        self.playlist_overview.set_finished(finished)
        self._set_page(self.playlist_overview, fade="black" if finished else "cross",
                       done=lambda: self.playlist_overview.setFocus(Qt.OtherFocusReason))
        self.playlist_overview.setFocus()

    def _playlist_overview_play(self):
        """照会画面の「再生する」: 1曲目の曲名表示へ(そこからは手動/自動のとおり)。"""
        if self._pl_session is None or self.body.currentWidget() is not self.playlist_overview:
            return
        self._playlist_intro(0, fade="cross")

    def _playlist_intro(self, index, fade="black"):
        """index 番目の曲名表示(右に板)。押されるまで待つ。試聴は DEMOSTART から。"""
        from neotja.player import core as core_mod
        from neotja.player import playlists, song_lists
        sess = self._pl_session
        if sess is None:
            return
        items = sess["items"]
        while index < len(items):
            path = items[index]["path"]
            info = song_lists.song_info(path) if os.path.isfile(path) else None
            courses = (info or {}).get("courses") or []
            if courses:
                break
            index += 1               # 消えた・読めない曲は飛ばす
        if index >= len(items):
            self._playlist_finished()
            return
        self._abort_sequence()
        levels = dict(courses)
        course = items[index].get("course")
        if course not in levels:
            course = playlists.default_course(courses)
        sess["index"] = index
        sess["course"] = course
        self.intro.set_song(path, course, levels.get(course))
        self.intro.set_course(course, levels.get(course))
        from neotja.player.playlist_overview import entries_of
        pl = self.library.playlist_store().get(sess["pid"]) or {}
        # 終わった曲は、そのとき選んだコースで出す。
        order = [dict(i, course=sess["picked"].get(n, i.get("course")) if n < index
                      else course if n == index else i.get("course"))
                 for n, i in enumerate(items)]
        self.intro.set_playlist(index + 1, len(items), courses, auto=sess.get("auto", False),
                                title=pl.get("title", ""), entries=entries_of(order))
        core = self._ensure_core()
        self.apply_audio_settings()
        try:
            demo = core_mod.demo_start_seconds(core_mod.read_text(path))
        except OSError:
            demo = 0.0
        active = getattr(core, "demo_active_for", None)
        if not (active is not None and active(path)):
            self._stop_demo_video()
            core.stop_audio()
            core.play_demo(path, demo)
        self._demo_fade_in(float(self.cfg.get("preview_volume", 0.8) or 0.0))
        video = self._bg_video_path(path)
        if self._demo_video is None or getattr(self._demo_video, "path", "") != video:
            self._stop_demo_video()
            if video:
                self._demo_video = self._make_video(self.intro.set_video_frame,
                                                    self.intro.clear_video_frame)
                self._demo_video.start(video)
        else:
            self._demo_video.set_targets(self.intro.set_video_frame,
                                         self.intro.clear_video_frame)
        try:
            core.predecode(path)
        except Exception:  # noqa: BLE001
            pass
        def shown():
            self.intro.setFocus(Qt.OtherFocusReason)
            # 自動: 出し切ってから数え始める(待ち時間は見えている長さ)。
            cur = self._pl_session
            if cur is sess and cur.get("auto") and cur["index"] == index:
                self.intro.start_countdown(cur["wait"])
        self._set_page(self.intro, fade=fade, done=shown)
        self.intro.setFocus()

    def _playlist_course_changed(self, course):
        if self._pl_session is not None and self._seq is None:
            self._pl_session["course"] = course
            self._pl_session["picked"][self._pl_session["index"]] = course

    def _playlist_play(self):
        """曲名表示の「再生する」(Enter も)。試聴を短く下げてから本編へ。"""
        sess = self._pl_session
        if sess is None or self._seq is not None or self.body.currentWidget() is not self.intro:
            return
        self._demo_fade_stop()
        path = sess["items"][sess["index"]]["path"]
        course = sess.get("course")
        self.library.note_played(path)
        self.play_requested.emit(path, course)
        core = self._ensure_core()
        base = float(self.cfg.get("preview_volume", 0.8) or 0.0)
        seq = IntroSequence(
            set_volume=self._set_demo_volume, base_volume=base,
            stop_demo=lambda: self._stop_demo_audio(core),
            begin_load=lambda: self._begin_load(path, course),
            is_ready=core.chart_ready, parent=self,
            hold=0.0, total=self.PLAYLIST_FADE_SEC)
        seq.finished.connect(lambda: self._enter_play(path, course))
        seq.failed.connect(lambda: self._intro_failed(path))
        self._seq = seq
        seq.start()

    def _playlist_advance(self):
        sess = self._pl_session
        if sess is None:
            return
        nxt = sess["index"] + 1
        if nxt >= len(sess["items"]):
            self._playlist_finished()
        else:
            self._playlist_intro(nxt, fade="black")

    def _playlist_finished(self):
        """全曲終わった。最初の照会画面と同じ形で「もう一度再生」「やめる」を出す
        (自動でもここで待つ)。"""
        sess = self._pl_session
        pl = None if sess is None else self.library.playlist_store().get(sess["pid"])
        if pl is None or not any(os.path.isfile(i["path"]) for i in sess["items"]):
            self.end_playlist()
            return
        self._abort_sequence()
        self._stop_demo_video()
        if self._core is not None:
            self._core.stop_audio()
        start, stop = sess["range"]
        self._show_playlist_overview(pl, start, stop, finished=True)

    #: 試聴の音を大きくしていくアニメ(動いているあいだだけ)。
    _demo_fade = None

    def _demo_fade_in(self, volume):
        """曲名表示の試聴を、画面の黒が明けるのに合わせて入れる。"""
        self._demo_fade_stop()
        self._set_demo_volume(0.0)
        a = self._demo_fade = QVariantAnimation(self)
        a.setDuration(self.PLAYLIST_BLACK_MS)
        a.setStartValue(0.0)
        a.setEndValue(float(volume))
        a.valueChanged.connect(self._set_demo_volume)
        a.start()

    def _demo_fade_stop(self):
        a, self._demo_fade = self._demo_fade, None
        if a is not None:
            a.stop()
            a.deleteLater()

    def end_playlist(self):
        """連続再生を終えて、そのプレイリストの画面へ戻る。"""
        sess, self._pl_session = self._pl_session, None
        self.play_page.menu.set_playlist_mode(False)
        self._abort_sequence()
        self._end_play()
        self._stop_demo_video()
        if self._core is not None:
            self._core.stop_audio()
        self.intro.clear_playlist()
        if sess is None:
            return
        self.library.refresh_recent()
        if self.library.playlist_store().get(sess["pid"]) is not None:
            self.library.open_playlist(sess["pid"])
        self.library.set_preview_playing(False)

        def focus_library():
            try:
                self.library.pages.currentWidget().setFocus()
            except Exception:  # noqa: BLE001
                pass
        self._set_page(self.library, fade="black", done=focus_library)

    def _abort_sequence(self):
        self._demo_fade_stop()
        seq, self._seq = self._seq, None
        if seq is not None:
            seq.abort()
        if self._core is not None:
            try:
                fn = getattr(self._core, "cancel_predecode", None)
                if fn is not None:
                    fn()
                else:
                    self._core.dock.cancel_predecode()
            except Exception:  # noqa: BLE001
                pass
        if self.body.is_fading():
            self.body.cancel()

    # ------------------------------------------------------------------
    # 録画(難易度選択の「録画」→ Editor と同じ録画の窓)
    #: 録画の窓を作る呼び出し(試験で差し替える)。None なら RecordDialog。
    record_dialog_cls = None
    #: 譜面の読み込みを待つ上限(秒)。
    RECORD_LOAD_TIMEOUT = 15.0

    def _record_owner(self):
        """録画の窓の置き場。Editor と同じ MainWindow._record_dialog を使う
        (同じ窓を2つ開かないため・窓を閉じるときの「書き出し中」の確認も
        そのまま効くため)。単独で動かす試験では自分。"""
        top = self.window()
        if top is not self and hasattr(top, "_record_dialog"):
            return top
        return self

    def record_dialog(self):
        owner = self._record_owner()
        dlg = getattr(owner, "_record_dialog", None)
        if dlg is None:
            return None
        try:
            dlg.isVisible()
        except RuntimeError:          # C++ 側が消えていた
            owner._record_dialog = None
            return None
        return dlg

    def _on_record(self, path, course):
        """録画の窓を開く。すでに開いていれば(Editor のものでも)前へ出すだけ。

        試聴を止め、PlayerCore に譜面とコースを読み込んで(見るだけ)から
        RecordDialog を作る。閉じたら難易度選択へ戻って試聴をやり直す。"""
        existing = self.record_dialog()
        if existing is not None:
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return
        self.stop_preview()
        self.record_requested.emit(path, course)
        core = self._ensure_core()
        from neotja.constants import PLAY_MODE_WATCH
        try:
            ok = bool(core.load(path, course_key=course, play_mode=PLAY_MODE_WATCH))
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self.start_preview(path)
            return
        self._record_pending = (path, course, time.monotonic())
        self._record_wait()

    _record_pending = None
    #: 作れなかった理由(最後の1回)。
    record_failed = ""
    #: 作れなかったときに知らせの窓を出すか(試験では切る)。
    show_record_errors = True

    def _record_wait(self):
        """音源が読めるのを待ってから窓を作る(長さが要るため)。"""
        pend = self._record_pending
        if pend is None:
            return
        path, course, t0 = pend
        core = self._core
        if core is None:
            self._record_pending = None
            return
        if not core.chart_ready():
            if time.monotonic() - t0 < self.RECORD_LOAD_TIMEOUT:
                QTimer.singleShot(50, self._record_wait)
                return
            self._record_pending = None
            self.start_preview(path)
            return
        self._record_pending = None
        from neotja.player.record import build_dialog
        owner = self._record_owner()
        parent = owner if owner is not self else self.window()
        dlg, why = build_dialog(core, path, self.cfg, parent, self.record_dialog_cls)
        if dlg is None:
            self.record_failed = why
            self.start_preview(path)
            if self.show_record_errors:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "動画を書き出す", why)
            return
        owner._record_dialog = dlg
        started = getattr(dlg, "recording_started", None)
        if started is not None:
            # 録画を始めた曲も「最近開いた楽曲」へ(窓を開いただけでは入れない)。
            started.connect(lambda p=path: self.library.note_played(p))
        dlg.finished.connect(lambda *_a, d=dlg, p=path: self._on_record_closed(d, p))
        dlg.show()

    def _on_record_closed(self, dlg, path):
        """録画の窓が閉じた。置き場を空け、難易度選択なら試聴をやり直す。"""
        owner = self._record_owner()
        if getattr(owner, "_record_dialog", None) is dlg:
            owner._record_dialog = None
        try:
            dlg.deleteLater()
        except RuntimeError:
            pass
        if (self.body.currentWidget() is self.difficulty and self.isVisible()
                and self.difficulty.path == path):
            self.start_preview(path)
            self.difficulty.setFocus()

    # ------------------------------------------------------------------
    # 難易度設定から開く、曲別の背景・ジャケット。
    art_dialog_builder = None  # 試験で差し替える。

    def _on_art(self, path, course):
        existing = self._art_dialog or self.record_dialog()
        if existing is not None:
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return
        if self._art_pending is not None:
            return
        self.stop_preview()
        self.difficulty.settings.btn_art.setEnabled(False)
        core = self._ensure_core()
        from neotja.constants import PLAY_MODE_WATCH
        try:
            ok = bool(core.load(path, course_key=course, play_mode=PLAY_MODE_WATCH))
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self.difficulty.settings.btn_art.setEnabled(True)
            self.start_preview(path)
            return
        self._art_pending = (path, course, time.monotonic())
        self._art_wait()

    def _art_wait(self):
        pending = self._art_pending
        if pending is None:
            return
        path, course, started = pending
        if (self._shutting_down or self._core is None
                or self.body.currentWidget() is not self.difficulty
                or self.difficulty.path != path):
            self._art_pending = None
            self.difficulty.settings.btn_art.setEnabled(True)
            return
        if not self._core.chart_ready():
            if time.monotonic() - started < self.RECORD_LOAD_TIMEOUT:
                QTimer.singleShot(50, self._art_wait)
                return
            self._art_pending = None
            self.difficulty.settings.btn_art.setEnabled(True)
            self.start_preview(path)
            return
        self._art_pending = None
        try:
            builder = self.art_dialog_builder
            if builder is None:
                from neotja.player.record import build_art_dialog as builder
            dlg = builder(self._core, path, self.cfg, self.window())
        except Exception as exc:  # noqa: BLE001
            self.difficulty.settings.btn_art.setEnabled(True)
            self.start_preview(path)
            if self.show_record_errors:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "背景・ジャケット", str(exc))
            return
        self._art_dialog = dlg
        dlg.setWindowModality(Qt.WindowModal)
        dlg.finished.connect(lambda result, d=dlg, p=path: self._on_art_closed(d, p, result))
        dlg.show()

    def _on_art_closed(self, dlg, path, result):
        if self._art_dialog is dlg:
            self._art_dialog = None
        self.difficulty.settings.btn_art.setEnabled(True)
        try:
            if result == QDialog.Accepted:
                from neotja.chart_art import set_record_background
                from neotja.player.record import matching_editor
                bg = dlg.background()
                # sidecarのbaseだけ更新し、歌詞ごとの絵や未保存編集を保持。
                set_record_background(self.cfg, path, bg)
                hidden = getattr(dlg, "jacket_hidden", None)
                if hidden is not None:
                    from neotja.chart_art import set_jacket_hidden
                    set_jacket_hidden(self.cfg, path, hidden())
                editor = matching_editor(self.window(), path)
                if editor is not None:
                    editor.set_jacket_base(bg.art)
                self._save_cb()
                if self.difficulty.path == path:
                    self.difficulty._load_art()
                    self.difficulty.update()
                self.library.refresh_thumb(path)
        except Exception as exc:  # noqa: BLE001
            if self.show_record_errors:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "背景・ジャケット", "保存できませんでした。\n%s" % exc)
        finally:
            dlg.deleteLater()
            if (not self._shutting_down and self.isVisible()
                    and self.body.currentWidget() is self.difficulty
                    and self.difficulty.path == path):
                self.start_preview(path)
                self.difficulty.settings.btn_art.setFocus()

    # ------------------------------------------------------------------
    # TJA を落とされたら、Editor で開かずに Player で選んだことにする
    # (窓の dropEvent まで上がると Editor が開いてしまう)。
    def dragEnterEvent(self, ev):
        if dropped_tja_path(ev):
            ev.acceptProposedAction()
            # 落とせる場所だと分かるように「TJAを開く」を光らせる(選曲の
            # 画面にいるときだけ。ほかの画面は切り替えない)。
            if self.body.currentWidget() is self.library and not self.body.is_fading():
                self.library.begin_drop_hint()
        else:
            super().dragEnterEvent(ev)

    def dragLeaveEvent(self, ev):
        self.library.end_drop_hint()
        super().dragLeaveEvent(ev)

    def dragMoveEvent(self, ev):
        if dropped_tja_path(ev):
            ev.acceptProposedAction()
        else:
            super().dragMoveEvent(ev)

    def dropEvent(self, ev):
        self.library.end_drop_hint()
        path = dropped_tja_path(ev)
        if not path or not os.path.isfile(path):
            super().dropEvent(ev)
            return
        ev.acceptProposedAction()
        self.show_opened(path)

    # ------------------------------------------------------------------
    def paintEvent(self, ev):
        """背景。ランチャーと同じ地色に、やわらかい光を2つ。

        大きさが変わるまで絵を使い回す。詳細モードでは右上の値の枠など
        透ける部品が重なっていて、それが塗り直されるたびにここまで呼ばれる
        (1回 2〜3ms、毎秒30回以上。2026-12-03 の計測)。"""
        key = (self.width(), self.height(), self.devicePixelRatioF())
        pm = getattr(self, "_bg_cache", None)
        if pm is None or getattr(self, "_bg_key", None) != key:
            from PySide6.QtGui import QPixmap
            dpr = key[2]
            pm = QPixmap(max(1, round(key[0] * dpr)), max(1, round(key[1] * dpr)))
            pm.setDevicePixelRatio(dpr)
            q = QPainter(pm)
            self._paint_bg(q)
            q.end()
            self._bg_cache, self._bg_key = pm, key
        p = QPainter(self)
        r = ev.rect()
        p.drawPixmap(r, pm, QRectF(r.x() * key[2], r.y() * key[2],
                                   r.width() * key[2], r.height() * key[2]).toRect())
        p.end()

    def _paint_bg(self, p):
        g = glass_colors()
        p.fillRect(self.rect(), QColor(28, 28, 29))
        w, h = self.width(), self.height()
        if w > 0 and h > 0:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            for (cx, cy, rad, col, a) in (
                    (w * 0.62, h * 0.30, max(300.0, w * 0.42), "#ffffff", 0.025),
                    (w * 0.15, h * 0.92, max(200.0, w * 0.25), "#ffffff", 0.0)):
                grad = QRadialGradient(cx, cy, rad)
                grad.setColorAt(0, _c(col, a))
                grad.setColorAt(0.55, _c(col, a * 0.35))
                grad.setColorAt(1, _c(col, 0))
                p.setBrush(QBrush(grad))
                p.drawEllipse(QPointF(cx, cy), rad, rad)

    def refresh_theme(self):
        self._bg_cache = None
        from neotja.player.difficulty import ui_family
        fam_qss = StartScreen._qss()
        self.setStyleSheet(fam_qss + library_qss() + """
        QLabel#playerName { color: %s; %s font-size: 22px; font-weight: 300; letter-spacing: 1px; }
        QWidget#playerTop { background-color: #121213; }
        QFrame#playerRule { background-color: #5a5a5b; border: none; }
        """ % (COLORS["fg_bright"],
               ('font-family: "%s";' % ui_family()) if ui_family() else ""))
        self._top_h = 0
        self._fit_top()
        self.library.refresh_theme()
        self.update()
