"""プレビューの再生画面(ゲーム画面)の動画書き出しダイアログ。

書き出し本体は neotja/recorder.py。ここは範囲・fps・画面サイズを決めて、
進捗と中止を面倒みるだけ。

**書き出し中もエディタを使える**ようにしてある。そのための作りは3つ:

  1) このダイアログはモーダルにしない(main_window は exec() ではなく
     show() で出す)。以前は exec() で出していたので、書き出しが終わるまで
     メインウィンドウのクリックもキー入力も一切通らなかった。
  2) 絵を描くところ(QWidget.render)は Qt の決まりで GUI スレッドからしか
     呼べない。ここは動かしようがないので、従来どおり QTimer で数コマずつ
     描いてはイベントループへ返す(_SLICE_SEC)。だから書き出し中も
     入力・再生・保存は普通に通る(描画のぶんだけ全体は少し重くなる)。
  3) Qt に触らない重い部分 — 曲のデコードと音声のオフライン合成、それに
     最後に ffmpeg がファイルを閉じ切るのを待つところ — はワーカースレッドへ
     追い出した(_Task)。ここは以前 GUI スレッドで同期に走らせていて、
     3分の曲だと開始時に2秒ほど完全に固まっていた。

画面を録画するのではなく1コマずつ描き直すので、書き出し中に譜面を編集しても、
他のウィンドウを重ねても、出来上がりには一切影響しない。
"""

import os
import threading
import traceback

import time

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QSpinBox, QVBoxLayout,
)

from neotja import recorder
from neotja import settings as settings_mod
from neotja.lyric_jacket import LyricJackets, jacket_segments
from neotja.theme import COLORS

# step() 1回あたりに使う時間の目安。絵を描くのは GUI スレッドでしかできないので
# (recorder.VideoRecording の説明を参照)、この長さだけ描いてはイベントループへ
# 戻る。16ms = 60fps 1コマぶんで、これなら操作の引っかかりは体感できない。
_SLICE_SEC = 0.016

# 画質は3択。
#   supersample: レーンは 908px 幅しかないので、そのまま引き伸ばすとぼやける。
#     この倍率で細かく描いてから縮小するため、輪郭が立つ。
# supersample は「出力解像度と同じ画素数で描く」値にしてある(720p は等倍、
# 1080p は 1.5 倍 = 1920x1080)。以前は両方 2 倍で描いてから ffmpeg 側で
# lanczos 縮小しており、出力の 4 倍(720p)/1.8 倍(1080p)の画素を毎コマ描いて
# 捨てていた。等倍にすると縮小フィルタ自体が不要になり、パイプに流す量も減る。
#
# 所要時間の目安に固定の係数は持たない。同じ画質でも PC の速さ・譜面の密度・
# スキンの有無で数倍変わるので、ダイアログを開いたときに実際に十数コマ捨て
# 描きして測る(_measure_costs / recorder.FrameCostProbe)。
QUALITY_PRESETS = [
    ("60 fps / 720p",  {"fps": 60,  "canvas": "720p",  "supersample": 1.0,
                        "preset": "veryfast"}),
    ("60 fps / 1080p", {"fps": 60, "canvas": "1080p", "supersample": 1.5,
                        "preset": "veryfast"}),
    ("120 fps / 1080p", {"fps": 120, "canvas": "1080p", "supersample": 1.5,
                         "preset": "veryfast"}),
]
DEFAULT_QUALITY = 1        # 既定は 60fps/1080p(速度と画質のつり合いが良い)

# 見積もりの捨て描き。warmup を必ず捨てるのは、最初の1コマがフォント/スキンの
# 初回読み込みで 100ms〜1秒かかるうえ、裏で回している x264 が走り出して
# 先読みの枠(20〜30コマ)を埋めきるまでは速さが落ち着かないため。ffmpeg 側の
# 速さもこの後ろで数える(recorder.FrameCostProbe の説明)ので、以前の 8+24 コマ
# では足りない。1コマ 10〜30ms なので 1画質あたり 1〜3 秒。
_PROBE_WARMUP = 30
_PROBE_SAMPLES = 48
# 見積もり中に1回の QTimer で測るコマ数。これを跨いでイベントループへ戻るので
# 「見積もり中...」の表示や閉じるボタンが効いたままになる。
_PROBE_CHUNK = 3
# 書き出し中の進み具合の表示を書き換える間隔(秒)。毎コマ書き換えると、
# 文字と棒の描き直しが1コマごとに挟まり、書き出しそのものが2割ほど遅く
# なっていた(見積もりの捨て描きにはこの描き直しが無いので、そのぶん
# 見積もりとも合わなくなる)。
_PROGRESS_SEC = 0.1
# 見積もりに効く設定(背景・ジャケットの枚数・切り替えの回数)が変わって
# いないかを見に行く間隔(ミリ秒)。歌詞のジャケットは作譜ペインで付け外し
# するので、この窓からは変わった瞬間が分からない。
_COST_KEY_POLL_MS = 1000

# 同時再生の録画で背景の欄に出す説明(利用者の決定 2026-11-14)。
_MULTI_NO_BG_TIP = "同時再生の録画では背景とジャケットは使いません"


class _Task(QThread):
    """裏で1つだけ仕事をして、結果かエラーを返すだけのスレッド。

    録画のうち **Qt に一切触らない部分** をここへ載せる。具体的には
    recorder.prepare_recording(曲のデコードと音声合成)と、
    VideoRecording.finish()/abort()(ffmpeg の閉じ待ち)。どちらも
    subprocess と numpy しか使わないので、GUI スレッドの外で安全に走る。

    逆に絵を描く step() は絶対にここへ載せない。QWidget.render() は GUI
    スレッド専用で、別スレッドから呼ぶとその場で落ちる。

    結果は Signal で返す。別スレッドから GUI スレッドの QObject へ繋いだ
    シグナルは Qt が自動でキュー接続にしてくれるので、受け側(スロット)は
    GUI スレッドで動く = そこでウィジェットを触ってよい。

    **中止できる**: cancel に「仕事を中断させる呼び出し」を渡しておくと
    cancel() でそれを呼ぶ(下ごしらえなら recorder.CancelToken.cancel で
    ffmpeg を殺す)。中断させたぶんのエラーは ng では返さない — 頼んだのは
    こちらなので、失敗として見せるとおかしなことになる。代わりに
    cancelled を出す。

    **やりかけの後始末**: 中止が間に合わず仕事が仕上がってしまったときは、
    もう受け取り手が居ない。放っておくと一時ファイルが %TEMP% に残るので、
    discard(結果を捨てる呼び出し)を渡してもらってここで片付ける。"""

    ok = Signal(object)
    ng = Signal(str)
    cancelled = Signal()

    def __init__(self, fn, parent=None, cancel=None, discard=None):
        super().__init__(parent)
        self._fn = fn
        self._cancel_fn = cancel
        self._discard_fn = discard
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._result = None          # 渡しそびれた結果(discard_result が捨てる)

    def cancel(self):
        """中止を頼む(GUI スレッドから呼ぶ)。すぐ返る。

        worker_util.detach_worker も cancel があれば呼んでくれるので、
        待ち切れずに待機所へ預けたワーカーもここで止まる。"""
        self._cancelled.set()
        if self._cancel_fn is None:
            return
        try:
            self._cancel_fn()
        except BaseException:           # noqa: BLE001  止められなくても進む
            traceback.print_exc()

    def discard_result(self):
        """渡しそびれた結果を捨てる。無ければ何もしない(何度呼んでもよい)。"""
        with self._lock:
            result, self._result = self._result, None
        if result is None or self._discard_fn is None:
            return
        try:
            self._discard_fn(result)
        except BaseException:           # noqa: BLE001
            traceback.print_exc()

    def run(self):
        try:
            result = self._fn()
        except BaseException as e:      # noqa: BLE001  何が出ても UI へ返す
            if self._cancelled.is_set():
                self.cancelled.emit()   # こちらが止めたのだから失敗ではない
                return
            traceback.print_exc()
            self.ng.emit(str(e) or e.__class__.__name__)
            return
        if self._cancelled.is_set():
            # 止める前に仕上がってしまった。受け側は畳んだあとなので後始末する。
            with self._lock:
                self._result = result
            self.discard_result()
            self.cancelled.emit()
            return
        # 出来上がりをここにも控えておく。emit した直後に窓が閉じられると
        # キューに積んだシグナルは配られずに捨てられ、受け側が discard()
        # する機会が無くなるため(abort_now が discard_result で拾う)。
        with self._lock:
            self._result = result
        self.ok.emit(result)


def _join_task(task, timeout_ms=5000):
    """走っているワーカーを畳む。終わらなければ待機所へ預ける。

    アプリ終了時にここで無条件に待ち続けると「閉じたのにプロセスが残る」に
    なるし、待たずに捨てると QThread が
    "Destroyed while thread is still running" でアプリごと落とす。そこで
    しばらく待ち、それでも終わらなければ worker_util の待機所へ移して
    自力で終わってもらう(参照が残るので GC されない)。"""
    if task is None:
        return
    try:
        if not task.isRunning():
            return
    except RuntimeError:
        return
    if not task.wait(timeout_ms):
        from neotja.worker_util import detach_worker
        detach_worker(task)


