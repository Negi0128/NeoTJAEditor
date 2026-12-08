"""DAW モードのページ(簡易な音源編集。利用者の要望 2026-12-04)。

並びは利用者が見せてくれた DAW の画面に倣う:
  上   … 再生の操作・編集の道具・元に戻す・拡大縮小・保存
  定規 … 小節の番号と拍の目盛り(TJA の拍子と BPM に合わせる)
  中   … 左にトラックの見出し、振幅の目盛り、波形(L/R)
  下   … BPM・拍子・スナップ(位置と選択範囲の欄は要らない。利用者の指定)

波形は音声波形モードと同じ WaveformWidget(preview_dock.game_waveform)を
そのまま入れる。再生位置・グリッド・OFFSET の配線を二重に持たないため。
"""
import bisect

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QSlider,
                               QToolButton, QVBoxLayout, QWidget)

#: スナップの選び方(見せる字, 波形の吸い付き先)。
SNAP_CHOICES = (("1/4", "beat"), ("1小節", "bar"))

_CSS = """
QWidget#dawPage { background: #1b1e26; }
QToolButton, QPushButton { color: #e8ecf4; background: #232838;
    border: 1px solid #343b4f; border-radius: 4px; padding: 2px 8px; }
QToolButton:hover, QPushButton:hover { background: #2b3246; }
QToolButton:disabled, QPushButton:disabled { color: #5d6476; }
QToolButton:checked, QPushButton:checked { background: #b8873a; color: #1a1d26; border-color: #d8a85a; }
QLabel { color: #e8ecf4; }
QLabel[dim="true"] { color: #8d96aa; }
QLabel[field="true"] { background: #0e1016; border: 1px solid #343b4f;
    border-radius: 4px; padding: 2px 8px; }
QComboBox { color: #e8ecf4; background: #232838; border: 1px solid #343b4f;
    border-radius: 4px; padding: 1px 6px; }
QCheckBox { color: #8d96aa; }
"""


class _Ruler(QWidget):
    """波形の上の定規。小節の番号と拍の目盛りを、波形と同じ時間軸で引く。"""

    def __init__(self, wave, parent=None):
        super().__init__(parent)
        self._wave = wave
        self.setFixedHeight(22)

    def paintEvent(self, _e):
        wf = self._wave
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#20242f"))
        clicks = getattr(wf, "_click_audio_times", None) or []
        times = getattr(wf, "_click_time_list", None) or []
        if not clicks:
            p.end()
            return
        t0 = wf.view_start
        t1 = t0 + wf._visible_span()
        # 波形の左端がこちらの何 px 目に当たるか(見出しと目盛りの幅ぶん)。
        dx = wf.mapTo(self.parentWidget(), wf.rect().topLeft()).x() - self.x()
        i0 = max(0, bisect.bisect_left(times, t0) - 1)
        i1 = bisect.bisect_right(times, t1) + 1
        # 小節の番号は曲頭から数える(線の並びのうち小節線だけを数える)。
        bar_no = sum(1 for _t, m in clicks[:i0] if m)
        h = self.height()
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        last_label_x = -999
        for t, is_bar in clicks[i0:i1]:
            if is_bar:
                bar_no += 1
            if t < t0 or t > t1:
                continue
            x = dx + wf._sec_to_x(t)
            if is_bar:
                p.setPen(QPen(QColor("#6a7390"), 1))
                p.drawLine(x, 6, x, h)
                if x - last_label_x >= 24:
                    p.setPen(QColor("#e8ecf4"))
                    p.drawText(x + 4, 14, str(bar_no))
                    last_label_x = x
            else:
                p.setPen(QPen(QColor("#454c60"), 1))
                p.drawLine(x, h - 6, x, h)
        p.end()


