from neotja.measure_value import fmt_meter
import bisect
import time

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap, QPolygon,
)
from PySide6.QtWidgets import QPushButton, QWidget

from neotja import theme
from neotja.theme import COLORS
from neotja.waveform_data import WaveformMips


class WaveformWidget(QWidget):
    """Draws a waveform envelope with a playhead and a BPM/OFFSET-derived
    beat grid overlay, for visually lining up OFFSET against the audio.

    波形は WaveformMips(ミップチェイン)から、その時点の表示スパンと
    ウィジェット幅に合わせたレベルを選んで描く。つまりズームするほど実際に
    細かい波形が出る(以前の固定 2000 列を引き伸ばす方式とは違う)。

    OFFSET調整モード(btn_offset / set_offset_mode)では、ドラッグでビート
    グリッドを波形の上で左右に動かして頭出しを合わせられる。離した時点の値が
    確定値として offsetCommitted で出る(呼び出し側が既存の OFFSET スピンボックス
    へ流す)。Escape でキャンセル、矢印キーで 1ms / Shift+矢印で 10ms の微調整。"""

    seekRequested = Signal(float)     # seconds
    offsetPreview = Signal(float)     # ドラッグ中の暫定値(未確定)
    offsetCommitted = Signal(float)   # 確定値
    stereoToggled = Signal(bool)
    #: 「ここを試聴開始に」が押された。秒は受け側(ドック)が出す —
    #: 波形は譜面の OFFSET を知らないため。
    demoStartRequested = Signal()
    offsetModeToggled = Signal(bool)
    # 追従モードの表示幅(秒)が Alt/Ctrl+ホイールで変わった。
    # 受け側(preview_dock)が設定へ覚える。
    followWindowChanged = Signal(float)
    #: DAW の範囲選択が変わった。(始まり, 終わり) の音声時刻、消えたら None。
    rangeChanged = Signal(object)
    #: DAW の「移動」: 音源をずらした秒数(+ で後ろへ)。離したときに1回。
    clipShifted = Signal(float)

    MIN_ZOOM = 1.0
    MAX_ZOOM = 1000.0

    # 矢印キーの微調整量(秒)。Shift 併用で 10 倍。
    NUDGE_STEP = 0.001
    NUDGE_STEP_COARSE = 0.010

    def __init__(self, parent=None, toggle_play_cb=None, force_dark=False,
                 show_demo=True, show_stereo=True):
        super().__init__(parent)
        self.setMinimumHeight(120)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._toggle_play_cb = toggle_play_cb
        # ゲーム窓(再生画面)の波形は常にダーク基調。force_dark の
        # ときは live COLORS ではなく固定のダークパレットを色源にする。
        self._force_dark = force_dark
        self._pal = theme.THEMES["dark"] if force_dark else COLORS

        self.mips = None
        self.duration = 0.0
        self.bpm = None
        self.offset = 0.0
        self._clicks_raw = None          # [(chart_time, is_measure_start), ...] or None
        self._click_audio_times = None   # sorted [(audio_time, is_measure_start), ...] or None
        # 作譜モード用: 波形の下の帯に描く譜面データ。
        # _notes_raw は [(chart_time, char)]、_note_audio は OFFSET 適用後の
        # sorted [(audio_time, char)]。未設定(None)なら何も描かない。
        self._notes_raw = None
        self._note_audio = None
        # 描画ループ用の前計算(_apply_offset_local で構築)。
        self._note_time_list = None
        self._measure_time_list = None
        # 音符の丸を毎フレーム drawEllipse(アンチエイリアス+ペン)で描くと、
        # 1フレーム50個×120fps で描画時間の3割を占めていた。色/半径ごとに
        # 1回だけ描いた QPixmap を貼るだけにする(レーン側と同じ手法)。
        self._note_pix_cache = {}
        # 連打/風船/くす玉のスパン。raw は [(start_chart, end_chart, kind)]
        # kind は 'roll'(小)/'roll_big'(大)/'balloon'/'kusudama'。audio は
        # OFFSET 適用後の [(start_audio, end_audio, kind)]。
        self._spans_raw = None
        self._span_audio = None
        # 作譜モード用: 命令注釈。_cmd_raw=[(chart_time, text, color)]、
        # _gogo_raw=[(start_chart, end_chart)]。audio 版は OFFSET 適用後。
        self._cmd_raw = None
        self._cmd_audio = None
        self._gogo_raw = None
        self._gogo_audio = None
        # チェックポイント(音源時刻の列)。作譜モードの命令レーンに CHECK POINT
        # として表示する。chart_preview から set_checkpoints で届く。
        self._checkpoint_audio = None
        self.position_sec = 0.0
        # **自分でホイールを回して景色を送っているか。** 立っている間は
        # 再生位置を追いかけない(流しながら先や後ろを見るため。利用者の
        # 要望 2026-11-05)。赤い線が追い付いたら自分で下りる。
        self._view_free = False
        self.zoom = 1.0
        self.view_start = 0.0
        # 表示を動かすときのトゥイーン(scroll_view_to)。飛ばすと目が位置を
        # 見失うので、ひと息(VIEW_ANIM_SEC)かけて滑らせる。再生中の追従だけは
        # 音の位置そのものなので、トゥイーンを挟まず直に入れる。
        self._view_timer = None
        self._view_from = 0.0
        self._view_to = None
        self._view_t0 = 0.0
        self._dragging = False
        self._last_repaint = 0.0
        # DAW の範囲選択(set_range_select)。押した所からドラッグした所まで、
        # 両端をグリッドの線へ吸い付ける。
        self._range_select = False
        self._sel_range = None
        self._range_drag = None
        # 範囲の動かない側の端(Shift で広げるときの起点)。
        self._sel_anchor = None
        # DAW の「移動」: ドラッグ中だけ波形をずらして描く秒数。
        self._shift_mode = False
        # 範囲選択のまま Alt+ドラッグで「移動」してよいか(DAW が編集できるとき)。
        self._alt_shift = False
        self._shift_drag = None
        self._clip_shift = 0.0
        # 吸い付く先。"beat"=拍の線 / "bar"=小節線 / None=吸い付かない。
        self._snap_mode = "beat"
        # DAW では波形だけを出す(下の音符・命令の帯を作らない)。
        self._chart_strips = True
        self._bpm_changes_raw = []
        self._measure_changes_raw = []
        # 作譜モードの波形用: 固定幅の窓を再生位置に追従スクロールさせる。
        # None なら従来の「曲全体をズーム」表示。float(秒)なら常にその秒数ぶん
        # だけを表示し、再生位置が窓内の FOLLOW_FRAC の位置に来るよう view_start
        # を動かす(スクロールする楽譜のような見え方)。ホイールで窓幅を変える。
        self._follow_window = None
        # set_follow_window で渡された既定値。reset_zoom の戻り先。
        self._follow_window_default = None

        self.stereo_view = True
        self.offset_mode = False
        # OFFSET ドラッグ中の状態: (start_x, base_offset) or None
        self._offset_drag = None
        self._readout = ""

        # テーマ変更で作り直すキャッシュ(theme.GENERATION と比較)。
        self._theme_gen = -1
        self._pens = {}
        self._lane_color = None
        # 波形本体を描くための numpy バッファ(下の _draw_lane 参照)。
        self._lane_buf = None
        self._lane_rows = None

        self.btn_stereo = QPushButton("ステレオ", self)
        self.btn_stereo.setCheckable(True)
        self.btn_stereo.setChecked(True)
        self.btn_stereo.setFocusPolicy(Qt.NoFocus)
        self.btn_stereo.setToolTip("L/R 個別表示と 合成(モノラル)表示を切り替えます。")
        self.btn_stereo.toggled.connect(self._on_stereo_button)
        # 作譜モードの波形には置かない(利用者の指定 2026-10-31)。
        self._show_stereo = bool(show_stereo)
        self.btn_stereo.setVisible(self._show_stereo)

        self.btn_offset = QPushButton("OFFSET調整", self)
        self.btn_offset.setCheckable(True)
        self.btn_offset.setFocusPolicy(Qt.NoFocus)
        self.btn_offset.setToolTip(
            "ONの間、波形の上でビートグリッドを左右にドラッグして OFFSET を合わせます。\n"
            "Escape で取り消し、矢印キーで ±1ms(Shift で ±10ms)。")
        self.btn_offset.toggled.connect(self.set_offset_mode)

        # 試聴開始(DEMOSTART)。いまのカーソル位置をそのまま入れる。
        # これが無いと本文に手で秒数を打つしかなかった(利用者の指定
        # 2026-10-25)。スマホ側には前から同じ物がある。
        # 作譜モードの波形には置かない(利用者の指定 2026-10-31)。
        self._show_demo = bool(show_demo)
        self.btn_demo = QPushButton("ここを DEMOSTART に", self)
        self.btn_demo.setVisible(self._show_demo)
        self.btn_demo.setFocusPolicy(Qt.NoFocus)
        self.btn_demo.setToolTip(
            "いまのカーソル位置を DEMOSTART: に入れます。\n"
            "選曲画面でここから試聴が始まります。")
        self.btn_demo.clicked.connect(self.demoStartRequested)

        self._place_buttons()

    # ------------------------------------------------------------------
    # Data in
    # ------------------------------------------------------------------
    #: 音源の頭に足した無音(助走)の秒数。preview_dock が入れる。
    #: 測るときの約束は「画面の時刻 t → 音源ファイルの t - 助走」。
    _wave_lead = 0.0

    def set_wave_lead(self, sec):
        """音源の頭に足した無音の秒数を決める。

        音源が始まる前からも赤い線を置けるようにするため、
        ミキサーへ渡す PCM の頭に無音を足してある(利用者の希望
        2026-11-05)。波形の元データ(ミップ)は足す前のままなので、
        描くときにこの秒数を引いて測る。長さもそのぶん伸びる。"""
        sec = max(0.0, float(sec or 0.0))
        if abs(sec - self._wave_lead) < 1e-9:
            return
        self._wave_lead = sec
        if self.mips is not None:
            self.duration = max(0.0, self.mips.duration + sec
                                + self._wave_tail)
        self.update()

    #: 音源の後ろに足した無音(余韻)の秒数。preview_dock が入れる。
    _wave_tail = 0.0

    def set_wave_tail(self, sec):
        """音源の後ろに足した無音の秒数を決める。

        曲の終わりより後ろにも赤い線を置いて流せるよう、ミキサーへ渡す
        PCM の後ろにも無音を足してある(利用者の報告 2026-11-13)。後ろは
        時刻がずれないので、描き方は変わらない。長さ(= 景色を送れる所・
        拡大縮小の範囲)だけそのぶん伸びる。範囲の外はミップが 0 を返すので
        平らな線になる。"""
        sec = max(0.0, float(sec or 0.0))
        if abs(sec - self._wave_tail) < 1e-9:
            return
        self._wave_tail = sec
        if self.mips is not None:
            self.duration = max(0.0, self.mips.duration + self._wave_lead
                                + sec)
        self.update()

    def set_mips(self, mips: WaveformMips):
        """両方の波形インスタンス(ドック側とゲーム窓側)で同じ WaveformMips を
        共有する前提。ここでは参照を持つだけでコピーはしない。"""
        self.mips = mips
        self.duration = max(0.0, (mips.duration + self._wave_lead
                                  + self._wave_tail)
                            if mips else 0.0)
        # 開いたときは**音源の頭**から見せる。頭に足した助走は左へ
        # 置いておく(左へ送れば出てくる)。
        self.view_start = self._wave_lead
        self.zoom = 1.0
        self._update_stereo_button_state()
        self.update()

    # -- 同じ中身の差し替えを省く ----------------------------------------
    # 解析を貼るたびに全部の set_* が呼ばれる。音符を1つ打っただけなら
    # 小節線も命令も連打も同じなのに、どれも _apply_offset_local で全部を
    # 作り直していて、密な譜面では1回の貼り付けに 250ms 以上かかっていた
    # (実測 2026-11-14)。前回と同じ入力なら何もしない。
    def _same_input(self, key, value):
        """前回 key に渡されたものと value が同じなら True。違えば覚え直す。"""
        memo = self.__dict__.get("_input_memo")
        if memo is None:
            memo = self._input_memo = {}
        if key in memo and memo[key] == value:
            return True
        memo[key] = value
        return False

    def _forget_input(self, *keys):
        """次の set_* を必ず通す(手元で中身を書き換えたときなど)。"""
        memo = self.__dict__.get("_input_memo")
        if memo:
            for k in keys:
                memo.pop(k, None)

    def set_beat_grid(self, bpm, offset: float, clicks=None):
        """`clicks`, when given (non-empty), is [(chart_time, is_measure_start), ...]
        as returned by TJACourseAnalyzer.build_metronome_clicks - drawn as-is
        so the grid tracks #MEASURE/#BPMCHANGE instead of assuming a single
        constant tempo for the whole song. Falls back to a plain bpm/offset
        grid when there's no chart data yet (e.g. a brand new file)."""
        # OFFSET は別の道(set_time_offset 等)でも変わるので、いまの値とも比べる。
        if (self._same_input("beat_grid", (bpm, offset, list(clicks) if clicks else None))
                and offset == self.offset):
            return
        self.bpm = bpm
        self._clicks_raw = list(clicks) if clicks else None
        self._apply_offset_local(offset)

    def set_notes(self, notes):
        """作譜モードの波形に重ねる音符列を設定する。`notes` は
        build_preview_timeline() の "notes"（[(chart_time, char, bpm, scroll,
        se)]）と同じ形。None/空で消える。OFFSET は既存の offset を使って
        _apply_offset_local で audio 時刻に変換する。"""
        raw = [(n[0], n[1]) for n in notes] if notes else None
        if self._same_input("notes", raw):
            return
        self._notes_raw = raw
        # 音符だけ変わった。目盛り・命令・小節まで引き直すと、作譜で1音
        # 置くたびに密な譜面で数 ms ずつ払う(OFFSET が変わったときは
        # _apply_offset_local が全部やる)。
        self._rebuild_note_audio(self.offset)
        self.update()

    def _rebuild_note_audio(self, offset):
        if self._notes_raw:
            self._note_audio = sorted((t - offset, c) for t, c in self._notes_raw)
        else:
            self._note_audio = None
        self._note_time_list = ([t for t, _c in self._note_audio]
                                if self._note_audio else None)

    def set_spans(self, rolls, balloons, kusudamas):
        """作譜モードの波形に描く連打/風船/くす玉のスパンを設定する。各引数は
        build_preview_timeline() の "rolls"([(s,e,char,bpm,scroll,hits)])/
        "balloons"/"kusudamas"([(s,e,bpm,scroll,hits)])と同じ形。"""
        if self._same_input("spans", (list(rolls or []), list(balloons or []),
                                      list(kusudamas or []))):
            return
        raw = []
        for r in (rolls or []):
            raw.append((r[0], r[1], "roll_big" if len(r) > 2 and r[2] == "6" else "roll"))
        for b in (balloons or []):
            raw.append((b[0], b[1], "balloon"))
        for k in (kusudamas or []):
            raw.append((k[0], k[1], "kusudama"))
        self._spans_raw = raw or None
        self._apply_offset_local(self.offset)

    def set_checkpoints(self, times):
        """作譜モードの命令レーンに表示するチェックポイント(音源時刻の列)。"""
        self._checkpoint_audio = sorted(float(t) for t in (times or [])) or None
        self.update()

    def set_commands(self, bpm_changes, scroll_changes, measure_changes,
                     gogo_regions, *_extra, **_kw):
        """作譜モードの波形に描く命令注釈を設定する。

        余分な引数(歌詞など)は受け取るだけで使わない — 作譜ペインだけが
        使う物を、同じ組のまま渡せるようにしてある。各変化点(先頭=基準値は
        除く)を色つきラベルに、GOGO区間を帯にする。引数は build_preview_timeline
        の bpm_changes[(t,bpm)]/scroll_changes[(t,scroll)]/measure_changes[
        (t,num,den)]/gogo_regions[(s,e)] と同じ形。"""
        # 4つめは種類("bpm"/"hs"/"measure")。作譜ペインが種類ごとの行へ
        # 振り分けるのに使う(色で見分けていたのをやめた)。
        self._bpm_changes_raw = list(bpm_changes or [])
        self._measure_changes_raw = list(measure_changes or [])
        if self._same_input("commands", (list(bpm_changes or []),
                                         list(scroll_changes or []),
                                         list(measure_changes or []),
                                         list(gogo_regions or []))):
            return
        # DAW の下の帯(いまの BPM・拍子)が読む。先頭の基準値も残す。
        self._bpm_changes_raw = list(bpm_changes or [])
        self._measure_changes_raw = list(measure_changes or [])
        raw = []
        for t, bpm in (bpm_changes or [])[1:]:
            raw.append((t, f"BPM{bpm:g}", "#3aa0ff", "bpm"))
        for t, sc in (scroll_changes or [])[1:]:
            raw.append((t, f"HS{sc:g}", "#ff6b6b", "hs"))
        for t, num, den in (measure_changes or [])[1:]:
            raw.append((t, fmt_meter(num, den), "#e0c060", "measure"))
        self._cmd_raw = raw or None
        self._gogo_raw = list(gogo_regions or []) or None
        self._apply_offset_local(self.offset)

    def _apply_offset_local(self, offset: float):
        """OFFSET だけを差し替えてグリッドを引き直す(ヘッダには書かない)。
        OFFSET convention: chart_time = audio_time + OFFSET."""
        self.offset = offset
        if self._clicks_raw:
            self._click_audio_times = sorted(
                (t - offset, is_measure) for t, is_measure in self._clicks_raw)
            # ビートグリッドの bisect 用。命令ラベルと同じ理由で前計算する。
            self._click_time_list = [t for t, _m in self._click_audio_times]
        else:
            self._click_audio_times = None
            self._click_time_list = None
        self._rebuild_note_audio(offset)
        # 描画ループ用の前計算(作譜モードは120fpsで再描画されるので、毎フレーム
        # リスト内包で作り直すと数千件の割当が毎秒十数万回になる)。
        #  - _note_time_list: 音符時刻だけの列(bisect 用)
        #  - _measure_time_list: 小節線の時刻だけの列(白い小節線の bisect 用)
        if self._click_audio_times:
            self._measure_time_list = [t for t, is_m in self._click_audio_times if is_m]
        else:
            self._measure_time_list = None
        if self._spans_raw:
            self._span_audio = sorted((s - offset, e - offset, k) for s, e, k in self._spans_raw)
        else:
            self._span_audio = None
        if self._cmd_raw:
            self._cmd_audio = sorted(
                (t - offset, txt, col, kind) for t, txt, col, kind in self._cmd_raw)
            # 命令の時刻だけの列。_draw_command_labels が bisect に使う。音符や
            # 小節線と同じ理由で前計算する(命令が1万件を超える譜面では、毎フレーム
            # のリスト内包だけで 0.7ms かかっていた = 普通の譜面の1フレーム総額より重い)。
            self._cmd_time_list = [c[0] for c in self._cmd_audio]
        else:
            self._cmd_audio = None
            self._cmd_time_list = None
        if self._gogo_raw:
            self._gogo_audio = sorted((s - offset, e - offset) for s, e in self._gogo_raw)
        else:
            self._gogo_audio = None
        self.update()

    def set_stereo_view(self, stereo: bool):
        stereo = bool(stereo)
        if self.btn_stereo.isChecked() != stereo:
            self.btn_stereo.blockSignals(True)
            self.btn_stereo.setChecked(stereo)
            self.btn_stereo.blockSignals(False)
        self.stereo_view = stereo
        self.btn_stereo.setText("ステレオ" if stereo else "合成")
        self._place_buttons()   # ラベル幅が変わるので再フィット
        self.update()

    FOLLOW_FRAC = 0.3  # 追従時、再生位置を窓の左から何割の位置に置くか

    #: 追従窓の幅(秒)の下限。ホイールでここまで拡大できる。
    FOLLOW_WINDOW_MIN = 0.1
    #: 曲の長さが分からない(音声未読込)ときの追従窓の幅の上限(秒)。
    FOLLOW_WINDOW_FALLBACK_MAX = 60.0

    def follow_window_max(self):
        """追従窓の幅の上限(秒)。読み込んだ音声の長さ。無ければ 60 秒。"""
        d = float(self.duration or 0.0)
        if d > 0:
            return max(self.FOLLOW_WINDOW_MIN, d)
        return self.FOLLOW_WINDOW_FALLBACK_MAX

    def clamp_follow_window(self, seconds):
        """追従窓の幅を FOLLOW_WINDOW_MIN〜follow_window_max() へ押し込む。"""
        return max(self.FOLLOW_WINDOW_MIN,
                   min(float(seconds), self.follow_window_max()))

    def set_follow_window(self, seconds):
        """作譜モードの波形を「固定幅の窓 + 再生位置追従」表示にする。
        seconds に正の値を渡すとその秒数ぶんだけを表示して再生位置に追従、
        None/0 で従来のズーム表示に戻す。"""
        self._follow_window = float(seconds) if seconds and seconds > 0 else None
        # 呼び出し側が決めた既定値を覚えておく(reset_zoom の戻り先)。
        self._follow_window_default = self._follow_window
        self.update()

    def reset_zoom(self):
        """表示倍率(または追従窓の幅)を既定へ戻す。

        拡大縮小の修飾キーが環境の都合で効かず、片方向に振り切ったまま戻せなく
        なることがあるので、修飾キー無しで必ず戻せる逃げ道を用意しておく。"""
        if self._follow_window_default:
            self._follow_window = self._follow_window_default
            self.set_position(self.position_sec)
        else:
            self.zoom = 1.0
            self._stop_view_anim()
            self.view_start = 0.0
        self.update()

    # ------------------------------------------------------------------
    # 表示を滑らかに動かす
    # ------------------------------------------------------------------
    VIEW_ANIM_SEC = 0.18       # トゥイーンの長さ
    VIEW_ANIM_MS = 8           # トゥイーンの刻み(画面より細かく打って取りこぼさない)

    def view_target(self):
        """トゥイーン中なら行き先、していなければ今の位置。

        続けて動かすときは今の位置ではなく行き先から足す(1回目が終わる前に
        2回目が来ても、送った回数ぶんきっちり動く)。"""
        return self.view_start if self._view_to is None else self._view_to

    def scroll_view_to(self, target, animate=True):
        """表示の左端を target 秒へ動かす。"""
        target = max(0.0, float(target))
        if (not animate or not self.isVisible()
                or abs(target - self.view_start) < 1e-6):
            self._stop_view_anim()
            self.view_start = target
            self.update()
            return
        self._view_from = self.view_start
        self._view_to = target
        self._view_t0 = time.monotonic()
        if self._view_timer is None:
            self._view_timer = QTimer(self)
            self._view_timer.setTimerType(Qt.PreciseTimer)
            self._view_timer.timeout.connect(self._view_anim_step)
        self._view_timer.start(self.VIEW_ANIM_MS)

    def _stop_view_anim(self):
        self._view_to = None
        if self._view_timer is not None:
            self._view_timer.stop()

    def _view_anim_step(self):
        if self._view_to is None:
            self._stop_view_anim()
            return
        u = (time.monotonic() - self._view_t0) / max(1e-6, self.VIEW_ANIM_SEC)
        if u >= 1.0:
            self.view_start = self._view_to
            self._stop_view_anim()
        else:
            # 動き出しは速く、止まり際はゆっくり(ease-out)。
            e = 1.0 - (1.0 - u) ** 3
            self.view_start = self._view_from + (self._view_to - self._view_from) * e
        self.update()

    def _follow_view_start(self, seconds, span):
        """追従表示での view_start(派生クラスが振る舞いを差し替える口)。

        既定は「再生位置を窓内の一定割合の位置に保つ」。作譜ペインは、停止中に
        カーソルで動かすぶんだけ別の決め方(端に寄るまで動かさない)にしている。"""
        vs = seconds - span * self.FOLLOW_FRAC
        return max(0.0, min(vs, max(0.0, self.duration - span)))

    #: ホイールで送ったあと、赤い線が窓のここ(左からの割合)まで戻ってきたら
    #: 追従へ戻る。利用者の指定 2026-11-06:
    #:   「また赤い線を合わせても追尾してくれない」
    #:   「作譜レーンの左側35%くらいに赤いバーが来たらまた追従するように」
    FOLLOW_RESUME_FRAC = 0.35
    #: 赤い線が定位置の手前(窓の外も含む)に居るか。追いついてきたのを
    #: 拾うための目印。
    _follow_catchup = False

    def _follow_now(self, seconds, span):
        """追従して景色を動かすか。ホイールで送った間は動かさない。

        ホイールで送ったら一度切れる(流しながら先や後ろを見るため)。
        **赤い線が窓の左 FOLLOW_RESUME_FRAC まで戻ってきたら、そこで
        追い直す。** 先へ送ったときは線が追いついてきた所で自然に戻り、
        先を見ているあいだ(線がまだ窓の外か、右のほう)は戻らない。

        線の位置は**送った行き先**(view_target)で見る。景色はホイールで
        送ってもその場で飛ばず滑るので、いまの view_start で見ると回した
        直後はまだ定位置(FOLLOW_FRAC)のまま。戻る線(FOLLOW_RESUME_FRAC)が
        それより右にあるので「もう定位置のあたり」と見なされ、次のコマで
        追従へ戻って滑りが止まり、**下へ回したぶんが毎回消えていた**
        (利用者の報告 2026-11-07「再生中マウスホイールを下に回すと下に
        行かない」)。
        """
        if not self._view_free:
            return True
        if span <= 0:
            return False
        # **定位置(FOLLOW_FRAC)まで追いついた所**で戻す。窓へ入った瞬間
        # (左端)で戻すと、線を定位置へ置き直すぶん景色が 3割ぶん飛んで、
        # せっかく見ていた所が流れてしまう。
        lo = min(self.FOLLOW_FRAC, self.FOLLOW_RESUME_FRAC)
        rel = (float(seconds) - self.view_target()) / span
        # ちょうど境目のときに丸めで「まだ手前」にならないよう、わずかに甘く。
        if rel < lo - 1e-9:
            # まだ定位置の手前。**追いついてくる途中**だと覚えておく。
            self._follow_catchup = True
            return False
        if self._follow_catchup and rel <= 1.0:
            # 手前から定位置を越えた = 追いついた。コマの間隔が粗くて
            # 帯(定位置〜上限)を飛び越えても、ここで拾える。
            self._follow_catchup = False
            self._view_free = False
            self._stop_view_anim()      # 送りの途中なら、そこで打ち切る
            return True
        if rel <= self.FOLLOW_RESUME_FRAC:
            # 送った所がもう定位置のあたり。そのまま戻してよい。
            self._view_free = False
            self._stop_view_anim()
            return True
        return False

    def set_position(self, seconds: float):
        self.position_sec = seconds
        span = self._visible_span()
        if self._follow_window:
            if self._follow_now(seconds, span):
                self.view_start = self._follow_view_start(seconds, span)
        elif seconds < self.view_start or seconds > self.view_start + span:
            # 表示の外へ出たときだけ動かす。飛ばさず滑らせる。
            self.scroll_view_to(max(0.0, seconds - span * 0.1))

        # QMediaPlayer can emit positionChanged far more often than a screen
        # refreshes; a full waveform+grid repaint on every tick pegs the GUI
        # thread. 30fps is visually indistinguishable for a playhead line.
        now = time.monotonic()
        if now - self._last_repaint < (1 / 30):
            return
        self._last_repaint = now
        self.update()

    def set_position_smooth(self, seconds: float):
        """set_position の 30fps 間引きなし版。作譜モードの波形をレーンの
        120fps クロック(chart_preview の毎フレーム外挿)で駆動して滑らかに
        追従スクロールさせるための入口。非表示のときは update() が no-op に
        なるので、隠れているモードでは実質コストゼロ。"""
        self.position_sec = seconds
        span = self._visible_span()
        if self._follow_window:
            if self._follow_now(seconds, span):
                self.view_start = self._follow_view_start(seconds, span)
        elif seconds < self.view_start or seconds > self.view_start + span:
            self.scroll_view_to(max(0.0, seconds - span * 0.1))
        self.update()

    def refresh_theme(self):
        self._theme_gen = -1
        self.update()

    # ------------------------------------------------------------------
    # Coordinate mapping
    # ------------------------------------------------------------------
    # 表示幅(秒)と「秒→x の倍率」のキャッシュ。どちらも窓幅・曲の長さ・ズーム
    # ・ウィジェット幅だけで決まるのに、_sec_to_x が呼ばれるたびに計算し直して
    # いた(作譜モードの波形は 1フレームで 95回ほど呼ぶ)。
    _span_key = None
    _span_val = 1.0
    _xs_key = None
    _xs_val = 0.0

    def _visible_span(self) -> float:
        key = (self._follow_window, self.duration, self.zoom)
        if key == self._span_key:
            return self._span_val
        if self._follow_window:
            # 固定幅の窓。曲がそれより短ければ曲全体。
            if self.duration > 0:
                val = min(self._follow_window, self.duration)
            else:
                val = self._follow_window
        elif self.duration <= 0:
            val = 1.0
        else:
            val = self.duration / max(self.zoom, 0.0001)
        self._span_key = key
        self._span_val = val
        return val

    #: 時間軸が始まる x。0 なら今までどおりウィジェットいっぱい。作譜ペインは
    #: 左に行の名前の列を置くので、そのぶん右から始める(_sec_to_x/_x_to_sec を
    #: 通る描画は全部そのままずれる)。
    LANE_X0 = 0

    def _lane_w(self) -> int:
        return max(1, self.width() - self.LANE_X0)

    def _seconds_per_pixel(self) -> float:
        return self._visible_span() / self._lane_w()

    #: 描くときだけ、出した x からこれを引く。既定 0(何も変わらない)。
    #: 作譜ペインが「幅の広い帯に焼いた絵」を左へずらして貼るときに使う
    #: (chart_edit_widget._static_strip 参照)。**引き算をこの1か所でやるのが
    #: 肝心** — 呼ぶ側で view_start をずらして同じ位置を出そうとすると、
    #: 掛け算の丸めが整数の境目で揺れて、小節線と音符が 1px 食い違う。
    _x_shift = 0

    #: いま譜面に入っている DEMOSTART(音源の秒)。無ければ None。
    _demostart = None

    def set_demostart(self, sec):
        """試聴開始の印を置く秒。None で印を消す。"""
        try:
            v = None if sec is None else float(sec)
        except (TypeError, ValueError):
            v = None
        if v == self._demostart:
            return
        self._demostart = v
        self.update()

    def _sec_to_x(self, sec: float) -> int:
        key = (self._follow_window, self.duration, self.zoom, self.width())
        if key != self._xs_key:
            span = self._visible_span()
            self._xs_val = (self._lane_w() / span) if span > 0 else 0.0
            self._xs_key = key
        return (self.LANE_X0 + int((sec - self.view_start) * self._xs_val)
                - self._x_shift)

    def _x_to_sec(self, x: float) -> float:
        span = self._visible_span()
        return self.view_start + ((x - self.LANE_X0) / self._lane_w()) * span

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    #: ボタンを外の並びへ渡したか(take_buttons_out)。渡したら置き直さない。
    _buttons_out = False

    def take_buttons_out(self):
        """DAW 用: OFFSET調整・DEMOSTART のボタンを外の並びへ渡し、
        ステレオ/合成のボタンは隠す(DAW の波形は1本だけ)。渡したボタンを
        (OFFSET調整, DEMOSTART) で返す。押したときの働きはそのまま。"""
        self._buttons_out = True
        self._show_stereo = False
        self.btn_stereo.hide()
        return self.btn_offset, self.btn_demo

    def _place_buttons(self):
        if self._buttons_out:
            return
        # Size from the font's own metrics rather than hardcoded pixels: the
        # labels are Japanese and swap between ステレオ/合成, so a fixed width
        # clips the text on some fonts/DPI settings.
        btns = [self.btn_offset]
        if self._show_stereo:
            btns.append(self.btn_stereo)
        if self._show_demo:
            btns.append(self.btn_demo)
        for btn in btns:
            hint = btn.sizeHint()
            w = hint.width() + 8
            h = max(22, hint.height())
            if self._ui_scale < 0.999:
                # QPushButton の sizeHint には OS 由来の下限(幅 80px ほど)が
                # 入っていて、縮めても小さくならない。縮めるときだけ、字の
                # 幅から直に出した寸法と小さいほうを採る(等倍は従来どおり)。
                fm = btn.fontMetrics()
                w = min(w, fm.horizontalAdvance(btn.text()) + self.spx(18))
                h = min(h, max(self.spx(22), fm.height() + self.spx(6)))
                btn.setStyleSheet("QPushButton { padding: 0px; }")
            else:
                btn.setStyleSheet("")
            btn.resize(w, h)
        w = self.width()
        y = self._buttons_y()
        # 右から順に、出ているものだけを詰めて並べる。
        x = w - self.spx(6)
        for btn in (self.btn_offset, self.btn_stereo, self.btn_demo):
            if not btn.isVisible() and btn is not self.btn_offset:
                continue
            x -= btn.width()
            btn.move(x, y)
            x -= self.spx(6)

    def _buttons_y(self):
        """ボタンを置く y。既定は左上(従来どおり)。"""
        return 6

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_buttons()

    def _update_stereo_button_state(self):
        stereo_source = bool(self.mips and self.mips.n_channels >= 2)
        self.btn_stereo.setEnabled(stereo_source)

    # ------------------------------------------------------------------
    # OFFSET adjust mode
    # ------------------------------------------------------------------
    def _on_stereo_button(self, checked: bool):
        self.set_stereo_view(checked)
        self.stereoToggled.emit(checked)

    # ------------------------------------------------------------------
    # 読むだけ(Player の詳細モード)
    # ------------------------------------------------------------------
    #: 読むだけか。**既定は書ける** — Editor は何も変わらない。
    _read_only = False

    def set_read_only(self, on: bool):
        """譜面・ヘッダを変える道を全部ふさぐ(見る・動かす・再生はできる)。

        この波形では OFFSET調整(ドラッグ・矢印)と「ここを DEMOSTART に」。
        ボタンは隠し、モードにも入れない。作譜ペイン(ChartEditWaveform)は
        これに音符・命令・選択・コピー貼り付け・右クリックの道を足す。"""
        self._read_only = bool(on)
        if on:
            self.set_offset_mode(False)
            self.btn_offset.hide()
            self.btn_demo.hide()
        else:
            self.btn_offset.show()
            self.btn_demo.setVisible(self._show_demo)
        self.update()

    def read_only(self) -> bool:
        return bool(self._read_only)

    def set_offset_mode(self, on: bool):
        on = bool(on) and not self._read_only
        if self.btn_offset.isChecked() != on:
            self.btn_offset.blockSignals(True)
            self.btn_offset.setChecked(on)
            self.btn_offset.blockSignals(False)
        if self.offset_mode == on:
            return
        self.offset_mode = on
        if not on:
            self.cancel_offset_drag()
            self._readout = ""
        else:
            self._readout = f"OFFSET: {self._raw_offset(self.offset):+.3f}"
        self.setCursor(Qt.SizeHorCursor if on else Qt.ArrowCursor)
        self.offsetModeToggled.emit(on)
        self.update()

    # 以下3つはテストから直接呼べるよう、マウスイベントから分離してある。
    def _raw_offset(self, value):
        """見せる/外へ出す OFFSET(ヘッダの素の値)。

        内部の offset は「音の時刻 = 譜面の時刻 - offset」の offset で、頭へ
        助走を足したぶんだけ**引いて**ある。OFFSET 調整の読み値と
        offsetPreview / offsetCommitted は TJA に書く値そのものでないと
        いけないので、ここで助走ぶんを足して戻す。"""
        return float(value) + self._wave_lead

    def begin_offset_drag(self, x: float):
        if self._read_only:
            return
        self._offset_drag = (float(x), self.offset)
        self._readout = (f"OFFSET: {self._raw_offset(self.offset):+.3f} (Δ+0.000)")
        self.update()

    def update_offset_drag(self, x: float) -> float:
        if self._offset_drag is None:
            return self.offset
        start_x, base = self._offset_drag
        # OFFSET convention: audio_time = chart_time - OFFSET なので、グリッドを
        # 右へ動かす(+px)には OFFSET を減らす。ピクセル→秒は現在のズーム基準。
        delta = (float(x) - start_x) * self._seconds_per_pixel()
        value = base - delta
        self._apply_offset_local(value)
        self._readout = (f"OFFSET: {self._raw_offset(value):+.3f} (Δ{value - base:+.3f})")
        self.offsetPreview.emit(self._raw_offset(value))
        self.update()
        return value

    def end_offset_drag(self) -> float:
        if self._offset_drag is None:
            return self.offset
        base = self._offset_drag[1]
        value = self.offset
        self._offset_drag = None
        self._readout = (f"OFFSET: {self._raw_offset(value):+.3f} (Δ{value - base:+.3f})")
        self.offsetCommitted.emit(self._raw_offset(value))
        self.update()
        return value

    def cancel_offset_drag(self) -> bool:
        """Escape: 確定せずドラッグ開始時の OFFSET に戻す。"""
        if self._offset_drag is None:
            return False
        base = self._offset_drag[1]
        self._offset_drag = None
        self._apply_offset_local(base)
        self._readout = f"OFFSET: {self._raw_offset(base):+.3f} (取消)"
        self.offsetPreview.emit(self._raw_offset(base))
        self.update()
        return True

    def nudge_offset(self, delta: float) -> float:
        if self._read_only:
            return self.offset
        value = self.offset + delta
        self._apply_offset_local(value)
        self._readout = (f"OFFSET: {self._raw_offset(value):+.3f} (Δ{delta:+.3f})")
        self.offsetCommitted.emit(self._raw_offset(value))
        self.update()
        return value

    # ------------------------------------------------------------------
    # Interaction
    # ------------------------------------------------------------------
    # ホイール1目盛りで動かす量(表示幅に対する割合)。
    SCROLL_FRAC = 0.15

    # 拡大縮小の修飾キー。Alt だけだと Windows 側(メニュー起動・IME・マウス
    # ユーティリティ)に取られて波形まで届かないことがあるので、横取りされにくい
    # Ctrl でも同じことができるようにしてある。エディタの Ctrl+ホイール
    # (フォントサイズ)とは別ウィジェットなので衝突しない。
    ZOOM_MODIFIERS = Qt.AltModifier | Qt.ControlModifier

    #: Shift + ホイールで何目盛ぶん飛ばすか。
    WHEEL_JUMP_MEASURES = 4

    #: ホイール1目盛で動かす量。1小節(または表示幅の決まった割合)の何倍か。
    #: 1.0 だときっちり1小節ぶん動いて行き過ぎる、という声で 0.7 にした
    #: (利用者の指定 2026-11-05)。
    WHEEL_STEP_FRAC = 0.7

    def _wheel_view_step(self):
        """ホイール1目盛で動かす秒数。作譜ペインは1小節ぶんに差し替える。"""
        return max(0.05, self._visible_span() * self.SCROLL_FRAC
                   * self.WHEEL_STEP_FRAC)

    @staticmethod
    def _wheel_delta(event):
        """ホイールの量(上 = 正)。縦が 0 なら横の値を使う。

        Windows では Alt を押しながら回すと Qt が**横のホイール**として
        届ける(angleDelta の y が 0 で x に ±120)。縦だけを見ていたので
        Alt+ホイールの拡大縮小が片方にしか効かなかった(利用者の報告
        2026-11-13)。向きの符号は縦のときと同じに入っている。"""
        d = event.angleDelta()
        return d.y() or d.x()

    def _wheel_notches(self, event):
        """そのホイール操作が何目盛ぶんか。

        1目盛 = 120。高分解能のホイールやタッチパッドは**もっと細かい値**で
        刻んで送ってくるので、端数のまま使う — 1イベント=1目盛に丸めると、
        少し回しただけで1小節飛んで「滑らかでない」(利用者の指定
        2026-11-05)。向きはそのまま符号で入る。"""
        d = float(self._wheel_delta(event))
        if d == 0.0:
            return 0.0
        n = d / 120.0
        # 取りこぼし防止: どんなに小さくても 1/8 目盛ぶんは動かす。
        if abs(n) < 0.125:
            n = 0.125 if n > 0 else -0.125
        return n

    def scroll_view_free(self, step, span=None):
        """景色だけを step 秒ぶん送る(赤い線は動かさない)。

        追従表示のときは、送ったあとに追い掛け直されると送った意味が
        無いので、_view_free を立てて追従を止める。**一度切れたら、
        再生を始め直すまで戻らない**(利用者の指定 2026-11-05)。
        """
        if span is None:
            span = self._visible_span()
        hi = (max(0.0, self.duration - span) if self.duration > 0
              else self.view_target() + step)
        dest = max(0.0, min(self.view_target() + step, hi))
        if self._follow_window:
            self._view_free = True
            # 送り直したら、追いつき待ちも数え直す(前の送りの名残で
            # すぐ戻ってしまわないように)。
            self._follow_catchup = False
        self.scroll_view_to(dest)
        self.update()

    def wheelEvent(self, event):
        """ホイール = 移動、Alt(または Ctrl)+ホイール = 拡大縮小。

        以前はホイールがそのまま拡大縮小だったが、波形は「見たい所へ動かす」
        操作のほうが圧倒的に多いので、素のホイールを移動に割り当てる。

        向きは譜面レーンに合わせる: 上に回すと先へ進む。以前は逆で、レーンの
        上で回すのと波形の上で回すのとで譜面が反対に動いていた。"""
        d = self._wheel_delta(event)
        if not (event.modifiers() & self.ZOOM_MODIFIERS):
            # レーンと繋がっているとき(作譜モードの波形)は、レーンの小節移動を
            # そのまま呼ぶ。向きもトゥイーンもレーンと完全に同じになる — 秒数で
            # シークしていた頃は、シークのたびに表示が飛んでかくかく動いていた。
            # **動かすのは景色だけ。赤い線(再生位置)は動かさない。**
            # 以前はレーンの小節移動(= シーク)を呼んでいたので、先や
            # 後ろを見るのに曲のほうが飛んでいた。しかも1目盛で1小節
            # 動くため、回しすぎると戻すのが大変だった(利用者の要望
            # 2026-11-05「赤い線を動かすのはクリックだけでいい」)。
            span = self._visible_span()
            step = self._wheel_view_step() * self._wheel_notches(event)
            if event.modifiers() & Qt.ShiftModifier:
                step *= self.WHEEL_JUMP_MEASURES
            self.scroll_view_free(step, span)
            event.accept()
            return

        if d == 0:
            # 量の無いホイール(タッチパッドの終わりの合図など)で縮めない。
            event.accept()
            return
        factor = 1.25 if d > 0 else 1 / 1.25
        if self._follow_window:
            # 追従モードでは窓幅そのものを増減(上スクロールで拡大表示=窓を狭く)。
            self._follow_window = self.clamp_follow_window(
                self._follow_window / factor)
            self.set_position(self.position_sec)  # 追従位置を取り直して即反映
            self.update()
            self.followWindowChanged.emit(self._follow_window)
            event.accept()
            return
        old_span = self._visible_span()
        mouse_sec = self._x_to_sec(event.position().x())
        # 拡大縮小はマウスの下の位置を固定して動かすので、トゥイーンは挟まない
        # (滑らせると指した位置から離れていく)。走っていれば止める。
        self._stop_view_anim()
        self.zoom = max(self.MIN_ZOOM, min(self.zoom * factor, self.MAX_ZOOM))
        new_span = self._visible_span()
        self.view_start = mouse_sec - (mouse_sec - self.view_start) * (new_span / old_span if old_span else 1)
        self.view_start = max(0.0, min(self.view_start, max(0.0, self.duration - new_span)))
        self.update()
        event.accept()

    # ---- DAW の範囲選択 ------------------------------------------------
    #: これより動かなければ「押しただけ」(その位置へ送る)。
    RANGE_DRAG_MIN_PX = 4
    #: 範囲の端からこれだけ以内を押すと、その端をつかむ。
    RANGE_EDGE_PX = 6

    def _range_edge_at(self, x):
        """x が範囲の端の近くなら、その反対側の端(動かない側)の時刻。"""
        rng = self._sel_range
        if rng is None or not self._range_select:
            return None
        d0 = abs(self._sec_to_x(rng[0]) - x)
        d1 = abs(self._sec_to_x(rng[1]) - x)
        if min(d0, d1) > self.RANGE_EDGE_PX:
            return None
        return rng[1] if d0 <= d1 else rng[0]

    def set_range_select(self, on: bool):
        """ドラッグで範囲を選べるようにする(DAW モード)。"""
        self._range_select = bool(on)
        if not on:
            self.set_selection_range(None)

    def set_shift_mode(self, on: bool):
        """ドラッグで音源そのものを左右にずらす(DAW の「移動」)。"""
        self._shift_mode = bool(on)
        self._shift_drag = None
        self._clip_shift = 0.0
        self.setCursor(Qt.SizeHorCursor if on else Qt.ArrowCursor)
        self.update()

    def set_alt_shift(self, on: bool):
        """Alt+ドラッグで「移動」を使えるようにする。"""
        self._alt_shift = bool(on)

    def _shift_amount(self, x):
        """押した所から x までのずらし量(秒)。スナップが有れば、つかんだ
        音の位置がグリッドの線に乗るように寄せる。音が全部消えるほどは
        左へ送らない。"""
        dr = self._shift_drag
        raw = self._x_to_sec(x) - self._x_to_sec(dr["x"])
        d = self._drag_snap(dr["t"] + raw) - dr["t"]
        if self.mips is not None:
            d = max(d, -max(0.0, self.mips.duration - 0.01))
        return round(d, 3)

    def set_snap_mode(self, mode):
        self._snap_mode = mode if mode in ("beat", "bar") else None

    def set_chart_strips(self, on: bool):
        """下の音符・命令の帯を出すか(DAW では出さない)。"""
        self._chart_strips = bool(on)
        self.update()

    def selection_range(self):
        return self._sel_range

    def range_drag_text(self):
        """範囲をドラッグしている間だけ出す長さ。それ以外は空。"""
        dr, rng = self._range_drag, self._sel_range
        if dr is None or not dr["moved"] or rng is None:
            return ""
        return "%.3f 秒" % (rng[1] - rng[0])

    def selection_anchor(self):
        """範囲の動かない側の端。分からなければ左端。範囲が無ければ None。"""
        rng = self._sel_range
        if rng is None:
            return None
        a = self._sel_anchor
        if a is not None and (abs(a - rng[0]) < 1e-9 or abs(a - rng[1]) < 1e-9):
            return a
        return rng[0]

    def extend_selection_to(self, t: float):
        """範囲を起点から t まで広げる(縮める)。範囲が無ければカーソルが起点。"""
        a = self.selection_anchor()
        if a is None:
            a = self.position_sec
        self.set_selection_range((a, t), anchor=a)

    def set_selection_range(self, rng, anchor=None):
        self._sel_anchor = None if rng is None else anchor
        rng = None if rng is None else (min(rng), max(rng))
        if rng is not None and rng[1] - rng[0] <= 1e-9:
            rng = None
        if rng == self._sel_range:
            return
        self._sel_range = rng
        self.rangeChanged.emit(rng)
        self.update()

    #: マウス操作中に Ctrl を押している(その間はグリッドに吸い付かない)。
    _snap_off = False

    def _drag_snap(self, t: float) -> float:
        """ドラッグ用の吸い付け。Ctrl を押している間はそのまま。"""
        return t if self._snap_off else self.snap_time(t)

    def snap_time(self, t: float) -> float:
        """音声時刻 t をいちばん近いグリッドの線(拍・小節線)へ寄せる。
        線が無ければそのまま。"""
        if self._snap_mode is None:
            return t
        times = (self._measure_time_list if self._snap_mode == "bar"
                 else self._click_time_list)
        if not times:
            return t
        i = bisect.bisect_left(times, t)
        best = None
        for j in (i - 1, i):
            if 0 <= j < len(times) and (best is None
                                        or abs(times[j] - t) < abs(best - t)):
                best = times[j]
        return best

    def _draw_selection(self, painter, y0, h, t0, t1):
        rng = self._sel_range
        if rng is None or rng[1] < t0 or rng[0] > t1:
            return
        x0 = self._sec_to_x(rng[0])
        x1 = self._sec_to_x(rng[1])
        col = QColor(self._pal["accent"])
        col.setAlphaF(0.22)
        painter.fillRect(x0, y0, max(1, x1 - x0), h, col)
        col.setAlphaF(0.9)
        painter.setPen(QPen(col, 1))
        painter.drawLine(x0, y0, x0, y0 + h)
        painter.drawLine(x1, y0, x1, y0 + h)

    def mousePressEvent(self, event):
        self.setFocus(Qt.MouseFocusReason)
        self._snap_off = bool(event.modifiers() & Qt.ControlModifier)
        if event.button() != Qt.LeftButton:
            return
        if self.offset_mode:
            self.begin_offset_drag(event.position().x())
            return
        alt = (self._range_select and self._alt_shift
               and bool(event.modifiers() & Qt.AltModifier))
        if self._shift_mode or alt:
            x = event.position().x()
            self._shift_drag = {"x": x, "t": self._x_to_sec(x), "moved": False,
                                "alt": alt}
            if alt:
                self.set_selection_range(None)
                self.setCursor(Qt.SizeHorCursor)
            return
        if self._range_select:
            x = event.position().x()
            t = self._drag_snap(self._x_to_sec(x))
            if event.modifiers() & Qt.ShiftModifier:
                # Shift+クリック: 今の範囲(無ければカーソル)からここまで広げる。
                # そのままドラッグすれば動く側の端がついてくる。
                self.extend_selection_to(t)
                a = self.selection_anchor()
                self._range_drag = {"x": x, "t": self.position_sec if a is None else a,
                                    "moved": True}
                return
            other = self._range_edge_at(x)
            if other is not None:
                # 範囲の端をつかんだ: 反対側を起点にして、つかんだ端だけ動かす。
                self._range_drag = {"x": x, "t": other, "moved": True}
                return
            self._range_drag = {"x": x, "t": t, "moved": False}
            return
        self._dragging = True
        self.seekRequested.emit(max(0.0, self._x_to_sec(event.position().x())))

    def mouseMoveEvent(self, event):
        self._snap_off = bool(event.modifiers() & Qt.ControlModifier)
        if not (event.buttons() & Qt.LeftButton):
            if self._range_select and not self.offset_mode and not self._shift_mode:
                edge = self._range_edge_at(event.position().x()) is not None
                self.setCursor(Qt.SizeHorCursor if edge else Qt.ArrowCursor)
            return
        if self._offset_drag is not None:
            self.update_offset_drag(event.position().x())
            return
        sd = self._shift_drag
        if sd is not None:
            x = event.position().x()
            if not sd["moved"] and abs(x - sd["x"]) < self.RANGE_DRAG_MIN_PX:
                return
            sd["moved"] = True
            self._clip_shift = self._shift_amount(x)
            self.update()
            return
        dr = self._range_drag
        if dr is not None:
            x = event.position().x()
            if not dr["moved"] and abs(x - dr["x"]) < self.RANGE_DRAG_MIN_PX:
                return
            dr["moved"] = True
            self.set_selection_range(
                (dr["t"], self._drag_snap(self._x_to_sec(x))), anchor=dr["t"])
            return
        if self._dragging:
            self.seekRequested.emit(max(0.0, self._x_to_sec(event.position().x())))

    def mouseReleaseEvent(self, event):
        if self._offset_drag is not None:
            self.end_offset_drag()
        sd, self._shift_drag = self._shift_drag, None
        if sd is not None:
            d, self._clip_shift = self._clip_shift, 0.0
            if sd.get("alt") and not self._shift_mode:
                self.setCursor(Qt.ArrowCursor)
            if not sd["moved"]:
                self.seekRequested.emit(max(0.0, self._x_to_sec(event.position().x())))
            elif abs(d) > 1e-9:
                self.clipShifted.emit(d)
            self.update()
            return
        dr, self._range_drag = self._range_drag, None
        if dr is not None:
            self.update()
        if dr is not None and not dr["moved"]:
            # 押しただけ: 選択を消して、その位置へ送る(今までの波形と同じ)。
            self.set_selection_range(None)
            self.seekRequested.emit(max(0.0, self._x_to_sec(event.position().x())))
        self._dragging = False

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape and self.cancel_offset_drag():
            return
        if self.offset_mode and key in (Qt.Key_Left, Qt.Key_Right):
            step = self.NUDGE_STEP_COARSE if (event.modifiers() & Qt.ShiftModifier) else self.NUDGE_STEP
            # 右矢印 = グリッドを右へ = OFFSET を減らす(ドックの +/- ボタンの
            # 並びと同じ空間的な対応)。
            self.nudge_offset(-step if key == Qt.Key_Right else step)
            return
        if key == Qt.Key_Space:
            if self._toggle_play_cb:
                self._toggle_play_cb()
            return
        if key == Qt.Key_0:
            # 拡大縮小の修飾キーが効かない環境でも、必ず既定に戻せるように。
            # Home は譜面レーンの「曲頭へ」なので、こちらでは横取りしない。
            self.reset_zoom()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def _check_theme(self):
        if self._theme_gen != theme.GENERATION:
            self._pens.clear()
            self._lane_color = None
            self._theme_gen = theme.GENERATION

    def _pen(self, key: str, width: int = 1) -> QPen:
        self._check_theme()
        cache_key = (key, width)
        pen = self._pens.get(cache_key)
        if pen is None:
            pen = QPen(QColor(self._pal[key]))
            pen.setWidth(width)
            self._pens[cache_key] = pen
        return pen

    #: 音符の丸の半径と、連打/風船のバーの太さ。作譜ペインは行が高いので
    #: 派生クラスで大きくする(利用者の指定 2026-09-25)。
    NOTE_R = 8
    NOTE_R_BIG = 11
    SPAN_TH = 14
    SPAN_TH_BIG = 20
    #: 波形の縦の倍率(1.0 = 行の高さの 0.9 いっぱい)。
    LANE_GAIN = 1.0

    NOTE_STRIP_H = 40  # 音符を波形の下に置く帯(譜面)の高さ
    # 命令ラベルを譜面の下に置く帯の高さ。BPM/SCROLL/拍子が同時刻付近に並ぶと
    # 最大3段に積むうえ、最下段に CHECK POINT ラベルも出すので、それらが
    # 見切れないだけの高さを確保する。
    CMD_STRIP_H = 56

    # ------------------------------------------------------------------
    # 表示倍率(ui_scale 参照)
    #
    # 自分で絵を描くので、px の定数は自分で掛け直す。**クラスの値を原寸と
    # して読み、結果はインスタンスへ置く** — こうすると倍率を往復しても
    # 丸めの誤差がたまらず、派生クラスが上書きした値もそのまま生きる。
    # ------------------------------------------------------------------
    #: 倍率で掛け直す px の定数。派生クラスは足すだけでよい。
    SCALED_PX = ("NOTE_R", "NOTE_R_BIG", "SPAN_TH", "SPAN_TH_BIG",
                 "NOTE_STRIP_H", "CMD_STRIP_H", "LANE_X0")
    _ui_scale = 1.0
    #: 外から setFixedHeight されている高さの原寸(初回に覚える)。
    _base_fixed_h = None
    #: 板の文字の原寸。ボタンは文字から寸法を決めるので、ここを縮めれば従う。
    _base_font = None

    def ui_scale(self) -> float:
        return self._ui_scale

    def fpx(self, n) -> int:
        """文字の px を倍率ぶん縮める(小さすぎると読めないので下限 7px)。"""
        if self._ui_scale >= 0.999:
            return int(n)
        return max(7, int(round(n * self._ui_scale)))

    def spx(self, n) -> int:
        """描くときの px(余白・字を置く枠など)を倍率ぶん縮める。"""
        if self._ui_scale >= 0.999 or n <= 0:
            return int(n)
        return max(1, int(round(n * self._ui_scale)))

    def set_ui_scale(self, s: float):
        """倍率ぶん中身ごと縮める(1.0 で原寸)。"""
        s = max(0.25, min(1.0, float(s)))
        if abs(s - self._ui_scale) < 1e-6:
            return
        if self._base_fixed_h is None:
            # 高さを外から固定されている(作譜ペインの 300px など)なら、
            # それも掛け直す。親が入れ替わることがあるので自分で持つ。
            self._base_fixed_h = (self.minimumHeight()
                                  if self.minimumHeight() == self.maximumHeight()
                                  else 0)
        if self._base_font is None:
            f0 = self.font()
            self._base_font = (f0.pointSizeF(), f0.pixelSize())
        self._ui_scale = s
        # 板の文字。乗っているボタン(合成 / OFFSET調整)は sizeHint から
        # 寸法を決めているので、ここを縮めればボタンも一緒に小さくなる。
        pt, fpx = self._base_font
        f = self.font()
        if fpx > 0:
            f.setPixelSize(max(7, int(round(fpx * s))))
        elif pt > 0:
            f.setPointSizeF(max(5.0, pt * s))
        self.setFont(f)
        if self._base_fixed_h:
            self.setFixedHeight(max(1, int(round(self._base_fixed_h * s))))
        cls = type(self)
        for name in self.SCALED_PX:
            base = getattr(cls, name)
            if s >= 0.999:
                self.__dict__.pop(name, None)       # 原寸に戻す
            else:
                setattr(self, name, max(1, int(round(base * s)))
                        if base > 0 else base)
        self.on_ui_scale_changed()
        self._place_buttons()
        self.update()

    def on_ui_scale_changed(self):
        """倍率が変わったときに、焼いてある絵や文字の幅を捨てる。"""
        self._note_spr_cache = None
        self._label_font_cache = None

    def _strip_rects(self):
        """上から順に「波形 / 譜面(音符) / 命令」の3段の縦位置。

        戻り値 (波形の高さ, 譜面帯の上端, 譜面帯の高さ, 譜面帯の下端,
        命令帯の高さ)。譜面/命令帯は該当データがあるときだけ確保する
        (ドック側の波形は音符を渡さないので従来どおり波形だけになる)。

        paintEvent の中で数えていたものを切り出しただけ。作譜モードの
        サブクラスがグリッドやカーソルを同じ帯へ重ねるために要る。"""
        h = self.height()
        if not self._chart_strips:
            return (h, h, 0, h, 0)
        note_strip = self.NOTE_STRIP_H if (self._note_audio or self._span_audio) else 0
        cmd_strip = self.CMD_STRIP_H if (self._cmd_audio or self._checkpoint_audio) else 0
        wh = h - note_strip - cmd_strip
        return (wh, wh, note_strip, wh + note_strip, cmd_strip)

    # ------------------------------------------------------------------
    # 絵をゲーム画面の面の中へ描いてもらう
    # ------------------------------------------------------------------
    # ペインとゲーム画面が同じ窓に並んでいると、ペインを1回塗るたびに窓
    # ぜんたいの組み直しが走って、レーンと綱引きになる(中身が空でも起きる)。
    # ゲーム画面の GPU の面へ続けて描いてもらえば、1コマで一度に出るので
    # 綱引きが消える(game_screen.attach_pane に実測値がある)。
    #
    # そのときも**ウィジェットそのものは残す** — マウス・キー・上に乗せた
    # ボタン・命令の入力欄は今までどおりに効かせたいので、画面の子として
    # 置いたまま、中身だけ描かないで透かしておく。
    #: 「塗り直して」の言い先。None なら今までどおり自分で塗る。
    _drawn_by = None

    def set_drawn_by(self, cb):
        """絵を誰かに描いてもらうかどうか(cb は塗り直しを頼む先)。"""
        self._drawn_by = cb
        on = cb is not None
        # 自分では塗らないので、地も持たない(下の面が透ける)。
        self.setAttribute(Qt.WA_NoSystemBackground, on)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setAttribute(Qt.WA_TranslucentBackground, on)

    def update(self, *args):
        cb = self._drawn_by
        if cb is not None:
            cb()                       # 描くのは画面のほう。そちらを塗り直す
            return
        super().update(*args)

    def paintEvent(self, event):
        if self._drawn_by is not None:
            return                     # 中身はゲーム画面の面へ描かれている
        painter = QPainter(self)
        try:
            self.paint_pane(painter)
        finally:
            painter.end()

    def paint_pane(self, painter):
        """ペインの中身を painter へ描く。描き先は自分でも画面の面でもよい。"""
        w = self.width()
        h = self.height()
        painter.fillRect(self.rect(), QColor(self._pal["bg2"]))

        t0 = self.view_start
        t1 = t0 + self._visible_span()

        wh, note_top, note_strip, note_bottom, cmd_strip = self._strip_rects()

        mips = self.mips
        stereo = bool(mips and mips.n_channels >= 2 and self.stereo_view)
        if mips and not mips.is_empty() and w > 0:
            if stereo:
                # 2レーンは同じ高さにしておく(バッファを使い回すため)。
                lane_h = wh // 2
                self._draw_lane(painter, 0, 0, lane_h, t0, t1, w, "L")
                self._draw_lane(painter, 1, wh - lane_h, lane_h, t0, t1, w, "R")
                painter.setPen(self._pen("border"))
                painter.drawLine(0, lane_h, w, lane_h)
            else:
                self._draw_lane(painter, WaveformMips.MIX, 0, wh, t0, t1, w, None)

        # GOGO は波形域の上に薄く重ねる(音符帯側にも下で別途重ねる)。
        self._fill_gogo(painter, 0, wh, t0, t1)
        self._draw_grid(painter, w, wh, t0, t1)
        self._draw_selection(painter, 0, wh + note_strip, t0, t1)
        if self._shift_drag is not None and self._shift_drag["moved"]:
            painter.setPen(QColor(self._pal["accent"]))
            painter.drawText(8, 16, "%+.3f 秒" % self._clip_shift)
        elif self.range_drag_text():
            painter.setPen(QColor(self._pal["accent"]))
            painter.drawText(8, 16, self.range_drag_text())

        if note_strip:
            # 譜面帯: 背景 → GOGO帯 → 白い小節線 → 音符/スパン。
            painter.fillRect(0, note_top, w, note_strip, QColor(self._pal["bg"]))
            painter.setPen(self._pen("border"))
            painter.drawLine(0, note_top, w, note_top)
            self._fill_gogo(painter, note_top, note_strip, t0, t1)
            self._draw_measure_lines(painter, note_top, note_strip, t0, t1)
            self._draw_notes(painter, w, t0, t1, note_top + note_strip // 2)

        if cmd_strip:
            # 命令帯: 譜面のさらに下。ラベル + その時刻へ伸びる縦線。
            painter.fillRect(0, note_bottom, w, cmd_strip, QColor(self._pal["bg2"]))
            painter.setPen(self._pen("border"))
            painter.drawLine(0, note_bottom, w, note_bottom)
            self._draw_checkpoints(painter, note_top, note_bottom, cmd_strip, t0, t1)
            self._draw_command_labels(painter, w, note_top, note_bottom, cmd_strip, t0, t1)

        self._draw_demostart(painter, h, t0, t1)

        painter.setPen(self._pen("err", 2 if self.offset_mode else 1))
        x = self._sec_to_x(self.position_sec)
        painter.drawLine(x, 0, x, h)

        self._draw_offscreen_mark(painter, w, 0, h)

        if self.offset_mode:
            # モードが有効なのが一目で分かるよう、枠を強調色で囲って読み値を出す。
            painter.setPen(self._pen("accent2", 2))
            painter.drawRect(1, 1, w - 2, h - 2)
            if self._readout:
                painter.setPen(QColor(self._pal["bg"]))
                painter.fillRect(6, h - 24, 240, 18, QColor(self._pal["accent2"]))
                painter.drawText(10, h - 10, self._readout)

    def _draw_offscreen_mark(self, p, w, y, h, t0=None, t1=None, x0=0):
        """赤い線が画面の外にあるとき、その側の端に三角を出す。

        ホイールが景色だけを動かすようになったので、送りすぎると赤い線が
        見えなくなる。どちら側にあるかだけ分かればよいので、字は出さずに
        印だけ(利用者の指定 2026-11-05)。
        """
        t = self.position_sec
        if t0 is None:
            t0 = self.view_start
        if t1 is None:
            t1 = t0 + self._visible_span()
        if t0 <= t <= t1:
            return
        left = t < t0
        cy = y + h // 2
        s = max(5, min(9, h // 6))
        x = x0 + 3 if left else w - 4
        tip = QPolygon([QPoint(x, cy), QPoint(x + (s if left else -s), cy - s),
                        QPoint(x + (s if left else -s), cy + s)])
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self._pal["err"]))
        p.drawPolygon(tip)
        p.restore()

    def _lane_qcolor(self):
        """波形の色。派生クラスが変えられるようにする。"""
        return QColor(self._pal["accent"])

    def _lane_buffer(self, w: int, h: int):
        buf = self._lane_buf
        if buf is None or buf.shape != (h, w):
            buf = np.zeros((h, w), dtype=np.uint32)
            self._lane_buf = buf
            self._lane_rows = np.arange(h, dtype=np.float32).reshape(-1, 1)
        return buf, self._lane_rows

    def wave_gain(self):
        """波形の縦の倍率(1.0 = そのまま)。作譜ペインだけ利用者が変えられる。"""
        return 1.0

    def _draw_lane(self, painter, channel, y_top: int, lane_h: int,
                   t0: float, t1: float, w: int, label):
        """1レーン分の波形を描く。

        幅ぶんの列を1本ずつ drawLine したり 2*w 点のポリゴンを組んだりすると、
        QPointF/QLineF の生成コスト(1600px で 3ms超)が支配的になる。ここでは
        列エンベロープから塗りつぶしマスクを numpy で一気に作り、その ARGB
        バッファを QImage として1回 drawImage する(実測 1/4 の時間)。"""
        w = int(w)
        lane_h = int(lane_h)
        if w < 1 or lane_h < 2:
            return
        self._check_theme()
        if self._lane_color is None:
            self._lane_color = np.uint32(self._lane_qcolor().rgba())

        # 音源の頭に足した無音のぶん、元データでは手前を読む。
        # 範囲の外(= 助走の中)は mips が 0 を返すので、そのまま平らになる。
        lead = self._wave_lead + self._clip_shift
        _mins, maxs = self.mips.peaks(channel, t0 - lead, t1 - lead, w)
        mid = (lane_h - 1) / 2.0
        # LANE_GAIN で縦に伸ばす(作譜ペインは行が高いので、素の倍率だと
        # 真ん中に細い帯が見えるだけになる)。はみ出しは行の高さで頭打ち。
        half = min(mid, mid * 0.9 * self.LANE_GAIN)
        # 利用者が決める縦の倍率。**振幅そのもの**を伸ばして行の高さで切る
        # (上の half は既に行いっぱいで頭打ちなので、あちらを増やしても
        # 1px も変わらない)。音が小さい曲でアタックが見えない、という
        # 報告への対応(2026-10-08)。
        g = self.wave_gain()
        if g != 1.0:
            maxs = np.minimum(maxs * g, 1.0)
        top = mid - maxs * half
        bottom = mid + maxs * half

        buf, rows = self._lane_buffer(w, lane_h)
        mask = (rows >= top) & (rows <= bottom)
        np.multiply(mask, self._lane_color, out=buf, dtype=np.uint32, casting="unsafe")
        # buf は self が保持しているので drawImage が終わるまで生きている。
        img = QImage(buf.data, w, lane_h, QImage.Format_ARGB32_Premultiplied)
        painter.drawImage(self.LANE_X0, int(y_top), img)

        if label:
            painter.setPen(self._pen("fg_dim"))
            painter.drawText(self.LANE_X0 + 6, int(y_top) + 14, label)

    def _note_pixmap(self, fill: QColor, r: int) -> QPixmap:
        """半径 r・色 fill の音符の丸(クリーム色のフチ付き)を1回だけ描いて
        キャッシュする。2倍で描いて縮小するのでフチが滑らか。"""
        key = (fill.rgba(), r)
        pix = self._note_pix_cache.get(key)
        if pix is None:
            ss = 2
            d = r * 2 * ss
            img = QImage(d + 2 * ss, d + 2 * ss, QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(QPen(QColor("#fbf3e0"), 2 * ss))
            p.setBrush(QBrush(fill))
            p.drawEllipse(ss, ss, d, d)
            p.end()
            side = r * 2 + 2
            pix = QPixmap.fromImage(
                img.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self._note_pix_cache[key] = pix
        return pix

    #: 音符の輪とスパンの色。作譜ペインは毎コマここを通るので、QColor を
    #: 1個ずつ作り直さない(色は固定なので作り直す意味もない)。
    _NOTE_RING = QColor("#fbf3e0")
    _SPAN_COLORS = {"roll": QColor("#fcdb38"), "roll_big": QColor("#fcdb38"),
                    "balloon": QColor("#ff9f43"), "kusudama": QColor("#ff9f43")}
    #: 音符の絵の使い回し。鍵は (ドンの色, カッの色, 半径, 大きい半径)。
    _note_spr_cache = None
    #: _span_index_for の作り置き (元の列, 引き出し)。
    _span_index = (None, None)

    def _span_index_for(self, sa):
        """スパンの列 sa から、二分探索用の列と筆・ペンを作る(列が変わったときだけ)。

        返すのは (始点の列, 終点の累積最大の列, {種類: QBrush}, 頭のペン)。
        _span_audio は譜面や OFFSET が変わるたびに新しい列になるので、
        「同じ列か」は is で見れば足りる。"""
        cached, idx = self._span_index
        if cached is sa:
            return idx
        starts, end_max = [], []
        m = float("-inf")
        brushes = {}
        span_col = self._SPAN_COLORS
        for s, e, kind in sa:
            starts.append(s)
            m = e if e > m else m
            end_max.append(m)
            if kind not in brushes:
                brushes[kind] = QBrush(span_col.get(kind, QColor("#fcdb38")))
        idx = (starts, end_max, brushes, QPen(self._NOTE_RING, 2))
        self._span_index = (sa, idx)
        return idx

    def _draw_notes(self, painter, w: int, t0: float, t1: float, cy: int):
        """作譜モード: 波形の下の帯に譜面を描く。連打/風船/くす玉のスパン(バー)
        を先に、その上に音符(ドン=赤 / カ=青、大音符は大きめ)を円で描く。
        cy は帯の中心 y。"""
        painter.setRenderHint(QPainter.Antialiasing, True)

        # --- 連打/風船/くす玉のスパン(バー + 頭) ---
        # **見えている区間だけを二分探索で切り出す。** 以前は毎コマすべての
        # 区間をなめ、区間ごとに QBrush / QPen を作り直していた(利用者の承認
        # 2026-11-14)。描く順番・描き方そのものは変えない(見た目は1画素も
        # 変えない約束。作譜ペインの grab() を前後で比べて同一)。
        #
        # 頭の丸と棒を作り置きの絵で貼る案も試したが、この画面の描き手
        # (OpenGL2)ではアンチエイリアスの丸を描くのと絵を貼るのがほぼ同じ
        # 速さで、棒を3つに割って貼ると逆に遅くなった(実測 2026-11-14)。
        # なので形は今までどおり直に描く。
        sa = self._span_audio
        if sa:
            idx = self._span_index_for(sa)
            starts, end_max, brushes, head_pen = idx
            # end_max[i] は 0..i 番目の終点の最大。これより前の区間はすべて
            # t0 より前で終わっている。始点は昇順(_apply_offset_local で sorted)。
            lo = bisect.bisect_left(end_max, t0)
            hi = bisect.bisect_right(starts, t1)
            for i in range(lo, hi):
                s, e, kind = sa[i]
                if e < t0 or s > t1:
                    continue
                xs = self._sec_to_x(s)
                xe = self._sec_to_x(e)
                brush = brushes[kind]
                th = self.SPAN_TH_BIG if kind == "roll_big" else self.SPAN_TH
                painter.setPen(Qt.NoPen)
                painter.setBrush(brush)
                painter.drawRoundedRect(min(xs, xe), cy - th // 2, max(2, abs(xe - xs)), th, th // 2, th // 2)
                # 頭(始点)を丸で強調。風船/くす玉はそれと分かる色に。
                hr = (self.SPAN_TH // 2 + 3 if kind in ("balloon", "kusudama")
                      else (self.SPAN_TH_BIG // 2 + 1 if kind == "roll_big"
                            else self.SPAN_TH // 2 + 2))
                painter.setPen(head_pen)
                painter.drawEllipse(QPoint(xs, cy), hr, hr)

        # --- 音符(1〜4) ---
        na = self._note_audio
        if na:
            # 時刻列は前計算済み(_apply_offset_local)。以前はここで毎フレーム
            # リスト内包で作り直しており、120fps×数千音符ぶんの割当になっていた。
            times = self._note_time_list or []
            lo = max(0, bisect.bisect_left(times, t0) - 1)
            hi = bisect.bisect_right(times, t1) + 1
            don = self._pal["don"]
            ka = self._pal["ka"]
            # 事前描画したピクスマップを貼るだけ(アンチエイリアスの
            # drawEllipse+ペンを毎フレーム音符数ぶん実行しない)。
            # 4枚の組もそのまま使い回す — 色か半径が変わるまで同じもの。
            r, rb = self.NOTE_R, self.NOTE_R_BIG
            key = (don, ka, r, rb)
            got = self._note_spr_cache
            if got is None or got[0] != key:
                dc, kc = QColor(don), QColor(ka)
                spr = {
                    (False, True): self._note_pixmap(dc, r),
                    (False, False): self._note_pixmap(kc, r),
                    (True, True): self._note_pixmap(dc, rb),
                    (True, False): self._note_pixmap(kc, rb),
                }
                self._note_spr_cache = (key, spr)
            else:
                spr = got[1]
            for t, c in na[lo:hi]:
                x = self._sec_to_x(t)
                big, is_don = c in ("3", "4"), c in ("1", "3")
                sc = self._note_scale(t)
                if sc == 1.0:
                    pix = spr[(big, is_don)]
                else:
                    # 叩かれた瞬間だけ大きくする。半径は整数へ丸めるので、
                    # 増える絵は数種類だけ(ピクスマップのキャッシュが効く)。
                    rr = max(2, int(round((rb if big else r) * sc)))
                    pix = self._note_pixmap(QColor(don if is_don else ka), rr)
                painter.drawPixmap(x - pix.width() // 2, cy - pix.height() // 2, pix)
        painter.setBrush(Qt.NoBrush)

    def _note_scale(self, t):
        """その音符を描く倍率。既定は等倍(作譜ペインが叩いた瞬間だけ膨らませる)。"""
        return 1.0

    def _fill_gogo(self, painter, y0: int, height: int, t0: float, t1: float):
        """GOGO区間を [y0, y0+height] に薄い赤で重ねる。波形域・譜面帯の両方に
        別々に重ねられるよう、対象の y 範囲を引数で受ける。"""
        ga = self._gogo_audio
        if not ga or height <= 0:
            return
        gogo_col = QColor(255, 120, 120, 46)
        for s, e in ga:
            if e < t0 or s > t1:
                continue
            xs = self._sec_to_x(s)
            xe = self._sec_to_x(e)
            painter.fillRect(xs, y0, max(1, xe - xs), height, gogo_col)

    #: 小節線どうしの間隔の下限(px)。これより近い線は引かない(_draw_measure_lines)。
    #: 3px あれば「線・すきま・線」が見分けられる。PeepoDrumKit の編集タイム
    #: ラインは 128px で間引いているが、あちらは番号つきの目盛りで、こちらは
    #: 音符を置く画面なので、構造が読める最小限だけにしてある。
    MEASURE_MIN_GAP = 3.0

    def _draw_measure_lines(self, painter, y0: int, height: int, t0: float, t1: float):
        """譜面帯 [y0, y0+height] に白い小節線を引く(音符を小節ごとに区切る)。
        小節位置はグリッド用クリック(_click_audio_times)の is_measure から。"""
        # 小節線の時刻だけを前計算した列を bisect で切り出す(以前は全クリックを
        # 毎フレーム線形走査していた。長い曲では数千件×120fps になる)。
        mt = self._measure_time_list
        if not mt:
            return
        lo = bisect.bisect_left(mt, t0)
        hi = bisect.bisect_right(mt, t1)
        painter.setPen(QPen(QColor("#ffffff"), 1))
        # **詰まったら間引く。** ギミック譜面には1小節が 0.0012 秒(1秒に833本)
        # という所があり(LAMIA (Laur Remix))、そのまま引くと線が潰れて白い塊に
        # なって、どこが小節の切れ目かも読めない。PeepoDrumKit も編集タイム
        # ラインで同じことをしている(最低 128px の間隔を保つよう間引く)。
        # こちらは音符を置く画面なので間隔はもっと詰めてよく、MEASURE_MIN_GAP
        # まで近づいたぶんだけ落とす。線を引く回数も減るので軽くもなる。
        #
        # 間引くと決めた線は **見ずに跳ばす**。1小節が1px しかない譜面
        # (幸福な死を: 1秒に781本)では、画面に入っているだけで数千本あり、
        # 「近すぎるから引かない」と1本ずつ判断するだけで数 ms 溶ける。
        # 次に引ける時刻は「いまの時刻 + 下限px ÷ 1秒あたりのpx」なので、
        # そこへ bisect で跳べる。落とす線を1本も見ないので、値段は
        # 「実際に引いた本数」だけで決まる(引く線の集合は跳ばす前と同じ)。
        self._sec_to_x(t0)                 # 1秒あたりの px を最新にする
        dt = (self.MEASURE_MIN_GAP / self._xs_val) if self._xs_val > 0 else 0.0
        last_x = None
        i = lo
        while i < hi:
            t = mt[i]
            x = self._sec_to_x(t)
            if last_x is None or (x - last_x) >= self.MEASURE_MIN_GAP:
                painter.drawLine(x, y0, x, y0 + height)
                last_x = x
                if dt > 0.0:
                    i = bisect.bisect_left(mt, t + dt, i + 1, hi)
                    continue
            i += 1

    # 命令ラベル用の使い回し。作譜モードは120fpsで描き直すので、ここで作る物を
    # 毎フレーム作り直すと命令の多い譜面では効いてくる(QFont は毎 paintEvent、
    # 文字幅は 1フレーム 700回超、QPen/QColor はラベル1個ごとに作っていた)。
    # 文字の種類は "HS1.50" のように数十個しかなく、色は3種類しかない。
    _cmd_time_list = None
    _click_time_list = None
    _label_font_cache = None
    _label_tw = None
    _label_pens = None
    _label_box_brush_v = None

    def _label_font(self):
        # 文字も倍率ぶん小さくする。下限 5pt(これ以下は読めない)。鍵に
        # 入れてあるので、倍率が変われば文字幅の表も自動で作り直される。
        pt = (7 if self._ui_scale >= 0.999
              else max(5, int(round(7 * self._ui_scale))))
        key = (self.font().family(), pt)
        got = self._label_font_cache
        if got is None or got[0] != key:
            f = QFont(key[0], pt, QFont.Bold)
            self._label_font_cache = (key, f)
            self._label_tw = {}          # フォントが変われば文字幅も変わる
        return self._label_font_cache[1]

    def _label_pen(self, col: str) -> QPen:
        pens = self._label_pens
        if pens is None:
            pens = self._label_pens = {}
        pen = pens.get(col)
        if pen is None:
            pen = QPen(QColor(col), 1)
            pens[col] = pen
        return pen

    @property
    def _label_box_brush(self) -> QBrush:
        b = self._label_box_brush_v
        if b is None:
            b = self._label_box_brush_v = QBrush(QColor(0, 0, 0, 170))
        return b

    def _draw_command_labels(self, painter, w: int, note_top: int, note_bottom: int,
                             cmd_h: int, t0: float, t1: float):
        """命令(BPM/SCROLL/拍子の変化)を譜面の下の帯にラベルで描く。ラベルは
        重なると段違いにずらし(最大3段)、その時刻へ向けて譜面帯を貫く細い縦線を
        引いて、どの音符位置の命令かが分かるようにする。"""
        ca = self._cmd_audio
        if not ca:
            return
        painter.setFont(self._label_font())
        fm = painter.fontMetrics()
        line_h = fm.height() + 1
        tw_cache = self._label_tw
        # 段(階段状の重なり回避)は「その命令の左側にある近い命令」だけで決まる。
        # 以前は可視分だけを毎フレーム並べ直して段を計算していたため、命令が左端で
        # 消えるたびに段が組み替わってチラついていた。ここでは可視範囲より少し前
        # (2秒)からの命令を通して段を計算し、可視分だけ描く。スクロールしても
        # 段が変わらず、位置もそのまま流れる。
        times = self._cmd_time_list or [c[0] for c in ca]
        lo = max(0, bisect.bisect_left(times, t0 - 2.0))
        hi = bisect.bisect_right(times, t1)
        last_end = [-1e9, -1e9, -1e9]     # 3段までの右端 x
        box_brush = self._label_box_brush
        for i in range(lo, hi):
            t, txt, col = ca[i][0], ca[i][1], ca[i][2]
            x = self._sec_to_x(t)
            tw = tw_cache.get(txt)
            if tw is None:
                tw = fm.horizontalAdvance(txt)
                tw_cache[txt] = tw
            level = 0
            while level < 3 and x < last_end[level] + 4:
                level += 1
            if level >= 3:
                # 3段とも埋まっている = このラベルは必ず他のラベルの下に隠れる。
                # 以前は level を 2 に丸めて描き続けていたため、#SCROLL が1万個
                # あるような譜面では見えないラベルを毎フレーム数千個描いていた
                # (1フレーム 112ms まで跳ねる。可視は高々 150個ほど)。
                # 隠れるものを描かないだけなので、見えている絵は変わらない。
                continue
            last_end[level] = x + 4 + tw
            if t < t0 or t > t1:
                continue   # 段の計算だけして描画はしない(左外の命令で段を安定化)
            ly = note_bottom + 2 + level * line_h
            pen = self._label_pen(col)
            painter.setPen(pen)
            painter.drawLine(x, note_top, x, ly)
            painter.setPen(Qt.NoPen)
            painter.setBrush(box_brush)
            painter.drawRect(x + 1, ly, tw + 4, fm.height())
            painter.setPen(pen)
            painter.drawText(x + 3, ly + fm.ascent(), txt)

    def _draw_demostart(self, painter, h: int, t0: float, t1: float):
        """試聴開始(DEMOSTART)の印。板を貫く縦線と「試聴」の札。

        チェックポイントの黄色とぶつからない色にする。印が見えるだけで
        「どこから鳴るのか」が本文を見ずに分かる(利用者の指定 2026-10-25)。
        """
        v = self._demostart
        if v is None or v < t0 or v > t1:
            return
        col = QColor("#49c7b0")
        x = self._sec_to_x(v)
        painter.setPen(QPen(col, 2, Qt.DashLine))
        painter.drawLine(x, 0, x, h)
        painter.setFont(self._label_font())
        fm = painter.fontMetrics()
        label = "DEMOSTART"
        tw = fm.horizontalAdvance(label)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 180))
        painter.drawRect(x + 1, 1, tw + 4, fm.height())
        painter.setPen(col)
        painter.drawText(x + 3, 1 + fm.ascent(), label)

    def _draw_checkpoints(self, painter, note_top: int, note_bottom: int,
                          cmd_h: int, t0: float, t1: float):
        """作譜モードの命令レーンにチェックポイントを黄色で表示する。譜面帯〜命令帯
        を貫く黄色の縦線 + 「CHECK POINT」ラベル。"""
        cp = self._checkpoint_audio
        if not cp:
            return
        yellow = QColor("#ffd166")
        painter.setFont(self._label_font())   # 命令ラベルと同じフォントを使い回す
        fm = painter.fontMetrics()
        label = "CHECK POINT"
        tw = fm.horizontalAdvance(label)
        ly = note_bottom + cmd_h - fm.height() - 1   # 命令帯の下段に置く
        for t in cp:
            if t < t0 or t > t1:
                continue
            x = self._sec_to_x(t)
            painter.setPen(QPen(yellow, 2))
            painter.drawLine(x, note_top, x, note_bottom + cmd_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 180))
            painter.drawRect(x + 1, ly, tw + 4, fm.height())
            painter.setPen(yellow)
            painter.drawText(x + 3, ly + fm.ascent(), label)

    def _draw_grid(self, painter, w: int, h: int, visible_start: float, visible_end: float):
        if self.duration <= 0:
            return
        measure_pen = self._pen("checkpoint", 2 if self.offset_mode else 1)
        beat_pen = self._pen("border", 2 if self.offset_mode else 1)
        if self._click_audio_times:
            # 命令ラベルと同じ理由で前計算した列を使う(_apply_offset_local)。
            times = self._click_time_list or [t for t, _ in self._click_audio_times]
            lo = bisect.bisect_left(times, visible_start)
            hi = bisect.bisect_right(times, visible_end)
            for t, is_measure in self._click_audio_times[max(0, lo - 1):hi + 1]:
                if t < 0:
                    continue
                x = self._sec_to_x(t)
                painter.setPen(measure_pen if is_measure else beat_pen)
                painter.drawLine(x, 0, x, h)
        elif self.bpm and self.bpm > 0:
            beat_interval = 60.0 / self.bpm
            n = int((visible_start + self.offset) / beat_interval) - 1
            while True:
                # OFFSET convention: chart_time = audio_time + OFFSET, so beat 0
                # (measure 0 / first beat) sits at audio_time = -OFFSET.
                t = -self.offset + n * beat_interval
                if t > visible_end:
                    break
                if t >= visible_start - beat_interval and t >= 0:
                    x = self._sec_to_x(t)
                    painter.setPen(measure_pen if (n % 4 == 0) else beat_pen)
                    painter.drawLine(x, 0, x, h)
                n += 1