def _estimate_text(seconds):
    """所要時間の目安の文言。速い/きれいといった言い回しではなく、
    実際にどれだけ待つのかを分で出す。"""
    if seconds < 60.0:
        return "1分未満"
    return "%d分" % round(seconds / 60.0)


class RecordDialog(QDialog):
    #: 書き出しを始めた(確認を通って準備に入った)。Player が「最近開いた
    #: 楽曲」へ入れるのに使う。Editor は使わない。
    recording_started = Signal()

    """書き出す範囲と画質を決めて動画を作る。

    描画に使うウィジェットは、いま見えているプレビューとは別に画面外へ用意する
    (recorder.make_offline_widget)。そのため書き出し中も再生位置やコースは
    動かないし、途中で編集しても出来上がりは始めた時点の譜面のまま。

    **譜面のスナップショットについて**: ここへ渡ってくる preview_data は
    main_window.open_video_recorder が analyzer.build_preview_timeline で
    その場から作り直した新しい dict で、数値と文字列の入れ子しか入っていない
    (エディタの状態を指す参照は持たない)。つまり渡された時点で既に
    「開いたときの譜面の写し」になっている。だから deepcopy はしない —
    数万音符ぶんを丸ごと複製する費用に見合わないうえ、書き換える者が
    いないものを守っても意味がないため。画面外ウィジェットにもこの写しを
    そのまま持たせるので、書き出し中にエディタで譜面をいくら編集しても
    出来上がりは変わらない。"""

    def __init__(self, main_window, preview_data, offset, song_path,
                 song_seconds, default_dir, parent=None, layout="game",
                 multi_previews=None, title="", bg_path=None, allow_bg_defaults=True):
        super().__init__(parent or main_window)
        # モーダルにしない。書き出し中にメインウィンドウを触れるようにするのが
        # 目的なので、ここで入力を横取りしてはいけない(呼び出し側も exec() では
        # なく show() で出すこと)。
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self._mw = main_window
        self._allow_bg_defaults = bool(allow_bg_defaults)
        self._chart_path = str(getattr(main_window, "current_file", "") or "")
        self._preview = preview_data or {}
        self._offset = offset
        self._song = song_path
        # 何を録るか。"game" は本家レイアウトの 1280x720、"wave" は音声波形
        # モードの見た目(上=ゲーム画面 / 下=波形・譜面・命令)。録画を始めた
        # ときのモードで決まる。
        self._layout = layout if layout in ("game", "wave", "multi") else "game"
        #: 同時再生("multi")のときの、難易度ごとの preview_data(並べ順)。
        #: 2本に満たなければ同時再生として成立しないので、ふつうの録画に戻す。
        self._multi_previews = list(multi_previews or [])
        if self._layout == "multi" and len(self._multi_previews) < 2:
            self._layout = "game"
        #: 同時再生で打音を切ってある帯の番号(コース記号を押したもの)。
        #: 録画の打音にも混ぜない。並びは書き出しを開いた時点の写し。
        self._multi_muted = self._read_multi_muted()
        self._rec = None            # 進行中の VideoRecording
        self._widget = None         # 画面外の描画用ウィジェット
        self._cancel = False
        self._t0 = 0.0
        # 裏で回している下ごしらえ / 後始末。どちらか動いていれば「書き出し中」。
        self._prep_task = None
        self._fin_task = None
        self._pending = None        # 下ごしらえ待ちのあいだ覚えておく (出力先, 画質)
        # 所要時間の見積もり用。画質ごとに「1コマ何ms か」と「最後に ffmpeg が
        # 吐き切るまで何秒か」の実測を貯める。鍵は (supersample, 出来上がりの
        # 大きさ, fps)。以前は supersample だけで分けていて、1080p の 60fps と
        # 120fps を同じ数字で済ませ、しかも測るときの大きさと fps は**その時
        # 選んでいた画質**のものを使っていた(720p の数字を 1080p の ffmpeg で
        # 測ることがあった)。ffmpeg 側の重さは大きさと fps で変わるので分ける。
        self._cost_ms = {}
        self._probe = None
        self._probe_key = None
        self._probe_queue = []
        #: 見積もりを測ったときの設定の鍵(recorder.cost_key)。変われば測り直す。
        self._cost_key = None
        self._bg_dialog_open = False
        self._last_progress = 0.0
        self._lead_sec = None
        self._probe_timer = QTimer(self)
        self._probe_timer.setInterval(0)
        self._probe_timer.timeout.connect(self._probe_tick)
        # step() 1回で描くコマ数。1コマの実測から毎回調整するので、最初は
        # 必ず 1 から始める(いきなり多めに描くと初回だけ引っかかる)。
        self._batch = 1
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._tick)
        self.setWindowTitle("動画を書き出す")
        self.resize(560, 340)

        # プレビュー側の長さは音源の読み込みが済むまで 0 のことがある。
        # そのままだと範囲が「0秒〜0秒」になって何も書き出せないので、
        # 音源そのものに聞き直す。
        if song_seconds <= 0.0:
            song_seconds = recorder.probe_song_seconds(song_path)
        self._song_seconds = song_seconds

        # 小節線の時刻(音源時刻)。bar_times は小節ごとに1件・譜面時刻なので、
        # OFFSET を引いて音源時刻に直す(VideoRecording の start_sec/end_sec は
        # 音源時刻)。0秒より前・曲の終わりより後ろに出る小節もあるので、
        # ここで曲の長さの中へ押し込んでおく。
        # 上を曲の長さで頭打ちにはしない。譜面のほうが音源より長いことは
        # ふつうにあり(音源が途中で切れている等)、丸めてしまうと終わりの
        # 数小節がすべて同じ時刻に潰れて選べなくなる。
        self._bar_starts = [
            max(float(t) - float(offset), 0.0)
            for t, *_rest in (self._preview.get("bar_times") or [])
        ]
        self._bar_count = len(self._bar_starts)
        # 譜面そのものの終わり(=最終小節が終わる時刻、音源時刻)。
        #
        # bar_times は小節の**開始**時刻しか持っていないので、最終小節の
        # 終わりは自分で足す必要がある。1小節の長さは 240/BPM × 拍子 なので、
        # 最後の小節線の BPM と、その時点の #MEASURE から出す。
        #
        # 区間で最終小節を選んだときの終わりに使う。
        self._chart_end_sec = self._compute_chart_end(offset, song_seconds)
        # 曲全体を録るときの終わり。最後の小節が終わってから、基本BPMの
        # 1 小節ぶん(240/BPM 秒)を足したところ(recorder.full_record_end、
        # 利用者の指定 2026-11-15)。音源の長さでは延ばさない。曲が先に
        # 終わったら残りは無音で、画面はそのまま流れる。
        self._full_end_sec = recorder.full_record_end(
            self._preview, offset, song_seconds)
        # ふつうの1本の画面で録るときは曲の終わりの演出が映るので、演出が
        # 終わるまで(声が鳴り終わるまで)は録る。以前の終わりだと演出の途中で
        # 切れていた(利用者の指定 2026-12-22)。
        # 演出の始まりは「最終小節の後」(既定)か「最終ノーツの後」を選べる
        # (利用者の指定 2026-12-22)。選び直すと録画の終わりも変わる。
        self._song_seconds_for_head = song_seconds
        self._base_full_end_sec = self._full_end_sec
        anchor = main_window.config_data.get("record_end_effect_anchor", "bar")
        self._end_anchor = anchor if anchor in ("bar", "note") else "bar"

        layout = QVBoxLayout(self)
        self._head = QLabel()
        self._head.setStyleSheet("font-weight: bold;")
        layout.addWidget(self._head)
        self._recalc_full_end()

        form = QFormLayout()

        # 範囲は小節番号で決める。秒で選ばせないのは、譜面を作っている側が
        # 見ているのは常に小節番号だから(「サビの 65 小節から」と考える)。
        # bar_times が空(音源だけで譜面が無い等)のときは選びようがないので、
        # 従来どおり「曲全体」のラベルだけ出す。
        self.sp_start = None
        self.sp_end = None
        self.lbl_range = QLabel()
        self.lbl_range.setStyleSheet(f"color: {COLORS['fg_dim']};")
        if self._bar_count >= 1:
            box = QVBoxLayout()
            box.setContentsMargins(0, 0, 0, 0)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            self.sp_start = QSpinBox()
            self.sp_end = QSpinBox()
            for sp in (self.sp_start, self.sp_end):
                sp.setRange(1, self._bar_count)
                sp.setAccelerated(True)          # 押しっぱなしで速く送れる
            self.sp_start.setValue(1)
            self.sp_end.setValue(self._bar_count)
            # 開始 > 終了 を作れないよう、互いの上限/下限で押さえる。値を
            # 弾くのではなく範囲そのものを狭めるので、上下ボタンでも入力でも
            # ひっくり返らない。
            self.sp_start.valueChanged.connect(self._on_range_changed)
            self.sp_end.valueChanged.connect(self._on_range_changed)
            row.addWidget(self.sp_start)
            row.addWidget(QLabel("〜"))
            row.addWidget(self.sp_end)
            row.addWidget(QLabel(f"小節  / 全{self._bar_count}小節"))
            row.addStretch(1)
            box.addLayout(row)
            box.addWidget(self.lbl_range)
            form.addRow("範囲", box)
        else:
            self.lbl_range.setText(
                f"曲全体（0 〜 {self._full_end_sec:.1f} 秒）")
            self.lbl_range.setStyleSheet("font-weight: bold;")
            form.addRow("範囲", self.lbl_range)
        self._update_range_label()

        self.cb_quality = QComboBox()
        for label, cfgq in QUALITY_PRESETS:
            # 実測が出るまでは「見積もり中...」。_refresh_estimates が書き換える。
            self.cb_quality.addItem(f"{label}（見積もり中...）", cfgq)
        self.cb_quality.setCurrentIndex(DEFAULT_QUALITY)
        self.cb_quality.currentIndexChanged.connect(self._update_estimate)
        form.addRow("画質", self.cb_quality)

        # 打音は必ず入れる(選ぶ欄は消した。利用者の指定 2026-12-22)。

        # 曲の終わりの演出(ドンダフルコンボ等)の声。画面に演出が出る録り方
        # (ふつうの1本の画面)のときだけ効く。
        self.chk_end_voice = QCheckBox("クリアボイスを入れる")
        self.chk_end_voice.setChecked(bool(
            main_window.config_data.get("clear_voice_enabled", True)))
        form.addRow("", self.chk_end_voice)

        # 曲の終わりの演出を始める位置。画面に演出が出る録り方のときだけ。
        self.cb_end_anchor = QComboBox()
        self.cb_end_anchor.addItem("最終小節の後", "bar")
        self.cb_end_anchor.addItem("最終ノーツの後", "note")
        self.cb_end_anchor.setCurrentIndex(max(0, self.cb_end_anchor.findData(self._end_anchor)))
        self.cb_end_anchor.currentIndexChanged.connect(self._on_end_anchor_changed)
        if self._layout == "game":
            form.addRow("クリア演出", self.cb_end_anchor)
        else:
            self.cb_end_anchor.setVisible(False)

        self.cb_loud = QComboBox()
        self.cb_loud.addItem("自動（-14 LUFS）", "auto")
        self.cb_loud.addItem("通常", "keep")
        self.cb_loud.setCurrentIndex(max(0, self.cb_loud.findData(
            main_window.config_data.get("record_loudness", "auto"))))
        self.cb_loud.setToolTip("自動は、大きすぎる音を下げるだけです。小さい曲は上げません。")
        form.addRow("音量", self.cb_loud)

        # ---- 背景(動画・画像) ----
        # 画面を描いてから合成するのではなく、ffmpeg が「背景の上に
        # 画面を重ねる」。画面側は背景を描かず透明のまま残す。
        # **背景の音は入れない**(利用者の決定: 音は譜面の曲 + 打音だけ)。
        # 中身は専用の窓で決める(利用者の指定 2026-10-24「背景は専用の
        # 画面で調整したい」)。ここに残すのは「いま何を敷くか」だけ。
        cfg0 = main_window.config_data
        self._bg = recorder.RecordBackground(
            cfg0.get("rec_bg_path", ""),
            offset=cfg0.get("rec_bg_offset", 0.0),
            dim=float(cfg0.get("rec_bg_dim", 0) or 0) / 100.0,
            lane=float(cfg0.get("rec_bg_lane", 100) or 100) / 100.0,
            fade_in=cfg0.get("rec_bg_fade_in", 0.0),
            fade_out=cfg0.get("rec_bg_fade_out", 0.0),
            fade_target=cfg0.get("rec_bg_fade_target", "all"),
            art=cfg0.get("rec_bg_art", ""),
            art_pct=cfg0.get("rec_bg_art_pct", 30.0),
            art_pad=cfg0.get("rec_bg_art_pad", 24),
            art_x=cfg0.get("rec_bg_art_x", recorder.ART_POS_DEFAULT[0]),
            art_y=cfg0.get("rec_bg_art_y", recorder.ART_POS_DEFAULT[1]),
            art_edge=cfg0.get("rec_bg_art_edge", 6),
            art_edge_color=cfg0.get("rec_bg_art_edge_color", "#ffffff"),
            wave=cfg0.get("rec_bg_wave", False),
            wave_pct=cfg0.get("rec_bg_wave_pct", 15.0),
            wave_color=cfg0.get("rec_bg_wave_color", "#ffb300"),
            wave_alpha=cfg0.get("rec_bg_wave_alpha", 70),
            motion=cfg0.get("rec_bg_motion", "keep"),
            show_dancers=cfg0.get("rec_bg_show_dancers", False),
            show_mob=cfg0.get("rec_bg_show_mob", False))
        # 「既定にする」で覚えた見た目があれば、そちらを上から当てる
        # (利用者の指定 2026-11-06)。絵の道はそのまま。
        self._bg = recorder.bg_with_defaults(
            self._bg, cfg0.get("rec_bg_default"))
        # 呼び出し側が「この譜面の背景」を持っていれば、それを最初の背景に
        # する(Player: 譜面ごとの背景 player_chart_art)。渡されなければ
        # 今までどおり共通の設定(rec_bg_path)。Editor は渡さない。
        if bg_path:
            self._bg.path = str(bg_path)
        # ジャケットの欄は**この譜面の基本ジャケット**(利用者の決定
        # 2026-11-13)。譜面の隣の .jacket.json の base に覚え、無ければ
        # 今までの共通の設定(rec_bg_art)を出す。歌詞ごとの絵との切り替えは
        # _bg_now が組み立てる。
        self._art_global = str(cfg0.get("rec_bg_art", "") or "")
        jk = getattr(main_window, "lyric_jackets", None)
        self._bg.art = (jk.base if jk is not None and jk.base
                        else self._art_global)
        #: 窓を開いたときに欄に出した値。変えたときだけ譜面へ書く(見て
        #: 閉じただけで共通の値が譜面の基本へ写り、対応表ができてしまう
        #: のを防ぐ)。
        from neotja.chart_art import record_background
        self._bg = record_background(cfg0, self._chart_path, self._bg)
        # Editor の未保存の基本ジャケットはディスクより新しい。
        if jk is not None and getattr(main_window, "_jacket_dirty", False):
            self._bg.art = jk.base
        self._art_shown = self._bg.art
        bg_row = QHBoxLayout()
        self.ed_bg = QLineEdit(self._bg.path)
        self.ed_bg.setReadOnly(True)      # 触るのは窓のほう
        self.ed_bg.setPlaceholderText(
            "なし（動画 mp4/webm/mov・画像 png/jpg）")
        self.btn_bg = QPushButton("背景...")
        self.btn_bg.clicked.connect(self._open_bg_dialog)
        bg_row.addWidget(self.ed_bg, 1)
        bg_row.addWidget(self.btn_bg)
        form.addRow("背景", bg_row)
        # 同時再生の録画では背景もジャケットも使わない(利用者の決定
        # 2026-11-14)。同時再生の画面は全面を黒で塗るので、下に敷いても
        # 見えないうえ ffmpeg の仕事だけ増える。覚えている設定は消さない
        # (ふつうの録画ではそのまま使う)。実際に渡すのは _bg_used。
        if self._layout == "multi":
            for w in (self.ed_bg, self.btn_bg):
                w.setEnabled(False)
                w.setToolTip(_MULTI_NO_BG_TIP)
        # 「背景...」は**いつでも押せる**。以前は細かい欄(開始位置・暗さ)を
        # 背景が空のあいだ灰色にしていて、欄を窓へまとめたときにその仕掛けを
        # ボタンへ残してしまった。空のときこそ開きたいので、押せなくなると
        # 一生選べない(利用者の報告 2026-10-25)。録画中かどうかは
        # _open_bg_dialog の中で見る。
        self.ed_bg.textChanged.connect(self._check_cost_key)
        self._cost_key = recorder.cost_key(self._bg_used())
        # 歌詞のジャケットは作譜ペインで付け外しされ、その知らせはここへ
        # 来ないので、開いているあいだは鍵を時々見に行く(_check_cost_key)。
        self._key_timer = QTimer(self)
        self._key_timer.setInterval(_COST_KEY_POLL_MS)
        self._key_timer.timeout.connect(self._check_cost_key)
        self._key_timer.start()

        # ---- 動画タイトル(利用者の指定 2026-11-13) ----
        # 保存するファイル名・mp4 の title・背景の窓の PNG の名前を、この欄
        # ひとつで揃える。既定は譜面の TITLE、無ければ譜面ファイルの名前。
        # 欄を書き換えると保存先の**名前だけ**が付け直される(フォルダと
        # 拡張子はそのまま)。保存先の名前を自分で書き換えた人の入力は、
        # 次にタイトルを触るまでそのまま残す(_on_title_edited)。
        chart_stem = os.path.splitext(
            os.path.basename(self._mw.current_file or ""))[0]
        self.ed_title = QLineEdit(str(title or "").strip() or chart_stem
                                  or "chart")
        self.ed_title.setPlaceholderText("動画の題名（ファイル名にも使います）")
        self.ed_title.textEdited.connect(self._on_title_edited)
        form.addRow("動画タイトル", self.ed_title)

        path_row = QHBoxLayout()
        self._auto_path = os.path.join(
            self._resolve_out_dir(main_window.config_data, default_dir),
            self._default_name())
        self.ed_path = QLineEdit(self._auto_path)
        btn_browse = QPushButton("参照...")
        btn_browse.clicked.connect(self._browse)
        path_row.addWidget(self.ed_path)
        path_row.addWidget(btn_browse)
        form.addRow("保存先", path_row)

        layout.addLayout(form)

        self.lbl_status = QLabel()
        self._update_estimate()
        self.lbl_status.setStyleSheet(f"color: {COLORS['fg_dim']};")
        layout.addWidget(self.lbl_status)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setVisible(False)
        layout.addWidget(self.bar)

        self.buttons = QDialogButtonBox()
        self.btn_start = self.buttons.addButton("書き出す", QDialogButtonBox.AcceptRole)
        self.btn_close = self.buttons.addButton("閉じる", QDialogButtonBox.RejectRole)
        self.btn_start.clicked.connect(self._start)
        self.btn_close.clicked.connect(self.reject)
        layout.addWidget(self.buttons)

        # 見積もりはダイアログが出てから始める。描画用ウィジェットの用意
        # (スキンの読み込み)だけで数百ms かかることがあり、__init__ の中で
        # やると「メニューを押したのに窓が出ない」時間になってしまう。
        QTimer.singleShot(0, self._begin_measure)

    # ---- 背景 ----------------------------------------------------
    def _check_cost_key(self):
        """1コマの重さに効く設定が変わっていたら、見積もりを測り直す。

        背景の有無・ジャケットの枚数・切り替え(フェード)の回数で ffmpeg の
        フィルタが変わり、1コマの重さが何割も動く。以前は背景の道が
        変わったときしか測り直さず、ジャケットを付けても切り替えを足しても
        前の数字のまま(=短く)出ていた。

        背景の窓を閉じたとき・背景の欄が変わったとき・開いているあいだ
        1秒ごと(作譜ペインでのジャケットの付け外し)に呼ぶ。鍵
        (recorder.cost_key)が同じなら何もしない。"""
        if self.is_busy() or self._bg_dialog_open:
            return
        key = recorder.cost_key(self._bg_used())
        if key == self._cost_key:
            return
        self._cost_key = key
        self._cost_ms.clear()
        self._cancel_measure()
        self._refresh_estimates()
        QTimer.singleShot(0, self._begin_measure)

    def _canvas_now(self):
        """いま選んでいる画質の出来上がりの大きさ。native なら None。"""
        q = self.cb_quality.currentData() or {}
        return recorder.CANVAS_PRESETS.get(q.get("canvas", "720p"))

    def _bg_now(self):
        """いま決まっている背景。path が空なら「背景なし」。

        歌詞に合わせたジャケットの切り替え(art_track)はここで付け直す —
        窓を開いたまま作譜ペインで付け外しされても、書き出すときの表を使う。"""
        self._bg.art_track = self._art_track(self._bg.art)
        return self._bg

    def _bg_used(self):
        """見積もりと書き出しに実際に渡す背景。

        同時再生では背景もジャケットも使わない(利用者の決定 2026-11-14)
        ので、何も付いていない RecordBackground(背景なしの経路)を返す。
        覚えている設定(self._bg)はそのまま残る。"""
        if self._layout == "multi":
            return recorder.RecordBackground()
        bg = self._bg_now()
        if self._chart_path and bg.art:
            # Player で「ジャケットを表示しない」にした曲は、録画にも入れない
            # (道は覚えたまま。覚えている設定 self._bg は変えない)。
            from neotja.chart_art import jacket_hidden
            if jacket_hidden(self._mw.config_data, self._chart_path):
                import copy
                bg = copy.copy(bg)
                bg.art = ""
                bg.art_track = []
        return bg

    def _art_track(self, base):
        """録るコースの歌詞から、ジャケットの区切り(音源の秒)を作る。

        歌詞は preview_data の "lyrics"(譜面時刻)なので、打音の予定と
        同じく OFFSET を引いて音源の秒にする(recorder の
        hit_schedule_from_preview と同じ直し方)。録画の頭(助走)からの
        秒へ直すのは recorder 側(VideoRecording の start_sec)。
        切り替えるものが無ければ [](今までどおり base を1枚)。
        見つからない絵は付いていない扱い(その帯は基本ジャケット)。"""
        jk = getattr(self._mw, "lyric_jackets", None)
        lyrics = self._preview.get("lyrics") or []
        if jk is None or not jk.lyrics or not lyrics:
            return []
        use = LyricJackets(base, {k: v for k, v in jk.lyrics.items()
                                  if os.path.exists(v)})
        if not use.lyrics:
            return []
        off = float(self._offset or 0.0)
        segs = jacket_segments([(float(t) - off, txt) for t, txt in lyrics],
                               use)
        return segs if len(segs) > 1 else []

    def _open_bg_dialog(self):
        """背景を決める窓を開く。

        見本は**本番と同じ大きさ**で重ねたいので、見積もりに使っている
        描画用ウィジェットをそのまま貸す。offline モードの入り切りが
        ぶつかるため、見積もりは先に止める。"""
        from neotja.dialogs.record_bg_dialog import RecordBackgroundDialog
        if self.is_busy() or self._layout == "multi":
            return
        self._cancel_measure()
        if self._widget is None:
            self._widget = self._make_widget()
        start_sec, end_sec = self._range_secs()
        dlg = RecordBackgroundDialog(self, lambda: self._widget,
                                     max(0.1, end_sec - start_sec), self._bg,
                                     out_dir=os.path.dirname(self._auto_path),
                                     song_path=self._song,
                                     canvas_wh=self._canvas_now(),
                                     art_track=self._art_track,
                                     chart_path=self._mw.current_file or "",
                                     file_title=self._file_title(),
                                     allow_defaults=self._allow_bg_defaults,
                                     art_note=(
                                         "この譜面の基本ジャケット。歌詞に"
                                         "ジャケットを付けた所では、その絵に"
                                         "切り替わります。"))
        # 開いているあいだは見積もりの測り直しを仕掛けない(ウィジェットを
        # 窓の見本と取り合うため)。閉じたら、変わっていれば測り直し、
        # 変わっていなくても止めた測りの続きをやる(_schedule_measure)。
        # 以前は「キャンセルで閉じる」と止めた見積もりがそのままになり、
        # 画質の欄が「見積もり中...」から動かなかった。
        self._bg_dialog_open = True
        try:
            accepted = dlg.exec() == QDialog.Accepted
        finally:
            self._bg_dialog_open = False
        try:
            if accepted:
                self._bg = dlg.background()
                self.ed_bg.setText(self._bg.path)
                if self._bg.art != self._art_shown:
                    # 変えたときだけ譜面の基本へ(上の _art_shown の説明)。保存で
                    # .jacket.json に書かれ、未保存の印も付く。
                    setter = getattr(self._mw, "set_jacket_base", None)
                    if setter is not None:
                        setter(self._bg.art)
                    self._art_shown = self._bg.art
                if self._chart_path:
                    from neotja.chart_art import set_record_background
                    set_record_background(self._mw.config_data, self._chart_path,
                                          self._bg, save_jacket=False)
                    settings_mod.save_settings(self._mw.config_data)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "背景・ジャケット", str(exc))
        # 閉じた窓は消す。この窓を親にしたまま残すと、開くたびに1つずつ
        # 溜まり、どれも画面外の画面を見張ったまま生き続ける
        # (利用者の報告 2026-11-13 の固まり・落ち)。
        dlg.deleteLater()
        # 道が同じでもジャケットや暗さが変わっていることがある(textChanged
        # は道しか見ていない)ので、鍵で確かめる。
        self._check_cost_key()
        self._schedule_measure()

    @staticmethod
    def _resolve_out_dir(cfg, default_dir):
        """保存先の既定を決める。順番は
        「環境設定の保存先 → 前回使った場所 → 呼び出し側が渡した場所
        (TJA と同じフォルダ、無ければホーム)」。

        ユーザーが明示した指定を履歴より先に見るのが肝で、こうしておけば
        よそへ一度書き出しても、次に開いたときは環境設定の場所へ戻る。
        実在しないフォルダ(外付けを外した等)は飛ばす。"""
        for cand in (cfg.get("record_output_dir", ""),
                     cfg.get("record_last_dir", "")):
            if cand and os.path.isdir(cand):
                return cand
        # まだどこも選んでいなければ、exe の横の ユーザーデータ/録画
        # (2026-11-19。譜面のフォルダや Temp に書いて間違えて消す事故を防ぐ)。
        # 作れなければ呼び出し側が渡した場所。
        from neotja import user_dirs
        try:
            return str(user_dirs.user_dir("recordings"))
        except OSError:
            return default_dir

    def _title_text(self):
        """動画タイトル(前後の空白は落とす)。"""
        return self.ed_title.text().strip()

    def _file_title(self):
        """動画タイトルをファイル名に使える形にしたもの(PNG の名前にも使う)。"""
        fallback = os.path.splitext(
            os.path.basename(self._mw.current_file or "chart"))[0] or "chart"
        return recorder.safe_file_stem(self._title_text(), fallback)

    def _default_name(self, ext=".mp4"):
        """既定のファイル名「<動画タイトル>.mp4」。

        区間を切ったときだけ小節番号を足す。曲全体と同じ名前にすると、
        サビだけ書き出したときに全体の動画を上書きしかねないため。"""
        tail = ""
        if not self._is_full_range():
            tail = f"_m{self.sp_start.value()}-{self.sp_end.value()}"
        return f"{self._file_title()}{tail}{ext}"

    def _rename_path(self):
        """保存先の名前だけをタイトル(と区間)から付け直す。フォルダと
        拡張子は欄に入っているものを残す。"""
        cur = self.ed_path.text().strip() or self._auto_path
        folder = os.path.dirname(cur) or os.path.dirname(self._auto_path)
        ext = os.path.splitext(cur)[1] or ".mp4"
        self._auto_path = os.path.join(folder, self._default_name(ext))
        self.ed_path.setText(self._auto_path)

    def _on_title_edited(self, _text):
        """タイトルを書き換えた。保存先の名前を必ず追従させる(ファイル名は
        タイトルと同じ、が約束なので、自分で変えた名前より優先する)。"""
        self._rename_path()

    def _compute_chart_end(self, offset, song_seconds):
        """最終小節が終わる時刻(音源時刻)。中身は recorder へ移した
        (まとめて録画でも同じ計算が要るため)。"""
        return recorder.chart_end_seconds(self._preview, offset,
                                          fallback=song_seconds)

    def _read_multi_muted(self):
        """画面の同時再生で打音を切ってある帯の番号を読む。

        録画の帯は画面と同じ並び(preview_dock.multi_previews)で作られて
        いるので、番号はそのまま使える。読めないとき・本数が合わないときは
        何も切らない(並べた難易度を全部鳴らす)。"""
        if self._layout != "multi":
            return []
        pd = getattr(self._mw, "preview_dock", None)
        try:
            keys = list(getattr(pd, "_multi_keys", None) or [])
            if len(keys) != len(self._multi_previews):
                return []
            return list(pd._muted_band_indices())
        except Exception:  # noqa: BLE001
            return []

    def _make_widget(self):
        """画面外の描画用ウィジェットを作る。録画を始めたときのモードで
        中身が変わる。

        音声波形モードのときは波形(WaveformMips)が要るが、それは曲を
        デコードして初めて手に入る。ここではまだ無いので波形の線は出ない
        まま作り、下ごしらえが済んだ時点(_on_prepared)で流し込む。見積もりの
        捨て描きはこの時点で始まるので、待たせないためにこうしてある。"""
        cfg = self._mw.config_data
        se = cfg.get("se_text_enabled", True)
        if self._layout == "multi":
            return recorder.make_offline_multi_widget(
                self._multi_previews, self._offset, se)
        if self._layout == "wave":
            return recorder.make_offline_wave_widget(
                self._preview, self._offset, mips=None, se_text_enabled=se)
        w = recorder.make_offline_widget(self._preview, self._offset, se)
        w.end_effect_anchor = self._end_anchor
        return w

    # ------------------------------------------------------------------
    # 書き出す区間
    # ------------------------------------------------------------------
    def _is_full_range(self):
        """1 〜 最終小節(＝曲全体)か。"""
        if self.sp_start is None or self.sp_end is None:
            return True
        return self.sp_start.value() == 1 and self.sp_end.value() == self._bar_count

    def _range_secs(self):
        """書き出す区間を音源時刻の (start_sec, end_sec) で返す。

        全体のときは (0.0, 最後の小節の終わり + 基本BPMの 1 小節ぶん)
        (recorder.full_record_end)。音源がそれより長くてもそこで切る。

        区間を選んだときは、その区間のまま(余白は足さない)。"""
        if self._is_full_range():
            return 0.0, self._full_end_sec
        s = self.sp_start.value()
        e = self.sp_end.value()
        start = self._bar_starts[s - 1]
        # 終了小節の「終わり」は次の小節線。最終小節を選んだときは曲の終わりまで。
        end = (self._bar_starts[e] if e < self._bar_count
               else self._chart_end_sec)
        return start, max(start, end)

    def _range_span(self):
        """区間の長さ(秒)。見積もりはこの長さで計算する。"""
        start, end = self._range_secs()
        return (self._song_seconds if end is None else end - start)

    def _on_range_changed(self):
        """開始/終了が動いたときの後始末。開始 > 終了 を作れないよう互いの
        範囲を狭め、秒数表示・見積もり・既定のファイル名を追従させる。"""
        self.sp_end.blockSignals(True)
        self.sp_start.blockSignals(True)
        self.sp_end.setMinimum(self.sp_start.value())
        self.sp_start.setMaximum(self.sp_end.value())
        self.sp_end.blockSignals(False)
        self.sp_start.blockSignals(False)
        self._update_range_label()
        self._refresh_estimates()
        # 保存先を自分で書き換えた人の入力は壊さない。こちらが入れたままの
        # ときだけ、区間に合わせて名前を付け直す。
        if self.ed_path.text() == self._auto_path:
            self._rename_path()

    def _recalc_full_end(self):
        """演出の始まりの選び方に合わせて、曲全体の録画の終わりと見出しを決め直す。

        ふつうの1本の画面で録るときは曲の終わりの演出が映るので、演出が
        終わるまで(声が鳴り終わるまで)は録る(利用者の指定 2026-12-22)。"""
        self._full_end_sec = self._base_full_end_sec
        tail_note = f"譜面の終わり + 1 小節 {recorder.record_tail_seconds(self._preview):.1f} 秒"
        fx = (recorder.end_effect_start(self._preview, self._offset, self._end_anchor)
              if self._layout == "game" and recorder.end_effect_available() else None)
        if fx is not None and fx + recorder.END_EFFECT_RECORD_SEC > self._full_end_sec:
            self._full_end_sec = fx + recorder.END_EFFECT_RECORD_SEC
            tail_note = None    # クリア演出の終わりまで。注記は出さない(利用者の指定)
        course = self._preview.get("course_label") or self._preview.get("course_key") or "-"
        self._head.setText(
            f"対象コース: {course}    曲の長さ: {self._song_seconds_for_head:.1f} 秒"
            f"    譜面の長さ: {self._chart_end_sec:.1f} 秒"
            f"    録画: {self._full_end_sec:.1f} 秒まで"
            + (f"({tail_note})" if tail_note else ""))

    def _on_end_anchor_changed(self):
        self._end_anchor = self.cb_end_anchor.currentData() or "bar"
        w = getattr(self, "_widget", None)
        if w is not None and hasattr(w, "end_effect_anchor"):
            w.end_effect_anchor = self._end_anchor
        self._recalc_full_end()
        if self.sp_start is None:
            self.lbl_range.setText(f"曲全体（0 〜 {self._full_end_sec:.1f} 秒）")
        self._update_range_label()

    def _update_range_label(self):
        """「12 〜 40 小節（23.4 〜 78.1 秒 / 54.7 秒間）」を出す。"""
        if self.sp_start is None:
            return
        start, end = self._range_secs()
        if end is None:
            end = self._song_seconds
        self.lbl_range.setText(
            f"{self.sp_start.value()} 〜 {self.sp_end.value()} 小節"
            f"（{start:.1f} 〜 {end:.1f} 秒 / {end - start:.1f} 秒間）")

    # ------------------------------------------------------------------
    # 所要時間の見積もり
    #
    # 固定の係数表(以前の time_factor)はやめた。同じ「1080p 60fps」でも、PC の
    # 速さ・譜面の密度・スキンの有無で1コマの重さが数倍変わるので、書いた本人の
    # PC で測った数字は他所ではまるで当たらない。代わりに、ダイアログを開いた
    # ところで本番とまったく同じ形(同じ大きさ・同じ譜面・同じ背景とジャケット・
    # 裏で同じ ffmpeg)で数十コマ捨て描きして「1コマ何ms か」をその場で測る。
    # 詳しくは recorder.FrameCostProbe。
    # ------------------------------------------------------------------
    def _begin_measure(self):
        """描画用ウィジェットを用意し、画質ごとの1コマの重さを測り始める。"""
        # 書き出しが始まっていたら測らない。捨て描きと本番は同じウィジェットを
        # 使うので、割り込むと offline モードの入り切りがぶつかり、どんちゃんの
        # コマ送り(GameScreenWidget が render() の呼ばれ方で進める)まで
        # ずれて、出来上がりの絵が変わってしまう。ダイアログを開いた直後に
        # 書き出しを始めたときだけ起こりうる(この singleShot が届く前に
        # ボタンが押された場合)。背景の窓が開いているあいだも同じ理由で測らない。
        if self.is_busy() or self._bg_dialog_open:
            return
        # 既に測っている最中なら二重に始めない(_finish から測り直しを仕掛ける
        # ようになったので、走っているところへ重ねて来ることがある)。
        if self._probe is not None or self._probe_queue:
            return
        if self._widget is None:
            self._widget = self._make_widget()
        # いま選んでいる画質から先に測る(いちばん見られる数字を早く出す)。
        cur = self.cb_quality.currentIndex()
        order = [cur] + [i for i in range(len(QUALITY_PRESETS)) if i != cur]
        seen = []
        for i in order:
            key = self._quality_key(QUALITY_PRESETS[i][1])
            if key not in seen:
                seen.append(key)
        self._probe_queue = seen
        self._next_probe()

    @staticmethod
    def _quality_key(q):
        """見積もりの数字を分ける鍵。描く大きさ・出来上がりの大きさ・fps。"""
        return (float(q["supersample"]), q.get("canvas", "720p"),
                int(q.get("fps", 60)))

    def _record_window(self):
        """本番で描く区間 (録画の頭の音源の秒, 長さ秒)。

        頭から録るときは助走(recorder.RECORD_LEAD_SEC、音源より前に音符が
        あればそこから)が付くので、そのぶん前から・長く描く。見積もりの
        ffmpeg の時刻(ジャケットの出す区間)もこの頭を 0 秒として合わせる。"""
        start, end = self._range_secs()
        if start <= 0.0:
            if self._lead_sec is None:
                try:
                    hits, _k = recorder.hit_schedule_from_preview(
                        self._preview, self._offset)
                    first = min(hits) if hits else 0.0
                except Exception:  # noqa: BLE001
                    first = 0.0
                self._lead_sec = (recorder.RECORD_LEAD_SEC
                                  - min(0.0, float(first)))
            start = -self._lead_sec
        return start, max(0.0, end - start)

    def _next_probe(self):
        """まだ測っていない画質があれば次を測り始める。"""
        while self._probe_queue:
            key = self._probe_queue.pop(0)
            if key in self._cost_ms or self._widget is None:
                continue
            ss, canvas, fps = key
            start, span = self._record_window()
            self._probe = recorder.FrameCostProbe(
                self._widget, supersample=ss, song_seconds=span,
                start_sec=start,
                warmup=_PROBE_WARMUP, samples=_PROBE_SAMPLES,
                background=self._bg_used(), canvas=canvas, fps=fps)
            self._probe_key = key
            self._probe_timer.start()
            return
        self._probe = None
        self._probe_timer.stop()
        self._refresh_estimates()

    def _probe_tick(self):
        """数コマだけ測ってイベントループへ返す。測っているあいだも窓は動く。"""
        if self._probe is None:
            self._probe_timer.stop()
            return
        if self._probe.step(_PROBE_CHUNK):
            return
        self._cost_ms[self._probe_key] = (self._probe.ms_per_frame,
                                          self._probe.tail_sec)
        self._probe = None
        self._probe_timer.stop()
        # 1つ測れるたびに表示を差し替える(全部揃うのを待たない)。
        self._refresh_estimates()
        self._next_probe()

    def _cancel_measure(self):
        """見積もりを打ち切る。書き出しを始めるときは必ず呼ぶ:
        捨て描きと本番の描画は同じウィジェットを取り合ってしまう。"""
        self._probe_timer.stop()
        self._probe_queue = []
        if self._probe is not None:
            self._probe.cancel()
            self._probe = None

    def _estimate_for(self, index):
        """その画質での所要秒数。まだ測れていなければ None。"""
        q = self.cb_quality.itemData(index)
        if q is None:
            return None
        got = self._cost_ms.get(self._quality_key(q))
        if not got or not got[0]:
            return None
        ms, drain = got
        # 曲全体ではなく「実際に書き出す区間の長さ」(頭からなら助走込み)で
        # 見積もる。描くコマ数は区間の長さに比例するので、20小節だけ書き出す
        # のに曲全体の目安を出すと何倍も長く見えてしまう。
        # ジャケットで ffmpeg 側に増える分は捨て描きでは測れないので、本番で
        # 測った倍率を掛ける(recorder.art_cost_factor)。
        ms *= recorder.art_cost_factor(self._bg_used())
        return recorder.estimate_seconds(ms, self._record_window()[1],
                                         q["fps"], drain_sec=drain)

    def _refresh_estimates(self):
        """コンボの各項目と下の説明文を、いま分かっている実測で書き直す。"""
        for i, (label, _q) in enumerate(QUALITY_PRESETS):
            est = self._estimate_for(i)
            tail = "見積もり中..." if est is None else f"出力 約{_estimate_text(est)}"
            self.cb_quality.setItemText(i, f"{label}（{tail}）")
        self._update_estimate()

    def _update_estimate(self):
        """選んだ画質での所要目安を出す。書き出しが始まれば進捗側に実測の
        残り時間が出るので、ここはあくまで始める前の目安。"""
        est = self._estimate_for(self.cb_quality.currentIndex())
        tail = ("この画質にかかる時間を見積もり中です..." if est is None
                else f"この画質だと目安で 約{_estimate_text(est)} ほどかかります。")
        self.lbl_status.setText(
            "書き出しは裏で進みます。そのあいだもエディタで編集・再生できます\n"
            "（出来上がるのは書き出しを始めた時点の譜面です）。\n"
            + tail)

    def _browse(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "動画の保存先", self.ed_path.text(), "MP4 動画 (*.mp4)")
        if path:
            self.ed_path.setText(path)

    # ------------------------------------------------------------------
    def is_busy(self):
        """書き出し(下ごしらえ・描画・仕上げのどれか)が進行中か。

        二重に始めさせないため、そしてアプリを閉じてよいかの判断のために、
        外(main_window)からも見る。"""
        return (self._prep_task is not None or self._rec is not None
                or self._fin_task is not None)

    def _space_ok(self, out):
        """空き容量が足りなさそうなら聞く。始めてよければ True。"""
        q = self.cb_quality.currentData()
        # 頭から録るときは助走のぶんだけ長い。
        short = recorder.space_shortage(
            out, self._range_span() + recorder.RECORD_LEAD_SEC, q["fps"],
            q["canvas"], self._bg_used())
        if not short:
            return True
        gb = 1024.0 ** 3
        lines = ["%s  空き %.1f GB / 必要な目安 %.1f GB"
                 % (d, free / gb, need / gb) for d, need, free in short]
        return QMessageBox.question(
            self, "動画を書き出す",
            "空き容量が足りないかもしれません。\n" + "\n".join(lines)
            + "\n\nこのまま書き出しますか？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No) == QMessageBox.Yes

    def _start(self):
        if self.is_busy():
            # 二重起動よけの最後の砦。ふつうはボタンが「中止」に化けているので
            # ここへは来ないが、状態の取りこぼしで2本走ると同じウィジェットを
            # 取り合って絵が混ざる。
            return
        out = self.ed_path.text().strip()
        if not out:
            QMessageBox.warning(self, "動画を書き出す", "保存先を指定してください。")
            return
        if not out.lower().endswith(".mp4"):
            out += ".mp4"
            self.ed_path.setText(out)
        if self._song_seconds < 1.0:
            QMessageBox.warning(self, "動画を書き出す", "音源の長さが取得できませんでした。")
            return
        # 1コマも作れない区間は VideoRecording が RecordingError にするが、
        # 「録画する範囲が短すぎます」だけでは何を直せばいいか分からないので、
        # ここで小節の話として先に止める。
        q_fps = float(self.cb_quality.currentData()["fps"])
        if self._range_span() < 1.0 / q_fps:
            QMessageBox.warning(
                self, "動画を書き出す",
                "指定した区間が短すぎます（1コマにもなりません）。\n"
                "終了小節を後ろへずらしてください。")
            return
        if os.path.exists(out) and QMessageBox.question(
                self, "動画を書き出す",
                f"{os.path.basename(out)} は既にあります。上書きしますか？") != QMessageBox.Yes:
            return
        if not self._space_ok(out):
            return

        pm = getattr(self._mw, "plugin_manager", None)
        if pm is not None and not pm.emit("before_export", path=out):
            QMessageBox.information(self, "動画を書き出す", "プラグインが書き出しを取りやめました。")
            return

        # 見積もりの捨て描きが残っていたら止める。同じウィジェットを本番の描画と
        # 取り合ってしまい、offline モードの入り切りもぶつかる。
        self._cancel_measure()
        self.recording_started.emit()

        cfg = self._mw.config_data
        q = self.cb_quality.currentData()
        # 打音は再生と同じものを使う。設定の欄だけを見るとスキン同梱の打音が
        # 拾えず、動画だけ内蔵音になってしまう。
        rec_don, rec_ka = settings_mod.effective_hit_sound_paths(cfg)
        # 次に開いたときも同じ場所が出るよう、実際に使ったフォルダを覚える。
        # 環境設定の record_output_dir(ユーザーが決めた既定)ではなく専用の
        # 履歴キーへ書く — 同じキーだと、一度よそへ書き出しただけで環境設定の
        # 指定が黙って上書きされ、戻す手立てが無くなるため。
        cfg["record_last_dir"] = os.path.dirname(out)
        cfg["record_loudness"] = self.cb_loud.currentData()
        # クリアボイスは下の設定欄の切り替えと同じ1つの設定(利用者の指定
        # 2026-12-22: 片方を切ったら両方切れる)。ボタンの見た目も揃える。
        cfg["clear_voice_enabled"] = self.chk_end_voice.isChecked()
        btn = getattr(getattr(self._mw, "preview_dock", None), "btn_clear_voice", None)
        if btn is not None and btn.isChecked() != cfg["clear_voice_enabled"]:
            btn.setChecked(cfg["clear_voice_enabled"])
        cfg["record_end_effect_anchor"] = self._end_anchor
        # 背景の設定は Player と共有する。**自分のキーだけ**書き戻す。
        bg = self._bg_now()
        if self._chart_path:
            from neotja.chart_art import set_record_background
            set_record_background(cfg, self._chart_path, self._bg,
                                  save_jacket=False)
        elif self._allow_bg_defaults:
            cfg["rec_bg_path"] = bg.path
            cfg["rec_bg_offset"] = bg.offset
            cfg["rec_bg_dim"] = int(round(bg.dim * 100))
            cfg["rec_bg_lane"] = int(round(bg.lane * 100))
            cfg["rec_bg_fade_in"] = bg.fade_in
            cfg["rec_bg_fade_out"] = bg.fade_out
            cfg["rec_bg_fade_target"] = bg.fade_target
            # ジャケットは譜面ごとに持つようになったので、共通の値は書き換えない
            # (書くと、この譜面の基本が次に開く別の譜面にも写ってしまう)。
            cfg["rec_bg_art"] = self._art_global
            cfg["rec_bg_art_pct"] = bg.art_pct
            cfg["rec_bg_art_pad"] = bg.art_pad
            cfg["rec_bg_art_x"] = bg.art_x
            cfg["rec_bg_art_y"] = bg.art_y
            cfg["rec_bg_art_edge"] = bg.art_edge
            cfg["rec_bg_art_edge_color"] = bg.art_edge_color
            cfg["rec_bg_wave"] = bg.wave
            cfg["rec_bg_wave_pct"] = bg.wave_pct
            cfg["rec_bg_wave_color"] = bg.wave_color
            cfg["rec_bg_wave_alpha"] = bg.wave_alpha
            cfg["rec_bg_motion"] = bg.motion
            cfg["rec_bg_show_dancers"] = bg.show_dancers
            cfg["rec_bg_show_mob"] = bg.show_mob
        settings_mod.save_settings(cfg)
        # 描画用ウィジェットは見積もりのときに作ってある(_begin_measure)。
        # 作り直さないのは、スキンの読み込みぶんだけ待ちが増えるのと、
        # 「開いた時点の譜面で書き出す」という約束がそのまま守られるため。
        if self._widget is None:
            self._widget = self._make_widget()

        self._cancel = False
        self._set_running(True)
        self.lbl_status.setText("音声を用意しています...")
        # 最初の1コマだけはフォントの読み込みや各種キャッシュの用意で 100ms 前後
        # かかる。録画が始まってからだとそこだけ引っかかるので、下ごしらえに
        # 入る前に1枚捨て描きして済ませておく。ふつうは見積もりの捨て描きで
        # 済んでいるが、見積もりが終わる前に押されることもある。
        from PySide6.QtGui import QImage as _QImage
        self._widget.render(_QImage(self._widget.width(), self._widget.height(),
                                    _QImage.Format_RGB32))
        # 選んだ小節を音源時刻に直して渡す。全体を選んでいるときは
        # (0.0, 最終小節の終わり) が返る。
        start_sec, end_sec = self._range_secs()
        # 曲のデコードと音声合成(3分の曲で2秒ほど)は裏へ回す。ここは Qt に
        # 触らないので別スレッドで走らせて構わない。
        # **渡す値はここで全部ただの数値・文字列にしておく**。向こうのスレッドで
        # チェックボックスやスピンボックスを読みに行ってはいけない(ウィジェットは
        # GUI スレッド専用)し、待っているあいだに触られた値が混ざるのも困る。
        #
        # 音量は**再生と同じ設定**を渡す。既定値も settings.py / main_window の
        # 復元と同じ数字にしておくこと(曲 preview_volume=0.8、打音
        # sfx_volume=0.9)。ここだけ違う数字を書いていると、スライダーを一度も
        # 触っていない人の動画が、聞いているのと違う音量で出来上がる。
        # master_volume は掛けない — あれは手元で聞くときの音量つまみで、
        # 出来上がるファイルの中身とは関係がないため。
        prep_kwargs = dict(
            preview_data=self._preview, offset=self._offset,
            song_path=self._song, start_sec=start_sec, end_sec=end_sec,
            fps=q["fps"], don_path=rec_don, ka_path=rec_ka,
            song_volume=float(cfg.get("preview_volume", 0.8)),
            sfx_volume=float(cfg.get("sfx_volume", 0.9)),
            hit_sounds=True,
            auto_loudness=self.cb_loud.currentData() == "auto",
            want_mips=(self._layout == "wave"),
            # 同時再生なら、並べた難易度ぶんの打音を画面と同じに合流させる。
            multi_previews=(self._multi_previews
                            if self._layout == "multi" else None),
            multi_muted=tuple(self._multi_muted),
            end_voice=self._end_voice())
        # 書き戻すのは覚えている設定(bg)、本番に渡すのは _bg_used
        # (同時再生なら背景なし)。
        self._pending = (out, q, self._bg_used())
        self._t0 = time.perf_counter()
        # 下ごしらえは途中で止められるようにしておく。止めないと、書き出しを
        # 始めた直後に閉じた人がデコードの終わりまで待たされる(_Task.cancel /
        # recorder.CancelToken)。
        token = recorder.CancelToken()
        self._start_task("_prep_task",
                         lambda: recorder.prepare_recording(cancel=token,
                                                            **prep_kwargs),
                         self._on_prepared, self._on_prep_failed,
                         cancel=token.cancel,
                         discard=lambda plan: plan.discard(),
                         on_cancelled=self._on_prep_cancelled)

    def _end_voice(self):
        """録画に混ぜる曲の終わりの声 (wav, 音源の秒)。入れないなら None。

        画面(録画用ウィジェット)が「いつ・どの演出を出すか」を答えるので、
        声も絵と同じ瞬間に置ける。GUI スレッドで求め、数値だけ裏へ渡す。"""
        if not self.chk_end_voice.isChecked() or self._widget is None:
            return None
        cue_fn = getattr(self._widget, "end_effect_cue", None)
        if cue_fn is None:
            return None
        try:
            cue = cue_fn()
        except Exception:  # noqa: BLE001
            return None
        if not cue:
            return None
        path = recorder.end_voice_path(cue[0])
        return (path, float(cue[1])) if path else None

    def _start_task(self, attr, fn, on_ok, on_ng, cancel=None, discard=None,
                    on_cancelled=None):
        """裏の仕事を1つ始めて、self.<attr> に持たせる(_Task の説明を参照)。"""
        task = _Task(fn, self, cancel=cancel, discard=discard)
        task.ok.connect(on_ok)
        task.ng.connect(on_ng)
        if on_cancelled is not None:
            task.cancelled.connect(on_cancelled)
        setattr(self, attr, task)
        task.start()
        return task

    def _on_prep_cancelled(self):
        """下ごしらえの最中に中止された。一時ファイルは _Task が捨てている。"""
        self._prep_task = None
        self._pending = None
        self._finish()
        self.lbl_status.setText("中止しました。")

    def _on_prep_failed(self, msg):
        self._prep_task = None
        self._pending = None
        self._finish()
        self.lbl_status.setText("失敗しました。")
        QMessageBox.warning(self, "動画を書き出す", f"書き出しを開始できませんでした:\n{msg}")

    def _on_prepared(self, plan):
        """音声が出来たので、ここから先(描画)を GUI スレッドで始める。"""
        self._prep_task = None
        pending, self._pending = self._pending, None
        if self._cancel or self._widget is None or pending is None:
            # 用意しているあいだに中止された。作った一時音声だけ捨てる。
            plan.discard()
            self._finish()
            self.lbl_status.setText("中止しました。")
            return
        out, q, bg = pending
        # 音声波形モードの録画は、ここで初めて曲の波形が手に入る。
        # 流し込まないと下画面の波形の線だけが出ないまま録れてしまう。
        if self._layout == "wave" and getattr(plan, "mips", None) is not None:
            try:
                self._widget.wave.set_mips(plan.mips)
            except Exception:  # noqa: BLE001
                pass
        try:
            self._rec = recorder.VideoRecording(
                self._widget, out, plan=plan, canvas=q["canvas"],
                supersample=q["supersample"], preset=q["preset"],
                background=bg, title=self._title_text())
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            plan.discard()
            self._finish()
            QMessageBox.warning(self, "動画を書き出す", f"書き出しを開始できませんでした:\n{e}")
            return
        # 見積もりの目安ではなく実測で残り時間を出したいので、時計はここで
        # 引き直す(下ごしらえのぶんを1コマ目の所要に混ぜない)。
        self._t0 = time.perf_counter()
        self._last_progress = 0.0
        self._timer.start()

    def _tick(self):
        """1コマ〜数コマ描いてはイベントループへ返す。詳しくは _SLICE_SEC。"""
        if self._rec is None:
            self._timer.stop()
            return
        if self._cancel:
            self._timer.stop()
            rec, self._rec = self._rec, None
            self.lbl_status.setText("中止しています...")
            # ウィジェットを戻すのは GUI スレッドで。ffmpeg の後始末(待ちが
            # ある)だけ裏へ回す。終わるまでボタンは戻さない — 2本目が
            # 前の ffmpeg の店じまい中に走り出すのを防ぐため。
            rec.detach_widget()
            self._start_task("_fin_task", rec.abort, self._on_aborted,
                             self._on_aborted)
            return

        t0 = time.perf_counter()
        more = self._rec.step(self._batch)
        spent = time.perf_counter() - t0
        # 1コマの実測から、次回のコマ数を _SLICE_SEC に収まるよう調整する。
        per = spent / max(1, self._batch)
        if per > 0:
            self._batch = max(1, min(60, int(_SLICE_SEC / per)))
        # 表示の書き換えは _PROGRESS_SEC ごとに間引く(説明はそこ)。
        now = time.perf_counter()
        if not more or now - self._last_progress >= _PROGRESS_SEC:
            self._last_progress = now
            self._on_progress(self._rec.frame, self._rec.total_frames)

        if more:
            return
        self._timer.stop()
        rec, self._rec = self._rec, None
        # 最後に ffmpeg が動画を閉じ切るのを待つ数百 ms は、こちらからは
        # 縮められない。裏へ回してしまえば待っている間も窓は動く。
        self.bar.setValue(100)
        self.lbl_status.setText("仕上げています...")
        # 仕上げのあいだは「中止」を押させない。押しても止める相手(_rec も
        # _timer も)が既に居らず、_cancel が立つだけで ffmpeg はそのまま
        # 書き終える。「中止しています...」と出したあとに成功のダイアログが
        # 出る、という食い違いになる。
        self.btn_start.setEnabled(False)
        rec.detach_widget()               # ウィジェットに触るのはここだけ(GUI)
        self._start_task("_fin_task", rec.finish, self._on_finished,
                         self._on_finish_failed)

    def _on_aborted(self, _result=None):
        """中止の後始末が済んだ。ここで初めてボタンを戻す。"""
        self._fin_task = None
        self._finish()
        self.lbl_status.setText("中止しました。")

    def _on_finish_failed(self, msg):
        self._fin_task = None
        self._finish()
        self.lbl_status.setText("失敗しました。")
        QMessageBox.warning(self, "動画を書き出す", f"書き出しに失敗しました:\n{msg}")

    def _on_finished(self, path):
        self._fin_task = None
        el = time.perf_counter() - self._t0
        self._finish()
        self.lbl_status.setText(f"書き出しました({el:.0f} 秒): {path}")
        note = ""
        if os.path.normcase(path) != os.path.normcase(
                self.ed_path.text().strip()):
            note = ("元の動画が開かれていて上書きできなかったので、"
                    "別の名前で保存しました。\n")
        done = getattr(self._mw, "record_done", None)       # Player からの録画
        if done is not None:
            done(path)
        if QMessageBox.question(
                self, "動画を書き出す",
                f"書き出しました。({el:.0f} 秒)\n{note}{path}\n\n"
                "保存先のフォルダを開きますか？") == QMessageBox.Yes:
            import subprocess
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])

    def _set_running(self, running):
        # 画質も止めておく。始めた時点の値で走っているので、途中で変えられると
        # 表示と中身が食い違って見える。
        for wdg in (self.chk_end_voice, self.cb_end_anchor, self.cb_loud,
                    self.ed_title, self.ed_path,
                    self.sp_start, self.sp_end,
                    self.cb_quality):
            if wdg is not None:            # 小節が無いときは範囲の入力欄も無い
                wdg.setEnabled(not running)
        self.bar.setVisible(running)
        self.bar.setValue(0)
        self.btn_start.setText("中止" if running else "書き出す")
        try:
            self.btn_start.clicked.disconnect()
        except RuntimeError:
            pass
        self.btn_start.clicked.connect(self._request_cancel if running else self._start)
        self.btn_close.setEnabled(not running)
        if running:
            self.lbl_status.setText("書き出し中...")

    def _request_cancel(self):
        self._cancel = True
        self.btn_start.setEnabled(False)
        self.lbl_status.setText("中止しています...")
        # 下ごしらえ(曲のデコード・音声合成)の最中なら、その場で降ろす。
        # 描画中なら次の _tick が _cancel に気づいて畳む。
        if self._prep_task is not None:
            self._prep_task.cancel()

    def _on_progress(self, done, total):
        if total > 0:
            self.bar.setValue(int(done * 100 / total))
            el = time.perf_counter() - self._t0
            rest = (el / done * (total - done)) if done > 0 else 0.0
            self.lbl_status.setText(
                f"書き出し中... {done * 100 // total}%  ({done}/{total} コマ)"
                f"  残り約 {rest:.0f} 秒")

    def _finish(self):
        self._timer.stop()
        self._rec = None
        self._prep_task = None
        self._fin_task = None
        self._pending = None
        # 画面外ウィジェットはダイアログを閉じるまで持ったままにする。続けて
        # 別の画質でもう一度書き出すことがあり、そのたびにスキンを読み直すのは
        # 無駄(閉じるときに closeEvent で手放す)。
        self.btn_start.setEnabled(True)
        self._set_running(False)
        # 見積もりを取りこぼしていたら測り直す(_schedule_measure)。
        self._schedule_measure()

    def _schedule_measure(self):
        """まだ数字の出ていない画質があれば、見積もりを測り直す。

        _begin_measure は「書き出し中なら測らない」で降りる(捨て描きと本番が
        同じウィジェットを取り合うため)。ダイアログを開いた直後に「書き出す」を
        押されるとそこへ入るので、そのままだと画質の欄が「見積もり中...」の
        まま二度と変わらない。書き出しが終わったこの時点で仕掛け直す。
        閉じたあとに測り始めても意味がない(手放したウィジェットを作り直して
        しまう)ので、見えているときだけ。"""
        if self.is_busy() or not self.isVisible():
            return
        if all(self._estimate_for(i) is not None
               for i in range(len(QUALITY_PRESETS))):
            return
        QTimer.singleShot(0, self._begin_measure)

    def abort_now(self):
        """書き出しを中止し、裏のスレッドまで畳んでから返る(同期)。

        アプリを閉じるときに main_window から呼ぶ。閉じると決まったあとなら
        数百 ms 待たされても構わないので、ここは裏へ回さず待ち切る —
        走ったままのスレッドを残すと、プロセスが終わらなかったり
        "QThread: Destroyed while thread is still running" で落ちたりする。"""
        self._cancel = True
        self._cancel_measure()
        self._timer.stop()
        rec, self._rec = self._rec, None
        if rec is not None:
            rec.detach_widget()        # まだ GUI スレッドにいるうちに戻す
            rec.abort()                # 書きかけの mp4 は消える
        # 下ごしらえは先に**止めてから**待つ。ただ待つだけだと、曲のデコードが
        # 終わるまで(長い曲なら数秒)GUI スレッドごと止まってしまう。
        # cancel() が中の ffmpeg を殺すので、待ちはすぐ明ける。
        prep, self._prep_task = self._prep_task, None
        if prep is not None:
            prep.cancel()
            _join_task(prep)
            # 止める寸前に仕上がっていたら、その一時ファイルを捨てる。窓を
            # 閉じたあとでは ok シグナルが配られず、受け側が捨てられない。
            prep.discard_result()
        _join_task(self._fin_task)
        self._fin_task = None
        self._pending = None

    def _confirm_abort(self):
        """書き出し中に閉じられようとしたとき、本当に中止してよいか聞く。

        黙って畳んでいた頃と違い、いまは裏で走っていて他の作業ができるので、
        窓を閉じるつもりでうっかり ESC を押した、が起こりやすい。長い曲だと
        十数分の書き出しが一瞬で消えるので、ひと言確認する。"""
        return QMessageBox.question(
            self, "動画を書き出す",
            "書き出しの途中です。中止して閉じますか？\n"
            "（書きかけの動画は残りません）") == QMessageBox.Yes

    def reject(self):
        # QDialog.reject() は closeEvent を通らない。ESC で窓だけ消えて裏の
        # 書き出しが走り続ける、ということが無いようここでも畳んでおく。
        if self.is_busy() and not self._confirm_abort():
            return
        self.abort_now()
        self._widget = None
        super().reject()

    def closeEvent(self, event):
        # 書き出し中に閉じられたら、その場で畳んで書きかけを消す。裏のスレッドも
        # ここで待ち切るので、閉じたあとに何かが走り続けることはない。
        if self.is_busy() and not self._confirm_abort():
            event.ignore()
            return
        self.abort_now()
        self._widget = None            # 画面外ウィジェットを解放
        super().closeEvent(event)