class _AmpScale(QWidget):
    """振幅の目盛り(1.0 〜 -1.0)。波形が L/R なら2段ぶん。"""

    def __init__(self, wave, parent=None):
        super().__init__(parent)
        self._wave = wave
        self.setFixedWidth(30)

    def paintEvent(self, _e):
        wf = self._wave
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#1f2430"))
        mips = wf.mips
        lanes = 2 if (mips and mips.n_channels >= 2 and wf.stereo_view) else 1
        h = self.height()
        f = QFont(self.font())
        f.setPointSizeF(7)
        p.setFont(f)
        p.setPen(QColor("#8d96aa"))
        lane_h = h / lanes
        for li in range(lanes):
            top = li * lane_h
            for v in (1.0, 0.5, 0.0, -0.5, -1.0):
                y = top + lane_h / 2 - v * (lane_h / 2 - 6)
                p.drawText(0, int(y) - 6, self.width() - 4, 12,
                           Qt.AlignRight | Qt.AlignVCenter, "%.1f" % v)
        p.end()


class DawPage(QWidget):
    """DAW モードのページ一式。"""

    def __init__(self, wave, toggle_play, stop, seek_sec, edit_cb=None,
                 is_playing=None, parent=None):
        super().__init__(parent)
        self.setObjectName("dawPage")
        self._toggle_play = toggle_play
        self._is_playing = is_playing
        #: 範囲だけ再生しているときの止める時刻(波形の時刻)。
        self._play_until = None
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(_CSS)
        self.wave = wave
        self._seek_sec = seek_sec
        self._edit_cb = edit_cb
        self._editable = False
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 6, 10, 6)
        v.setSpacing(4)

        # ---- 上: 道具 ----
        bar = QHBoxLayout()
        bar.setSpacing(4)

        def tb(text, tip, cb=None, enabled=True):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumHeight(28)
            b.setEnabled(enabled)
            if cb is not None:
                b.clicked.connect(cb)
            bar.addWidget(b)
            return b

        self.btn_play = tb("▶", "再生 / 一時停止 (Space)。範囲を選んでいればそこだけ。L でくり返し",
                           self._on_play)
        self.btn_stop = tb("■", "停止", stop)
        self.btn_home = tb("|◀", "曲の頭へ", lambda: self._seek_sec(0.0))
        self.btn_end = tb("▶|", "曲の終わりへ", self._seek_end)
        bar.addSpacing(10)
        self.btn_move = tb("移動", "ドラッグで音源そのものを左右にずらす(譜面は動かさない)。Alt+ドラッグでも同じ",
                           self._on_move_mode, enabled=False)
        self.btn_move.setCheckable(True)
        bar.addSpacing(10)
        self.btn_cut = tb("削除", "選んだ範囲を消して、後ろを詰めてつなぐ (Delete)",
                          self._on_cut, enabled=False)
        self.btn_copy = tb("コピー", "選んだ範囲を控える (Ctrl+C)",
                           lambda: self._run_key("copy"), enabled=False)
        self.btn_paste = tb("貼り付け",
                            "控えた音を挟む。範囲を選んでいれば置き換え、無ければカーソルの位置 (Ctrl+V)",
                            lambda: self._run_key("paste"), enabled=False)
        bar.addSpacing(10)
        self.btn_undo = tb("元に戻す", "元に戻す",
                           lambda: self._edit("undo"), enabled=False)
        self.btn_redo = tb("やり直す", "やり直す",
                           lambda: self._edit("redo"), enabled=False)
        bar.addSpacing(10)
        tb("＋", "拡大", lambda: self._zoom(0.5))
        tb("－", "縮小", lambda: self._zoom(2.0))
        tb("全体", "曲全体を見る", self._zoom_all)
        bar.addStretch(1)
        self.btn_save = tb("保存", "元の音源へ上書き(ogg)",
                           lambda: self._edit("save"), enabled=False)
        v.addLayout(bar)

        # ---- 定規 + トラック ----
        grid = QGridLayout()
        grid.setSpacing(0)
        grid.setContentsMargins(0, 0, 0, 0)
        self.header = self._build_header()
        self.scale = _AmpScale(wave)
        self.ruler = _Ruler(wave)
        grid.addWidget(self.ruler, 0, 0, 1, 3)
        grid.addWidget(self.header, 1, 0)
        grid.addWidget(self.scale, 1, 1)
        grid.addWidget(wave, 1, 2)
        grid.setColumnStretch(2, 1)
        track = QFrame()
        track.setObjectName("dawTrack")
        track.setStyleSheet("QFrame#dawTrack { border: 1px solid #4a6fb0;"
                            " border-radius: 3px; background: #1f2430; }")
        track.setLayout(grid)
        v.addWidget(track, 1)

        # ---- 下: BPM・拍子・スナップ・位置・選択範囲 ----
        foot = QHBoxLayout()
        foot.setSpacing(8)

        def cap(text):
            lab = QLabel(text)
            lab.setProperty("dim", True)
            return lab

        def field(text="", w=None):
            lab = QLabel(text)
            lab.setProperty("field", True)
            if w:
                lab.setMinimumWidth(w)
            return lab

        def stack(caption, widget):
            box = QVBoxLayout()
            box.setSpacing(2)
            box.addWidget(cap(caption))
            box.addWidget(widget)
            foot.addLayout(box)

        self.lab_bpm = field("--", 56)
        self.lab_meter = field("--", 56)
        stack("BPM", self.lab_bpm)
        stack("拍子", self.lab_meter)
        snap = QWidget()
        sh = QHBoxLayout(snap)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(4)
        self.chk_snap = QCheckBox()
        self.chk_snap.setChecked(True)
        self.chk_snap.setFocusPolicy(Qt.NoFocus)
        self.cmb_snap = QComboBox()
        self.cmb_snap.setFocusPolicy(Qt.NoFocus)
        for text, _mode in SNAP_CHOICES:
            self.cmb_snap.addItem(text)
        self.chk_snap.toggled.connect(self._apply_snap)
        self.cmb_snap.currentIndexChanged.connect(self._apply_snap)
        sh.addWidget(self.chk_snap)
        sh.addWidget(self.cmb_snap)
        stack("スナップ", snap)
        foot.addStretch(1)
        # 波形の上に重なっていたボタンは下の並びへ(利用者の指定)。
        b_off, b_demo = wave.take_buttons_out()
        for b in (b_demo, b_off):
            b.setParent(None)
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumHeight(28)
            foot.addWidget(b, 0, Qt.AlignBottom)
        v.addLayout(foot)

        wave.set_chart_strips(False)
        # 波形は1本(L/R を混ぜたもの)だけ。利用者の指定。
        wave.set_stereo_view(False)
        wave.set_range_select(True)
        wave.rangeChanged.connect(lambda _r: self._sync_tools())
        wave.clipShifted.connect(lambda d: self._edit("shift", d))
        wave.seekRequested.connect(self._on_wave_seek)
        wave.installEventFilter(self)
        self._apply_snap()
        # 定規・目盛り・BPM と拍子は波形の動きに付いていく(見えている間だけ)。
        self._tick = QTimer(self)
        self._tick.setInterval(33)
        self._tick.timeout.connect(self._refresh)
        self._tick.start()

    # ------------------------------------------------------------------
    def _build_header(self):
        w = QWidget()
        w.setFixedWidth(140)
        w.setObjectName("dawHeader")
        w.setAttribute(Qt.WA_StyledBackground, True)
        w.setStyleSheet("QWidget#dawHeader { background: #1f2430; }"
                        "QWidget#dawHeader QLabel { background: transparent; }")
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)
        self.lab_name = QLabel("")
        f = self.lab_name.font()
        f.setBold(True)
        self.lab_name.setFont(f)
        v.addWidget(self.lab_name)
        self.sld_gain = QSlider(Qt.Horizontal)
        self.sld_gain.setStyleSheet(
            "QSlider { background: transparent; }"
            "QSlider::groove:horizontal { height: 4px; background: #343b4f;"
            " border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #4a6fb0; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 10px; margin: -5px 0;"
            " background: #e8ecf4; border-radius: 5px; }")
        # 0.1 dB 刻み。全体の音量を下げるだけ(-40 〜 0 dB)。
        self.sld_gain.setRange(-400, 0)
        self.sld_gain.setValue(0)
        self.sld_gain.setToolTip("全体の音量を下げる。保存するとき音に書き込む(ダブルクリックで 0 dB)")
        self.sld_gain.valueChanged.connect(self._on_track)
        self.sld_gain.installEventFilter(self)
        self.sld_gain.setFocusPolicy(Qt.NoFocus)
        v.addWidget(self.sld_gain)
        self.lab_gain = QLabel("0.0 dB")
        self.lab_gain.setProperty("dim", True)
        v.addWidget(self.lab_gain)
        v.addStretch(1)
        return w

    # ---- 編集 ------------------------------------------------------------
    def _edit(self, name, *args):
        if self._edit_cb is not None:
            self._edit_cb(name, *args)

    def _on_cut(self):
        self._on_range_tool("cut")

    # ---- キー操作(波形にフォーカスがあるとき) ----
    def _key_action(self, e):
        """押されたキーに当たる操作の名前。当たらなければ None。"""
        key = e.key()
        mods = e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier
                                | Qt.AltModifier | Qt.MetaModifier)
        ctrl = Qt.ControlModifier
        if mods == Qt.NoModifier:
            if key == Qt.Key_Space:
                return "play"
            if key == Qt.Key_L:
                return "loop"
            if key == Qt.Key_Left and not self.wave.offset_mode:
                return "prev"
            if key == Qt.Key_Right and not self.wave.offset_mode:
                return "next"
            if key in (Qt.Key_Delete, Qt.Key_Backspace):
                return "cut"
            if key == Qt.Key_Escape and self.wave.selection_range() is not None:
                return "clear"
            if key == Qt.Key_Home:
                return "home"
            if key == Qt.Key_End:
                return "end"
            return None
        if mods == ctrl:
            return {Qt.Key_Z: "undo", Qt.Key_Y: "redo", Qt.Key_S: "save",
                    Qt.Key_A: "all", Qt.Key_C: "copy", Qt.Key_X: "cutcopy",
                    Qt.Key_V: "paste"}.get(key)
        if mods == ctrl | Qt.ShiftModifier and key == Qt.Key_Z:
            return "redo"
        if mods == Qt.ShiftModifier and not self.wave.offset_mode:
            if key == Qt.Key_Left:
                return "sel_prev"
            if key == Qt.Key_Right:
                return "sel_next"
            if key == Qt.Key_Home:
                return "sel_home"
            if key == Qt.Key_End:
                return "sel_end"
        return None

    def eventFilter(self, obj, e):
        if obj is getattr(self, "sld_gain", None) and e.type() == QEvent.MouseButtonDblClick:
            self.sld_gain.setValue(0)
            return True
        if obj is self.wave and e.type() == QEvent.ContextMenu:
            menu = self.build_context_menu(e.pos().x())
            menu.exec(e.globalPos())
            menu.deleteLater()
            return True
        if obj is self.wave and e.type() in (QEvent.ShortcutOverride, QEvent.KeyPress):
            act = self._key_action(e)
            if act is not None:
                e.accept()
                if e.type() == QEvent.KeyPress:
                    self._run_key(act)
                return True
        return super().eventFilter(obj, e)

    def _run_key(self, act):
        if act == "play":
            self._on_play()
        elif act == "loop":
            self._on_play(loop=True)
        elif act in ("prev", "next"):
            self.step_cursor(1 if act == "next" else -1)
        elif act in ("sel_prev", "sel_next"):
            self.step_selection(1 if act == "sel_next" else -1)
        elif act in ("home", "end"):
            lo, hi = self._wave_bounds()
            dest = lo if act == "home" else hi
            self._seek_sec(max(0.0, dest - self.wave._wave_lead))
            self._on_wave_seek(dest)
        elif act in ("sel_home", "sel_end"):
            lo, hi = self._wave_bounds()
            self.wave.extend_selection_to(lo if act == "sel_home" else hi)
        elif act == "clear":
            self.wave.set_selection_range(None)
        elif act == "all":
            w = self.wave
            if w.mips is not None and w.mips.duration > 0:
                w.set_selection_range((w._wave_lead,
                                       w._wave_lead + w.mips.duration))
        elif act == "cut":
            if self.btn_cut.isEnabled():
                self._on_range_tool("cut")
        elif act in ("copy", "cutcopy"):
            if self.wave.selection_range() is not None:
                self._on_range_tool(act)
        elif act == "paste":
            if self._editable:
                rng = self.wave.selection_range()
                lead = self.wave._wave_lead
                if rng is None:
                    self._edit("paste", None, None)
                else:
                    self._edit("paste", max(0.0, rng[0] - lead),
                               max(0.0, rng[1] - lead))
        else:
            btn = {"undo": self.btn_undo, "redo": self.btn_redo,
                   "save": self.btn_save}[act]
            if btn.isEnabled():
                self._edit(act)

    #: 貼り付けられる音を控えているか(ドックが教える)。
    _can_paste = False

    def set_can_paste(self, on):
        self._can_paste = bool(on)
        self._sync_tools()

    def grid_step_target(self, t, direction):
        """t から direction(+1 / -1)へ1つ先のグリッドの時刻。

        グリッドは 1/4 拍ごと。1/4 で割り切れない小節(7/8 など)は、余りの
        ぶん次の小節線に止まる(波形のグリッドが小節の頭から数え直すので、
        そのままそうなる)。最初の小節線より前・最後の小節線より後は、その
        場所の BPM の 1/4 で端の線から数えて続ける。"""
        import math
        times = list(self.wave._click_time_list or [])
        eps = 1e-6
        if not times:
            times = [0.0]
        first, last = times[0], times[-1]
        bpm, _m = self._bpm_meter_at(t)
        step = 60.0 / bpm if bpm and bpm > 0 else 0.5
        if direction > 0:
            if t + eps < first:
                # 譜面より前: 最初の線から 1/4 ずつ手前に並ぶ点のうち、t の次。
                k = math.floor((first - (t + eps)) / step)
                return first - k * step
            i = bisect.bisect_right(times, t + eps)
            if i < len(times):
                return times[i]
            k = math.floor((t + eps - last) / step) + 1
            return last + k * step
        if t - eps > last:
            # 最後の線より後: 最後の線から 1/4 ずつ並ぶ点のうち、t の前。
            k = math.ceil((t - eps - last) / step) - 1
            return last + max(0, k) * step
        i = bisect.bisect_left(times, t - eps)
        if i > 0:
            return times[i - 1]
        k = math.floor((first - (t - eps)) / step) + 1
        return first - k * step

    def step_cursor(self, direction):
        """カーソル(赤い線)をグリッド1つぶん送る。"""
        w = self.wave
        dest = self.grid_step_target(w.position_sec, direction)
        lo, hi = w._wave_lead, w._wave_lead + (w.mips.duration if w.mips else 0.0)
        dest = max(lo, min(dest, hi))
        self._seek_sec(max(0.0, dest - w._wave_lead))
        self._on_wave_seek(dest)

    def _wave_bounds(self):
        """波形の頭と終わり(助走込みの秒)。"""
        w = self.wave
        lo = w._wave_lead
        return lo, lo + (w.mips.duration if w.mips else 0.0)

    def build_context_menu(self, x):
        """右クリックのメニュー。範囲の外で押したら、先にカーソルをそこへ送る
        (貼り付けがそこに入る)。"""
        from PySide6.QtWidgets import QMenu
        w = self.wave
        rng = w.selection_range()
        t = w._x_to_sec(x)
        if rng is None or not (rng[0] <= t <= rng[1]):
            if rng is not None:
                w.set_selection_range(None)
            lo, hi = self._wave_bounds()
            t = max(lo, min(t, hi))
            self._seek_sec(max(0.0, t - w._wave_lead))
            self._on_wave_seek(t)
        menu = QMenu(self)
        for label, act, btn in (("削除", "cut", self.btn_cut),
                                ("コピー", "copy", self.btn_copy),
                                ("貼り付け", "paste", self.btn_paste)):
            a = menu.addAction(label, lambda act=act: self._run_key(act))
            a.setEnabled(btn.isEnabled())
        return menu

    def step_selection(self, direction):
        """範囲の動く側の端をグリッド1つぶん送る(範囲が無ければカーソルから)。"""
        w = self.wave
        rng = w.selection_range()
        if rng is None:
            moving = w.position_sec
        else:
            a = w.selection_anchor()
            moving = rng[1] if abs(a - rng[0]) < 1e-9 else rng[0]
        dest = self.grid_step_target(moving, direction)
        lo, hi = w._wave_lead, w._wave_lead + (w.mips.duration if w.mips else 0.0)
        w.extend_selection_to(max(lo, min(dest, hi)))

    def _on_range_tool(self, name):
        """選んだ範囲に道具を使う(範囲は助走を引いた音源の秒で渡す)。"""
        rng = self.wave.selection_range()
        if rng is None:
            return
        lead = self.wave._wave_lead
        self._edit(name, max(0.0, rng[0] - lead), max(0.0, rng[1] - lead))

    def set_edit_state(self, editable, can_undo, can_redo, dirty=False):
        self._editable = bool(editable)
        self.btn_save.setEnabled(bool(editable and dirty))
        self.btn_undo.setEnabled(bool(editable and can_undo))
        self.btn_redo.setEnabled(bool(editable and can_redo))
        self._sync_tools()

    def _on_move_mode(self, on):
        if on:
            self.wave.set_selection_range(None)
        self.wave.set_range_select(not on)
        self.wave.set_shift_mode(on)
        self._sync_tools()

    def _sync_tools(self):
        self.btn_move.setEnabled(self._editable)
        self.wave.set_alt_shift(self._editable)
        self.btn_paste.setEnabled(self._editable and self._can_paste)
        if not self._editable and self.btn_move.isChecked():
            self.btn_move.setChecked(False)
            self._on_move_mode(False)
        on = self._editable and self.wave.selection_range() is not None
        for b in (self.btn_cut, self.btn_copy):
            b.setEnabled(on)

    def _on_track(self, *_a):
        db = self.sld_gain.value() / 10.0
        self.lab_gain.setText("%+.1f dB" % db if db else "0.0 dB")
        self._edit("track", db, False)

    def reset_track(self, keep_mute=False):
        """新しい音源を読んだ・保存で音量を焼いたとき、見出しを 0 dB へ。"""
        self.sld_gain.blockSignals(True)
        self.sld_gain.setValue(0)
        self.sld_gain.blockSignals(False)
        self.lab_gain.setText("0.0 dB")

    def set_track_name(self, name):
        self.lab_name.setText(name or "")

    # ------------------------------------------------------------------
    def _seek_end(self):
        wf = self.wave
        self._seek_sec(max(0.0, wf.duration - wf._wave_lead))

    def _zoom(self, factor):
        wf = self.wave
        span = wf._follow_window or wf._visible_span()
        wf.set_follow_window(wf.clamp_follow_window(span * factor))

    def _zoom_all(self):
        wf = self.wave
        wf.set_follow_window(wf.clamp_follow_window(wf.follow_window_max()))

    def _apply_snap(self, *_a):
        mode = None
        if self.chk_snap.isChecked():
            mode = SNAP_CHOICES[max(0, self.cmb_snap.currentIndex())][1]
        self.cmb_snap.setEnabled(self.chk_snap.isChecked())
        self.wave.set_snap_mode(mode)

    def _bpm_meter_at(self, t):
        """音声時刻 t での BPM と拍子(譜面の命令から)。"""
        chart_t = t + self.wave.offset
        # 譜面より前(音源の頭など)は最初の BPM を出す。
        raw = self.wave._bpm_changes_raw
        bpm = raw[0][1] if raw else None
        for ct, b in self.wave._bpm_changes_raw:
            if ct <= chart_t + 1e-6:
                bpm = b
        meter = None
        for mc in self.wave._measure_changes_raw:
            if mc[0] <= chart_t + 1e-6:
                meter = mc
        return bpm, meter

    #: 再生を始めた位置(波形の時刻)。Space で止めたらここへ戻る。
    #: Audacity・REAPER と同じく「聞く→直す→聞き直す」を1手で回すため
    #: (2026-12-08)。止まっているときは None。
    _play_from = None
    #: _play_from を立てた時刻。始めた直後はまだ鳴っていないことがあるので、
    #: しばらくは「止まった」と見なさない。
    _play_started_at = 0.0
    PLAY_START_GRACE_SEC = 0.5

    def _playing(self):
        return bool(self._is_playing()) if self._is_playing is not None else False

    #: L で鳴らしたとき、範囲の頭(波形の時刻)。終わりまで来たらここへ戻って続ける。
    _play_loop = None
    #: ループで頭へ戻した時刻。戻した直後は位置がまだ古いので、少し待つ。
    _loop_jump_at = 0.0

    def _on_play(self, loop=False):
        """▶ / Space。止まっていれば鳴らす(範囲を選んでいれば範囲だけ)。
        鳴っていれば止めて、始めた位置へ戻す。loop(L キー)なら範囲を
        くり返す。"""
        self._play_loop = None
        if self._playing():
            self._play_until = None
            back = self._play_from
            self._play_from = None
            self._toggle_play()
            if back is not None:
                self._seek_sec(max(0.0, back - self.wave._wave_lead))
            return
        rng = self.wave.selection_range()
        self._play_until = None
        if rng is not None and self._is_playing is not None:
            self._seek_sec(max(0.0, rng[0] - self.wave._wave_lead))
            self._play_until = rng[1]
            start = rng[0]
            if loop:
                self._play_loop = rng[0]
        else:
            start = self.wave.position_sec
        if self._is_playing is not None:
            import time
            self._play_from = start
            self._play_started_at = time.monotonic()
        self._toggle_play()

    def _on_wave_seek(self, sec):
        """再生中にクリックで動かしたら、そこを「始めた位置」にする。"""
        if self._play_from is not None and self._playing():
            self._play_from = sec

    def _check_play_until(self):
        if self._is_playing is None:
            return
        if self._play_from is not None and not self._playing():
            import time
            if time.monotonic() - self._play_started_at > self.PLAY_START_GRACE_SEC:
                # ■ や曲の終わりで止まった: 戻さない。
                self._play_from = None
                self._play_until = None
            return
        until = self._play_until
        if until is not None and self.wave.position_sec >= until:
            import time
            if self._play_loop is not None:
                # ループ: 範囲の頭へ戻って鳴らし続ける。
                if time.monotonic() - self._loop_jump_at > 0.15:
                    self._loop_jump_at = time.monotonic()
                    self._seek_sec(max(0.0, self._play_loop - self.wave._wave_lead))
                return
            # 範囲の終わりまで鳴らした: 止めて範囲の頭へ戻す。
            self._on_play()

    def _refresh(self):
        self._check_play_until()
        if not self.isVisible():
            return
        t = self.wave.position_sec
        bpm, meter = self._bpm_meter_at(t)
        self.lab_bpm.setText("--" if bpm is None else "%g" % bpm)
        if meter is None:
            self.lab_meter.setText("4/4")
        else:
            from neotja.measure_value import fmt_meter
            try:
                self.lab_meter.setText(fmt_meter(meter[1], meter[2]))
            except Exception:  # noqa: BLE001
                self.lab_meter.setText("%s/%s" % (meter[1], meter[2]))
        self.ruler.update()
        self.scale.update()

    # ---- 画面の中へ入れられたとき(preview_dock._update_pane_host) ----
    # 作譜ペインは中身を画面の面へ描いてもらうが、DAW はボタンや字が多い
    # ふつうの部品の集まりなので、自分で塗る。場所だけ画面に空けてもらう。
    def set_drawn_by(self, _cb):
        return None

    def paint_pane(self, _painter):
        return None
