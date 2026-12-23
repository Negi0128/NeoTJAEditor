import logging
import math
import os
import re
import threading
import time as _time
from neotja.measure_value import fmt_meter

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import (QKeySequence, QMouseEvent, QPainter,
                           QRegion, QShortcut)
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QDockWidget, QDoubleSpinBox, QFrame,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QSlider, QStackedWidget,
    QStyle, QStyleOptionSlider, QVBoxLayout, QWidget,
)

class _SeekSlider(QSlider):
    """押した所へ飛ぶシークバー。

    素の QSlider は、つまみの外を押しても**1ページぶん**しか進まない。
    つまみを掴まないと目的の場所へ行けないのが不便、という声
    (利用者の指定 2026-11-05「シークバー自体をクリックして移動できる
    ようにしてほしい」)。押した所の値へ移してから、そのまま掴んだ状態に
    するので、押して横へ滑らせれば擦り続けられる。

    値が動いたことは sliderMoved で知らせる — つまみを掴んだときと同じ
    合図なので、受け取る側(audio.seek)は何も変えなくていい。"""

    def _value_at(self, x):
        """横位置 x の値。つまみの幅ぶんを除いた溝の長さで割る。"""
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        st = self.style()
        groove = st.subControlRect(QStyle.CC_Slider, opt,
                                   QStyle.SC_SliderGroove, self)
        handle = st.subControlRect(QStyle.CC_Slider, opt,
                                   QStyle.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())
        pos = int(x) - groove.x() - handle.width() // 2
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), pos, span)

    def _jump_to(self, x):
        if self.maximum() <= self.minimum():
            return
        v = self._value_at(x)
        if v != self.value():
            self.setValue(v)
        self.sliderMoved.emit(v)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)       # 掴んだ扱い(位置の上書きを止める)
            self._jump_to(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton and self.isSliderDown():
            self._jump_to(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self._jump_to(event.position().x())
            self.setSliderDown(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)


#: Qt の「上限なし」。setFixedSize で入った上下限を外すのに使う。
_QWIDGETSIZE_MAX = 16777215

from neotja.audio_engine import AudioEngine, HitSoundEngine, MetronomeEngine, SongDecodeWorker
from neotja.worker_util import detach_worker
from neotja.bpm_tap import BpmTapper
from neotja.chart_preview_widget import (
    ChartPreviewWidget, SPEED_STEPS as _SPEED_STEPS, snap_speed,
    SIM_FPS_CHOICES, SIM_FPS_DEFAULT, normalize_sim_fps,
    snap_speed_index,
)
from neotja.tja_analyzer import balloon_pop_spans, balloon_speed_of
from neotja import theme

# 再生画面(ゲーム窓)は情報バー・波形も含めてアプリのテーマに
# 関わらず常にダーク基調で見せる。ここで固定のダークパレットを参照する。
_DARK = theme.THEMES["dark"]
from neotja.chart_edit_widget import ChartEditWaveform
from neotja.waveform_data import bar_grid_clicks
from neotja.waveform_widget import WaveformWidget

_log = logging.getLogger(__name__)


# ゲーム画面の上に浮かせるボタン(モード切替/コース/録画)の寸法。
# 画面の絵は 1280x720 の固定寸法なので、ボタンだけ拡大率やフォント設定で
# 大きくなると位置も大きさも合わなくなる。ここで固定して外の設定から切り離す。
LANE_BUTTON_H = 26
LANE_BUTTON_FONT_PX = 12

# 再生速度の段階。レーン側(chart_preview_widget)と同じ並びを使い回す。
# スライダーの値は「倍率そのもの」ではなく SPEED_STEPS の番号(0〜3)で、
# 整数レンジにすることで中途半端な位置に止まらない=段階スナップになる。
SPEED_STEPS = _SPEED_STEPS
SPEED_DEFAULT = 1.00


class _ClickOnlySlider(QSlider):
    """ホイールを受け取らないスライダー。

    作譜ではホイールが小節送りなので、つまみの上を通りかかっただけで
    再生速度が変わってしまっていた。速さは押して決めるものにする
    (利用者の指定 2026-10-04)。"""

    def wheelEvent(self, e):
        e.ignore()


class ChartInfoBar(QWidget):
    """Panel shown under the game-preview lane: transport buttons (mouse
    equivalents of the lane's Space/Q/PgUp/PgDn shortcuts), song title/
    subtitle, then stat cards - BPM/SCROLL/MEASURE (updated live off the
    playback position via set_realtime_info), roll/balloon totals plus a
    live cumulative tap count, and note count/don-ka ratio/total time.
    Cards mixing static (per-course, set once per edit) and live (per-frame)
    values keep the two halves of their text in separate labels rather than
    rebuilding one string from both, so per-frame updates don't need to know
    the static half."""

    BRANCH_LABELS = {"N": "普通", "E": "玄人", "M": "達人"}

    def __init__(self, parent=None, toggle_play_cb=None, return_anchor_cb=None,
                 seek_prev_cb=None, seek_next_cb=None, cycle_course_cb=None, cycle_branch_cb=None):
        super().__init__(parent)
        self.setFixedHeight(300)
        # (frame, header, value, color_key) per card, for refresh_theme().
        self._cards = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        # 情報モードの上部にあった再生系マウス操作ボタン(再生/一時停止・
        # アンカーへ・前後の小節)は削除した(要望)。すべてキーボード
        # (Space/Q/PgUp/PgDn)で操作できるので情報モードは情報表示に専念する。
        # コース/分岐だけは「今どのコースを見ているか」の表示も兼ねるので残す。
        button_row = QHBoxLayout()
        self.btn_course = QPushButton("コース: -")
        self.btn_branch = QPushButton("分岐: -")
        self.btn_branch.setVisible(False)  # only shown for courses that actually have #BRANCHSTART
        if cycle_course_cb:
            self.btn_course.clicked.connect(cycle_course_cb)
        if cycle_branch_cb:
            self.btn_branch.clicked.connect(cycle_branch_cb)
        for btn in (self.btn_course, self.btn_branch):
            # NoFocus keeps these mouse-only so keyboard focus - and
            # Space/Q/PgUp/PgDn - always stays on the lane.
            btn.setFocusPolicy(Qt.NoFocus)
            button_row.addWidget(btn)
        layout.addLayout(button_row)

        # 曲名・サブタイトルはゲーム画面(右上)に出すようになったので、ここには
        # 置かない。以前は「値だけ入れて隠しておく」ためにラベルだけ残していたが、
        # **どのレイアウトにも入れていない親なしのラベル**だったため、
        # set_static_info が setVisible(True) を呼んだ瞬間に Qt がそれを
        # トップレベルウィンドウとして開いてしまい、サブタイトルだけが乗った
        # 小さな別窓が現れていた。ラベルごと消すのが正しい直し方。
        #
        # Cards are tinted by category so the panel reads at a glance instead
        # of everything looking the same: BPM/SCROLL/MEASURE in green (ok
        # color - distinct from the don/ka red/blue used below so tempo info
        # doesn't read as "note-related"), roll/balloon stats in roll-yellow,
        # time in neutral white, and note-count/men/fuchi in neutral/don-red/
        # ka-blue respectively (don=men, ka=fuchi - the same red/blue used
        # for don/ka notes in the lane itself).
        self.card_bpm, self.lbl_bpm = self._make_card("BPM", "ok")
        self.card_scroll, self.lbl_scroll = self._make_card("SCROLL", "ok")
        self.card_measure, self.lbl_measure = self._make_card("MEASURE", "ok")
        layout.addLayout(self._row(self.card_bpm, self.card_scroll, self.card_measure))

        self.card_roll, self.lbl_roll = self._make_card("連打(風船個数)", "roll")
        self.card_roll_est, self.lbl_roll_est = self._make_card("推定連打数(風船打数)", "roll")
        self.card_time, self.lbl_time = self._make_card("総時間", "fg_bright")
        layout.addLayout(self._row(self.card_roll, self.card_roll_est, self.card_time))

        self.card_notes, self.lbl_notes = self._make_card("ノーツ数", "fg_bright")
        self.card_men, self.lbl_men = self._make_card("面", "don")
        self.card_fuchi, self.lbl_fuchi = self._make_card("縁", "ka")
        layout.addLayout(self._row(self.card_notes, self.card_men, self.card_fuchi))
        layout.addStretch()

    def _make_card(self, label_text: str, color_key: str = None):
        """`color_key` is a COLORS *key*, not a resolved value: the palette is
        mutated in place on theme change, so keeping the key is what lets
        refresh_theme() re-resolve it."""
        frame = QFrame()
        v = QVBoxLayout(frame)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(2)
        lbl_header = QLabel(label_text)
        lbl_header.setAlignment(Qt.AlignCenter)
        lbl_value = QLabel("-")
        lbl_value.setAlignment(Qt.AlignCenter)
        value_font = lbl_value.font()
        value_font.setBold(True)
        value_font.setPointSize(18)
        lbl_value.setFont(value_font)
        v.addWidget(lbl_header)
        v.addWidget(lbl_value)
        self._cards.append((frame, lbl_header, lbl_value, color_key))
        self._style_card(frame, lbl_header, lbl_value, color_key)
        return frame, lbl_value

    @staticmethod
    def _style_card(frame, lbl_header, lbl_value, color_key):
        # 情報バーは常にダーク基調(_DARK)で描く。テーマに追従しない。
        color = _DARK[color_key] if color_key else None
        border_color = color or _DARK["border"]
        value_color = color or _DARK["fg_bright"]
        frame.setStyleSheet(
            f"QFrame {{ background-color: {_DARK['surface']}; border: 1px solid {border_color};"
            f" border-radius: 6px; }}"
        )
        lbl_header.setStyleSheet(f"color: {_DARK['fg_dim']}; font-size: 10px; border: none;")
        lbl_value.setStyleSheet(f"border: none; color: {value_color};")

    def refresh_theme(self):
        """常にダーク基調に固定しているので、テーマ切替時も同じダーク色で
        引き直すだけ(実質不変)。呼び出し側との整合のため残している。"""
        for frame, lbl_header, lbl_value, color_key in self._cards:
            self._style_card(frame, lbl_header, lbl_value, color_key)

    @staticmethod
    def _row(*cards):
        row = QHBoxLayout()
        for card in cards:
            row.addWidget(card, 1)
        return row

    def set_static_info(self, title: str, subtitle: str, course_stats: dict):
        # title / subtitle はゲーム画面側が描くので、ここでは統計カードだけ更新する
        # (引数は呼び出し側の都合でそのまま受け取る)。
        if not course_stats:
            self.lbl_notes.setText("-")
            self.lbl_men.setText("-")
            self.lbl_fuchi.setText("-")
            self.lbl_time.setText("-")
            self.lbl_roll.setText("-")
            return
        don = course_stats.get("don_count", 0)
        ka = course_stats.get("ka_count", 0)
        total = don + ka
        if total > 0:
            self.lbl_men.setText(f"{don} ({don / total * 100:.0f}%)")
            self.lbl_fuchi.setText(f"{ka} ({ka / total * 100:.0f}%)")
        else:
            self.lbl_men.setText("-")
            self.lbl_fuchi.setText("-")
        self.lbl_notes.setText(str(course_stats.get("notes", 0)))
        self.lbl_time.setText(course_stats.get("time", "-"))

        rolls_info = course_stats.get("rolls_info") or []
        balloons_info = course_stats.get("balloons_info") or []
        roll_seconds = sum(r["duration"] for r in rolls_info)
        self.lbl_roll.setText(f"{roll_seconds:.2f}秒({len(balloons_info)}個)")

    def set_course_info(self, label: str, color: str, level):
        text = f"{label or '-'} ★{level}" if level is not None else (label or "-")
        self.btn_course.setText(f"コース: {text}")
        if color:
            self.btn_course.setStyleSheet(f"color: {color}; font-weight: bold;")

    def set_branch_info(self, level: str, has_branches: bool):
        self.btn_branch.setVisible(has_branches)
        if has_branches:
            self.btn_branch.setText(f"分岐: {self.BRANCH_LABELS.get(level, level)}")

    @staticmethod
    def _trunc(value: float, decimals: int) -> float:
        factor = 10 ** decimals
        return math.trunc(value * factor) / factor

    def set_realtime_info(self, bpm, scroll, num, den, cumulative_hits):
        # BPM: shown as specified, just truncated (not rounded) past 4
        # decimals, with no padding - "150" stays "150", not "150.0000".
        bpm_str = f"{self._trunc(bpm, 4):.4f}".rstrip("0").rstrip(".")
        self.lbl_bpm.setText(bpm_str or "0")
        # SCROLL: always exactly 3 decimals (truncated, not rounded) so it
        # reads as a fixed-width "1.000"-style value regardless of how much
        # precision the chart specifies.
        self.lbl_scroll.setText(f"{self._trunc(scroll, 3):.3f}")
        self.lbl_measure.setText(f"{num}/{den}")
        self.lbl_roll_est.setText(str(cumulative_hits))


class _ResizeWatcher(QObject):
    """target の大きさが変わったら cb() を呼ぶだけの見張り(target の子)。"""

    def __init__(self, target, cb):
        super().__init__(target)
        self._cb = cb
        target.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Resize:
            self._cb()
        return False


class ScaledHost(QWidget):
    """中身(ゲーム画面)を原寸で1枚に描いて、それを1回だけ縮小して貼る入れ物。

    **なぜこの方式か**: 以前 QGraphicsScene + QGraphicsProxyWidget に載せて
    拡大縮小を試したところ、倍率 1.0 でも再生の描画が 8〜11倍重くなった
    (描画呼び出しのたびに変換行列が乗るため)。ここでは「原寸で普通に1枚
    描く + 縮小ブリット1回」しか増えないので、倍率を下げても重くならない。

    倍率 1.0 のときはこの入れ物を素通りさせる(中身をそのまま子として見せ、
    オフスクリーンを挟まない)。つまり**等倍の経路は今までと1命令も変わらない**。

    縮小中は中身を隠して自前のタイマーで描き直す。隠すと中身の update() が
    効かなくなるので、代わりにここが 120fps 相当で中身の paint_screen() を
    呼ぶ(render() ではない — 中身が GPU 描画のとき render() は絵が壊れる)。
    マウスは座標を倍率で割って中身へ転送する(レーン上のボタンが押せるように)。"""

    FRAME_MS = 8          # 120fps 相当。レーン側の目標と揃える。

    def __init__(self, content, parent=None):
        super().__init__(parent)
        self._content = content
        content.setParent(self)
        content.move(0, 0)
        self._scale = 1.0
        self._buf = None
        # 転送の最中か。Qt の親送りで戻ってきたぶんを弾く(_forward 参照)。
        self._forwarding = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self.refit()

    def childEvent(self, event):
        """ゲーム画面が native な窓のときは、**上に重ねるものも native にする**。

        native な窓は兄弟のウィジェットより前に出る決まりなので、ふつうの
        ままではボタン・命令パネル・fps 表示が絵の下に隠れる(実測で隠れた)。
        重ねるものは置く側(preview_dock)があとから足すので、ここで受けて
        付ける。ゲーム画面が CPU 版・QOpenGLWidget 版のときは何もしない。
        """
        super().childEvent(event)
        if event.type() != QEvent.ChildAdded:
            return
        content = getattr(self, "_content", None)
        if not getattr(content, "native_screen_window", False):
            return
        child = event.child()
        if isinstance(child, QWidget) and child is not content:
            child.setAttribute(Qt.WA_NativeWindow, True)
            # 窓の前後は OS が持っている。ここで raise_() しても、GL の窓の
            # 実体(HWND)はまだ無いことがあるので、出来上がってから出し直す。
            QTimer.singleShot(0, self.raise_overlays)

    def raise_overlays(self):
        """重ねたものを GL の窓より前へ出し直す。

        native な窓どうしの前後は OS が決める。作った順のままだと、あとから
        実体のできた GL の窓が上に来て、ボタンも命令パネルも絵の下に沈む
        (OS に「その点にある窓」を聞いて確認済み)。出したとき・重ねるものを
        出し入れしたときに、ここで並べ直す。ゲーム画面が CPU 版・
        QOpenGLWidget 版のときは何もしない(ふつうの前後で足りている)。
        """
        content = getattr(self, "_content", None)
        if not getattr(content, "native_screen_window", False):
            return
        for child in self.children():
            if (isinstance(child, QWidget) and child is not content
                    and child.isVisible()):
                child.raise_()

    def content(self):
        return self._content

    def set_content(self, widget):
        """中身を差し替える(ふつうのゲーム画面 ↔ 同時再生の帯)。

        重ねているもの(ボタン・fps・命令パネル)はこの入れ物の子なので、
        中身だけ替えればそのまま残る。古い中身は捨てずに隠しておく —
        作り直すとスキンのピクスマップ一式を読み直すことになる。"""
        old = self._content
        if widget is old:
            return
        if old is not None:
            old.hide()
            old.setParent(None)
        self._content = widget
        widget.setParent(self)
        widget.move(0, 0)
        # **あとから付けた子がいちばん手前に来る。** 中身を入れ直すと、重ねて
        # あるボタン(モード切替・コース・録画・表示・fps・命令パネル)が中身の
        # 下に沈む(利用者の報告 2026-10-03: 波形モードでボタンが消えた)。
        # ここで必ず出し直す。
        for child in self.children():
            if isinstance(child, QWidget) and child is not widget:
                child.raise_()
        self._buf = None
        self.refit()        # 新しい中身で道も決め直す(refit の中)
        self.raise_overlays()

    def scale(self) -> float:
        return self._scale

    def set_scale(self, s: float):
        # 上限を 1.0 から 4.0 へ。全画面(鑑賞会用)では 1280x720 の絵を画面
        # いっぱいまで**拡大**する必要がある。描き方は縮小のときと同じで、
        # 倍率をかけた painter に描かせるだけなので、拡大でも中間画像は要らず
        # 絵も滑らかに出る(1280 -> 4K でも 3倍まで)。
        s = max(0.1, min(4.0, float(s)))
        if abs(s - self._scale) < 1e-6:
            return
        self._scale = s
        self.refit()        # 道を決め直してから大きさを取る(refit の中)

    def _self_scaling(self) -> bool:
        """倍率を中身に飲ませるか(GPU で塗る画面のときだけ)。

        **GPU の画面をこの入れ物が CPU で描き直すと、全画面で
        472fps -> 60fps まで落ちる**(実測 2026-10-17・1920x1080・倍率1.5。
        利用者の報告「フルスクリーンでもFPSを維持させて欲しい」)。GPU の
        面はそのまま使い、画面のウィジェット自身を倍率ぶん大きくして、
        画面側の painter を同じだけ拡げてもらう(game_screen の
        set_render_scale)。絵の組み立ては論理座標のままで変わらない。

        CPU の画面(同時再生の帯・録画用)は今までどおりここが描き直す。
        """
        c = self._content
        if not bool(getattr(c, "gpu_screen", False)):
            return False
        return callable(getattr(c, "set_render_scale", None))

    def _apply_mode(self):
        """いまの倍率で、絵をどの道で出すか決め直す。"""
        if self._self_scaling():
            self._content.set_render_scale(self._scale)
            self._timer.stop()
            self._content.show()
            return
        if callable(getattr(self._content, "set_render_scale", None)):
            self._content.set_render_scale(1.0)    # 描き直す道では倍率は painter 側
        if self._passthrough():
            self._timer.stop()
            self._content.show()
        else:
            self._content.hide()
            self._timer.start(self.FRAME_MS)

    def passthrough(self) -> bool:
        """中身が自分で描いているか(この入れ物が描き直していないか)。"""
        return self._passthrough()

    def _passthrough(self) -> bool:
        # 等倍のときだけ素通り。以前は「0.999 以上」= 拡大も素通り扱いで、
        # 全画面で倍率を上げても絵が大きくならなかった。
        # 中身が倍率を自分で飲んでいるときも素通り(中身がもう大きい)。
        return abs(self._scale - 1.0) < 0.001 or self._self_scaling()

    def refit(self):
        """中身の大きさが変わった/倍率が変わったときに自分の大きさを取り直す。

        **大きさを測る前に道を決め直す。** どちらの道かで中身の寸法の意味が
        変わる(飲ませていれば中身がもう倍率ぶん大きい)ので、途中でペインが
        外れた等で判断が変わったまま測ると、入れ物だけ大きさが食い違う。"""
        self._apply_mode()
        cw, ch = self._content.width(), self._content.height()
        # 中身が倍率を飲んでいるなら、その寸法はもう倍率ぶん大きい。
        s = 1.0 if self._self_scaling() else self._scale
        self.setFixedSize(max(1, int(round(cw * s))),
                          max(1, int(round(ch * s))))
        self._buf = None
        self.update()

    def paintEvent(self, event):
        if self._passthrough():
            return                      # 中身が子として自分で描く(従来どおり)
        # **原寸で描いてから縮小するのではなく、最初から縮小後の大きさで描く。**
        # 一度 1280x720 に描いてから縮小すると、その縮小1回だけで 75% のとき
        # 3.8ms かかっていた(中身の描画そのものより重い)。倍率をかけた painter を
        # 渡すと、Qt は円も文字もその大きさで直接ラスタライズするので、大きな
        # 中間画像も縮小工程も要らない。画面側は deviceTransform() を見て
        # 静的キャッシュを同じ倍率で焼き直すので、絵も素直に小さくなる。
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(self._scale, self._scale)
        paint = getattr(self._content, "paint_screen", None)
        if paint is not None:
            # 中身の描画を直に呼ぶ。render() を使わないのは2つ理由がある:
            #  ・中身が GPU 描画(GameScreenGLWidget)のとき、render() では
            #    絵が壊れる(自分のバッファにしか描けない)。ここを通れば
            #    描き先はこちらの painter なので CPU で正しく縮小できる。
            #  ・画面は1枚のウィジェットに畳んであり子が居ないので、
            #    render(DrawChildren) と結果は同じ。
            paint(p)
        else:
            self._content.render(p, QPoint(0, 0), QRegion(),
                                 QWidget.RenderFlag.DrawChildren)

    # --- マウスの転送(縮小中だけ) ---------------------------------------
    def _forward(self, event, kind) -> bool:
        """クリックを、倍率で割った座標にして中身へ渡す。渡したら True。

        **転送中はもう一度転送しない(_forwarding)。** Qt は受け取られなかった
        マウスイベントを親へ回す決まりで、中身(ゲーム画面)はマウスを扱わない
        から必ず受け取らない。すると親であるこの入れ物へ戻ってきて、ここが
        また中身へ渡す — 転送と親送りの無限ループになる。スタックを使い切って
        **プロセスごと落ちる**(0xc0000005 / shiboken)。

        これが「たまに落ちる」の正体だった。通るのは縮小表示のときだけ
        (等倍は素通しでこの経路に入らない)なので、100% で使っている限り
        起きず、原因が分からないままになっていた。実測: 表示 75% で
        レーンの上を1回クリックすれば必ず落ちる。

        受け取ったことにする(accept)のも要る。そうしないと、この入れ物が
        受け取らなかったものとして更に上(再生ウィンドウ)へ回っていく。"""
        if self._passthrough() or self._forwarding:
            return False
        pos = event.position() / self._scale
        pt = pos.toPoint()
        target = self._content.childAt(pt)
        if target is None:
            # 子が居ない場所。以前はここで握り潰していた — 当時は中身
            # (ゲーム画面)がマウスを一切扱わず、渡しても上の輪に戻るだけ
            # だったため。いまはレーンを畳んだぶんゲーム画面自身が
            # mousePressEvent を持ち、必ず accept() するので渡してよい
            # (握り潰したままだと、縮小表示でレーンを押してもキー操作の
            # フォーカスが移らない)。無限ループは _forwarding が止める。
            target = self._content
            local = pt
        else:
            local = target.mapFrom(self._content, pt)
        self._forwarding = True
        try:
            QApplication.sendEvent(target, QMouseEvent(
                kind, QPointF(local), event.globalPosition(),
                event.button(), event.buttons(), event.modifiers()))
        finally:
            self._forwarding = False
        event.accept()
        return True

    def mousePressEvent(self, event):
        if not self._forward(event, QEvent.MouseButtonPress):
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._forward(event, QEvent.MouseButtonRelease):
            super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if not self._forward(event, QEvent.MouseMove):
            super().mouseMoveEvent(event)


class GamePreviewWindow(QWidget):
    """Standalone, non-modal window hosting the game-style chart preview.

    The preview's lane is a fixed pixel size (see ChartPreviewWidget) so it
    reads consistently regardless of tempo/song, which doesn't play well
    with being squeezed into a dock that shares width with the main editor -
    a dedicated window sidesteps that entirely. The window itself is a fixed
    size matching the lane (no resize handles), rather than free-floating
    dead space around a fixed-size lane looking unbalanced.

    前面でなくなっても再生は止めない(利用者の指定 2026-10-31)。エディタを
    触るたびに曲が止まると、流しながら直せないため。窓を閉じたときだけ
    止める(PreviewDock._on_game_preview_closed)。"""

    closed = Signal()

    def __init__(self, chart_preview, bottom_widget: QWidget, parent=None,
                 lane_widget: ChartPreviewWidget = None, embedded=False):
        """chart_preview には、レーン単体(ChartPreviewWidget)でも本家レイアウト
        (GameScreenWidget)でも渡せる。後者のときは lane_widget に中のレーンを
        渡すこと(打音表記のオン/オフで高さが変わる通知を受けるため)。"""
        # 最大化ボタンは出さない。この窓は中身(ゲーム画面＋下部パネル)に
        # 合わせて setFixedSize で大きさを固定しているので、最大化しても中身は
        # 広がらず、枠だけが変わってタイトルバーしか残らない潰れた窓になる。
        # 押せてしまうこと自体が罠なので、ボタンごと消す。
        # embedded=True は v15 の統合画面(メインウィンドウの右に埋める)。
        # 別窓ではなくふつうの子ウィジェットとして作る。全画面(F11)は
        # 埋め込みでは無し(2026-11-12)。Player(単独 exe)は今までどおり
        # 別窓で、F11 の全画面も残る。
        if embedded:
            super().__init__(parent)
        else:
            super().__init__(parent, Qt.Window | Qt.CustomizeWindowHint
                             | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                             | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)
            self.setWindowTitle("NeoTJAPlayer")
        self._embedded = bool(embedded)
        #: 埋め込みのとき、大きさを取り直したら知らせる先(置いた側が
        #: 入れ物の高さを合わせる)。
        self._embed_cb = None
        self._embed_host = None
        # アプリのテーマに関わらず窓全体をダーク基調に固定する。ウィジェット
        # 自身のスタイルシートは app 全体の QSS より優先されるので、ライト
        # テーマに切り替えても速度スライダー・ラベル・ボタン等はダークのまま。
        self.setStyleSheet(theme.build_qss(theme.THEMES["dark"]))
        # 位置合わせの道具。環境設定で入れていなければ作らない(下の
        # _build_tuner がすぐ戻り、キーも割り当てられない)。
        self._tune_label = None
        self._chart_preview = chart_preview
        self._lane = lane_widget if lane_widget is not None else chart_preview
        self._bottom_widget = bottom_widget
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # ゲーム画面だけを倍率つきの入れ物に入れる。下部パネル(速度スライダー・
        # 波形・情報)は本物の Qt ウィジェットなので、縮小すると文字がにじんで
        # 押しにくくなる。小さい画面で困るのは 720px の絵のほうなので、そこだけ
        # 縮める。
        self.scaled_host = ScaledHost(chart_preview, self)
        layout.addWidget(self.scaled_host)
        layout.addWidget(bottom_widget)
        if self._embedded:
            # 窓の高さは中身どおり(画面 + 下部パネル)。前は全モードを通常
            # 再生の高さにそろえる床があり、低いモードでは下を暗い地で埋めて
            # いたが、シークバーと右下の情報のあいだの空き地になるので
            # やめた(利用者の指定 2026-11-12)。余りは置いた側(右下の段)が
            # 使う。
            self.setAttribute(Qt.WA_StyledBackground, True)
        self._fullscreen = False
        self._fs_scale = 1.0
        self._fs_geometry = None
        self._refit()
        # 打音表記のオン/オフでレーン側の高さ(帯 26px の有無)が変わるので、
        # 窓の固定サイズも取り直す。
        self._lane.heightChanged.connect(self._on_preview_height_changed)
        # F11 で全画面に入る/戻る(利用者の指定 2026-10-05)。以前はボタン類の
        # 表示切り替えに割り当てていたが、F11 は全画面という思い込みのほうが
        # 強く、窓によって意味が変わるのも混乱のもとなので、Player と揃えて
        # 全画面にした(ボタンを隠す機能そのものは廃止。全画面に入れば
        # enter_fullscreen が勝手に隠すので、単独の機能は要らなくなった)。
        # Esc は全画面から戻る道(メニュー等から全画面にしたとき用)。
        # 窓かその子にフォーカスがあれば効く(レーンがフォーカスを持っている
        # ので keyPressEvent では拾えない)。
        # 統合画面(埋め込み)では全画面そのものを無くした(利用者の指定
        # 2026-11-12)。再生画面は右ペインに収まるのが前提で、F11 で窓へ
        # 出す道は要らない。キーも張らず、enter/toggle も何もしない。
        #: この窓が自分で張ったキー(F11/Esc・位置合わせ)。操作を締めるとき
        #: (set_controls_locked)にまとめて切る。
        self._own_shortcuts = []
        if not self._embedded:
            for seq, fn in ((QKeySequence(Qt.Key_F11), self.toggle_fullscreen),
                            (QKeySequence(Qt.Key_Escape), self.exit_fullscreen)):
                sc = QShortcut(seq, self)
                sc.setContext(Qt.WindowShortcut)
                sc.activated.connect(fn)
                self._own_shortcuts.append(sc)
        self._build_tuner()

    # --- 画面を見ながらの位置合わせ (Ctrl+Shift+…) ---------------------
    #
    # 目で見て決めたいものなので、画面を見ながら 1px ずつ動かせるようにして
    # ある。Shift を足さない矢印は小節移動と再生速度に使われているので、
    # Ctrl+Shift の組み合わせにした。
    #
    #   Ctrl+Shift+N / B    調整するものを次へ / 前へ
    #   Ctrl+Shift+M        矢印の効き方を「位置 → 大きさ」で切り替え
    #   Ctrl+Shift+矢印     1px 動かす(Alt を足すと 5px)
    #   Ctrl+Shift+0        全部を起動時の値へ戻す
    #   Ctrl+Shift+S        今の値をファイルに書き出す
    #
    # 決めた値は game_screen の定数の初期値に書き写せば固定できる。設定には
    # 保存しない — 調整は作る側の作業で、利用者が触るものではないため。
    #: 1回押したときに動く量(px)。Alt を足すと 5px。
    TUNE_STEP = 1
    TUNE_STEP_BIG = 5
    #: 数値を出しておく時間(ms)。
    TUNE_SHOW_MS = 6000
    #: 矢印の効き方。
    TUNE_MODES = (("move", "位置"), ("size", "大きさ"))

    def _build_tuner(self):
        # ふだんは切っておく。作る側が絵の位置を詰めるための道具で、遊ぶ人が
        # 誤って押すとネームプレートがずれたまま戻し方が分からなくなるため。環境設定の
        # 「ネームプレート」タブから入れる。ここで読むのはディスクの設定で、入れた直後は
        # まだ効かない(この窓は起動時に作られるため)。
        try:
            from . import settings as _settings
            if not _settings.load_settings().get("show_tuner", False):
                return
        except Exception:  # noqa: BLE001
            return
        self._tune_index = 0
        self._tune_mode = 0
        self._tune_label = QLabel("", self.scaled_host)
        self._tune_label.setStyleSheet(
            "color: #ffe9a8; background: rgba(0,0,0,180);"
            " border: 1px solid rgba(255,255,255,60); border-radius: 3px;"
            " padding: 4px 8px;")
        _f = self._tune_label.font()
        _f.setPixelSize(14)
        self._tune_label.setFont(_f)
        self._tune_label.hide()
        self._tune_timer = QTimer(self)
        self._tune_timer.setSingleShot(True)
        self._tune_timer.timeout.connect(self._tune_label.hide)
        base = Qt.ControlModifier | Qt.ShiftModifier
        moves = ((Qt.Key_Left, -1, 0), (Qt.Key_Right, 1, 0),
                 (Qt.Key_Up, 0, -1), (Qt.Key_Down, 0, 1))
        for key, sx, sy in moves:
            for mod, step in ((base, self.TUNE_STEP),
                              (base | Qt.AltModifier, self.TUNE_STEP_BIG)):
                self._tune_key(mod | key,
                               lambda x=sx, y=sy, s=step: self._tune_move(x * s,
                                                                          y * s))
        self._tune_key(base | Qt.Key_N, lambda: self._tune_pick(1))
        self._tune_key(base | Qt.Key_B, lambda: self._tune_pick(-1))
        self._tune_key(base | Qt.Key_M, self._tune_switch_mode)
        self._tune_key(base | Qt.Key_0, self._tune_reset)
        self._tune_key(base | Qt.Key_S, self._tune_save)

    def _tune_key(self, seq, fn):
        sc = QShortcut(QKeySequence(seq), self)
        sc.setContext(Qt.WindowShortcut)
        sc.activated.connect(fn)
        self._own_shortcuts.append(sc)

    def _tune_item(self):
        from . import game_screen as _gs
        items = _gs.tune_list()
        if not items:
            return None, None
        self._tune_index %= len(items)
        return _gs, items[self._tune_index]

    def _tune_move(self, dx, dy):
        gs, item = self._tune_item()
        if item is None:
            return
        tid, _label, kind = item
        if kind in ("size", "space", "line"):
            # 数値ひとつのものは「上で増やす・下で減らす」。左右は使わない。
            gs.tune_apply(tid, dsize=-dy)
        elif kind == "off" or self.TUNE_MODES[self._tune_mode][0] == "move":
            gs.tune_apply(tid, dx=dx, dy=dy)
        else:
            gs.tune_apply(tid, dw=dx, dh=dy)
        self._tune_show()

    def _tune_pick(self, step):
        gs, _ = self._tune_item()
        self._tune_index += step
        self._tune_show()

    def _tune_switch_mode(self):
        self._tune_mode = (self._tune_mode + 1) % len(self.TUNE_MODES)
        self._tune_show()

    def _tune_reset(self):
        from . import game_screen as _gs
        _gs.tune_reset()
        self._tune_show("起動時の値へ戻した")

    def _tune_save(self):
        from . import game_screen as _gs, settings as _settings
        try:
            path = _settings.settings_path().parent / "tune.txt"
            with open(path, "w", encoding="utf-8") as f:
                f.write(_gs.tune_dump() + "\n")
            self._tune_show("書き出した: %s" % path)
        except Exception as exc:  # noqa: BLE001
            self._tune_show("書き出せなかった: %s" % exc)

    def _tune_show(self, note=""):
        if getattr(self, "_tune_label", None) is None:
            return
        gs, item = self._tune_item()
        if item is None:
            return
        tid, label, kind = item
        mode = {"size": "上下で大小", "space": "上下で間隔",
                "line": "上下で太さ", "off": "位置だけ"}.get(
                    kind, self.TUNE_MODES[self._tune_mode][1])
        text = ("[%d/%d] %s   %s   矢印=%s\n"
                "N/B 選ぶ  M 位置↔大きさ  Alt で5px  0 戻す  S 書き出し"
                % (self._tune_index + 1, len(gs.tune_list()), label,
                   gs.tune_text(tid), mode))
        if note:
            text += "\n" + note
        self._tune_label.setText(text)
        self._tune_label.adjustSize()
        self._tune_label.move(8, 8)
        self._tune_label.show()
        self._tune_label.raise_()
        self._tune_timer.start(self.TUNE_SHOW_MS)
        # 止めているときは次のコマが来ないので、ここで描き直させる。
        # これが無いと、押しても数字だけ動いて絵が変わらない。
        try:
            self._chart_preview.update()
        except Exception:  # noqa: BLE001
            pass

    def refit(self):
        """中身の高さが変わったときに窓の固定サイズを取り直す。

        モード切替でゲーム画面が 360 <-> 720 に変わり、下部パネルの高さも
        変わるので、外(preview_dock)から呼べるようにしてある。"""
        self._refit()

    def showEvent(self, event):
        super().showEvent(event)
        # ゲーム画面が native な窓のときは、重ねたものを前へ出し直す
        # (ScaledHost.raise_overlays の説明を参照)。窓の実体ができてから
        # でないと効かないので、出たあとの手すきに回す。
        QTimer.singleShot(0, self.scaled_host.raise_overlays)

    def set_pane_cb(self, cb):
        """窓の大きさを取り直す前に呼ぶ先(下のペインを画面の中へ入れる/戻す)。

        倍率や全画面が変わるとペインの置き場も変わるので、寸法を決める前に
        決着をつけてもらう。"""
        self._pane_cb = cb

    def is_fullscreen(self) -> bool:
        return bool(self._fullscreen)

    def _refit(self):
        cb = getattr(self, "_pane_cb", None)
        if cb is not None:
            cb()
        if getattr(self, "_view_only", False):
            # Player の再生画面: 絵だけ(set_view_only)。窓の大きさは絵の大きさ
            # (下の段を出すときはそのぶん足す)。
            self.scaled_host.refit()
            w, h = self._view_content_size()
            self.setFixedSize(w, h)
            cb = getattr(self, "_embed_cb", None)
            if cb is not None:
                cb()
            return
        if self._fullscreen:
            # 全画面のあいだは窓の大きさを固定しない(固定すると画面いっぱいの
            # 表示が壊れる)。モード切替で中身の高さが変わったときは、倍率を
            # 取り直すだけでよい。隠し方はモードで変わるので、そちらも
            # ここで合わせ直す(モード切替は必ず refit を通る)。
            self._sync_fullscreen_hiding()
            self._fit_fullscreen()
            return
        # bottom_widget はモード別スタック + 速度行。ページごとに高さが違うと
        # モード切替のたびに窓がガタつくので、呼び出し側で最も高いページに合わせて
        # 固定済み。その固定高さ(=minimumHeight)を使って窓サイズも一定に保つ。
        top = self._chart_preview
        if hasattr(top, "is_compact"):
            # 本家レイアウト(GameScreenWidget)は自分で固定サイズを持っている。
            pass
        else:
            top.setFixedSize(int(ChartPreviewWidget.LANE_WIDTH), top.widget_height())
        # 窓の大きさは「倍率をかけたあとのゲーム画面」＋下部パネル。
        self.scaled_host.refit()
        h = self.scaled_host.height() + self._bottom_widget.minimumHeight()
        self.setFixedSize(max(self.scaled_host.width(), self._bottom_widget.minimumWidth()), h)
        cb = getattr(self, "_embed_cb", None)
        if cb is not None:
            cb()

    def set_view_only(self, on: bool, with_bottom: bool = False):
        """絵(ゲーム画面)だけを見せる。下部パネル(速度・波形・情報)と
        レーンの上のボタン類を隠す。NeoTJAPlayer が自分の画面の中へ再生画面を
        置くときに使う。Editor は使わない(呼ばなければ今までどおり)。

        with_bottom=True なら下部パネル(いまのモードのページ)は出す
        (Player の詳細モード: 画面の下に作譜ペイン)。レーンの上のボタン類は
        どちらでも隠す。この窓が自分で張ったキー(F11/Esc)は、置かれている
        あいだ切る — 窓ではなく子として置かれているので、全画面へは出せず、
        Esc を食うと置いた側のメニューが開かなくなるため。"""
        self._view_only = bool(on)
        self._view_bottom = bool(on and with_bottom)
        # Player の詳細モード(下に作譜ペイン)だけ曲名を少し大きく(利用者の
        # 指定 2026-11-19、2026-11-20 に詳細モードだけと確認)。通常プレイは 1 倍。
        fn = getattr(self.scaled_host.content(), "set_title_scale", None)
        if fn is not None:
            fn(self.VIEW_TITLE_SCALE if self._view_bottom else 1.0)
        if on:
            self.set_overlay_visible(False)
            self._bottom_widget.setVisible(self._view_bottom)
            self._apply_view_extra()
        else:
            self._bottom_widget.show()
            self.set_overlay_visible(True)
        self._sync_own_shortcuts()
        self._refit()

    #: 絵だけの表示(set_view_only)のときの曲名の倍率。
    VIEW_TITLE_SCALE = 1.1

    #: 絵だけの表示(set_view_only)でも出しておく小物(Player の fps 表示)。
    #: 既定は無し(Editor は使わない)。
    _view_extra = None

    def set_view_extra(self, widget):
        """絵だけの表示のあいだも出しておく、レーンの上の小物を1つ決める。
        None で外す(隠す)。"""
        old = self._view_extra
        self._view_extra = widget
        if old is not None and old is not widget and getattr(self, "_view_only", False):
            old.hide()
        if getattr(self, "_view_only", False):
            self._apply_view_extra()

    def _apply_view_extra(self):
        w = self._view_extra
        if w is None:
            return
        w.show()
        w.raise_()
        # GL の窓(native)の上へ出し直す(ScaledHost.raise_overlays 参照)。
        self.scaled_host.raise_overlays()

    def _sync_own_shortcuts(self):
        on = not (getattr(self, "_view_only", False)
                  or getattr(self, "_controls_locked", False))
        for sc in getattr(self, "_own_shortcuts", ()):
            sc.setEnabled(on)

    def set_controls_locked(self, locked: bool, key_cb=None):
        """再生の操作(再生・停止・シーク・速度・ホイール・レーンのクリック・
        この窓のキー)をすべて受け付けなくする。Player の通常プレイ用で、
        **既定は締めない**(Editor は呼ばない)。

        締めているあいだのキーは key_cb(event) へ渡す(Esc でメニューを
        出すなど)。止める・流すは置いた側が audio / レーンを直に呼んで行う。
        締めるのはレーン(キー・ホイール・Tab・P の離し・作譜からの速度キー)
        と、この窓が自分で張ったショートカット(F11/Esc・位置合わせ)。"""
        locked = bool(locked)
        self._controls_locked = locked
        self._lane.set_controls_locked(locked, key_cb)
        cp = self._chart_preview
        if cp is not self._lane and hasattr(cp, "chart_preview"):
            # 本家レイアウト(GameScreen)の中のレーンが別物のとき(同じはず)。
            inner = getattr(cp, "chart_preview", None)
            if inner is not None and inner is not self._lane:
                inner.set_controls_locked(locked, key_cb)
        self._sync_own_shortcuts()

    def controls_locked(self) -> bool:
        return bool(getattr(self, "_controls_locked", False))

    def _view_content_size(self):
        """絵だけの表示で、いまの倍率で中身が占める大きさ(下の段を含む)。"""
        w = self.scaled_host.width()
        h = self.scaled_host.height()
        if getattr(self, "_view_bottom", False):
            h += self._bottom_widget.minimumHeight()
            w = max(w, self._bottom_widget.minimumWidth())
        return max(1, w), max(1, h)

    def fit_view_only(self, avail_w: int, avail_h: int):
        """絵だけの表示(set_view_only)で、avail に収まる最大の倍率にする。
        当ててから測り直して詰める(_fit_fullscreen と同じ考え方)。"""
        if not getattr(self, "_view_only", False):
            return
        avail_w, avail_h = max(1, int(avail_w)), max(1, int(avail_h))
        for _ in range(6):
            cur = self.scaled_host.scale()
            cw, ch = self._view_content_size()
            r = min(avail_w / float(cw), avail_h / float(ch))
            if cw <= avail_w and ch <= avail_h and r <= 1.02:
                break
            want = max(0.25, min(4.0, cur * (r * 0.998 if r < 1.0 else r)))
            if abs(want - cur) < 1e-4:
                break
            self._apply_scale_all(want)
            self.scaled_host.refit()
        self._refit()

    def set_embed_resized_cb(self, cb):
        """埋め込みのとき、大きさを取り直したあとに呼ぶ先。"""
        self._embed_cb = cb

    # ------------------------------------------------------------------
    # 全画面(鑑賞会用)
    # ------------------------------------------------------------------
    # toggle_overlay(ボタン類を手で隠す/出す)は 2026-10-05 に廃止した。
    # F11 を全画面へ回したためで、ボタンを隠したい用途は全画面が兼ねる
    # (enter_fullscreen が set_overlay_visible(False) を呼ぶ)。
    #
    # ただし隠すのは**通常再生のときだけ**(利用者の指定 2026-10-05:
    # 「通常モード以外はフルスクリーンでボタン消さないで」「全部表示して
    #  全画面で作譜したい」)。軽量・同時再生・作譜は全画面でも操作しながら
    # 使うモードなので、ボタン類も下部パネルも出したままにする。
    # どのモードかは置いた側(PreviewDock)しか知らないので、判じ役を
    # set_fs_hide_cb で渡してもらう。
    def set_fs_hide_cb(self, cb):
        """全画面のとき隠すかどうかを答える先(True なら隠す)。

        渡されていなければ従来どおり隠す — この窓だけで動かす試験などで、
        いきなり「何も隠さない」に変わらないようにするため。"""
        self._fs_hide_cb = cb

    def _fs_should_hide(self) -> bool:
        cb = getattr(self, "_fs_hide_cb", None)
        if cb is None:
            return True
        try:
            return bool(cb())
        except Exception:  # noqa: BLE001
            return True

    def toggle_fullscreen(self):
        if self._embedded:
            return
        if self._fullscreen:
            self.exit_fullscreen()
        else:
            self.enter_fullscreen()

    def enter_fullscreen(self):
        """画面いっぱいにゲーム画面を出す。

        通常再生のときだけ、下部パネル(速度スライダー・波形・情報)とレーン上の
        ボタン類も隠す。鑑賞会で見せたいのは絵だけで、操作するものが写り込むと
        邪魔になる。隠しても困らないのは、モード切替(Tab)・再生(Space)・
        コース切替がすべてキーで足りるため。
        ほかのモード(軽量・同時再生・作譜)では何も隠さない — 全画面のまま
        作譜したいという指定(利用者 2026-10-05)で、ペインまで消えると
        使い道が無くなるため。"""
        if self._fullscreen or self._embedded:
            return
        self._fullscreen = True
        # ペインを画面の中から出す(置き場は下部パネルへ戻る。利用者の指定
        # 2026-10-17「fps出る方が良い」)。
        # 画面の中のペインは**論理座標に置いた子ウィジェット**なので、画面を
        # 拡大すると置き場所も当たり判定もずれる。入れっぱなしだと画面は
        # 「拡大は入れ物が CPU で描き直す」道に落ちるので、全画面の作譜だけ
        # 418fps -> 42fps になっていた(実測 2026-10-17)。出しておけば画面は
        # GPU のまま倍率を飲めて 181fps。
        # 縮小表示(75%)で前から通っている道と同じで、入れるかどうかの判断は
        # _update_pane_host が持っている(等倍で全画面でないときだけ入れる)。
        cb = getattr(self, "_pane_cb", None)
        if cb is not None:
            cb()
        if self._embedded:
            # 子ウィジェットのままでは全画面にならない。親から外して窓にし、
            # 戻すときに同じ所へ入れ直す(exit_fullscreen)。
            self._embed_host = self.parentWidget()
            self._embed_pos = self.pos()
            self.setParent(None, Qt.Window)
        self._fs_geometry = self.saveGeometry()
        self._fs_scale = self.scaled_host.scale()
        #: 今回の全画面で実際に隠したか。戻すときは**隠したものだけ**を
        #: 戻す(隠していないものを「戻す」と、そのモードでは出ないはずの
        #: ボタンまで出てしまう)。
        self._fs_hidden = self._fs_should_hide()
        if self._fs_hidden:
            self._bottom_widget.hide()
            self.set_overlay_visible(False)
        # setFixedSize で入っている上下限を外さないと全画面にならない。
        self.setMinimumSize(0, 0)
        self._cap_to_screen()
        #: showFullScreen() を通したか(_fit_fullscreen の入り直し用)。
        self._fs_shown = False
        self.showFullScreen()
        self._fs_shown = True
        # 画面の大きさが確定してから置き場所を決める(showFullScreen の直後は
        # まだ元の大きさのことがある)。
        QTimer.singleShot(0, self._fit_fullscreen)

    def exit_fullscreen(self):
        """全画面から戻す。

        **順番が肝。** 固定サイズ(setFixedSize)を入れ直す前に、必ず
        showNormal() で全画面の状態を抜ける。全画面のまま上下限を入れると、
        Windows では窓の枠(タイトルバー)が計り直されず、**右上の × ごと
        消えた枠無しの窓**で固まる(利用者の報告 2026-10-05「F11 を押して、
        また押して戻したらバグった」。実測では枠の厚みが 31px → -8px に
        なり、往復するたびに枠の有無が入れ替わっていた)。"""
        if not self._fullscreen:
            return
        self._fullscreen = False
        self._fs_shown = False
        # まず全画面の状態を抜ける。showNormal() だけでは状態ビットが
        # 残ることがあるので、念のため落としておく。
        self.showNormal()
        self.setWindowState(self.windowState() & ~Qt.WindowFullScreen)
        # 全画面のあいだの中央寄せ(_center_in_fullscreen)を外す。外さないと
        # 元の大きさに戻しても中身が真ん中へ寄ったままになる。
        self._center_in_fullscreen(False)
        # 入る前の表示倍率へ、中身ぜんぶを戻す。
        self._apply_scale_all(self._fs_scale)
        if getattr(self, "_fs_hidden", True):
            self._bottom_widget.show()
            self.set_overlay_visible(True)
        self._fs_hidden = False
        self._refit()
        if self._embedded:
            host = self._embed_host
            self._embed_host = None
            if host is not None:
                self.setParent(host, Qt.Widget)
                self.move(self._embed_pos)
                self.show()
                QTimer.singleShot(0, self.scaled_host.raise_overlays)
                cb = getattr(self, "_embed_cb", None)
                if cb is not None:
                    cb()
        elif self._fs_geometry is not None:
            self.restoreGeometry(self._fs_geometry)

    def _screen_size(self):
        """いま載っている画面の大きさ。分からなければ None。"""
        scr = self.screen()
        return scr.geometry() if scr is not None else None

    def _cap_to_screen(self):
        """全画面のあいだ、窓の上限を画面の大きさで止める。

        上限を外したままだと、並びの都合で窓が画面より大きくなることがある
        (モードを切り替えた瞬間、下部パネルの高さが先に決まって絵の入れ物が
         まだ縮んでいない、など)。画面に収まらなくなった窓は Windows が
        全画面から外し、枠(タイトルバー)ごと失う — 利用者の報告の
        「戻したらバグった」と同じ壊れ方(実測: 1920x1396、枠の厚み -8)。
        原寸で出すようにした 2026-10-05 以降は中身が画面を超えないので
        実際には働かないが、低い解像度の画面のための用心として残す。"""
        geo = self._screen_size()
        if geo is None:
            self.setMaximumSize(_QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX)
        else:
            self.setMaximumSize(max(1, geo.width()), max(1, geo.height()))

    def _sync_fullscreen_hiding(self):
        """全画面のあいだにモードが変わったら、隠し方もそのモードに合わせる。

        通常再生 ↔ ほかのモードを全画面のまま行き来できるので(Tab)、
        入ったときの判断に居座らせると「作譜へ移ったのにボタンが出ない」
        「通常再生へ戻ったのにボタンが残る」という食い違いになる。"""
        if not self._fullscreen or getattr(self, "_fs_sync_busy", False):
            return
        want = self._fs_should_hide()
        if want == getattr(self, "_fs_hidden", False):
            return
        self._fs_sync_busy = True       # set_overlay_visible が _refit を呼ぶ
        try:
            self._fs_hidden = want
            if want:
                self._bottom_widget.hide()
                self.set_overlay_visible(False)
            else:
                self._bottom_widget.show()
                self.set_overlay_visible(True)
        finally:
            self._fs_sync_busy = False

    def _center_in_fullscreen(self, on: bool):
        """全画面のあいだ、中身(ゲーム画面＋下部パネル)をひとかたまりで
        画面の中央へ置く。

        並びの上下へ伸び縮みする詰め物を足して挟む。項目ごとに中央寄せを
        かけると**項目どうしのあいだに余白が入って**、ゲーム画面と下部パネルが
        離れてしまう(縦の余りが項目ごとに配られるため)。両端で挟めば、
        2つはくっついたまま真ん中に来る。"""
        lay = self.layout()
        if on:
            if not getattr(self, "_fs_stretch", False):
                lay.insertStretch(0, 1)
                lay.addStretch(1)
                self._fs_stretch = True
            lay.setAlignment(self.scaled_host, Qt.AlignHCenter)
            lay.setAlignment(self._bottom_widget, Qt.AlignHCenter)
            # 下部パネルは「窓の幅いっぱいに広がる」作りなので、中央寄せに
            # すると自分の最小の幅(245px)まで縮んでしまう。通常の窓では
            # ゲーム画面と同じ幅なので、全画面でもそこへ留める。
            self._bottom_widget.setFixedWidth(self.scaled_host.width())
        else:
            if getattr(self, "_fs_stretch", False):
                lay.takeAt(lay.count() - 1)
                lay.takeAt(0)
                self._fs_stretch = False
            lay.setAlignment(self.scaled_host, Qt.AlignmentFlag(0))
            lay.setAlignment(self._bottom_widget, Qt.AlignmentFlag(0))
            # 幅の縛りを外して、また窓いっぱいに広がる作りへ戻す。
            self._bottom_widget.setMinimumWidth(0)
            self._bottom_widget.setMaximumWidth(_QWIDGETSIZE_MAX)

    def set_fs_zoom_cb(self, cb):
        """倍率を**中身ぜんぶ**へ当ててもらう先(PreviewDock.apply_preview_scale)。

        ゲーム画面だけを拡大すると、下部パネルやボタン類は並びの都合で
        伸びたり伸びなかったりして、通常の窓とは別の配置になる
        (利用者の指摘 2026-10-05「色々大きさも配置も違う」)。どれも
        同じ倍率で当てるために、置いた側へ任せる。"""
        self._fs_zoom_cb = cb

    def _apply_scale_all(self, s: float):
        cb = getattr(self, "_fs_zoom_cb", None)
        if cb is None:
            self.scaled_host.set_scale(s)        # 窓単体で動かす試験のとき
        else:
            cb(s)

    def _fs_content_size(self):
        """いまの倍率で、中身(ゲーム画面＋下部パネル)が占めている大きさ。"""
        w = self.scaled_host.width()
        h = self.scaled_host.height()
        if not getattr(self, "_fs_hidden", True):
            # **isVisible() では見ない** — 全画面へ移る途中は OS 側の窓を
            # 作り直しているあいだ一時的に False を返す。隠したかどうかは
            # 自分が決めたことなので _fs_hidden を見る。
            h += max(self._bottom_widget.minimumHeight(),
                     self._bottom_widget.sizeHint().height())
            w = max(w, self._bottom_widget.minimumWidth())
        return max(1, w), max(1, h)

    def _fit_fullscreen(self):
        """**中身ぜんぶを同じ倍率で**画面いっぱいまで広げ、中央へ置く。

        欲しいのは「通常の窓の見た目をそのまま k 倍した絵」
        (利用者の指定 2026-10-05「すべてのオブジェクトを拡大してほしい」)。
        k は画面に収まる最大 = min(画面幅/中身の幅, 画面高さ/中身の高さ)。
        余りは黒で、中央寄せ。

        倍率は**実測して詰める**。中身の高さは倍率を当てたあとでないと
        決まらない(文字の大きさや余白を掛け直すと、丸めのぶんだけ理屈どおりに
        ならない)ので、当てては測り直す。数回で止まる。"""
        if not self._fullscreen or getattr(self, "_fs_fitting", False):
            return
        # 画面をまたいで動かされていることもあるので、天井を張り直す。
        self._cap_to_screen()
        geo = self._screen_size()
        avail_w = max(1, geo.width() if geo is not None else self.width())
        avail_h = max(1, geo.height() if geo is not None else self.height())
        self._fs_fitting = True          # 倍率を当てると resizeEvent が回る
        try:
            for _ in range(6):
                cur = self.scaled_host.scale()
                cw, ch = self._fs_content_size()
                r = min(avail_w / float(cw), avail_h / float(ch))
                # **収まっていることが先。** 1px でもはみ出すと窓が画面より
                # 大きくなり、Windows が全画面を解いて枠(×)ごと失う。
                # 収まっているうえで、あと 2% 以内まで詰まっていれば十分。
                if cw <= avail_w and ch <= avail_h and r <= 1.02:
                    break
                # 縮める向きには気持ち多めに。掛け直したあとの丸めで
                # 1px はみ出すことがあるため。
                want = max(0.25, min(4.0, cur * (r * 0.998 if r < 1.0 else r)))
                if abs(want - cur) < 1e-4:
                    break                # これ以上は動かない(上限/下限)
                self._apply_scale_all(want)
                # **倍率が同じでも大きさは取り直す。** set_scale は値が
                # 変わらないとそこで戻る(refit も呼ばれない)ので、中身の
                # 高さだけが変わったとき(全画面のままモードを切り替えて
                # 720 -> 360 になったとき)に入れ物が古い大きさのまま残る。
                self.scaled_host.refit()
            else:
                self.scaled_host.refit()
        finally:
            self._fs_fitting = False
        self._center_in_fullscreen(True)
        # ここまでで中身は画面に収まっている。**途中で窓が画面より大きく
        # なっていたら、Windows はすでに全画面を解いている**(並びの最小の
        # 高さは上限より強いので、天井を張っても一瞬は広がる。モードを
        # 切り替えた瞬間、下部パネルの高さが先に決まって絵がまだ縮んで
        # いないときに起きる)。そのまま放っておくと枠(×)を失った大きすぎる
        # 窓が残るので、入り直す(利用者の報告 2026-10-05)。
        # _fs_shown は「showFullScreen を通したか」。通る前に入り直すと、
        # 固定サイズを外す前に全画面にしてしまう。
        if (getattr(self, "_fs_shown", False) and not self.isFullScreen()
                and not getattr(self, "_fs_reasserting", False)):
            self._fs_reasserting = True
            try:
                self.showFullScreen()
            finally:
                self._fs_reasserting = False

    def set_overlay_visible(self, visible: bool):
        """操作するものを隠す/出す。鑑賞会で絵だけ見せるためのもの。

        隠すのは2つ:
          * レーンの上に浮かせているボタン類(モード/コース/録画/倍率/FPS)
          * 下の再生速度スライダー

        ボタン類は ScaledHost の直接の子のうち、中身(ゲーム画面)以外が
        それにあたる。preview_dock 側がどのボタンを置いたかをここで知らずに
        済むよう、名指しではなく「中身以外の子」でまとめて扱う。

        速度スライダーだけは別の親(下部パネル)に居るので、置いた側から
        渡してもらう(set_speed_row)。窓の高さも取り直す — 隠したぶん
        詰めないと、下に灰色の帯が残る。

        **戻すときは「隠す前に出ていたものだけ」を出す。** 一律に出すと、
        そのモードでは出ないはずのものまで出てしまう(実測: 作譜モードの
        命令パネルが通常再生でも残り、軽量モードで録画ボタンが現れた。
        利用者の報告 2026-10-05「F11 を押して、また押して戻したらバグった」)。"""
        kids = [c for c in self.scaled_host.children()
                if isinstance(c, QWidget) and c is not self._chart_preview]
        if not visible:
            #: 隠す直前に出ていたもの。戻すときはこれだけを出す。
            self._overlay_was_visible = [c for c in kids if c.isVisible()]
        for child in kids:
            if visible:
                was = getattr(self, "_overlay_was_visible", None)
                child.setVisible(True if was is None else (child in was))
            else:
                child.setVisible(False)
        if visible:
            self._overlay_was_visible = None
        self.scaled_host.raise_overlays()
        cb = getattr(self, "_overlay_cb", None)
        if cb is not None:
            cb(visible)
        self._refit()

    def set_overlay_cb(self, cb):
        """ボタンの表示を切り替えたときに呼ぶ先。

        再生速度の行は別の親(下部パネル)に居るうえ、隠したら**そのぶん
        パネルの高さも詰めないと灰色の帯が残る**。どちらも置いた側
        (preview_dock)しか知らないので、そちらへ任せる。"""
        self._overlay_cb = cb

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 全画面へ移るとき、showFullScreen() の直後はまだ元の大きさのことが
        # ある。倍率をそこで決めると等倍のままになるので(実測)、大きさが
        # 確定したこのタイミングで決め直す。
        if self._fullscreen:
            self._fit_fullscreen()

    def _on_preview_height_changed(self, _h):
        self._refit()

    def wheelEvent(self, event):
        """ホイールで移動(レーンと同じ。ChartPreviewWidget.wheel_seek)。
        **この窓のどこにカーソルがあっても効く。**

        レーン(ChartPreviewWidget)も同じことを自前でやるが、あちらはレーンの
        矩形の中にカーソルがあるときだけ。ゲーム画面の余白・左のパネル・
        各モードの下画面ではレーンまでイベントが届かず、同じ「プレビュー
        画面」なのに場所によって効いたり効かなかったりしていた。

        ここは**拾われなかったホイールだけ**が上がってくる場所なので、
        速度スライダーのように自分でホイールを使う部品の動きは変わらない
        (あちらが受け取った時点でここへは来ない)。

        例外を外へ出さないのはレーン側と同じ理由 — ホイールは短時間に
        何十回も飛んでくるので、1回の失敗でプロセスごと落とさない。"""
        try:
            self._lane.wheel_seek(event)
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
        event.accept()

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        # ボタンを消しても Win+↑ やタイトルバーのダブルクリックからは最大化
        # できてしまうので、なってしまったら元に戻す。固定サイズの窓を最大化
        # すると中身が広がらないまま枠だけ変わって潰れて見えるため。
        if event.type() == QEvent.WindowStateChange and self.isMaximized():
            self.showNormal()
            return
        # 前面でなくなっても止めない(利用者の指定 2026-10-31)。
        # 以前はここで一時停止していたが、エディタ側を触るたびに曲が
        # 止まってしまい、流しながら直せなかった。窓を閉じたときは
        # _on_game_preview_closed で止める。


def hit_notes_from_preview(preview_data):
    """打音を鳴らす時刻の一覧 [(譜面時刻, 文字, BPM)] を譜面から作る。

    音符そのものに加えて、連打の刻みと風船/くす玉の刻みも入れる。風船は
    **割れる時刻まで**しか鳴らさない(表示と同じ切り詰めを通さないと、数字が
    0 なのに音だけ続く)。

    同時再生では難易度ごとにこれを作って合流させるので、1コースぶんの
    組み立てをここへ出してある。"""
    data = preview_data or {}
    out = [(t, c, bpm) for t, c, bpm, _sc, _se in data.get("notes", [])]
    out += _roll_tick_notes(data.get("rolls", []), bpm_index=3)
    # 割れる風船の最後の1打はドンではなく割れる音(balloon_tick_notes)。
    # 以前はここだけ _roll_tick_notes を直に使っていたため、本文を読み直した
    # 経路(refresh_from_content)では 必要打数ぶんのドン と割れる音が同じ
    # 時刻に重なって鳴り、set_preview_data の経路と音が違っていた
    # (利用者の報告 2026-11-13)。両方ともここを通すようにしてある。
    spd = balloon_speed_of(data)
    out += balloon_tick_notes(data.get("balloons", []), spd)
    out += balloon_tick_notes(data.get("kusudamas", []), spd)
    # 割れる音も打音と同じ予定表に載せる(ミキサーが同じ出口・同じ音量で
    # 鳴らす。利用者の指定 2026-12-04)。以前は画面側の QSoundEffect が
    # 再生位置を見て鳴らしていたため、1つの風船で2〜3回鳴らし直したり、
    # 打音と出口・音量が別になったりしていた。
    out += [(t, POP_CHAR, 0.0) for t in balloon_pop_schedule(data, spd)]
    return out


#: 打音の予定表で「風船の割れる音」を表す文字。
POP_CHAR = "P"


#: 同時再生の打音の倍率(1本のときの SE に対して)。利用者の指定
#: 2026-11-14「同時再生の時は打音が合計で150%になるくらいがちょうどいい」。
#: 1.5 だと5本で全体が +5dB ほどになったので、利用者の指定で 1.2 に下げた(同日)。
MULTI_HIT_GAIN = 1.2
#: 同時再生で「同じ時刻」とみなす幅(秒)。難易度が違っても同じ位置の音符は
#: 同じ時刻に計算されるので、ずれは丸め程度しかない。
MULTI_MERGE_SEC = 0.001


def hit_sound_kind(char):
    """打音の文字 → 鳴る音の種類。ミキサー(_HitSoundAdapter)と同じ分け方で、
    "1"/"3" は面(ドン)、POP_CHAR は風船の割れる音、ほかは縁(カッ)。
    大音符も同じ音を鳴らす。"""
    if char == POP_CHAR:
        return "pop"
    return "don" if char in "13" else "ka"


def merge_multi_hit_notes(lists, tol=MULTI_MERGE_SEC):
    """同時再生の打音を合流させる。**同じ時刻・同じ音は1つにまとめる。**

    以前は全部を足してから本数で割っていた。それだと難易度によって音符の
    ある所とない所で大きさが変わり、全体としては1本のときより 6〜12dB 小さく
    聞こえていた(利用者の報告 2026-11-14)。まとめてしまえば重ねて大きく
    なることがないので、割らずに済む。"""
    allnotes = []
    for notes in lists:
        allnotes += notes
    allnotes.sort(key=lambda n: n[0])
    last = {}
    out = []
    for note in allnotes:
        kind = hit_sound_kind(note[1])
        t = note[0]
        prev = last.get(kind)
        if prev is not None and t - prev[0] <= tol:
            # 同じ位置で大音符の難易度があれば大音符にする(両手の2打)。
            if note[1] in "34" and out[prev[1]][1] not in "34":
                kept = out[prev[1]]
                out[prev[1]] = (kept[0], note[1]) + tuple(kept[2:])
            continue
        last[kind] = (t, len(out))
        out.append(note)
    return out


def _roll_tick_notes(spans, bpm_index, speed=None):
    """Expands roll/balloon/kusudama spans - (start, end, ..., hits) tuples,
    as returned in build_preview_timeline()'s "rolls"/"balloons"/"kusudamas"
    - into evenly spaced virtual note events across the span, so
    HitSoundEngine's normal per-note schedule also produces the rapid
    drumroll sound during a roll/balloon/kusudama instead of staying silent
    between its head and tail. Always don ("men") hits, not alternating don/
    ka - a real taiko roll is struck face-only regardless of hand. This same
    expansion feeds both audio backends: preview_dock hands the resulting
    (time, char, bpm) ticks to hit_sounds.set_schedule(), which is either the
    mixer's _HitSoundAdapter (sample-accurate scheduling) or the legacy
    HitSoundEngine (16ms-tick polling) - both accept the identical tuple
    shape, so this expansion doesn't need to know which backend is active.
    `bpm_index` differs between span shapes (rolls carry char before bpm,
    balloons/kusudamas don't), so the caller passes which column holds it.

    `speed` を渡すと、打の間隔を 1/speed に固定して、区間に入るぶんだけ
    鳴らす。風船・くす玉のためのもの — 叩ききれない区間で
    (end-start)/打数 にすると、短い区間に必要打数を詰め込むことになり、
    連打よりずっと速い異様な音になっていた(実際にそうなっていた)。"""
    ticks = []
    for span in spans:
        start, end, hits = span[0], span[1], span[-1]
        bpm = span[bpm_index]
        if hits <= 0:
            continue
        if speed:
            interval = 1.0 / float(speed)
            n = min(int(hits), int(max(0.0, end - start) * float(speed) + 1e-6))
        else:
            interval = (end - start) / hits
            n = int(hits)
        for i in range(n):
            ticks.append((start + i * interval, "1", bpm))
    return ticks


def balloon_tick_notes(spans, speed, bpm_index=2):
    """風船・くす玉の打音。必要打数ぶん全部ドンを鳴らす。

    割れる区間の最後の1打は、ドンと割れる音を**同時に**鳴らす(利用者の
    指定 2026-12-04。以前 2026-10-08 はドンを外して割れる音だけにしていた)。
    割れる音の時刻は tja_analyzer.balloon_pop_time で、最後の1打と同じ。

    画面(preview_dock)と録画(recorder)の両方がここを通る — 片方だけ直すと
    「聞こえている音と録れた音が違う」になる。"""
    from neotja.tja_analyzer import balloon_pop_spans
    out = []
    for sp in balloon_pop_spans(spans or [], speed):
        out.extend(_roll_tick_notes([sp], bpm_index=bpm_index, speed=speed))
    return out


def balloon_pop_schedule(data, speed=None):
    """譜面データ → 風船の割れる音を鳴らす時刻(譜面時間・昇順)。"""
    from neotja.tja_analyzer import balloon_pop_spans, balloon_pop_time
    data = data or {}
    if speed is None:
        speed = balloon_speed_of(data)
    out = []
    for key in ("balloons", "kusudamas"):
        for sp in balloon_pop_spans(data.get(key) or [], speed):
            t = balloon_pop_time(sp, speed)
            if t is not None:
                out.append(t)
    return sorted(out)


#: parse_preview_headers が見る行(行頭がこの5つのどれか)。
_PREVIEW_HEADER_RE = re.compile(r"^(?:TITLE|SUBTITLE|WAVE|BPM|OFFSET):.*$",
                                re.MULTILINE)


def parse_preview_headers(content: str) -> dict:
    title = ""
    subtitle = ""
    wave = ""
    bpm = None
    offset = 0.0
    # 全行を Python で回すと、3万行の譜面で1回 13ms かかっていた(実測
    # 2026-11-14)。見る行だけを正規表現で拾う(後の行が勝つのは同じ)。
    for m in _PREVIEW_HEADER_RE.finditer(content):
        l = m.group(0)
        if l.startswith("TITLE:"):
            title = l[6:].strip()
        elif l.startswith("SUBTITLE:"):
            subtitle = l[9:].strip()
            # Convention: SUBTITLE always carries a leading "--" marker, with
            # the actual subtitle text (if any) right after it - not a
            # separator to strip only when the whole value is "--".
            if subtitle.startswith("--"):
                subtitle = subtitle[2:].strip()
        elif l.startswith("WAVE:"):
            wave = l[5:].strip()
        elif l.startswith("BPM:"):
            try:
                bpm = float(l[4:].strip())
            except ValueError:
                pass
        elif l.startswith("OFFSET:"):
            try:
                offset = float(l[7:].strip())
            except ValueError:
                pass
    return {"title": title, "subtitle": subtitle, "wave": wave, "bpm": bpm, "offset": offset}


def _fmt_time(ms: int) -> str:
    total = max(0, ms) // 1000
    m, s = divmod(total, 60)
    return f"{m}:{s:02}"


class PreviewDock(QDockWidget):
    #: 音源のデコードが終わった(引数はそのファイルのパス)。
    #:
    #: 「読み込めたら再生する」をやるのに要る。長さ(duration_seconds)を見て
    #: 判断していたときは、**前の曲の長さがそのまま残っている**ので、新しい
    #: 曲がまだ読めていないのに「読めた」と誤判定していた。DEMOSTART からの
    #: 試聴が頭出しに失敗していたのはこれが原因。
    songReady = Signal(str)

    """Dockable panel: play the song referenced by WAVE:, tap-measure BPM, and
    line up OFFSET against a waveform with a beat-grid overlay. Writes the
    OFFSET result back into the editor's OFFSET: header line automatically as
    it's adjusted (see _on_offset_value_changed)."""

    def __init__(self, apply_offset_cb, parent=None, seek_cursor_cb=None, volume_cb=None,
                 duration_ready_cb=None, expanded_changed_cb=None, refresh_preview_cb=None,
                 course_select_cb=None, game_preview_changed_cb=None, branch_select_cb=None,
                 audio_backend="mixer", sfx_volume_cb=None,
                 master_volume_cb=None, audio_output_device="",
                 waveform_stereo=True, waveform_stereo_cb=None,
                 se_text_enabled=True, record_cb=None, note_edit_cb=None,
                 chart_op_cb=None,
                 config_data=None, save_settings_cb=None,
                 checkpoint_lines_cb=None, undo_cb=None, redo_cb=None,
                 demostart_cb=None, header_edit_cb=None, embedded=False,
                 postroll_sec=None):
        super().__init__("音源プレビュー", parent)
        #: v15 統合画面か(再生窓をメインウィンドウの右に埋める)。
        self._embedded = bool(embedded)
        #: 曲の終わりの後ろに足す無音の秒数。エディタ 10 秒・Player 5 秒
        #: (利用者の指定 2026-11-13)。Player は player/core.py から渡す。
        self._postroll_sec = (self._POSTROLL_SEC if postroll_sec is None
                              else max(0.0, float(postroll_sec)))
        self.apply_offset_cb = apply_offset_cb
        #: DEMOSTART を本文へ書く口(MainWindow が持つ)。
        self.demostart_cb = demostart_cb
        #: ヘッダの窓を開く口(MainWindow が持つ)。譜面プレビューを見て
        #: いるあいだはテキストが隠れているので、ここから直せるようにする
        #: (利用者の指定 2026-10-31)。
        self.header_edit_cb = header_edit_cb
        # 作譜モードで音符が置かれたときの書き戻し(MainWindow が持つ)。
        self.note_edit_cb = note_edit_cb
        # 作譜モードの PeepoDrumKit 式の操作(置く/消す/連打など)。
        # 結果を返してもらう必要があるので、シグナルではなく直接呼ぶ。
        self.chart_op_cb = chart_op_cb
        self.config_data = config_data if config_data is not None else {}
        # config_data を書き換えたあとディスクへ落とすためのもの(MainWindow が持つ)。
        self.save_settings_cb = save_settings_cb
        # チェックポイントはエディタの「行」が正。プレビューで作ったものも
        # 行へ直してエディタへ返し、エディタ側の変更もここへ流れてくる。
        self.checkpoint_lines_cb = checkpoint_lines_cb
        # 元に戻す / やり直し(エディタの取り消し履歴)。作譜モードは再生
        # ウィンドウの中で操作するので、あちらでも Ctrl+Z が効くように
        # ショートカットを張る(_build_undo_keys)。
        self.undo_cb = undo_cb
        self.redo_cb = redo_cb
        self._checkpoint_lines = set()
        self._bar_lines = []          # 小節ごとの開始行(1始まり)
        self._bar_times_chart = []    # 同じ並びの開始時刻(譜面時間)
        self.waveform_stereo_cb = waveform_stereo_cb
        self._waveform_stereo = bool(waveform_stereo)
        # 打音表記の表示可否(settings.json の se_text_enabled)。
        self._se_text_enabled = bool(se_text_enabled)
        self.seek_cursor_cb = seek_cursor_cb
        self.volume_cb = volume_cb
        self.sfx_volume_cb = sfx_volume_cb
        self.master_volume_cb = master_volume_cb
        # 音量は「マスター × 個別の比率」。ここで両方を覚えておき、経路
        # (ミキサー/レガシー)ごとの掛け方の違いは _apply_*_volume に閉じ込める。
        self._master_volume = 1.0
        self._sfx_ratio = 0.9
        # ワイヤレス調整(出力遅延の補正、ms)。0 = 補正なし。
        self._output_offset_ms = 0.0
        self.expanded_changed_cb = expanded_changed_cb
        self.duration_ready_cb = duration_ready_cb
        self.refresh_preview_cb = refresh_preview_cb
        self.course_select_cb = course_select_cb
        self.branch_select_cb = branch_select_cb
        self.game_preview_changed_cb = game_preview_changed_cb
        # レーン上の録画ボタンから呼ぶ(動画書き出しダイアログを開く)。
        self.record_cb = record_cb

        # 再生バックエンドの選択(settings.json の audio_backend、既定 "mixer")。
        # "mixer": sounddevice の単一ソフトウェアミキサー(曲+打音+メトロノームを
        # サンプル単位で1つのクロックにミックス、レイテンシ補正不要)。ストリームが
        # 開けない/モジュールが無い場合はレガシー三点セット(QMediaPlayer +
        # QSoundEffect×2)へ透過的に退避する。"qt" は最初からレガシー強制。
        self._mixer_active = False
        self._backend_notice = ""
        if audio_backend != "qt":
            try:
                from neotja.mixer_engine import MixerAudioEngine
                self.audio = MixerAudioEngine(self, device_name=audio_output_device or "")
                self.metronome = self.audio.metronome
                self.hit_sounds = self.audio.hit_sounds
                self._mixer_active = True
                # 選んだデバイスで開けなかったときは、**理由ごと**出す。
                # 以前はここで「一覧に名前があるか」しか見ておらず、名前は
                # あるのに開けない場合(他のアプリが掴んでいる等)は何も出ずに
                # 別の口から鳴っていた。実際に「時々内蔵音声に切り替わる」と
                # いう形で表に出ている。いまはミキサー側が「どこで開けたか」を
                # 覚えているので、それを見る。
                notice = ""
                try:
                    notice = self.audio.output_fallback_notice()
                except Exception:  # noqa: BLE001
                    notice = ""
                # ここで「一覧に名前があるか」を見てはいけない。一覧は WASAPI の
                # フル名を並べるようになったので、以前の切り詰め名が保存されて
                # いると、実際には指定の機器から鳴っているのに「見つからない」と
                # 誤って警告してしまう(実測)。落ちたかどうかは、実際に開けた
                # 口を覚えている output_fallback_notice() だけで判断する。
                if not notice:
                    # うまくいった場合も、どこから鳴っているかは出しておく。
                    try:
                        notice = self.audio.describe_output()
                    except Exception:  # noqa: BLE001
                        notice = ""
                self._backend_notice = notice
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                self._backend_notice = "ミキサー音声を初期化できなかったため従来方式に切り替えました。"
                self.audio = None
        if not self._mixer_active:
            self.audio = AudioEngine(self)
            self.metronome = MetronomeEngine(self)
            # レガシー経路のみ: ChartPreviewWidget の 16ms tick から
            # hit_sounds.check_and_play() が呼ばれる(下の _build_ui 参照)。
            self.hit_sounds = HitSoundEngine(self)

        self.audio.positionChanged.connect(self._on_position_changed)
        self.audio.durationChanged.connect(self._on_duration_changed)
        self.audio.playingChanged.connect(self._on_playing_changed)
        self.audio.mediaStatusChanged.connect(self._on_media_status_changed)
        # ミキサー経路ではメトロノームは内部でサンプル単位に処理されるので、この
        # 接続はアダプタの no-op に届くだけ(無害)。レガシーでは従来通り駆動する。
        self.audio.positionChanged.connect(self.metronome.on_position_changed)
        # ミキサー経路のみ: 音声コールバックが死んだ / 打音WAVを読めなかった、を
        # 利用者に見える形で伝える(以前はどちらも無言だった)。
        if hasattr(self.audio, "audioError"):
            self.audio.audioError.connect(self._on_audio_error)
        if hasattr(self.audio, "sfxLoadFailed"):
            self.audio.sfxLoadFailed.connect(self._on_sfx_load_failed)
            # 出力が止まって自動で開き直したときに知らせる。
            _rec = getattr(self.audio, "outputRecovered", None)
            if _rec is not None:
                _rec.connect(self._on_output_recovered)

        self.tapper = BpmTapper()

        self._wave_dir = None
        self._current_wave_path = None
        #: 無音で再生しているときに出す一言。音源があるときは None。
        self._silent_note = None
        #: 譜面の時刻 0 が、音の何秒目に当たるか。どの譜面にも助走を
        #: 付ける(音源が始まる前・1小節目より前から流せるようにするため)。
        self._lead_sec = 0.0
        #: そのうち、ミキサーへ渡す PCM の頭へ足すぶん。無音 WAV に助走を
        #: 焼いてあるレガシー経路では 0(二重に足さないため)。
        self._pcm_lead_sec = 0.0
        #: 音源の後ろに足した無音(余韻)の秒数。曲の長さ・時刻の表示から
        #: 引く(_on_decoded で決める)。
        self._tail_sec = 0.0
        #: 譜面の終わり(音源の時刻)。音源より譜面が長いと、そのぶん余韻を
        #: 伸ばす。refresh_from_content で控える。
        self._chart_end_audio = 0.0
        #: 次の読み直しで「道筋が同じでも読む」合図。
        self._wave_reload = False
        # 選曲画面の試聴で読んだ音源(load_wave_only 参照)。
        # _current_wave_path とは別に持つ。
        self._audition_wave_path = None
        # いま読んでいる音源(is_decoding 参照)。
        self._decoding_path = None
        self._decode_worker = None
        self._waveform_mips = None
        self._editor_bpm = None
        self._editor_offset = 0.0
        self._editor_subtitle = ""
        self._editor_metronome_clicks = []
        self._editor_notes = []
        self._preview_notes = []  # 作譜モードの波形の帯に描く音符 [(time,char,bpm,scroll,se)]
        self._preview_spans = ([], [], [])  # (rolls, balloons, kusudamas) 同上
        # 作譜モードの波形に描く命令注釈 (bpm/scroll/measure変化, gogo区間)
        self._preview_commands = ([], [], [], [], [])
        # 作譜モードの波形グリッド用のクリック列 [(chart_time, is_measure)]。
        # メトロノーム用の build_metronome_clicks は小節途中の #BPMCHANGE を
        # 小節全体に一括適用するため build_preview_timeline の音符/小節時刻と
        # ズレる(SUPERNOVA 等で小節線が音符とずれる)。作譜波形は音符と同じ
        # 権威データ(bar_times)から小節線を作り、確実に音符と一致させる。
        self._game_grid_clicks = []
        self._duration_ms = 0
        # positionChanged fires ~60Hz. The playhead line / time label / seek
        # slider don't need that, and the game preview extrapolates its own
        # motion from a monotonic clock (needing only occasional drift
        # correction), so running this whole handler at 60Hz just steals GUI-
        # thread time and makes the preview's frame pacing uneven (visible
        # microstutter). Throttle the handler to ~30Hz.
        self._last_pos_ui_wall = 0.0

        self._build_ui()

    def _build_ui(self):
        content = QWidget()
        layout = QVBoxLayout(content)
        self._content_widget = content

        # 下部パネルの「作譜」モード。13.0.0 より前は実験的機能で、
        # settings.json の peepo_chart_edit(環境設定「実験的機能」タブ)で
        # 切り替えていた。オフのときは「作譜」ページをスタックへ足さない(≒3モードで
        # 循環)だけにして、ChartEditWaveform 自体は常に作る。ここで作らずに
        # self.chart_edit を None のままにすると、_waveforms()/_on_preview_frame/
        # _apply_checkpoint_lines など参照箇所が全部 None チェックを持たなければ
        # ならなくなり事故りやすいので、ページに載せないだけに留める方が安全。
        # 作譜は 13.0.0 から標準のモード(実験的機能の設定は廃止。利用者の
        # 指定 2026-10-03)。参照している所を一斉に直さずに済むよう、名前は
        # 残して常に True にしてある。
        self._peepo_enabled = True
        #: ペイン → それが元々入っていたページの入れ物。ゲーム画面の中へ
        #: 移したペインを戻すときに使う(_update_pane_host)。
        self._pane_layouts = {}
        # ネームプレートの中身は、ファイルではなくこの設定から読ませる。
        try:
            from . import game_screen as _gs
            _gs.set_config(self.config_data)
        except Exception:  # noqa: BLE001
            pass
        # 起動時のモード復元中は settings.json へ書き戻さない(_save_bottom_mode)。
        self._restoring_mode = False
        # 同じく、再生速度の復元中も書き戻さない(_save_speed)。
        self._restoring_speed = False

        self.title_label = QLabel("(WAVEファイルなし)")
        layout.addWidget(self.title_label)

        self.waveform = WaveformWidget(toggle_play_cb=self._toggle_play_pause)
        self._wire_waveform(self.waveform)
        layout.addWidget(self.waveform, 1)

        self.chart_preview = ChartPreviewWidget(
            course_select_cb=self.course_select_cb,
            # レーンは助走を含んだ音源の時刻で渡してくる(_seek_padded)。
            seek_seconds_cb=self._seek_padded,
            # Explicit play/pause (not just toggle) so the widget's own player
            # model can drive precise start-from-anchor / pause-in-place
            # transitions (机能1).
            play_cb=self._play,
            pause_cb=self.audio.pause,
            # ミキサー経路では打音はサンプル単位で前もってスケジュールされるので、
            # 16ms tick からの check_and_play は不要。widget には None を渡して
            # tick を完全に黙らせる(レガシー経路のみ従来通りエンジンを渡す)。
            hit_sound_engine=None if self._mixer_active else self.hit_sounds,
            branch_select_cb=self.branch_select_cb,
            # Tab で下部パネルのモード循環。再生速度のキー(Z/C・↑↓)は
            # 13.0.4 で外したあと、利用者の指定 2026-10-17 で戻した。
            # 速度の持ち主はスライダー1つなので、キーもそこへ流す。
            cycle_bottom_mode_cb=self.cycle_bottom_mode,
            set_speed_cb=self.set_playback_speed,
        )
        # Info-bar transport buttons mirror the lane's Space/Q shortcuts, so
        # route them through the widget's player model rather than the raw
        # audio engine.
        self.info_bar = ChartInfoBar(
            toggle_play_cb=self.chart_preview.toggle_play,
            return_anchor_cb=self.chart_preview.return_to_anchor,
            seek_prev_cb=self.chart_preview.seek_relative_measure,
            seek_next_cb=self.chart_preview.seek_relative_measure,
            cycle_course_cb=self.chart_preview.cycle_course,
            cycle_branch_cb=self.chart_preview.cycle_branch,
        )
        self.chart_preview.set_se_text_enabled(self._se_text_enabled)
        self.chart_preview.set_info_update_cb(self.info_bar.set_realtime_info)
        # 操作キー刷新: ドン/カの操作フィードバック音、f/j のリード再生。
        self.chart_preview.set_hit_feedback_cb(self._play_feedback_sound)
        # ミキサーがあれば風船の割れる音は打音の予定表から鳴らす。画面側の
        # QSoundEffect は旧経路(audio_backend=qt)のときだけ使う。
        self.chart_preview.set_pop_via_mixer(self._mixer_active)
        self.chart_preview.set_fadein_play_cb(self._play_fadein)
        self.chart_preview.set_reveal_cb(self._end_fadein)
        # チェックポイントを作譜モードの命令レーンにも表示する(CHECK POINT)。
        # game_waveform は後(_build_sakufu_page)で作られるので遅延参照する。
        self.chart_preview.set_checkpoints_changed_cb(self._on_preview_checkpoints)

        # 下部パネルを QStackedWidget に(フェーズ3):
        #   index 0 = 非表示モード(曲名・サブタイトルだけ表示) ← 既定
        #   index 1 = 音声波形モード(見るだけ)
        #   index 2 = 作譜モード(波形 + 再生速度スライダー) ※実験的機能が有効な時のみ
        #   最後  = 情報モード(既存 ChartInfoBar)
        # 先頭(index 0)が起動時の既定表示になるので、既定を「非表示」にし、
        # Tab/トグルは 非表示→(作譜→)情報→… と循環する。非表示でも「今どの曲を
        # 見ているか」は分かるように曲名・サブタイトルだけは残す。
        self._wave_page = self._build_wave_page()
        self._edit_page = self._build_edit_page()
        self._title_page = self._build_title_page()
        # 軽量モードのページ。中身は空で、実際に表示されることは無い
        # (set_bottom_mode が通常再生と同じくページごと隠す)。それでも
        # スタックへ1枚積むのは、「bottom_stack のインデックス == モード番号」
        # という前提を崩さないため — ここを崩すと cycle_bottom_mode の
        # % count() も _mode_names の並びも一斉にずれる。
        self._lite_page = QWidget()
        #: 同時再生のページ。軽量と同じく中身は空(画面だけのモード)。
        self._multi_page = QWidget()

        # --- モードの並び(13.0.0) -------------------------------------
        # 既定は「通常再生 / 軽量 / 同時再生 / 作譜」の4つ。音声波形と情報は
        # 既定から外し、環境設定の実験的機能で**以前の4つ**へ戻せるようにして
        # ある(利用者の指定 2026-10-03)。ページは両方とも作っておく —
        # self.game_waveform や self.chart_edit を見ている所が各所にあるので、
        # 「積まないだけ」にして参照はそのまま生かす。
        pages = {"通常再生": self._title_page, "軽量": self._lite_page,
                 "同時再生": self._multi_page, "音声波形": self._wave_page,
                 "作譜": self._edit_page, "情報": self.info_bar,
                 }
        if bool(self.config_data.get("preview_modes_legacy", False)):
            self._mode_names = ["通常再生", "軽量", "音声波形", "情報"]
        else:
            self._mode_names = ["通常再生", "軽量", "同時再生", "作譜", "DAW"]
            # DAW(簡易な音源編集。利用者の要望 2026-12-04)。波形は音声波形と
            # 同じもの(game_waveform)を DAW のページへ移して使う — 再生位置・
            # グリッド・OFFSET の配線を二重に持たないため。並ぶのはどちらか片方。
            pages["DAW"] = self._build_daw_page()
        self.bottom_stack = QStackedWidget()
        # 作譜を出したり隠したりしたら、上のレーンの選択の印も出し入れする。
        self.bottom_stack.currentChanged.connect(
            lambda _i: self._sync_lane_selection())
        for name in self._mode_names:
            self.bottom_stack.addWidget(pages[name])
        # 番号は並びから引く。無いモードは None(比べても一致しない)。
        def _mode_idx(name):
            return (self._mode_names.index(name)
                    if name in self._mode_names else None)
        self.MODE_TITLE = _mode_idx("通常再生")
        self.MODE_LITE = _mode_idx("軽量")
        self.MODE_MULTI = _mode_idx("同時再生")
        self.MODE_WAVE = (_mode_idx("DAW") if "DAW" in self._mode_names
                          else _mode_idx("音声波形"))
        self.MODE_EDIT = _mode_idx("作譜")
        self.MODE_INFO = _mode_idx("情報")

        # 下部パネル = モード別スタック + 速度行(モードに関係なく常時表示)。
        # ページ高さが異なるとモード切替のたびに窓がガタつくので、最も高い
        # ページに合わせてスタックの高さを固定する。積んでいないページの
        # 高さは候補から外す(使わないページに引きずられて無駄に高くなる)。
        heights = [16]
        for name in self._mode_names:
            pg = pages[name]
            heights.append(pg.minimumHeight() if pg is self.info_bar
                           else pg.sizeHint().height())
        bottom_h = max(heights)
        # 統合画面では、作譜のときの再生画面ぜんたいの高さを通常再生と同じに
        # そろえる(利用者の決定 2026-11-13、案A)。作譜は画面が上半分(360)に
        # 縮むかわりにペインが下に付くが、ペインの段が 720-360 に足りないと
        # そのぶん再生画面が低くなり、右下の段がモードを替えるたびに伸び縮み
        # していた。足りないぶんは作譜ペインの「音符」の行にだけ足す(音符の
        # 行は ChartEditWaveform._row_rects で余りを全部もらう行なので、
        # ペインを高くすればそのまま音符の行が高くなる)。数字は決め打ちせず、
        # 画面の高さの差と実際のページの高さから出す。倍率がかかっても、
        # 画面とページは同じ倍率で縮むので差は残らない。別窓(Player)は
        # 窓ごと伸び縮みしてよいので今までどおり。
        ce = getattr(self, "chart_edit", None)
        if self._embedded and ce is not None and self.MODE_EDIT is not None:
            from neotja.game_screen import SCREEN_H_COMPACT, SCREEN_H_FULL
            extra = (SCREEN_H_FULL - SCREEN_H_COMPACT) - bottom_h
            if extra > 0:
                ce.setFixedHeight(ce.minimumHeight() + extra)
                bottom_h += extra
                #: 作譜ペインに足した高さ(試験と報告用)。
                self._edit_extra_h = extra
        #: ページを出すときのスタックの高さ。ペインをゲーム画面の中へ移した
        #: ときは、そのぶん縮める(_apply_bottom_height)。
        self._bottom_h_stack = bottom_h
        self.bottom_stack.setFixedHeight(bottom_h)
        self._bottom_panel = QWidget()
        bp = QVBoxLayout(self._bottom_panel)
        bp.setContentsMargins(0, 0, 0, 0)
        bp.setSpacing(0)
        self._speed_row = self._build_speed_row()
        bp.addWidget(self.bottom_stack)
        bp.addWidget(self._speed_row)
        # 通常再生ではモード別ページを隠すので、そのぶん下部パネルも縮める。
        # 縮めないと画面の下に空白が残って、窓だけ無駄に高くなる。
        self._bottom_h_full = self._bottom_panel.sizeHint().height()
        self._bottom_h_speed_only = self._speed_row.sizeHint().height()
        self._bottom_panel.setFixedHeight(self._bottom_h_full)
        # 「このモードでページを出すか」。窓の表示状態とは別に持つ。
        self._bottom_page_shown = True

        # 本家レイアウト: レーンを 1280x360 の画面へ組み込む(背景・左パネル・
        # スコア・コンボ・太鼓・魂ゲージはこちらが描く)。レーン自体の描画は
        # ChartPreviewWidget のままで、寸法だけ本家に合わせて差し替わる。
        # GPU(OpenGL)で塗るかどうか。等倍表示のときだけ効く — 縮小表示は
        # 上の ScaledHost が自分の painter へ CPU で描き直す。録画は画面外に
        # 別の CPU 版を作るので、こちらの選択に関係なく無傷。
        from neotja.game_screen import make_game_screen
        self.game_screen = make_game_screen(
            self.chart_preview, compact=True,
            gpu=bool(self.config_data.get("gpu_render", True)),
            native=bool(self.config_data.get("gpu_screen_window", True)))
        # ゲーム画面が別の窓(GLScreenHost)なら、塗り直しの綱引きが無いので
        # 作譜ペインを間引かない(ChartEditWaveform.REDRAW_FPS_DEFAULT 参照)。
        # 作譜ページはここより前に組んでいるので、画面ができてから教える。
        if self.chart_edit is not None:
            self.chart_edit.set_screen_uncoupled(
                bool(getattr(self.game_screen, "native_screen_window", False)))
        self.game_preview_window = GamePreviewWindow(
            self.game_screen, self._bottom_panel,
            parent=None if self._embedded else self,
            lane_widget=self.chart_preview, embedded=self._embedded,
        )
        self.game_preview_window.set_pane_cb(self._update_pane_host)
        # 曲の終わりの演出の声。画面が頭を通ったときに呼ぶ。
        self.game_screen.set_end_sound_cb(self._play_end_sound)
        self.game_preview_window.set_overlay_cb(self._on_overlay_visible)
        if self._embedded:
            self.game_preview_window.refit()
        # 全画面でボタン類と下部パネルを隠すのは通常再生のときだけ
        # (利用者の指定 2026-10-05: 「通常モード以外はフルスクリーンで
        #  ボタン消さないで」「全部表示して　全画面で作譜したい」)。
        # モードを持っているのはこちらなので、判じ役を渡す。
        self.game_preview_window.set_fs_hide_cb(
            lambda: self.bottom_stack.currentIndex() == self.MODE_TITLE)
        # 全画面の拡大は**中身ぜんぶ**に同じ倍率で当てる(利用者の指定
        # 2026-10-05: ゲーム画面だけ伸びて下部パネルの行が並びの都合で
        # 伸びる、という食い違いをなくす)。
        self.game_preview_window.set_fs_zoom_cb(self.apply_preview_scale)
        self.game_preview_window.closed.connect(self._on_game_preview_closed)

        # レーン右上に並べる3つのボタン。右から「モード切替」「コース」「録画」。
        # どれもフォーカスは奪わない(Space/Tab/PgUp/PgDn の操作対象はレーンの
        # ままにする)。録画を出すモードは set_bottom_mode 側で決めている。
        # モードの並びと番号は、上のスタック組み立てで決めてある。
        # 画面の左上に「モード切替 / コース / 録画」の順で並べる。以前は
        # 右上だったが、右上は曲名が出る場所なので左へ移した。
        left = 8

        self.mode_button = self._lane_button(
            self._mode_display_name(self._mode_names[0]), 96,
            "下部パネルの表示切替(Tab)")
        self.mode_button.move(left, 6)
        left += 96 + 6
        self.mode_button.clicked.connect(self.cycle_bottom_mode)

        self.course_button = self._lane_button("コース: -", 150,
                                               "クリックでコース切替(シミュ・録画の両方に反映)")
        self.course_button.move(left, 6)
        left += 150 + 6
        self.course_button.clicked.connect(self._on_course_button)

        self.record_button = self._lane_button("● 録画", 84,
                                               "いま選んでいるコースを動画に書き出す")
        self.record_button.move(left, 6)
        left += 84 + 6
        self.record_button.clicked.connect(self._on_record_clicked)

        # 表示倍率。小さい画面で 1280x720 が入りきらないとき用。押すたびに
        # 100 -> 75 -> 50 -> 100 と回る。等倍のときは中身をそのまま
        # 見せる(ScaledHost 参照)ので、100% の描画は今までと変わらない。
        self.zoom_button = self._lane_button("表示: 100%", 96,
                                             "再生ウィンドウの表示倍率を切り替えます(100/75/50%)")
        self.zoom_button.move(left, 6)
        left += 96 + 6
        self.zoom_button.clicked.connect(self.cycle_zoom)

        # いま出ているコマ数。押せるものではないので QLabel。
        #
        # **録画した動画には入らない。** 書き出しは画面外に専用の
        # GameScreenWidget を作って描いており(recorder.py)、この表示は
        # 再生ウィンドウの入れ物(ScaledHost)の子なので、そちらには存在しない。
        #
        # 数えているのは ChartPreviewWidget.paintEvent が呼ばれた回数
        # (frames_painted)。タイマーの設定値ではなく**実際に描けた数**なので、
        # 重い譜面でコマが落ちていればそのぶん下がる。
        self.fps_label = QLabel("-- fps", self.game_preview_window.scaled_host)
        self.fps_label.setFixedSize(74, LANE_BUTTON_H)
        self.fps_label.setAlignment(Qt.AlignCenter)
        self.fps_label.setToolTip(
            "再生プレビューが実際に描けているコマ数(録画には出ません)")
        _f = self.fps_label.font()
        _f.setPixelSize(LANE_BUTTON_FONT_PX)
        self.fps_label.setFont(_f)
        self.fps_label.setStyleSheet(
            "color: #9fb4c8; background: rgba(0,0,0,140);"
            " border: 1px solid rgba(255,255,255,40); border-radius: 3px;")
        self.fps_label.move(left, 6)
        self.fps_label.raise_()
        left += 74 + 2

        # ギミック区間(ストロボ等)を「何fpsのシミュレータで見た絵」にするか。
        #
        # ストロボは1小節がシミュレータの1フレームぶんで、絵を作っているのは
        # 小節線そのもの。**見る側のfpsで見え方そのものが変わる**ので、
        # 作った絵がプレイヤーの画面でどう出るかは、その環境と同じ刻みで
        # 見ないと分からない(実測: LAMIA の53刻み/秒の区間は 60fps で逆走、
        # 120fps でガタつく)。ここで切り替えて見比べられるようにする。
        #   60fps / 120fps … その刻みで標本を取り、時刻はミリ秒の整数で読む
        #                    (TNDE と同じ見え方。chart_preview_widget._view_time)
        # 以前あった MAX(丸めない)と、設定だけで選べた「小節の頭で止める(0)」は
        # 無くした(利用者の指定 2026-11-15: Neo のシミュは TNDE と同じ見え方に
        # する)。設定に 0 などが残っていたら 120 として読む。
        self.sim_fps_combo = QComboBox(self.game_preview_window.scaled_host)
        for _fps in SIM_FPS_CHOICES:
            self.sim_fps_combo.addItem("%dfps" % _fps, _fps)
        self.sim_fps_combo.setToolTip(
            "TNDE を何fpsで回したときの見え方にするか。\n"
            "TNDE と同じく、時刻をミリ秒単位で読んで描きます"
            "（ストロボの見え方が TNDE と同じになります）。録画も同じ見え方です。")
        # 幅は詰める。右隣(x=598〜)は作譜モードの命令パネルの場所なので、
        # ここを広げるとその下に潜る。字が切れないよう、矢印と余白も細くする。
        self.sim_fps_combo.setFixedSize(62, LANE_BUTTON_H)
        self.sim_fps_combo.setStyleSheet(
            "QComboBox { color: #cfe0f0; background: rgba(0,0,0,140);"
            " border: 1px solid rgba(255,255,255,40); border-radius: 3px;"
            " padding: 0 2px 0 4px; }"
            "QComboBox::drop-down { width: 12px; border: none; }"
            "QComboBox QAbstractItemView { color: #e8e8e8; background: #20232b;"
            " selection-background-color: #2f6f86; }")
        self.sim_fps_combo.setFocusPolicy(Qt.NoFocus)
        _f = self.sim_fps_combo.font()
        _f.setPixelSize(LANE_BUTTON_FONT_PX)
        self.sim_fps_combo.setFont(_f)
        self.sim_fps_combo.move(left, 6)
        self.sim_fps_combo.raise_()
        #: レーンの上に重ねる小物。(ウィジェット, 原寸の幅, 右の隙間)。
        #: 表示倍率を下げたときは、これも一緒に縮める
        #: (_scale_lane_overlays。利用者の指定 2026-10-03: 窓の形は
        #:  そのままで、中身をまるごと小さくする)。
        self._lane_overlays = [
            (self.mode_button, 96, 6), (self.course_button, 150, 6),
            (self.record_button, 84, 6), (self.zoom_button, 96, 6),
            (self.fps_label, 74, 2), (self.sim_fps_combo, 62, 6)]
        if self._embedded:
            # 統合画面では表示倍率は右ペインの幅から自動で決まる
            # (MainWindow._fit_player_to_pane)。ボタンは出さない
            # (利用者の指定 2026-11-11「倍率と合作はとりあえず削除」)。
            self.zoom_button.hide()
            # 再現FPS は右下の設定欄へ移す(MainWindow が付け替える)ので、
            # レーンの上には並べない。実測FPS は緑の字だけ(枠なし)。
            # 並びは「モード切替 / コース切替 / 実測FPS」(利用者の指定
            # 2026-11-11)。録画は通常再生のときだけ出るので最後。
            # 幅は字に合わせる(コース名が長くても重ならないように)。
            self.sim_fps_combo.hide()
            # 下地は隣のボタン(モード切替・コース切替)と同じ色で塗り潰す。
            # 半透明の黒(150)だと通常モードの明るい絵が透けて読みにくく、
            # 「ボタンと同じくらい暗く」との指定(利用者 2026-11-12)。字は
            # 緑のまま太字に。枠は付けない。ボタンはダーク固定のテーマ色
            # (toolbar_btn)なので、それをそのまま使う。
            _f = self.fps_label.font()
            _f.setBold(True)
            self.fps_label.setFont(_f)
            self.fps_label.setStyleSheet(
                "color: #7ddc7d; background: %s; border: none;"
                " border-radius: 3px;" % theme.THEMES["dark"]["toolbar_btn"])
            mode_w = max(self._lane_text_w(self._mode_display_name(n))
                         for n in self._mode_names)
            self._lane_overlays = [
                (self.mode_button, mode_w, 6), (self.course_button, 150, 6),
                (self.fps_label, 74, 2), (self.record_button, 84, 6)]
        # 画面の上に置いていた合作の帯(編集モード表示・編集権を渡す・
        # 視点を同期)は作らない(利用者の指定 2026-11-12「合作を一回削除」)。
        # main_window 側は getattr(dock, "collab_bar", None) で見るので、
        # 属性ごと無くてよい。

        self._load_sim_fps_choice()
        self.sim_fps_combo.currentIndexChanged.connect(self._on_sim_fps_changed)

        # 0.5 秒ごとに数え直す。刻みを細かくすると数字が落ち着かず読めないし、
        # 粗くすると引っかかりに気づけない。
        _src, _n = self._fps_source()
        self._fps_prev = (_time.perf_counter(), _n, _src)
        self._fps_timer = QTimer(self)
        # 作譜モードの命令パネル。ゲーム画面の右の空きに重ねる(利用者の案
        # 2026-09-25)。作譜以外のモードでは隠す。
        self.command_panel = None
        if self._peepo_enabled:
            from neotja.command_panel import CommandPanel
            self.command_panel = CommandPanel(self.game_preview_window.scaled_host)
            self.command_panel.placeCommand.connect(self._on_panel_command)
            self.command_panel.editCommand.connect(self._on_panel_edit)
            # 選んだ命令が変わったら、パネルの「追加/変更」も切り替える。
            # 続けて来るぶんはまとめる(_queue_command_panel_sync)。
            self.chart_edit.selectionChanged.connect(
                self._queue_command_panel_sync)
            #: 「変更」を押したときに書き換える相手 {行の種類: 位置}。
            self._panel_targets = {}
            self.command_panel.placeMarker.connect(self._on_panel_marker)
            self.command_panel.selectBranch.connect(self._on_panel_branch)
            self.command_panel.createBranch.connect(self._on_panel_create_branch)
            self.command_panel.selectionCommand.connect(
                self._on_panel_selection_command)
            self.command_panel.selectionRegion.connect(
                self._on_panel_selection_region)
            # スクロールの「!」はハイスピ変換(利用者の指定 2026-10-31)。
            # 作譜ペインの右クリックと同じ道を通す。
            # 拍子の「!」は、選んだ音符ごとに小節線を付ける。
            self.command_panel.meterSplitRequested.connect(
                self._on_panel_meter_split)
            self.command_panel.hide()
            # 「戻す / 進む」。左上のボタンの並びの右、命令パネルの手前に置く
            # (利用者の指定 2026-12-20。前は命令パネルの中の細い行だった)。
            # キー(Ctrl+Z / Ctrl+Y)と同じ所へ。
            self.undo_button = self._lane_button(
                "← 戻す", self.UNDO_BUTTON_W, "元に戻す (Ctrl+Z)")
            self.redo_button = self._lane_button(
                "進む →", self.UNDO_BUTTON_W, "やり直す (Ctrl+Y / Ctrl+Shift+Z)")
            self.undo_button.clicked.connect(lambda: self._do_undo(False))
            self.redo_button.clicked.connect(lambda: self._do_undo(True))
            self.undo_button.hide()
            self.redo_button.hide()
        self._fps_timer.timeout.connect(self._update_fps_label)
        self._fps_timer.start(500)

        # 起動時は前回終了時のモードへ戻す(既定は通常再生)。ここで一度
        # 通しておかないと、画面が compact のまま(どんちゃんも下の背景も
        # 出ない)で始まってしまう。
        # 倍率はモード復元より先に当てる(モード復元が窓の大きさを取り直すので、
        # 先に倍率を決めておくと refit が1回で済む)。
        self.set_zoom(self.config_data.get("preview_zoom", 100), save=False)
        self._restore_bottom_mode()
        # 前回の再生速度(4 段階のいずれか)へ戻す。
        self._restore_speed()

        self.seek_slider = _SeekSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderMoved.connect(self._seek_ms)
        layout.addWidget(self.seek_slider)

        transport_row = QHBoxLayout()
        if not self._embedded:
            # 統合画面では ▶ / ■ をシークバーの左に置く(_build_speed_row)。
            self.btn_play = QPushButton("再生")
            self.btn_play.setObjectName("accentButton")
            self.btn_play.clicked.connect(self._toggle_play_pause)
            self.btn_stop = QPushButton("停止")
            self.btn_stop.clicked.connect(self._on_stop)
        self.btn_seek_cursor = QPushButton("カーソル位置から再生")
        self.btn_seek_cursor.clicked.connect(self._on_seek_cursor)
        self.btn_metronome = QPushButton("メトロノーム")
        self.btn_metronome.setCheckable(True)
        self.btn_metronome.toggled.connect(self._on_metronome_toggled)
        self.btn_hit_sounds = QPushButton("打音")
        self.btn_hit_sounds.setCheckable(True)
        self.btn_hit_sounds.setChecked(True)
        self.btn_hit_sounds.setToolTip("ゲーム風プレビューでノーツが判定ラインに重なった瞬間にドン/カツの音を鳴らします。")
        self.btn_hit_sounds.toggled.connect(self._on_hit_sounds_toggled)
        self._on_hit_sounds_toggled(True)
        # クリアボイス(曲の終わりの演出の声)を鳴らすか。統合画面では打音の
        # 上の段に置く(main_window)。次に開いたときも同じ状態。
        self.btn_clear_voice = QPushButton("クリアボイス")
        self.btn_clear_voice.setCheckable(True)
        self.btn_clear_voice.setChecked(bool(self.config_data.get("clear_voice_enabled", True)))
        self.btn_clear_voice.toggled.connect(self._on_clear_voice_toggled)
        self._style_toggle(self.btn_clear_voice)
        self.time_label = QLabel("0:00 / 0:00")
        if not self._embedded:
            transport_row.addWidget(self.btn_play)
            transport_row.addWidget(self.btn_stop)
        transport_row.addWidget(self.btn_seek_cursor)
        transport_row.addWidget(self.btn_metronome)
        transport_row.addWidget(self.btn_hit_sounds)
        transport_row.addWidget(self.time_label)
        transport_row.addStretch()
        layout.addLayout(transport_row)

        volume_row = QHBoxLayout()
        # マスターボリューム: 曲・打音・メトロノームすべてに掛かる大元の音量。
        # 右隣の2つは「マスターに対する比率」なので、ラベルにもそう書いてある。
        volume_row.addWidget(QLabel("マスター:"))
        self.master_volume_slider = QSlider(Qt.Horizontal)
        self.master_volume_slider.setRange(0, 100)
        self.master_volume_slider.setFixedWidth(120)
        self.master_volume_slider.setToolTip(
            "曲・打音・メトロノームすべてに掛かる音量。実際に出る音量 = マスター × 各比率。")
        self.master_volume_slider.valueChanged.connect(self._on_master_volume_changed)
        volume_row.addWidget(self.master_volume_slider)
        self.lbl_master_volume = QLabel("")
        volume_row.addWidget(self.lbl_master_volume)

        volume_row.addSpacing(16)
        volume_row.addWidget(QLabel("曲(比率):"))
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(120)
        self.volume_slider.setToolTip("マスターに対する曲の音量の比率。")
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        volume_row.addWidget(self.volume_slider)
        self.lbl_volume = QLabel("")
        volume_row.addWidget(self.lbl_volume)
        # 効果音(打音/メトロノーム共通)の音量比率。
        volume_row.addSpacing(16)
        volume_row.addWidget(QLabel("SE(比率):"))
        self.sfx_volume_slider = QSlider(Qt.Horizontal)
        self.sfx_volume_slider.setRange(0, 100)
        self.sfx_volume_slider.setFixedWidth(120)
        self.sfx_volume_slider.setToolTip("マスターに対する打音・メトロノームの音量の比率。")
        self.sfx_volume_slider.valueChanged.connect(self._on_sfx_volume_changed)
        volume_row.addWidget(self.sfx_volume_slider)
        self.lbl_sfx_volume = QLabel("")
        volume_row.addWidget(self.lbl_sfx_volume)

        # 音声出力を開き直すボタン。WASAPI排他モードへの切替などで鳴らなくなった
        # ときの復帰口(環境設定で選んだ出力デバイスの反映もこれで行う)。
        volume_row.addSpacing(16)
        self.btn_reopen_audio = QPushButton("音声を再接続")
        self.btn_reopen_audio.setToolTip(
            "音声出力を開き直します。ほかのアプリがWASAPI排他モードで掴んだ等の理由で"
            "音が出なくなったときに使ってください。再生位置・音量・打音の予定はそのまま復帰します。")
        self.btn_reopen_audio.clicked.connect(self.reopen_audio_output)
        volume_row.addWidget(self.btn_reopen_audio)
        volume_row.addStretch()
        layout.addLayout(volume_row)

        bpm_row = QHBoxLayout()
        bpm_row.addWidget(QLabel("BPM:"))
        self.lbl_editor_bpm = QLabel("-")
        bpm_row.addWidget(self.lbl_editor_bpm)
        self.btn_tap = QPushButton("タップ")
        self.btn_tap.clicked.connect(self._on_tap)
        bpm_row.addWidget(self.btn_tap)
        self.lbl_tap_bpm = QLabel("--")
        bpm_row.addWidget(self.lbl_tap_bpm)
        bpm_row.addStretch()
        layout.addLayout(bpm_row)

        offset_row = QHBoxLayout()
        offset_row.addWidget(QLabel("OFFSET:"))
        self.spin_offset = QDoubleSpinBox()
        self.spin_offset.setRange(-60.0, 60.0)
        self.spin_offset.setDecimals(3)
        self.spin_offset.setSingleStep(0.001)
        self.spin_offset.setButtonSymbols(QAbstractSpinBox.NoButtons)
        if self._embedded:
            # 統合画面の欄は Enter(または欄を離れたとき)で確定する
            # (利用者の指定 2026-11-11)。1字打つごとにヘッダへ書くと、
            # 「-1.」のような途中の値まで本文へ入ってしまう。
            self.spin_offset.setKeyboardTracking(False)
            self.spin_offset.setAlignment(Qt.AlignCenter)
        self.spin_offset.valueChanged.connect(self._on_offset_value_changed)
        #: OFFSET の ± ボタン(左から +0.1 … -0.1 の順)。統合画面が
        #: 右下の設定欄へ並べ直すので、参照を持っておく。
        self.offset_buttons = []
        # OFFSET convention: audio_time = chart_time - OFFSET, so increasing
        # OFFSET shifts the beat grid/notes earlier (left) and decreasing it
        # shifts them later (right). Placing +/- this way means pressing the
        # left-side button moves things left and the right-side button moves
        # things right, matching that spatial expectation.
        for label, delta in (("+0.1", 0.1), ("+0.01", 0.01), ("+0.001", 0.001)):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _, d=delta: self.spin_offset.setValue(self.spin_offset.value() + d))
            offset_row.addWidget(btn)
            self.offset_buttons.append(btn)
        offset_row.addWidget(self.spin_offset)
        for label, delta in (("-0.001", -0.001), ("-0.01", -0.01), ("-0.1", -0.1)):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _, d=delta: self.spin_offset.setValue(self.spin_offset.value() + d))
            offset_row.addWidget(btn)
            self.offset_buttons.append(btn)
        offset_row.addStretch()
        layout.addLayout(offset_row)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.setWidget(content)

        # 音声まわりの知らせ(どこから鳴っているか / 別の口へ落ちたか /
        # レガシーへ退避したか)。
        # **ここで setText しても見えない。** この直後に走る起動処理が
        # 「先にファイルを保存し…」で同じラベルを塗り替えてしまい、実測では
        # 一度も残らなかった。初期表示が落ち着いてから出す。
        if self._backend_notice:
            QTimer.singleShot(1200, self._show_audio_notice)

    def _show_audio_notice(self):
        """音声の知らせを出す。

        **トーストで出すのが本体。** 下のラベルは、起動処理の他の知らせ
        (「先にファイルを保存し…」など)と同じ場所を取り合っていて、実測では
        29ms で塗り潰されて一度も読めなかった。待つ時間を延ばしても、相手は
        譜面の解析が終わった時点で出てくるので競走は解けない。トーストは
        レーンに別で描くので取り合いにならない。
        """
        notice = self._backend_notice
        if not notice:
            return
        self.status_label.setText(notice)
        # 想定どおりに鳴っていないものは長めに。うまくいっているときも、
        # どこから鳴っているかは一度見せる(出口を取り違えたまま気づかない、
        # というのがこの一連の不具合の入口だった)。
        bad = notice.startswith("設定の") or notice.startswith("ミキサー")
        try:
            self.chart_preview.show_toast(notice, 6.0 if bad else 3.0)
        except Exception:  # noqa: BLE001
            pass

    def warm_skin(self):
        """ゲーム風プレビューの素材を、まだなら今のうちに読んでおく。

        レーンと画面の素材(合わせて実測 400ms 強)は、起動時ではなく
        「実際に描く直前」まで遅らせてある(ChartPreviewWidget._ensure_skin /
        GameScreenWidget._ensure_skin)。ただしそのままだと、利用者が
        ゲーム風プレビューを初めて開いたときにそのぶん待たされてしまう。

        そこでメインウィンドウが最初の描画を終えた直後の手すきに、ここから
        先に読ませておく(MainWindow.paintEvent)。起動は素材ぶん速くなり、
        開いたときの待ちは以前と変わらない、というのが狙い。"""
        self.chart_preview._ensure_skin()
        self.game_screen._ensure_skin()

    def set_game_preview_visible(self, visible: bool):
        if visible:
            # Opening the window parks カレント/アンカー at the song head and
            # rewinds the audio to 0 (机能1), so it always starts from a known
            # stopped state regardless of where the audio was left.
            self.chart_preview.reset_to_start()
            self.game_preview_window.show()
            self.game_preview_window.raise_()
            self.game_preview_window.activateWindow()
            # activateWindow() only makes the window active at the OS level;
            # it doesn't hand keyboard focus to a specific child, so without
            # this, Space/Q/PgUp/PgDn silently do nothing until the user
            # clicks inside the lane once.
            # レーンはゲーム画面へ畳んであり、キーはあちらが受けて渡す。
            self.game_screen.setFocus(Qt.OtherFocusReason)
        else:
            # 閉じるときは止める。前面でなくなっただけでは止めなくなった
            # ので(2026-10-31)、ボタンで閉じた経路もここで止めておかないと
            # 窓だけ消えて音が残る。
            self.game_preview_window.hide()
            self._on_game_preview_closed()

    def is_game_preview_visible(self) -> bool:
        return self.game_preview_window.isVisible()

    def _on_overlay_visible(self, visible):
        """再生画面のボタンの出入り(いまは全画面の出入りだけ)に合わせて、
        下の速度行も合わせる。

        隠すだけでは、その行の高さぶん灰色の帯が残る。パネルの高さも
        詰める。

        出し直すときは、モードで決まる出入り(録画ボタン・命令パネル)を
        もう一度当て直す。全画面のあいだにモードを切り替えると、隠れている
        あいだに set_bottom_mode が決めた出入りが上から潰されているため
        (利用者の指定 2026-10-05: 通常再生 ↔ 作譜 を全画面のまま行き来する)。"""
        self._overlay_visible = bool(visible)
        self._speed_row.setVisible(visible)
        if visible:
            idx = self.bottom_stack.currentIndex()
            self.record_button.setVisible(self._record_shown_in(idx))
            self._place_command_panel(
                self.MODE_EDIT is not None and idx == self.MODE_EDIT)
        self._apply_bottom_height()

    #: いま下部パネルに当てている倍率(1.0 = 原寸)。
    _bottom_scale = 1.0
    _bottom_scaler = None
    #: 作譜ペインに足した高さ(統合画面だけ)。
    _edit_extra_h = 0

    def _apply_bottom_scale(self, s: float):
        """下部パネルもゲーム画面と同じ倍率で縮める。

        画面だけ縮めると、下の板は原寸のまま残って窓の形が崩れる(画面が
        小さいのに下だけ大きい)。窓は 1280x720 の形のままで、中身を
        そっくり縮めたい、という指定(利用者 2026-10-03)。

        自分で絵を描くペイン(作譜・波形)は中の px まではここでは分からない
        ので、本人の set_ui_scale に任せる(ui_scale.UiScaler 参照)。"""
        # 上限を 1.0 から 4.0 へ。全画面では中身ぜんぶを同じ倍率で拡大する
        # (利用者の指定 2026-10-05「すべてのオブジェクトを拡大してほしい」)。
        s = max(0.25, min(4.0, float(s)))
        if self._bottom_scaler is None:
            from neotja.ui_scale import UiScaler
            self._bottom_scaler = UiScaler(
                self._bottom_panel,
                custom=[w for w in (self.chart_edit,
                                    getattr(self, "game_waveform", None))
                        if w is not None])
        if not self._bottom_scaler.apply(s):
            return
        self._bottom_scale = self._bottom_scaler.scale
        self._fit_pane_height()
        self._apply_bottom_height()

    #: 作譜ペインの原寸の高さ(_build_edit_page の setFixedHeight と同じ)。
    PANE_BASE_H = 300
    #: 作譜ペインの高さも倍率に合わせるか。**既定は合わせない**(Editor は
    #: 今までどおり)。Player の詳細モードで、拡大したときにペインの下が
    #: 空き地にならないように使う。
    _pane_follow_scale = False

    def set_pane_follow_scale(self, on: bool):
        self._pane_follow_scale = bool(on)
        self._fit_pane_height()

    def _fit_pane_height(self):
        ce = getattr(self, "chart_edit", None)
        if ce is None:
            return
        h = self._bh(self.PANE_BASE_H) if self._pane_follow_scale else self.PANE_BASE_H
        if self._embedded:
            # 統合画面では、縮んだ段に収まる高さまでにする。原寸のままだと
            # 下の行(小節線の非表示・GOGO)が段の下で切れて見えない。
            from neotja.ui_scale import px
            room = (self._bh(self._bottom_h_stack)
                    - 2 * px(8, self._bottom_scale))
            h = min(self.PANE_BASE_H + self._edit_extra_h, room)
        if ce.height() != h or ce.minimumHeight() != h:
            ce.setFixedHeight(h)

    def _bh(self, v):
        """原寸で持っている高さを、いまの倍率に直す。"""
        from neotja.ui_scale import px
        return px(int(v), self._bottom_scale)

    #: レーンの上の小物を並べ始める左端(原寸)。
    LANE_OVERLAY_X0 = 8

    def _scale_lane_overlays(self, s: float):
        """レーンの上に重ねている小物も倍率ぶん縮めて並べ直す。

        ここだけ原寸で残すと、画面を半分にしたときにボタンが絵の上で
        でかでかと居座る。幅は原寸から掛け直すので、行ったり来たりしても
        隙間がずれない。"""
        from neotja.ui_scale import px
        items = getattr(self, "_lane_overlays", None)
        if not items:
            return
        self._lane_scale = s
        x = px(self.LANE_OVERLAY_X0, s)
        y = px(6, s)
        h = px(LANE_BUTTON_H, s)
        fs = max(7, int(round(LANE_BUTTON_FONT_PX * s)))
        x0 = x
        for w, bw, gap in items:
            bw = px(bw, s)
            w.setFixedSize(bw, h)
            f = w.font()
            f.setPixelSize(fs)
            w.setFont(f)
            if w is self.fps_label and self._view_fps:
                # Player の絵だけの表示: ほかのボタンは無いので左上の隅へ。
                # 大きさは画面の幅から決める(_fit_view_fps)。
                self._fit_view_fps()
                x += bw + px(gap, s)
                continue
            if isinstance(w, QPushButton):
                # ボタンの中の余白は OS が原寸で入れる。背を低くすると
                # 字の場所が無くなって**文字が消える**(実機で確認)。
                if w is self.course_button:
                    # コースの色(太字)はここで消さない。倍率を当て直す
                    # たびに白へ戻っていた。
                    w.setStyleSheet(self._course_button_style())
                else:
                    w.setStyleSheet("" if s >= 0.999
                                    else "QPushButton { padding: 0px; }")
            w.move(x, y)
            x += bw + px(gap, s)
        self._place_undo_buttons()
        # 合作の帯(モード切替のすぐ下に置いていた)は無い(2026-11-12)。

    def _apply_bottom_height(self):
        """下部パネルの高さを、いまのモードとボタンの表示から決め直す。

        見ているのは isVisible() ではなく「このモードでページを出すか」。
        isVisible() は**窓がまだ表示されていないと False** なので、起動時の
        モード復元(窓を開く前)でここを通ると、速度バーだけの高さで固定されて
        しまい、あとで窓を開いても作譜ペインが数ピクセルの帯になっていた
        (利用者の報告 2026-09-26)。"""
        show_page = getattr(self, "_bottom_page_shown", self.bottom_stack.isVisible())
        # 速度行は**いま要る高さ**を聞く。倍率をかけた値をそのまま使うと、
        # スライダーのように OS 由来の下限を持つ部品がそこまで縮まず、
        # はみ出したぶんが上(作譜ペインの最後の行)から削られる
        # (実測: 50% で必要 184 に対して 174 しか与えておらず GOGO が切れた)。
        speed_h = (self._speed_row.sizeHint().height()
                   if getattr(self, "_overlay_visible", True) else 0)
        h = (self._bh(self._bottom_h_stack) if show_page else 0) + speed_h
        # ペインをゲーム画面の中へ移しているぶんは、こちらから詰める
        # (画面がそのぶん高くなっているので、窓ぜんたいの高さは変わらない)。
        band = 0
        get = getattr(self.game_screen, "pane_band_height", None)
        if show_page and callable(get):
            band = int(get())
        if band:
            h -= band
            # 中身の無くなったページぶんも詰める(帯だけが残らないように)。
            self.bottom_stack.setFixedHeight(
                max(0, self._bh(self._bottom_h_stack) - band))
        else:
            self.bottom_stack.setFixedHeight(self._bh(self._bottom_h_stack))
        self._bottom_panel.setFixedHeight(max(0, h))

    # ------------------------------------------------------------------
    # 下のペインを、ゲーム画面の GPU の面の中で描いてもらう
    # ------------------------------------------------------------------
    # ペインとゲーム画面が同じ窓に並んでいると、ペインを1回塗るたびに窓
    # ぜんたいの組み直しが走って綱引きになる(game_screen.attach_pane 参照)。
    # 画面の中へ入れると 1コマで一度に出るので、上下とも 300fps を超える。
    # ウィジェットそのものは残すので、マウス・キー・ボタン・命令の入力欄は
    # 今までどおり効く。

    # ------------------------------------------------------------------
    # 元に戻す / やり直し(再生ウィンドウの中でも効かせる)
    # ------------------------------------------------------------------
    # 作譜モードの操作は再生ウィンドウの中で行うが、取り消し履歴を持って
    # いるのはエディタ(本文の QPlainTextEdit)。あちらは別の窓なので、
    # Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z のキーは **MainWindow が
    # アプリ全体に1組だけ**張っている(2026-11-05)。以前はこの窓にも
    # 別に張っていたが、同じキーが2本同時に当てはまると Qt は
    # 「どちらか分からない」として両方止めるため、こちらは外した。
    # ここに残るのは左上の「戻す / 進む」ボタンの行き先。
    def _do_undo(self, redo):
        cb = self.redo_cb if redo else self.undo_cb
        if cb is None:
            return
        cb()

    def _hosted_pane(self):
        """いまゲーム画面の中に入っているペイン(無ければ None)。"""
        get = getattr(self.game_screen, "pane", None)
        return get() if callable(get) else None

    def _pane_for_mode(self, idx):
        """そのモードで画面の下に出すペイン。置かないモードは None。"""
        if self.MODE_EDIT is not None and idx == self.MODE_EDIT:
            return self.chart_edit
        if idx == self.MODE_WAVE:
            return self.daw_page if self.daw_page is not None else self.game_waveform
        return None

    def focus_preview(self):
        """プレビュー側へフォーカスを移す(ファイルを開いた直後など)。

        開いた直後はツールバーの「開く」ボタンにフォーカスが残っていて、
        そのまま Space を押すとファイル選択の窓が開いていた(利用者の報告
        2026-11-05「ひらいてすぐ再生しようとするとエクスプローラー開いちゃう」)。
        再生の Space を受けるのはペインかレーンなので、そちらへ渡しておく。

        渡し先は**いま出ているモードのペイン**(作譜 / 音声波形)、無ければ
        レーン。どちらも出ていなければ何もしない(本文エディタのままにする —
        プレビューを閉じているときに Space を奪うと、文字が打てなくなる)。
        フォーカスを受け取った部品を返す。"""
        here = self._pane_for_mode(self.bottom_stack.currentIndex())
        for w in (here, self.chart_preview, self.game_waveform):
            if w is None or not w.isVisible():
                continue
            if w.focusPolicy() == Qt.NoFocus:
                continue
            w.setFocus(Qt.OtherFocusReason)
            return w
        return None

    def _play_end_sound(self, kind):
        """曲の終わりの演出の声(TNDE の Sounds をデコードした wav)を1回鳴らす。

        ミキサーのときだけ。初回に読んで "end_<種類>" に積み、以降は鳴らすだけ。
        打音の ON/OFF(F1)は見ない — 譜面の打音ではないため。"""
        if not self.config_data.get("clear_voice_enabled", True):
            return
        audio = getattr(self, "audio", None)
        core = getattr(audio, "core", None)
        if core is None:
            return
        from neotja import end_effect
        if kind not in end_effect.SOUND:
            return
        if self._load_end_sound(audio, kind):
            core.post(("ui_now", "end_" + kind))

    def _load_end_sound(self, audio, kind):
        """声をミキサーに積む(1回だけ)。鳴らせるなら True。裏のスレッドからも呼ぶ。"""
        from neotja import end_effect
        from neotja import settings as _settings
        from neotja.mixer_engine import _load_sfx_or_none
        loaded = self.__dict__.setdefault("_end_sound_loaded", {})
        slot = "end_" + kind
        if slot not in loaded:
            path = os.path.join(str(_settings.skin_dir()), end_effect.SOUND[kind])
            pcm = _load_sfx_or_none(path, audio.device_sr) if os.path.exists(path) else None
            if pcm is not None:
                audio.core.post(("sfx", slot, pcm))
            loaded[slot] = pcm is not None      # 積んでから印を付ける
        return loaded[slot]

    def _preload_end_sounds(self):
        """声を裏で先に読む(演出の頭で読むと 50ms ほど止まる)。1回だけ。"""
        audio = getattr(self, "audio", None)
        if (getattr(self, "_end_sound_preloaded", False)
                or getattr(audio, "core", None) is None
                or not self.config_data.get("clear_voice_enabled", True)):
            return
        from neotja import end_effect
        from neotja import settings as _settings
        base = str(_settings.skin_dir())
        kinds = [k for k, rel in end_effect.SOUND.items()
                 if os.path.exists(os.path.join(base, rel))]
        if not kinds:
            return          # 素材がまだ無い。次に譜面を開いたときにまた見る
        self._end_sound_preloaded = True

        def work():
            for kind in kinds:
                try:
                    self._load_end_sound(audio, kind)
                except Exception:  # noqa: BLE001
                    _log.warning("演出の声を先読みできなかった", exc_info=True)
        threading.Thread(target=work, daemon=True).start()

    def _update_pane_host(self):
        """ペインを画面の中へ入れるか、下部パネルへ戻すかを決め直す。

        中へ入れるのは**全画面でない**とき。縮めた表示でも、GPU の画面なら
        倍率を自分で飲むので入れられる(2026-12-23)。窓の小さいノートPC は
        いつも縮小表示なので、外したままだとペインを塗るたびに窓ぜんたいの
        組み直しが走り、作譜モードだけ大きく遅くなっていた。

        CPU の画面は、縮めると ScaledHost が描き直す経路に移って画面の子が
        隠される。ペインに乗っているボタン(合成/OFFSET調整)まで消えるので、
        そのときは下部パネルへ戻す。
        """
        screen = self.game_screen
        if getattr(screen, "native_screen_window", False):
            return          # 別の窓の作り。重ねたものが下に沈むので入れない
        gw = self.game_preview_window
        want = self._pane_for_mode(self.bottom_stack.currentIndex())
        if want is not None and (gw.is_fullscreen()
                                 or not gw.scaled_host.passthrough()
                                 or gw.scaled_host.content() is not screen):
            want = None
        if self._hosted_pane() is want:
            return
        self._return_pane()
        if want is not None:
            screen.attach_pane(want, self._bh(self._bottom_h_stack))
            # 画面が毎コマ描くので、塗り直しの間引きは要らない。
            if hasattr(want, "set_screen_uncoupled"):
                want.set_screen_uncoupled(True)
        self._apply_bottom_height()

    def _return_pane(self):
        """画面の中のペインを下部パネルへ戻す。戻したペイン(無ければ None)。"""
        cur = self._hosted_pane()
        if cur is None:
            return None
        self.game_screen.detach_pane()
        lay = self._pane_layouts.get(cur)
        if lay is not None:
            lay.insertWidget(0, cur)
        cur.show()
        if hasattr(cur, "set_screen_uncoupled"):
            cur.set_screen_uncoupled(False)
        return cur

    def _on_game_preview_closed(self):
        # 窓を閉じたら**必ず止める。** 閉じても曲と打音は鳴り続けていて、
        # 止める手立てが画面から消えるので、音だけが残って止められなくなる。
        # 窓が非アクティブになったときの自動停止(pause_cb)はあったが、
        # 「閉じる」はそれを通らない経路だった。Editor でも同じことが
        # 起きるので、両方が通るここで止める。
        try:
            self.audio.pause()
        except Exception:  # noqa: BLE001
            pass
        # The window's own close (X) button hides it via closeEvent; let the
        # status-bar toggle button know so its checked state stays in sync.
        if self.game_preview_changed_cb:
            self.game_preview_changed_cb(False)

    # ------------------------------------------------------------------
    # Bottom-panel mode switching + playback speed (フェーズ3)
    # ------------------------------------------------------------------
    #: DAW モードのページ(DAW を並べないときは None)。
    daw_page = None

    def _build_daw_page(self) -> QWidget:
        """DAW モードのページ。音声波形の波形をこちらへ移して入れる。"""
        from neotja.daw_page import DawPage
        wf = self.game_waveform
        wf.setMinimumHeight(60)
        wf.setMaximumHeight(16777215)
        self.daw_page = DawPage(
            wf, self._toggle_play_pause, self._on_stop,
            lambda sec: self._on_seek_requested(sec + wf._wave_lead),
            edit_cb=self._daw_edit, is_playing=lambda: self.audio.is_playing())
        self.daw_page.setFixedHeight(self.PANE_BASE_H)
        # 画面の中へ入れても(_update_pane_host)、中身は自分で塗る。
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(10, 8, 10, 8)
        v.addWidget(self.daw_page)
        v.addStretch()
        self._pane_layouts[self.daw_page] = v
        return page

    # ---- DAW の編集(メモリの中だけ。保存は別) -----------------------
    _daw_pcm = None
    _daw_sr = 0
    _daw_undo = []
    _daw_redo = []
    #: 最後に保存した(または読み込んだ)ときの PCM。これと違えば未保存。
    _daw_saved_pcm = None
    #: 元に戻せる回数の上限(1回ぶん曲まるごとの PCM を持つので多くしない)。
    DAW_UNDO_MAX = 20

    def _daw_edit(self, name, *args):
        """DAW の道具から呼ばれる。name は "cut" / "undo" / "redo"。"""
        if name == "cut":
            self.daw_cut(*args)
        elif name == "shift":
            self.daw_shift(*args)
        elif name == "copy":
            self.daw_copy(*args)
        elif name == "cutcopy":
            if self.daw_copy(*args):
                self.daw_cut(*args)
        elif name == "paste":
            self.daw_paste(*args)

        elif name == "undo":
            self._daw_step(self._daw_undo, self._daw_redo)
        elif name == "redo":
            self._daw_step(self._daw_redo, self._daw_undo)
        elif name == "save":
            self.daw_save()
        elif name == "track":
            self.daw_set_track(*args)

    # ---- DAW のトラック見出し(ミュート・音量) ----
    #: トラックの音量(dB)。聞くときは曲の音量に掛け、保存のときに音へ焼く。
    _daw_track_db = 0.0
    #: ミュート。聞くときだけ。保存した音には関係しない。
    _daw_mute = False

    def _daw_song_factor(self):
        if self._daw_mute:
            return 0.0
        return float(10.0 ** (self._daw_track_db / 20.0))

    def daw_set_track(self, db, mute):
        self._daw_track_db = float(db)
        self._daw_mute = bool(mute)
        self.audio.set_volume(self.volume_slider.value() / 100.0
                              * self._daw_song_factor())
        self._daw_sync_buttons()

    #: 保存の前に聞く(既定は窓で聞く。試験では差し替える)。(題, 本文) → bool。
    daw_confirm_cb = None
    #: WAVE: を書き換える(ogg 以外を保存して名前が変わったとき)。名前 → None。
    daw_set_wave_cb = None

    #: 閉じる・別の譜面を開く前に、DAW の未保存を聞く(試験では差し替える)。
    #: () → "save" / "discard" / "cancel"。
    daw_unsaved_ask_cb = None

    def daw_dirty(self):
        """DAW に保存していない編集があるか。"""
        return self._daw_pcm is not None and (
            self._daw_pcm is not self._daw_saved_pcm
            or abs(self._daw_track_db) > 1e-9)

    def daw_unsaved_check(self):
        """DAW の編集が残っていれば保存するか聞く。先へ進んでよければ True。"""
        if not self.daw_dirty():
            return True
        ask = self.daw_unsaved_ask_cb
        if ask is None:
            from PySide6.QtWidgets import QMessageBox
            parent = self.window()
            ans = QMessageBox.question(
                parent, "確認", "DAW で編集した音源を保存しますか？",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Cancel)
            choice = {QMessageBox.Yes: "save", QMessageBox.No: "discard"}.get(
                ans, "cancel")
        else:
            choice = ask()
        if choice == "save":
            return bool(self.daw_save(confirm=False))
        if choice == "discard":
            # 捨てる: 次に読んだときにまた聞かないよう、保存済みとみなす。
            self._daw_saved_pcm = self._daw_pcm
            if self._daw_track_db:
                self.daw_set_track(0.0, self._daw_mute)
                if self.daw_page is not None:
                    self.daw_page.reset_track(keep_mute=True)
            self._daw_sync_buttons()
            return True
        return False

    def daw_save(self, confirm=True):
        """切り貼りした音を ogg で元の音源へ上書きする。上書きの前に元を
        控えへ写す。ogg 以外の音源は同じ名前の .ogg を作り、WAVE: を替える。"""
        from neotja import daw_io
        path = self._current_wave_path
        if self._daw_pcm is None or not path or not os.path.exists(path):
            return False
        target = daw_io.ogg_target(path)
        msg = ("音源を上書きします。\n%s\n\n元の音源はユーザーデータの「音源の控え」へ"
               "写してから書き込みます。" % target.name)
        if target.name != os.path.basename(path):
            msg += ("\n\n元が ogg ではないので、新しく %s を作り、TJA の WAVE: を"
                    "そちらへ替えます。" % target.name)
        ask = self.daw_confirm_cb
        if ask is None:
            from PySide6.QtWidgets import QMessageBox
            ask = lambda t, m: QMessageBox.question(
                self.game_preview_window, t, m) == QMessageBox.Yes
        if confirm and not ask("音源を保存", msg):
            return False
        pcm = self._daw_pcm
        if self._daw_track_db:
            # トラックの音量は書き出す音に焼く。
            pcm = pcm * float(10.0 ** (self._daw_track_db / 20.0))
        try:
            backup = daw_io.backup_original(path)
            daw_io.encode_ogg(pcm, self._daw_sr, target)
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText("音源を保存できませんでした: %s" % exc)
            return False
        if pcm is not self._daw_pcm:
            # 焼いたので、聞くときの音量は 0 dB に戻す(二重に掛けない)。
            self._daw_push_undo()
            self._daw_apply(pcm)
            self.daw_set_track(0.0, self._daw_mute)
            if self.daw_page is not None:
                self.daw_page.reset_track(keep_mute=True)
        self._daw_saved_pcm = self._daw_pcm
        self._daw_sync_buttons()
        if target.name != os.path.basename(path) and self.daw_set_wave_cb is not None:
            self.daw_set_wave_cb(target.name)
        self.status_label.setText("音源を保存しました: %s(控え: %s)"
                                  % (target.name, backup.name))
        return True

    def daw_cut(self, a, b):
        """曲の a〜b 秒(助走を含まない音源の時刻)を削って後ろを詰める。

        削った所が1小節目より前(音源の頭〜譜面の始まり)にかかっていたら、
        そのぶん OFFSET を直して譜面を音に合わせ直す(利用者の指定 2026-12-04)。"""
        import numpy as np
        pcm, sr = self._daw_pcm, self._daw_sr
        if pcm is None or not sr:
            return False
        n = pcm.shape[0]
        i0 = max(0, min(n, int(round(min(a, b) * sr))))
        i1 = max(0, min(n, int(round(max(a, b) * sr))))
        if i1 <= i0:
            return False
        off = float(self.spin_offset.value())
        # 譜面は音源の -OFFSET 秒から始まる。その前に掛かった長さだけ詰める。
        head = max(0.0, -off)
        cut_a, cut_b = i0 / sr, i1 / sr
        overlap = max(0.0, min(cut_b, head) - max(cut_a, 0.0))
        self._daw_push_undo()
        from neotja import daw_edit
        # 継ぎ目は短く重ねてつなぐ(そのままだとプチッと鳴る)。
        self._daw_apply(daw_edit.cut(pcm, i0, i1, sr))
        if overlap > 0:
            self.spin_offset.setValue(round(off + overlap, 3))
        if self.daw_page is not None:
            self.daw_page.wave.set_selection_range(None)
        self._seek_padded(self._daw_preroll(cut_a))
        return True

    #: 削ったあとカーソルを置く、つなぎ目の手前の拍数(Space ですぐ聴ける)。
    DAW_PREROLL_BEATS = 2

    def _daw_preroll(self, seam):
        """つなぎ目 seam(音源の秒)の数拍手前を、助走込みの秒で返す。
        音源の頭より前には出ない。"""
        lead = self._pcm_lead_sec
        bpm = None
        if self.daw_page is not None:
            bpm, _m = self.daw_page._bpm_meter_at(seam + lead)
        beat = 60.0 / bpm if bpm and bpm > 0 else 0.5
        return lead + max(0.0, seam - self.DAW_PREROLL_BEATS * beat)

    def daw_shift(self, sec):
        """音源そのものを sec 秒ずらす(+ で後ろ = 頭に無音を足す、
        - で前 = 頭を削る)。譜面(OFFSET)はそのまま、音だけが動く。"""
        import numpy as np
        pcm, sr = self._daw_pcm, self._daw_sr
        if pcm is None or not sr:
            return False
        k = int(round(float(sec) * sr))
        if k == 0 or -k >= pcm.shape[0]:
            return False
        self._daw_push_undo()
        if k > 0:
            gap = np.zeros((k,) + pcm.shape[1:], dtype=pcm.dtype)
            new = np.concatenate([gap, pcm], axis=0)
        else:
            from neotja import daw_edit
            # 頭を削ると曲の途中から始まるので、立ち上げてプチ音を防ぐ。
            new = daw_edit.fade_head(pcm[-k:].astype(np.float32, copy=True), sr)
        self._daw_apply(new)
        return True

    #: DAW のコピーした音(PCM)。曲を読み替えても残す(同じ曲へ戻したとき用)。
    _daw_clip = None
    _daw_clip_sr = None

    def daw_copy(self, a, b):
        """a〜b 秒の音を控えておく(Ctrl+C)。"""
        span = self._daw_span(a, b)
        if span is None:
            return False
        self._daw_clip = self._daw_pcm[span[0]:span[1]].copy()
        self._daw_clip_sr = self._daw_sr
        if self.daw_page is not None:
            self.daw_page.set_can_paste(True)
        return True

    def daw_paste(self, a=None, b=None):
        """控えた音を挟む(Ctrl+V)。範囲を選んでいれば置き換え、無ければ
        再生位置へ。譜面の始まりより前で長さが変わったぶんは、カットと
        同じく OFFSET を直して譜面を音に合わせたままにする。"""
        import numpy as np
        pcm, sr, clip = self._daw_pcm, self._daw_sr, self._daw_clip
        if pcm is None or not sr or clip is None or clip.shape[0] == 0:
            return False
        if self._daw_clip_sr != sr or clip.shape[1:] != pcm.shape[1:]:
            return False
        n = pcm.shape[0]
        if a is None:
            a = self.audio.position() / 1000.0 - self._pcm_lead_sec
            b = a
        i0 = max(0, min(n, int(round(min(a, b) * sr))))
        i1 = max(i0, min(n, int(round(max(a, b) * sr))))
        off = float(self.spin_offset.value())
        head = max(0.0, -off)
        overlap = max(0.0, min(i1 / sr, head) - i0 / sr)
        off += overlap
        if i0 / sr <= max(0.0, -off) + 1e-9:
            off -= clip.shape[0] / sr
        self._daw_push_undo()
        from neotja import daw_edit
        self._daw_apply(daw_edit.insert(pcm, i0, i1, clip, sr))
        if abs(off - float(self.spin_offset.value())) > 1e-9:
            self.spin_offset.setValue(round(off, 3))
        if self.daw_page is not None:
            lead = self.daw_page.wave._wave_lead
            self.daw_page.wave.set_selection_range(
                (lead + i0 / sr, lead + (i0 + clip.shape[0]) / sr))
        return True

    def _daw_span(self, a, b):
        """秒の範囲を PCM のフレーム番号へ。空なら None。"""
        pcm, sr = self._daw_pcm, self._daw_sr
        if pcm is None or not sr:
            return None
        n = pcm.shape[0]
        i0 = max(0, min(n, int(round(min(a, b) * sr))))
        i1 = max(0, min(n, int(round(max(a, b) * sr))))
        return (i0, i1) if i1 > i0 else None

    def _daw_push_undo(self):
        self._daw_undo.append((self._daw_pcm, float(self.spin_offset.value()))
                              + self._daw_view_state())
        del self._daw_undo[:-self.DAW_UNDO_MAX]
        self._daw_redo = []

    def _daw_view_state(self):
        """今の選択範囲とカーソル(助走を引いた音源の秒)。元に戻すときに
        いっしょに戻す。"""
        lead = self._pcm_lead_sec
        page = self.daw_page
        if page is None:
            return None, None
        rng = page.wave.selection_range()
        sel = None if rng is None else (rng[0] - lead, rng[1] - lead)
        return sel, page.wave.position_sec - lead

    def _daw_restore_view(self, sel, cur):
        page = self.daw_page
        if page is None:
            return
        lead = self._pcm_lead_sec
        page.wave.set_selection_range(
            None if sel is None else (sel[0] + lead, sel[1] + lead))
        if cur is not None and not self.audio.is_playing():
            self._seek_padded(max(0.0, cur) + lead)

    def _daw_step(self, src, dst):
        if not src:
            return
        dst.append((self._daw_pcm, float(self.spin_offset.value()))
                   + self._daw_view_state())
        pcm, off, sel, cur = src.pop()
        self._daw_apply(pcm)
        if abs(off - float(self.spin_offset.value())) > 1e-9:
            self.spin_offset.setValue(off)
        self._daw_restore_view(sel, cur)

    def _daw_apply(self, pcm):
        """切り貼りした PCM を波形とミキサーへ入れ直す(位置はそのまま)。"""
        from neotja.waveform_data import WaveformMips
        self._daw_pcm = pcm
        sr = self._daw_sr
        mips = WaveformMips.build(pcm, sr)
        self._waveform_mips = mips
        tail = self._post_roll_for(pcm.shape[0] / float(sr))
        self._pcm_tail_sec = tail
        self._tail_sec = tail
        for wf in self._waveforms():
            if wf is None:
                continue
            keep = (wf.view_start, wf.zoom)
            wf.set_wave_tail(tail)
            wf.set_mips(mips)
            wf.view_start, wf.zoom = keep
            wf.update()
        if self._mixer_active:
            self.audio.set_song_pcm(
                self._with_lead(pcm, sr, self._current_wave_path), sr,
                keep_position=True)
        self._daw_sync_buttons()

    def _daw_sync_buttons(self):
        if self.daw_page is not None:
            self.daw_page.set_edit_state(
                editable=self._daw_pcm is not None and self._mixer_active,
                can_undo=bool(self._daw_undo), can_redo=bool(self._daw_redo),
                dirty=(self._daw_pcm is not self._daw_saved_pcm
                       or abs(self._daw_track_db) > 1e-9))

    def _build_wave_page(self) -> QWidget:
        """音声波形モードのページ: 波形表示(ドック側 self.waveform と同じ配線の
        もう1つの WaveformWidget)。見るだけで編集はしない。速度スライダーは
        全モード共通なので _build_speed_row 側にある。"""
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(8)

        # ゲーム窓の作譜ページ用の波形。ドックの self.waveform と同様に audio の
        # 再生位置へ同期し、クリック/ドラッグで seek する(seekRequested→seek)。
        self.game_waveform = WaveformWidget(
            toggle_play_cb=self._toggle_play_pause, force_dark=True)
        # 作譜モードの波形はドックと独立: 合成(モノ)を既定にし、固定幅の窓を
        # 再生位置に追従スクロールさせる(スクロールする楽譜のような見え方)。
        self._wire_waveform(self.game_waveform, sync_stereo=False)
        self.game_waveform.set_stereo_view(False)     # 既定=合成
        # 表示幅(秒)は前回の値から始める。Alt/Ctrl+ホイールで変えると、
        # その場で次回の既定になる(表示倍率やモードと同じ扱い)。
        self.game_waveform.set_follow_window(self._waveform_window())
        self.game_waveform.followWindowChanged.connect(
            self._on_waveform_window_changed)
        # 波形の描画域(wh)は従来どおりにしつつ、命令帯を高くした分だけ全体を
        # 高くする(命令ラベルの見切れ対策)。下部パネルには余白があるので窓
        # サイズは変わらない。
        self.game_waveform.setFixedHeight(170)
        # レーン(120fps外挿クロック)の毎フレームで波形も同じ時刻に追従させる。
        # 上のレーンと完全同期し、下の波形も 120fps で滑らかにスクロールする。
        # 非表示モード/情報モードでは game_waveform が隠れていて update() が
        # no-op になるため、そのときの追加コストは無い。
        self.chart_preview.set_frame_cb(self._on_preview_frame)
        v.addWidget(self.game_waveform)
        # 画面の中へ移したペインを戻す先(_update_pane_host)。
        self._pane_layouts[self.game_waveform] = v
        v.addStretch()
        return page


    # ------------------------------------------------------------------
    # 同時再生(難易度を縦に並べて見るモード)
    # ------------------------------------------------------------------
    #: 帯を積んだ画面(作ってあれば)。モードを出ても捨てない。
    _multi_screen = None
    #: いま並べている難易度の key。
    _multi_keys = None
    #: 同時再生で鳴らす打音(難易度ぶんを合流させたもの)。None なら今までどおり。
    _multi_notes = None
    #: 同時再生で鳴らしている本数。2本以上なら打音を MULTI_HIT_GAIN 倍にする。
    _multi_count = 1
    #: refresh_from_content が受け取った譜面のテキスト。難易度ごとの譜面を
    #: ここから組み立てる(エディタでもプレイヤーでも同じ道を通る)。
    _tja_content = ""
    _multi_analyzer = None
    #: この譜面にあるコース(preview_data の available_courses)。
    _multi_courses = None
    #: 同時再生へ入りたかったが、譜面がまだ届いていなかった。
    _multi_pending = False
    #: いま並べている帯を、どの本文から作ったか(譜面が変わったら作り直す)。
    _multi_built_for = None
    #: 打音を切ってある難易度の key(利用者の指定 2026-10-15)。帯の番号では
    #: なく key で覚える — 並べる難易度を選び直しても覚えが付いて回る。
    _multi_muted = None
    #: いま並べている難易度ぶんの譜面(打音を作り直すのに要る)。
    _multi_built = None

    def available_courses(self):
        """この譜面にあるコース [{"key","label",...}]。"""
        return list(self._multi_courses or [])

    #: 同時再生の key で、コースと譜面分岐の系統を分ける字("Oni|M")。
    #: 系統の付かない key はふつうの(条件で分岐する)譜面。
    MULTI_BRANCH_SEP = "|"
    #: どの本文で、どのコースに分岐があるかを調べたか(本文, {key})。
    _multi_branch_cache = None

    @classmethod
    def split_multi_key(cls, key):
        """同時再生の key を (コース, 系統) に分ける。系統が無ければ BRANCH_AUTO。"""
        from neotja.tja_analyzer import BRANCH_AUTO
        course, sep, level = str(key).partition(cls.MULTI_BRANCH_SEP)
        return course, (level if sep and level in ("N", "E", "M") else BRANCH_AUTO)

    def _branched_courses(self):
        """譜面分岐のあるコースの key の集まり(本文ごとに1回だけ調べる)。"""
        content = self._tja_content
        cache = self._multi_branch_cache
        if cache is not None and cache[0] == content:
            return cache[1]
        from neotja.tja_analyzer import TJACourseAnalyzer
        if self._multi_analyzer is None:
            self._multi_analyzer = TJACourseAnalyzer(self.config_data)
        found = set()
        for c in self.available_courses():
            k = c.get("key")
            if not k:
                continue
            try:
                d = self._multi_analyzer.build_preview_timeline(content, None, k)
            except Exception:  # noqa: BLE001
                continue
            if d.get("has_branches"):
                found.add(k)
        self._multi_branch_cache = (content, found)
        return found

    def multi_entries(self):
        """同時再生で並べられるもの。コースそれぞれに加えて、譜面分岐のある
        コースは 普通/玄人/達人 を1本ずつ(利用者の要望 2026-12-04)。"""
        branched = self._branched_courses() if self._tja_content else set()
        out = []
        # 分岐のあるコースは、命令どおりに分岐する「通常」と、最初から1つの
        # 系統に決めた「固定」を1行ずつ並べる(利用者の指定 2026-12-04)。
        for c in self.available_courses():
            k = c.get("key")
            e = dict(c)
            if k in branched:
                e["suffix"] = "（通常）"
            out.append(e)
            if k in branched:
                for lv in ("N", "E", "M"):
                    e = dict(c)
                    e["key"] = k + self.MULTI_BRANCH_SEP + lv
                    e["suffix"] = "（固定: %s）" % ChartInfoBar.BRANCH_LABELS[lv]
                    e["branch"] = lv
                    out.append(e)
        return out

    def can_multi(self):
        """同時再生へ入れるか。

        譜面がまだ届いていない(開いた直後)・並べられるものが1つしかない
        譜面では帯を並べられない。コースが1つでも、譜面分岐があれば
        普通/玄人/達人 の3本を並べられる。"""
        from neotja.multi_screen import MIN_BANDS
        if not self._tja_content:
            return False
        if len(self.available_courses()) >= MIN_BANDS:
            return True
        return len(self.multi_entries()) >= MIN_BANDS

    def multi_keys(self):
        return list(self._multi_keys or [])

    #: 並べる既定の順。難しいほうから上に積む。
    _MULTI_ORDER = ("Edit", "Oni", "Hard", "Normal", "Easy")

    def _default_multi_keys(self):
        """既定は譜面にあるコース全部(上限 MAX_BANDS = 5 まで)。
        5コースある譜面なら5本、3コースなら3本で開く(利用者の指定 2026-11-14)。"""
        from neotja.multi_screen import MAX_BANDS
        from neotja.multi_screen import MIN_BANDS
        keys = [c.get("key") for c in self.available_courses() if c.get("key")]
        rank = {k: i for i, k in enumerate(self._MULTI_ORDER)}
        keys.sort(key=lambda k: rank.get(k, len(rank)))
        if len(keys) < MIN_BANDS:
            # コースが1つだけ: 分岐があれば 達人/玄人/普通 を並べる。
            br = [e["key"] for e in self.multi_entries() if e.get("branch")]
            if len(br) >= MIN_BANDS:
                return list(reversed(br))[:MAX_BANDS]
        return keys[:MAX_BANDS]

    def set_multi_keys(self, keys):
        """並べる難易度を決め直す。同時再生モード中なら作り直す。"""
        self._multi_keys = list(keys or [])
        if self.bottom_stack.currentIndex() == self.MODE_MULTI:
            self._apply_multi_mode(True)

    def _build_multi_previews(self):
        """並べる難易度ぶんの譜面を組み立てる。"""
        from neotja.tja_analyzer import TJACourseAnalyzer
        if self._multi_analyzer is None:
            self._multi_analyzer = TJACourseAnalyzer(self.config_data)
        out = []
        for key in (self._multi_keys or []):
            try:
                course, level = self.split_multi_key(key)
                out.append(self._multi_analyzer.build_preview_timeline(
                    self._tja_content, None, course, level))
            except Exception:  # noqa: BLE001
                pass
        return out

    def _apply_multi_mode(self, on: bool):
        """同時再生へ入る/出る。

        画面(ScaledHost の中身)を帯の束と差し替え、打音を難易度ぶん合流
        させる。出るときは元のゲーム画面へ戻し、打音も元へ戻す。"""
        from neotja.multi_screen import (MIN_BANDS, make_band_screen,
                                         make_multi_screen)
        host = self.game_preview_window.scaled_host
        if not on:
            if self._multi_screen is not None:
                self._multi_screen.set_time_source(None)
            if host.content() is not self.game_screen:
                host.set_content(self.game_screen)
            if self._multi_notes is not None:
                self._multi_notes = None
                self._multi_count = 1
                self._apply_hit_schedule(self._grid_offset())
                self._apply_sfx_volume()
                # コースのボタンを元の表示へ戻す。
                lab, col = self._course_label_last
                self._set_lane_course_label(lab, col)
            return
        if not self._multi_keys:
            self._multi_keys = self._default_multi_keys()
        previews = self._build_multi_previews()
        if len(previews) < MIN_BANDS:
            # ここへは来ない(set_bottom_mode が can_multi で先に弾く)。
            # 来てしまったときは、画面だけ差し替えずに何もしない。
            return
        # 頭に足した助走ぶんも渡す。素の OFFSET のままだと、同時再生の帯だけ
        # 曲と打音から助走ぶんずれる(利用者の報告 2026-11-06)。
        offset = self._grid_offset()
        screens = [make_band_screen(d, offset, self._se_text_enabled)
                   for d in previews]
        if self._multi_screen is None:
            self._multi_screen = make_multi_screen(gpu=self._multi_gpu())
            self._multi_screen.muteToggled.connect(self._on_multi_mute)
        self._multi_built_for = self._tja_content
        self._multi_built = previews
        self._multi_screen.set_screens(screens)
        # 切ってあった難易度のしるしを付け直す(set_screens が番号を捨てる)。
        self._multi_screen.set_muted(self._muted_band_indices())
        self._multi_screen.begin_offline_render()
        # 時刻を取りに行く刻みはレーンと同じにする(fps の上限の設定も同じに効く)。
        self._multi_screen.set_frame_ms(self.chart_preview._timer.interval())
        # 時刻は帯の画面が自分のタイマーで取りに来る。レーンは見えていなくても
        # 時計を持っているので、そこから直に引く(multi_screen の説明を参照)。
        self._multi_screen.set_time_source(
            lambda: self.chart_preview._current_audio_time())
        # スペース・小節移動などは本体のレーンへ渡す(ゲーム画面と同じ)。
        self._multi_screen.set_key_target(self.chart_preview)
        host.set_content(self._multi_screen)
        self._multi_screen.setFocus(Qt.OtherFocusReason)
        # 中身を替えると新しい子が最前面に来るので、重ねたボタン類を出し直す。
        for w, _bw, _g in getattr(self, "_lane_overlays", []):
            w.raise_()
        host.raise_overlays()
        # コースのボタンは「並べる難易度を選ぶ」に変わる(_on_course_button)。
        self.course_button.setText("難易度: %d本" % len(previews))
        self._course_button_css = ""
        self.course_button.setStyleSheet(self._course_button_style())
        self._fit_course_button()
        self._rebuild_multi_notes()

    def _multi_gpu(self) -> bool:
        """同時再生の帯を GPU(QOpenGLWidget)で塗るか。

        GPU 描画が入っていて、ゲーム画面が QOpenGLWidget 版のときだけ。
        ゲーム画面が別の窓(gpu_screen_window)のときは CPU 版のままにする —
        QOpenGLWidget を一度でも窓へ入れると、その窓ぜんたいの組み立てが
        GPU 経由に変わったまま戻らず、別の窓にして切った「作譜ペインとの
        綱引き」(GameScreenGLWindow の説明)を呼び戻してしまう。"""
        if not bool(self.config_data.get("gpu_render", True)):
            return False
        return not bool(getattr(self.game_screen, "native_screen_window", False))

    def _muted_band_indices(self):
        """打音を切ってある難易度が、いま何本目にいるか。"""
        muted = self._multi_muted or set()
        return [i for i, k in enumerate(self._multi_keys or [])
                if k in muted]

    def _on_multi_mute(self, index: int):
        """帯のコース記号が押された。その難易度の打音を入り切りする。"""
        keys = self._multi_keys or []
        if not (0 <= index < len(keys)):
            return
        if self._multi_muted is None:
            self._multi_muted = set()
        self._multi_muted.symmetric_difference_update({keys[index]})
        self._rebuild_multi_notes()

    def _rebuild_multi_notes(self):
        """同時再生の打音を組み立て直す。

        打音は**並べた難易度を全部鳴らす**(利用者の指定 2026-10-03)。同じ
        時刻・同じ音は1つにまとめ(merge_multi_hit_notes)、音量は1本のときの
        MULTI_HIT_GAIN 倍にする(利用者の指定 2026-11-14)。ミキサーは
        打音をサンプル単位で先に並べているので、合流した一覧を渡すだけでよい。

        コース記号を押して切ってある難易度は混ぜない(利用者の指定
        2026-10-15)。鳴らすのが1本だけになれば、その1本はふつうの大きさで
        鳴る。"""
        previews = self._multi_built or []
        keys = self._multi_keys or []
        muted = self._multi_muted or set()
        lists = []
        for i, data in enumerate(previews):
            if i < len(keys) and keys[i] in muted:
                continue
            lists.append(hit_notes_from_preview(data))
        live = len(lists)
        self._multi_notes = merge_multi_hit_notes(lists)
        self._multi_count = max(1, live)
        self._apply_hit_schedule(self._grid_offset())
        self._apply_sfx_volume()

    def _on_course_button(self):
        """レーン左上の「コース」ボタン。

        同時再生のあいだは**並べる難易度を選ぶ**(利用者の指定 2026-10-03)。
        あのモードでは「いま映しているコース」が1つに決まらないので、
        コースを順送りしても意味がない。"""
        if self.bottom_stack.currentIndex() == self.MODE_MULTI:
            self.open_multi_picker()
            return
        self.chart_preview.cycle_course()

    def open_multi_picker(self):
        """同時再生で並べる難易度を選び直す。"""
        from neotja.dialogs.multi_course_dialog import MultiCourseDialog
        courses = self.multi_entries()
        if not courses:
            return
        keys = MultiCourseDialog.ask(
            self.game_preview_window, courses,
            self.multi_keys() or self._default_multi_keys())
        if keys:
            self.set_multi_keys(keys)

    def multi_previews(self):
        """録画用に、いま並べている難易度ぶんの譜面を作り直して返す。"""
        if self.bottom_stack.currentIndex() != self.MODE_MULTI:
            return []
        return self._build_multi_previews()

    def _hit_notes(self):
        """いま鳴らすべき打音の一覧。同時再生中は難易度ぶんの合流。"""
        return self._multi_notes if self._multi_notes is not None else self._editor_notes

    def _apply_hit_schedule(self, offset):
        """打音の予定を入れ直す。鳴らす中身の選び方はここ1か所に集める。

        演奏の記録が入っている(F1 でオート OFF)あいだは空のまま。譜面が
        届くたびに組み直すと、オート OFF なのに譜面の打音が鳴り出す。"""
        if getattr(self.chart_preview, "_play_state", None) is not None:
            self.hit_sounds.set_schedule([], offset)
            return
        self.hit_sounds.set_schedule(self._hit_notes(), offset)

    def _sfx_effective(self):
        """実際に出す効果音の比率(メトロノームもこれ)。

        同時再生でも本数では割らない。以前は割っていたが(2026-10-03)、
        小さくなりすぎた。重なりは merge_multi_hit_notes でまとめ、打音の
        大きさは _hit_gain で決める(利用者の指定 2026-11-14)。"""
        return self._sfx_ratio

    def _hit_gain(self):
        """打音だけに掛ける倍率。同時再生で2本以上鳴らしているときだけ
        MULTI_HIT_GAIN、ほかは 1.0。利用者が決めた音量(_sfx_ratio)には
        手を付けないので、窓を閉じれば元の大きさに戻る。"""
        return MULTI_HIT_GAIN if self._multi_count >= 2 else 1.0

    def _apply_sfx_volume(self):
        """効果音の音量を音の出口へ当てる。"""
        if self._mixer_active and hasattr(self.audio, "set_sfx_volume"):
            self.audio.set_sfx_volume(self._sfx_effective())
            setter = getattr(self.audio, "set_hit_gain", None)
            if setter is not None:
                setter(self._hit_gain())
        self._apply_legacy_sfx_volume()

    def _on_preview_frame(self, t):
        """レーンの 120fps クロック。音声波形と作譜、両方の波形へ同じ時刻を配る。

        set_frame_cb はコールバックを1つしか持てないので、ここで束ねる。
        作譜ペインへ渡し忘れると、そちらには再生位置の線が出ず、表示も
        再生に追従しない。隠れているページの update() は no-op なので、
        見ていないモードでの追加コストは無い。"""
        self.game_waveform.set_position_smooth(t)
        # 作譜ページは音声波形ページより後に組まれるので、構築の途中で
        # 1フレーム入ってきても落ちないようにしておく。
        # **作譜ペインを追わせるのは作譜モードのときだけ。** 隠れていても
        # 位置・表示範囲・カーソルの計算は毎コマ走っていた(塗らないだけ)。
        # 作譜へ戻ったときは set_bottom_mode でその場の時刻に合わせ直す
        # (利用者の承認 2026-11-14)。
        ce = getattr(self, "chart_edit", None)
        if ce is not None and self._edit_mode_shown():
            ce.set_position_smooth(t)

    def _edit_mode_shown(self):
        """いま下のページが作譜モードか。"""
        mode = getattr(self, "MODE_EDIT", None)
        stack = getattr(self, "bottom_stack", None)
        return mode is not None and stack is not None and stack.currentIndex() == mode

    def _build_edit_page(self) -> QWidget:
        """作譜モードのページ: 音声波形と同じ見た目に、グリッドと編集カーソルを
        重ねて音符を置けるようにしたもの。配線は音声波形ページと同じで、
        キー入力と noteEdited だけが増える。"""
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(8)

        # 作譜モードの波形には「ここを DEMOSTART に」と「合成」は置かない
        # (利用者の指定 2026-10-31)。残すのは〔OFFSET調整〕だけ。
        self.chart_edit = ChartEditWaveform(
            toggle_play_cb=self._toggle_play_pause,
            show_demo=False, show_stereo=False,
            # z / c の再生速度はレーンと同じ処理へ(演奏中は変えない・
            # いま何倍かをレーンに出す、も含めて)。
            step_speed_cb=lambda d: self.chart_preview.step_speed_key(d))
        self._wire_waveform(self.chart_edit, sync_stereo=False)
        # 作譜モードの字は FOT-Seurat Pro(利用者の System から。無ければ今まで)。
        try:
            from neotja.player.difficulty import ui_family as _ui_family
            fam = _ui_family()
            if fam:
                f = page.font()
                f.setFamily(fam)
                page.setFont(f)
        except Exception:  # noqa: BLE001
            pass
        self.chart_edit.set_stereo_view(False)
        self.chart_edit.set_follow_window(self._waveform_window())
        # 作譜ペインで Alt+ホイールした幅も、音声波形と同じく次回の既定にする。
        self.chart_edit.followWindowChanged.connect(self._on_waveform_window_changed)
        # 作譜は行レイアウト(左に行の名前・上に小節番号)。7行ぶんの高さが要る
        # (利用者と決めた固定の高さ。行を広げたぶん 260 -> 300 2026-09-25)。
        self.chart_edit.setFixedHeight(300)
        self.chart_edit.set_legend_visible(
            bool(self.config_data.get("chart_edit_legend", True)))
        self.chart_edit.noteEdited.connect(self._on_note_edited)
        self.chart_edit.set_op_cb(self._on_chart_op)
        self.chart_edit._remember_cb = self._remember_setting
        # 編集カーソルと再生位置は同じもの。カーソルを動かしたら再生位置も
        # そこへ移す(再生位置が動いたときにカーソルが付いていくのは
        # 編集ペインの set_position 側)。
        self.chart_edit.cursorMoved.connect(self._on_edit_cursor_moved)
        # 選んだ音符は上のレーンでも緑の枠とコンボ番号で示す(2026-12-10)。
        self.chart_edit.selectionChanged.connect(self._sync_lane_selection)
        self.chart_edit.legendToggled.connect(self._on_legend_toggled)
        self.chart_edit.show_chara = bool(
            self.config_data.get("chart_edit_chara", True))
        self.chart_edit.charaToggled.connect(self._on_chara_toggled)
        v.addWidget(self.chart_edit)
        self._pane_layouts[self.chart_edit] = v
        v.addStretch()
        return page

    # ------------------------------------------------------------------
    # チェックポイント(エディタの行が正、プレビューは時刻で持つ)
    # ------------------------------------------------------------------
    def _take_bar_lines(self, preview_data):
        """小節の開始時刻と開始行を覚え、既知のチェックポイントを引き直す。

        譜面を編集すると小節の時刻も行も動くので、解析結果が届くたびに
        行→時刻を取り直す。行のほうを正としているのはそのため。"""
        if preview_data is None:
            return
        bars = preview_data.get("bar_times") or []
        self._bar_times_chart = [float(b[0]) for b in bars]
        self._bar_lines = [int(ln) for ln in (preview_data.get("bar_lines") or [])]
        self._apply_checkpoint_lines()

    def _line_to_audio_time(self, line):
        """その行を含む(=その行以前で一番後ろの)小節の開始時刻(音源時間)。"""
        best = None
        for t, ln in zip(self._bar_times_chart, self._bar_lines):
            if ln <= line:
                best = t
            else:
                break
        if best is None:
            return None
        return max(0.0, best - self._grid_offset())

    def _audio_time_to_line(self, t_audio):
        """音源時刻がどの小節にあたるかを見て、その小節の開始行を返す。"""
        if not self._bar_lines:
            return None
        tc = t_audio + self._grid_offset()
        best = None
        for t, ln in zip(self._bar_times_chart, self._bar_lines):
            # 小節頭ちょうどを拾いたいので、丸め誤差ぶんだけ甘く見る。
            if t <= tc + 1e-4:
                best = ln
            else:
                break
        return best

    def _apply_checkpoint_lines(self):
        """覚えている行から時刻を引き直して、レーンと波形へ配る。"""
        times = []
        for ln in sorted(self._checkpoint_lines):
            t = self._line_to_audio_time(ln)
            if t is not None:
                times.append(t)
        self.chart_preview.set_checkpoints(times)
        for wf in (self.game_waveform, self.chart_edit):
            wf.set_checkpoints(times)

    def set_checkpoint_lines(self, lines):
        """エディタ側(Alt+P など)で変わったチェックポイントを受け取る。"""
        new = {int(ln) for ln in (lines or [])}
        if new == self._checkpoint_lines:
            return
        self._checkpoint_lines = new
        self._apply_checkpoint_lines()

    def _on_preview_checkpoints(self, times):
        """レーンで P を押した。時刻を行へ直してエディタへ返す。"""
        for wf in (self.game_waveform, self.chart_edit):
            wf.set_checkpoints(times)
        lines = {ln for ln in (self._audio_time_to_line(t) for t in times)
                 if ln is not None}
        self._checkpoint_lines = lines
        if self.checkpoint_lines_cb is not None:
            self.checkpoint_lines_cb(sorted(lines))

    def _on_chara_toggled(self, on):
        """作譜モードのどんちゃんを出し入れした。次に開いたときも同じ状態。"""
        self.config_data["chart_edit_chara"] = bool(on)
        self._apply_edit_chara()
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def _apply_edit_chara(self):
        """作譜モードのあいだだけ、compact の画面にもどんちゃんを描かせる。"""
        ce = getattr(self, "chart_edit", None)
        on = (self.MODE_EDIT is not None and ce is not None
              and self.bottom_stack.currentIndex() == self.MODE_EDIT
              and bool(self.config_data.get("chart_edit_chara", True)))
        # 曲の終わりの演出も作譜モードで出す(利用者の指定 2026-12-23)。
        self.game_screen.set_end_effect_in_compact(
            self.MODE_EDIT is not None
            and self.bottom_stack.currentIndex() == self.MODE_EDIT)
        try:
            self.game_screen.set_chara_in_compact(on)
        except Exception:  # noqa: BLE001
            _log.warning("作譜モードのどんちゃんを切り替えられなかった",
                         exc_info=True)

    def _on_legend_toggled(self, on):
        """H キーで凡例を出し入れした。次に開いたときも同じ状態にする。"""
        self.config_data["chart_edit_legend"] = bool(on)
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def _on_note_edited(self, m_index, slot, grid, char):
        """編集ペインで音符が置かれた。テキストへの書き戻しは MainWindow の
        担当(エディタと Undo を持っているのは向こう)なので、そのまま渡す。"""
        if self._read_only:
            return
        if self.note_edit_cb is not None:
            self.note_edit_cb(m_index, slot, grid, char)

    def _remember_setting(self, key, value):
        """作譜ペインで変えた設定を、本体の設定に書いて保存する。"""
        self.config_data[key] = value
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def _on_chart_op(self, op):
        """編集ペインの操作を MainWindow へ渡し、結果(暫定表示用)を返す。"""
        if self.chart_op_cb is None:
            return None
        if self._read_only and not str(op.get("kind", "")).startswith("peek"):
            return None
        res = self.chart_op_cb(op)
        if op.get("kind") == "peek_command":
            # 入力欄の初期値: その位置で今効いている BPM / HS。レーンが持って
            # いる変化点は **譜面時刻** なので、音源時刻へ OFFSET を足して引く。
            import bisect as _bisect
            res = dict(res or {})
            t = float(op.get("time", 0.0)) + float(getattr(self.chart_edit, "offset", 0.0) or 0.0)
            try:
                if op.get("name") == "BPMCHANGE":
                    res["default"] = float(self.chart_preview.bpm_at(t))
                else:
                    res["default"] = float(self.chart_preview.scroll_at(t))
            except Exception:  # noqa: BLE001
                res.setdefault("default", None)
        return res

    def _build_title_page(self) -> QWidget:
        """非表示モードのページ: 情報カードは出さず、曲名とサブタイトルだけを
        中央に表示する。今どの譜面を見ているかは常に分かるようにするため。
        ラベルは _sync_title_page() で情報バーと同じ内容に同期する。"""
        page = QWidget()
        v = QVBoxLayout(page)
        # 情報モードと同じく上寄せ(以前は上下 addStretch で中央寄せだった)。
        # マージンも情報バー(10,8)に合わせ、曲名・サブタイトルの位置を揃える。
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(2)
        self._tp_title = QLabel("-")
        self._tp_title.setAlignment(Qt.AlignCenter)
        f = self._tp_title.font()
        f.setBold(True)
        f.setPointSize(13)
        self._tp_title.setFont(f)
        v.addWidget(self._tp_title)
        self._tp_subtitle = QLabel("")
        self._tp_subtitle.setAlignment(Qt.AlignCenter)
        self._tp_subtitle.setStyleSheet(f"color: {_DARK['fg_dim']};")
        v.addWidget(self._tp_subtitle)
        v.addStretch()
        return page

    def _sync_title_page(self, title: str, subtitle: str):
        """非表示ページの曲名・サブタイトルを情報バーと同じ値に更新する。"""
        self._tp_title.setText(title or "(無題)")
        self._tp_subtitle.setText(subtitle or "")
        self._tp_subtitle.setVisible(bool(subtitle))

    def _build_speed_row(self) -> QWidget:
        """下の段: 時刻 / 譜面つきシークバー / 曲の長さ / 速度 / ヘッダ / キー。

        利用者の要望 2026-11-07「再生速度の欄を削って、ここにシークバーが
        あるといいかも。シークバーの右に再生速度 x1 / ヘッダ / キーで」。
        速度はスライダーをやめて**押すたび循環するボタン**にした
        (×1 → ×0.75 → ×0.5 → ×0.25 → ×1)。

        作譜モード専用ではなく、下部パネルのどのモードでも常に見えるよう、
        モードスタックの外に置く。"""
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(10, 4, 10, 8)
        h.setSpacing(8)
        if self._embedded:
            # 統合画面の ▶(再生/一時停止)と ■(停止)。文字のボタンは
            # 右下から消して、シークバーの左へ記号で置く(利用者の指定
            # 2026-11-11)。フォーカスは取らない — Space はレーンのまま。
            self.btn_play = QPushButton("▶")
            # 止まっているあいだはガラス、再生中だけアクセント色
            # (_on_playing_changed)。右下の段のメトロノーム・打音と同じ約束。
            self.btn_play.setFocusPolicy(Qt.NoFocus)
            self.btn_play.setFixedWidth(36)
            self.btn_play.setToolTip("再生 / 一時停止(Space)")
            self.btn_play.clicked.connect(self._toggle_play_pause)
            self.btn_stop = QPushButton("■")
            self.btn_stop.setFocusPolicy(Qt.NoFocus)
            self.btn_stop.setFixedWidth(36)
            self.btn_stop.setToolTip("停止(頭へ戻る)")
            self.btn_stop.clicked.connect(self._on_stop)
            # 記号は字より小さく見えるので、少し大きい字で。倍率を下げても
            # 読めるように px で持つ(UiScaler は px の字を倍率で縮める)。
            for b in (self.btn_play, self.btn_stop):
                f = b.font()
                f.setPixelSize(15)
                b.setFont(f)
            h.addWidget(self.btn_play)
            h.addWidget(self.btn_stop)
            # 右下の段(main_window._bottom_css)と同じガラスのボタン。この窓
            # (GamePreviewWindow)はテーマに関わらず暗い地なので、色は暗い
            # テーマの数字で固定し、テーマ替えでも当て直さない。
            g = theme.glass_colors(theme.THEMES["dark"])
            grad = ("qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 %s, stop:1 %s)"
                    % (g["primary_top"].name(), g["primary_bottom"].name()))
            row.setStyleSheet(
                "QPushButton { background-color: %s; color: %s; border: 1px solid %s;"
                " border-radius: 6px; padding: 5px 4px; }"
                "QPushButton:hover { background-color: %s; }"
                "QPushButton:disabled { color: %s; }"
                "QPushButton#accentButton { background-color: %s; color: %s;"
                " border: 1px solid %s; font-weight: bold; }"
                % (theme.rgba(g["btn_fill"]), theme.THEMES["dark"]["fg"],
                   theme.rgba(g["btn_border"]), theme.rgba(g["btn_fill_hover"]),
                   theme.THEMES["dark"]["fg_dim"], grad, g["primary_fg"].name(),
                   theme.rgba(g["primary_border"])))
        self.lbl_mm_now = QLabel("0:00.000")
        self.lbl_mm_now.setFocusPolicy(Qt.NoFocus)
        h.addWidget(self.lbl_mm_now)
        from neotja.minimap_widget import ChartMinimap
        self.minimap = ChartMinimap()
        self.minimap.seekRequested.connect(self._on_minimap_seek)
        h.addWidget(self.minimap, 1)
        self.lbl_mm_all = QLabel("0:00.000")
        self.lbl_mm_all.setFocusPolicy(Qt.NoFocus)
        h.addWidget(self.lbl_mm_all)
        if self._embedded:
            # プレビューを別の窓へ出す(利用者の希望 2026-12-20)。
            self.btn_popout = QPushButton()
            self.btn_popout.setFocusPolicy(Qt.NoFocus)
            self.btn_popout.setFixedWidth(36)
            self.btn_popout.clicked.connect(
                lambda: self.popout_cb and self.popout_cb())
            self.sync_popout_button(False)
            h.addWidget(self.btn_popout)
        # 速度は**値の持ち主をスライダーのまま**にして、見た目だけボタンへ
        # 差し替える。キーからの set_playback_speed や設定の復元が、今まで
        # どおりスライダー1つを動かすだけで済む。
        self.speed_slider = _ClickOnlySlider(Qt.Horizontal)
        # スライダーの値 = SPEED_STEPS の番号。倍率(%)を直に持たせると
        # つまみが段階の間で止まってしまうので、段階そのものをレンジにする。
        # ミキサーは read_pos の増分が変わるだけでピッチも変化する(仕様)。
        self.speed_slider.setRange(0, len(SPEED_STEPS) - 1)
        self.speed_slider.setSingleStep(1)
        self.speed_slider.setPageStep(1)
        # 目盛りを出して「4 段階しかない」ことを見て分かるようにする。
        self.speed_slider.setTickPosition(QSlider.TicksBelow)
        self.speed_slider.setTickInterval(1)
        self.speed_slider.setValue(snap_speed_index(SPEED_DEFAULT))
        # Space/Tab/Z/C をレーンに残すためスライダーはフォーカスを取らない。
        self.speed_slider.setFocusPolicy(Qt.NoFocus)
        self.speed_slider.valueChanged.connect(self._on_speed_slider_changed)
        self.speed_slider.setVisible(False)      # 値の持ち主。表には出さない
        self.btn_speed = QPushButton("×%.2f" % SPEED_DEFAULT)
        self.btn_speed.setFocusPolicy(Qt.NoFocus)
        self.btn_speed.setToolTip(
            "再生速度。押すたび ×1 → ×0.75 → ×0.5 → ×0.25 → ×1 と回ります。")
        self.btn_speed.clicked.connect(self._cycle_speed)
        h.addWidget(self.btn_speed)
        # 譜面のヘッダ(曲名・BPM・OFFSET など)を直す窓。どのモードでも
        # 見える所に置く(利用者の指定 2026-10-31)。
        # 作譜のキー一覧。押せば出る所が無いと、何を押せば音符が置けるか
        # 分からなかった(利用者の指定 2026-10-31)。
        self.btn_keys = QPushButton("キー")
        self.btn_keys.setFocusPolicy(Qt.NoFocus)
        self.btn_keys.setToolTip("作譜のキー一覧を出します。出したまま試せます。")
        self.btn_keys.clicked.connect(self._on_key_help)
        self.btn_header = QPushButton("ヘッダ…")
        self.btn_header.setFocusPolicy(Qt.NoFocus)
        self.btn_header.setToolTip(
            "曲名・BPM・OFFSET などの譜面のヘッダを直します。")
        self.btn_header.clicked.connect(self._on_header_edit)
        # 並びは利用者の指定 2026-11-07「シークバーの右に再生速度 x1 /
        # ヘッダ / キーで」。
        h.addWidget(self.btn_header)
        h.addWidget(self.btn_keys)
        if self._embedded:
            # 統合画面では速度は右下の設定欄(再生速度)、ヘッダは欄そのもの、
            # キー一覧はメニューから。シークバーに幅を全部使わせる。
            for b in (self.btn_speed, self.btn_header, self.btn_keys):
                b.hide()
        return row

    #: 「別の窓へ出す / 戻す」を押したときの行き先(MainWindow が差す)。
    popout_cb = None
    btn_popout = None

    def sync_popout_button(self, popped):
        b = self.btn_popout
        if b is None:
            return
        # 字の矢印は書体によって潰れて読めないので、絵で描く。
        from neotja.preview_popout import popout_icon
        b.setIcon(popout_icon(popped, theme.THEMES["dark"]["fg"]))
        b.setToolTip("プレビューを元の場所へ戻す" if popped else
                     "プレビューを別の窓に出す\n"
                     "(出した窓で F11 を押すと、ゲーム画面だけになります)")

    #: モード切替を止めているか(切り離した窓の「絵だけ」のあいだ)。
    _mode_locked = False

    def set_mode_locked(self, on):
        self._mode_locked = bool(on)

    def demostart_here(self):
        """「現在位置を DEMOSTART に」(統合画面)。

        波形のボタン(_on_demostart_requested)と同じく**音源の時計**の秒を
        書く。再生位置は助走ぶん進んだ値なので、助走を引いて音源の頭を
        0 にする(時刻の表示 _fmt_time(ms - lead) と同じ直し方)。"""
        if self.demostart_cb is None or self._read_only:
            return
        sec = self.audio.position() / 1000.0 - self._lead_sec
        sec = max(0.0, float(sec or 0.0))
        self.demostart_cb("%.3f" % sec)
        self.set_demostart(sec)
        self.status_label.setText("DEMOSTART を %.3f 秒にしました。" % sec)

    def _cycle_speed(self):
        """押すたび ×1 → ×0.75 → ×0.5 → ×0.25 → ×1(利用者の指定
        2026-11-07)。SPEED_STEPS は小さい順なので、1つ**下げて**回す。"""
        i = self.speed_slider.value()
        self.speed_slider.setValue((i - 1) % len(SPEED_STEPS))

    def _push_minimap_chart(self):
        """シークバー(曲まるごとの帯)へ、いまの譜面を渡す。"""
        mm = getattr(self, "minimap", None)
        if mm is None:
            return
        mm.set_chart(self._preview_notes, self._preview_spans,
                     self._grid_offset(), self.duration_seconds())

    def _on_minimap_seek(self, seconds):
        """シークバーを押した/引いた。**助走こみの音源の時刻**で来る。"""
        self._seek_padded(seconds)

    def _sync_minimap(self, ms=None):
        """シークバーの赤い線と「いま見えている範囲」を合わせる。

        再生中の間引きは呼ぶ側(_on_position_changed の RASTER_UI_PLAY_SEC)で
        まとめてやる。曲ぜんたいを1本に詰めているので 1px 動くのに 0.1 秒前後
        かかり、GL 画面の隣での塗り直しは高い(利用者の報告 2026-11-07「重い」)。
        ここで別に間引くと、再生中のシークで最後の位置を取りこぼす。"""
        mm = getattr(self, "minimap", None)
        if mm is None:
            return
        if ms is not None:
            mm.set_position(ms / 1000.0)
            lead_ms = int(self._lead_sec * 1000)
            self.lbl_mm_now.setText(_fmt_time(ms - lead_ms))
            self.lbl_mm_all.setText(_fmt_time(self._song_ms()))
        ce = getattr(self, "chart_edit", None)
        if ce is not None and self.bottom_stack.currentIndex() == self.MODE_EDIT:
            try:
                span = ce._visible_span()
            except Exception:  # noqa: BLE001
                span = 0.0
            if span > 0:
                mm.set_view(ce.view_start, ce.view_start + span)
            else:
                mm.set_view(None, None)
        else:
            mm.set_view(None, None)

    #: キー一覧の窓(1つだけ作って使い回す)。
    _key_help = None

    def _on_key_help(self):
        from neotja.dialogs.key_help import KeyHelpWindow
        if self._key_help is None:
            self._key_help = KeyHelpWindow(self.game_preview_window)
        self._key_help.show_near(self.game_preview_window)

    def _on_header_edit(self):
        if self._read_only:
            return
        if self.header_edit_cb is not None:
            self.header_edit_cb()

    def refresh_theme(self):
        """Called after apply_theme(): repaints the parts that don't restyle
        themselves from the app-level QSS."""
        self.info_bar.refresh_theme()
        self.game_screen.update()
        for wf in self._waveforms():
            wf.refresh_theme()

    def _lane_button(self, text, width, tooltip):
        """レーンの上に浮かせる小さなボタン。フォーカスを取らないので、
        押したあとも Space/Tab/PgUp/PgDn はレーンに効いたまま。"""
        # 画面(GameScreenWidget)の子にする。レーンの子にすると本家レイアウトでは
        # レーンが x=333 から始まるぶんだけボタンが右へずれてしまう。
        # 親はゲーム画面ではなく ScaledHost。表示倍率を下げると ScaledHost は
        # 中身(ゲーム画面)を子ごと縮小して描くので、ゲーム画面の子にすると
        # ボタンまで小さくなって押しにくくなる。入れ物の側に置けば、絵だけが
        # 縮んでボタンは原寸のまま残る(下の速度スライダーと同じ扱い)。
        host = self.game_preview_window.scaled_host
        b = QPushButton(text, host)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip(tooltip)
        # 寸法と文字の大きさも固定して、フォント設定にも引きずられないようにする。
        b.setFixedSize(width, LANE_BUTTON_H)
        f = b.font()
        f.setPixelSize(LANE_BUTTON_FONT_PX)
        b.setFont(f)
        b.raise_()          # 等倍のときは中身が子として乗るので、その上へ
        return b

    # ------------------------------------------------------------------
    # ギミックを見る刻み(60fps / 120fps)
    # ------------------------------------------------------------------
    # 中身の切り替えはレーン側の _sim_fps だけ(chart_preview_widget の
    # _strobe_time / _view_time)。どちらを選んでも、描く時刻は TNDE と同じく
    # ミリ秒の整数で読む。
    # 設定にも書き戻すので、次に開いたときも同じ見かたで始まる。
    # 同時再生・録画のレーンは作るときに設定を読むので、それも同じになる。

    def _load_sim_fps_choice(self):
        # 昔の MAX(0)や一覧に無い値は 120 として読む(利用者の指定 2026-11-15)。
        want = normalize_sim_fps(self.config_data.get("preview_sim_fps", SIM_FPS_DEFAULT))
        i = self.sim_fps_combo.findData(want)
        self.sim_fps_combo.blockSignals(True)
        self.sim_fps_combo.setCurrentIndex(max(0, i))
        self.sim_fps_combo.blockSignals(False)
        self._apply_sim_fps(want, save=False)

    def _apply_sim_fps(self, fps: int, save: bool = True):
        fps = normalize_sim_fps(fps)
        cp = self.chart_preview
        cp._strobe_snap = True
        cp._sim_fps = fps
        cp.update()
        # 同時再生の帯は、それぞれ自分のレーンを持っている。開いたまま
        # 切り替えたときも同じ刻みにそろえる。
        ms = self._multi_screen
        for s in (getattr(ms, "_screens", None) or []):
            lane = getattr(s, "chart_preview", None)
            if lane is not None:
                lane._strobe_snap = True
                lane._sim_fps = fps
        if not save:
            return
        self.config_data["preview_strobe_snap"] = True
        self.config_data["preview_sim_fps"] = fps
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def _on_sim_fps_changed(self, _index):
        self._apply_sim_fps(int(self.sim_fps_combo.currentData()))

    def _update_fps_label(self, from_play=False):
        """出ているコマ数を数え直して表示する。

        前回からの「描けた回数の差」を「経過時間」で割るだけ。タイマーが
        遅れて呼ばれても経過時間の方も伸びるので、値は狂わない。

        再生中は自分のタイマーでは書かない。_on_position_changed が時刻や
        シークバーと**同じ回に**呼ぶ(from_play)。別の間合いで書くと、それだけ
        で1回ぶん窓ぜんたいの合成が増える(RASTER_UI_PLAY_SEC を参照)。"""
        playing = self.audio.is_playing()
        if not from_play and playing:
            return
        now = _time.perf_counter()
        src, frames = self._fps_source()
        prev_t, prev_f, prev_src = self._fps_prev
        dt = now - prev_t
        self._fps_prev = (now, frames, src)
        # 数える相手が替わった(モードを切り替えた)回は差が意味を持たない。
        if dt <= 0 or src is not prev_src:
            return
        fps = (frames - prev_f) / dt
        # 止まっているときは 0 ではなく「-」。0fps と書くと不具合に見えるが、
        # 実際は描く必要が無いだけなので。
        # 止めているあいだは塗り直しを間引いている(GameScreen._tick_hud)ので、
        # 数えた値を出すと重いように見えてしまう。
        text = "-- fps" if fps < 0.5 or not playing else "%.0f fps" % fps
        # 同じ数字なら触らない(QLabel は同じ文字でも書けば塗り直しの合図を出す
        # ことがある。塗り直しは窓ぜんたいの合成になる)。
        if text != self.fps_label.text():
            self.fps_label.setText(text)

    def _fps_source(self):
        """fps を数える相手と、その塗った回数 (相手, 回数)。

        同時再生のあいだはレーンが塗られないので、帯の束のほうを数える
        (数えないと「-- fps」のままになる)。"""
        ms = self._multi_screen
        if (ms is not None and self.bottom_stack.currentIndex() == self.MODE_MULTI
                and self.game_preview_window.scaled_host.content() is ms):
            return ms, ms.frames_painted
        cp = self.chart_preview
        return cp, cp.frames_painted

    def _on_record_clicked(self):
        if self.record_cb:
            self.record_cb()

    #: 最後に出したコースの表示(同時再生から戻るときに書き戻す)。
    _course_label_last = (None, None)

    #: いま映しているコースが変わったとき(label, color)で呼ぶ。統合画面の
    #: 右下にある「コース」ボタンと難易度カードを合わせるために main_window
    #: が差す。
    course_label_cb = None

    #: _game_grid_clicks を作った元 (bar_times, bpm_changes)。
    _game_grid_src = None

    def _set_lane_course_label(self, label, color):
        """レーン上のコースボタンの表示を、いま映しているコースに合わせる。
        情報バーのコースボタンと同じ内容(あちらは情報モードでしか見えない)。"""
        self._course_label_last = (label, color)
        if self.course_label_cb is not None:
            self.course_label_cb(label, color)
        if self.bottom_stack.currentIndex() == self.MODE_MULTI:
            return          # 同時再生中は「難易度を選ぶ」のまま
        self.course_button.setText(f"コース: {label or '-'}")
        if color:
            self._course_button_css = f"color: {color}; font-weight: bold;"
            # 同じ指定を当て直すだけでも、スタイルの組み直しで 1回 16ms
            # かかっていた(解析を貼るたびに呼ばれる。実測 2026-11-14)。
            css = self._course_button_style()
            if self.course_button.styleSheet() != css:
                self.course_button.setStyleSheet(css)
        self._fit_course_button()

    #: コースボタンの色の指定(倍率を当て直すときに残すため)。
    _course_button_css = ""

    def _course_button_style(self):
        """コースボタンに当てる指定。色と、縮小表示のときの余白 0 をまとめる。

        裸の「color: …;」と「QPushButton { … }」をつなげて書くと、全体が
        読めない指定として捨てられる(縮小表示で字の上下が欠けていた)。"""
        css = self._course_button_css
        if getattr(self, "_lane_scale", 1.0) < 0.999:
            css += " padding: 0px;"
        return "QPushButton { %s }" % css if css else ""

    #: 統合画面でモード切替ボタンに出す名前。内部の名前(_mode_names)は
    #: 設定の保存にも使うので変えず、見せる字だけ替える。
    MODE_DISPLAY = {"通常再生": "演奏モード", "軽量": "軽量モード",
                    "同時再生": "同時再生モード", "作譜": "作譜モード",
                    "DAW": "DAWモード"}

    def _mode_display_name(self, name):
        if self._embedded:
            return self.MODE_DISPLAY.get(name, name)
        return name

    #: レーンの上の小物へ最後に当てた倍率(_scale_lane_overlays)。
    _lane_scale = 1.0
    #: Player: 絵だけの表示でも fps を出す(set_view_fps)。既定 OFF。
    _view_fps = False

    # ------------------------------------------------------------------
    # 数字だけの表示(Player の詳細モード。Editor は使わない)
    #: value_readout.ValueReadout。set_value_readout(True) で初めて作る。
    _value_readout = None
    _value_readout_timer = None
    #: 位置を見に行く間合い(ms)。値が変わったときだけ塗り直す。
    VALUE_READOUT_MS = 50
    #: 右上の隅からの余白(原寸 px)。
    VALUE_READOUT_MARGIN = 8

    def set_value_readout(self, on: bool):
        """ゲーム画面の右上(作譜モードの命令パネルの場所)に、BPM・拍子・
        SCROLL・見た目BPM の枠を出す。値は作譜モードの命令パネルと同じく、
        カーソル(=再生位置)の所で効いている値。押せるものは無い。"""
        on = bool(on)
        rd = self._value_readout
        if not on:
            if self._value_readout_timer is not None:
                self._value_readout_timer.stop()
            if rd is not None:
                rd.hide()
            return
        host = self.game_preview_window.scaled_host
        if rd is None:
            from neotja.value_readout import ValueReadout
            rd = ValueReadout(host)
            self._value_readout = rd
            t = QTimer(self)
            t.setInterval(self.VALUE_READOUT_MS)
            t.timeout.connect(self._tick_value_readout)
            self._value_readout_timer = t
        rd.texts = rd.EMPTY                 # 出した最初の値では光らせない
        self._tick_value_readout()
        rd.show()
        rd.raise_()
        if hasattr(host, "raise_overlays"):
            host.raise_overlays()
        self._value_readout_timer.start()

    def value_readout(self):
        return self._value_readout

    def _value_readout_values(self):
        """(BPM, HS, 拍子 "n/d")。_sync_command_panel と同じ時刻で引く。"""
        ce = getattr(self, "chart_edit", None)
        bpm = scroll = measure = None
        try:
            offset = float(getattr(ce, "offset", 0.0) or 0.0) if ce is not None else 0.0
            t = (ce.cursor_time() if ce is not None else 0.0) + offset
        except Exception:  # noqa: BLE001
            return None, None, None
        try:
            bpm = float(self.chart_preview.bpm_at(t))
        except Exception:  # noqa: BLE001
            pass
        try:
            scroll = float(self.chart_preview.scroll_at(t))
        except Exception:  # noqa: BLE001
            pass
        try:
            import bisect as _bisect
            mc, mt = self._measure_times_of()
            if mc:
                j = max(0, _bisect.bisect_right(mt, t) - 1)
                measure = fmt_meter(mc[j][1], mc[j][2])
        except Exception:  # noqa: BLE001
            pass
        return bpm, scroll, measure

    def _tick_value_readout(self):
        rd = self._value_readout
        if rd is None:
            return
        host = self.game_preview_window.scaled_host
        scale = host.scale() if hasattr(host, "scale") else 1.0
        rd.set_ui_scale(scale)
        # 値で枠の幅が変わることがあるので、先に入れてから置く。
        bpm, scroll, measure = self._value_readout_values()
        rd.set_values(bpm, scroll, measure)
        # 右上の隅へ寄せる(利用者の指定 2026-11-19「右上に寄せて」)。
        m = int(round(self.VALUE_READOUT_MARGIN * scale))
        y = max(0, min(m, host.height() - rd.height()))
        x = max(0, host.width() - rd.width() - m)
        if rd.pos().x() != x or rd.pos().y() != y:
            rd.move(x, y)

    def set_view_fps(self, on: bool):
        """絵だけの表示(set_view_only)のあいだも実測 fps を左上に出す。
        Player の詳細モード・設定「FPS表示」用。Editor は呼ばない。"""
        on = bool(on)
        lbl = self.fps_label
        if on and not self._view_fps:
            # 絵の上に直に置くので、Editor の内蔵画面と同じ読みやすい作り
            # (濃い下地に緑の太字)にする。外したら元へ戻す。
            self._fps_style_saved = (lbl.styleSheet(), lbl.font().bold())
            f = lbl.font()
            f.setBold(True)
            lbl.setFont(f)
            self._view_fps_css = (
                # Player の小さな字と同じ #93a3bf、下地は濃紺(緑はやめた 2026-11-19)。
                "color: #93a3bf; background: rgba(12,24,44,200); border: none; border-radius: 3px;"
                " font-family: \"%s\"; font-weight: bold;"
                % (self.VIEW_FPS_FAMILY,))
            self._view_fps_pt = None
            lbl.setStyleSheet(self._view_fps_css)
        elif not on and self._view_fps:
            css, bold = getattr(self, "_fps_style_saved", (lbl.styleSheet(), lbl.font().bold()))
            f = lbl.font()
            f.setBold(bold)
            lbl.setFont(f)
            lbl.setStyleSheet(css)
        self._view_fps = on
        host = self.game_preview_window.scaled_host
        if on and not getattr(self, "_view_fps_filter", None):
            # 画面の大きさが変わったら(倍率・GPU の画面の取り直し・詳細
            # モードの出し入れ)、どの道で変わっても字の大きさを当て直す。
            self._view_fps_filter = _ResizeWatcher(host, self._fit_view_fps)
        self._scale_lane_overlays(self._lane_scale)
        gpw = self.game_preview_window
        gpw.set_view_extra(self.fps_label if self._view_fps else None)

    #: Player の fps 表示の大きさ。ゲーム画面の幅 VIEW_FPS_BASE_W のときの
    #: 箱(幅・高さ)・字・左上の余白(px)。画面の幅に比例させる
    #: (利用者の指定 2026-11-19「FPSの表記の文字の大きさの比率を固定」)。
    VIEW_FPS_BASE_W = 1280.0
    #: 字は2倍にした(利用者の指定 2026-11-19「FPSも2倍でよい」)。箱は字に
    #: 合わせて詰める(同日「文字の大きさそのままで枠を小さく」): 見本の字
    #: VIEW_FPS_SAMPLE の幅・字の高さに、余白 VIEW_FPS_PAD を足しただけ。
    VIEW_FPS_FONT_PX = 24.0
    #: 太字がはっきり出る書体(Yu Gothic UI の Bold は細く見えて「太字に」と
    #: 言われた 2026-11-19)。無ければ Qt が次の書体へ落とす。
    VIEW_FPS_FAMILY = "Meiryo UI"
    VIEW_FPS_SAMPLE = "0000 fps"
    VIEW_FPS_PAD = (6.0, 1.0)
    VIEW_FPS_MARGIN = (16.0, 12.0)
    _view_fps_box = None

    def view_fps_base_box(self):
        """画面の幅が VIEW_FPS_BASE_W のときの箱の大きさ(太字の字で測る)。"""
        if self._view_fps_box is None:
            from PySide6.QtGui import QFont, QFontMetricsF
            f = QFont(self.VIEW_FPS_FAMILY)
            f.setPixelSize(int(self.VIEW_FPS_FONT_PX))
            f.setBold(True)
            fm = QFontMetricsF(f)
            px_, py_ = self.VIEW_FPS_PAD
            self._view_fps_box = (fm.horizontalAdvance(self.VIEW_FPS_SAMPLE) + 2 * px_,
                                  fm.height() + 2 * py_)
        return self._view_fps_box

    def view_fps_ratio(self):
        """いまの画面の幅 / VIEW_FPS_BASE_W(fps 表示の倍率)。"""
        w = self.game_preview_window.scaled_host.width()
        return max(1, w) / self.VIEW_FPS_BASE_W

    def _fit_view_fps(self):
        """Player の fps 表示を、ゲーム画面の幅に対して決まった比で置く。
        字は小数の大きさ(pt)で当てるので、整数への丸めで比がずれない。
        CPU・GPU どちらの画面でも入れ物(ScaledHost)の幅は見えている絵の
        幅なので、同じ式で足りる。"""
        if not self._view_fps:
            return
        lbl = self.fps_label
        k = self.view_fps_ratio()
        bw, bh = self.view_fps_base_box()
        mx, my = self.VIEW_FPS_MARGIN
        size = (max(1, round(bw * k)), max(1, round(bh * k)))
        if (lbl.width(), lbl.height()) != size:
            lbl.setFixedSize(*size)
        dpi = float(lbl.logicalDpiY() or 96)
        pt = round(max(1.0, self.VIEW_FPS_FONT_PX * k * 72.0 / dpi), 3)
        if pt != getattr(self, "_view_fps_pt", None):
            # **字の大きさは自分の QSS に書く。** Player の画面(PlayerHost)
            # の QSS「QWidget { font-size: 13px }」(StartScreen._qss)が子へ
            # 効くので、setFont だけでは 13px のまま動かなかった(Player を
            # 実際に開いた窓で確認)。
            self._view_fps_pt = pt
            lbl.setStyleSheet("%s font-size: %.3fpt;" % (
                getattr(self, "_view_fps_css", ""), pt))
        pos = (round(mx * k), round(my * k))
        if (lbl.x(), lbl.y()) != pos:
            lbl.move(*pos)

    def _lane_text_w(self, text):
        """レーンのボタンに text を入れるのに要る幅(原寸)。"""
        from PySide6.QtGui import QFont, QFontMetrics
        f = QFont(self.font())
        f.setPixelSize(LANE_BUTTON_FONT_PX)
        f.setBold(True)         # コース名は太字で出す
        return QFontMetrics(f).horizontalAdvance(text) + 24

    def _fit_course_button(self):
        """コースボタンの幅を字に合わせて並べ直す(統合画面だけ)。
        固定幅だと「コース: むずかしい」のような長い名前が切れる。"""
        if not self._embedded:
            return
        items = getattr(self, "_lane_overlays", None)
        if not items:
            return
        w = max(96, self._lane_text_w(self.course_button.text()))
        self._lane_overlays = [(wd, w if wd is self.course_button else bw, g)
                               for wd, bw, g in items]
        self._scale_lane_overlays(self._lane_scale)

    # 25% は小さすぎて譜面が読めないので廃止した。
    ZOOM_STEPS = (100, 75, 50)

    #: 音声波形・作譜の表示幅の既定(秒)。6 秒から Alt+ホイールで5段階拡大した
    #: 値(6 ÷ 1.25^5)。利用者が作譜で使っている倍率を既定にした。ホイールの
    #: 刻み(1.25倍)の上に乗る値にしておくと、戻したときに端数が出ない。
    WAVEFORM_WINDOW_DEFAULT = 6.0 / (1.25 ** 5)

    def _waveform_window(self) -> float:
        """音声波形モードの表示幅(秒)。設定に無ければ WAVEFORM_WINDOW_DEFAULT。

        壊れた値(0 や文字列)が入っていても起動できるように、ここで範囲へ
        押し込む。下限は波形の FOLLOW_WINDOW_MIN。上限は曲の長さで決まるが、
        起動時は音声がまだ無いので、ここでは WAVEFORM_WINDOW_SANE_MAX で
        壊れた値だけを弾く(保存した長い窓を 60 秒へ縮めない)。"""
        default = self.WAVEFORM_WINDOW_DEFAULT
        try:
            v = float(self.config_data.get("waveform_window", default))
        except (TypeError, ValueError):
            return default
        if v != v or v <= 0:          # NaN / 0 / 負
            return default
        return max(WaveformWidget.FOLLOW_WINDOW_MIN,
                   min(v, self.WAVEFORM_WINDOW_SANE_MAX))

    #: 保存された表示幅の上限(秒)。壊れた巨大値だけを弾くための値。
    WAVEFORM_WINDOW_SANE_MAX = 3600.0

    def _on_waveform_window_changed(self, seconds: float):
        """表示幅が変わったので次回の既定にする。

        set_follow_window を呼び直しているのは、こちらが「既定値」も
        更新するため(reset_zoom の戻り先がここで決まる)。呼ばないと、
        戻す操作で前回の起動時の幅に戻ってしまう。"""
        seconds = max(WaveformWidget.FOLLOW_WINDOW_MIN,
                      min(float(seconds), self.WAVEFORM_WINDOW_SANE_MAX))
        self.game_waveform.set_follow_window(seconds)
        # 作譜ペインも同じ幅にそろえる(どちらで変えても次回の既定になる)。
        ce = getattr(self, "chart_edit", None)
        if ce is not None:
            ce.set_follow_window(seconds)
            ce.set_position(ce.position_sec)
        if self.config_data.get("waveform_window") == seconds:
            return
        self.config_data["waveform_window"] = seconds
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def cycle_zoom(self):
        """表示倍率を 100 -> 75 -> 50 -> 100 と回す。"""
        cur = int(round(self.game_preview_window.scaled_host.scale() * 100))
        try:
            i = self.ZOOM_STEPS.index(cur)
        except ValueError:
            i = 0
        self.set_zoom(self.ZOOM_STEPS[(i + 1) % len(self.ZOOM_STEPS)])

    def apply_preview_scale(self, s: float):
        """表示倍率 s を**窓の中身ぜんぶ**へ当てる(設定には保存しない)。

        ゲーム画面(ScaledHost)・下部パネル(作譜ペイン/波形/速度バー)・
        レーンの上のボタン類・命令パネルを、ひとつの倍率でそろえる。
        表示倍率ボタン(100/75/50%)と全画面の拡大が同じ道を通るようにして、
        「ものによって伸び方が違う」をなくす(利用者の指摘 2026-10-05:
        「今の状態はウィンドウ状態から色々大きさも配置も違う」)。

        窓の大きさの取り直し(refit)はここではしない — 全画面のあいだは
        固定サイズを入れてはいけないので、呼ぶ側で決める。"""
        # ペインはいったん下部パネルへ戻してから縮める。UiScaler は下部パネルの
        # 中を見て原寸を覚えるので、画面の中に居るままだと縮め残しが出る。
        # 付け替えるとキーの受け先が外れるので、持っていたら返す。
        focus = QApplication.focusWidget()
        pane = self._return_pane()
        self.game_preview_window.scaled_host.set_scale(s)
        self._apply_bottom_scale(s)
        if pane is not None:
            self._update_pane_host()
            self.game_preview_window.scaled_host.refit()
            if (focus is not None and focus.isVisible()
                    and (focus is pane or pane.isAncestorOf(focus))):
                focus.setFocus(Qt.OtherFocusReason)
        self._scale_lane_overlays(s)
        # 命令パネルも置き直す。ここを呼ばないと、モードを切り替えるまで
        # 前の倍率の大きさのまま残って画面からはみ出す(利用者の報告
        # 2026-10-03: 75% にしたら右が切れたまま)。
        # 窓を開いていないと isVisible() は False なので、モードで見る。
        if (self.command_panel is not None and self.MODE_EDIT is not None
                and self.bottom_stack.currentIndex() == self.MODE_EDIT):
            self._place_command_panel(True)

    def set_zoom(self, percent: int, save: bool = True):
        """表示倍率(%)を適用する。ボタンの表示と窓の大きさも取り直す。"""
        percent = int(percent) if int(percent) in self.ZOOM_STEPS else 100
        self.apply_preview_scale(percent / 100.0)
        self.game_preview_window.refit()
        self.zoom_button.setText(f"表示: {percent}%")
        if save and self.config_data.get("preview_zoom") != percent:
            self.config_data["preview_zoom"] = percent
            if self.save_settings_cb is not None:
                self.save_settings_cb()

    # ------------------------------------------------------------------
    # 読むだけ(Player の詳細モード)
    # ------------------------------------------------------------------
    #: 読むだけか。**既定は書ける**(Editor は呼ばない)。
    _read_only = False

    def set_read_only(self, on: bool):
        """譜面・ヘッダを変える道を全部ふさぐ。見る・再生・シーク・速度・
        表示の切り替えは残す。Player の PreviewDock が使う。

          作譜ペイン・波形 … set_read_only(音符・命令・選択・貼り付け・
                              右クリック・OFFSET調整・DEMOSTART)
          命令パネル       … 出さない(命令の追加・変更・戻す/進む)
          下の段のボタン   … 「ヘッダ…」「キー」を隠す
          受け口           … 編集・OFFSET・DEMOSTART・ヘッダの受け口も
                              何もしない(二重の守り)"""
        self._read_only = bool(on)
        for wf in self._waveforms():
            if wf is not None and hasattr(wf, "set_read_only"):
                wf.set_read_only(on)
        for b in (getattr(self, "btn_header", None), getattr(self, "btn_keys", None)):
            if b is not None:
                b.setVisible(not on and not self._embedded)
        if on and self.command_panel is not None:
            self._place_command_panel(False)
        elif self.MODE_EDIT is not None and self.bottom_stack.currentIndex() == self.MODE_EDIT:
            self._place_command_panel(True)

    def is_read_only(self) -> bool:
        return bool(self._read_only)

    def set_speed_row_visible(self, on: bool):
        """下の段の「時刻・シークバー・速度」の行だけを出す/隠す
        (ボタン類を隠したまま、Player の詳細モードで使う)。"""
        self._overlay_visible = bool(on)
        self._speed_row.setVisible(bool(on))
        self._apply_bottom_height()
        self.game_preview_window.refit()

    #: 「戻す / 進む」ボタン(作譜モードだけ)。原寸の幅と、詰められる下限。
    undo_button = redo_button = None
    UNDO_BUTTON_W = 78
    UNDO_BUTTON_MIN_W = 56

    def _place_undo_buttons(self):
        """「戻す / 進む」を、録画ボタンと命令パネルの間へ並べる。

        コース名が長くて場所が足りないときは幅を詰め、それでも入らなければ
        1段下の左端へ置く(ボタンどうしを重ねない)。"""
        if self.undo_button is None:
            return
        from neotja.ui_scale import px
        s = self._lane_scale
        gap = px(6, s)
        x = px(self.LANE_OVERLAY_X0, s)
        y = px(6, s)
        for w, _bw, _g in self._lane_overlays:
            if not w.isHidden():
                x = max(x, w.x() + w.width() + gap)
        right = (self.command_panel.x() if not self.command_panel.isHidden()
                 else self.game_preview_window.scaled_host.width())
        bw = min(px(self.UNDO_BUTTON_W, s), (right - x) // 2 - gap)
        if bw < px(self.UNDO_BUTTON_MIN_W, s):
            bw = px(self.UNDO_BUTTON_W, s)
            x = px(self.LANE_OVERLAY_X0, s)
            y += px(LANE_BUTTON_H, s) + gap
        for b in (self.undo_button, self.redo_button):
            b.setFixedSize(bw, px(LANE_BUTTON_H, s))
            f = b.font()
            f.setPixelSize(max(7, int(round(LANE_BUTTON_FONT_PX * s))))
            b.setFont(f)
            b.setStyleSheet("QPushButton { padding: 0px; }")
            b.move(x, y)
            x += bw + gap

    def _show_undo_buttons(self, show):
        for b in (self.undo_button, self.redo_button):
            if b is not None:
                b.setVisible(show)
        if show:
            self._place_undo_buttons()
            for b in (self.undo_button, self.redo_button):
                b.raise_()

    def _place_command_panel(self, show):
        """命令パネルをゲーム画面の右上へ置く(作譜モードのときだけ)。"""
        panel = self.command_panel
        if panel is None:
            return
        if self._read_only:
            show = False         # 読むだけのときは命令を足す道を出さない
        if not show:
            panel.hide()
            self._show_undo_buttons(False)
            return
        # ゲーム画面の右上は、譜面も絵も出ていない空き。窓を広げず、
        # レーンにも触らずに、そこへ置く(利用者の指定 2026-09-25)。
        host = self.game_preview_window.scaled_host
        scale = host.scale() if hasattr(host, "scale") else 1.0
        # パネルは画面の縮小(ScaledHost)の倍率がかからないふつうのウィジェット
        # なので、小さい画面(ノートPC)では原寸のまま残って右や下が切れていた。
        # 窓の大きさは変えず・並びも変えず、パネルごと倍率ぶん縮める
        # (利用者の指定 2026-10-02: すべてのモードで 1280x720 を保つ。
        #  文字が小さくなるのは構わない)。縮める倍率は画面と同じ。
        if hasattr(panel, "set_ui_scale"):
            # 1.0 で頭打ちにしない。全画面では中身ぜんぶを同じ倍率で拡大する
            # ので、ここだけ原寸で残すとパネルだけ小さく浮く
            # (利用者の指定 2026-10-05)。
            panel.set_ui_scale(scale)
        # 上の端へ寄せる。下の空き(レーンの枠まで)は曲名とサブタイトルの場所。
        y = max(0, min(int(round(8 * scale)),
                       max(0, host.height() - panel.height())))
        panel.move(max(0, host.width() - panel.width() - int(round(10 * scale))), y)
        panel.show()
        panel.raise_()
        self._show_undo_buttons(True)
        # ゲーム画面が native な窓のときは、OS 側の前後も並べ直す。
        host.raise_overlays()
        self._sync_command_panel()

    #: 続けて来る「パネルを合わせて」をまとめる札。
    _panel_sync_timer = None
    #: まとめる間合い。これだけ待ってから1回だけ合わせる。目で見て遅れは
    #: 分からないが、送り続けている間の塗り直しは 1/30 以下になる。
    PANEL_SYNC_MS = 30

    def _queue_command_panel_sync(self):
        """パネル合わせを1回にまとめて予約する。

        **パネルを塗り直すと高い。** パネルはゲーム画面(QOpenGLWidget)の上に
        重ねてあるので、ほんの一部でも塗り直すと窓ぜんたいの合成し直しに
        なり、1回 10ms 掛かる(実測 2026-10-16)。カーソルを送り続けると
        1手ごとにそれを払っていて、作譜モードが 30fps まで落ちていた
        (利用者の報告 2026-10-16)。

        合わせる中身は「いまカーソルの所で効いている値」だけなので、
        最後の1回ぶんだけ効けばよい。"""
        panel = self.command_panel
        ce = getattr(self, "chart_edit", None)
        if (panel is not None and ce is not None and panel.isVisible()
                and hasattr(panel, "set_selection_enabled")):
            # 「!」を押せるかどうかだけは待たずにその場で決める。遅らせると
            # 選んだ直後に押せない間ができる。中身は変わったときしか
            # 触らないので、ここは塗り直しにならない。
            panel.set_selection_enabled(ce.has_note_selection())
        t = self._panel_sync_timer
        if t is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(self.PANEL_SYNC_MS)
            t.timeout.connect(self._sync_command_panel)
            self._panel_sync_timer = t
        if not t.isActive():
            t.start()

    def _flush_command_panel_sync(self):
        """待たせてあるパネル合わせを、その場で済ませる。

        パネルのボタンは「いまカーソルの所に置いてある命令」(_panel_targets)
        を相手にする。待たせたままボタンを押されると古い相手を書き換えて
        しまうので、押された側の入り口で必ず通す。"""
        t = self._panel_sync_timer
        if t is not None and t.isActive():
            t.stop()
            self._sync_command_panel()

    def _sync_command_panel(self):
        """パネルの値を、カーソルの位置で効いている値に合わせる。

        その位置に命令そのものが置いてあれば(または命令を1つだけ選んで
        いれば)、欄にはその命令自身の値を出し、ボタンを「変更」にする。
        押すと新しく足すのではなく、その行の値が書き換わる。"""
        panel = self.command_panel
        ce = getattr(self, "chart_edit", None)
        if panel is None or ce is None or not panel.isVisible():
            return
        # 「!」は音符を選んでいるあいだだけ押せる。
        if hasattr(panel, "set_selection_enabled"):
            panel.set_selection_enabled(ce.has_note_selection())
        offset = float(getattr(ce, "offset", 0.0) or 0.0)
        t = ce.cursor_time() + offset
        bpm = scroll = measure = None
        try:
            bpm = float(self.chart_preview.bpm_at(t))
        except Exception:  # noqa: BLE001
            pass
        try:
            # 時刻の列は譜面が変わったときに1回だけ作ってある(レーンの
            # _scroll_times・_measure_times_of)。以前は毎回、変化点ぜんぶ
            # (密な譜面で1万4千個)を list に写して時刻を取り出していた。
            import bisect as _bisect
            scroll = float(self.chart_preview.scroll_at(t))
            mc, mt = self._measure_times_of()
            if mc:
                j = max(0, _bisect.bisect_right(mt, t) - 1)
                measure = fmt_meter(mc[j][1], mc[j][2])
        except Exception:  # noqa: BLE001
            pass
        # その位置に置いてある命令は、効いている値ではなく**その行の値**を出す
        # (同じ値に見えても、書き換える相手はその行だから)。
        self._panel_targets = {}
        for kind, (pos, at) in (ce.commands_at_cursor() or {}).items():
            val = self._command_value_at(kind, at + offset)
            if val is None:
                continue
            self._panel_targets[kind] = pos
            if kind == "bpm":
                bpm = val
            elif kind == "hs":
                scroll = val
            elif kind == "measure":
                measure = val
        # 「いまの数値を映す」は環境設定で切れる(利用者の指定 2026-10-03)。
        # 切ってあるときでも「追加/変更」の切り替えは今までどおり効かせる —
        # そこが止まると、置いてある命令を書き換えられなくなる。
        if self.config_data.get("command_panel_follow", True):
            panel.set_values(bpm=bpm, scroll=scroll, measure=measure)
        panel.set_editing(self._panel_targets.keys())

    #: _measure_times_of の作り置き (元の列, その時刻の列)。
    _measure_times_cache = (None, [])

    def _measure_times_of(self):
        """拍子の変化点の列と、その時刻だけの列。列が差し替わったときだけ作る。"""
        mc = (self._preview_commands or [None, None, [], None])[2] or []
        cached, times = self._measure_times_cache
        if cached is not mc:
            times = [c[0] for c in mc]
            self._measure_times_cache = (mc, times)
        return mc, times

    #: 命令の行の種類 → (_preview_commands の何番目か, 値の作り方)。
    _PANEL_VALUE_SRC = {
        "bpm": (0, lambda e: float(e[1])),
        "hs": (1, lambda e: float(e[1])),
        "measure": (2, lambda e: fmt_meter(e[1], e[2])),
    }

    def _command_value_at(self, kind, chart_t):
        """その時刻ちょうどに置いてある命令の値。無ければ None。

        作譜ペインが持っているのは描画用の札の文字("BPM180")なので、値は
        解析から来た数値の列(_preview_commands)から引き直す。時刻は同じ列を
        元にしているので、ずれても浮動小数の誤差ぶんしかない。"""
        src = self._PANEL_VALUE_SRC.get(kind)
        if src is None or not self._preview_commands:
            return None
        idx, make = src
        best, best_d = None, 1e-3
        for e in (self._preview_commands[idx] or []):
            d = abs(float(e[0]) - chart_t)
            if d <= best_d:
                best, best_d = e, d
        if best is None:
            return None
        try:
            return make(best)
        except (TypeError, ValueError, IndexError):
            return None

    def _on_panel_command(self, name, value):
        """パネルの「追加」: カーソルの位置へ命令を置く。

        パネルの「追加/変更」の切り替えは 30ms 待ってから合わせているので、
        カーソルを動かしてすぐ Enter を押すと、まだ「追加」のまま届くことが
        ある。ここでカーソルの所を見直し、同じ命令が置いてあれば書き換えへ
        回す(行が増えないように)。_panel_targets は合わせた時点の控えなので、
        そのあとカーソルだけ動いていると古い。ここでは作譜ペインに直接聞く。"""
        self._flush_command_panel_sync()
        ce = getattr(self, "chart_edit", None)
        if ce is None:
            return
        pos = self._panel_command_here(ce, name)
        if pos is not None:
            ce.set_command_value(str(name), pos, value)
            self._sync_command_panel()
            return
        ce.place_command(str(name), value)

    def _panel_command_here(self, ce, name):
        """カーソルの所(または1つだけ選んだ命令)に置いてある、その名前の
        命令の位置。無ければ None。作譜ペインにその場で聞く。"""
        kind = self._PANEL_KIND_BY_NAME.get(str(name).upper())
        if kind is None:
            return None
        try:
            here = (ce.commands_at_cursor() or {}).get(kind)
        except Exception:  # noqa: BLE001
            return None
        return here[0] if here else None

    #: 命令の名前 → 行の種類(パネルの「変更」から引くため)。
    _PANEL_KIND_BY_NAME = {"BPMCHANGE": "bpm", "SCROLL": "hs", "MEASURE": "measure"}

    def _on_panel_edit(self, name, value):
        """パネルの「変更」: その位置に置いてある命令の値を書き換える。"""
        self._flush_command_panel_sync()      # 相手を最新にしてから
        ce = getattr(self, "chart_edit", None)
        if ce is None:
            return
        kind = self._PANEL_KIND_BY_NAME.get(str(name).upper())
        pos = (getattr(self, "_panel_targets", None) or {}).get(kind)
        if pos is None:
            pos = self._panel_command_here(ce, name)
        if pos is None:
            # パネルが「変更」のまま、カーソルだけ命令の無い所へ動いていた
            # (合わせる前に押された)。黙って捨てずに、その位置へ置く。
            ce.place_command(str(name), value)
            self._sync_command_panel()
            return
        ce.set_command_value(str(name), pos, value)
        self._sync_command_panel()

    def _on_panel_branch(self, level):
        """パネルの「譜面分岐」: 見る系統(＝作譜で編集する系統)を選ぶ。

        情報バーの「分岐:」ボタンと同じ入口(branch_select_cb)へ渡す。解析が
        その系統で組み直され、作譜ペインもその系統の譜面になる。"""
        if self.branch_select_cb is not None:
            self.branch_select_cb(str(level))

    #: 「譜面分岐」→〔作成〕の行き先(MainWindow.open_branch_creator)。
    branch_create_cb = None

    def _on_panel_create_branch(self):
        if self.branch_create_cb is not None:
            self.branch_create_cb()

    def _on_panel_selection_command(self, name, value):
        """命令パネルの欄ごとの「!」。その欄の値を選んだ音符すべてに付ける。"""
        ce = getattr(self, "chart_edit", None)
        if ce is not None:
            ce.apply_selection_command(name, value)

    def _on_panel_meter_split(self):
        """拍子の「!」。選んだ音符それぞれに小節線を付ける。"""
        ce = getattr(self, "chart_edit", None)
        if ce is not None:
            ce.split_meter_at_selection()

    def _run_chart_tool(self, name):
        """作譜ペインの右クリックと同じ道具を呼ぶ(無ければ何もしない)。"""
        ce = getattr(self, "chart_edit", None)
        cb = getattr(ce, "_tool_cb", None) if ce is not None else None
        if cb is not None:
            cb(name)

    def _on_panel_selection_region(self, kind, button):
        """ゴーゴー / 小節線の「!」。付けるか外すかをボタンの下で選ぶ。"""
        ce = getattr(self, "chart_edit", None)
        if ce is None or button is None:
            return
        ce.open_selection_region_menu(
            str(kind), button.mapToGlobal(QPoint(0, button.height())))

    def _on_panel_marker(self, kind, which):
        ce = getattr(self, "chart_edit", None)
        if ce is not None:
            ce.place_marker(str(kind), str(which))

    def _sync_lane_selection(self):
        """作譜で選んだ音符を上のレーンへ渡す。作譜を出していないときは消す。"""
        cp = getattr(self, "chart_preview", None)
        ce = getattr(self, "chart_edit", None)
        if cp is None or ce is None or not hasattr(self, "MODE_EDIT"):
            return      # 組み立ての途中
        times = ce.selected_note_chart_times() if self.is_chart_edit_visible() else ()
        cp.set_selected_notes(times)

    def is_chart_edit_visible(self):
        """いま下部パネルが「作譜」ページかどうか(窓の「作譜」メニュー用)。"""
        return (self.MODE_EDIT is not None
                and self.bottom_stack.currentIndex() == self.MODE_EDIT)

    def show_chart_edit(self):
        """下部パネルを「作譜」にする。"""
        if self.MODE_EDIT is None:
            return False
        self.expand()
        self.set_bottom_mode(self.MODE_EDIT)
        return True

    # ---- DAW の鍵 ----
    # いまは隠してある: 環境設定に欄は無く、既定はオフ。settings.json の
    # daw_unlocked を手で true にしたときだけ並ぶ(開発用)。
    def daw_unlocked(self):
        return bool(self.config_data.get("daw_unlocked", False))

    def _is_daw_idx(self, idx):
        return (idx is not None and 0 <= idx < len(self._mode_names)
                and self._mode_names[idx] == "DAW")

    def apply_daw_lock(self):
        """環境設定で鍵を掛けたとき、DAW にいたら作譜へ戻す。"""
        if (not self.daw_unlocked()
                and self._is_daw_idx(self.bottom_stack.currentIndex())):
            self.set_bottom_mode(self.MODE_EDIT if self.MODE_EDIT is not None
                                 else self.MODE_TITLE)

    def cycle_bottom_mode(self):
        """通常再生→軽量→同時再生→作譜→… と循環。並びは _mode_names
        (以前のモードへ戻しているときは 通常再生/軽量/音声波形/情報)。
        Tab キー(chart_preview)とモードトグルボタンの両方から呼ばれる。

        **入れないモードは飛ばす。** 同時再生はコースが2つ無いと成立
        しないが、そこで通常再生へ落としていたころは輪が
        通常再生↔軽量 で閉じてしまい、**その先の作譜へ永久に届かなかった**
        (利用者の報告 2026-10-04: 同時再生と作譜が出てこない)。"""
        if self._mode_locked:
            return
        n = self.bottom_stack.count()
        cur = self.bottom_stack.currentIndex()
        for step in range(1, n + 1):
            idx = (cur + step) % n
            if idx == self.MODE_MULTI and not self.can_multi():
                continue    # 並べる難易度が足りない。次のモードへ
            if self._is_daw_idx(idx) and not self.daw_unlocked():
                continue    # DAW は実験的機能。鍵が掛かっていれば飛ばす
            self.set_bottom_mode(idx)
            return

    def _record_shown_in(self, idx):
        """そのモードで録画ボタンを出すか。

        書き出しの中身はモードに一切左右されない(recorder は画面外に専用
        の GameScreenWidget(1280x720)を作って描く)ので、これは純粋に
        「どこから始められるか」の話。音声波形は譜面を見ながら録りたい
        場面がそのまま録画したい場面なので出す。

        作譜も統合画面では出す(利用者の指定 2026-11-13)。統合画面は作譜が
        ふだんの居場所で、録画のたびに通常再生へ切り替えるのは手間なため。
        Player は今までどおり出さない — 下が別物なので、そこから始めると
        何が録れるのか紛らわしい。情報のときも出さない。"""
        if idx in (self.MODE_TITLE, self.MODE_WAVE, self.MODE_MULTI):
            return True
        return bool(self._embedded and self.MODE_EDIT is not None
                    and idx == self.MODE_EDIT)

    def set_bottom_mode(self, idx: int):
        self._set_bottom_mode(idx)
        self._sync_editor_pads()   # 作譜モードでは打面を受けない

    def _set_bottom_mode(self, idx: int):
        """下部パネルのモードを切り替える。

        通常再生は録画と同じ 1280x720(どんちゃん・下の背景・フッターまで出る)。
        ほかのモードは上半分(1280x360)に縮めて、下の背景があった場所に
        そのモードのペイン(音声波形/作譜/情報)を置く — あそこは屋台の絵より
        波形や情報を出したい場所なので、下の背景ごと譲る。レーンの描き方は
        軽量と同じ(set_lite)にそろえる。

        軽量モードは通常再生と同じ 1280x720(縦横比を揃えたいという要望)。
        ただし背景の絵は上下とも出さず黒で埋め、どんちゃん・魂ゲージ・
        魂の飛翔・スコア加算も落とす(set_lite)。下にペインは置かない。"""
        # 同時再生は、並べられる難易度が2つ無いと成立しない。**入れるか
        # どうかは支度を始める前に決める。** 途中で気づいて通常再生へ呼び
        # 直していたころは、内側の呼び出しが終わったあと外側が同時再生の
        # 支度を上から被せてしまい、ボタンは「通常再生」なのに画面だけ
        # 同時再生の形(上半分・下のページ無し)という壊れ方をしていた
        # (利用者の報告 2026-10-04: 開いた直後だとこうなる)。
        if self._is_daw_idx(idx) and not self.daw_unlocked():
            idx = self.MODE_EDIT if self.MODE_EDIT is not None else self.MODE_TITLE
        if idx == self.MODE_MULTI and not self.can_multi():
            # 譜面が届く前(開いた直後)は帯を作れない。**入りたかったことは
            # 覚えておき**、譜面が届いたら入り直す。黙って通常再生のままだと
            # 「同時再生が出ないことがある」になる(利用者の報告 2026-10-04)。
            # 覚えておくのは「譜面がまだ無い」ときだけ。コースが1つしかない
            # 譜面でも覚えてしまうと、次に別の譜面を開いた拍子に勝手に
            # 同時再生へ飛ぶ。
            self._multi_pending = (self._mode_names[idx] == "同時再生"
                                   and not self._tja_content)
            idx = self.MODE_TITLE
        elif idx == self.MODE_MULTI:
            self._multi_pending = False
        self.bottom_stack.setCurrentIndex(idx)
        self.mode_button.setText(self._mode_display_name(self._mode_names[idx]))
        # 同時再生は画面そのものを差し替える。入る/出るをここで決めてから、
        # 下の「ふつうのゲーム画面向けの支度」へ進む(入っているあいだは
        # ゲーム画面は隠れているだけなので、支度はそのまま通してよい)。
        self._apply_multi_mode(idx == self.MODE_MULTI)
        self.record_button.setVisible(self._record_shown_in(idx))
        # 軽量は下にペインを置かないので 1280x720 のまま(縦横比を通常再生と
        # 揃えたいという要望)。縮めるのはペインを置くモードだけ。
        self.game_screen.set_compact(
            idx != self.MODE_TITLE and idx != self.MODE_LITE)
        # 軽量の入り切りは compact の切替より後に。set_lite が静的キャッシュを
        # 捨てるので、先に呼ぶと set_compact が焼き直した直後のキャッシュを
        # また捨てることになり、無駄が1枚ぶん増える。
        # 通常再生**以外**はすべて軽量の描き方にする。音声波形/作譜/情報の
        # ときは画面が上半分に縮んでいて、どんちゃんも下の背景も元々見えない。
        # それなら魂ゲージや魂の飛翔・スコア加算まで落として軽量と同じレーンに
        # 揃えたほうが、モードを行き来しても見え方が変わらず、そのぶん軽い。
        self.game_screen.set_lite(idx != self.MODE_TITLE)
        self._apply_edit_chara()
        # サブタイトルは作譜モードだけ(利用者の指定 2026-12-20)。
        self.game_screen.set_subtitle_visible(
            self.MODE_EDIT is not None and idx == self.MODE_EDIT)
        # 火花(大きい放射)は通常再生と作譜のとき。ほかのモードは判定円の金色
        # だけにする(利用者の指定 2026-09-26。作譜は 2026-11-14「作譜モードの
        # 時も判定の火花欲しい」で足した)。
        self.chart_preview.set_effects_lite(
            idx not in (self.MODE_TITLE, self.MODE_EDIT))
        # レーンの小節線に小節番号を出すのは作譜モードだけ(PeepoDrumKit の
        # ゲーム画面と同じ見せ方)。書いている最中は「画面に出ているのが何小節
        # 目か」が要るが、ふだんの再生では邪魔になる。
        self.chart_preview.set_bar_numbers(
            self.MODE_EDIT is not None and idx == self.MODE_EDIT)
        # 曲名はゲーム画面の中に描かれるので、曲名だけのページは出さない。
        # 軽量も同じ扱い(ページを持たない = 窓をできるだけ小さくする)。
        # 同時再生も画面だけのモード。下にページは置かない(帯で 720px を
        # 使い切っているので、ここでページを出すと窓が縦に伸びる)。
        show_page = idx not in (self.MODE_TITLE, self.MODE_LITE,
                                self.MODE_MULTI)
        self._bottom_page_shown = show_page
        self.bottom_stack.setVisible(show_page)
        self._apply_bottom_height()
        self.game_preview_window.refit()
        # 作譜モードのときだけ、キー入力を受けるのは編集ペイン。ほかのモードでは
        # レーンへ返す(Space/小節移動が今までどおり効くように)。
        if idx == self.MODE_EDIT and self.MODE_EDIT is not None:
            # ほかのモードのあいだは作譜ペインを追わせていない(_on_preview_frame)。
            # 再生中なら、いまの時刻へ1回合わせ直してから見せる。止まって
            # いるときは _on_position_changed が毎回 set_position で渡している。
            if self.audio.is_playing():
                self.chart_edit.set_position_smooth(
                    self.chart_preview._current_audio_time())
            self.chart_edit.setFocus(Qt.OtherFocusReason)
            self._place_command_panel(True)
        else:
            if self.command_panel is not None:
                self._place_command_panel(False)
            # レーンはゲーム画面へ畳んであり、キーはあちらが受けて渡す。
            self.game_screen.setFocus(Qt.OtherFocusReason)
        self._save_bottom_mode(idx)

    # ------------------------------------------------------------------
    # 最後に使ったモードの保存/復元(settings.json の preview_bottom_mode)
    # ------------------------------------------------------------------
    # 保存するのは番号ではなく**モード名**。番号は実験的機能(peepo_chart_edit)
    # の入り切りで「作譜」が挟まったり抜けたりして意味がずれるので、番号で
    # 覚えると設定を変えた次の起動で別のモードが開いてしまう。名前なら
    # _mode_names に無くなったとき(作譜を切ったあと)も素直に既定へ落ちる。

    def _save_bottom_mode(self, idx: int):
        # 起動時の復元で書き戻さない。実験的機能(作譜)を切った直後の起動では
        # 「作譜」が _mode_names に無くて通常再生へ落ちるので、そのまま保存
        # すると作譜を戻したときに設定が消えている。
        if self._restoring_mode or not (0 <= idx < len(self._mode_names)):
            return
        name = self._mode_names[idx]
        if self.config_data.get("preview_bottom_mode") == name:
            return          # 変わっていないなら書かない(切替のたびに保存しない)
        self.config_data["preview_bottom_mode"] = name
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def _restore_bottom_mode(self):
        """起動時のモード。**かならず「作譜」で開く**。

        前は前回終了時のモードへ戻していたが、「最初に開いた画面は作譜
        ペインにして」との指定(2026-11-05)。通常再生や軽量を見たあとで
        閉じても、次に開くときは作譜から始まる。作譜が並びに無いとき
        (実験的機能を切っているとき)だけ通常再生へ落ちる。

        覚えるほう(_save_bottom_mode)は残してある — settings.json に最後の
        モードは書かれ続けるので、戻したくなったらここを差し替えるだけ。"""
        idx = self.MODE_EDIT
        if idx is None or not (0 <= idx < len(self._mode_names)):
            idx = self.MODE_TITLE
        self._restoring_mode = True
        try:
            self.set_bottom_mode(idx)
        finally:
            self._restoring_mode = False

    def set_playback_speed(self, rate: float):
        """再生速度を段階へ丸めて当てる(キーからの入口)。

        速度の持ち主はスライダー1つ。ここはその値を動かすだけで、音声・
        レーン・打音・メトロノームへ配るのは valueChanged(下)の仕事。
        全画面でスライダーを隠していても、キーなら速度を変えられる。"""
        self.speed_slider.setValue(snap_speed_index(snap_speed(rate)))

    def _on_speed_slider_changed(self, value: int):
        # スライダーが速度の単一ソース。ここから audio と chart_preview の両方の
        # レートを更新する。値は段階の番号なので、倍率へ引き直してから配る。
        value = max(0, min(len(SPEED_STEPS) - 1, int(value)))
        rate = SPEED_STEPS[value]
        self.btn_speed.setText(f"×{rate:.2f}")
        self._save_speed(rate)
        self.audio.set_playback_rate(rate)
        self.chart_preview.set_playback_rate(rate)
        # 打音/メトロノームのレイテンシ補正は実時間basisなので、音声時間で
        # 組まれたスケジュールを新しい倍率で組み直す必要がある。
        self.hit_sounds.set_playback_rate(rate)
        self.metronome.set_playback_rate(rate)

    # ------------------------------------------------------------------
    # 再生速度の保存/復元(settings.json の preview_speed)

    def _save_speed(self, rate: float):
        """選ばれた段階を settings.json へ書き戻す。倍率が変わっていなければ
        書かない(スライダーを触るたびに保存が走らないように)。"""
        if self._restoring_speed:
            return
        if self.config_data.get("preview_speed") == rate:
            return
        self.config_data["preview_speed"] = rate
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def _restore_speed(self):
        """前回の再生速度を復元する。1.00 より速い値や 4 段階に無い値
        (旧版の 1.50 / 2.00 や手書きの 0.4 など)は snap_speed が段階へ丸める
        ので、そのまま渡してよい。復元中は保存しない(起動しただけで
        settings.json を書き換えないため。丸めた値は次に速度を変えたときに
        書き戻される)。"""
        self._restoring_speed = True
        try:
            rate = snap_speed(self.config_data.get("preview_speed", SPEED_DEFAULT))
            idx = snap_speed_index(rate)
            self.speed_slider.setValue(idx)
            # 既定値と同じ段階なら valueChanged が飛ばないので、レーンと音声へ
            # 明示的に配っておく(初期化の取りこぼし防止)。
            self._on_speed_slider_changed(idx)
        finally:
            self._restoring_speed = False

    def set_expanded(self, expanded: bool):
        self._content_widget.setVisible(expanded)

    def is_expanded(self) -> bool:
        return self._content_widget.isVisible()

    def expand(self):
        self.set_expanded(True)
        if self.expanded_changed_cb:
            self.expanded_changed_cb(True)

    # ------------------------------------------------------------------
    # Sync from editor content
    # ------------------------------------------------------------------
    def set_play_state(self, state):
        """演奏モードの記録を差し込む(None で再生モードへ戻す)。

        **譜面の打音を止める。** 演奏中は自分が叩いた音だけが鳴るべきで、
        譜面の側が勝手に鳴らすと二重になる。戻すときは組み直す。"""
        self.chart_preview.set_play_state(state)
        try:
            if state is not None:
                self.hit_sounds.set_schedule([], self._grid_offset())
            else:
                self._apply_hit_schedule(self._grid_offset())
        except Exception:  # noqa: BLE001
            _log.warning("打音の予定を組み直せなかった", exc_info=True)

    def refresh_from_content(self, content: str, current_file, metronome_clicks=None, preview_data=None, course_stats=None):
        # 同時再生は「ほかの難易度の譜面」も要るので、元のテキストを控える。
        # 作り直しはモードへ入ったときだけなので、ここでは持つだけ。
        self._tja_content = content or ""
        if preview_data is not None:
            self._multi_courses = list(preview_data.get("available_courses") or [])
            # 選んでいた難易度が無い譜面(別の曲を開いた)なら選び直す。前の曲の
            # 難易度のまま組むと、無いコースのぶんが空の帯になる。
            have = {c.get("key") for c in self._multi_courses}
            if self._multi_keys and not have.issuperset(
                    self.split_multi_key(k)[0] for k in self._multi_keys):
                self._multi_keys = self._default_multi_keys()
        in_multi = (self.MODE_MULTI is not None
                    and self.bottom_stack.currentIndex() == self.MODE_MULTI)
        if self._multi_pending and self.can_multi():
            # 譜面が届いた。入りたかった同時再生へ入り直す。
            self._multi_pending = False
            self.set_bottom_mode(self.MODE_MULTI)
        elif in_multi and not self.can_multi():
            # 同時再生のまま、コースが1つしかない譜面を開いた。並べられない
            # ので通常再生へ出る(居座ると帯が足りないまま固まる)。
            self.set_bottom_mode(self.MODE_TITLE)
        elif in_multi and self._multi_built_for != self._tja_content:
            # 譜面が変わったら帯も作り直す(でないと開いた時点の内容のまま)。
            self._apply_multi_mode(True)
        headers = parse_preview_headers(content)
        self._editor_bpm = headers["bpm"]
        self._editor_offset = headers["offset"]
        if preview_data is not None:
            # 余韻の長さを決めるのに使う(_post_roll_for)。録画の終わりと
            # 同じ求め方。
            from neotja.recorder import chart_end_seconds
            try:
                self._chart_end_audio = float(chart_end_seconds(
                    preview_data, headers["offset"] or 0.0, 0.0))
            except Exception:  # noqa: BLE001
                self._chart_end_audio = 0.0
        # 音源が同じでも本文のOFFSETは変わり得る。音源読込の早期returnより先に
        # 同期し、下のグリッド・打音・プレビューも新しい値で組み立てる。
        self.spin_offset.blockSignals(True)
        self.spin_offset.setValue(headers['offset'])
        self.spin_offset.blockSignals(False)
        self._editor_subtitle = headers["subtitle"]
        self._editor_metronome_clicks = metronome_clicks or []
        self.lbl_editor_bpm.setText(f"{headers['bpm']:g}" if headers["bpm"] else "-")
        self.title_label.setText(headers["title"] or "(無題)")
        # 小節が1つも無い譜面でも作譜モードで打ち始められるよう、外挿用の
        # 1小節の長さをヘッダの BPM から渡しておく(4/4 の4拍ぶん)。
        if headers["bpm"]:
            self.chart_edit.set_default_measure_len(240.0 / float(headers["bpm"]))

        if preview_data is not None:
            self._last_preview_data = preview_data
            if not self.editor_auto:
                self._rebuild_editor_play()
            self._editor_notes = hit_notes_from_preview(preview_data)
            self._preview_notes = list(preview_data.get("notes", []))
            self._preview_spans = (list(preview_data.get("rolls", [])),
                                   list(preview_data.get("balloons", [])),
                                   list(preview_data.get("kusudamas", [])))
            self._preview_commands = (list(preview_data.get("bpm_changes", [])),
                                      list(preview_data.get("scroll_changes", [])),
                                      list(preview_data.get("measure_changes", [])),
                                      list(preview_data.get("gogo_regions", [])),
                                      list(preview_data.get("lyrics", [])))
            # 小節時刻と BPM が前と同じなら作り直さない(音符を打っただけの
            # ときは同じ。密な譜面で1回 16ms。実測 2026-11-14)。
            src = (preview_data.get("bar_times", []),
                   preview_data.get("bpm_changes", []))
            if src != self._game_grid_src:
                self._game_grid_clicks = self._bar_grid_clicks(*src)
                self._game_grid_src = src

        self.waveform.set_beat_grid(headers["bpm"], self._grid_offset(),
                                    self._editor_metronome_clicks)
        self._set_game_grid(headers["bpm"], self.spin_offset.value())
        self.game_waveform.set_notes(self._preview_notes)  # 音声波形: 波形の下に譜面
        self.game_waveform.set_spans(*self._preview_spans)
        self.game_waveform.set_commands(*self._preview_commands)
        # 作譜モードの編集ペインにも同じものを流す。加えて小節の開始時刻を渡す
        # (カーソルの住所計算に要る)。正式な解析が届いたので暫定表示は捨てる。
        self.chart_edit.set_notes(self._preview_notes)
        self.chart_edit.set_spans(*self._preview_spans)
        self.chart_edit.set_commands(*self._preview_commands)
        if preview_data is not None:
            # ゴーゴー・小節線の札は「結果の範囲」ではなく命令そのものから
            # 作る(利用者の報告 2026-11-05)。
            self.chart_edit.set_region_marks(
                preview_data.get("region_marks", []))
            self.chart_edit.set_open_spans(preview_data.get("open_spans", []))
            # 小節時刻が無いと編集カーソルの住所が決まらない。preview_data が
            # 来ていないときは前回の値を残す(消すとカーソルが死ぬ)。
            self.chart_edit.set_bar_times(preview_data.get("bar_times", []),
                                          self._edit_offset())
        self.chart_edit.clear_pending()
        # 命令が増減/変化したので、パネルの値と「追加/変更」も見直す。
        self._sync_command_panel()
        # 音符が動いたかもしれないので、上のレーンの選択も引き直す。
        self._sync_lane_selection()
        self._push_minimap_chart()
        self.metronome.set_schedule(self._editor_metronome_clicks,
                                    self._grid_offset())
        self._apply_hit_schedule(self._grid_offset())
        self.chart_preview.set_offset(self._grid_offset())
        self._take_bar_lines(preview_data)
        if preview_data is not None:
            self.chart_preview.set_preview_data(preview_data)
            self.info_bar.set_course_info(
                preview_data.get("course_label"), preview_data.get("course_color"), preview_data.get("level"),
            )
            self._set_lane_course_label(preview_data.get("course_label"),
                                        preview_data.get("course_color"))
            self.game_screen.set_chart(preview_data, preview_data.get("course_key"))
            self._preload_end_sounds()
            self.info_bar.set_branch_info(preview_data.get("branch_level"), preview_data.get("has_branches"))
            if self.command_panel is not None:
                self.command_panel.set_branch(preview_data.get("branch_level"),
                                              preview_data.get("has_branches"))
            self.chart_edit.set_branch(preview_data.get("branch_level"),
                                       preview_data.get("has_branches"))
        self.info_bar.set_static_info(headers["title"], headers["subtitle"], course_stats)
        self._sync_title_page(headers["title"], headers["subtitle"])

        wave = headers["wave"]
        if not current_file or not wave:
            self._current_wave_path = None
            self._load_silent_track(headers)
            return

        wave_path = os.path.join(os.path.dirname(current_file), wave)
        if wave_path == self._current_wave_path and not self._wave_reload:
            return  # same song already loaded; don't reset in-progress OFFSET tweaks
        # 道筋が同じでも読み直したいことがある。合作で音源が後から降ってきた
        # とき(譜面が指す道筋は最初から決まっているので、ここで素通りすると
        # 永遠に読まれない)と、「音声を再接続」を押したとき
        # (利用者の指定 2026-10-17)。
        self._wave_reload = False

        self._current_wave_path = wave_path
        self.spin_offset.blockSignals(True)
        self.spin_offset.setValue(headers["offset"])
        self.spin_offset.blockSignals(False)

        if not os.path.exists(wave_path):
            self._load_silent_track(headers, "音源ファイルが見つかりません: %s" % wave)
            return

        self._silent_note = None
        # 音源が始まる前からも赤い線を置けるように、頭へ無音を足す
        # (利用者の希望 2026-11-05)。足すのはデコード済み PCM の頭
        # (_on_decoded)。波形の元データは触らず、描くときにずらす。
        self._lead_sec = self._lead_for(headers["offset"])
        self._pcm_lead_sec = self._lead_sec
        self._apply_offsets(headers["bpm"], headers["offset"])
        self.status_label.setText("音源を読み込み中...")
        self.btn_play.setEnabled(False)
        self.chart_preview.set_loading(True)
        self.audio.load(wave_path)
        self._start_waveform_decode(wave_path)

    #: 無音で再生するとき、譜面の終わりの後ろに足しておく秒数。
    _SILENT_TAIL_SEC = 10.0
    #: 同じく、譜面が始まる**前**に足しておく秒数。音源が無いと
    #: 1小節目より前へ戻れなかったので足した(利用者の指定 2026-10-31)。
    _SILENT_LEAD_SEC = 3.0

    def _load_silent_track(self, headers, note=None):
        """音源が無い譜面を、無音の音源で再生できるようにする。

        再生も打音もメトロノームも QMediaPlayer の再生位置で動いているので、
        鳴らす中身を無音に差し替えるだけで譜面は普通に流れる(利用者の指定
        2026-10-31)。
        """
        from neotja.audio_engine import ensure_silence_wav

        self._silent_note = note or "音源がありません。無音で再生します。"
        self._lead_sec = self._lead_for(headers.get("offset"), silent=True)
        # ミキサー経路なら本物の音源と同じく PCM の頭へ足す。レガシー経路は
        # PCM を触れないので、無音 WAV そのものに助走ぶんを含めておく。
        self._pcm_lead_sec = self._lead_sec if self._mixer_active else 0.0
        clicks = self._editor_metronome_clicks or []
        # メトロノームの刻みは (時刻, 種類) のこともある。
        times = [(c[0] if isinstance(c, (tuple, list)) else c) for c in clicks]
        end = max(times) if times else 0.0
        length = (float(end) + float(headers.get("offset") or 0.0)
                  + self._lead_sec + self._SILENT_TAIL_SEC)
        try:
            path = ensure_silence_wav(length)
        except Exception:
            self.status_label.setText(self._silent_note)
            self.btn_play.setEnabled(False)
            self.chart_preview.set_loading(False)
            return
        self._apply_offsets(headers["bpm"], headers["offset"])
        # 普通の音源とまったく同じ道を通す(読み込み → PCM をミキサーへ →
        # 波形)。ミキサー経路は load() だけでは鳴らないため。
        self._current_wave_path = path
        self.status_label.setText(self._silent_note)
        self.chart_preview.set_loading(True)
        self.btn_play.setEnabled(False)
        self.audio.load(path)
        self._start_waveform_decode(path)

    def load_wave_only(self, wave_path):
        """譜面と切り離して、音源だけを読み込む。

        NeoTJAPlayer の選曲画面で使う — 譜面を選ぶ前の BGM と、選んだ譜面の
        DEMOSTART からの試聴。どちらも「譜面は関係なく音だけ鳴らしたい」ので、
        refresh_from_content(譜面の中身から全部を組み直す経路)は通せない。

        同じ音源なら読み直さない(選び直すたびに鳴り止むのを避ける)。
        ただし読み直さずに済むのは、**ミキサーがいま試聴用の中身(助走なし)を
        持っている**ときだけ。本編を読んだあと(助走・余韻つきの PCM)や、
        別の曲の本編に差し替わったあとに道筋だけ見て素通りすると、
        DEMOSTART が助走ぶんずれたり、読み終わりの知らせが来ずに鳴らなく
        なったりする。"""
        if not wave_path or not os.path.exists(wave_path):
            return False
        if wave_path == self._audition_wave_path and (
                self._mixer_holds == ("audition", wave_path)
                or (self._decode_audition and self._decoding_path == wave_path)):
            return True
        # **_current_wave_path は絶対に触らない。** あれは
        # refresh_from_content(譜面から全部を組み直す経路)が「同じ曲なら
        # 何もしないで戻る」判断に使っているもので、ここで先に埋めてしまうと、
        # あとから本編を読むときにその早期リターンに入り、**OFFSET の適用と
        # 打音・メトロノームの予定まで飛ばされる**。譜面が1小節ぶんずれる、
        # という形で実際に起きた。試聴用の記録は自前で持つ。
        self._audition_wave_path = wave_path
        if self._current_wave_path:
            # ミキサーの中身が本編のものでなくなる。次に本編を読むときは、
            # 道筋が同じでも読み直させる(助走つきの PCM を入れ直すため)。
            self._wave_reload = True
        self.audio.load(wave_path)
        self._mixer_holds = None
        self._start_waveform_decode(wave_path, audition=True)
        return True

    def is_decoding(self, wave_path=None):
        """いま音源を読んでいる最中か。パスを渡せばそれかどうかも見る。

        「読めたら鳴らす」を予約する側が、**もう読み終わっているのか、
        これから終わるのか**を区別するのに要る。区別しないと、前の曲の
        読み終わりで先に鳴らしてしまい、そのあと本編の読み込みが音を
        差し替えた拍子に止まる(実際にそうなった)。"""
        cur = getattr(self, "_decoding_path", None)
        if cur is None:
            return False
        return wave_path is None or cur == wave_path

    def _apply_offsets(self, bpm, offset):
        """助走を決めたあとで、OFFSET を要る所すべてへ配り直す。

        渡す値はどれも「素の OFFSET - 助走」。読み込みの入口で素の OFFSET を
        配ってから助走を決めるので、ここで上書きしておく。"""
        self.waveform.set_beat_grid(bpm, self._grid_offset(offset),
                                    self._editor_metronome_clicks)
        self._set_game_grid(bpm, offset)
        self.metronome.set_schedule(self._editor_metronome_clicks,
                                    self._grid_offset(offset))
        self._apply_hit_schedule(self._grid_offset(offset))
        self.chart_preview.set_offset(self._grid_offset(offset))
        self.chart_edit.set_time_offset(self._edit_offset(offset))

    def _with_lead(self, pcm, sr, path, audition=False):
        """ミキサーへ渡す PCM の頭に助走ぶんの無音を足す。

        選曲画面の試聴/BGM(load_wave_only)には足さない — 譜面と関係なく
        音だけ鳴らすので、助走は意味を持たない。本編と同じ音源を試聴で
        読み直したとき(audition)も足さない。"""
        chart = path == self._current_wave_path and not audition
        lead = self._pcm_lead_sec if chart else 0.0
        tail = self._pcm_tail_sec if chart else 0.0
        if pcm is None or (lead <= 0 and tail <= 0) or not sr:
            return pcm
        import numpy as np
        n = max(0, int(round(float(lead) * float(sr))))
        k = max(0, int(round(float(tail) * float(sr))))
        if n <= 0 and k <= 0:
            return pcm
        shape = tuple(pcm.shape[1:])
        parts = []
        if n > 0:
            parts.append(np.zeros((n,) + shape, dtype=pcm.dtype))
        parts.append(pcm)
        if k > 0:
            # 後ろにも無音(余韻)。曲の終わりより先へ線を置いても、
            # ミキサーが曲の長さで止めて頭へ戻していた(利用者の報告
            # 2026-11-13)。
            parts.append(np.zeros((k,) + shape, dtype=pcm.dtype))
        return np.concatenate(parts, axis=0)

    #: 曲の終わりの後ろに足す無音の秒数(エディタ)。Player は 5 秒。
    _POSTROLL_SEC = 10.0
    #: ミキサーへ渡す PCM の後ろへ足すぶん(_on_decoded で決める)。
    _pcm_tail_sec = 0.0

    def _post_roll_for(self, song_sec):
        """その音源の後ろに足す無音の秒数。

        いつもの余韻(_postroll_sec)に、譜面が音源より長いぶんを足す —
        音源が先に終わる譜面でも、譜面の終わりまで流して見られるように。
        助走と同じく、ミキサー経路でないとき(PCM を触れない)と、無音の
        譜面(無音 WAV に後ろの余白を焼いてある)には足さない。"""
        if not self._mixer_active or self._silent_note:
            return 0.0
        over = max(0.0, float(self._chart_end_audio or 0.0) - float(song_sec))
        return self._postroll_sec + over

    # ------------------------------------------------------------------
    # 先読み(NeoTJAPlayer の曲名表示のあいだに本編の音源を読んでおく)
    # ------------------------------------------------------------------
    #: [道筋, 読み終わった中身 or None]。None なら先読みしていない。
    _pre = None
    _pre_worker = None
    #: 本編の読み込みが先読みの終わりを待っているか。
    _pre_waiting = False

    def predecode_wave(self, wave_path):
        """音源を**鳴っている音に触らずに**読んでおく。

        あとで refresh_from_content が同じ音源を読もうとしたら、読み直さずに
        この結果を使う(_start_waveform_decode)。Player の曲名表示は試聴を
        流したまま本編の準備をしたいが、ふつうの読み込み(audio.load)は
        その場で今の音を止めてしまうため。Editor は使わない。"""
        if not wave_path or not os.path.exists(wave_path):
            return False
        if self._pre is not None and self._pre[0] == wave_path:
            return True
        self.cancel_predecode()
        self._pre = [wave_path, None]
        worker = SongDecodeWorker(wave_path, cache=self.decode_cache)
        worker.path = wave_path
        worker.decoded.connect(
            lambda pcm, sr, peaks, dur, mips, p=wave_path:
            self._on_predecoded(p, (pcm, sr, peaks, dur, mips)))
        worker.failed.connect(lambda msg, p=wave_path: self._on_predecode_failed(p))
        self._pre_worker = worker
        worker.start()
        return True

    def cancel_predecode(self, restart=True):
        """先読みを取り消す。本編の読み込みがその先読みを待っていたら、
        ふつうの読み込みに切り替える(待ったまま _decoding_path が残ると、
        いつまでも「読み込み中」のままになる)。"""
        pre = self._pre
        waiting = self._pre_waiting
        detach_worker(self._pre_worker)
        self._pre_worker = None
        self._pre = None
        self._pre_waiting = False
        if waiting and pre is not None and self._decoding_path == pre[0]:
            self._decoding_path = None
            if restart:
                self._start_waveform_decode(pre[0])

    def _on_predecoded(self, path, data):
        if self._pre is None or self._pre[0] != path:
            return          # 取り消したあとに届いたもの
        self._pre[1] = data
        if self._pre_waiting:
            self._pre_waiting = False
            self._use_predecoded()

    def _on_predecode_failed(self, path):
        if self._pre is None or self._pre[0] != path:
            return
        waiting = self._pre_waiting
        self._pre = None
        self._pre_waiting = False
        if waiting:
            self._start_waveform_decode(path)    # ふつうに読み直す

    def _use_predecoded(self):
        pre, self._pre = self._pre, None
        # decoded は run() の中から出るので、ここに来た時点ではまだスレッドが
        # 走っていることがある。参照を落とすだけだと「QThread: Destroyed while
        # thread is still running」でプロセスごと落ちる(Player の曲名表示から
        # 演奏へ移るとき。2026-12-03 に再現)。走り終わるまで預ける。
        detach_worker(self._pre_worker)
        self._pre_worker = None
        if pre is None or pre[1] is None:
            return
        pcm, sr, peaks, dur, mips = pre[1]
        self._on_decoded(pre[0], pcm, sr, peaks, dur, mips)

    #: 読み込みを頼んだ回数。試聴(audition)が絡むときだけ、古い頼みの
    #: 結果を捨てるのに使う(Editor の読み込みは今までどおり)。
    _decode_seq = 0
    #: いま最後に頼んだ読み込みが試聴用か。
    _decode_audition = False
    #: ミキサーがいま持っている中身 ("audition" | "chart", 道筋)。
    _mixer_holds = None
    #: 読み終わった曲を持っておく所(audio_engine.DecodeCache)。Player の
    #: PreviewDock だけが入れる。None(Editor)なら今までどおり毎回読む。
    decode_cache = None
    #: 試聴の先読みした一部分を鳴らしている音源。全体が読めたら、位置を保った
    #: まま中身を差し替える(start_audition_segment)。Player だけ。
    _swap_keep_path = None

    def start_audition_segment(self, wave_path, pcm, sr, total_sec, start_sec):
        """Player の試聴: 全体の読み込み(load_wave_only)が終わる前に、先に
        読んだ一部分(start_sec から)を鳴らせるようにする。

        曲の長さぶんの無音の入れ物にその部分を置いてミキサーへ渡すので、位置・
        長さ・折り返しの計算は全体のときと同じまま。全体が読めたら
        _on_decoded が位置を保ったまま中身を差し替える(つなぎ目で止まらない)。
        いまその音源を試聴として読んでいる最中でなければ何もしない。"""
        if (not self._mixer_active or pcm is None or not sr
                or self._decoding_path != wave_path or not self._decode_audition
                or self._audition_wave_path != wave_path):
            return False
        import numpy as np
        off = max(0, int(round(float(start_sec) * sr)))
        n = max(int(round(float(total_sec) * sr)), off + len(pcm))
        buf = np.zeros((n, 2), dtype=np.float32)
        buf[off:off + len(pcm)] = pcm[:, :2]
        self.audio.set_song_pcm(buf, sr)
        self._mixer_holds = ("segment", wave_path)
        self._swap_keep_path = wave_path
        return True

    def _start_waveform_decode(self, wave_path, audition=False):
        self._decode_seq += 1
        seq = self._decode_seq
        self._decode_audition = bool(audition)
        pre = self._pre
        if pre is not None and pre[0] == wave_path and not audition:
            # 先読みしてあるもの。読み直さずにそれを渡す(届いていなければ待つ)。
            detach_worker(self._decode_worker)
            self._decode_worker = None
            self._decoding_path = wave_path
            if pre[1] is not None:
                QTimer.singleShot(0, self._use_predecoded)
            else:
                self._pre_waiting = True
            return
        self._decoding_path = wave_path
        # 曲は1回だけデコードし、ステレオ PCM(ミキサー用)と波形ピーク/長さ
        # (波形表示用)を同時に得る。レガシー経路では PCM を無視してピークだけ使う。
        # 直前のデコードがまだ走っている状態で self._decode_worker を上書きすると、
        # 走行中の QThread への最後の参照が消えて GC され
        # "QThread: Destroyed while thread is still running" で落ちる
        # (ファイルAを開いた直後にファイルBを開く、で普通に起きる)。
        # 走り終わるまでプロセス側の待機所で保持する。
        detach_worker(self._decode_worker)
        self._decode_worker = None
        self._swap_keep_path = None

        worker = SongDecodeWorker(wave_path, cache=self.decode_cache)
        worker.path = wave_path
        worker.decoded.connect(
            lambda pcm, sr, peaks, dur, mips, p=wave_path, a=bool(audition), s=seq:
            self._on_decoded(p, pcm, sr, peaks, dur, mips, audition=a, seq=s))
        worker.failed.connect(
            lambda msg, p=wave_path, s=seq: self._on_decode_failed(p, msg, seq=s))
        self._decode_worker = worker
        worker.start()

    def _on_decoded(self, path, pcm, sr, peaks, duration, mips, audition=False, seq=None):
        # 本編の音源だけでなく、選曲画面の試聴/BGM(load_wave_only)で読んだ
        # ものも受け取る。ここで弾いていたせいで、試聴用に読んだ音の長さが
        # いつまでも 0 のままになり、**BGM が鳴らなくなっていた**。
        if (seq is not None and seq != self._decode_seq
                and (audition or self._decode_audition)):
            # 試聴と本編が同じ音源を読み合ったときの、追い越された結果。
            # 受け取ると「読めた」の知らせが早く出て、違う中身(助走の有無)
            # のまま鳴らしてしまう。最後に頼んだものだけを使う。
            return
        if self._decoding_path == path:
            self._decoding_path = None
        if path not in (self._current_wave_path, self._audition_wave_path):
            return
        chart = path == self._current_wave_path and not audition
        # ミップチェインは1本だけ作って両方の波形で共有する(コピーしない)。
        self._waveform_mips = mips
        # 3つの波形すべてに同じミップチェインを配る(コピーはしない)。
        # 渡し忘れると duration が 0 のままになり、波形が出ないだけでなく
        # 追従表示の view_start が曲頭にクランプされて位置が動かなくなる。
        lead = self._pcm_lead_sec if chart else 0.0
        tail = 0.0
        song_pcm = None
        if chart:
            # 後ろの余韻は音源の長さが分かったここで決める。
            if pcm is not None and sr:
                song = len(pcm) / float(sr)
            else:
                song = float(duration or 0.0)
            tail = self._post_roll_for(song)
            self._pcm_tail_sec = tail
            self._tail_sec = tail
        if chart:
            # 鳴らすほう(無音を足した1本)を先に作り、DAW の元はその中を指す
            # だけにする。別々に持つと曲データが二重になる(4分で約85MB)。
            if self._mixer_active and pcm is not None and sr:
                song_pcm = self._with_lead(pcm, sr, path)
                if song_pcm is not pcm:
                    at = max(0, int(round(float(lead) * float(sr))))
                    pcm = song_pcm[at:at + len(pcm)]
            # DAW が切り貼りする元(読み込んだときの PCM。助走は付いていない)。
            self._daw_pcm = pcm
            self._daw_sr = int(sr or 0)
            self._daw_undo = []
            self._daw_redo = []
            self._daw_saved_pcm = pcm
            if self._daw_track_db or self._daw_mute:
                self.daw_set_track(0.0, False)
            if self.daw_page is not None:
                self.daw_page.reset_track()
                self.daw_page.set_track_name(os.path.basename(path))
                self._daw_sync_buttons()
        for wf in self._waveforms():
            if wf is None:
                continue
            wf.set_wave_lead(lead)
            wf.set_wave_tail(tail)
            wf.set_mips(mips)
        # ミキサー経路: デコード済みステレオ PCM をミキサーへ渡す(ここで
        # durationChanged / LoadedMedia が出て再生ボタンが有効になる)。
        if self._mixer_active:
            keep = not chart and self._swap_keep_path == path
            self._swap_keep_path = None
            if keep:
                # 先に読んだ一部分を鳴らしている(Player の試聴)。止めずに
                # 位置を保ったまま全体へ差し替える。
                self.audio.set_song_pcm(pcm, sr, keep_position=True)
            else:
                self.audio.set_song_pcm(
                    song_pcm if song_pcm is not None
                    else self._with_lead(pcm, sr, path, audition=not chart), sr)
            self._mixer_holds = ("chart" if chart else "audition", path)
            # 開いた直後はシークバーの一番左(助走の頭)に置く(利用者の指定
            # 2026-12-04)。以前は音源の頭(= 1小節目の直前)へ置き直していた。
            if lead > 0 and self.audio.position() <= 0:
                self._seek_ms(0)
        self.status_label.setText(self._silent_note or "")
        # 知らせるのは**全部済ませてから**。ミキサーへ PCM を渡す前に出すと、
        # 受け取った側が play() を呼んでも鳴らない(実際にそうなっていた)。
        self.songReady.emit(path)

    def _on_audio_error(self, msg: str):
        """音声コールバックが例外で止まった(=以後ずっと無音)ことの通知。
        engine 側で1回しか出ないので、ここでは素直に表示するだけ。"""
        self.status_label.setText(
            f"音声の再生が停止しました(内部エラー): {msg} / アプリを再起動してください。")

    def _on_sfx_load_failed(self, name: str):
        self.status_label.setText(
            f"打音ファイルを読み込めませんでした: {name} / 既定の音に戻しました。")

    def shutdown_audio(self):
        """アプリ終了時に音声デバイスを確定的に閉じる。MainWindow.closeEvent
        から呼ぶ。ミキサー経路(MixerAudioEngine)だけが close() を持つので、
        レガシー経路(AudioEngine)では何もしない。デコード中のスレッドが
        あれば、GC で落ちないよう待機所へ逃がしておく。"""
        try:
            self.audio.pause()
        except Exception:  # noqa: BLE001
            pass
        close = getattr(self.audio, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass
        detach_worker(self._decode_worker)
        self._decode_worker = None
        self.cancel_predecode(restart=False)

    def _on_decode_failed(self, path, msg, seq=None):
        # 失敗でも「読み込み中」は解く(残ると is_decoding() がずっと真で、
        # 試聴の「読めたら鳴らす」予約がいつまでも待ち続ける)。
        if self._decoding_path == path and (seq is None or seq == self._decode_seq):
            self._decoding_path = None
        if path != self._current_wave_path:
            return
        self.status_label.setText(f"波形の読み込みに失敗しました: {msg}")
        # ミキサー経路ではデコードが LoadedMedia の出どころなので、失敗したら
        # ここで幕を降ろさないと「Loading Now」が出たままになる。
        self.chart_preview.set_loading(False)

    # ------------------------------------------------------------------
    # Playback
    # ------------------------------------------------------------------
    #: シークした行き先(ms)と、こだまを捨てる期限。_seek_padded を参照。
    _seek_target_ms = -10 ** 9
    _seek_echo_until = 0.0
    #: 再生中に窓のふつうの部品(シークバー・時刻・fps 表示)を合わせる間合い(秒)。
    #: 4 回/秒。シークバーの赤い線は1画素動くのに曲の長さ次第で 0.1 秒前後
    #: かかるので、これより細かくしても見た目はほとんど変わらない。
    RASTER_UI_PLAY_SEC = 0.25
    _last_raster_ui = 0.0
    #: 再生中に命令パネルの数値を合わせる間合い(秒)。密な譜面ではハイスピが
    #: 数拍ごとに変わり、そのたびに欄を塗り直して窓ぜんたいの合成になる。
    PANEL_PLAY_SYNC_SEC = 0.5
    _last_panel_sync = 0.0

    def _on_position_changed(self, ms, manual=False):
        # Throttle to ~30Hz while playing so the 60Hz position feed doesn't
        # crowd the GUI thread and unevenly delay the preview's own redraw
        # timer (which is what caused the "60fps but juddery" microstutter).
        # The preview extrapolates smoothly between these anchors, so 30Hz
        # drift correction is imperceptible; the playhead/label/slider are
        # equally fine at 30Hz. Not throttled when paused/seeking (rare calls).
        playing = self.audio.is_playing()
        if getattr(self, '_issuing_seek', False):
            return                      # seek()自身が同期で出す旧位置
        now = _time.monotonic()
        expected = self._seek_expected_ms(playing)
        if (not manual and now < self._seek_echo_until
                and abs(int(ms) - expected) > 150):
            return                      # 再生中もシーク前の通知で上書きしない
        if playing and not manual:
            now = _time.monotonic()
            if now - self._last_pos_ui_wall < 0.030:
                return
            self._last_pos_ui_wall = now
        self.waveform.set_position(ms / 1000.0)
        # 試聴中(set_audition)は音だけ鳴らし、譜面は動かさない。ここで
        # playing=True を渡すとレーンが走り出し、風船の破裂音
        # (_scan_balloon_pops)が試聴に混ざる。ゲーム画面の波形・作譜ペインも
        # 試聴の位置へは動かさない。
        audition = bool(getattr(self, "_audition", False))
        # 再生中は作譜モードの波形をレーンの 120fps クロック(frame_cb →
        # set_position_smooth)で駆動するので、ここでは触らない(30fpsの生値と
        # 120fpsの外挿値が競合してカクつくのを避ける)。停止/一時停止/シーク中
        # だけこちらで反映する。
        if not playing and not audition:
            self.game_waveform.set_position(ms / 1000.0)
            # 作譜ペインにも渡す。ここが抜けていて、停止中にカーソルを動かすと
            # 音源はシークされるのに、作譜ペインの赤い線と表示が元の位置に
            # 取り残されていた(再生中はレーンの frame_cb が届くので気づかない)。
            ce = getattr(self, "chart_edit", None)
            if ce is not None:
                ce.set_position(ms / 1000.0)
        self.chart_preview.set_playback(ms / 1000.0, playing and not audition)
        # 命令パネルの数値を、いまカーソルが居る場所の値に合わせ続ける
        # (利用者の指定 2026-10-03: 移動したとき・再生したときに、その位置の
        #  数値が出ていてほしい)。触っている欄は書き換えない(set_values)。
        #
        # **ここから下(パネル・時刻・シークバー・fps 表示)は窓のふつうの部品。**
        # 窓に QOpenGLWidget が居ると、ふつうの部品をほんの少し塗り直すだけで
        # 窓ぜんたいの合成になり、そのコマが 8ms ほど延びる(作譜で引っかかる
        # 正体。調べた結果 2026-11-14)。再生中は RASTER_UI_PLAY_SEC ごとに
        # **まとめて1回**だけ合わせる。同じ呼び出しの中で書き換えれば Qt は
        # 1回の合成に束ねるので、ばらばらの間合いで払うより引っかかりが減る。
        # 止まっているとき・シークしたとき(manual)は今までどおりその場で
        # ぴったり合わせる(利用者の承認 2026-11-14)。
        if playing and not manual:
            now2 = _time.monotonic()
            if now2 - self._last_raster_ui < self.RASTER_UI_PLAY_SEC:
                return
            self._last_raster_ui = now2
            if now2 - self._last_panel_sync >= self.PANEL_PLAY_SYNC_SEC:
                self._last_panel_sync = now2
                self._sync_command_panel()
            if _time.perf_counter() - self._fps_prev[0] >= 0.5:
                self._update_fps_label(from_play=True)
        elif playing:
            self._last_panel_sync = _time.monotonic()
            self._sync_command_panel()
        # 表示する時刻は**音源の頭を 0:00**にする。頭へ足した助走ぶんは
        # 引いて見せるので、曲の長さも今までと同じ数字になる。
        lead_ms = int(self._lead_sec * 1000)
        self.time_label.setText(
            "%s / %s" % (_fmt_time(ms - lead_ms),
                         _fmt_time(self._song_ms())))
        if not self.seek_slider.isSliderDown():
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(ms)
            self.seek_slider.blockSignals(False)
        self._sync_minimap(ms)

    def _on_duration_changed(self, ms):
        self._duration_ms = ms
        self.seek_slider.setRange(0, max(0, ms))
        mm = getattr(self, "minimap", None)
        if mm is not None:
            mm.set_duration(ms / 1000.0)
            self.lbl_mm_all.setText(_fmt_time(self._song_ms()))
        if self.duration_ready_cb:
            self.duration_ready_cb()

    def duration_seconds(self) -> float:
        """ミキサーに渡した音の長さ。頭に足した助走ぶんを**含む**。"""
        return self._duration_ms / 1000.0

    def song_duration_seconds(self) -> float:
        """音源そのものの長さ(助走も後ろの余韻も含まない)。

        「曲の長さ」が要る所(録画の尺など)はこちら。録画は元の音源ファイルを
        そのまま使うので、助走ぶん長い値を渡すと後ろに空白が付く。"""
        return max(0.0, self.duration_seconds() - self._lead_sec
                   - self._tail_sec)

    def _song_ms(self):
        """時刻の表示の分母(曲の長さ, ms)。助走と後ろの余韻は数えない。"""
        return max(0, int(round(self.song_duration_seconds() * 1000)))

    def wave_path(self):
        """いま読み込んでいる音源(WAVE)のフルパス。未読込なら None。
        動画書き出しが同じ音源を自前でデコードするのに使う。"""
        return self._current_wave_path

    def set_audition(self, on: bool):
        """試聴モード。**譜面は動かさず、音だけ鳴らす。**

        Player の選曲画面は、選曲BGM や DEMOSTART を「譜面の音源とまったく
        同じ経路」(ミキサーに PCM を渡す)で鳴らしている。ところが再生が
        始まると playingChanged が飛び、譜面プレビューまで一緒に走り出す。
        再生窓を閉じたあとで別の曲を読み込むと、鳴っているのは新しい曲の
        音源なのに、譜面と打音は**前の譜面のまま**進む — 「音源と打音が
        同時に鳴っている」の正体がこれ。

        試聴のあいだは譜面を止めたままにし、打音の予定も空にしておく。
        予定は次に譜面を読んだときに入り直るので、戻す処理は要らない。"""
        self._audition = bool(on)
        if not on:
            return
        try:
            self.chart_preview.set_playback(self.audio.position() / 1000.0, False)
        except Exception:  # noqa: BLE001
            pass
        try:
            # ミキサー経路では打音は予定表から鳴るので、止めるにはこれを空に
            # する(engine.set_enabled だと選曲画面のクリック音まで消える)。
            self.hit_sounds.set_schedule([], 0.0)
        except Exception:  # noqa: BLE001
            pass

    def _on_playing_changed(self, playing):
        if playing and not self.editor_auto:
            # 叩いた所より前から流し直したら、叩いた記録は初めから。
            st = self.chart_preview.play_state()
            try:
                now = self.chart_preview._current_chart_time()
                last = st._times[st._cursor - 1] if st is not None and st._cursor else None
                if st is not None and (last is not None and now < last
                                       or st.last_press is not None and now < st.last_press[0]):
                    self._rebuild_editor_play()
            except Exception:  # noqa: BLE001
                pass
        if self._embedded:
            self.btn_play.setText("❚❚" if playing else "▶")
            # 再生中だけ主役の色(アクセント色のグラデーション)。
            self.btn_play.setObjectName("accentButton" if playing else "")
            self.btn_play.style().unpolish(self.btn_play)
            self.btn_play.style().polish(self.btn_play)
        else:
            self.btn_play.setText("一時停止" if playing else "再生")
        # 再生中は作譜ペインの黄色いカーソルを消し、赤い線だけにする。
        ce = getattr(self, "chart_edit", None)
        if ce is not None:
            ce.set_playing(playing and not getattr(self, "_audition", False))
        if getattr(self, "_audition", False):
            # 試聴中。音は鳴らすが譜面は動かさない(set_audition 参照)。
            self.chart_preview.set_playback(self.audio.position() / 1000.0, False)
            return
        ms = self.audio.position()
        expected = self._seek_expected_ms(playing)
        if (_time.monotonic() < self._seek_echo_until and abs(ms - expected) > 150):
            ms = expected
        self.chart_preview.set_playback(ms / 1000.0, playing)
        if not playing and self.refresh_preview_cb:
            # Reload from the current editor content (not whatever was last
            # cached) so edits made while playing/paused show up immediately
            # once playback stops, instead of waiting for the next cursor
            # move or edit to trigger a refresh.
            self.refresh_preview_cb()

    def _on_media_status_changed(self, status):
        from PySide6.QtMultimedia import QMediaPlayer
        Status = QMediaPlayer.MediaStatus
        if status in (Status.LoadingMedia, Status.NoMedia):
            self.btn_play.setEnabled(False)
            self.chart_preview.set_loading(True)
            self.status_label.setText("音源を読み込み中...")
        elif status == Status.InvalidMedia:
            self.btn_play.setEnabled(False)
            self.chart_preview.set_loading(False)
            self.status_label.setText("音源を再生できません(未対応の形式など)。")
        elif status in (Status.LoadedMedia, Status.BufferedMedia, Status.EndOfMedia):
            self.btn_play.setEnabled(True)
            self.chart_preview.set_loading(False)
            if self._silent_note:
                self.status_label.setText(self._silent_note)
            elif self.status_label.text() == "音源を読み込み中...":
                self.status_label.setText("")

    #: 譜面が始まる前に足しておく無音(助走)の秒数。
    #: これを足すと、音源が始まる前・1小節目より前にも赤い線を置ける
    #: (利用者の希望 2026-11-05「普通にどこでも再生できるようにして欲しい」)。
    _PREROLL_SEC = 3.0

    def _lead_for(self, offset, silent=False):
        """その譜面に足す助走の秒数。

        OFFSET が正だと1小節目が音源の頭より前に来るので、そのぶん余分に
        足す。ミキサー経路でないとき(sounddevice が開けずレガシーへ落ちた
        とき)はデコード済み PCM を触れないので、本物の音源には助走を足さない
        (無音のほうは WAV そのものに焼いてある)。"""
        try:
            off = float(offset or 0.0)
        except (TypeError, ValueError):
            off = 0.0
        if not silent and not self._mixer_active:
            return 0.0
        return self._PREROLL_SEC + max(0.0, off)

    def _grid_offset(self, offset=None):
        """波形・レーン・メトロノーム・打音へ渡す OFFSET。

        渡す先はどれも同じ約束で動いている —
        **音の時刻 = 譜面の時刻 - offset**(WaveformWidget._apply_offset_local /
        ChartPreview._current_chart_time / MetronomeEngine.set_schedule /
        HitSoundEngine.set_schedule のどれもこの式)。頭へ助走を足すと音の
        時刻だけが後ろへずれるので、offset は**引く**。作譜ペインと同じ値
        (_edit_offset)になる。

        無音の譜面のときから**足して**いたが、それだと向きが逆だった
        (実測 2026-11-05: レーンが譜面の 0秒を音の -2秒だと思っていた)。
        作譜ペインだけは ①③ の直しで引く側へ回っていたので、ペインの
        赤い線だけが合っていた。"""
        return self._edit_offset(offset)

    def _edit_offset(self, offset=None):
        """譜面の時刻を音の時刻へ直すための OFFSET。助走ぶんを引く。

        音源が無い譜面は無音の音源を作って鳴らすが、その頭に助走
        (_SILENT_LEAD_SEC)を足してある。_on_position_changed がペインへ
        渡す位置は**助走ぶん進んだ音の時刻**なのに、ペインの目盛りは
        素の OFFSET のままだったので、赤い線だけが助走ぶん先に立って
        いた。1小節目から再生できない・押した位置に関係なく先へ行く・
        手前を押しても戻らない、は全部これ(利用者の報告 2026-11-05)。

        ペインの約束は「音の時刻 = 譜面の時刻 - offset」。音のほうが
        助走ぶん後ろへずれるので**引く**。音源がある譜面では助走は 0 なので
        今までと同じ値になる。
        """
        v = self.spin_offset.value() if offset is None else float(offset)
        return v - self._lead_sec

    def _seek_expected_ms(self, playing):
        elapsed = max(0.0, _time.monotonic() - getattr(self, '_seek_started', _time.monotonic()))
        rate = getattr(self.chart_preview, '_playback_rate', 1.0)
        return self._seek_target_ms + (elapsed * 1000 * rate if playing else 0)

    def _seek_ms(self, ms):
        """音の位置(ms)へ飛ぶ。**シークはぜんぶここを通す。**

        ミキサーの seek は別スレッドへ投げてから「いまの位置」を知らせる
        ので、**シーク前の位置**が1回こだまで返ってくる。止めているあいだ
        それを真に受けると、赤い線も景色もいったん前の所へ飛んでから戻る
        (利用者の報告 2026-11-07「下のバーで移動しようとすると線だけ動いて、
        見ている背景が移動しない」)。行き先を控えてしばらく離れた知らせを
        捨て、行き先はその場で画面へ流す。
        """
        ms = max(0, int(ms))
        self._seek_target_ms = ms
        self._seek_started = _time.monotonic()
        self._seek_echo_until = self._seek_started + 0.35
        self._issuing_seek = True
        try:
            self.audio.seek(ms)
        finally:
            self._issuing_seek = False
        self._on_position_changed(ms, manual=True)

    def lead_seconds(self):
        """音の頭に足している無音(助走)の秒数。"""
        return self._lead_sec

    def _audio_ms(self, seconds):
        """譜面の時刻(秒) → 音の位置(ms)。無音の助走ぶんだけ後ろへずらす。"""
        return max(0, int((float(seconds) + self._lead_sec) * 1000))

    def _seek_padded(self, seconds):
        """**助走を含んだ音源の時刻**でシークする。

        レーン(chart_preview の _nav_points)と波形は、助走ぶんを足した
        「音源そのものの時刻」で物を言う。ここへ _audio_ms を通すと助走を
        二重に足してしまい、1小節戻したつもりがほぼ同じ所へ着いていた
        (利用者の報告 2026-11-07「再生中に戻そうとすると一瞬だけ後ろに
        戻って、また再生中の場所に引き戻される」)。助走を入れる前は
        0 秒だったので両方の数え方が一致していて、表に出ていなかった。

        譜面の時刻で頼む側は seek_to_seconds / _audio_ms のまま。
        """
        ms = max(0, int(float(seconds) * 1000))
        self._seek_ms(ms)
        # **その場で画面へも知らせる。** ミキサーの seek は別スレッドへ
        # 投げるだけなので、position() はしばらく前の値を返す。待っていると
        # 赤い線も景色も1手遅れて動く(止めているあいだは次の知らせが来ない
        # ので、動かないまま)。利用者の報告 2026-11-07「下のバーで移動
        # しようとすると線だけ動いて、見ている背景が移動しない」。
        self._on_position_changed(ms)

    def _on_stop(self):
        self.audio.stop()
        self._seek_ms(self._audio_ms(0))

    def _on_seek_requested(self, seconds):
        # 波形の x から出した時刻は**助走を含んだ音源の時刻**(set_wave_lead)。
        self._seek_padded(seconds)

    def _on_edit_cursor_moved(self, seconds):
        """作譜ペインで編集カーソルを動かした。音源をそこへシークし、停止中は
        上のレーンにも同じ時刻を直接渡す。

        MixerAudioEngine.seek() はシークを音声スレッドへ投げた直後に
        **シーク前の位置** を positionChanged で出す(実測)。停止中はそのあと
        位置が届かないこともあり、レーンだけが1つ前の場所に取り残されていた。
        seek() の中で出た古い位置を、ここで正しい時刻で上書きする。"""
        # **ここへ来る seconds は作譜ペインの時刻 = 音の時刻**
        # (_edit_offset が助走ぶんを織り込んである)。_audio_ms を通すと
        # 助走を二重に足してしまう(利用者の報告 2026-11-05)。
        self._seek_ms(max(0, int(float(seconds) * 1000)))
        if not self.audio.is_playing():
            self.chart_preview.set_playback(seconds, False)
        # 命令パネルの値も、その位置で効いている値に合わせる。
        # ここはカーソルを動かすたびに通るので、続けて来るぶんはまとめる。
        self._queue_command_panel_sync()

    #: 譜面の中身から全部を組み直してもらう呼び出し(main_window が差す)。
    reload_all_cb = None

    def reload_wave(self):
        """音源を読み直す(**道筋が同じでも**)。

        合作で音源が後から降ってきたとき(譜面が指す道筋は最初から
        決まっているので、素通りすると永遠に読まれない)と、
        「音声を再接続」を押したときに使う。"""
        self._wave_reload = True
        cb = self.reload_all_cb
        if cb is not None:
            cb()

    def seek_to_seconds(self, seconds: float, play: bool = True):
        """その秒へ移る。既定ではそのまま鳴らし始める。

        play=False は**見る所だけ変えたいとき**。合作の視点追従が
        これを使う。鳴らしてしまうと、編集者が止めた直後に届いた
        「ここに居る」でこちらだけ再生が戻ってしまう(実測 2026-10-24:
        スマホが止めても PC が流れ続けた)。"""
        self._seek_ms(self._audio_ms(seconds))
        if play:
            self._play()

    def _on_seek_cursor(self):
        if self.seek_cursor_cb is None:
            return
        seconds = self.seek_cursor_cb()
        if seconds is None:
            self.status_label.setText("カーソルが譜面データ(#START〜#END)の中にありません。")
            return
        self.seek_to_seconds(seconds)

    def _on_metronome_toggled(self, checked):
        self.metronome.set_enabled(checked)
        # ON のあいだは主役の色(accentButton)。統合画面でも同じ — 以前は細い
        # 青い枠だけ(2026-11-11)だったが、右下の段を「ガラスと光」にした
        # とき(2026-11-12)に、ON のボタンはアクセント色のグラデーションで
        # そろえた(打音・再生中の ▶ と同じ約束)。
        self.btn_metronome.setObjectName("accentButton" if checked else "")
        self.btn_metronome.style().unpolish(self.btn_metronome)
        self.btn_metronome.style().polish(self.btn_metronome)

    @staticmethod
    def _style_toggle(btn):
        """押されている間は青(アクセント)のボタンにする。打音と同じ見た目。"""
        btn.setObjectName("accentButton" if btn.isChecked() else "")
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _on_clear_voice_toggled(self, checked):
        self.config_data["clear_voice_enabled"] = bool(checked)
        self._style_toggle(self.btn_clear_voice)
        if self.save_settings_cb is not None:
            self.save_settings_cb()

    def _on_hit_sounds_toggled(self, checked):
        self.hit_sounds.set_enabled(checked)
        # 風船の音も「叩いて出る音」なので一緒に消す(利用者の報告
        # 2026-10-08: 打音を消しても風船だけ鳴っていた)。
        try:
            self.chart_preview.set_pop_enabled(checked)
        except Exception:  # noqa: BLE001
            pass
        self.btn_hit_sounds.setObjectName("accentButton" if checked else "")
        self.btn_hit_sounds.style().unpolish(self.btn_hit_sounds)
        self.btn_hit_sounds.style().polish(self.btn_hit_sounds)

    # ------------------------------------------------------------------
    # Editor のオート ON/OFF(F1)。OFF なら自分で叩く(演奏モードの画面は
    # D F J K で判定、作譜モードは叩けず、音符は不可で流れる)。
    #: オートか。Player の PreviewDock は使わない(いつも True のまま)。
    editor_auto = True
    _last_preview_data = None

    def _rebuild_editor_play(self):
        from neotja.player.play_state import PlayState
        data = self._last_preview_data
        try:
            roll = float((self.config_data or {}).get("roll_speed", 45))
        except Exception:  # noqa: BLE001
            roll = 45.0
        # インプットラグは Player を一度開くまで入らなかったので、ここでも読む。
        from neotja.player.core import input_lag_sec
        self.chart_preview.input_lag_sec = input_lag_sec(self.config_data or {})
        self.set_play_state(PlayState(data, roll) if data else None)
        self._sync_editor_pads()

    def _sync_editor_pads(self):
        """作譜モードでは打面を受けない(オート OFF でも叩けない)。"""
        in_edit = (self.MODE_EDIT is not None
                   and self.bottom_stack.currentIndex() == self.MODE_EDIT)
        self.chart_preview.pads_enabled = not in_edit

    def toggle_editor_auto(self):
        """F1: オート ON/OFF。"""
        self.editor_auto = not self.editor_auto
        if self.editor_auto:
            self.set_play_state(None)
        else:
            self._rebuild_editor_play()
        self.chart_preview.show_toast("オート : %s" % ("ON" if self.editor_auto else "OFF"))

    def toggle_hit_sounds(self):
        """Flips the 打音(hit sounds) button; routed through toggled so the
        existing _on_hit_sounds_toggled handler updates enabled state and
        appearance in one place. Used by MainWindow's F1 shortcut."""
        on = not self.btn_hit_sounds.isChecked()
        self.btn_hit_sounds.setChecked(on)
        # F1 は再生中でも窓の外からでも効くので、レーンを見たまま結果が分かるよう
        # プレビュー上に出す(音のない箇所では切り替わったか分からないため)。
        self.chart_preview.show_toast(f"打音 : {'ON' if on else 'OFF'}")

    def set_metronome_clicks(self, clicks):
        self._editor_metronome_clicks = clicks or []
        self.metronome.set_schedule(self._editor_metronome_clicks,
                                    self._grid_offset())
        self.waveform.set_beat_grid(self._editor_bpm, self._grid_offset(),
                                    self._editor_metronome_clicks)
        self._set_game_grid(self._editor_bpm, self.spin_offset.value())

    def update_course_stats(self, course_stats):
        """難易度の情報(ノーツ数など)だけを差し替える。"""
        self.info_bar.set_static_info(self.title_label.text(),
                                      self._editor_subtitle, course_stats)

    def apply_note_patch(self, content, data):
        """作譜で1音だけ変えた譜面(edit_fast で直したもの)を貼る。

        refresh_from_content のうち、音符と小節に関わる所だけをやる。
        ヘッダ・音源・命令・コースの札は変わっていないので触らない
        (全部やり直すと密な譜面で 50ms 止まり、置いてすぐ再生すると
        待たされていた)。"""
        self._tja_content = content or ""
        bars_changed = (data.get("bar_times")
                        != (self._last_preview_data or {}).get("bar_times"))
        self._last_preview_data = data
        if not self.editor_auto:
            self._rebuild_editor_play()
        try:
            from neotja.recorder import chart_end_seconds
            self._chart_end_audio = float(chart_end_seconds(
                data, self._editor_offset or 0.0, 0.0))
        except Exception:  # noqa: BLE001
            pass
        self._editor_notes = hit_notes_from_preview(data)
        self._preview_notes = list(data.get("notes", []))
        self.game_waveform.set_notes(self._preview_notes)
        self.chart_edit.set_notes(self._preview_notes)
        if bars_changed:
            gogo = list(data.get("gogo_regions", []))
            if gogo != self._preview_commands[3]:
                c = list(self._preview_commands)
                c[3] = gogo
                self._preview_commands = tuple(c)
                self.game_waveform.set_commands(*self._preview_commands)
                self.chart_edit.set_commands(*self._preview_commands)
            self.chart_edit.set_bar_times(data.get("bar_times", []),
                                          self._edit_offset())
            src = (data.get("bar_times", []), data.get("bpm_changes", []))
            if src != self._game_grid_src:
                self._game_grid_clicks = self._bar_grid_clicks(*src)
                self._game_grid_src = src
            self._set_game_grid(self._editor_bpm, self.spin_offset.value())
            self._take_bar_lines(data)
        self._sync_lane_selection()
        self._push_minimap_chart()
        self._apply_hit_schedule(self._grid_offset())
        self.chart_preview.set_preview_data(data)
        self.game_screen.set_chart(data, data.get("course_key"))
        self._preload_end_sounds()

    def set_preview_data(self, data, course_stats=None):
        data = data or {}
        # 打音の組み立ては hit_notes_from_preview 1か所にまとめてある
        # (refresh_from_content と同じ音になるように)。
        self._editor_notes = hit_notes_from_preview(data)
        self._preview_notes = list(data.get("notes", []))
        self._preview_spans = (list(data.get("rolls", [])),
                               list(data.get("balloons", [])),
                               list(data.get("kusudamas", [])))
        self._preview_commands = (list(data.get("bpm_changes", [])),
                                  list(data.get("scroll_changes", [])),
                                  list(data.get("measure_changes", [])),
                                  list(data.get("gogo_regions", [])),
                                  list(data.get("lyrics", [])))
        self.game_waveform.set_notes(self._preview_notes)  # 音声波形: 波形の下に譜面
        self.game_waveform.set_spans(*self._preview_spans)
        self.game_waveform.set_commands(*self._preview_commands)
        # 作譜モードの編集ペインにも同じものを流す。加えて小節の開始時刻を渡す
        # (カーソルの住所計算に要る)。正式な解析が届いたので暫定表示は捨てる。
        self.chart_edit.set_notes(self._preview_notes)
        self.chart_edit.set_spans(*self._preview_spans)
        self.chart_edit.set_open_spans(data.get("open_spans", []))
        self.chart_edit.set_commands(*self._preview_commands)
        self.chart_edit.set_region_marks(data.get("region_marks", []))
        self.chart_edit.set_bar_times(data.get("bar_times", []),
                                      self._edit_offset())
        self.chart_edit.clear_pending()
        # 命令が増減/変化したので、パネルの値と「追加/変更」も見直す。
        self._sync_command_panel()
        # 音符が動いたかもしれないので、上のレーンの選択も引き直す。
        self._sync_lane_selection()
        self._push_minimap_chart()
        self._apply_hit_schedule(self._grid_offset())
        self._take_bar_lines(data)
        self.chart_preview.set_preview_data(data)
        self.info_bar.set_course_info(data.get("course_label"), data.get("course_color"), data.get("level"))
        self._set_lane_course_label(data.get("course_label"), data.get("course_color"))
        self.game_screen.set_chart(data, data.get("course_key"))
        self._preload_end_sounds()
        self.info_bar.set_branch_info(data.get("branch_level"), data.get("has_branches"))
        if self.command_panel is not None:
            self.command_panel.set_branch(data.get("branch_level"),
                                          data.get("has_branches"))
        self.chart_edit.set_branch(data.get("branch_level"),
                                   data.get("has_branches"))
        self.info_bar.set_static_info(self.title_label.text(), self._editor_subtitle, course_stats)
        self._sync_title_page(self.title_label.text(), self._editor_subtitle)

    def set_hit_sound_files(self, don_path: str, ka_path: str):
        self.hit_sounds.set_sound_files(don_path, ka_path)

    # ------------------------------------------------------------------
    # Volume
    # ------------------------------------------------------------------
    def _play_feedback_sound(self, kind: str):
        """操作フィードバックのドン/カ(kind='don'|'ka')を単発で鳴らす。打音
        エンジンの play_once を使う(打音がオフのときは鳴らない)。"""
        if kind == "pop" and not self._mixer_active:
            # 旧経路(audio_backend=qt)は割れる音を画面側の QSoundEffect が持つ。
            try:
                self.chart_preview.play_pop_now()
            except Exception:  # noqa: BLE001
                pass
            return
        try:
            self.hit_sounds.play_once(kind)
        except Exception:
            pass

    #: 再生を始める直前に呼ぶもの(MainWindow.flush_pending_preview)。
    #: 直前の編集は 600ms 待ってから解析し、それからレーンへ貼るので、
    #: 編集してすぐ再生すると古い譜面が流れていた(利用者の報告 2026-11-14)。
    before_play_cb = None

    def _flush_before_play(self):
        """待たせてある編集をレーンへ反映する。環境設定で切れる
        (play_reflect_edits。既定は入。2026-12-21 利用者)。作譜の1音は速い道で
        直してあるので、ここはふつう何もせずに抜ける。"""
        if not self.config_data.get("play_reflect_edits", True):
            return
        cb = self.before_play_cb
        if cb is None:
            return
        try:
            cb()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()

    def _play(self):
        """再生する。すべての「再生」の入り口はここを通す。"""
        self._flush_before_play()
        self.audio.play()

    def _toggle_play_pause(self):
        """再生/一時停止の切り替え。止めるときは反映しない(待たせない)。"""
        if not self.audio.is_playing():
            self._flush_before_play()
        self.audio.toggle_play_pause()

    def _play_fadein(self, measure_time: float, lead: float = 1.0):
        """f/j 再生: 小節頭の少し前(measure_time - lead 秒)へシークして通常音量
        で再生する。リード中(開始位置に達するまで)は打音(SE)を止め、譜面も
        隠す(隠すのは chart_preview 側)。開始位置に達したら _end_fadein で SE を
        元に戻す。音源はそのまま鳴らして「頭出しの助走」を聞かせる。"""
        start = max(-self._lead_sec, measure_time - lead)
        # リード中は「開始位置より前の打音だけ」を黙らせる。以前は打音エンジン
        # ごと enabled=False にして到達時に戻していたが、それだと開始位置
        # ちょうどの1打目まで消えていた(戻すのが間に合わない)。ここで先に
        # 境目を渡しておけば、助走ぶんだけ黙って1打目から鳴る。
        self._set_hit_mute_before(measure_time)
        self._seek_ms(self._audio_ms(start))
        self._play()

    def _end_fadein(self):
        """リード表示の終わり(再生位置が開始位置に到達 or 操作でキャンセル)。
        打音の抑制を解除する。"""
        self._set_hit_mute_before(None)

    def _set_hit_mute_before(self, audio_time):
        """打音エンジン(ミキサー/レガシーどちらでも)に抑制の境目を伝える。"""
        setter = getattr(self.hit_sounds, "set_mute_before", None)
        if setter is not None:
            setter(audio_time)

    def set_master_volume(self, volume: float):
        """マスターボリューム(0.0-1.0)を保存コールバックを呼ばずに設定する
        (settings.json の master_volume 復元用)。"""
        self._master_volume = max(0.0, min(1.0, float(volume)))
        self._apply_master_volume()
        self.master_volume_slider.blockSignals(True)
        self.master_volume_slider.setValue(round(self._master_volume * 100))
        self.master_volume_slider.blockSignals(False)
        self.lbl_master_volume.setText(f"{round(self._master_volume * 100)}%")

    def _on_master_volume_changed(self, value):
        self._master_volume = value / 100.0
        self._apply_master_volume()
        self.lbl_master_volume.setText(f"{value}%")
        if self.master_volume_cb:
            self.master_volume_cb(self._master_volume)

    def _apply_master_volume(self):
        """マスターを両経路へ流す。ミキサーでは MixerCore が曲にもボイスにも
        一様に掛けてくれるので投げるだけ。レガシーは曲(QAudioOutput)は engine
        側で掛かるが、効果音(QSoundEffect)は自前で掛ける必要がある。"""
        setter = getattr(self.audio, "set_master_volume", None)
        if setter is not None:
            setter(self._master_volume)
        self._apply_legacy_sfx_volume()

    def _apply_legacy_sfx_volume(self):
        """効果音へ「マスター × SE比率」を反映する。

        打音とメトロノームはミキサー経路なら MixerCore が掛けてくれるので
        レガシーのときだけ。**風船の破裂音は両方の経路でミキサーを通らない**
        (QSoundEffect で直に鳴らしている)ので、必ずここで渡す。
        """
        # 風船の破裂音は1本ぶんしか鳴らないので、同時再生でも倍率を掛けない。
        try:
            self.chart_preview.set_pop_volume(
                self._master_volume * self._sfx_ratio)
        except Exception:  # noqa: BLE001
            pass
        if self._mixer_active:
            return
        v = self._master_volume * self._sfx_effective()
        # レガシー経路は 1.0 を超えられないので、打音の倍率はそこで頭打ち。
        for engine, g in ((self.hit_sounds, self._hit_gain()),
                          (self.metronome, 1.0)):
            setter = getattr(engine, "set_volume", None)
            if setter is not None:
                setter(min(1.0, v * g))

    # ------------------------------------------------------------------
    # 音声出力の開き直し / ワイヤレス調整
    # ------------------------------------------------------------------
    def _on_output_recovered(self, msg):
        """出力が止まって自動で開き直した(スリープ明け・USB の抜き差し)。"""
        self.status_label.setText(msg)
        try:
            self.chart_preview.show_toast(msg, 6.0)
        except Exception:  # noqa: BLE001
            pass

    def reopen_audio_output(self, device_name=None):
        """音声出力を開き直す(ボタン / 環境設定でデバイスを変えたとき)。

        成功しても失敗しても必ず利用者に見える形で結果を出す — 黙って無音の
        まま、が一番困るため。失敗時は警告ダイアログも出す。"""
        reopen = getattr(self.audio, "reopen_stream", None)
        if reopen is not None:
            # デバイスの一覧から読み直す。PortAudio は一覧を起動時に1回しか
            # 読まないので、そのままでは挿し直した USB 機器が見えず、
            # このボタンを押しても元の機器に戻れなかった。
            try:
                ok, msg = reopen(device_name, rescan=True)
            except TypeError:
                ok, msg = reopen(device_name)
        else:
            # レガシー経路(QMediaPlayer)。デバイス選択は持たないので名前は無視。
            legacy = getattr(self.audio, "reopen_output", None)
            if legacy is None:
                ok, msg = False, "この再生方式では音声出力の開き直しに対応していません。"
            else:
                ok, msg = legacy()
        self.status_label.setText(msg)
        if ok:
            # 機器を開き直しただけでは、読み込みに失敗していた音源は
            # 読まれないままになる。一緒に読み直す
            # (利用者の指定 2026-10-17)。
            self.reload_wave()
        try:
            self.chart_preview.show_toast("音声再接続: " + ("OK" if ok else "失敗"))
        except Exception:  # noqa: BLE001
            pass
        if not ok:
            QMessageBox.warning(self, "音声出力", msg)
        return ok

    def set_output_offset_ms(self, ms: float):
        """ワイヤレス調整(出力遅延の補正、ms)。曲・打音・メトロノームすべてに
        一律で効く。0 で無効と同じ。既存の BPM 依存の打音レイテンシ補正は
        そのままで、これはその上に足される。"""
        self._output_offset_ms = float(ms)
        setter = getattr(self.audio, "set_output_offset_ms", None)
        if setter is not None:
            setter(self._output_offset_ms)
        # レガシー経路のみ: 打音/メトロノームは再生位置の報告で駆動されるので、
        # 位置をずらしたぶんをスケジュール側で戻す(audio_engine 側の説明を参照)。
        sec = self._output_offset_ms / 1000.0
        for engine in (self.hit_sounds, self.metronome):
            eng_setter = getattr(engine, "set_output_offset", None)
            if eng_setter is not None:
                eng_setter(sec)

    def set_volume(self, volume: float):
        """曲の音量比率(0.0-1.0)を保存コールバックを呼ばずに設定する
        (settings.json の preview_volume 復元用)。実際に出る音量は
        マスター × この比率。"""
        self.audio.set_volume(volume * self._daw_song_factor())
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(round(volume * 100))
        self.volume_slider.blockSignals(False)
        self.lbl_volume.setText(f"{round(volume * 100)}%")

    def _on_volume_changed(self, value):
        volume = value / 100.0
        self.audio.set_volume(volume * self._daw_song_factor())
        self.lbl_volume.setText(f"{value}%")
        if self.volume_cb:
            self.volume_cb(volume)

    def set_sfx_volume(self, volume: float):
        """効果音の音量比率(0.0-1.0)を保存コールバックを呼ばずに設定
        (settings.json の sfx_volume 復元用)。実際に出る音量はマスター × この比率。"""
        self._sfx_ratio = max(0.0, min(1.0, float(volume)))
        self._apply_sfx_volume()
        self.sfx_volume_slider.blockSignals(True)
        self.sfx_volume_slider.setValue(round(volume * 100))
        self.sfx_volume_slider.blockSignals(False)
        self.lbl_sfx_volume.setText(f"{round(volume * 100)}%")

    def _on_sfx_volume_changed(self, value):
        volume = value / 100.0
        self._sfx_ratio = volume
        self._apply_sfx_volume()
        self.lbl_sfx_volume.setText(f"{value}%")
        if self.sfx_volume_cb:
            self.sfx_volume_cb(volume)

    # ------------------------------------------------------------------
    # BPM tap
    # ------------------------------------------------------------------
    def _on_tap(self):
        bpm = self.tapper.tap()
        self.lbl_tap_bpm.setText(f"{bpm:.1f}" if bpm else "--")

    # ------------------------------------------------------------------
    # OFFSET adjust
    # ------------------------------------------------------------------
    @staticmethod
    def _bar_grid_clicks(bars, bpm_changes=None):
        """波形のグリッド用クリックを作る。中身は waveform_data へ移した
        (録画側でも同じグリッドを引くため)。ここは呼び出し口だけ残す。
        bpm_changes は小節の途中の BPM 変化でビート線を刻み直すのに使う。"""
        return bar_grid_clicks(bars, bpm_changes)

    def _set_game_grid(self, bpm, offset):
        """作譜波形のグリッドを bar_times 由来のクリックで引き直す。データが
        まだ無ければメトロノーム用にフォールバック(空譜面/読み込み前)。

        offset は**素の OFFSET**(ヘッダの値)。助走ぶんは中で引く
        (音声波形も作譜ペインも同じ約束 — _grid_offset を参照)。"""
        clicks = self._game_grid_clicks or self._editor_metronome_clicks
        self.game_waveform.set_beat_grid(bpm, self._grid_offset(offset), clicks)
        # 作譜モードの編集ペインにも同じものを渡す。ここを飛ばすと編集ペインの
        # offset が 0 のままになり、親が描く音符(譜面時刻 - offset)と編集
        # グリッド/カーソルが OFFSET のぶんだけ食い違う。
        self.chart_edit.set_beat_grid(bpm, self._edit_offset(offset), clicks)

    def _wire_waveform(self, wf: WaveformWidget, sync_stereo: bool = True):
        """ドック側/ゲーム窓側の2つの WaveformWidget を同じ配線にする。
        ミップチェインは共有、OFFSET調整モードの確定値は既存の OFFSET スピン
        ボックスへ流す(ヘッダ書き込みの経路を二重に持たないため)。

        sync_stereo=False のときはステレオ/合成の共有をしない(作譜モードの
        波形は常に合成を既定にしたいので、ドック側の設定と切り離す)。この波形の
        合成ボタンは自分の表示だけを切り替える。"""
        wf.seekRequested.connect(self._on_seek_requested)
        wf.offsetPreview.connect(self._on_waveform_offset_preview)
        wf.offsetCommitted.connect(self._on_waveform_offset_committed)
        wf.demoStartRequested.connect(
            lambda w=wf: self._on_demostart_requested(w))
        if sync_stereo:
            wf.stereoToggled.connect(self._on_waveform_stereo_toggled)
            wf.set_stereo_view(self._waveform_stereo)
        if self._waveform_mips is not None:
            wf.set_mips(self._waveform_mips)

    def _waveforms(self):
        return (self.waveform, self.game_waveform, self.chart_edit)

    def set_demostart(self, sec):
        """試聴開始の印を全部の波形へ配る。None で消える。"""
        for wf in self._waveforms():
            if wf is not None:
                wf.set_demostart(sec)

    def _on_demostart_requested(self, wf):
        """「ここを試聴開始に」。いまのカーソル位置を DEMOSTART: に入れる。

        秒は**音源の時計**。波形の目盛りと同じものなので、押した所に
        そのまま印が立つ(譜面の OFFSET を引き直す必要はない)。"""
        if self.demostart_cb is None or self._read_only:
            return
        if hasattr(wf, "cursor_time"):
            sec = wf.cursor_time()
        else:
            sec = wf.position_sec
        sec = max(0.0, float(sec or 0.0))
        self.demostart_cb("%.3f" % sec)
        self.set_demostart(sec)
        self.status_label.setText("DEMOSTART を %.3f 秒にしました。" % sec)

    def _on_waveform_stereo_toggled(self, stereo: bool):
        # ドック側の波形の合成/ステレオ設定のみ同期・保存する。作譜モードの
        # 波形(game_waveform)は合成固定の独立表示なので触らない。
        self._waveform_stereo = bool(stereo)
        self.waveform.set_stereo_view(stereo)
        if self.waveform_stereo_cb:
            self.waveform_stereo_cb(self._waveform_stereo)

    def refresh_nameplate(self):
        """環境設定でネームプレートを変えたあとに呼ぶ。すぐ描き直す。

        止めているときは次のコマが来ないので、ここで描き直させないと
        「保存したのに変わらない」ように見える。"""
        try:
            from . import game_screen as _gs
            _gs.set_config(self.config_data)
            _gs.nameplate_changed()
            self.game_screen.update()
        except Exception:  # noqa: BLE001
            pass

    def set_se_text_enabled(self, enabled: bool):
        """settings.json / 環境設定ダイアログの se_text_enabled を反映する入口。
        set_waveform_stereo と同じく、保存はメインウィンドウ側の責務。"""
        self._se_text_enabled = bool(enabled)
        self.chart_preview.set_se_text_enabled(self._se_text_enabled)

    def set_waveform_stereo(self, stereo: bool):
        """settings.json の waveform_stereo を復元するための入口(保存コール
        バックは呼ばない)。"""
        self._waveform_stereo = bool(stereo)
        self.waveform.set_stereo_view(self._waveform_stereo)

    def _on_waveform_offset_preview(self, value: float):
        """ドラッグ中の未確定 OFFSET: グリッド表示だけ両方の波形に反映し、
        TJA ヘッダには書かない(確定は offsetCommitted 側)。"""
        self.waveform.set_beat_grid(self._editor_bpm, self._grid_offset(value),
                                    self._editor_metronome_clicks)
        self._set_game_grid(self._editor_bpm, value)  # 作譜波形は bar_times 由来グリッド
        self.status_label.setText(f"OFFSET調整中: {value:+.3f} 秒")

    def _on_waveform_offset_committed(self, value: float):
        if self._read_only:
            return
        # 確定はスピンボックス経由。valueChanged → _on_offset_value_changed →
        # _on_apply_offset → apply_offset_cb と、既存の OFFSET 書き込み経路を
        # そのまま使う(元に戻す操作もスピンボックスと同等)。
        value = max(self.spin_offset.minimum(), min(value, self.spin_offset.maximum()))
        self.spin_offset.setValue(round(value, 3))
        self.status_label.setText(f"OFFSET を {self.spin_offset.value():+.3f} 秒に設定しました。")

    def _on_offset_value_changed(self, value):
        self.waveform.set_beat_grid(self._editor_bpm, self._grid_offset(value),
                                    self._editor_metronome_clicks)
        self._set_game_grid(self._editor_bpm, value)
        self.metronome.set_schedule(self._editor_metronome_clicks,
                                    self._grid_offset(value))
        self._apply_hit_schedule(self._grid_offset(value))
        self.chart_preview.set_offset(self._grid_offset(value))
        # Auto-synced into the TJA's own OFFSET: line as the user adjusts it
        # (not just on button click) - this only fires for user-driven
        # changes since the "load a new/same wave" paths above set the
        # spinbox with blockSignals(True).
        self._on_apply_offset()

    def _on_apply_offset(self):
        if self._read_only:
            return
        self.apply_offset_cb(f"{self.spin_offset.value():.3f}")
