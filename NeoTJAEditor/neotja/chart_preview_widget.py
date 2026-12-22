from fractions import Fraction
from neotja.measure_value import fmt_part
import bisect
import math
import os
import time as _time

# 外挿・アニメの時計。Windows の time.monotonic() は 15.6ms 刻みでしか進まないので、
# 1ms タイマーで何百コマ塗っても「新しい時刻のコマ」は毎秒 64 枚にしかならず、
# 同じ絵を何度も塗っていた。perf_counter は µs 未満まで細かい。
# このファイルの壁時計(_pos_wall・トゥイーン・fps 表示)は全部これに揃える。
# 起点の違う時計を混ぜると外挿が狂うので、monotonic を足さないこと
# (利用者の承認 2026-11-14)。
_clock = _time.perf_counter

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPixmap, QRadialGradient,
    QRegion, QStaticText,
)
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import QWidget

from neotja import settings as settings_mod
from neotja.constants import KIND_DON, KIND_KA
from neotja import theme
from neotja.theme import COLORS

NOTE_COLOR = {"1": "don", "2": "ka", "3": "don", "4": "ka"}
NOTE_BIG = {"3", "4"}
GOGO_TINT = QColor(255, 90, 90, 55)
DEFAULT_BPM = 120.0

#: 再生速度の段階。以前は 25〜200% を 1% 刻みで選べたが、等倍より速い再生は
#: 打音のスケジュールもレーンの見かけも実用にならず、細かい刻みも使い道が
#: なかったので、譜面確認に使う 4 段階だけに絞った。スライダー・キー操作・
#: 設定の読み戻しはすべてこの並び(昇順であることが前提)を単一の出所とする。
SPEED_STEPS = (0.25, 0.50, 0.75, 1.00)

# --- 連打を叩き込むと赤くなる演出 -------------------------------------------
# 本家では連打を叩くほど帯が黄色から赤へ変わり、しばらく叩くと赤で落ち着く。
# ROLL_RED_HITS 打で赤が最大になり、そのあとは赤のまま。
ROLL_RED_HITS = 10.0
#: 赤へ寄せるとき、緑をどれだけ残すか(0=真っ赤、1=元の黄色のまま)。
ROLL_RED_KEEP_G = 0.15
#: 連打の頭の内側を胴で埋めるときの、円の食い込み量(px)。理由は
#: _draw_roll_sprite のコメント。
ROLL_HEAD_CLIP_INSET = 2


#: 再現FPS で選べる刻み。TNDE を回す環境に合わせて 60 か 120。
#: 以前あった MAX(丸めない)は無くした(利用者の指定 2026-11-15:
#: Neo のシミュは TNDE と同じ見え方にする)。
SIM_FPS_CHOICES = (60, 120)
SIM_FPS_DEFAULT = 120


def normalize_sim_fps(value) -> int:
    """設定の preview_sim_fps を 60 / 120 のどちらかにそろえる。

    昔の MAX(0)や、手で書いた 144 などは 120 として読む。"""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return SIM_FPS_DEFAULT
    return v if v in SIM_FPS_CHOICES else SIM_FPS_DEFAULT


def tnde_ms_floor(seconds: float) -> float:
    """秒をミリ秒の整数へ切り捨てて、秒で返す(TNDE の時刻の読み方)。

    TNDE は毎フレーム、曲の再生位置を**整数ミリ秒**で読んで描く。
    120fps のフレームは 8.333ms ごとに来るので、読める時刻は 8ms か 9ms
    ずつ進む。この 1ms 未満の切り捨てが、ストロボの線のぶれの正体
    (利用者の実機での切り分け 2026-11-15)。
    浮動小数の誤差で 9.000 が 8.999… になって1つ下へ落ちないよう、
    ごく小さく足してから切る。"""
    return math.floor(seconds * 1000.0 + 1e-6) / 1000.0


def snap_speed(rate: float) -> float:
    """任意の倍率を SPEED_STEPS のいずれかへ丸める。

    段階の中間(例: 0.875)はより遅い側へ落とす「安全側」の丸め。速すぎて譜面が
    見えないより、遅すぎるほうが確認作業の邪魔にならないため。範囲外の値は
    両端へクランプされるので、古い設定に残った 1.50 や 2.00 は 1.00 になる。"""
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        return 1.00
    if rate != rate:  # NaN は比較が全部 False になるので先に弾く
        return 1.00
    best = SPEED_STEPS[0]
    for step in SPEED_STEPS:
        # 「その段階以下」を満たす最大の段階を採る = 中間値は遅い側へ。
        # 浮動小数の誤差(0.75 が 0.7500000000000001 になる等)で 1 段階
        # 落ちないよう、ごく小さな余裕を持たせて比較する。
        if step <= rate + 1e-9:
            best = step
    return best


def snap_speed_index(rate: float) -> int:
    """snap_speed() と同じ丸めをしたうえで、SPEED_STEPS 上の位置を返す。
    スライダー(値=段階の番号)やキー操作の 1 段移動はこちらを使う。"""
    return SPEED_STEPS.index(snap_speed(rate))
# 判定文字「良」の色。本家太鼓の GOOD 判定と同じ金色。テーマに依らず固定
# (レーンは常にダーク基調のため)。このプレビューは全ノーツを自動で・正確な
# 時刻に叩く静的可視化なので、判定は常に「良」になる(可/不可は出ない)。
JUDGE_GOOD = QColor(255, 206, 70)

# --- 叩いた音符の飛び方 (PeepoDrumKit の GameNoteHitPath 移植) -------------
# chart_editor_widgets_game.cpp:5-38 の `GameNoteHitPath`: 60fps 換算で
# 0..30 フレーム (= 0.5 秒) の 31 点 2D 経路。ワールド座標 (y は下が正)。
# 音符は右上へ跳ね上がり、17 フレーム目付近で頂点に達してから落ちていく
# 放物線状の弧を描く。値はそのままの転記(スケーリングは下の
# _scaled_hit_path で行う)。
_HIT_PATH_RAW = (
    (615, 386), (639, 342), (664, 300), (693, 260), (725, 222),
    (758, 186), (793, 153), (830, 122), (870, 93), (912, 66),
    (954, 43), (1001, 27), (1046, 11), (1094, -2), (1142, -14),
    (1192, -18), (1240, -22), (1292, -23), (1336, -22), (1385, -16),
    (1435, -8), (1479, 3), (1526, 16), (1570, 36), (1612, 56),
    (1658, 83), (1696, 115), (1734, 144), (1770, 176), (1803, 210),
    (1836, 247),
)
_HIT_PATH_FPS = 60.0
# PeepoDrumKit の縦方向の基準は GameLaneSlice.Content = 195 world units
# (chart_editor_theme.h:30)。素直なレーン高さ比は 106/195 ≈ 0.5436 で、
# 音符半径比 (28 / GameHitCircle.InnerOutlineRadius 50 = 0.56) ともほぼ一致
# する。**が、それは採用していない**: 弧の頂点は開始点から 409 world units も
# 上にあり (17 フレーム目の y = -23 対 開始 386)、0.5436 倍でも 222 px 上へ
# 飛ぶ。原典はレーン (264) の 4 倍以上あるビューポート全体にクリップしている
# のでその放物線が丸ごと見えるが、こちらのレーン枠は高さ 106 px 固定で、
# そこにクリップされる以上 0.5436 倍だと音符は 57 ms で枠外へ消えてしまい、
# 「放物線」が一度も見えない(直線的な閃光にしか見えない)。
#
# そこで **等方スケールのまま**(=曲線の形は原典と完全に同一)、頂点で音符の
# 中心がちょうどレーン帯の上端に来る倍率を選ぶ:
#     HIT_PATH_SCALE = (LANE_HEIGHT / 2) / 409 ≈ 0.1296
# これで弧の全体が固定枠の中に収まり、上がって・被さって・落ちてくる動きが
# そのまま見える。レーンの比率は一切変えていない。
#: 「頭打ちを外す」判定の境目。settings.py の既定(0=無制限)とは別物で、
#: preview_max_fps にこれより大きい値を入れたときだけ上限を素通しにする
# (_apply_timer_interval で「既定のままか、明示的に上げたか」を見分けるのに
# 使うので、片方だけ動くと判断がずれる)。
DEFAULT_MAX_FPS = 120

_PEEPO_LANE_CONTENT_H = 195.0
# 弧の頂点の、開始点からの上向き変位 (world units)。テーブルから直接求める。
_HIT_PATH_APEX_RISE = _HIT_PATH_RAW[0][1] - min(y for _x, y in _HIT_PATH_RAW)  # 409


def _scaled_hit_path(scale: float):
    """`_HIT_PATH_RAW` を「開始点からの相対オフセット」に変換し、`scale` を
    掛けたタプルを返す(PeepoDrumKit も `SampleBezierFCurve(...) -
    GameNoteHitPath[0].Value` と開始点を引いている)。"""
    bx, by = _HIT_PATH_RAW[0]
    return tuple(((x - bx) * scale, (y - by) * scale) for x, y in _HIT_PATH_RAW)


def _pil_to_qpixmap(img) -> QPixmap:
    img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    qimg = QImage(data, img.width, img.height, QImage.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimg)


# --- 倍率ごとの拡大済みスプライト置き場 -----------------------------------
# 動画の書き出しは devicePixelRatio(以下 DPR)を 1.5 などに上げて描く
# (recorder._new_frame_image)。論理座標のまま細かく描けるのが狙いだが、
# **キャッシュ済みのピクスマップだけは話が別**で、DPR 1 のまま貼ると Qt が
# 毎コマ 1.5 倍へスムーズ拡大しながらブリットする。1080p のプロファイルでは
# これが描画時間の 8 割を占めていた(1コマ 53 回の drawPixmap で 9.7ms)。
#
# Qt はピクスマップの DPR が描画先の DPR と一致していれば拡大せずそのまま
# 貼る。そこで「実寸 = 論理サイズ × DPR」に一度だけ拡大したものを作り、
# setDevicePixelRatio を立てて覚えておく。以降は論理座標で貼るだけで等倍
# ブリットになり、しかも拡大が録画1回ぶんに減るので絵はむしろ綺麗になる。
#
# 画面プレビュー(DPR=1.0)では下の early return でそのまま元を返すので、
# 見た目も経路も一切変わらない。
#
# キーは QPixmap.cacheKey()。中身が同じでも別インスタンスなら別キーになる
# ので取り違えは起きない。元のピクスマップも一緒に持っておくのは、元が
# 消えたあと cacheKey が使い回されて別物に化けるのを防ぐため。スキンを
# 読み直したときは clear_dpr_sprite_cache() で丸ごと捨てる。
_DPR_SPRITES = {}


def sprite_for_dpr(pm, dpr):
    """`pm` を DPR `dpr` 用に拡大済みのピクスマップにして返す(キャッシュ付き)。

    返り値は論理サイズが `pm` と同じなので、呼び出し側の座標計算は一切
    変えなくてよい。DPR が 1 のとき(画面プレビュー)は `pm` そのもの。"""
    if pm is None or dpr <= 1.0001:
        return pm
    key = (pm.cacheKey(), round(float(dpr), 4))
    hit = _DPR_SPRITES.get(key)
    if hit is not None:
        return hit[0]
    src_dpr = pm.devicePixelRatio() or 1.0
    w = max(1, int(round(pm.width() / src_dpr * dpr)))
    h = max(1, int(round(pm.height() / src_dpr * dpr)))
    out = pm.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out.setDevicePixelRatio(dpr)
    _DPR_SPRITES[key] = (out, pm)
    return out


def dev_info(painter):
    """いま描いている面の実効 devicePixelRatio と、実画素での原点を返す。

    ウィジェットの devicePixelRatio() ではなく deviceTransform を見るのは、
    前者が「今ぶら下がっている画面の拡大率」を返すため — 画面外の QImage へ
    render する録画では、実際の描画先と一致しない。原点が要るのは、子の板が
    親の中の半端な位置にいるため(レーンは x=333 なので dpr=1.5 では実画素
    499.5 から始まる)。paintEvent の頭で1回だけ呼ぶこと。"""
    t = painter.deviceTransform()
    return float(t.m11() or 1.0), (t.dx(), t.dy())


def blit_sprite(painter, x, y, pm, dpr, off=(0.0, 0.0)):
    """`drawPixmap(x, y, pm)` の DPR 対応版(素材の大きさのまま貼るとき用)。

    録画(dpr > 1)では、拡大済み(sprite_for_dpr)を実画素の格子へ乗せて貼る。
    貼り位置は最大 1/dpr 論理画素だけ動くが、そのぶん毎コマの双一次補間が
    まるごと消える(1080p の実測で 1枚あたり 30〜50us → 3us)。
    dpr が 1 のとき(画面プレビュー)は従来と同じ呼び出しに落ちる。"""
    if pm is None:
        return
    if dpr <= 1.0001:
        painter.drawPixmap(QPointF(x, y), pm)
        return
    ox, oy = off
    painter.drawPixmap(QPointF((round(x * dpr + ox) - ox) / dpr,
                               (round(y * dpr + oy) - oy) / dpr),
                       sprite_for_dpr(pm, dpr))


def blit_fitted(painter, x, y, w, h, pm, dpr, off=(0.0, 0.0), src=None):
    """論理矩形 (x, y, w, h) へ `pm` を目一杯貼る(拡大縮小あり)。

    録画(dpr > 1)のときだけ細工をする。ふつうに貼ると、貼り先の実画素矩形が
    整数に乗らないことが多く(例: レーンは親の中で x=333 にいるので、dpr=1.5
    では実画素 499.5 から始まる)、たとえ素材を実寸へ拡大しておいても Qt は
    毎コマ双一次補間をやり直す。そこで
      1) 貼り先を実画素の格子へ丸め、
      2) 素材をその実画素数ぴったりへ一度だけ拡大しておく
    ことで、等倍・整数位置のブリットにする。ずれるのは最大で 1/dpr 論理画素
    (1080p なら 0.33px)で、しかもぼけが消えるぶん絵はむしろはっきりする。

    `off` は painter.deviceTransform() の平行移動ぶん(子ウィジェットの原点)。
    dpr が 1 のとき(画面プレビュー)は従来どおりの経路をそのまま通る。"""
    if pm is None:
        return
    if dpr <= 1.0001:
        painter.drawPixmap(QRectF(x, y, w, h), pm,
                           QRectF(pm.rect() if src is None else src))
        return
    if src is not None:
        # シートの1コマだけ貼るとき。切り出しも覚えておく(毎コマ切ると
        # 拡大を消した意味がなくなる)。
        pm = _cropped(pm, src)
    ox, oy = off
    x0 = round(x * dpr + ox)
    y0 = round(y * dpr + oy)
    dw = max(1, int(round((x + w) * dpr + ox)) - x0)
    dh = max(1, int(round((y + h) * dpr + oy)) - y0)
    fitted = _fitted(pm, dw, dh)
    painter.drawPixmap(QRectF((x0 - ox) / dpr, (y0 - oy) / dpr,
                              dw / dpr, dh / dpr),
                       fitted, QRectF(fitted.rect()))


def _cropped(pm, src):
    """`pm` から矩形 `src` を切り出したものを覚えておいて返す。"""
    key = (pm.cacheKey(), "crop", src.x(), src.y(), src.width(), src.height())
    hit = _DPR_SPRITES.get(key)
    if hit is not None:
        return hit[0]
    out = pm.copy(src)
    _DPR_SPRITES[key] = (out, pm)
    return out


def _fitted(pm, dw, dh):
    """`pm` を実寸 (dw, dh) へ拡大縮小したものを覚えておいて返す。"""
    if pm.width() == dw and pm.height() == dh:
        return pm
    key = (pm.cacheKey(), dw, dh)
    hit = _DPR_SPRITES.get(key)
    if hit is not None:
        return hit[0]
    out = pm.scaled(dw, dh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    _DPR_SPRITES[key] = (out, pm)
    return out


def clear_dpr_sprite_cache():
    """拡大済みスプライトを捨てる。素材を読み直したときに呼ぶ。"""
    _DPR_SPRITES.clear()


class ChartPreviewWidget(QWidget):
    """Fixed-judgment-line, real-time scrolling note preview (taiko-simulator
    style), synced to the audio playback position.

    Notes/rolls/bar-lines are pre-flattened into sorted chart-time lists once
    per chart edit (see set_preview_data) rather than walked fresh every
    frame, and paintEvent only iterates the slice within the visible time
    window (bisect for notes/bars, a plain overlap filter for rolls since
    that list is much shorter) so redraws stay cheap regardless of how large
    the chart is. Note sprites (if the user has a notes.png sheet configured
    for image export) are cropped and scaled once up front rather than per
    frame, for the same reason.

    Spacing (PeepoDrumKit-style): each note/roll/bar carries the BPM active
    when it occurred, and its on-screen speed is BASE_PIXELS_PER_BEAT * bpm /
    60 rather than one fixed real-time scroll speed - so a 16th-note run
    always looks like a 16th-note run regardless of the song's tempo, instead
    of getting cramped at high BPM or stretched out at low BPM.

    QMediaPlayer's positionChanged fires somewhat irregularly and its
    reported position can jitter by a few ms either way. Naively re-anchoring
    the extrapolation on every signal turns that jitter into a visible
    stutter, so small deltas (under RESYNC_THRESHOLD_SEC) are ignored and the
    smooth 16ms-timer extrapolation is left alone; only a real drift or seek
    re-anchors it."""

    # PeepoDrumKit の拡張レーン(広い窓)は 1 拍 = GameWorldSpaceDistancePerLane
    # Beat(356) を多めに見せて詰まって見えるので、こちらも 4 拍ぶん見せて
    # 177px/拍 に詰める(レーンの総ピクセル幅は 200+4*177 で従来とほぼ同じ)。
    # 本家(TNDE)のスクリーンショット実測: 16分の隣接間隔がどこも 60px
    # (連打の切れ目も 358px≒6個ぶん / 298px≒5個ぶん と、60px の格子に
    # ぴったり乗っていた)。よって 1拍 = 60*4 = 240px。
    # 以前は 177px で、本家の 74% しかなく音符が詰まって見えていた。
    BASE_PIXELS_PER_BEAT = 240.0
    WINDOW_REF_BPM = 60.0  # lower bound used only to size the visible-time window (see _visible_window)
    JUDGE_X = 200.0            # fixed pixel offset - not a ratio of widget width, so it never moves on resize
    LOOKAHEAD_BEATS = 4.0      # one full 4/4 measure ahead
    # 単体表示(本家レイアウトを使わないとき)のレーン幅。1拍を広げても窓の
    # 大きさが変わらないよう、従来どおりの実寸で固定しておく。本家レイアウトの
    # ときは set_lane_geometry() が 947 に差し替える。
    LANE_WIDTH = 908.0
    # 音符の半径。スキン(Notes.png)を使うときは素材の透明な余白ごと
    # この直径へ縮めるため、見た目の円は半径より一回り小さく出る。本家の
    # キャプチャと 1:1 で並べて、円の直径が実測 62px に見えるまで上げた値。
    # 音符の半径。**本家に合わせた実測値**で、勝手に決めた数ではない。
    # 出所が2つあり、どちらもほぼ一致する:
    #   ・スキン素材 Notes.png の駒の実寸(1280x720 用) … 小 71x70 / 大 106x106
    #   ・Anasoko(本家と同じ見た目のアプリ、1920x1080)の素材を 2/3 換算
    #     … 小 106 -> 70.7 / 大 160 -> 106.7
    # 以前は 38 / 52(直径 76 / 104)で、**小音符が 7.5% 大きく**、大音符が
    # わずかに小さかった。大小の比も本家の 1.51 倍に対し 1.37 倍しかなく、
    # 「小音符が大きい」という見え方になっていた。
    # レーンの高さ(LANE_H = 130)は本家と一致している(Anasoko の段の間隔
    # 195 を 2/3 換算)ので、ずれていたのは音符だけ。
    NOTE_R_SMALL = 35.5
    NOTE_R_BIG = 53.0
    # 判定円。本家(TNDE)のキャプチャ実測値: 外径 106px(半径53)、内側の輪は
    # 半径35。音符がこの内側にすっぽり入る比率になっている。
    JUDGE_RING_R = 53
    JUDGE_RING_R_INNER = 35
    # 半径が小数(本家の実測値)になったので整数へ丸める。ゲーム画面では
    # set_lane_geometry が 130 で上書きするので効かないが、単体で使うときに
    # レーンの高さが小数になると寸法の計算が揺れる。
    LANE_HEIGHT = int(round(NOTE_R_BIG * 2)) + 30  # fixed box height too, so resizing the window can't stretch it vertically either
    TOP_MARGIN = 56    # room above the lane box for the live roll/balloon count readout
    # 打音表記 (SE text) strip, directly under the note band and inside the
    # lane box. PeepoDrumKit draws the syllable horizontally centered on the
    # note but vertically in a dedicated footer slice below the lane content
    # (DrawGamePreviewNoteSEText, chart_editor_widgets_game.cpp:241-245,
    # offsetting by FooterCenterY() - ContentCenterY()); its slice is
    # Content=195 / Footer=39, i.e. the footer is 20% of the content height.
    # 20% of LANE_HEIGHT would be 21 px, rounded up to 26 here so 12-14 pt
    # kana stay legible at this much smaller scale. Putting the text here
    # (rather than on the note) keeps it off the red/blue note fills, clear
    # of the roll/balloon count in TOP_MARGIN and of the combo panel, which
    # only covers the note band.
    SE_FOOTER_HEIGHT = 26
    BOTTOM_MARGIN = 24
    # The SE footer strip only costs height when 打音表記 is actually enabled -
    # the user explicitly rejected making this window taller, so the strip is
    # reserved on demand (see widget_height()/set_se_text_enabled) instead of
    # unconditionally.
    WIDGET_HEIGHT_NO_SE = TOP_MARGIN + LANE_HEIGHT + BOTTOM_MARGIN            # 186
    WIDGET_HEIGHT = TOP_MARGIN + LANE_HEIGHT + SE_FOOTER_HEIGHT + BOTTOM_MARGIN  # 212
    SE_FONT_SIZE_SMALL = 12
    SE_FONT_SIZE_BIG = 14
    RESYNC_THRESHOLD_SEC = 0.05

    # --- hit fly-off -----------------------------------------------------
    # 叩いた音符は判定線を越えると右上へ直線的に飛んで消える(太鼓の達人風)。
    # 以前はこの直線方式で、一度 PeepoDrumKit の放物線(GameNoteHitPath)に
    # 差し替えたが、利用者の希望で直線方式に戻した。0.25 秒、右へ HIT_FLY_DX、
    # 上へ HIT_FLY_DY、透明度と半径は progress に対して線形。
    HIT_ANIM_DURATION = 0.25
    HIT_FLY_DX = 90.0
    HIT_FLY_DY = 70.0

    # --- 叩いた瞬間の判定エフェクト (本家風) ----------------------------
    # このプレビューは全ノーツを正確な時刻に自動ヒットする静的可視化なので、
    # 判定は常に「良」。直近ヒット音符からの経過時間だけで演出を描くステートレス
    # 方式なので、シーク・部分再生・逆再生でも余計な状態を持たずに整合する。
    HIT_BURST_DURATION = 0.18   # 判定枠から広がる閃光リング + 内側フラッシュ
    JUDGE_POP_DURATION = 0.34   # 「良」の文字が上へ昇りながらフェードする時間
    COMBO_POP_DURATION = 0.16   # コンボ数字がヒットごとに拡大→等倍へ戻る時間

    # --- 判定枠の炎のふくらみ ------------------------------------------
    # 形(アタック→ディケイ→サステイン→リリース)は PeepoDrumKit の
    # getGogoZoomAmount(chart_editor_widgets_game.cpp:120-134)から。
    # **時間と倍率は本家の映像を1コマずつ測って入れ替えた。**
    #
    # 測り方: ゴーゴーに入る前のフレームを基準にして「そこでは橙でなかった
    # のに橙になった画素」だけを炎とみなし(静的な UI の橙が落ちる)、その
    # 面積から相当半径 √(面積/π) を出した。定常を 1 とすると
    #
    #     0ms 0.61(出はじめ) / 17ms 1.58 / **33ms 1.78(山)** /
    #   100ms 1.63 / 150ms 1.50 / 200ms 1.41 / 250ms 1.28 / **300ms 1.00**
    #
    # 面積は 3.15 倍で、これは半径 1.78 倍の2乗にほぼ一致する。つまり
    # **ふくらみは大きさだけで、濃さは変わっていない**(濃さが動いていれば
    # 面積は半径の2乗からずれる)。以前は 8% しか大きくせず、代わりに濃さを
    # 0.63→0.80 と動かしていたので、ほとんどふくらんで見えなかった。
    GOGO_ATT = 0.033      # 出はじめ→山 (2コマ)
    GOGO_DEC = 0.267      # 山→定常 (16コマ)
    GOGO_REL = 0.10       # ゴーゴーが終わってから消えるまで
    #: 山での大きさの増しぶん。定常の 1.0 に対して 1.0 + これ = 1.78 倍。
    GOGO_FIRE_BURST = 0.78
    #: 炎の濃さ。実測どおり**一定**にする(加算合成での見え方は据え置き)。
    GOGO_FIRE_OPACITY = 0.625
    #: 小節線。**本家の映像から実測**した色と太さ。
    #: 1920x1080 のキャプチャで芯の色が RGB(204..224) の中間色の灰、
    #: 幅は 5px(1280 換算で約3.3px)だった。エディタ単体のレーン表示は
    #: これまでどおりテーマ色(fg_dim・2px)のままにする — あちらは本家の
    #: 見た目を狙っていないので、素材が入っているとき(skinned)だけ使う。
    BAR_LINE_COLOR = "#cccccc"
    BAR_LINE_WIDTH = 3
    #: 出はじめの大きさ。実測の1コマ目が定常の 0.61 倍だった。
    GOGO_FIRE_START = 0.61
    #: 出はじめ→山 のふくらみ方。 (経過/GOGO_ATT) ** これ。
    #: 実測の中間コマ(17ms で 1.58)に合わせた値。**アタックは2コマしかなく、
    #: 途中の点が1つだけ**なので、ここだけは他より確からしさが低い。
    GOGO_ATT_SHAPE = 0.3
    #: 山から定常へ減っていく形。 (1 - 経過/GOGO_DEC) ** これ。
    #: 実測に当てはめて決めた: 0.7 で最大の誤差 0.049、1.0(直線)だと 0.172。
    #: 元の PeepoDrumKit の形(前半で速く落ちる)は実測より減りが速かった。
    GOGO_DEC_SHAPE = 0.7

    # ゴーゴー区間の地(Lane_GoGo.png / GOGO_TINT)の切り替わり方。
    # 「フェード」ではなく「縦中央から上下へ帯が広がる」動きにする。
    #
    # **本家の映像(1920x1080 / 60fps)を1コマずつ測って決めた値。**
    # レーンの右のほうで「その行が横いっぱい赤いか」を数え、帯の高さを
    # フレームごとに出した(全開 208px)。
    #
    #   f32  34px  出はじめ
    #   f33  33px  動かない
    #   f34  33px
    #   f35  67px   f36 103px   f37 138px   f38 174px   f39 208px = 全開
    #
    # 後半 f35-f39 に直線を当てると 1フレーム 35.2px の**等速**。その直線を
    # 前へ伸ばすと f34 で 31.8px となり、実測 33px と 1.2px しか違わない
    # (f33 では -3.4px となり合わない)。つまり
    #
    #   ・帯は 0 からではなく **全開の 0.16** の細い帯として出る
    #   ・そこで 2フレーム(33ms)止まる
    #   ・f34 から 5フレーム(83ms)かけて**等速で**全開へ
    #
    # 以前は OpenTaiko(CActImplLaneTaiko.cs)の 18ms カウンタを5段階のまま
    # 移植していた(0.2 のまま 90ms 止まり、162ms で全開)。倍率の下限は
    # 近かったが、止まる時間が 40ms 長く全開も 45ms 遅かった。
    #
    # 抜けるときのアニメーションは無い。映像でも f56 -> f57 で一瞬に戻って
    # いて、閉じるモーションは無かった。
    GOGO_OPEN_MIN = 0.16          # 出はじめの縦倍率 (33/208)
    GOGO_OPEN_HOLD = 2.0 / 60.0   # そのまま止まっている時間 (2コマ = 33ms)
    GOGO_OPEN_RISE = 5.0 / 60.0   # そこから全開までの時間 (5コマ = 83ms)

    PANEL_INSET = 14           # left margin so the combo/course block reads as a floating card, not edge-to-edge
    PANEL_GAP = 24             # gap between the panel's right edge and the judgment ring

    # Emitted whenever widget_height() changes (i.e. 打音表記 toggled), so the
    # fixed-size container window can re-fit itself.
    heightChanged = Signal(int)

    # Duration (seconds) of the ease-out tween that plays when the user steps
    # between measures while stopped/paused, so the lane glides to the target
    # instead of jumping there instantly (機能2). Kept short so navigation
    # still feels immediate.
    SCROLL_ANIM_SEC = 0.14

    def __init__(self, parent=None, course_select_cb=None, toggle_play_cb=None,
                 seek_cursor_cb=None, seek_seconds_cb=None, info_update_cb=None,
                 hit_sound_engine=None, branch_select_cb=None, play_cb=None, pause_cb=None,
                 cycle_bottom_mode_cb=None, set_speed_cb=None):
        super().__init__(parent)
        self.setMinimumHeight(120)
        self.setFocusPolicy(Qt.StrongFocus)
        # どの画面(モニタ)に出ているかを教えてくれる相手。塗り直しの依頼先と
        # 同じく、畳まれているときだけ差し込まれる。_apply_timer_interval が
        # リフレッシュレートを見るのに使う。
        self._screen_cb = None
        # 塗り直しの依頼先。既定は自分(単体のウィジェットとして動くとき)。
        # ゲーム画面に畳まれているときは、あちらが自分の update を渡す
        # — レーンはもう子ウィジェットではないので、自分を update() しても
        # 画面には何も起きないため。set_repaint_cb() を参照。
        self._repaint_cb = None
        # paintEvent fills the ENTIRE widget rect first thing (fillRect(rect,
        # bg)), so tell Qt the widget paints all its own pixels. Without this,
        # Qt erases the background to the window color before every paint, and
        # at 60 fps that erase-then-repaint shows up as a flicker/shimmer on
        # the scrolling lane. Declaring it opaque skips the erase (no flash)
        # and is also a little cheaper.
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        # Don't let the system paint a background under us on resize/expose.
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._note_times = []
        self._note_chars = []
        # アレンジ: 裏(アレンジ)にだけある音符の番号。ここに入っている
        # 音符だけ薄く描く。ふつうのコースでは空。
        self._added_notes = frozenset()
        # 演奏モードの記録(PlayState)。再生モードでは None のまま。
        self._play_state = None
        # 演奏モードで、同時押しの猶予(1フレーム)を待っている打。
        # [(譜面時刻, 種類, 側), ...]。_flush_presses が1つに絞って判定する。
        self._pending_presses = []
        self._chord_timer = None
        self._note_bpms = []
        self._note_scrolls = []
        # 音符/小節線の見かけ速度(px/秒)。_rebuild_min_vis_speed で作り直す。
        self._note_speeds = []
        self._bar_speeds = []
        # 打音表記: one syllable (or None) per note, precomputed by the
        # analyzer - see neotja/se_text.py. Never derived in paintEvent.
        self._note_se = []
        self._span_se = []
        self._rolls = []
        self._balloons = []
        self._kusudamas = []
        self._span_starts = ([], [], [])
        self._live_spans = []
        self._bar_times = []
        # 最終小節が終わる譜面時刻(曲の終わりの演出の起点)。無ければ None。
        self._chart_end = None
        # この譜面時刻から先は小節線を引かない(曲の終わりの演出のあいだ)。
        # ゲーム画面がレーンを描く直前に入れ、描き終えたら None に戻す。
        self._bars_hidden_from = None
        self._bar_bpms = []
        self._bar_scrolls = []
        self._bar_visible = []
        self._gogo_regions = []
        #: #LYRIC [(譜面時刻, 歌詞)]。空文字はそこで消す合図。
        self._lyrics = []
        self._lyric_starts = []
        self._branch_regions = []
        self._branch_starts = []
        self._branch_states = [(0.0, "N")]
        self._branch_state_times = [0.0]
        # Start-time column of _gogo_regions, so gogo_pulse() can bisect for
        # "the last region at or before now" instead of scanning every frame.
        self._gogo_starts = []
        # Precomputed draw geometry for span notes (roll/balloon/kusudama):
        # (start, end, head_speed, tail_speed[, radius]). Head and tail each
        # carry the on-screen speed implied by the BPM/SCROLL in effect at
        # THEIR OWN time, so a #SCROLL or #BPMCHANGE landing inside the span
        # stretches/compresses the bar exactly like the real game. Resolved
        # once per chart edit (set_preview_data), never in the paint loop.
        self._roll_draw = []
        self._balloon_draw = []
        self._kusudama_draw = []
        self._bpm_changes = [(0.0, DEFAULT_BPM)]
        self._measure_changes = [(0.0, 4, 4)]
        self._scroll_changes = [(0.0, 1.0)]
        # Slowest on-screen note/bar speed in the current chart, used to size
        # the visible-time window in _visible_window so even very slow charts
        # slide their notes in from the right edge (rebuilt per chart edit).
        self._min_vis_speed = self.BASE_PIXELS_PER_BEAT * self.WINDOW_REF_BPM / 60.0
        self._course_key = None
        self._course_label = ""
        self._course_color = COLORS["fg_bright"]
        self._course_level = None
        self._available_courses = []
        self._has_branches = False
        self._branch_level = "M"
        self._course_select_cb = course_select_cb
        self._branch_select_cb = branch_select_cb
        self._toggle_play_cb = toggle_play_cb
        self._seek_cursor_cb = seek_cursor_cb
        self._seek_seconds_cb = seek_seconds_cb
        self._play_cb = play_cb
        self._pause_cb = pause_cb
        self._info_update_cb = info_update_cb
        self._hit_sound_engine = hit_sound_engine
        # 各フレーム(120fps外挿クロック)で現在の音源時刻を渡すフック。作譜
        # モードの波形をレーンと同じ滑らかさ・同じ時刻で追従させるのに使う。
        self._frame_cb = None
        # 操作フィードバックのドン/カ単発再生 cb(kind)。ナビ=カ、再生=ドン。
        self._hit_feedback_cb = None
        # f/j 再生: 小節頭の少し前からフェードインして再生する cb(measure_time)。
        self._fadein_play_cb = None
        # チェックポイント(音源時刻の昇順リスト)。アンカーの概念を廃止し、
        # これで「戻る位置」を表す。p でトグル、p 押しながら小節移動で最寄りへ。
        self._checkpoints = []
        self._checkpoints_changed_cb = None
        # p の「タップ(=トグル) か 押しながら移動(=ジャンプ)」判定用。
        self._p_held = False
        self._p_moved = False
        # f/j リード再生の「表示開始時刻(譜面時刻)」。再生位置がここに達するまで
        # 譜面(音符/連打/効果/SE表記)を隠し、SE も止める。到達で reveal_cb を
        # 呼んで元に戻す。None なら通常表示。
        self._reveal_time = None
        self._reveal_cb = None
        # 等速モード(Tab): 流れる譜面を HS(スクロール速度)=1 固定で表示する。
        # #SCROLL/HS ギミックを無視して一定速でスクロールする「表示だけ」の
        # モード(譜面データ自体は変えない)。BPM による間隔は通常どおり。
        self._constant_speed = False
        # ストロボ区間で描く時刻をシミュレータの刻みへ丸めるか(_strobe_time)。
        # 再現FPS から MAX(丸めない)を無くしたので、いつも入り
        # (利用者の指定 2026-11-15)。設定の preview_strobe_snap は見ない。
        _cfg = settings_mod.load_settings()
        self._strobe_snap = True
        #: ギミック区間を「何fps のシミュレータで見た絵」にするか(60 / 120)。
        #: _strobe_time / _view_time を参照。
        self._sim_fps = normalize_sim_fps(_cfg.get("preview_sim_fps", SIM_FPS_DEFAULT))
        #: 描く時刻を TNDE と同じく整数ミリ秒へ切り捨てるか(_view_time)。
        #: 画面のレーン・ゲーム画面・同時再生・録画はみな入り。作譜ペインは
        #: このウィジェットではない(WaveformWidget 系)ので掛からない。
        self._tnde_ms = True
        # 下部パネルのモード循環(Tab / トグルボタン)と速度変更([ ] キー)を
        # ゲーム窓側へ通知するコールバック(フェーズ3)。
        self._cycle_bottom_mode_cb = cycle_bottom_mode_cb
        #: 再生速度を決める先(スライダー)。z/c・↑↓ はここを動かす。
        self._set_speed_cb = set_speed_cb
        self._offset = 0.0
        self._pos_sec = 0.0
        self._pos_wall = _clock()
        self._playing = False
        # 録画(オフライン描画)中に外から与えられる表示時刻。None なら通常どおり
        # 壁時計(_clock)で外挿する。begin_offline_render() を参照。
        self._render_time = None
        # 再生速度倍率(作譜モード。0.25〜1.0)。1.0=等速。再生中の外挿
        # (_current_audio_time / set_playback の予測)にこの倍率を掛けて、
        # 低速再生でスクロール・打音が同じ倍率で遅くなるようにする。
        self._playback_rate = 1.0

        # --- Independent player model (機能1) --------------------------------
        # This preview drives its own playback/navigation rather than
        # following the editor cursor. `_nav_points` is the sorted list of
        # audio-time (seconds) snap targets the user can step between: the
        # song head (0小節目/曲頭) plus every bar line, each converted to
        # audio time. It's rebuilt whenever the timeline or OFFSET changes.
        self._nav_points = [0.0]
        # カレント小節 (moved by PgUp/PgDn/wheel) and アンカー (the measure a
        # Space-play started from, i.e. Q's return target), both as indices
        # into `_nav_points`.
        self._current_idx = 0
        self._anchor_idx = 0
        # The anchor is bound to a measure on the first Space that begins
        # playback; until then this stays False so navigating while stopped
        # doesn't prematurely pin it (see _toggle_play).
        self._anchor_set = False
        # "stopped" (freshly opened, parked at the head), "playing", or
        # "paused". Audio playingChanged drives the playing<->paused edges via
        # set_playback; reset_to_start sets "stopped".
        self._state = "stopped"
        # Scroll tween state (机能2). While `_animating`, _current_audio_time
        # interpolates from `_anim_start_sec` to `_anim_target_sec` with an
        # ease-out curve, and set_playback ignores audio.seek()-driven
        # position snaps so they don't cut the tween short.
        self._animating = False
        self._anim_start_sec = 0.0
        self._anim_target_sec = 0.0
        self._anim_start_wall = _clock()
        # Transient badge drawn in the lane's top-left (show_toast). Used for
        # the F1 hit-sound ON/OFF feedback, which otherwise has no visible
        # effect at all on a silent passage.
        self._toast_text = ""
        # 音源の読み込み中はレーンに幕を出す(この間は再生できない)。
        self._loading = False
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._clear_toast)
        # Precomputed change-time columns so per-frame lookups (_push_realtime_info)
        # bisect a ready-made list instead of rebuilding [c[0] for c in changes]
        # every tick. Rebuilt only in set_preview_data.
        self._bpm_times = [0.0]
        self._measure_times = [0.0]
        self._scroll_times = [0.0]
        # Only forward realtime info to the (relatively expensive) info-bar
        # QLabel updates when a displayed value actually changes, not on every
        # extrapolation tick - the numbers only change a few times per second.
        self._last_info = None
        # Per-frame paint allocations (QColor/QFont) are cached once and reused
        # rather than reconstructed from theme strings/font family on every
        # frame, which matters a lot at 120 fps.
        # 再生画面(ゲーム風プレビュー)はアプリのテーマに関わらず
        # 常にダーク基調で描く。ライトテーマに切り替えても本家太鼓のような
        # 暗いレーンの見た目を保つため、live な COLORS ではなく固定の dark
        # パレットを色源にする。
        self._palette = theme.THEMES["dark"]
        self._qcolor_cache = {k: QColor(v) for k, v in self._palette.items()}
        self._font_cache = {}
        # 打音表記の表示可否(settings.json の se_text_enabled、既定 True)。
        self._se_text_enabled = True
        # Laying out kana costs more than blitting them, and this draws on
        # every visible note every frame, so each distinct (syllable, size)
        # pair is laid out once into a QStaticText and reused. Keyed by
        # (label, size) and dropped whenever the widget font family changes;
        # QStaticText holds no color, so a theme switch doesn't invalidate it
        # (the pen does that) - but _font()/_color() above are still the
        # single source of both, so nothing here reads COLORS directly.
        self._se_static_cache = {}
        # 打音表記スプライトを帯の高さへ縮小したもののキャッシュ((label,big,帯高)->QPixmap)。
        # 帯の高さが変わるときに捨てる。
        self._se_scaled_cache = {}
        # 尾の素材の先頭にある「ー」の幅(素材ごとに1回だけ測る)。
        self._roll_tail_cut = {}
        # 直近に渡されたプレビューデータ(set_lane_geometry の組み直し用)。
        self._preview_data_cache = None
        # 素材(レーンの地・打音表記・火花・判定円・風船・炎・音符)は
        # **ここでは読まない**。読むのは _ensure_skin()。理由はそちらの説明を
        # 参照。ここでは「素材が無かったとき」と同じ値を入れておく — 万一
        # 読む前に描画へ来ても、自前の絵で描かれるだけで例外にはならない。
        self._skin_ready = False
        self._skin_lane_main = None
        self._skin_lane_gogo = None
        self._skin_lane_sub = None
        self._skin_se = None
        self._skin_explosion = None
        self._skin_hit_seq = None
        # 通常再生以外(軽量・音声波形・作譜・情報)は火花を出さない。
        self._effects_lite = False
        self._skin_judge_ring = None
        self._skin_balloon_seq = None
        self._skin_gogo_fire = None
        self._gogo_fire_org = (0, 0)
        # レーン内のコンボパネルを描かない(本家レイアウトでは左パネルへ移す)。
        self._hide_lane_combo = False
        # True にすると、叩いた音符の飛び去りをレーン側で描かない
        # (本家レイアウトでは画面側が魂ゲージまで一続きに飛ばす)。
        self._hide_hit_fly = False
        # True にすると、判定枠に固定した風船の絵をレーン側で描かない
        # (本家レイアウトでは、どんちゃんより手前の板に描く)。
        self._hide_balloon_sprite = False
        self._se_static_family = None
        # いま描いている面の実効 devicePixelRatio と実画素での原点。
        # paintEvent が毎コマ更新する。
        self._dpr = 1.0
        self._dev_off = (0.0, 0.0)

        # 実際に描けているコマ数の計測用。paintEvent が呼ばれた回数を数える
        # だけで、割り算は見る側(preview_dock の FPS 表示)が受け持つ。
        # タイマーの間隔ではなく paintEvent を数えるのは、**間隔どおりに
        # 描けているとは限らない**ため — 重い譜面や縮小表示ではコマが落ちる。
        # 知りたいのは設定値ではなく出ている実測値。
        self.frames_painted = 0

        self._timer = QTimer(self)
        # PreciseTimer is required on Windows to actually tick faster than the
        # ~15.6 ms default timer granularity - without it, sub-16 ms intervals
        # get rounded back up and the preview is capped near 60 fps.
        self._timer.setTimerType(Qt.PreciseTimer)
        self._apply_timer_interval()
        self._timer.timeout.connect(self._on_tick)

        # 音符・良・風船・連打・破裂音も _ensure_skin() へ回す。ここは
        # 「素材が無かったとき」と同じ値(音符だけは空の辞書 = 1枚も無い)。
        self._sprites_small, self._sprites_big = {}, {}
        self._skin_judge_good = None
        self._skin_judge_bands = {}
        self._skin_balloon = None
        self._skin_roll = None
        self._pop_sound = None
        # 破裂音へ掛ける「マスター × 効果音」。preview_dock が音量を動かす
        # たびに set_pop_volume() で渡してくる。
        self._pop_volume = 1.0
        # 風船の音を鳴らすか。打音(F1)と連動する — 打音を消したのに風船
        # だけ鳴っていた(利用者の報告 2026-10-08)。
        self._pop_enabled = True
        # 破裂時刻(= 各風船/くす玉の終点、譜面時間・昇順)。再生中に now が
        # これを跨いだ瞬間に _pop_sound を鳴らす。set_preview_data で再構築。
        self._pop_times = []
        # 直近に破裂スキャンした譜面時間。再生中のみ有効、シーク/一時停止で
        # None に戻して跨ぎ判定をリセットする。
        self._last_pop_scan_t = None

        # 実測fpsの表示(左上)。paintEvent 間隔の指数移動平均から出す。実際に
        # 何フレーム描けているかの目安 - 「本当に出てる?」を可視化するため。
        try:
            self._show_fps = bool(settings_mod.load_settings().get("preview_show_fps", True))
        except Exception:
            self._show_fps = True
        self._fps_ema = 0.0
        self._fps_last_wall = None

    def _ensure_skin(self):
        """レーンが使う素材を読む。2回目以降は何もしない。

        **なぜ __init__ から追い出したのか**
        ここで読む絵は 20枚あまりで、キャッシュ(%LOCALAPPDATA%)からの
        読み込みと PNG のデコードに実測 210ms かかっていた。ところがこの
        ウィジェットは起動直後には**1画素も見えていない** — GameScreenWidget
        の中に入り、その画面はさらに別窓(GamePreviewWindow)の中で、その窓は
        利用者が開くまで隠れているため。つまり起動時に払う必要が無い。

        呼ぶのは paintEvent の頭(= 実際に描く直前)と、メインウィンドウが
        最初に描き終わったあとの手すき(MainWindow.paintEvent 参照)。前者が
        あるので「読む前に描かれる」ことは起こらず、後者があるので利用者が
        再生窓を開いたときには既に読み終わっている。どちらから来ても
        同じ絵になるので、見た目は以前と1画素も変わらない。

        録画(recorder.py)は窓を出さずに render() するが、render() も
        paintEvent を通るので同じ経路で揃う。"""
        if self._skin_ready:
            return
        self._skin_ready = True
        # レーンの地と打音表記帯の素材(あれば自前の塗りより優先して使う)。
        self._skin_lane_main = self._load_skin_pixmap("Lane_Main.png")
        self._skin_lane_gogo = self._load_skin_pixmap("Lane_GoGo.png")
        self._skin_lane_sub = self._load_skin_pixmap("Lane_Sub.png")
        # 打音表記の文字も素材で描く(自前のフォント描きは細くて本家と違う)。
        self._skin_se = self._load_se_sprites()
        # 叩いた瞬間の火花。判定ごとの15コマがあればそちらを使う。
        self._skin_hit_seq = self._load_hit_sequences()
        self._skin_explosion = self._load_explosion_sprites()
        # 判定円。Notes.png の左上1コマ目がそれ(音符ではない)。
        self._skin_judge_ring = self._load_judge_ring()
        # 風船が膨らんで割れるまで (Breaking_0..5.png)。
        self._skin_balloon_seq = [self._load_skin_pixmap('Breaking_%d.png' % i) for i in range(6)]
        if any(b is None for b in self._skin_balloon_seq):
            self._skin_balloon_seq = None
        # ゴーゴー中に判定円で燃える炎 (10_Effects/Fire.png 360x370 が7コマ)。
        self._skin_gogo_fire = self._load_sheet('GoGoFire.png', 7, 360, 370)
        # 切った矩形の原点を覚えておく。中身で切ると絵の重心が変わるので、
        # 置くときは「切る前のセル中心」を基準に戻す(そうしないと判定円から
        # ずれる)。大きさだけ中身の幅で決める。
        self._skin_gogo_fire, self._gogo_fire_org = self._crop_frames(self._skin_gogo_fire)

        self._sprites_small, self._sprites_big = self._load_sprites()
        # Optional 良 judge sprite (skin/Judge.png). None -> drawn text fallback.
        self._skin_judge_bands = self._load_skin_judge_bands() or {}
        self._skin_judge_good = self._skin_judge_bands.get("good")
        # Optional balloon sprite (for 風船/くす玉). None -> procedural circle.
        self._skin_balloon = self._load_skin_balloon()
        # Optional 黄色連打 sprite. None -> procedural bar.
        self._skin_roll = self._load_skin_roll()
        # 風船/くす玉の破裂音 (skin/balloon.wav)。打数を叩ききって割れた瞬間に
        # 1回だけ鳴らす。無ければ無音(演出だけ)。
        self._pop_sound = self._load_pop_sound()

    def _apply_timer_interval(self):
        # Match the redraw cadence to the display's refresh rate: 60 fps on a
        # 60 Hz panel, up to 120/144 fps on a high-refresh one (capped so we
        # never render faster than the monitor can show, which would be pure
        # wasted CPU). The wall-clock (_clock) extrapolation in paintEvent keeps
        # scrolling time-accurate regardless of the exact interval.
        hz = 60.0
        try:
            # 畳まれているときは自分がどの画面に居るのか分からない
            # (親が None なので self.screen() は常にプライマリを返す)。
            # 畳んだ側が「自分の乗っている画面」を教えてくれるならそれを使う。
            scr = None
            cb = self._screen_cb
            if cb is not None:
                scr = cb()
            if scr is None:
                scr = self.screen()
            if scr is not None:
                r = scr.refreshRate()
                if r and r > 0:
                    hz = r
        except Exception:
            pass
        # Cap the redraw rate to keep CPU use down. Tunable via settings
        # "preview_max_fps" (20-1000、0 は無制限)。環境設定「表示」タブ。
        cap = DEFAULT_MAX_FPS
        try:
            cap = int(settings_mod.load_settings().get("preview_max_fps",
                                                       DEFAULT_MAX_FPS))
        except Exception:
            cap = DEFAULT_MAX_FPS
        if cap <= 0:
            # 無制限。イベントループが回れるだけ塗る。GPU 描画で垂直同期を
            # 入れているなら、実際の頭打ちは画面の走査(=モニタの Hz)になる。
            # 1ms より短くはできない(QTimer の刻み)。
            self._timer.setInterval(1)
            return
        cap = max(20, min(1000, cap))
        # This is a plain software-rendered QWidget, so its redraw timer is NOT
        # synchronized to the display's vblank. Rendering at ~62.5 fps (the
        # 16 ms floor) against a 60 Hz panel produces a ~2.5 Hz beat: every
        # ~0.4 s a rendered frame lands on the same refresh as the previous one
        # (or misses one), so the scroll periodically slips - perceived as
        # judder/shimmer even though the fps counter reads ~60.
        #
        # Without a real vsync hook, the best software fix is to render at an
        # integer MULTIPLE of the refresh (2x): every vblank then samples a
        # frame at a stable phase and at most ~half a refresh old, so the beat
        # disappears and frame-age jitter is halved. On a 60 Hz panel that's
        # 120 fps (8 ms); on a 144 Hz panel the cap keeps it at 144. Bounded by
        # the user's preview_max_fps so it can be dialed back for CPU.
        vsync_pref = max(hz * 2.0, 60.0)
        # 既定値(DEFAULT_MAX_FPS)までは**従来どおり**この上限で頭打ちにする。
        # 既定のまま使っている人の見え方を変えないため — 60Hz なら 120fps、
        # 50Hz なら 100fps、下げて使っている人はその値のまま。
        #
        # 既定より大きい値を入れたときだけ、頭打ちを外して設定値をそのまま
        # 使う。以前は min() が先に効くので、60Hz のモニタで 200 を指定しても
        # 120 で止まり、「上げても何も変わらない」設定になっていた。
        #
        # ただし **60Hz の画面で 200fps 描いても見えるものは変わらない**。
        # 画面が出せるのは毎秒 60 コマまでで、余分に描いたコマはそのまま
        # 捨てられる(しかもこのウィジェットは vblank に同期していないので、
        # 捨てられ方も一定ではなく、2倍から外れるぶん上の説明にある「うなり」が
        # かえって戻ってくる)。上げて意味があるのは、高リフレッシュの
        # モニタを使っている場合と、測定目的で内部の更新間隔を詰めたい場合。
        target = float(cap) if cap > DEFAULT_MAX_FPS else min(float(cap), vsync_pref)
        hz = max(20.0, target)
        # Round to the nearest ms so the interval actually lands on the target
        # (8 ms for 120 fps) instead of being biased fast/slow.
        self._timer.setInterval(max(1, round(1000.0 / hz)))

    def _color(self, key: str) -> QColor:
        # 固定のダークパレット(self._palette)から引くだけ。テーマ切替で
        # 色が変わらないので、GENERATION による無効化はしない。
        c = self._qcolor_cache.get(key)
        if c is None:
            c = QColor(self._palette.get(key, "#ffffff"))
            self._qcolor_cache[key] = c
        return c

    def _font(self, size: int, bold: bool = False) -> QFont:
        cache_key = (size, bold)
        f = self._font_cache.get(cache_key)
        if f is None:
            f = QFont(self.font().family(), size, QFont.Bold if bold else QFont.Normal)
            self._font_cache[cache_key] = f
        return f

    def widget_height(self) -> int:
        """打音表記の帯を含めた現在の固定高さ。オフのときは帯の 26 px を
        まるごと確保しない(窓を大きくしないという要望のため)。"""
        return self.WIDGET_HEIGHT if self._se_text_enabled else self.WIDGET_HEIGHT_NO_SE

    def set_se_text_enabled(self, enabled: bool):
        """打音表記(ド/ドン/コ/カ/カッ)の表示切り替え。settings.json の
        se_text_enabled から復元され、環境設定ダイアログのチェックボックスで
        変更される。オフでも解析側のラベル計算は残る(切り替えが再解析なしで
        即反映されるように)が、描画だけを止める。

        あわせてウィジェットの固定高さも切り替える: オンなら帯の分だけ背が
        高く(212)、オフならもとの高さ(186)。収める側の窓は heightChanged を
        受けて自分の固定サイズを取り直す。"""
        enabled = bool(enabled)
        changed = (enabled != self._se_text_enabled)
        self._se_text_enabled = enabled
        h = self.widget_height()
        # setFixedHeight は min/max 両方を固定するので、まだ固定されていない
        # 段階(コンストラクタ直後、窓に入る前)でも安全に呼べる。
        if self.maximumHeight() != h or self.minimumHeight() != h:
            self.setFixedHeight(h)
        if changed:
            self.heightChanged.emit(h)
            self._request_repaint()

    # ------------------------------------------------------------------
    # 叩いた音符の飛び方(右上への直線移動)
    # ------------------------------------------------------------------
    @classmethod
    def hit_fly_offset(cls, elapsed: float):
        """判定線を通過してから `elapsed` 秒後の、判定点からのオフセット
        (dx, dy) を px で返す。dy は Qt と同じく下が正なので、上方向へは負。"""
        if elapsed <= 0.0:
            return (0.0, 0.0)
        progress = min(1.0, elapsed / cls.HIT_ANIM_DURATION)
        return (cls.HIT_FLY_DX * progress, -cls.HIT_FLY_DY * progress)

    #: ゲーム画面が1コマを描いているあいだだけ立つ印と、そのコマの現在値。
    _frame_open = False
    _frame_state = None

    def begin_frame(self):
        """ここから end_frame までは game_state() を1回だけ計算して使い回す。

        1コマのあいだに HUD・演出・レーンが別々に 5〜10 回呼んでいて、その
        たびに時計を読み直していた。1回にまとめると軽くなるうえ、同じコマの
        中で時刻が食い違うことも無くなる。"""
        self._frame_state = None
        self._frame_open = True

    def end_frame(self):
        self._frame_open = False
        self._frame_state = None

    def game_state(self):
        """いまの (譜面時刻, コンボ数, 直近ヒット)。_read_game_state を参照。"""
        if not self._frame_open:
            return self._read_game_state()
        got = self._frame_state
        if got is None:
            got = self._frame_state = self._read_game_state()
        return got

    def _read_game_state(self):
        """本家レイアウト(game_screen.py)がHUDを描くのに要る現在値をまとめて返す。

        戻り値: (譜面時刻, コンボ数, 直近ヒット or None)
        直近ヒットは (判定線を通過してからの秒数, 音符の文字, コンボ番号)。
        レーン側が既に持っている情報をそのまま渡すだけなので、HUD 用に
        別途カウントを持たずに済み、シークしてもズレない。"""
        # 返す時刻はレーンと同じ「TNDE の読んだ時刻」(_view_time)。HUD・
        # ゲージ・背景もレーンと同じ瞬間の絵になる(TNDE は1フレームに1つの
        # 時刻しか読まない)。判定の見送りだけは本当の時刻で進める(絵の
        # 読み方で判定がずれないように)。
        real = self._current_chart_time()
        now = self._view_time(real)
        st = self._play_state
        if st is not None:
            # 演奏モードでは「時刻から数える」をやめ、叩いた記録を見る。
            # 同時押しの猶予を待っている打があるなら、その時刻より先へは
            # 見送りを進めない(待っている間に窓から出て不可になるのを防ぐ)。
            pend = self._pending_presses
            st.advance(min(real, pend[0][0]) if pend else real)
            return now, st.combo, self._play_recent_hit(st, now)
        j = self._paused_on_note(now)
        combo = j + 1 if j is not None else self.combo_at(now)
        return now, combo, self._recent_hit(now)

    def combo_at(self, chart_time) -> int:
        """再生モードの、その譜面時刻までのコンボ(=判定線を通った音符の数)。
        HUD の game_state と同じ数え方。結果画面もここを使う。"""
        return bisect.bisect_right(self._note_times, float(chart_time))

    @staticmethod
    def _play_recent_hit(st, now):
        """演奏モードの直近ヒット (経過秒, 音符の文字, コンボ番号)。"""
        lj = st.last_judge
        if lj is None:
            return None
        return (now - lj[0], lj[2], lj[3])

    def total_notes(self) -> int:
        return len(self._note_times)

    def recent_hits(self, now: float, window: float):
        """window 秒以内に判定線を通過した音符 [(経過秒, 文字), ...]。

        _recent_hit() は直近の1個だけだが、魂ゲージへ飛ばす演出は複数が
        同時に飛ぶので、区間で取れるようにする。二分探索するだけなので
        こちらも状態を持たず、シークしても矛盾しない。"""
        if not self._note_times or window <= 0.0:
            return []
        st = self._play_state
        if st is not None:
            # 演奏モードでは、叩いて入った音符だけ飛ばす。不可と見送りは
            # 飛ばさない(魂も入らないので、飛ぶ絵だけ出るのはおかしい)。
            out = []
            for i in range(len(self._note_times) - 1, -1, -1):
                ht = st.hit_time(i)
                if ht is None:
                    continue
                el = now - ht
                if el < 0.0:
                    continue
                if el >= window:
                    break
                if st.judge_of(i) != "bad":
                    out.append((el, self._note_chars[i]))
            return out
        hi = bisect.bisect_right(self._note_times, now)
        lo = bisect.bisect_left(self._note_times, now - window)
        out = []
        for i in range(hi - 1, lo - 1, -1):
            t = self._note_times[i]
            if self._reveal_time is not None and t < self._reveal_time:
                break
            out.append((now - t, self._note_chars[i]))
        return out

    def recent_roll_hits(self, now: float, window: float):
        """window 秒以内に叩いた**連打**の打 [(経過秒, 文字), ...]。

        魂ゲージへ飛ばす演出に使う。音符(recent_hits)と同じ形で返すので、
        呼ぶ側は足し合わせるだけでよい。

        打の時刻は打音・太鼓の光(roll_tick)とまったく同じ決め方 — 区間を
        打数で等分した位置。ずれると「叩いた手」と「飛んだ音符」が合わない。

        文字は大連打なら "3"(大ドン)、ふつうの連打なら "1"(ドン)。飛ぶ音符の
        大きさが連打の大きさと揃う。打音と太鼓の光は面だけで扱っているので
        面(ドン)なのは変わらない。風船・くす玉は含めない(あちらは叩いても
        音符が飛ばない扱い)。"""
        if window <= 0.0 or not self._rolls:
            return []
        out = []
        t0 = now - window
        starts = self._span_starts[0]
        st = self._play_state
        if st is not None:
            # 演奏モード(オート OFF): 等分した自動の打ではなく、**実際に
            # 叩いた打**を連打区間の中だけ飛ばす。面はドン、縁はカ
            # (大連打なら大ドン/大カ)。利用者の指定 2026-12-02。
            for el, kind, _side in st.recent_presses(now, window):
                t = now - el
                k = bisect.bisect_right(starts, t) - 1
                if k < 0 or k >= len(self._rolls):
                    continue
                span = self._rolls[k]
                if not (span[0] <= t <= span[1]):
                    continue
                big = str(span[2]) == "6"
                if kind == KIND_KA:
                    out.append((el, "4" if big else "2"))
                else:
                    out.append((el, "3" if big else "1"))
            return out
        # 区間は重ならないので、窓に掛かりうるのは今の1つと1つ前くらい。
        j = bisect.bisect_right(starts, now) - 1
        for k in (j, j - 1):
            if k < 0 or k >= len(self._rolls):
                continue
            span = self._rolls[k]
            start, end, hits = span[0], span[1], span[-1]
            if not hits or hits <= 0 or end <= start:
                continue
            # 区間の3つ目が音符の文字。'6' が大連打。
            char = "3" if str(span[2]) == "6" else "1"
            interval = (end - start) / float(hits)
            if interval <= 0.0:
                continue
            i_hi = min(int((min(now, end) - start) / interval), hits - 1)
            i_lo = max(0, int((max(t0, start) - start) / interval))
            for i in range(i_hi, i_lo - 1, -1):
                t = start + i * interval
                if t0 < t <= now:
                    out.append((now - t, char))
        return out

    def recent_drum_hits(self, now: float, window: float):
        """window 秒以内に太鼓を光らせるべき打 [(経過秒, 文字, 番号), ...]。

        音符と、連打・風船・くす玉の打の両方を混ぜて、**新しい順**に返す。
        番号は左右どちらの面を光らせるかを決めるのに使う(偶数=左 / 奇数=右)
        もので、_recent_hit / roll_tick が返すものと同じ数え方。

        光が消える前に次を叩いたとき、前の光を消さずに重ねるためのもの。
        1つだけ返していたころは、叩くたびに前の光が消えて点滅して見えた。
        二分探索で引き直すだけなので、シークしても矛盾しない。"""
        out = []
        if window <= 0.0:
            return out
        st = self._play_state
        if st is not None:
            # 演奏モードは譜面ではなく**押したキー**で光る。空打ちでも光る。
            # 番号の偶奇が左右なので、叩いた側(0=左 / 1=右)をそのまま渡す。
            for el, kind, side in st.recent_presses(now, window):
                out.append((el, "1" if kind == KIND_DON else "2", side))
            return out
        t0 = now - window
        if self._note_times:
            hi = bisect.bisect_right(self._note_times, now)
            lo = bisect.bisect_left(self._note_times, t0)
            for i in range(hi - 1, lo - 1, -1):
                t = self._note_times[i]
                if self._reveal_time is not None and t < self._reveal_time:
                    break
                out.append((now - t, self._note_chars[i], i + 1))
        # 連打・風船・くす玉。打の時刻は打音・roll_tick と同じ決め方。
        for spans, starts in zip(
                (self._rolls, self._balloons, self._kusudamas),
                self._span_starts):
            if not spans:
                continue
            j = bisect.bisect_right(starts, now) - 1
            # 区間は重ならないので、窓に掛かりうるのは今の1つと1つ前だけ。
            for k in (j, j - 1):
                if k < 0 or k >= len(spans):
                    continue
                start, end, hits = spans[k][0], spans[k][1], spans[k][-1]
                if not hits or hits <= 0 or end <= start:
                    continue
                interval = self._span_interval(spans, start, end, hits)
                if interval <= 0.0:
                    continue
                hits = self._span_hits(spans, start, end, hits)
                i_hi = min(int((min(now, end) - start) / interval), hits - 1)
                i_lo = max(0, int((max(t0, start) - start) / interval))
                for i in range(i_hi, i_lo - 1, -1):
                    t = start + i * interval
                    if t0 < t <= now:
                        out.append((now - t, "1", i + 1))
        out.sort(key=lambda h: h[0])
        return out

    def roll_tick(self, now: float):
        """連打・風船・くす玉を叩いている最中なら (直前の打からの経過秒, 打数)。

        打の時刻は打音と同じ決め方 — 区間を打数で等分した位置(preview_dock の
        _roll_tick_notes と同じ)。あちらは音、こちらは太鼓の絵で、同じ拍で
        動かないと音と手が合わない。叩いていなければ None。"""
        for spans, starts in zip(
                (self._rolls, self._balloons, self._kusudamas),
                self._span_starts):
            if not spans:
                continue
            # どれも開始順に並んでいるので、now より前に始まった最後の1つ
            # だけを見ればよい(同じ種類の区間は重ならない)。
            j = bisect.bisect_right(starts, now) - 1
            if j < 0:
                continue
            span = spans[j]
            start, end, hits = span[0], span[1], span[-1]
            if not (start <= now < end) or not hits or hits <= 0:
                continue
            interval = self._span_interval(spans, start, end, hits)
            if interval <= 0.0:
                continue
            hits = self._span_hits(spans, start, end, hits)
            i = int((now - start) / interval)
            if i >= hits:
                continue
            return (now - (start + i * interval), i + 1)
        return None

    def _span_interval(self, spans, start, end, hits):
        """その区間の打の間隔(秒)。

        風船・くす玉は**必ず連打と同じ速さ**で叩く。区間が短くて叩ききれない
        ときに (end-start)/打数 で割ると、間隔が引き伸ばされて連打より遅く
        叩くことになる。連打(_rolls)は打数が区間の長さから決まっているので
        どちらの式でも同じだが、そろえておく。"""
        if spans is self._rolls:
            return (end - start) / float(hits) if hits else 0.0
        return 1.0 / self._roll_hit_speed

    def _span_hits(self, spans, start, end, hits):
        """その区間で実際に叩く打数。打音(preview_dock._roll_tick_notes)と同じ数え方。

        連打は区間の打数そのまま。風船・くす玉は 1/秒速 おきに頭から叩くので、
        区間に入るのは 切り捨て(長さ×秒速) 打までで、必要打数で頭打ち。
        これを通さずに「区間の終わりより前の打」を全部光らせていたため、
        叩ききれない短い風船では打音より1回多く太鼓が光っていた
        (利用者の報告 2026-11-13。7080 を BPM240・秒速45 で音5回・光6回)。"""
        if spans is self._rolls:
            return int(hits)
        fit = int(max(0.0, end - start) * self._roll_hit_speed + 1e-6)
        return min(int(hits), fit)

    BALLOON_BROKE_SEC = 0.30     # 割れたあと、その絵を出しておく時間
    # --- 叩ききれなかったとき(本家の実測。60fps の映像を1コマずつ数えた) ---
    #   区間の終わりから 4コマ(67ms)で しぼむ。コマ4 → コマ0 へ逆再生。
    #   そのあと小さいまま右下へ飛んでいく。速さは 1コマ +9,+5px(1920)で、
    #   1280 に直すと毎秒 (368, 216)px。0.5 秒後もまだ画面に残っていた。
    #: 割れなかったときに、しぼんで飛ぶ絵を出すか。今は出さない —
    #: 区間の終わりで風船もどんちゃんも消える。挙動を詰めてから戻す。
    BALLOON_FAIL_MOTION = False
    BALLOON_DEFLATE_SEC = 0.067      # しぼむのにかける時間
    BALLOON_ESCAPE_SEC = 0.80        # 飛んでいって消えるまで
    BALLOON_ESCAPE_VX = 368.0        # 右へ(px/秒)
    BALLOON_ESCAPE_VY = 216.0        # 下へ(px/秒)
    BALLOON_ESCAPE_SHRINK = 0.55     # 飛び終わりの大きさ(倍)

    def _auto_pop_at(self, end):
        """再生モードで叩ききる風船が**割れる瞬間**(= 最後の1打)。

        区間は「叩ききる時刻」まで切り詰めてあり、最後の1打は終点の1打ぶん
        手前に入る(tja_analyzer.balloon_pop_time と同じ)。ここで割らないと
        終点までの 1/秒速 のあいだ残り打数「0」が出たままになる
        (利用者の指定 2026-12-02「残り打数(0)は表示せず割るモーションを」)。"""
        return end - 1.0 / max(1.0, float(self._roll_hit_speed))

    def balloon_pop_elapsed(self, now: float, window: float):
        """直近に風船が割れてからの経過秒。window 秒より前なら None。

        虹のように「割れた瞬間から流す」演出に使う。区間は割れる時刻まで
        切り詰めたほうなので、end がそのまま割れた瞬間。

        叩ききれなかった風船は割れないので、数に入れない(虹も出ない)。"""
        best = None
        st = self._play_state
        if st is not None:
            # 演奏モードは「叩ききった時刻」。区間の終点ではない。
            for spans in (self._balloons, self._kusudamas):
                for sp0 in spans:
                    sp = st.span_at_start(sp0[0])
                    if sp is None or sp.pop_t is None:
                        continue
                    el = now - sp.pop_t
                    if 0.0 <= el < window and (best is None or el < best):
                        best = el
            return best
        for spans, starts, flags in zip(
                (self._balloons, self._kusudamas), self._span_starts[1:],
                (self._balloon_pops, self._kusudama_pops)):
            if not spans:
                continue
            j = bisect.bisect_right(starts, now) - 1
            while j >= 0:
                end = spans[j][1]
                if flags[j]:
                    end = max(spans[j][0], self._auto_pop_at(end))
                if end <= now:
                    if flags[j]:
                        el = now - end
                        if el < window and (best is None or el < best):
                            best = el
                    break
                j -= 1
        return best

    def _play_span_end(self, start, fallback):
        """演奏モードでの区間の終点。再生モードならそのまま返す。

        レーンが持っている風船の区間は balloon_pop_spans() で「自動で
        叩ききる時刻」まで切り詰めてある。演奏モードでは本来の終点まで
        叩けるので、記録側(_Span.end)のほうを使う。"""
        st = self._play_state
        if st is None:
            return fallback
        sp = st.span_at_start(start)
        return fallback if sp is None else sp.end

    def _play_balloon_view(self, now: float):
        """演奏モードで判定枠に出す風船の (コマ, 割れてからの秒)。

        出さないときは None。再生モードとは決め方がまるで違う:

          ふくらみ … 区間の経過時間ではなく **叩いた数の割合**
          割れる  … 区間の終点ではなく **叩ききった瞬間**
          出す出さない … 一度も叩いていない風船は出さない(本家も、最初の
                        1打で初めて風船の絵が出る)。叩ききれなかった風船は
                        終点で消える。

        割れてからの秒は破裂のコマを出しておく時間に使う。割れていなければ
        None を返す。"""
        st = self._play_state
        if st is None:
            return None
        for spans, starts in zip((self._balloons, self._kusudamas),
                                 self._span_starts[1:]):
            if not spans:
                continue
            j = bisect.bisect_right(starts, now) - 1
            if j < 0:
                continue
            b_start = spans[j][0]
            if now < b_start:
                continue
            sp = st.span_at_start(b_start)
            if sp is None or not sp.begun:
                continue
            # **終点は記録側のものを使う。** レーンが持っている区間は
            # 「自動で叩ききる時刻」まで切り詰めたほうで、演奏モードだと
            # まだ叩けるうちに風船が消えてしまう(実際に消えた)。
            b_end = sp.end
            if sp.pop_t is not None:
                el = now - sp.pop_t
                if 0.0 <= el < self.BALLOON_BURST_SEC:
                    return (self.BALLOON_BURST_FRAME, el)
                continue
            if now >= b_end:
                continue        # 叩ききれなかった。終点で消す
            ratio = sp.hits / float(max(1, sp.need))
            last = self.BALLOON_BURST_FRAME - 1
            return (max(0, min(last, int(round(ratio * last)))), None)
        return None

    def balloon_sprite_frame(self, now: float):
        """判定枠に固定して出す風船の絵のコマ番号。出さないときは None。

        _hide_balloon_sprite でレーン側の描画を止めたぶんを、画面側が
        どんちゃんより手前に描き直すのに使う。コマの決め方はレーン側と
        同じ式(区間の進み具合で 0..4、割れたら 5)。"""
        burst = self.BALLOON_BURST_SEC if self._skin_balloon_seq is not None else 0.0
        if self._skin_balloon_seq is None:
            return None
        if self._play_state is not None:
            view = self._play_balloon_view(now)
            return None if view is None else view[0]
        for spans, starts, flags in zip(
                (self._balloons, self._kusudamas), self._span_starts[1:],
                (self._balloon_pops, self._kusudama_pops)):
            if not spans:
                continue
            j = bisect.bisect_right(starts, now) - 1
            if j < 0:
                continue
            b_start, b_end = spans[j][0], spans[j][1]
            if flags[j]:
                b_end = max(b_start, self._auto_pop_at(b_end))
            if not (b_start <= now < b_end + burst):
                continue
            span = max(1e-6, b_end - b_start)
            prog = min(1.0, max(0.0, (now - b_start) / span))
            return 5 if now >= b_end else min(4, int(prog * 5))
        return None

    def balloon_sprite_state(self, now: float):
        """判定枠に出す風船の (コマ, 右へのずれ, 下へのずれ, 倍率)。

        出さないときは None。叩ききれた風船は今までどおり、割れるまで
        コマが進んで、そのあと破裂のコマ。叩ききれなかった風船は割れず、
        しぼんでから右下へ飛んでいく(BALLOON_* の説明を参照)。"""
        if self._skin_balloon_seq is None:
            return None
        if self._play_state is not None:
            # 演奏モードは叩いた数で決まる。しぼんで飛ぶ動きは今は出さない
            # (再生モードと同じく、叩ききれなければ終点で消す)。
            view = self._play_balloon_view(now)
            return None if view is None else (view[0], 0.0, 0.0, 1.0)
        for spans, starts, flags in zip(
                (self._balloons, self._kusudamas), self._span_starts[1:],
                (self._balloon_pops, self._kusudama_pops)):
            if not spans:
                continue
            j = bisect.bisect_right(starts, now) - 1
            if j < 0:
                continue
            b_start, b_end = spans[j][0], spans[j][1]
            if now < b_start:
                continue
            if flags[j]:
                # 叩ききれる風船は最後の1打の瞬間に割る(残り0を出さない)。
                b_end = max(b_start, self._auto_pop_at(b_end))
            if now < b_end:
                span = max(1e-6, b_end - b_start)
                prog = min(1.0, max(0.0, (now - b_start) / span))
                return (min(4, int(prog * 5)), 0.0, 0.0, 1.0)
            el = now - b_end
            if flags[j]:
                # 叩ききれた。破裂のコマを少しだけ。
                if el < self.BALLOON_BURST_SEC:
                    return (5, 0.0, 0.0, 1.0)
                continue
            # 叩ききれなかった。今は区間の終わりでそのまま消す。
            if not self.BALLOON_FAIL_MOTION:
                continue
            if el < self.BALLOON_DEFLATE_SEC:
                t = el / self.BALLOON_DEFLATE_SEC
                return (max(0, 4 - int(t * 5)), 0.0, 0.0, 1.0)
            el -= self.BALLOON_DEFLATE_SEC
            if el >= self.BALLOON_ESCAPE_SEC:
                continue
            t = el / self.BALLOON_ESCAPE_SEC
            k = 1.0 + (self.BALLOON_ESCAPE_SHRINK - 1.0) * t
            return (0, self.BALLOON_ESCAPE_VX * el,
                    self.BALLOON_ESCAPE_VY * el, k)
        return None

    def draw_balloon_sprite_at(self, painter, x, y, frame):
        """風船の絵を任意の位置に1コマ描く(画面側の板から呼ぶ)。"""
        self._draw_balloon_sprite(painter, x, y, frame)

    def balloon_state(self, now: float):
        """風船・くす玉の様子。"hitting" / "broke" / None。

        どんちゃんの絵を切り替えるのに使う。区間は「割れる時刻まで
        切り詰めた」ほう(_balloons/_kusudamas)なので、end がそのまま
        割れた瞬間になる。"""
        for spans, starts, flags in zip(
                (self._balloons, self._kusudamas), self._span_starts[1:],
                (self._balloon_pops, self._kusudama_pops)):
            if not spans:
                continue
            j = bisect.bisect_right(starts, now) - 1
            if j < 0:
                continue
            start, end = spans[j][0], spans[j][1]
            st = self._play_state
            if st is not None:
                # 演奏モード(オート OFF): 叩いた記録で決める。叩き始めて
                # いなければ何も出さず、叩ききっていなければ割れない。
                sp = st.span_at_start(start)
                if sp is None:
                    continue
                if sp.pop_t is not None:
                    if sp.pop_t <= now < sp.pop_t + self.BALLOON_BROKE_SEC:
                        return "broke"
                    continue
                if sp.begun and start <= now < sp.end:
                    return "hitting"
                continue
            if start <= now < end:
                return "hitting"
            # 叩ききれなかった風船は割れない。割った顔も出さない。
            if flags[j] and end <= now < end + self.BALLOON_BROKE_SEC:
                return "broke"
        return None

    def note_sprite(self, char: str):
        """音符の絵と、大音符かどうか。画面側が同じ絵で飛ばすのに使う。"""
        big = char in NOTE_BIG
        sprites = self._sprites_big if big else self._sprites_small
        return sprites.get(char), big

    def live_tap_count(self, now=None):
        """連打の数え上げ / 風船・くす玉の残り打数。区間外は None。
        本家レイアウトではレーンの上に余白が無く、この読み出しを画面側
        (game_screen.py)が描くので、そこから呼べるように公開する。"""
        t = self._current_chart_time() if now is None else now
        st = self._play_state
        if st is not None:
            return st.live_span_count(t)
        return self._live_top_count(t)

    def gogo_regions(self):
        """ゴーゴー区間 [(start, end), ...]。画面側の演出用。"""
        return self._gogo_regions

    def lyric_at(self, now):
        """その時刻に出ている歌詞(#LYRIC)。無ければ空。

        次の #LYRIC が来るまで出し続ける。文字列の無い #LYRIC は
        そこで消す合図なので、空を返す(実譜面での使われ方どおり)。"""
        starts = self._lyric_starts
        if not starts:
            return ""
        i = bisect.bisect_right(starts, now) - 1
        return self._lyrics[i][1] if i >= 0 else ""

    def bpm_at(self, t: float) -> float:
        """時刻 t で効いている BPM。解析済みの bpm_changes を二分探索する。"""
        if not self._bpm_changes:
            return 0.0
        return float(self._bpm_changes[self._idx_at(self._bpm_times, t)][1])

    def scroll_at(self, t: float) -> float:
        """時刻 t で効いている #SCROLL。時刻の列は譜面を読んだときに作ってある。"""
        if not self._scroll_changes:
            return 1.0
        return float(self._scroll_changes[self._idx_at(self._scroll_times, t)][1])

    def is_gogo(self, t: float) -> bool:
        """時刻 t がゴーゴー区間の中か。"""
        if not self._gogo_starts:
            return False
        i = bisect.bisect_right(self._gogo_starts, t) - 1
        if i < 0:
            return False
        return t < self._gogo_regions[i][1]

    def note_time(self, index):
        """index 番目(1始まり)の音符の譜面時刻。範囲外は None。"""
        i = int(index) - 1
        if 0 <= i < len(self._note_times):
            return self._note_times[i]
        return None

    # 連打が終わったあと、扇を出しておく時間。叩き終わった打数を見せる。
    # 音源読み込み中にレーンへ出す幕。
    LOADING_TEXT = "Loading Now"
    LOADING_FONT_SIZE = 34

    ROLL_HOLD_SEC = 1.433
    # そのうち最後の何秒かけて薄くしながら消すか。
    ROLL_FADE_SEC = 0.083

    def _loading_font(self):
        """読み込み中の幕に使う字。曲名と同じ勘亭流。

        ここだけ素の等幅だと、太鼓の画面の中で1か所だけ浮いて見える。
        素材(Kanteiryu.otf)が無い環境では、これまでどおりの字に落ちる。"""
        f = self._font(self.LOADING_FONT_SIZE, True)
        fam = self._kanteiryu_family()
        if fam:
            f.setFamily(fam)
        return f

    _kanteiryu = None

    def _kanteiryu_family(self):
        """勘亭流の書体名。1回だけ読んで覚える(無ければ空)。"""
        if ChartPreviewWidget._kanteiryu is None:
            ChartPreviewWidget._kanteiryu = ""
            try:
                import os
                from PySide6.QtGui import QFontDatabase
                path = os.path.join(str(settings_mod.skin_dir()),
                                    "Kanteiryu.otf")
                if os.path.exists(path):
                    fid = QFontDatabase.addApplicationFont(path)
                    fams = (QFontDatabase.applicationFontFamilies(fid)
                            if fid != -1 else [])
                    if fams:
                        ChartPreviewWidget._kanteiryu = fams[0]
            except Exception:  # noqa: BLE001
                pass
        return ChartPreviewWidget._kanteiryu

    def live_tap_state(self, now=None):
        """(打数, 種別) を返す。何も出さないときは (None, None)。

        戻り値は (打数, 種別, 濃さ)。種別は "roll"(連打) か "balloon"
        (風船・くす玉)。本家は連打が金の扇、風船が吹き出しと見た目が別なので、
        画面側が描き分けられるようにする。

        連打は区間を過ぎても ROLL_HOLD_SEC のあいだ最終打数を出しておく。
        ただし次の連打・風船が始まるまで — 次が来たらそちらが優先で、
        前の打数が残って「風船の脇に連打の数が出ている」ようにはしない。
        自然に消えるときだけ最後の ROLL_FADE_SEC で薄くする(次が来て
        入れ替わるときは薄くしない — 一瞬なので、かえって目につく)。"""
        t = self._current_chart_time() if now is None else now
        st = self._play_state
        if st is not None:
            # 演奏モードは叩いた数そのもの。連打は数え上がり、風船は残りを
            # 減らす。叩ききった風船はその場で消える(残り0を出したままに
            # しない)。一度も叩いていない風船も出さない。
            sp = st.span_at(t)
            if sp is not None:
                if sp.need <= 0:
                    # 1打も叩いていない連打は扇も出さない(素通りしている。
                    # 利用者の指定 2026-12-04)。1打目で開く。
                    if sp.hits <= 0:
                        return None, None, 0.0
                    return sp.hits, "roll", 1.0
                if sp.begun and sp.pop_t is None:
                    return sp.need - sp.hits, "balloon", 1.0
                return None, None, 0.0
            held = self._held_roll(t)
            if held is None:
                return None, None, 0.0
            _count, alpha = held
            last = None
            for r in self._rolls:
                if r[1] > t:
                    break
                last = r
            sp = None if last is None else st.span_at_start(last[0])
            if sp is None or sp.hits <= 0:
                return None, None, 0.0
            return sp.hits, "roll", alpha
        for r in self._rolls:
            if r[0] <= t <= r[1]:
                return self._live_top_count(t), "roll", 1.0
        for spans in (self._balloons, self._kusudamas):
            for sp in spans:
                if sp[0] <= t < sp[1]:
                    c = self._live_top_count(t)
                    if c is None:
                        return None, None, 0.0   # 割れた(残り0は出さない)
                    return c, "balloon", 1.0
        held = self._held_roll(t)
        if held is not None:
            count, alpha = held
            return count, "roll", alpha
        return None, None, 0.0

    def _held_roll(self, now):
        """直前に終わった連打の (最終打数, 濃さ)。出す時間を過ぎている /
        次の区間が始まっているなら None。"""
        if not self._rolls:
            return None
        last = None
        for r in self._rolls:
            if r[1] > now:
                break
            last = r
        if last is None:
            return None
        stop = last[1] + self.ROLL_HOLD_SEC
        faded = True          # 時間切れで自然に消えるのか
        # 次に始まる区間(連打・風船・くす玉)より前でだけ出す。
        starts = [sp[0] for sp in self._live_spans]
        i = bisect.bisect_right(starts, last[1])
        if i < len(starts) and starts[i] < stop:
            stop = starts[i]
            faded = False     # 入れ替わりなので薄くしない
        if now >= stop:
            return None
        alpha = 1.0
        if faded and self.ROLL_FADE_SEC > 0:
            left = stop - now
            if left < self.ROLL_FADE_SEC:
                alpha = max(0.0, left / self.ROLL_FADE_SEC)
        return int(last[-1]), alpha


    def judge_sprite(self, kind=None):
        """判定文字の絵 (skin/Judge.png)。kind は "good"/"ok"/"bad"。

        省略すると「良」。再生モードは全部の音符が自動で良になるので、
        呼び出し側は省略してよい。"""
        if kind:
            spr = self._skin_judge_bands.get(kind)
            if spr is not None:
                return spr
        return self._skin_judge_good

    def current_judge(self):
        """演奏モードの直近の判定 ("good"/"ok"/"bad")。再生モードでは None。

        判定文字の絵を選ぶのに使う。「いつ叩いたか」は既存の game_state()
        の3つ目から取れるので、ここでは種類だけを返す。"""
        st = self._play_state
        return st.last_judge[1] if (st is not None and st.last_judge) else None

    def _splash_hit(self, now: float):
        """演奏モードのしぶき用 (経過秒, 文字, コンボ番号)。

        _recent_hit() は「判定線を通過した音符」を返すので、演奏モードで
        そのまま使うと **叩かなくても火花が出る**。ここは last_judge を
        見て、良か可で入ったときだけ返す(不可と見送りでは出さない)。"""
        st = self._play_state
        lj = st.last_judge if st is not None else None
        if lj is None or lj[1] == "bad":
            return None
        return (now - lj[0], lj[2], lj[3])

    #: 止めた位置がこの秒数以内で音符に重なっていれば、その音符を「叩いた
    #: 瞬間」として見せる。描く時刻は整数ミリ秒へ切り捨てる(_view_time)
    #: ので、グリッドに合わせて止めても音符より 1ms 弱手前になり、目の前の
    #: 音符がコンボに数えられず、1つ前の「良」が残って見えていた
    #: (利用者の報告 2026-12-10)。
    PAUSE_ON_NOTE_SEC = 0.0015
    #: そのとき演出を止めておく位置(叩いた直後のぎりぎり。利用者の指定)。
    PAUSE_HIT_PHASE = 0.0

    def _paused_on_note(self, now: float):
        """再生モードで止めているとき、今の時刻にほぼ重なる音符の番号。
        無ければ None。再生中・演奏モードでは使わない。"""
        if self._playing or self._play_state is not None:
            return None
        ts = self._note_times
        eps = self.PAUSE_ON_NOTE_SEC
        i = bisect.bisect_right(ts, now + eps) - 1
        if i >= 0 and now - ts[i] <= eps:
            return i
        return None

    def _recent_hit(self, now: float):
        """直近に判定線を通過した音符の (経過秒, 文字, コンボ番号) を返す。
        判定エフェクト(しぶき・「良」・コンボ演出)はこれだけから描ける。
        まだ1つも叩いていなければ None。

        f/j のリード再生中は、開始位置より前の音符は隠している。その音符で
        火花・「良」・太鼓の色が動くと、何も無いところが光って見えるので、
        隠している間はヒット自体を無かったことにする。"""
        j = self._paused_on_note(now)
        if j is not None:
            if self._reveal_time is not None and self._note_times[j] < self._reveal_time:
                return None
            return (self.PAUSE_HIT_PHASE, self._note_chars[j], j + 1)
        i = bisect.bisect_right(self._note_times, now) - 1
        if i < 0:
            return None
        if self._reveal_time is not None and self._note_times[i] < self._reveal_time:
            return None
        return (now - self._note_times[i], self._note_chars[i], i + 1)

    # ------------------------------------------------------------------
    # GOGO 判定リングの脈動 (PeepoDrumKit getGogoZoomAmount 移植)
    # ------------------------------------------------------------------
    def gogo_pulse(self, now: float) -> float:
        """ゴーゴータイムの ADSR 風エンベロープを 0..1 で返す。

        PeepoDrumKit (chart_editor_widgets_game.cpp:120-134) の fireAmount は
        0→2 (アタック 0.05s)、2→1 (ディケイ 0.20s)、ゴーゴー中は 1 を保持、
        区間終了後 1→0 (リリース 0.10s、二次関数)。ここでは扱いやすいよう
        2 で割って 0..1 に正規化しているので、ピーク 1.0 / サステイン 0.5。

        原典の laneAmount(レーンの縦ズーム)は **意図的に移植していない**:
        譜面レーンの比率は固定という設計方針のため。"""
        starts = self._gogo_starts
        if not starts:
            return 0.0
        i = bisect.bisect_right(starts, now) - 1
        if i < 0:
            return 0.0
        g0, g1 = self._gogo_regions[i]
        peak = self.GOGO_ATT + self.GOGO_DEC
        ft = now - g0
        if ft > peak:
            ft = peak
        over = 0.0
        if now >= g1:
            # 区間を出たあとは炎(gogo_fire_state)と同じ時計で消す。別の時計で
            # 測ると、長さが peak より短いゴーゴーで脈だけが炎より後まで
            # 生き残り、地も炎も無い暗いレーンに輪だけが残ってしまう。
            over = (now - g1) / self.GOGO_REL
            if over >= 1.0:
                return 0.0
            # 区間の終わりで保っていた値から落とす。
            ft = min(g1 - g0, peak)
        if ft >= self.GOGO_ATT:
            # 山(2.0)から定常(1.0)へ。形は実測に当てはめた GOGO_DEC_SHAPE。
            x = (ft - self.GOGO_ATT) / self.GOGO_DEC
            v = 1.0 + max(0.0, 1.0 - x) ** self.GOGO_DEC_SHAPE
        else:
            v = 2.0 * (ft / self.GOGO_ATT)
        v *= 0.5
        if over > 0.0:
            v *= 1.0 - over ** 2
        return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)

    def set_effects_lite(self, lite: bool):
        """通常再生以外かどうか。True の間は火花を出さず、判定円の光りだけにする。"""
        self._effects_lite = bool(lite)

    def paint_hit_explosion(self, painter, now, cx, cy):
        """判定枠の火花を (cx, cy) を中心に描く。

        炎(paint_gogo_fire)と同じ理由で、レーンの中と外の両方から呼ばれる。
        素材は 260x260 でレーン(高さ130)に対して大きく、そのままでは上下
        65px ずつが切られていた。"""
        self._draw_hit_explosion(painter, now, cx, cy)

    def judge_center(self):
        """判定円の中心 (x, y)。**このウィジェットの中の座標**。

        画面側がレーンの外へ炎を描くのに使う。paintEvent の judge_x /
        mid_y と同じ出し方にしてあるので、定数を変えても食い違わない。"""
        return (float(int(self.JUDGE_X)),
                float(int(self.TOP_MARGIN)) + int(self.LANE_HEIGHT) / 2.0)

    def paint_gogo_fire(self, painter, now, cx, cy):
        """判定枠の炎を (cx, cy) を中心に描く。描いたら True。

        **レーンの中と外の両方から呼ばれる。** レーンの中(このウィジェット)
        では音符より奥に置きたいが、炎は本家ではレーンの黒枠を越えて背景の
        上まではみ出す。ウィジェットは自分の矩形の外へ描けないので、画面側
        (game_screen)が背景の上にもう一度これを呼ぶ。内側はレーンが覆うので
        二重には見えない(加算合成でも重ならない)。"""
        st = self.gogo_fire_state(now)
        if st is None or self._skin_gogo_fire is None:
            return False
        fire_k, fire_op = st
        fr = self._skin_gogo_fire[int(now / self.GOGO_FIRE_FRAME_SEC)
                                  % len(self._skin_gogo_fire)]
        # 大音符の判定枠(外輪の直径 = JUDGE_RING_R*2)に横幅を合わせる。
        k = 2.0 * self.JUDGE_RING_R * self.GOGO_FIRE_FIT / fr.width() * fire_k
        fw, fh = fr.width() * k, fr.height() * k
        # 切る前のセル中心(180,185)が判定円に来るように置く。切った矩形の
        # 中心に合わせると、炎が右上に伸びている絵なので位置がずれる。
        ox, oy = self._gogo_fire_org
        ax = (self.GOGO_FIRE_CELL[0] / 2.0 - ox) * k
        ay = (self.GOGO_FIRE_CELL[1] / 2.0 - oy) * k
        # 素材は不透明に近いフラットな橙のシルエットなので、そのまま置くと
        # 判定円を塗りつぶした塊になる。判定円と同じく**加算合成**にすると
        # 地の上で光って見え、下の判定円も透ける。
        rect = QRectF(cx - ax + self.GOGO_FIRE_OFF[0],
                      cy - ay + self.GOGO_FIRE_OFF[1], fw, fh)
        self.last_fire_rect = rect
        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode_Plus)
        painter.setOpacity(fire_op)
        painter.drawPixmap(rect, fr, QRectF(fr.rect()))
        painter.restore()
        return True

    def gogo_fire_state(self, now: float):
        """判定枠の炎の (大きさの倍率, 濃さ)。ゴーゴーに関係なければ None。

        大きさは定常を 1.0 とした倍率。**本家の映測そのもの**:

            0ms 0.61 → 33ms 1.78(山) → 300ms 1.00(定常)

        濃さは一定。実測で面積が半径の2乗どおりに動いていた = 濃さは
        変わっていない、と分かったため。区間が終わったあとだけ薄くして消す。

        gogo_pulse(PeepoDrumKit 由来の 0..1)と分けているのは、あちらが
        「山 1.0 / 定常 0.5」という別の尺度で、素材が無いときの自前リングも
        使っているから。炎の見た目はこちらに閉じている。"""
        starts = self._gogo_starts
        if not starts:
            return None
        i = bisect.bisect_right(starts, now) - 1
        if i < 0:
            return None
        g0, g1 = self._gogo_regions[i]
        el = now - g0
        if el < 0.0:
            return None
        if now > g1:
            # 区間の外。大きさは定常のまま、濃さだけ落として消す。
            over = (now - g1) / self.GOGO_REL
            if over >= 1.0:
                return None
            return (1.0, self.GOGO_FIRE_OPACITY * (1.0 - over))
        peak = 1.0 + self.GOGO_FIRE_BURST
        if el < self.GOGO_ATT:
            u = (el / self.GOGO_ATT) ** self.GOGO_ATT_SHAPE
            k = self.GOGO_FIRE_START + (peak - self.GOGO_FIRE_START) * u
        elif el < self.GOGO_ATT + self.GOGO_DEC:
            x = (el - self.GOGO_ATT) / self.GOGO_DEC
            k = 1.0 + self.GOGO_FIRE_BURST * (1.0 - x) ** self.GOGO_DEC_SHAPE
        else:
            k = 1.0
        return (k, self.GOGO_FIRE_OPACITY)

    def _gogo_open_scale(self, now: float):
        """ゴーゴー区間の地(Lane_GoGo.png / GOGO_TINT)を「縦中央から広がる」
        動きにするための縦倍率を返す。区間外なら None(=描かない)。

        本家の映像を1コマずつ測って決めた動き(クラス定数 GOGO_OPEN_MIN /
        HOLD / RISE のコメントに実測値と当てはめがある)。出はじめの細い帯で
        少し止まり、そこからは**等速**で開く。抜けるとき(区間終了後)は本家と
        同じく即座に描かなくなるだけで、閉じるモーションは無い。判定円まわり
        の炎(GoGoFire.png)や判定リングの脈動(gogo_pulse)はここでは触らない。"""
        starts = self._gogo_starts
        if not starts:
            return None
        i = bisect.bisect_right(starts, now) - 1
        if i < 0:
            return None
        g0, g1 = self._gogo_regions[i]
        if not (g0 <= now <= g1):
            return None
        elapsed = now - g0
        if elapsed < self.GOGO_OPEN_HOLD:
            return self.GOGO_OPEN_MIN
        u = (elapsed - self.GOGO_OPEN_HOLD) / self.GOGO_OPEN_RISE
        if u >= 1.0:
            return 1.0
        return self.GOGO_OPEN_MIN + (1.0 - self.GOGO_OPEN_MIN) * u

    SE_MIN_CONTRAST = 3.0  # WCAG 2.1 minimum for large/bold text

    @staticmethod
    def _relative_luminance(c: QColor) -> float:
        def channel(v):
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return (0.2126 * channel(c.redF()) + 0.7152 * channel(c.greenF())
                + 0.0722 * channel(c.blueF()))

    @classmethod
    def _contrast_ratio(cls, a: QColor, b: QColor) -> float:
        la, lb = cls._relative_luminance(a), cls._relative_luminance(b)
        hi, lo = (la, lb) if la >= lb else (lb, la)
        return (hi + 0.05) / (lo + 0.05)

    def _se_color(self, key: str) -> QColor:
        """打音表記用の色。基本は音符と同じ don/ka 色だが、ライトテーマの
        `surface`(白)の上では ka (#0dcaf0) のように輝度が高い色がそのままだと
        読めない(コントラスト比 1.9)。WCAG のコントラスト比で測って足りない
        場合だけ、背景と反対方向へ段階的に寄せてから使う。テーマ生成番号が
        進むと _color() 側で _qcolor_cache ごと捨てられるので、ここも同じ
        タイミングで作り直される(計算はテーマ切替時のみ、毎フレームではない)。
        """
        cache_key = ("se", key)
        # Touch _color first: it is what drops the shared cache on a theme
        # switch, which must happen before we look for our own entry.
        base = self._color(key)
        c = self._qcolor_cache.get(cache_key)
        if c is None:
            bg = self._color("surface")
            bg_is_light = self._relative_luminance(bg) > 0.5
            c = QColor(base)
            # 10 steps of 25% is always enough to reach black/white, so this
            # terminates regardless of palette.
            for _ in range(10):
                if self._contrast_ratio(c, bg) >= self.SE_MIN_CONTRAST:
                    break
                c = c.darker(125) if bg_is_light else c.lighter(125)
            self._qcolor_cache[cache_key] = c
        return c

    def _draw_roll_se(self, painter, x0, x1, big, se_y, fy, footer_h):
        """連打の打音表記を区間いっぱいに伸ばして描く。

        「連打」(大なら「連打(大)」)を頭に置き、そこから区間の終わりまで
        「ー」を隙間なく敷き詰め、最後を「ーっ‼」で締める。ー は途中で
        切れると線が途切れて見えるので、敷き詰めた上から尾と頭を重ねて
        描き、はみ出したぶんはクリップで落とす。"""
        head = self._se_scaled("れんだ", big, footer_h)
        mid = self._se_scaled(self.SE_ROLL_MID, False, footer_h)
        tail = self._se_scaled(self.SE_ROLL_TAIL, False, footer_h)
        if head is None or mid is None or tail is None:
            # 素材が無い環境。文字で「連打ーーっ!!」相当を1つ置くに留める。
            size = self.SE_FONT_SIZE_BIG if big else self.SE_FONT_SIZE_SMALL
            st = self._se_static_text("連打(大)" if big else "連打", size)
            painter.setFont(self._font(size, True))
            sz = st.size()
            painter.drawStaticText(int(x0 - sz.width() / 2.0),
                                   int(self._se_text_top(fy, size)), st)
            return
        # 頭と尾はそれぞれ連打の頭・尾の音符に中心をそろえる(帯の丸と同じ)。
        # 絵の中の位置は実画素、置く場所は論理座標なので d で割る。
        d = head.devicePixelRatio()
        head_l = x0 - head.width() / d / 2.0
        head_r = head_l + head.width() / d
        tail_r = x1 + tail.width() / d / 2.0
        tail_l = tail_r - tail.width() / d
        # 尾の素材「っ‼」には**先頭に「ー」が付いている**(ラベルは "っ!!" だが
        # 絵は「ーっ‼」)。そのまま置くと、引き伸ばした線の先にもう一本、
        # 太さも高さも違う短い「ー」がぶら下がって見える。先頭の「ー」ぶんは
        # 描かず、代わりに引き伸ばした線をそこまで届かせる。
        # 「っ‼」の位置は変えない(‼ が連打の終わりの音符に来るのは本家と同じ)。
        head_y = self._se_draw_y("れんだ", big, footer_h, se_y)
        mid_y = self._se_draw_y(self.SE_ROLL_MID, False, footer_h, se_y,
                                align_label="れんだ")
        tail_y = self._se_draw_y(self.SE_ROLL_TAIL, False, footer_h, se_y,
                                 align_label="れんだ")
        cut = self._roll_tail_dash(tail, mid)
        draw_l = tail_l + cut / d
        if draw_l < head_r:
            # 区間が短くて「ー」を挟む余地が無い。頭だけ出す(尾を重ねると
            # 字が潰れて読めなくなるため)。
            painter.drawPixmap(QPointF(head_l, head_y), head)
            return
        # 「ー」は敷き詰めない。素材の「ー」は上下左右に縁取りが付いた独立した
        # 字なので、並べると縁どうしが当たって隙間のある点線に見えてしまう。
        # かといって字ごと横に引き伸ばすと丸い両端まで伸びて棒が細って見える。
        # 真ん中の平らな1列だけを取って引き伸ばす(いわゆる9スライス)。太さと
        # 上下の縁はそのままに、どれだけ長くても1本に繋がる。
        mid_col = QRectF(max(0.0, mid.width() / 2.0 - 1.0), 0,
                         min(2.0, float(mid.width())), mid.height())
        painter.drawPixmap(QRectF(head_r, mid_y, draw_l - head_r, mid.height() / d),
                           mid, mid_col)
        painter.drawPixmap(QPointF(draw_l, tail_y), tail,
                           QRectF(cut, 0, tail.width() - cut, tail.height()))
        painter.drawPixmap(QPointF(head_l, head_y), head)

    def _roll_tail_dash(self, tail, mid):
        """尾の素材「ーっ‼」のうち、先頭の「ー」が何px あるかを返す。

        絵から測る。「ー」は縦に細い棒(この素材では10px)、「っ」はそれより
        ずっと背が高い(17px〜)ので、**列ごとの縦の太さが棒の1.4倍を超えた
        ところ**が「っ」の始まりとみなせる。素材の作りに寄せた決め打ちの
        数値を置かずに済む。

        素材ごとに1回だけ測って覚える(帯の高さが変わると絵も変わるので、
        大きさもキーに入れる)。「ー」が付いていない素材なら 0 を返し、
        これまでどおり丸ごと描かれる。"""
        key = (tail.cacheKey(), mid.cacheKey())
        got = self._roll_tail_cut.get(key)
        if got is not None:
            return got
        cut = 0
        try:
            import numpy as np
            ti = tail.toImage().convertToFormat(QImage.Format_RGBA8888)
            mi = mid.toImage().convertToFormat(QImage.Format_RGBA8888)

            def ink_heights(im):
                w, h = im.width(), im.height()
                a = np.frombuffer(im.constBits(), dtype=np.uint8,
                                  count=im.bytesPerLine() * h)
                a = a.reshape(h, -1, 4)[:, :w, 3]
                return (a > 16).sum(axis=0)

            bar = int(ink_heights(mi).max())
            th = ink_heights(ti)
            if bar > 0:
                over = np.nonzero(th > bar * 1.4)[0]
                if len(over):
                    cut = int(over[0])
        except Exception:  # noqa: BLE001
            cut = 0
        # 全部切ってしまう/切らなさすぎる測り違いへの保険。
        if not (0 < cut < tail.width() * 0.7):
            cut = 0
        self._roll_tail_cut[key] = cut
        return cut

    def _se_text_top(self, fy, size):
        """素材が無いときの打音文字の上端 y。大小で字の大きさが違っても
        ベースライン(字の下)がそろうように置く。基準は小さい字を帯の
        上下中央に置いたときのベースライン。"""
        fm_s = QFontMetricsF(self._font(self.SE_FONT_SIZE_SMALL, True))
        top_s = fy - fm_s.height() / 2.0
        if size == self.SE_FONT_SIZE_SMALL:
            return top_s
        fm = QFontMetricsF(self._font(size, True))
        return top_s + fm_s.ascent() - fm.ascent()

    def _se_static_text(self, label: str, size: int) -> QStaticText:
        family = self.font().family()
        if family != self._se_static_family:
            self._se_static_cache.clear()
            self._se_static_family = family
        key = (label, size)
        st = self._se_static_cache.get(key)
        if st is None:
            st = QStaticText(label)
            st.setTextFormat(Qt.PlainText)
            # Freeze the layout now, with the exact font it will be painted
            # with, so paintEvent never runs text shaping or font metrics.
            st.prepare(font=self._font(size, True))
            self._se_static_cache[key] = st
        return st

    def _on_tick(self):
        # Finalize a scroll tween once it runs out - snap the extrapolation
        # base exactly to the target and, if we're not actually playing, let
        # the timer go idle again (it's only kept running for the animation).
        settled = False
        if self._animating and (_clock() - self._anim_start_wall) >= self.SCROLL_ANIM_SEC:
            self._animating = False
            self._pos_sec = self._anim_target_sec
            self._pos_wall = _clock()
            settled = True
            if not self._playing:
                self._timer.stop()
        self._request_repaint()
        # Hit sounds only while genuinely playing - a stopped/paused scroll
        # tween moves the display but must stay silent.
        if self._hit_sound_engine is not None and self._playing:
            self._hit_sound_engine.check_and_play(self._current_audio_time())
        self._scan_balloon_pops()
        # リード再生: 再生位置が表示開始時刻に達したら譜面/SEを復帰させる。
        if self._reveal_time is not None and self._current_chart_time() >= self._reveal_time:
            self._clear_reveal()
        # **ここから下は見た目のためだけ。前のティックから1枚も塗れていなければ
        # 飛ばす。** タイマーは 1ms で回り、塗るより多く(実測 491 回/秒に対して
        # 塗りは 350 回/秒)呼ばれる。塗られない回に作譜ペインの追従や情報欄を
        # 動かしても、目に届く前に次の回で上書きされるだけ(利用者の承認
        # 2026-11-14)。打音・風船の破裂・リードの解除は上で毎回見ている。
        # レーンが塗られない画面(同時再生など)でも止まらないよう、
        # FOLLOW_FALLBACK_SEC 塗られなければ1回は通す。トゥイーンが終わった回
        # (settled)も必ず通す。ここで止まるとタイマーも止まり、作譜ペインが
        # 行き先の手前に取り残される。
        painted = self.frames_painted
        now_w = _clock()
        if (not settled and painted == self._tick_seen_frames
                and now_w - self._tick_follow_wall < self.FOLLOW_FALLBACK_SEC):
            return
        self._tick_seen_frames = painted
        self._tick_follow_wall = now_w
        self._push_realtime_info()
        # Drive any follower (作譜モードの波形) off this same smoothly-extrapolated
        # clock so it scrolls at the lane's 120fps and stays perfectly in sync
        # (no separate clock to drift). Cheap when the follower is hidden.
        if self._frame_cb is not None:
            self._frame_cb(self._current_audio_time())

    #: _on_tick が最後に見た塗った回数と、追従を最後に動かした時刻(_clock)。
    _tick_seen_frames = -1
    _tick_follow_wall = 0.0
    #: 塗られていなくても追従を動かす間合い(秒)。
    FOLLOW_FALLBACK_SEC = 0.05

    # A seek/jump can move `now` by seconds in one tick; anything bigger than
    # normal forward playback (~one tick) is a jump, not a burst of pops, so we
    # resync silently instead of firing every crossed pop at once.
    POP_JUMP_THRESHOLD_SEC = 0.5

    def _scan_balloon_pops(self):
        """再生中に譜面時間 now が風船/くす玉の終点を跨いだら破裂音を鳴らす。
        叩ききって割れた瞬間の演出音。停止/一時停止/シーク中は鳴らさない。"""
        if self._play_state is not None or self._pop_via_mixer:
            # 演奏モードの破裂は時刻ではなく打数で決まるので、ここでは鳴らさ
            # ない。叩ききった瞬間に _play_press が鳴らす。
            # ミキサーがあるときは打音の予定表("P")が鳴らすので、ここは黙る。
            self._last_pop_scan_t = None
            return
        if not self._playing or self._pop_sound is None or not self._pop_times:
            self._last_pop_scan_t = None
            return
        now = self._current_chart_time()
        prev = self._last_pop_scan_t
        self._last_pop_scan_t = now
        if prev is None or abs(now - prev) > self.POP_JUMP_THRESHOLD_SEC:
            return
        if now > prev:
            lo = bisect.bisect_right(self._pop_times, prev)
            hi = bisect.bisect_right(self._pop_times, now)
            # リード再生中は開始位置より前の風船を隠しているので、破裂音も出さない。
            if self._reveal_time is not None:
                lo = max(lo, bisect.bisect_left(self._pop_times, self._reveal_time))
            if hi > lo and self._pop_enabled:
                self._pop_sound.play()

    JUDGE_SPRITE_H = 46  # on-screen height the 良 judge sprite is scaled to

    def _load_skin_roll(self):
        """Drumroll art from skin/Notes.png: the yellow head (a round 連打
        note) and the body bar (flat left, rounded right cap), small & big.
        Returns {"small": pack, "big": pack} where pack = {head, mid, cap,
        body_h}, or None. The body is pre-split into a stretchable middle and a
        fixed rounded cap so any length keeps a clean tail."""
        path = os.path.join(str(settings_mod.skin_dir()), "Notes.png")
        if not os.path.exists(path):
            return None
        try:
            import numpy as np
            from PIL import Image
            sheet = Image.open(path).convert("RGBA")
            w, h = sheet.size
            row_h = h // 3
            y0 = row_h
            band = np.asarray(sheet)[y0:y0 + row_h, :, 3]
            col = band.max(axis=0) > 16
            spans, start = [], None
            for x in range(w):
                if col[x] and start is None:
                    start = x
                elif not col[x] and start is not None:
                    spans.append((start, x - 1)); start = None
            if start is not None:
                spans.append((start, w - 1))
            if len(spans) < 9:              # [5]head [6]body [7]big-head [8]big-body
                return None

            def cell(sp):
                c = sheet.crop((sp[0], y0, sp[1] + 1, y0 + row_h))
                ca = np.asarray(c)[:, :, 3]
                ys, xs = np.where(ca > 16)
                if len(xs) == 0:
                    return None
                return c.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))

            def redden(im):
                """黄色い画素だけを赤へ寄せた複製を返す。

                連打を叩き込むと帯が赤くなる本家の演出用。Notes.png に赤い
                連打の絵は入っていない(3段は頭の表情違いで、帯はどの段も
                同じ黄色)ので、こちらで作る。

                色を一律に掛ける(乗算)と顔の白目や黒い輪郭まで赤くなって
                汚れるので、「緑が青よりはっきり高い画素 = 黄〜橙」だけを
                対象に緑を青へ寄せる。白(R=G=B)も黒も差が無いので素通りし、
                黄色だけが赤くなる。"""
                a = np.asarray(im).astype(np.int16).copy()
                g, b = a[:, :, 1], a[:, :, 2]
                m = (g - b) > 40
                g[m] = b[m] + ((g[m] - b[m]) * ROLL_RED_KEEP_G).astype(np.int16)
                return Image.fromarray(a.astype(np.uint8), "RGBA")

            def pack(head, body, r):
                if head is None or body is None:
                    return None
                bw, bh = body.width, body.height
                cap_w = min(bh, bw)

                def parts(bd, hd):
                    mid = bd.crop((0, 0, max(1, bw - cap_w), bh))
                    cap = bd.crop((max(0, bw - cap_w), 0, bw, bh))
                    # Pre-scale the head to the exact on-screen size (a normal
                    # note diameter) so the paint loop just blits it - the
                    # per-frame scaledToHeight it used to do was a frame-drop
                    # source whenever a roll was on screen.
                    hs = _pil_to_qpixmap(hd).scaledToHeight(int(round(r * 2)),
                                                            Qt.SmoothTransformation)
                    return hs, _pil_to_qpixmap(mid), _pil_to_qpixmap(cap)

                h0, m0, c0 = parts(body, head)
                h1, m1, c1 = parts(redden(body), redden(head))
                return {"head": h0, "mid": m0, "cap": c0, "body_h": bh,
                        "head_red": h1, "mid_red": m1, "cap_red": c1}

            return {"small": pack(cell(spans[5]), cell(spans[6]), self.NOTE_R_SMALL),
                    "big": pack(cell(spans[7]), cell(spans[8]), self.NOTE_R_BIG)}
        except Exception:
            return None

    def _draw_roll_sprite(self, painter, x0, x1, cy, r, big, heat=0.0) -> bool:
        """本家風の黄色連打を skin 素材で描く: 伸縮する胴 + 丸い尾 + 頭。
        スキン無し/逆スクロール時は False を返し、呼び出し側が従来のバーへ。

        heat は「どれだけ叩き込んだか」で 0(黄色)〜1(赤)。同じ形の赤い
        複製を上から heat の濃さで重ねるだけなので、途中の値では黄と赤が
        混ざり、じわじわ赤くなっていく。0 のときは今までどおり1枚ぶんの
        描画で済む。"""
        pack = self._skin_roll.get("big" if big else "small") if self._skin_roll else None
        if pack is None or x1 < x0:
            return False
        d = float(r * 2)
        scale = d / pack["body_h"]
        mid, cap, head = pack["mid"], pack["cap"], pack["head"]
        cap_dst = cap.width() * scale
        # **尻尾も中心合わせ。** 頭は x0 を中心に描く(x0-r から)のに、尻尾は
        # 右端を x1 に合わせていたので、帯が終点側だけ半径ぶん短く見えていた
        # (利用者の報告 2026-10-25「黄色い連打の音符が短く描写される」)。
        # 素材が無いときの帯(_draw_roll_bar)は前から x1 を中心に丸を置いて
        # いて、2つの描き方が食い違っていた。こちらを合わせる。
        # **尻尾の絵の幅を下限にしない。** cap_dst は帯の高さと同じ(素材を
        # 正方形で切り出しているため)= 音符の直径なので、ここを下限にすると
        # どれだけ短い連打も直径1個ぶんの長さで止まっていた。192分でも
        # 2000分でも同じ長さに見えるのはこれが理由(利用者の報告 2026-11-04
        # 「めっちゃ短い連打を置いたら特定の短さに固定される」)。本家は
        # 尻尾を終点に置くだけで、短ければ頭と重なる。
        total = max(0.0, (x1 + r) - x0)
        mid_dst = max(0.0, total - cap_dst)
        # head は丸い顔で、x0-r〜x0+r の外接矩形をいっぱいには塗っていない
        # (素材を alpha でタイトクロップした結果、正方形より少し細い)。
        # 胴(mid)を今までどおり x0 から描くと、顔の右上/右下だけ胴の描画
        # 範囲に入らず、丸みの外側にレーンの地が三日月状に透けて見える
        # ("連打の冒頭が透ける"の原因)。胴を頭の左端(x0-r)まで潜り込ませて
        # 先に敷いておき、頭は今までどおり最後に上から重ねる - 頭の見た目
        # (大きさ・位置)は変えずに、頭の陰に隠れる部分だけ胴の生地で埋まる。
        #
        # ただし素直に x0-r から敷くと、今度は帯の上端・下端(顔がいちばん
        # 細くなる高さ)で胴が顔の左へはみ出す。そこで「x0 より右」と「顔の
        # 円の中」を足した形にクリップしてから敷く。こうすると顔の輪郭の
        # 内側だけが埋まり、外へは1pxも出ない。
        painter.save()
        region = QRegion(int(x0), int(cy - r) - 1,
                         int(total) + 2, int(d) + 2)
        # 円は頭の外周より ROLL_HEAD_CLIP_INSET px 内側にする。頭の絵は輪郭が
        # なめらか(半透明)なのに対し QRegion の円は1px単位のギザギザなので、
        # 外周ぴったりだと所々で円のほうが輪郭より外へ出て、そこだけ胴の黄色が
        # 輪郭の外に細く見える(「連打の先頭の左下が少しはみ出す」)。内側へ
        # 寄せても埋めたいのは頭の内側なので、見え方は変わらない。
        i = ROLL_HEAD_CLIP_INSET
        region = region.united(QRegion(int(x0 - r) + i, int(cy - r) + i,
                                       int(d) - 2 * i, int(d) - 2 * i,
                                       QRegion.Ellipse))
        painter.setClipRegion(region, Qt.IntersectClip)
        body_rect = QRectF(x0 - r, cy - r, mid_dst + r, d)
        # 尻尾は**右端が終点(x1+r)**に来るように置く。mid_dst を足していた
        # ころは total が cap_dst で底上げされている前提だったので、下限を
        # 外した今は右端が合わない。短い連打では頭の上へ潜り込むが、下の
        # クリップで頭の丸の中に収まるので輪郭からは出ない。
        cap_rect = QRectF(x0 + total - cap_dst, cy - r, cap_dst, d)
        painter.drawPixmap(body_rect, mid, QRectF(0, 0, mid.width(), mid.height()))
        painter.drawPixmap(cap_rect, cap, QRectF(0, 0, cap.width(), cap.height()))
        if heat > 0.0:
            rm, rc = pack.get("mid_red"), pack.get("cap_red")
            if rm is not None and rc is not None:
                painter.setOpacity(min(1.0, heat))
                painter.drawPixmap(body_rect, rm, QRectF(0, 0, rm.width(), rm.height()))
                painter.drawPixmap(cap_rect, rc, QRectF(0, 0, rc.width(), rc.height()))
                painter.setOpacity(1.0)
        painter.restore()
        painter.drawPixmap(QPointF(x0 - r, cy - r), head)  # pre-scaled, sub-pixel
        if heat > 0.0:
            rh = pack.get("head_red")
            if rh is not None:
                painter.setOpacity(min(1.0, heat))
                painter.drawPixmap(QPointF(x0 - r, cy - r), rh)
                painter.setOpacity(1.0)
        return True

    def _load_skin_balloon(self):
        """The balloon sprite (last cell of skin/Notes.png - the orange
        round-face balloon), tight-cropped, plus the height fraction its round
        face takes up (so the face can be sized to a note). Returns
        {pix, face_frac} or None. Used for both 風船 and くす玉."""
        path = os.path.join(str(settings_mod.skin_dir()), "Notes.png")
        if not os.path.exists(path):
            return None
        try:
            import numpy as np
            from PIL import Image
            sheet = Image.open(path).convert("RGBA")
            w, h = sheet.size
            row_h = h // 3
            y0 = row_h                       # middle animation frame
            band = np.asarray(sheet)[y0:y0 + row_h, :, 3]
            col = band.max(axis=0) > 16
            spans, start = [], None
            for x in range(w):
                if col[x] and start is None:
                    start = x
                elif not col[x] and start is not None:
                    spans.append((start, x - 1)); start = None
            if start is not None:
                spans.append((start, w - 1))
            if len(spans) < 10:
                return None
            sp = spans[9]
            cell = sheet.crop((sp[0], y0, sp[1] + 1, y0 + row_h))
            ca = np.asarray(cell)[:, :, 3]
            ys, xs = np.where(ca > 16)
            if len(xs) == 0:
                return None
            cell = cell.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
            ca2 = np.asarray(cell)[:, :, 3]
            col_h = (ca2 > 16).sum(axis=0)
            left = col_h[:max(1, int(cell.width * 0.4))]
            face_frac = float(left.max()) / cell.height if cell.height else 1.0
            face_frac = max(0.3, face_frac)
            pix = _pil_to_qpixmap(cell)
            # Pre-scale to the exact on-screen size a small note uses, so the
            # paint loop just blits it (per-frame scaledToHeight was a real
            # frame-drop source). face_r/off let the caller center the round
            # face on the judgment point without re-deriving them each frame.
            sprite_h = (2.0 * self.NOTE_R_SMALL) / face_frac
            scaled = pix.scaledToHeight(max(1, int(round(sprite_h))), Qt.SmoothTransformation)
            face_r = sprite_h * face_frac / 2.0
            return {"pix": pix, "face_frac": face_frac,
                    "scaled": scaled, "face_r": face_r}
        except Exception:
            return None

    #: 破裂音そのものの倍率。以前は 0.55 だったが、TNDE の Balloon.ogg から
    #: 作った balloon.wav は実測 peak 1.00 / 頭100msの RMS 0.25 で、ドン
    #: (peak 0.94 / RMS 0.41)より元から小さい。0.55 を掛けると RMS 0.14 で
    #: ドンの約 1/3(-9dB)になり聞こえなかった(利用者の報告 2026-12-02)。
    #: QSoundEffect は 1.0 を超えられないので 1.0(ドン比 -4dB、peak は同等)。
    POP_BASE_GAIN = 1.0

    #: 割れる音をミキサー(打音の予定表)が鳴らすか。True なら画面側の
    #: QSoundEffect は使わない(preview_dock が設定する)。
    _pop_via_mixer = False

    def set_pop_via_mixer(self, on: bool):
        self._pop_via_mixer = bool(on)

    def play_pop_now(self):
        """旧経路(QSoundEffect)で割れる音を今すぐ1回鳴らす。"""
        if self._pop_sound is not None and self._pop_enabled:
            self._pop_sound.play()

    def set_pop_enabled(self, on: bool):
        """風船の音を鳴らすかどうか(打音の ON/OFF = F1 と連動)。

        風船の音も「叩いて出る音」なので、打音を消したら一緒に消える
        (利用者の指定 2026-10-08)。"""
        self._pop_enabled = bool(on)

    def set_pop_volume(self, volume: float):
        """破裂音へ「マスター × 効果音」の音量を渡す。

        **以前はここが 0.9 固定で、音量設定を一切見ていなかった。** 打音は
        マスターと効果音の比率を通るので、マスターを絞るほど破裂音だけが
        大きく浮く(実測の設定ではマスター 0.26 に対し破裂音 0.9)。
        「風船を割る音がデカすぎる」の正体がこれ。
        """
        self._pop_volume = max(0.0, min(1.0, float(volume)))
        if self._pop_sound is not None:
            try:
                self._pop_sound.setVolume(self._pop_volume * self.POP_BASE_GAIN)
            except Exception:  # noqa: BLE001
                pass

    def _load_pop_sound(self):
        """風船/くす玉の破裂音を skin/balloon.wav から読み込む。無ければ None
        (音は鳴らさず演出だけ)。QSoundEffect は低遅延で短い WAV に向く。"""
        path = os.path.join(str(settings_mod.skin_dir()), "balloon.wav")
        if not os.path.exists(path):
            return None
        try:
            snd = QSoundEffect(self)
            snd.setSource(QUrl.fromLocalFile(path))
            snd.setVolume(getattr(self, "_pop_volume", 1.0) * self.POP_BASE_GAIN)
            return snd
        except Exception:
            return None

    def _load_skin_judge(self):
        """skin/Judge.png の1段目(良)。再生モードはこれしか使わない。"""
        return (self._load_skin_judge_bands() or {}).get("good")

    def _load_skin_judge_bands(self):
        """skin/Judge.png の 良 / 可 / 不可 を切り出して返す。

        素材は縦に帯が並んでいる(TNDE-R は 90x240 に4本)。上から
        良・可・不可 の順とみなす。**再生モードは全部の音符が自動で
        「良」になるので1段目しか要らない**が、演奏モードでは3段とも要る。
        帯が1本しか無い素材では、可・不可 もその1本で代用する。"""
        path = os.path.join(str(settings_mod.skin_dir()), "Judge.png")
        if not os.path.exists(path):
            return None
        try:
            import numpy as np
            from PIL import Image
            img = Image.open(path).convert("RGBA")
            a = np.asarray(img)[:, :, 3]
            row_opaque = a.max(axis=1) > 16
            bands, start = [], None
            for y in range(a.shape[0]):
                if row_opaque[y] and start is None:
                    start = y
                elif not row_opaque[y] and start is not None:
                    bands.append((start, y - 1))
                    start = None
            if start is not None:
                bands.append((start, a.shape[0] - 1))
            if not bands:
                return None
            out = {}
            for key, idx in (("good", 0), ("ok", 1), ("bad", 2)):
                y0, y1 = bands[idx] if idx < len(bands) else bands[0]
                pm = self._crop_judge_band(img, y0, y1)
                if pm is not None:
                    out[key] = pm
            return out or None
        except Exception:  # noqa: BLE001
            return None

    def _crop_judge_band(self, img, y0, y1):
        try:
            import numpy as np
            from PIL import Image
            band = img.crop((0, y0, img.width, y1 + 1))
            ba = np.asarray(band)[:, :, 3]
            cols = np.where(ba.max(axis=0) > 16)[0]
            if len(cols) == 0:
                return None
            band = band.crop((int(cols.min()), 0, int(cols.max()) + 1, band.height))
            scale = self.JUDGE_SPRITE_H / band.height
            band = band.resize((max(1, round(band.width * scale)), self.JUDGE_SPRITE_H),
                               Image.Resampling.LANCZOS)
            return _pil_to_qpixmap(band)
        except Exception:  # noqa: BLE001
            return None

    def _load_sprites(self):
        """Note art for the preview, in priority order per note:
        1. an OpenTaiko-style skin (skin/Notes.png next to the exe), the
           optional 本家 look the author hands out separately;
        2. a user-configured notes.png sheet (same one image-export uses);
        3. a procedurally drawn glossy sprite (see _make_note_sprite), which
           needs no asset and ships in the app.
        Each tier only fills notes the previous one didn't, so the preview
        always has a full set - and looks decent with nothing installed."""
        small, big = {}, {}
        # tier 1: OpenTaiko-style skin the user dropped in
        skin_small, skin_big = self._load_skin_sprites()
        small.update(skin_small)
        big.update(skin_big)
        # tier 2: legacy notes.png sheet (image-export format)
        pil_sprites = {}
        try:
            from PIL import Image
            from neotja.tja_image_export import load_sprites
            pil_sprites = load_sprites(settings_mod.notes_png_path())
        except Exception:
            pil_sprites = {}
        for c in ("1", "2"):
            if c not in small and c in pil_sprites:
                d = int(round(self.NOTE_R_SMALL * 2))
                small[c] = _pil_to_qpixmap(pil_sprites[c].resize((d, d), Image.Resampling.LANCZOS))
        for c in ("3", "4"):
            if c not in big and c in pil_sprites:
                d = int(round(self.NOTE_R_BIG * 2))
                big[c] = _pil_to_qpixmap(pil_sprites[c].resize((d, d), Image.Resampling.LANCZOS))
        # tier 3: procedural fallback
        for c in ("1", "2"):
            small.setdefault(c, self._make_note_sprite(NOTE_COLOR[c], self.NOTE_R_SMALL))
        for c in ("3", "4"):
            big.setdefault(c, self._make_note_sprite(NOTE_COLOR[c], self.NOTE_R_BIG))
        return small, big

    def _load_skin_sprites(self):
        """Slice don/ka (small & big) out of an OpenTaiko-style Notes.png skin,
        if the user dropped one into the `skin` folder. The sheet is 3 stacked
        animation frames; the opaque sprite columns are detected by alpha (so
        it adapts to different skin resolutions) and the middle frame is used
        as the still pose. Returns ({},{}) when there's no skin or on any error
        - the caller then falls back to the built-in art."""
        small, big = {}, {}
        path = settings_mod.skin_notes_path()
        if not path or not os.path.exists(str(path)):
            return small, big
        try:
            import numpy as np
            from PIL import Image

            sheet = Image.open(str(path)).convert("RGBA")
            w, h = sheet.size
            row_h = h // 3
            y0 = row_h                      # middle animation frame
            band = np.asarray(sheet)[y0:y0 + row_h, :, 3]
            col_opaque = band.max(axis=0) > 16

            # group consecutive opaque columns into sprite spans
            spans, start = [], None
            for x in range(w):
                if col_opaque[x] and start is None:
                    start = x
                elif not col_opaque[x] and start is not None:
                    spans.append((start, x - 1))
                    start = None
            if start is not None:
                spans.append((start, w - 1))

            # Standard layout: [0]=hit target ring, [1]=don, [2]=ka,
            # [3]=don-big, [4]=ka-big, then rolls/balloons we don't need here.
            if len(spans) < 5:
                return {}, {}
            picks = {"1": (spans[1], self.NOTE_R_SMALL, small),
                     "2": (spans[2], self.NOTE_R_SMALL, small),
                     "3": (spans[3], self.NOTE_R_BIG, big),
                     "4": (spans[4], self.NOTE_R_BIG, big)}
            for c, ((sx0, sx1), r, target) in picks.items():
                cell = sheet.crop((sx0, y0, sx1 + 1, y0 + row_h))
                # tighten to the sprite's own alpha box, then center on a square
                ca = np.asarray(cell)[:, :, 3]
                ys, xs = np.where(ca > 16)
                if len(xs) == 0:
                    continue
                cell = cell.crop((int(xs.min()), int(ys.min()),
                                  int(xs.max()) + 1, int(ys.max()) + 1))
                side = max(cell.width, cell.height)
                sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
                sq.paste(cell, ((side - cell.width) // 2, (side - cell.height) // 2))
                d = int(round(r * 2))     # 半径は小数(本家の実測値)なので丸める
                target[c] = _pil_to_qpixmap(sq.resize((d, d), Image.Resampling.LANCZOS))
        except Exception:
            return {}, {}
        return small, big

    @staticmethod
    def _blend(a: QColor, b: QColor, t: float) -> QColor:
        """Linear mix of two colors; t=0 -> a, t=1 -> b."""
        return QColor(
            round(a.red() * (1 - t) + b.red() * t),
            round(a.green() * (1 - t) + b.green() * t),
            round(a.blue() * (1 - t) + b.blue() * t),
        )

    def _make_note_sprite(self, color_key: str, r: int) -> QPixmap:
        """Render a glossy, 本家-style note once and cache it as a pixmap: a
        colored sphere shaded top-left-to-bottom-right (highlight -> body ->
        dark rim), wrapped in the game's cream ring and a thin dark outline,
        with a soft specular gloss. Rendered at 2x and smooth-scaled down so
        the edges stay crisp. Blitting this each frame is both prettier and
        cheaper than re-running a gradient fill per note."""
        ss = 2  # supersample factor
        d = r * 2 * ss
        img = QImage(d, d, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        cx = cy = d / 2.0
        big_r = r * ss

        # 素材(Notes.png)が無いときの自前の絵。**譜面画像生成と同じ、
        # べた塗り＋フチだけの素直な丸**にしてある(要望)。以前は放射
        # グラデーションと光沢を足して本家の立体感に寄せていたが、
        # 譜面画像(tja_image_export の `draw.ellipse(fill, outline, width=2)`)
        # と見た目が揃わず、拡大すると自前の絵だけ浮いていた。
        base = self._color(color_key)
        ring = QColor("#fbf3e0")       # 本家のクリーム色のフチ
        outline = QColor(54, 32, 30)

        # 細い暗いフチ → クリーム色のフチ → べた塗りの本体、の順で重ねる。
        # 暗いフチは譜面画像には無いが、こちらはレーンの地が明暗さまざまで、
        # 無いと薄い地の上で輪郭が消えるため残す。
        p.setBrush(outline)
        p.drawEllipse(QRectF(cx - big_r, cy - big_r, 2 * big_r, 2 * big_r))
        p.setBrush(ring)
        p.drawEllipse(QRectF(cx - big_r + ss, cy - big_r + ss,
                             2 * (big_r - ss), 2 * (big_r - ss)))
        inner_r = big_r - max(2.0 * ss, big_r * 0.16)
        p.setBrush(base)
        p.drawEllipse(QRectF(cx - inner_r, cy - inner_r, 2 * inner_r, 2 * inner_r))
        p.end()

        return QPixmap.fromImage(
            img.scaled(r * 2, r * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def set_preview_data(self, data: dict):
        """`data` is the dict returned by TJACourseAnalyzer.build_preview_timeline:
        notes/rolls/balloons/kusudamas/gogo_regions/bar_times/bpm_changes/
        measure_changes/scroll_changes/course_key/course_label/course_color/
        level/available_courses."""
        # 寸法を差し替えた(set_lane_geometry)ときに組み直せるよう控えておく。
        self._preview_data_cache = data
        notes = sorted(data.get("notes") or [], key=lambda n: n[0])
        self._note_times = [n[0] for n in notes]
        self._note_chars = [n[1] for n in notes]
        self._added_notes = frozenset(data.get("arrange_added") or ())
        self._note_bpms = [n[2] for n in notes]
        self._note_scrolls = [n[3] for n in notes]
        # 5th element is the precomputed 打音表記 syllable (see se_text.py).
        # Tolerated as absent so an older/hand-built dict still loads.
        self._note_se = [(n[4] if len(n) > 4 else None) for n in notes]
        # 連打・風船・くす玉の頭に出す打音表記 (時刻, 表記, 大か, BPM, SCROLL)。
        # 音符と同じ帯に描く。古い dict でも落ちないよう既定は空。
        self._span_se = list(data.get("span_se") or [])
        self._rolls = sorted(data.get("rolls") or [], key=lambda r: r[0])
        self._balloons = sorted(data.get("balloons") or [], key=lambda b: b[0])
        # Kusudama ('9'...'8') is a balloon-shaped span (same 5-tuple shape:
        # start, end, bpm, scroll, hits) but drawn in its own color and kept
        # in its own list rather than tagged onto _balloons, so callers that
        # want "just balloons" (info-bar balloon count, etc.) don't need to
        # filter it back out.
        self._kusudamas = sorted(data.get("kusudamas") or [], key=lambda k: k[0])
        # 風船・くす玉が割れる秒速(環境設定の連打秒速)。区間の終わりまで
        # 引き延ばすのではなく、この速さで叩いて必要打数に達した時点で割れる。
        # 名前は連打だが、使うのは風船・くす玉だけ(連打は区間の打数を持って
        # いる)。風船は秒速30が下限(tja_analyzer.balloon_hit_speed)。
        from neotja.tja_analyzer import balloon_speed_of
        self._roll_hit_speed = max(1.0, balloon_speed_of(data))
        from neotja.tja_analyzer import balloon_pop_spans, balloon_pops
        self._balloons = balloon_pop_spans(self._balloons, self._roll_hit_speed)
        self._kusudamas = balloon_pop_spans(self._kusudamas, self._roll_hit_speed)
        # 叩ききれる(= 割れる)かどうか。区間ごとに1つ。叩ききれないものは
        # 割れないので、破裂音も虹も割った顔も出さず、しぼんで飛んでいく。
        self._balloon_pops = [balloon_pops(b, self._roll_hit_speed)
                              for b in self._balloons]
        self._kusudama_pops = [balloon_pops(k, self._roll_hit_speed)
                               for k in self._kusudamas]
        # 区間の開始時刻だけ抜いた並び。roll_tick() が毎フレーム二分探索する
        # のに使う(bisect の key= は Python 3.10 からなので、ここで持つ)。
        self._span_starts = ([r[0] for r in self._rolls],
                             [b[0] for b in self._balloons],
                             [k[0] for k in self._kusudamas])
        # (start, end, hits) view combining all three span types, used only
        # for the live/held combo-count readout - independent of the rolls/
        # balloons/kusudamas lists above since those keep their full
        # per-type tuples for rendering.
        self._live_spans = sorted(
            [(r[0], r[1], r[-1]) for r in self._rolls]
            + [(b[0], b[1], b[-1]) for b in self._balloons]
            + [(k[0], k[1], k[-1]) for k in self._kusudamas],
            key=lambda s: s[0],
        )
        self._gogo_regions = sorted(data.get("gogo_regions") or [])
        self._gogo_starts = [g[0] for g in self._gogo_regions]
        self._lyrics = sorted(data.get("lyrics") or [],
                              key=lambda e: e[0])
        self._lyric_starts = [e[0] for e in self._lyrics]
        # 分岐している区間 [(始まり, 終わり, その区間の系統)]。これを元に、
        # 「いつどの系統を流しているか」の並び(_branch_states)を作る。
        # 分岐の外は普通譜面(命令が来るまでの既定)。
        self._branch_regions = sorted(data.get("branch_regions") or [])
        self._branch_starts = [b[0] for b in self._branch_regions]
        states = [(0.0, "N")]
        for reg in self._branch_regions:
            st, en = float(reg[0]), float(reg[1])
            lv = reg[2] if len(reg) > 2 else self._branch_level
            states.append((st, lv or "N"))
            states.append((en, "N"))
        # 同じ時刻の重なり(区間が続いているところ)は後ろを残す。
        merged = []
        for t, lv in states:
            if merged and abs(merged[-1][0] - t) < 1e-9:
                merged[-1] = (t, lv)
            elif not merged or merged[-1][1] != lv:
                merged.append((t, lv))
        self._branch_states = merged
        self._branch_state_times = [t for t, _lv in merged]
        bars = sorted(data.get("bar_times") or [])
        self._bar_times = [t for t, _, _, _ in bars]
        try:
            from neotja.recorder import chart_end_seconds
            self._chart_end = chart_end_seconds(data, 0.0, fallback=None)
        except Exception:  # noqa: BLE001
            self._chart_end = None
        self._bar_bpms = [bpm for _, bpm, _, _ in bars]
        self._bar_scrolls = [sc for _, _, sc, _ in bars]
        self._bar_visible = [vis for _, _, _, vis in bars]
        # **時刻だけで並べる。** タプルごと並べると、同じ時刻のときに値の
        # 大小で順が入れ替わる。解析は「既定値 → 譜面の指定」の順で返して
        # いて、引くときは「その時刻以下の最後」を取るので、入れ替わると
        # 既定値のほうを拾ってしまう(利用者の報告 2026-10-25「連打の終点が
        # 後ろのハイスピに引っ張られる」。実測: 0秒の #SCROLL 0.5 が
        # [(0.0,1.0),(0.0,0.5)] → [(0.0,0.5),(0.0,1.0)] になり、尻尾だけ
        # ちょうど2倍の速さで動いていた)。sorted は安定なので、時刻だけを
        # 鍵にすれば譜面の順がそのまま残る。
        self._bpm_changes = sorted(data.get("bpm_changes") or [(0.0, DEFAULT_BPM)],
                                   key=lambda c: c[0])
        self._measure_changes = sorted(data.get("measure_changes") or [(0.0, 4, 4)],
                                       key=lambda c: c[0])
        self._scroll_changes = sorted(data.get("scroll_changes") or [(0.0, 1.0)],
                                      key=lambda c: c[0])
        self._bpm_times = [c[0] for c in self._bpm_changes]
        self._measure_times = [c[0] for c in self._measure_changes]
        self._scroll_times = [c[0] for c in self._scroll_changes]
        self._rebuild_span_draw_data()
        self._rebuild_min_vis_speed()
        # 風船の破裂音の走査位置は前の譜面のもの。持ち越すと、差し替え直後に
        # 「前回見た時刻〜今」の区間を跨いだ扱いになって、割ってもいない風船の
        # 破裂音が1回鳴ることがある。次のフレームで無音のまま取り直す。
        self._last_pop_scan_t = None
        prev_course = self._course_key
        prev_branch = self._branch_level
        self._course_key = data.get("course_key")
        self._course_label = data.get("course_label") or ""
        self._course_color = data.get("course_color") or COLORS["fg_bright"]
        self._course_level = data.get("level")
        self._available_courses = data.get("available_courses") or []
        self._has_branches = bool(data.get("has_branches"))
        self._branch_level = data.get("branch_level") or "M"
        # コース/分岐が切り替わったら、リード再生(f/j)の「ここまで隠す」は
        # 前の譜面の時刻なので畳む。畳まないと別の譜面の音符が消えたままになり、
        # 打音も抑制されたままになる。編集による差し替えでは畳まない
        # (打っている最中のリードを毎回取り消してしまうため)。
        if (prev_course, prev_branch) != (self._course_key, self._branch_level):
            self._clear_reveal()
        # New nav targets after the timeline changed. This deliberately keeps
        # the current audio position (_pos_sec) untouched and only re-derives
        # which measure is "current" from it, so an edit/refresh never yanks
        # playback to the end or the cursor (机能3).
        self._rebuild_nav_points()
        # Force the next _push_realtime_info to fire even if the current
        # values happen to match the previous chart's - the info bar must
        # refresh after a chart/course/branch change.
        self._last_info = None
        self._resolve_selected_notes()
        self._request_repaint()
        self._push_realtime_info()

    # ---- 作譜で選んだ音符(緑の枠とコンボ番号) ----------------------------
    #: 選んだ音符の譜面時刻。編集で並びが変わっても、ここから引き直す。
    _sel_note_times = ()
    #: 選んだ音符の番号(_note_times の添字)。描くときは「入っているか」だけ見る。
    _sel_note_idx = frozenset()
    #: 番号を出す音符 {添字: コンボ番号}。選んだ音符ぜんぶ。
    _sel_note_label = {}

    def set_selected_notes(self, chart_times):
        """作譜で選んだ音符(譜面時刻の列)。空で消える。選択が変わったときに
        1回だけ呼ばれる。毎コマの計算は増やさない。"""
        times = tuple(sorted(float(t) for t in (chart_times or ())))
        if times == self._sel_note_times:
            return
        self._sel_note_times = times
        self._resolve_selected_notes()
        self._request_repaint()

    def _resolve_selected_notes(self):
        ts = self._note_times
        idx = []
        for t in self._sel_note_times:
            i = bisect.bisect_left(ts, t - 1e-6)
            if i < len(ts) and abs(ts[i] - t) < 1e-6:
                idx.append(i)
        self._sel_note_idx = frozenset(idx)
        self._sel_text = {}
        self._sel_box_pix = {}
        # ゲーム画面のコンボ(combo_at)と同じ数え方。
        self._sel_note_label = {i: bisect.bisect_right(ts, ts[i]) for i in idx}

    def selected_note_marks(self):
        """テスト用: (選んだ音符の添字, {添字: コンボ番号})。"""
        return self._sel_note_idx, dict(self._sel_note_label)

    _sel_font = None
    #: 数字の絵 {番号: QPixmap}。選択が変わったら作り直す。
    _sel_text = {}
    #: 枠の絵 {半径: QPixmap}。
    _sel_box_pix = {}
    #: まとめた枠の線。
    _sel_run_pen = None

    #: 枠と数字の絵を作る倍率。描く先の実際の拡大率に合わせる — 合わないと
    #: 毎コマ拡大縮小して貼ることになり、密な譜面で1コマ 2ms 以上重くなった。
    _SEL_PIX_DPR = 1.0

    def _sel_box_pixmap(self, r):
        """半径 r の音符を囲む緑の枠(絵)。半径ごとに1枚だけ作る。"""
        pix = self._sel_box_pix.get(r)
        if pix is None:
            d = self._SEL_PIX_DPR
            side = 2 * r + 12
            pix = QPixmap(int(side * d), int(side * d))
            pix.setDevicePixelRatio(d)
            pix.fill(Qt.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(90, 220, 130, 235), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(2, 2, side - 4, side - 4))
            p.end()
            self._sel_box_pix[r] = pix
        return pix

    def _sel_num_pixmap(self, n):
        """コンボ番号の絵(影つき)。番号ごとに1回だけ作り、選択が変わるまで使う。"""
        pix = self._sel_text.get(n)
        if pix is None:
            if self._sel_font is None:
                f = QFont(self.font())
                f.setPixelSize(int(self.NOTE_R_SMALL * 0.7))
                f.setBold(False)
                self._sel_font = f
            fm = QFontMetricsF(self._sel_font)
            text = str(n)
            w, h = fm.horizontalAdvance(text) + 4, fm.height() + 2
            d = self._SEL_PIX_DPR
            pix = QPixmap(int(w * d), int(h * d))
            pix.setDevicePixelRatio(d)
            pix.fill(Qt.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.TextAntialiasing)
            p.setFont(self._sel_font)
            # PeepoDrumKit と同じく白っぽい細い字。レーンの絵の上でも読める
            # よう、薄い影だけ付ける。
            base = fm.ascent()
            p.setPen(QColor(0, 0, 0, 170))
            p.drawText(QPointF(2, base + 1), text)
            p.setPen(QColor(235, 235, 235))
            p.drawText(QPointF(1, base), text)
            p.end()
            self._sel_text[n] = pix
        return pix

    def _draw_selected_notes(self, painter, boxes, mid_y):
        """選んだ音符を緑の枠で囲み、真上にコンボ番号を出す。

        続けて選ばれていて枠がくっつく音符は1つの枠にまとめる(combo_labels)。
        数字は全部出す。重なってもよい(利用者の指定 2026-12-10)。
        1つだけの枠と数字は前もって絵にしておき、毎コマは貼るだけ(drawRect や
        文字の描画を毎コマ繰り返すと、密な譜面で全部選んだときに1コマ 2ms
        近く増えた)。"""
        from neotja.combo_labels import merge_runs
        dev = painter.device()
        scale = abs(painter.worldTransform().m11()) * (
            dev.devicePixelRatioF() if dev is not None else 1.0)
        scale = max(0.25, round(scale * 4) / 4)
        if scale != self._SEL_PIX_DPR:
            self._SEL_PIX_DPR = scale
            self._sel_text = {}
            self._sel_box_pix = {}
        labels = self._sel_note_label
        pad = 6
        notes = sorted((x, r, labels.get(i, 0)) for x, r, i in boxes)
        rad = {n: r for _x, r, n in notes}
        xs = {n: x for x, _r, n in notes}
        runs = merge_runs([(x - r - pad, x + r + pad, n) for x, r, n in notes])
        top_of = {}
        for a0, a1, n0, n1 in runs:
            rr = max(rad[n] for n in range(n0, n1 + 1) if n in rad)
            if n0 == n1:
                painter.drawPixmap(QPointF(xs[n0] - rad[n0] - pad, mid_y - rad[n0] - pad),
                                   self._sel_box_pixmap(rad[n0]))
            else:
                if self._sel_run_pen is None:
                    self._sel_run_pen = QPen(QColor(90, 220, 130, 235), 2)
                painter.setPen(self._sel_run_pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(QRectF(a0 + 2, mid_y - rr - pad + 2,
                                        a1 - a0 - 4, 2 * (rr + pad) - 4))
            for n in range(n0, n1 + 1):
                top_of[n] = mid_y - rr - pad
        for _x, _r, n in notes:
            num = self._sel_num_pixmap(n)
            d = num.devicePixelRatio()
            nw, nh = num.width() / d, num.height() / d
            painter.drawPixmap(QPointF(xs[n] - nw / 2, top_of[n] - nh + 2), num)

    def mousePressEvent(self, event):
        if self._controls_locked:
            # 操作を締めているあいだはフォーカスも取らない(キーは置いた側が
            # 受ける — set_controls_locked)。
            event.accept()
            return
        self.setFocus(Qt.MouseFocusReason)
        super().mousePressEvent(event)

    # ------------------------------------------------------------------
    # 操作の締め切り(Player の通常プレイ)
    # ------------------------------------------------------------------
    #: 締めているか。**既定は締めない** — Editor は何も変わらない。
    _controls_locked = False
    #: 締めているあいだに届いたキーを渡す先(置いた側の Esc メニューなど)。
    _locked_key_cb = None

    def set_controls_locked(self, locked: bool, key_cb=None):
        """再生・停止・シーク・速度・チェックポイント・等速などの操作を
        すべて受け付けなくする(Player の通常プレイ: 止める・巻き戻す・
        飛ばすをさせない)。

        締めているあいだのキーは何もせず key_cb(event) へ渡す(None なら
        event.ignore() で親へ流す)。ホイールは捨てる。外からの呼び出し
        (play/pause/seek の各メソッド)は止めない — 置いた側が自分の判断で
        止める・流すのに使うため。

        締めていないときに key_cb を渡すと、Esc だけがそちらへ行く(Player の
        詳細モード: 操作はできるが、Esc はメニュー)。Editor は渡さない。"""
        self._controls_locked = bool(locked)
        self._locked_key_cb = key_cb
        if locked:
            self._p_held = False
            self._p_moved = False

    def controls_locked(self) -> bool:
        return bool(self._controls_locked)

    def locked_key(self, event):
        """締めているときに届いたキーを置いた側へ回す。回したら True。"""
        if not self._controls_locked:
            return False
        cb = self._locked_key_cb
        if cb is not None and event.type() == QEvent.KeyPress:
            try:
                cb(event)
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
            event.accept()
        else:
            event.ignore()
        return True

    def cycle_course(self):
        # Each call steps down one rank (Ura -> Oni -> Hard -> Normal ->
        # Easy), wrapping back to the top after the last one - called from
        # the info bar's course button.
        if not self._available_courses:
            return
        keys = [c["key"] for c in self._available_courses]
        try:
            idx = keys.index(self._course_key)
        except ValueError:
            idx = -1
        self._course_select_cb(keys[(idx + 1) % len(keys)])

    def cycle_branch(self):
        # Steps 普通(N) -> 玄人(E) -> 達人(M), wrapping - called from the
        # info bar's branch button. This preview is a static, non-judged
        # visualization (every note is assumed hit), so it can't meaningfully
        # simulate the real game's accuracy-based branch switching; instead
        # the user picks one branch level to view for the whole course.
        if not self._has_branches or not self._branch_select_cb:
            return
        order = ["N", "E", "M"]
        idx = order.index(self._branch_level) if self._branch_level in order else 2
        self._branch_select_cb(order[(idx + 1) % len(order)])

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._request_repaint()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._request_repaint()

    def event(self, e):
        # Tab は通常 keyPressEvent に届く前に QWidget::event 内のフォーカス移動
        # に消費されてしまうので、event() レベルで横取りする。操作刷新で Tab は
        # 「等速モード(HS1固定表示)」のトグルに割り当てた(下部パネルのモード
        # 切替は画面上のモードボタンで行う)。
        if e.type() == QEvent.KeyPress and e.key() == Qt.Key_Tab:
            if self.locked_key(e):
                return True
            self.toggle_constant_speed()
            e.accept()
            return True
        return super().event(e)

    # --- 操作キー割り当て(一新) --------------------------------------
    # 再生:            f / j (小節頭0.5s前からフェードイン) / Space(その場から即)
    # 一時停止:        Enter / Space
    # 前の小節:        d / s / PageDown / →   (カの音)
    # 次の小節:        k / l / PageUp / ←     (カの音)
    # 曲頭/最終小節:   Home / End
    # 再生速度 -/+:    z / ↓  と  c / ↑
    # チェックポイント: p(タップでトグル / 押しながら小節移動で最寄りへジャンプ)
    # ※アンカー(Q)は廃止。チェックポイントで代替。
    # ←/→ は画面の向きどおり(← が戻る、→ が進む)。d/s・k/l は太鼓の
    # 左打面/右打面の並びに合わせてあるので、そちらは入れ替えない。
    _KEY_PREV = frozenset((Qt.Key_D, Qt.Key_S, Qt.Key_PageDown, Qt.Key_Left))
    _KEY_NEXT = frozenset((Qt.Key_K, Qt.Key_L, Qt.Key_PageUp, Qt.Key_Right))

    #: 演奏モードの打面。D=左縁 / F=左面 / J=右面 / K=右縁。
    #: 値は (種類, 側)。側は 0=左 / 1=右 で、太鼓のどちらの半分を光らせるか。
    _KEY_PADS = {Qt.Key_D: (KIND_KA, 0), Qt.Key_F: (KIND_DON, 0),
                 Qt.Key_J: (KIND_DON, 1), Qt.Key_K: (KIND_KA, 1)}
    #: 同時押しとみなす猶予。最初の打から1フレーム(60fps)以内の打をまとめる。
    PRESS_CHORD_SEC = 1.0 / 60.0

    def keyPressEvent(self, event):
        if self.locked_key(event):
            return
        if (event.key() == Qt.Key_Escape and self._locked_key_cb is not None):
            self._locked_key_cb(event)
            event.accept()
            return
        key = event.key()
        # --- 演奏モード ---------------------------------------------
        # ここを先に見る。**演奏中は打面がすべてを持っていく。** 再生・
        # シーク・速度変更は通さない(叩いた記録と巻き戻しは両立しない)。
        # 止めているあいだは、演奏モードでもふだんのキー(F/J で流す・D/K で
        # 小節移動・Space)。流し始めた F は打に数えない。
        if self._play_state is not None and self._state == "playing":
            if event.isAutoRepeat():
                return          # キーを押しっぱなしの連射は打とみなさない
            pad = self._KEY_PADS.get(key)
            if pad is not None:
                if self.pads_enabled:
                    self._queue_press(*pad)
                return
            if key == Qt.Key_Space:
                self.pause()    # 中断だけは残す(Enter は叩く手の近くで誤爆するので外した)
                return
            # z / c は打面(DFJK)ではないので、演奏中も再生速度を変える
            # (利用者の指定 2026-12-02)。
            if key in (Qt.Key_Z, Qt.Key_C) and key not in self._KEY_PADS:
                self._step_speed(-1 if key == Qt.Key_Z else 1, toast=True)
            return
        # 再生/一時停止(f/j): 再生中なら一時停止、そうでなければ小節頭の少し前
        # からリード再生(リード中は開始位置より前の譜面/SEを隠す)。ドンの音。
        # フィードバックは動作(シーク)の後に鳴らす: ミキサーはシーク時に再生中の
        # ボイスを消すため、先に鳴らすと直後のシークで消えてしまう。
        if key in (Qt.Key_F, Qt.Key_J):
            if self._state == "playing":
                self.pause()
            else:
                self.play_from_current_measure(fade=True)
            self._feedback("don")
            return
        # 再生/一時停止(Space): その場から即開始 or 一時停止。ドンの音。
        if key == Qt.Key_Space:
            self.toggle_play()
            self._feedback("don")
            return
        # 一時停止(Enter)
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.pause()
            return
        # チェックポイント(p): 押した瞬間は保持フラグだけ立て、離したとき
        # (移動していなければ)トグルする。押しながら小節移動はジャンプ。
        if key == Qt.Key_P:
            if not event.isAutoRepeat():
                self._p_held = True
                self._p_moved = False
            return
        # 小節移動(カの音)。p 押しながらなら最寄りチェックポイントへジャンプ。
        if key in self._KEY_PREV:
            self._measure_key(-1)
            return
        if key in self._KEY_NEXT:
            self._measure_key(1)
            return
        if key == Qt.Key_Home:
            self.seek_to_first_measure()
            return
        if key == Qt.Key_End:
            self.seek_to_last_measure()
            return
        # 再生速度(z/↓ で 1 段階遅く、c/↑ で 1 段階速く)。段階は
        # SPEED_STEPS の 4 つだけで、両端では止まる。13.0.4 でいったん外した
        # が、利用者の指定 2026-10-17「再生速度をキーで変更するやつ復活させて
        # ほしい」で戻した。**外した理由はホイールのほう**(つまみの上を通り
        # かかっただけで速度が変わる)で、そちらは _ClickOnlySlider のままに
        # してあるので、キーを戻しても誤爆は起きない。
        # いま何倍かは画面に出す(押しても端で変わらないときも、その値を
        # 出すことで「もう端まで来ている」と分かる)。
        if key in (Qt.Key_Z, Qt.Key_Down):
            self._step_speed(-1, toast=True)
            return
        if key in (Qt.Key_C, Qt.Key_Up):
            self._step_speed(+1, toast=True)
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # 演奏モード
    # ------------------------------------------------------------------
    def set_play_state(self, state):
        """演奏モードの記録を差し込む。None で再生モードに戻る。

        画面の読み出し(コンボ・スコア・判定・太鼓の光)は、これが入って
        いるときだけそちらを見る。**入っていなければ今までどおり時刻から
        導く** ので、Editor の譜面プレビューと録画は何も変わらない。"""
        old = self._play_state
        if old is not None and old is not state and hasattr(old, "dump_timing"):
            old.dump_timing()
        self._play_state = state
        self._pending_presses = []
        if self._chord_timer is not None:
            self._chord_timer.stop()
        self._request_repaint()

    def play_state(self):
        return self._play_state

    #: 打面を受けるか(Editor の作譜モードでは False: オート OFF でも叩けない)。
    pads_enabled = True

    #: 叩いた時刻から引く秒(Player の「インプットラグ」)。
    input_lag_sec = 0.0

    def _queue_press(self, kind, side):
        """打面が押された。すぐには判定せず、1フレームだけ同時押しを待つ。

        時刻は**押した瞬間の譜面時刻**を覚えておくので、待つぶん判定が
        ずれることはない(遅れるのは打音と光だけ)。"""
        if self._play_state is None:
            return
        # インプットラグ(Player の難易度設定)ぶん早い時刻に叩いたことにする。
        self._pending_presses.append((self._current_chart_time() - self.input_lag_sec,
                                      kind, side))
        if len(self._pending_presses) == 1:
            if self._chord_timer is None:
                self._chord_timer = QTimer(self)
                self._chord_timer.setSingleShot(True)
                self._chord_timer.setTimerType(Qt.PreciseTimer)
                self._chord_timer.timeout.connect(self._flush_presses)
            self._chord_timer.start(max(1, int(round(self.PRESS_CHORD_SEC * 1000))))

    def _flush_presses(self):
        """猶予のあいだに押された打を、押した順に**1打ずつ**判定する。

        同時押しも捨てない(利用者の指定 2026-12-04)。ドンとカッが近い所で
        両方を同時に叩けば、それぞれの音符が取れる。以前は1打にまとめて
        残りを捨てていた。"""
        pend, self._pending_presses = self._pending_presses, []
        for at, kind, side in sorted(pend, key=lambda p: p[0]):
            self._play_press(kind, side, at=at)

    def _play_press(self, kind, side=0, at=None):
        """1打を判定して、音を鳴らして、描き直す。at は押した譜面時刻。"""
        st = self._play_state
        if st is None:
            return
        now = self._current_chart_time() if at is None else at
        st.advance(now)
        before = st.span_at(now)
        popped_before = before is not None and before.pop_t is not None
        st.press(now, kind, side)
        # 風船・くす玉を叩ききった打かどうか。叩ききった打だけ、その場で
        # 破裂音を鳴らす。区間の終点で鳴らす再生モードの仕掛け
        # (_scan_balloon_pops)は演奏モードでは止めてあるので、ここが唯一の
        # 鳴らし手。
        popped = (before is not None and not popped_before
                  and before.pop_t is not None)
        # 空打ちでも鳴らす(本家と同じ)。割れた打はドンと風船の音を同時に
        # 鳴らす(利用者の指定 2026-12-04。以前はドンを外していた)。
        self._feedback("don" if kind == KIND_DON else "ka")
        if popped:
            self._feedback("pop")
        self._request_repaint()

    def keyReleaseEvent(self, event):
        if self._controls_locked:
            event.ignore()
            return
        if event.key() == Qt.Key_P and not event.isAutoRepeat():
            if self._p_held and not self._p_moved:
                self.toggle_checkpoint()
            self._p_held = False
            return
        super().keyReleaseEvent(event)

    def _feedback(self, kind: str):
        if self._hit_feedback_cb is not None:
            self._hit_feedback_cb(kind)

    def _measure_key(self, direction: int):
        """小節移動キー共通処理。p 押しながらなら最寄りのチェックポイントへ
        ジャンプ、そうでなければ隣の小節へ。カの音は動作(シーク)の後に鳴らす:
        ミキサーはシーク時に再生中ボイスを消すので、先に鳴らすと消される。"""
        if self._p_held:
            self._p_moved = True
            self.jump_to_checkpoint(direction)
        else:
            self.seek_relative_measure(direction)
        self._feedback("ka")

    #: 再生速度の下限/上限。SPEED_STEPS の両端と必ず一致させること
    #: (外から範囲だけを見たい箇所のための別名)。
    SPEED_MIN, SPEED_MAX = SPEED_STEPS[0], SPEED_STEPS[-1]

    def _apply_speed(self, rate: float) -> float:
        """目標倍率を SPEED_STEPS の段階へ丸めて当て、当たった値を返す。

        スライダーを繋いであればそちら経由(→ スライダーの値が変わる →
        valueChanged で音声・レーン・打音へ一度に配られる)。繋いでいない
        単体のときは自分の倍率だけを書き換える。"""
        rate = snap_speed(rate)
        if self._set_speed_cb:
            self._set_speed_cb(rate)
        else:
            self.set_playback_rate(rate)
        return rate

    def _step_speed(self, direction: int, toast: bool = False):
        """再生速度を 1 段階ぶん動かす。段階が 4 つしかないので、昔のように
        0.05 ずつ足すのではなく段階の番号で動かす。両端では動かず、そこで
        止まる(端でもトーストは出す — 押しても変わらない理由が分かるように)。"""
        idx = snap_speed_index(self._playback_rate) + direction
        idx = max(0, min(len(SPEED_STEPS) - 1, idx))
        rate = self._apply_speed(SPEED_STEPS[idx])
        if toast:
            self.show_toast(f"再生速度 : ×{rate:.2f}")

    def step_speed_key(self, direction: int):
        """よそ(作譜ペイン)で押された z / c を、レーンで押したのと同じに扱う。

        z / c は打面(DFJK)ではないので、演奏モードでも変える
        (利用者の指定 2026-12-02)。いま何倍かはレーンに出す。"""
        if self._controls_locked:
            return
        self._step_speed(direction, toast=True)

    def set_playback_rate(self, rate: float):
        """再生速度倍率(SPEED_STEPS のいずれか)を設定。再生中の時間外挿に使う。
        段階外の値が来ても丸めて受け入れる。"""
        self._playback_rate = snap_speed(rate)

    def set_loading(self, loading: bool):
        """音源の読み込み中(=再生できない)かどうか。レーンに幕を出す。"""
        loading = bool(loading)
        if loading == self._loading:
            return
        self._loading = loading
        self._request_repaint()

    def show_toast(self, text: str, seconds: float = 3.0):
        """レーン左上に text を seconds 秒だけ表示する。"""
        self._toast_text = text
        self._toast_timer.start(int(seconds * 1000))
        self._request_repaint()

    def _clear_toast(self):
        self._toast_text = ""
        self._request_repaint()

    def wheelEvent(self, event):
        # Python の例外をここから外へ出さない。イベントハンドラから例外が
        # 抜けると Qt(C++)側へ伝播できず、環境によってはプロセスごと落ちる。
        # ホイールは短時間に何十回も飛んでくるので、1回の失敗で終了させない。
        try:
            self.wheel_seek(event)
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
        event.accept()

    # ------------------------------------------------------------------
    # ホイール = 時間で移動(利用者の決定 2026-11-14)
    #
    # 以前は1目盛 = 1小節だった。#MEASURE で小節を細かく刻んだ所では
    # 1目盛でほとんど進まず、ホイールが効かないように見えていた。
    # 1目盛 = **いまの位置の BPM での 4/4 の1小節ぶんの秒数**(240/BPM)。
    # 拍子(#MEASURE)は見ない。キーの小節送り(← → PgUp/PgDn)は今までどおり。
    # ------------------------------------------------------------------
    #: Shift + ホイールの倍率(作譜ペインと同じ 4)。
    WHEEL_JUMP = 4
    #: 再生中のシークの最短間隔(秒)。回し続けるとシークが立て続けに入って
    #: 音が途切れ途切れになるので、その間に来たぶんはまとめて1回にする。
    WHEEL_SEEK_INTERVAL = 0.05
    #: BPM が取れないとき(解析前など)に使う値。
    WHEEL_FALLBACK_BPM = 120.0

    _wheel_pending = None       # 再生中に待たせている行き先(音源の秒)
    _wheel_last_seek = 0.0      # 再生中に最後にシークした時刻(_clock)
    _wheel_timer = None

    @staticmethod
    def wheel_notches(event) -> float:
        """そのホイール操作が何目盛ぶんか(1目盛 = 120)。

        高分解能のホイールやタッチパッドは細かい値で送ってくるので、端数の
        まま使う(作譜ペインの _wheel_notches と同じ考え方)。Windows では
        Alt を押すと横のホイールとして届くので、縦が 0 なら横を見る。"""
        d = event.angleDelta()
        v = float(d.y() or d.x())
        if v == 0.0:
            return 0.0
        n = v / 120.0
        # 取りこぼし防止: どんなに小さくても 1/8 目盛ぶんは動かす。
        if abs(n) < 0.125:
            n = 0.125 if n > 0 else -0.125
        return n

    def wheel_step_seconds(self, audio_t=None) -> float:
        """ホイール1目盛ぶんの秒数。その位置の BPM での 4/4 の1小節。"""
        if audio_t is None:
            audio_t = self.scroll_target_time()
        try:
            bpm = float(self.bpm_at(float(audio_t) + self._offset))
        except Exception:  # noqa: BLE001
            bpm = 0.0
        if not (bpm > 0.0) or math.isinf(bpm):
            bpm = self.WHEEL_FALLBACK_BPM
        return 240.0 / bpm

    def wheel_seek(self, event):
        """ホイールの1回ぶんを、時間での移動にして渡す。上に回すと先へ。

        操作を締めているあいだ(set_controls_locked)は何もしない。ホイールは
        レーン・ゲーム画面・再生ウィンドウのどこで回してもここへ来るので、
        ここ1か所で止まる。"""
        if self._controls_locked:
            return
        n = self.wheel_notches(event)
        if n == 0.0:
            return
        if event.modifiers() & Qt.ShiftModifier:
            n *= self.WHEEL_JUMP
        base = self._wheel_base_time()
        self.seek_relative_seconds(n * self.wheel_step_seconds(base))

    def _wheel_base_time(self) -> float:
        """続けて回したときの基準。待たせている行き先があればそこから。"""
        if self._wheel_pending is not None:
            return float(self._wheel_pending)
        return self.scroll_target_time()

    def seek_relative_seconds(self, delta: float):
        """いまの行き先から delta 秒ずらす。

        止まっているあいだは小節移動と同じく滑らせる(scroll_to_seconds)。
        再生中はシークして鳴らし続けるが、シークは最短
        WHEEL_SEEK_INTERVAL 秒おきにまとめる(音が途切れないように)。"""
        if not self._seek_seconds_cb:
            return
        base = self._wheel_base_time()
        target = max(0.0, base + float(delta))
        # 先は最後の小節まで(小節移動と同じ行き止まり)。すでにその先に
        # 居るときは、そこより先へ押し出さない。
        if self._nav_points:
            target = min(target, max(float(self._nav_points[-1]), base))
        if self._state != "playing":
            self._wheel_pending = None
            self.scroll_to_seconds(target)
            return
        self._wheel_pending = target
        wait = self.WHEEL_SEEK_INTERVAL - (_clock() - self._wheel_last_seek)
        if wait <= 0.0:
            self._flush_wheel_seek()
            return
        t = self._wheel_timer
        if t is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.timeout.connect(self._flush_wheel_seek)
            self._wheel_timer = t
        if not t.isActive():
            t.start(max(1, int(wait * 1000)))

    def _flush_wheel_seek(self):
        """待たせていたホイールの行き先へ、1回だけシークする。"""
        target = self._wheel_pending
        self._wheel_pending = None
        if target is None:
            return
        self._wheel_last_seek = _clock()
        self.scroll_to_seconds(target)

    # ------------------------------------------------------------------
    # Navigation-point helpers (机能1)
    # ------------------------------------------------------------------
    def _rebuild_nav_points(self):
        """Rebuilds `_nav_points` from the current bar list + OFFSET and
        re-derives `_current_idx`/`_anchor_idx` against the live position so
        the preview stays put across edits/OFFSET changes.

        OFFSET convention: audio_time = chart_time - OFFSET. Bars before the
        audio start (negative after subtracting OFFSET) clamp to 0, then the
        list is sorted and near-duplicates are collapsed so stepping never
        lands on two points at effectively the same time.

        先頭の点(いわゆる0小節目)は音源の 0 秒。1小節目より前に音源が
        あるなら、そこがそのまま助走になる(1小節目から「前の小節へ」で
        曲頭まで戻れば、OFFSET のぶんだけ前置きが付く)。"""
        pts = [0.0]
        for bt in self._bar_times:
            pts.append(max(0.0, bt - self._offset))
        pts.sort()
        normalized = []
        for p in pts:
            if not normalized or p - normalized[-1] > 1e-4:
                normalized.append(p)
        self._nav_points = normalized
        # Re-derive current from the live audio position rather than resetting
        # it - this is what keeps an edit/OFFSET tweak from jumping playback.
        self._current_idx = self._nearest_nav_idx(self._pos_sec)
        self._anchor_idx = max(0, min(self._anchor_idx, len(self._nav_points) - 1))

    def _nearest_nav_idx(self, t: float) -> int:
        pts = self._nav_points
        if not pts:
            return 0
        i = bisect.bisect_left(pts, t)
        if i <= 0:
            return 0
        if i >= len(pts):
            return len(pts) - 1
        return i if (pts[i] - t) < (t - pts[i - 1]) else i - 1

    def _nav_idx_at_or_before(self, t: float) -> int:
        pts = self._nav_points
        if not pts:
            return 0
        # +epsilon so a position sitting exactly on a nav point counts as
        # "at" it rather than snapping back to the previous measure.
        return max(0, min(bisect.bisect_right(pts, t + 1e-4) - 1, len(pts) - 1))

    def _start_scroll_anim(self, target_sec: float):
        # Tween from wherever the display currently reads (which itself may be
        # mid-tween if the user is stepping quickly) to the new target, and
        # keep the timer running so _on_tick advances/finalizes it even while
        # stopped/paused.
        self._anim_start_sec = self._current_audio_time()
        self._anim_target_sec = target_sec
        self._anim_start_wall = _clock()
        self._animating = True
        self._apply_timer_interval()
        self._timer.start()

    # ------------------------------------------------------------------
    # Transport (机能1)
    # ------------------------------------------------------------------
    def reset_to_start(self):
        """Called when the game-preview window is (re)opened: park カレントを
        曲頭(0小節目)へ、音源を 0 に巻き戻して停止状態にする。チェックポイントは
        譜面ごとの目印なので消さずに保持する。"""
        self._current_idx = 0
        self._state = "stopped"
        self._playing = False
        self._animating = False
        self._pos_sec = 0.0
        self._pos_wall = _clock()
        self._timer.stop()
        if self._pause_cb:
            self._pause_cb()
        if self._seek_seconds_cb:
            self._seek_seconds_cb(0.0)
        self._request_repaint()
        self._push_realtime_info()

    def toggle_play(self):
        """Space: 停止/一時停止中は「その場(現在位置)から」即再生(フェード
        なし)、再生中は一時停止。小節頭にスナップしないので、一時停止した位置
        からそのまま続けられる。"""
        if not self._nav_points:
            return
        if self._state == "playing":
            self.pause()
            return
        self._clear_reveal()   # 保留中のリード表示があれば解除して即その場から
        # 移動アニメーション中は_pos_secが旧位置のまま。確定した行き先から再生する。
        target = self.scroll_target_time()
        self._animating = False
        self._pos_sec = target
        self._pos_wall = _clock()
        if self._seek_seconds_cb:
            self._seek_seconds_cb(target)
        if self._play_cb:
            self._play_cb()

    def pause(self):
        """Enter / 一時停止。再生中なら止める(playingChanged → set_playback で
        state が paused に落ちる)。リード表示中なら解除する。"""
        self._clear_reveal()
        if self._pause_cb:
            self._pause_cb()

    def play_from_current_measure(self, fade: bool = True):
        """f/j: 今いる小節の頭から再生する。fade=True かつ fadein_play_cb が
        あれば小節頭の少し前からフェードインして再生(音源とSEを徐々に上げる)。
        未配線なら通常の即時再生にフォールバック。"""
        if not self._nav_points:
            return
        idx = self._nav_idx_at_or_before(self._current_audio_time())
        self._current_idx = idx
        target = self._nav_points[idx]
        self._animating = False
        if fade and self._fadein_play_cb is not None:
            # リード中(開始位置に達するまで)は譜面/SEを隠す。reveal_time は
            # 譜面時刻(= 音源時刻 target + OFFSET)。実際のシーク/再生/SE停止は
            # preview_dock 側。位置は positionChanged で追従する。
            self._reveal_time = target + self._offset
            self._fadein_play_cb(target)
        else:
            self._clear_reveal()
            self._pos_sec = target
            self._pos_wall = _clock()
            if self._seek_seconds_cb:
                self._seek_seconds_cb(target)
            if self._play_cb:
                self._play_cb()

    def set_reveal_cb(self, cb):
        """リード再生の「表示開始」到達時に呼ぶコールバック(SEを元に戻す等)。"""
        self._reveal_cb = cb

    def _clear_reveal(self):
        """リード表示の抑制を解除する(到達 or 別操作でキャンセル)。armされて
        いれば reveal_cb を1回呼ぶ。"""
        if self._reveal_time is not None:
            self._reveal_time = None
            if self._reveal_cb is not None:
                self._reveal_cb()

    CHECKPOINT_SNAP = 0.02  # チェックポイント同一視/探索のしきい値(秒)

    def toggle_checkpoint(self):
        """p タップ: 現在位置の小節頭にチェックポイントを作成、既にあれば削除。"""
        if not self._nav_points:
            return
        idx = self._nav_idx_at_or_before(self._current_audio_time())
        t = self._nav_points[idx]
        for i, c in enumerate(self._checkpoints):
            if abs(c - t) < self.CHECKPOINT_SNAP:
                self._checkpoints.pop(i)
                self.show_toast("チェックポイント削除", 1.0)
                self._on_checkpoints_changed()
                return
        self._checkpoints.append(t)
        self._checkpoints.sort()
        self.show_toast("チェックポイント追加", 1.0)
        self._on_checkpoints_changed()

    def _on_checkpoints_changed(self):
        if self._checkpoints_changed_cb:
            self._checkpoints_changed_cb(list(self._checkpoints))
        self._request_repaint()
        self._push_realtime_info()

    def jump_to_checkpoint(self, direction: int):
        """p 押しながら小節移動: 現在位置から direction 方向で最寄りの
        チェックポイントへ一気に移動する。無ければ何もしない。"""
        if not self._checkpoints:
            return
        pos = self._current_audio_time()
        if direction > 0:
            cands = [c for c in self._checkpoints if c > pos + self.CHECKPOINT_SNAP]
            target = cands[0] if cands else None
        else:
            cands = [c for c in self._checkpoints if c < pos - self.CHECKPOINT_SNAP]
            target = cands[-1] if cands else None
        if target is None:
            return
        self._current_idx = self._nearest_nav_idx(target)
        self._animating = False
        if self._state == "playing":
            self._pos_sec = target
            self._pos_wall = _clock()
            if self._seek_seconds_cb:
                self._seek_seconds_cb(target)
        else:
            self._start_scroll_anim(target)
            if self._seek_seconds_cb:
                self._seek_seconds_cb(target)

    def return_to_anchor(self):
        """Q: seek back to the アンカー measure and pause there (stopping
        playback first if it's running). Right after opening this is the song
        head, since the anchor is index 0."""
        if not self._nav_points:
            return
        self._anchor_idx = max(0, min(self._anchor_idx, len(self._nav_points) - 1))
        self._current_idx = self._anchor_idx
        target = self._nav_points[self._anchor_idx]
        self._animating = False
        self._pos_sec = target
        self._pos_wall = _clock()
        self._state = "paused"
        if self._pause_cb:
            self._pause_cb()
        if self._seek_seconds_cb:
            self._seek_seconds_cb(target)
        self._request_repaint()
        self._push_realtime_info()

    def seek_relative_measure(self, direction: int):
        """小節を1つ前後へ。基準は常に「いま譜面が見えている位置」。

        以前は再生中以外を _current_idx(最後に小節移動/ジャンプした位置)基準に
        していた。_current_idx は再生中に更新されないので、5小節目で止めて→
        再開→最後まで流して止める、と _current_idx は 5 のままになり、そこから
        小節移動が始まってしまっていた。トゥイーン中(連打で送っている最中)だけは
        表示位置が目標へ向かう途中なので、そのときだけ _current_idx を使う。"""
        if self._animating:
            base = self._current_idx
        else:
            base = self._nav_idx_at_or_before(self._current_audio_time())
        self._seek_to_nav_idx(base + direction)

    def scroll_target_time(self) -> float:
        """いまの行き先。トゥイーン中はその目標、でなければ今の位置。

        続けて回したときに「行き先から足す」ための基準(小節移動が
        _current_idx でやっているのと同じ考え方)。
        """
        if self._animating:
            return float(self._anim_target_sec)
        return float(self._current_audio_time())

    def scroll_to_seconds(self, seconds: float):
        """任意の時刻へ、**小節移動と同じ速さで滑らせて**移る。

        作譜ペインのホイール(グリッド1つぶん)から使う。表示が飛ばないので
        譜面の流れが目で追え、赤い線もカーソルも付いてくる。
        """
        if not self._seek_seconds_cb:
            return
        target = max(0.0, float(seconds))
        self._clear_reveal()       # 手動で動かしたらリード表示は解除
        if self._state == "playing":
            # 再生中はトゥイーンせず、その位置へシークして再生継続。
            self._pos_sec = target
            self._pos_wall = _clock()
            self._animating = False
        else:
            self._start_scroll_anim(target)
        self._seek_seconds_cb(target)

    def _pause_for_jump(self):
        """曲頭/最終小節へ飛ぶ前に止める。

        端へ飛ぶのは「そこを見たい」ときなので、鳴らしたまま飛ぶと結局すぐ
        止めることになる。pause() の状態反映は playingChanged 経由で1拍遅れる
        ため、自分の状態も同時に落とす — そうしないと直後の移動が「再生中の
        移動」と判定され、トゥイーンせずに飛んでしまう。"""
        self.pause()
        self._state = "paused"
        self._playing = False

    def seek_to_first_measure(self):
        """Home: 一時停止して カレントを 0小節目(曲頭) へ。"""
        self._pause_for_jump()
        self._seek_to_nav_idx(0)

    def seek_to_last_measure(self):
        """End: 一時停止して カレントを最終小節へ。"""
        self._pause_for_jump()
        self._seek_to_nav_idx(len(self._nav_points) - 1)

    def _seek_to_nav_idx(self, idx: int):
        if not self._nav_points or not self._seek_seconds_cb:
            return
        self._clear_reveal()   # 手動移動したらリード表示は解除
        new_idx = max(0, min(idx, len(self._nav_points) - 1))
        self._current_idx = new_idx
        target = self._nav_points[new_idx]
        if self._state == "playing":
            # 再生中はトゥイーンせず、その位置へシークして再生継続。
            self._pos_sec = target
            self._pos_wall = _clock()
            self._animating = False
            self._seek_seconds_cb(target)
        else:
            self._start_scroll_anim(target)
            self._seek_seconds_cb(target)

    @staticmethod
    def _load_skin_pixmap(name):
        """skin/<name> を読む。無ければ None(呼び出し側が自前描画へ落とす)。"""
        path = os.path.join(str(settings_mod.skin_dir()), name)
        if not os.path.exists(path):
            return None
        pm = QPixmap(path)
        return None if pm.isNull() else pm

    # SENotes.png は 12 段。上から ドン / ド / コ / カッ / カ / ドン(大) /
    # カッ(大) / 連打 / ー / ーっ‼ / 連打(大) / ふうせん。
    SE_SPRITE_ROWS = 12
    # 帯の高さに対する打音文字の倍率。段には字の上下に余白があるので、
    # 1.0 より大きくしても字そのものは帯に収まる。
    SE_SPRITE_SCALE = 1.2
    # SENotes.png の段: 0 ドン / 1 ド / 2 コ / 3 カッ / 4 カ / 5 ドン(大) /
    # 6 カッ(大) / 7 連打 / 8 ー / 9 ーっ‼ / 10 連打(大) / 11 ふうせん。
    # 8段目と9段目は連打の表記を区間いっぱいに伸ばすための部品で、
    # 「連打 + ー×n + ーっ‼」と並べると本家と同じ見え方になる。
    SE_ROLL_MID = "ー"
    SE_ROLL_TAIL = "っ!!"
    SE_SPRITE_INDEX = {"ドン": 0, "ド": 1, "コ": 2, "カッ": 3, "カ": 4,
                       "れんだ": 7, SE_ROLL_MID: 8, SE_ROLL_TAIL: 9,
                       "ふうせん": 11, "くすだま": 11}
    SE_SPRITE_INDEX_BIG = {"ドン": 5, "カッ": 6, "れんだ": 10}

    def _load_se_sprites(self):
        """skin/SENotes.png を1段ずつ切り出して返す(無ければ None)。

        段の高さは一定だが字幅は段ごとに違うので、左右を実際の字の幅に
        詰めて切る。こうすると音符の x に中心をそろえて置ける。

        上下も字の所まで詰める。段の中の字の上端・下端は段ごとに違う
        (ドン 4〜28 / カ 3〜27 / 連打 0〜27 …)ので、段のまま置くと字が
        上下にばらつく。詰めた上下は _se_ink に、段の高さは _se_row_h に
        控え、置くときに下の線をそろえる(_se_draw_y)。"""
        path = os.path.join(str(settings_mod.skin_dir()), "SENotes.png")
        if not os.path.exists(path):
            return None
        img = QImage(path)
        if img.isNull() or img.height() < self.SE_SPRITE_ROWS:
            return None
        try:
            import numpy as np
        except Exception:  # noqa: BLE001
            return None
        img = img.convertToFormat(QImage.Format_RGBA8888)
        w, h = img.width(), img.height()
        ptr = img.constBits()
        arr = np.frombuffer(memoryview(ptr), dtype=np.uint8)
        arr = arr.reshape(h, img.bytesPerLine() // 4, 4)[:, :w, :]
        alpha = arr[:, :, 3]
        rh = h // self.SE_SPRITE_ROWS
        out = []
        ink = []
        base = QPixmap.fromImage(img)
        for r in range(self.SE_SPRITE_ROWS):
            mask = alpha[r * rh:(r + 1) * rh] > 16
            xs = np.flatnonzero(mask.any(axis=0))
            ys = np.flatnonzero(mask.any(axis=1))
            if xs.size == 0:
                out.append(None)
                ink.append((0, rh - 1, rh - 1))
                continue
            x0, x1 = int(xs[0]), int(xs[-1])
            y0, y1 = int(ys[0]), int(ys[-1])
            out.append(base.copy(QRect(x0, r * rh + y0,
                                       x1 - x0 + 1, y1 - y0 + 1)))
            # 字の並びの「下の線」。段全体の下端だと、ドン(大)の「(大)」の
            # 括弧のように下へはみ出す字に引っ張られ、本体の「ドン」が上へ
            # ずれる。左から 4 割(最初の字)の下端を線とする。
            n_head = max(1, int(round((x1 - x0 + 1) * 0.4)))
            head = mask[:, x0:x0 + n_head]
            hy = np.flatnonzero(head.any(axis=1))
            base_y = int(hy[-1]) if hy.size else y1
            ink.append((y0, y1, base_y))
        self._se_ink = ink
        self._se_row_h = rh
        return out

    # --- 判定円 (skin/Notes.png の左上1コマ目) -----------------------------
    # Notes.png は 130px グリッドのシートで、**列0は音符ではなく判定円**。
    # 1コマ 130x130 の中で、円の中心はコマの幾何中心(64.5)ではなく 63.5。
    # 実測: 外輪 r=53(線3px) / 内輪 r=35(線3px) / 中央の塗り r=26。
    JUDGE_RING_CELL = 130
    JUDGE_RING_SPRITE_CX = 63.5

    # 風船 (Breaking_0..5.png 各 280x280)。6枚とも結び目が x=11 で固定、
    # 絵の縦中心は 141.5 で一定。よって「セル内の (20, 141.5) を判定円に
    # 合わせる」と、結び目を判定円に留めたまま右へ膨らむ。
    # ゴーゴー中に判定円で燃える炎 (10_Effects/Fire.png)。7コマのループ。
    # 素材の絵は 234x192 と判定円(108)より大きいので縮めて置く。
    # 本家の実測では、同じコマが 2フレーム(60fps)ずつ続き 12フレーム=200ms
    # で1周していた = **30fps で 6コマ**。手元の素材は 7コマなので、周期は
    # 233ms になる(コマ数は素材で決まるので、速さだけを合わせる)。
    GOGO_FIRE_FRAME_SEC = 1.0 / 30.0
    GOGO_FIRE_FIT = 2.25   # 1.0 = 大音符の判定枠ぴったり
    GOGO_FIRE_CELL = (360, 370)
    GOGO_FIRE_OFF = (0, 0)
    BALLOON_CELL = 280
    BALLOON_ANCHOR = (20.0, 141.5)
    BALLOON_SPRITE_SCALE = 0.62      # 満タン(174px)がレーン(130px)に収まる大きさ
    BALLOON_BURST_SEC = 0.167        # 割れたあと破片のコマを出す時間
    #: 素材の最後のコマ(破片)。これより手前がふくらみの段階。
    BALLOON_BURST_FRAME = 5

    def _load_sheet(self, name, cols, cw, ch):
        """横1列のスプライトシートを cols 枚に切る。無ければ None。"""
        sheet = self._load_skin_pixmap(name)
        if sheet is None or sheet.width() < cw * cols or sheet.height() < ch:
            return None
        return [sheet.copy(QRect(i * cw, 0, cw, ch)) for i in range(cols)]

    def _crop_frames(self, frames):
        """コマ列を「全コマの中身の和集合」で切り直す。

        素材のセルは中身より大きく、しかもコマごとに位置が違う。和集合で
        切っておくと、置く側は「切った絵の中心を判定円に合わせる」だけで
        済み、コマ間の揺れもそのまま残る。"""
        if not frames:
            return frames, (0, 0)
        try:
            import numpy as np
        except Exception:  # noqa: BLE001
            return frames, (0, 0)
        x0 = y0 = 10 ** 9
        x1 = y1 = -1
        for pm in frames:
            img = pm.toImage().convertToFormat(QImage.Format_RGBA8888)
            w, h = img.width(), img.height()
            a = np.frombuffer(memoryview(img.constBits()), dtype=np.uint8)
            a = a.reshape(h, img.bytesPerLine() // 4, 4)[:, :w, 3]
            xs = np.flatnonzero(a.max(axis=0) > 16)
            ys = np.flatnonzero(a.max(axis=1) > 16)
            if xs.size == 0:
                continue
            x0 = min(x0, int(xs[0])); x1 = max(x1, int(xs[-1]))
            y0 = min(y0, int(ys[0])); y1 = max(y1, int(ys[-1]))
        if x1 < x0:
            return frames, (0, 0)
        r = QRect(x0, y0, x1 - x0 + 1, y1 - y0 + 1)
        return [pm.copy(r) for pm in frames], (x0, y0)

    def _load_judge_ring(self):
        """Notes.png の左上 130x130 を判定円として切り出す。無ければ None。"""
        sheet = self._load_skin_pixmap("Notes.png")
        if sheet is None:
            return None
        c = self.JUDGE_RING_CELL
        if sheet.width() < c or sheet.height() < c:
            return None
        return sheet.copy(QRect(0, 0, c, c))

    # --- 叩いた瞬間の火花 (skin/HitExplosion.png) -------------------------
    # 1820x1040 = 260x260 のセルが 7列x4行。ただし中身があるのは左5列だけで、
    # 右2列は完全な空白。行の意味は「面/縁」ではなく2層構成:
    #   0行=小音符の炎 / 1行=小音符の銀   2行=大音符の炎 / 3行=大音符の銀
    # 銀は炎の上に重ねて1つの絵になる(銀の形は炎にほぼ内包される)。
    # 5コマ目は4コマ目と同じ絵のアルファ半分＝消え際なので、そのまま使う。
    HIT_EXP_CELL = 260
    HIT_EXP_FRAMES = 5
    # コマ送りが速いほど「弾ける」感じが強くなる。0.025 だと 40fps 相当で
    # 動きがきつかったので、60fps で1コマ2フレーム相当まで緩めた。
    HIT_EXP_FRAME_SEC = 0.033      # 5コマで約 0.167 秒
    # 全体の濃さ。以前は 0.80 まで落としていたが、本家と見比べると明らかに
    # 暗かったので素材どおりに戻した。
    HIT_EXP_OPACITY = 1.0
    # 加算合成で重ねる。素材は橙〜黄の炎と灰色の光条という「暗い所へ足す」
    # 前提の絵で、ふつうに重ねると橙のまま濁る。加算にすると本家と同じ
    # 「黄色く光る」見え方になる(灰色の光条も足し算で白く抜ける)。
    HIT_EXP_ADDITIVE = True
    # 終わり際は濃さを落としてなめらかに消す(最後のコマで急に消えると
    # 瞬いて見える)。ここから先を線形に 0 へ。
    HIT_EXP_FADE_FROM = 0.55       # 0..1 のうちどこからフェードを始めるか
    HIT_EXP_ROWS = (0, 1, 2, 3)    # 小炎, 小銀, 大炎, 大銀

    # 判定ごとの火花(TNDE-R の 10_Effects/Hit/{Great,Good}{,_Big}/0-14.png)。
    # 良は金、可は銀で、絵そのものが分かれている。古い Explosion.png(炎+銀を
    # 加算で重ねるシート)では良が白っぽい橙にしかならなかった。
    HIT_SEQ_FRAMES = 15
    HIT_SEQ_FRAME_SEC = 1.0 / 60.0        # 本家と同じ 60fps 刻み(15コマ=0.25秒)
    HIT_SEQ_DIRS = {("great", False): "HitGreat", ("great", True): "HitGreatBig",
                    ("good", False): "HitGood", ("good", True): "HitGoodBig"}

    def _load_hit_sequences(self):
        """判定ごとの火花を読む。1枚でも欠けたらその組は使わない。"""
        out = {}
        for key, folder in self.HIT_SEQ_DIRS.items():
            frames = []
            for i in range(self.HIT_SEQ_FRAMES):
                pm = self._load_skin_pixmap("%s/%d.png" % (folder, i))
                if pm is None:
                    frames = None
                    break
                frames.append(pm)
            if frames:
                out[key] = frames
        return out or None

    def _load_explosion_sprites(self):
        """HitExplosion.png を 4行x5コマに切り出す。無ければ None。"""
        sheet = self._load_skin_pixmap("HitExplosion.png")
        if sheet is None:
            return None
        c = self.HIT_EXP_CELL
        if sheet.width() < c * self.HIT_EXP_FRAMES or sheet.height() < c * 4:
            return None
        return [[sheet.copy(QRect(f * c, r * c, c, c))
                 for f in range(self.HIT_EXP_FRAMES)] for r in range(4)]

    # ------------------------------------------------------------------
    # 譜面分岐のレーン(本家の映像に合わせたもの)
    # ------------------------------------------------------------------
    # 本家は、分岐している間だけレーンの地が系統の色(普通=そのまま/玄人=青緑/
    # 達人=紫)になり、レーンの右端に「普通譜面 / 玄人譜面 / 達人譜面」の字が
    # 出る。分岐の外(共通の小節)では普通のレーンに戻る。
    #
    # このプレビューは系統を1つ選んで静止して見せるもの(build_preview_timeline
    # の説明を参照)なので、切り替わる瞬間の「レベルアップ」の札は出さない。
    #
    # 字の置き場所は原本の比で決める。原本のレーンの帯は 947x130 で、字は
    # (743,38)-(919,88) にある。レーンの幅・高さが違っても同じ見え方になる。
    _BRANCH_TEXT_SRC = (947.0, 130.0, 743.0, 38.0, 176.0, 50.0)
    #: 系統 → (地の絵, 字の絵)。普通の地は素の Lane_Main.png のまま。
    _BRANCH_SKIN = {"N": (None, "Branch_Normal.png"),
                    "E": ("Lane_Branch_Expert.png", "Branch_Expert.png"),
                    "M": ("Lane_Branch_Master.png", "Branch_Master.png")}

    #: 分岐の色が変わるときの混ぜ時間(秒)。本家の映像を1コマずつ測った値
    #: (60fps で 11コマ ≒ 0.18秒かけて、前の色から次の色へ移る)。
    BRANCH_FADE_SEC = 0.18

    def _branch_active(self, now):
        """いま分岐している区間の中か(テストと外からの問い合わせ用)。"""
        if not self._branch_regions:
            return False
        i = bisect.bisect_right(self._branch_starts, now) - 1
        if i < 0:
            return False
        return now < self._branch_regions[i][1]

    def _branch_view(self, now):
        """(前の系統, いまの系統, 混ざり具合) を返す。

        混ざり具合は 0→1 で、切り替わりの時刻から 0.18 秒かけて 1 になる。
        時刻から直に出しているので、シークしても早送りしても同じ見え方に
        なる(壁時計のアニメーションだと、シークのたびに切り替わりが
        再生されてしまう)。"""
        states = self._branch_states or [(0.0, "N")]
        i = bisect.bisect_right(self._branch_state_times, now) - 1
        if i < 0:
            return (None, states[0][1], 1.0)
        t0, lv = states[i]
        prev = states[i - 1][1] if i > 0 else None
        fade = max(1e-6, self.BRANCH_FADE_SEC)
        mix = min(1.0, max(0.0, (now - t0) / fade))
        return (prev, lv, mix)

    def _draw_branch_lane(self, painter, now, lane_w, band_top, band_h):
        """レーンの地の色と系統の字。分岐のある譜面なら曲の最初から出す。

        本家は #BRANCHSTART の条件で区間ごとに系統が決まる(命令が来るまでは
        普通譜面)。切り替わりは前の系統から次の系統へ 0.18 秒かけて混ざる
        (本家の映像を1コマずつ測った値)。"""
        if not self._has_branches:
            return
        prev, cur, mix = self._branch_view(now)
        if prev is not None and mix < 1.0:
            self._draw_branch_layer(painter, prev, 1.0 - mix,
                                    lane_w, band_top, band_h)
        self._draw_branch_layer(painter, cur, mix if prev is not None else 1.0,
                                lane_w, band_top, band_h)

    def _draw_branch_layer(self, painter, level, alpha, lane_w, band_top, band_h):
        """系統1つぶんの地と字を、濃さ alpha で重ねる。"""
        names = self._BRANCH_SKIN.get(level)
        if names is None or alpha <= 0.002:
            return
        base_name, text_name = names
        painter.save()
        painter.setOpacity(min(1.0, alpha))
        if base_name:
            pm = self._branch_pixmap(base_name)
            if pm is not None:
                blit_fitted(painter, 0, band_top, lane_w, band_h, pm,
                            self._dpr, self._dev_off)
        pm = self._branch_pixmap(text_name)
        if pm is not None:
            sw, sh, tx, ty, tw, th = self._BRANCH_TEXT_SRC
            blit_fitted(painter, lane_w * tx / sw, band_top + band_h * ty / sh,
                        lane_w * tw / sw, band_h * th / sh, pm,
                        self._dpr, self._dev_off)
        painter.restore()

    def _branch_pixmap(self, name):
        """分岐まわりの素材を1回だけ読んで使い回す。"""
        cache = getattr(self, "_branch_pm_cache", None)
        if cache is None:
            cache = self._branch_pm_cache = {}
        if name not in cache:
            cache[name] = self._load_skin_pixmap(name)
        return cache[name]

    def _draw_hit_explosion(self, painter, now, judge_x, mid_y):
        """判定円の位置に火花を出す。音符帯にクリップされたまま呼ぶこと
        (音符より先に描いて、音符が上に来るようにする)。"""
        # 判定円の光り(良=金 / 可=銀)は火花とは別の絵。先に円を光らせてから
        # 火花を重ねる(本家も両方出る。Great/Good は円の中で光るだけの小さい絵で、
        # これだけにすると火花が消えてしまう — 2026-09-26 の取り違え)。
        self._draw_judge_flash(painter, now, judge_x, mid_y)
        if self._effects_lite:
            # 通常再生以外(軽量・音声波形・作譜・情報)は、判定円の金色だけに
            # する(利用者の指定 2026-09-26)。画面が上半分に縮んでいて、
            # 大きい火花は帯からはみ出して切れるため。
            return
        if not self._skin_explosion:
            return
        # 演奏モードでは、叩いて入ったときだけ火花を出す。_recent_hit() は
        # 「判定線を通過した音符」なので、そのままだと見送りでも火花が出る。
        recent = (self._splash_hit(now) if self._play_state is not None
                  else self._recent_hit(now))
        if recent is None:
            return
        elapsed, char, _n = recent
        span = self.HIT_EXP_FRAME_SEC * self.HIT_EXP_FRAMES
        if not (0.0 <= elapsed < span):
            return
        f = min(self.HIT_EXP_FRAMES - 1, int(elapsed / self.HIT_EXP_FRAME_SEC))
        # 行は「層」ではなく**判定ごとの絵**。良は炎(橙)、可は銀。重ねて
        # 描いていたころは橙が白っぽくなって本家と違って見えた
        # (利用者の指摘 2026-09-26)。再生モードは全部が良なので常に炎。
        fire, silver = (2, 3) if char in NOTE_BIG else (0, 1)
        row = fire
        if self._play_state is not None and self.current_judge() == "ok":
            row = silver
        c = self.HIT_EXP_CELL
        x, y = int(judge_x - c / 2), int(mid_y - c / 2)
        # 終わり際だけ濃さを落とす。素材の5コマ目も半透明だが、それだけだと
        # 段が粗くて瞬いて見えるので、時間で連続に落とす。
        q = elapsed / span
        op = self.HIT_EXP_OPACITY
        if q > self.HIT_EXP_FADE_FROM:
            op *= max(0.0, 1.0 - (q - self.HIT_EXP_FADE_FROM) / (1.0 - self.HIT_EXP_FADE_FROM))
        painter.save()
        if self.HIT_EXP_ADDITIVE:
            painter.setCompositionMode(QPainter.CompositionMode_Plus)
        painter.setOpacity(op)
        try:
            pm = self._skin_explosion[row][f]
        except (IndexError, TypeError):
            pm = None
        blit_sprite(painter, x, y, pm, self._dpr, self._dev_off)
        painter.restore()

    def _draw_judge_flash(self, painter, now, judge_x, mid_y):
        """叩いた瞬間、判定円が光る絵(良=金 / 可=銀)を15コマで描く。

        TNDE-R の 10_Effects/Hit/{Great,Good}{,_Big}/0-14.png。円の中で光るだけの
        小さい絵で、火花(Explosion.png)とは別物。素材が無ければ何もしない。"""
        if not self._skin_hit_seq:
            return
        recent = (self._splash_hit(now) if self._play_state is not None
                  else self._recent_hit(now))
        if recent is None:
            return
        elapsed, char, _n = recent
        span = self.HIT_SEQ_FRAME_SEC * self.HIT_SEQ_FRAMES
        if not (0.0 <= elapsed < span):
            return
        f = min(self.HIT_SEQ_FRAMES - 1, int(elapsed / self.HIT_SEQ_FRAME_SEC))
        # 再生モードは全部が良。演奏モードでは可のときだけ銀の絵になる。
        judge = "good" if (self._play_state is not None
                           and self.current_judge() == "ok") else "great"
        frames = self._skin_hit_seq.get((judge, char in NOTE_BIG))
        if not frames:
            return
        pm = frames[f]
        painter.save()
        painter.setOpacity(self.HIT_EXP_OPACITY)
        # 素材は 260x260。古い経路(HIT_EXP_CELL)と同じ置き方にする。
        blit_sprite(painter, int(judge_x - pm.width() / 2),
                    int(mid_y - pm.height() / 2), pm, self._dpr, self._dev_off)
        painter.restore()

    def _se_scaled(self, label, big, footer_h):
        """打音表記スプライトを帯の高さに合わせて縮小したものを返す(キャッシュ)。

        倍率は footer_h * SE_SPRITE_SCALE で固定なので、毎フレーム変倍する
        必要はない。帯の高さが変わる set_lane_geometry / set_se_text_enabled で
        キャッシュを捨てる。"""
        # 録画(1080p)では、その大きさへ素材から一度で合わせる。等倍へ縮めた
        # ものを引き伸ばすと甘くなる。論理サイズは width() ではなく
        # deviceIndependentSize() で見ること。
        dpr = max(1.0, self._dpr)
        key = (label, bool(big), int(footer_h), round(dpr, 4))
        pm = self._se_scaled_cache.get(key)
        if pm is None:
            spr = self._se_sprite_for(label, big)
            if spr is None:
                return None
            # 倍率は段の高さで決める(字の高さで決めると字ごとに大きさが変わる)。
            k = self._se_scale_k(footer_h)
            sw = spr.width() * k
            sh = spr.height() * k
            pm = spr.scaled(max(1, int(round(sw * dpr))),
                            max(1, int(round(sh * dpr))),
                            Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._se_scaled_cache[key] = pm
        return pm

    def _se_index(self, label, big):
        """ラベル(と大音符かどうか)→ SENotes.png の段。無ければ None。"""
        if not self._skin_se:
            return None
        idx = None
        if big:
            idx = self.SE_SPRITE_INDEX_BIG.get(label)
        if idx is None:
            idx = self.SE_SPRITE_INDEX.get(label)
        if idx is None or idx >= len(self._skin_se):
            return None
        return idx

    def _se_sprite_for(self, label, big):
        """ラベル(と大音符かどうか)から SENotes.png の1枚を選ぶ。"""
        idx = self._se_index(label, big)
        return None if idx is None else self._skin_se[idx]

    #: 字の下端をそろえる線(段の上からの px。SENotes.png の段の座標)。
    #: ドン・カッなど多くの字の下端(28)に合わせる。
    SE_BASELINE_ROW_Y = 28
    #: 下端をそろえず、素材の段の中の位置のまま置く字(TNDE と同じ置き方)。
    #: 「コ」は左4割の下端が本当の下端より上に出るので、そろえると 2px
    #: 下へ押し下げられて見えていた(利用者の報告 2026-12-12)。
    SE_NATIVE_LABELS = frozenset(("コ",))
    _se_ink = None
    _se_row_h = 0

    def _se_scale_k(self, footer_h):
        """段1px あたりの画面 px。段の高さ×k = footer_h * SE_SPRITE_SCALE。"""
        rh = self._se_row_h or 1
        return footer_h * self.SE_SPRITE_SCALE / rh

    def _se_draw_y(self, label, big, footer_h, se_y, align_label=None):
        """打音スプライトを貼る y。どの字も下端が同じ線に乗るように置く。

        se_y は段1つぶん(footer_h * SE_SPRITE_SCALE)の箱の上端。連打の
        「ー」「ーっ‼」は自分の下端ではなく頭(連打)に合わせ、段の中の
        元の位置関係のまま置く(align_label に頭のラベルを渡す)。"""
        idx = self._se_index(label, big)
        if idx is None or not self._se_ink:
            return se_y
        k = self._se_scale_k(footer_h)
        top = self._se_ink[idx][0]
        if align_label is None and label in self.SE_NATIVE_LABELS:
            return se_y + top * k
        a_idx = idx
        if align_label is not None:
            a = self._se_index(align_label, big)
            if a is not None:
                a_idx = a
        shift = self.SE_BASELINE_ROW_Y - self._se_ink[a_idx][2]
        return se_y + (top + shift) * k

    def set_lane_geometry(self, lane_width, lane_height, judge_x,
                          top_margin=0, bottom_margin=0, se_height=None):
        """レーンの寸法を本家(TNDE)の実測値へ差し替える。

        描画コードは一貫して self.LANE_WIDTH / self.JUDGE_X … と参照している
        ので、インスタンス側に同名の属性を置けばクラス定数より優先され、
        描画ロジックには一行も手を入れずに寸法だけ入れ替えられる。

        本家の実測値 (1280x720 のキャプチャより):
            レーン本体 947x130 / 判定円は左端から 81px / 打音表記帯 26px
        従来の単体表示(908x106, 判定円 200px)はクラス定数のままなので、
        この呼び出しをしない限り今までと同じ見た目で動く。"""
        self.LANE_WIDTH = float(lane_width)
        self.LANE_HEIGHT = int(lane_height)
        self.JUDGE_X = float(judge_x)
        # 帯の高さが変わりうるので、事前スケール済み打音スプライトは捨てる。
        self._se_scaled_cache = {}
        self.TOP_MARGIN = int(top_margin)
        self.BOTTOM_MARGIN = int(bottom_margin)
        # 打音表記帯の高さ。ゲーム画面では枠素材の窓(レーン下端〜下辺)に
        # ぴったり収める必要があるので、呼び出し側から指定できる。
        if se_height is not None:
            self.SE_FOOTER_HEIGHT = int(se_height)
        se = self.SE_FOOTER_HEIGHT
        self.WIDGET_HEIGHT = top_margin + self.LANE_HEIGHT + se + bottom_margin
        self.WIDGET_HEIGHT_NO_SE = top_margin + self.LANE_HEIGHT + bottom_margin
        self.setFixedSize(int(self.LANE_WIDTH), self.widget_height())
        self._rebuild_draw_cache()
        self._request_repaint()

    def _rebuild_draw_cache(self):
        """寸法を変えたあとに、寸法依存の下準備をやり直す。"""
        self._se_static_cache.clear()
        if self._preview_data_cache is not None:
            self.set_preview_data(self._preview_data_cache)

    def set_offset(self, offset: float):
        self._offset = offset
        self._rebuild_nav_points()
        self._request_repaint()
        self._push_realtime_info()

    # ------------------------------------------------------------------
    # オフライン描画(録画用) — neotja/recorder.py から使う
    # ------------------------------------------------------------------
    def begin_offline_render(self):
        """表示時刻を「外から与える」モードに入る。

        通常このウィジェットは壁時計(_clock)から現在位置を外挿して描くため、
        描画にかかった時間ぶんだけ絵が進んでしまい、1コマずつ書き出す用途には
        使えない。このモードでは set_render_time() で指定した時刻だけを見て
        描くので、何ms かかっても出来上がりは必ず同じになる(=コマ落ちしない)。

        あわせて録画に写ってはいけないもの/意味の無いものを止める:
        実測fps表示、小節移動のトゥイーン、再描画タイマー。"""
        self._render_time = 0.0
        self._show_fps = False
        self._animating = False
        self._timer.stop()

    def set_render_time(self, seconds: float):
        """オフライン描画モードでの表示時刻(音源時間の秒)。"""
        self._render_time = float(seconds)

    def end_offline_render(self):
        """通常の(時計で進む)描画に戻す。"""
        self._render_time = None

    def set_playback(self, position_seconds: float, playing: bool):
        now_wall = _clock()
        # During a stopped/paused scroll tween the audio.seek() we issued fires
        # positionChanged; snapping to it would cut the animation short, so
        # ignore those until the tween finalizes. (Only relevant while not
        # playing - navigation can't run during playback, so a tween never
        # overlaps genuine play.)
        if self._animating and not playing:
            return
        if self._playing and playing:
            # 低速再生でも予測が音源位置と合うようレート補正する。
            predicted = self._pos_sec + (now_wall - self._pos_wall) * self._playback_rate
            if abs(position_seconds - predicted) < self.RESYNC_THRESHOLD_SEC:
                return  # ignore small jitter; let the smooth extrapolation continue
        self._pos_sec = position_seconds
        self._pos_wall = now_wall
        if playing != self._playing:
            self._playing = playing
            if playing:
                self._state = "playing"
                # Re-check the display refresh here (the widget is on a real
                # screen once playback starts) so a high-refresh monitor gets
                # 120/144 fps instead of the 60 fps fallback picked at init.
                self._apply_timer_interval()
                self._timer.start()
            else:
                # playing -> paused; also how end-of-media stop arrives (the
                # audio side re-emits playingChanged(False) at EndOfMedia).
                self._state = "paused"
                if not self._animating:
                    self._timer.stop()
        self._request_repaint()
        self._push_realtime_info()

    def _current_audio_time(self) -> float:
        # 録画中は外から与えられた時刻がすべて(begin_offline_render 参照)。
        if self._render_time is not None:
            return self._render_time
        if self._animating:
            elapsed = _clock() - self._anim_start_wall
            if elapsed >= self.SCROLL_ANIM_SEC:
                return self._anim_target_sec
            # Ease-out cubic: fast at first, settling gently onto the target.
            t = elapsed / self.SCROLL_ANIM_SEC
            eased = 1.0 - (1.0 - t) ** 3
            return self._anim_start_sec + (self._anim_target_sec - self._anim_start_sec) * eased
        # 再生中はレート補正付きで外挿(トゥイーン中の上ブランチはUIアニメ用
        # なので速度倍率とは無関係、変更しない)。
        if self._playing:
            return self._pos_sec + (_clock() - self._pos_wall) * self._playback_rate
        return self._pos_sec

    def _current_chart_time(self) -> float:
        # OFFSET convention: chart_time = audio_time + OFFSET.
        return self._current_audio_time() + self._offset

    # ------------------------------------------------------------------
    # ストロボ(1小節がちょうど1フレームの区間)の見え方
    # ------------------------------------------------------------------
    # ストロボは「1小節 = シミュレータの1フレーム」にして、その小節ごとに
    # #SCROLL を刻む作り。区間の中身は音符なし(0,)で、**絵を作っているのは
    # 小節線そのもの**。だから、その刻みで見たときだけ狙った絵になる。
    #
    # 実測(BPM200 / 120fps のストロボ / 判定枠にいちばん近い小節線の x):
    #   120fps で刻む … 0.0 0.0 0.0 0.0 …  ぴたりと止まる(本家の見え方)
    #    60fps(約数) … 0.0 0.0 0.0 0.0 …  同じく止まる
    #   400fps       … 0.0 -6.2 8.5 2.1 -4.2 … 1本が前後に暴れる
    # うちのプレビューは 300〜450fps で回っているので、1つの刻みを3〜4回に
    # 割って見てしまい、線が暴れていた(利用者の報告 2026-09-28)。
    #
    # そこで**描く時刻だけ**を丸める。丸めかたは2通りあり、preview_sim_fps で
    # 選ぶ(音(打音)と再生位置そのものには触らない)。
    #
    #   preview_sim_fps = 60/120/144/240 …「そのfpsのシミュレータで見た絵」。
    #       描く時刻を 1/fps の格子へ落とす。本家(TNDE 等)と同じ標本の取り方
    #       なので、**エイリアシングまで同じに出る**。これが要る場面がある:
    #       LAMIA(Laur Remix) の 53刻み/秒の区間は、60fps で見ると差の
    #       6.7Hz でゆっくり**逆走して見え**、120fps では 2.25 コマに1刻みで
    #       乱れて見える(利用者の実機での見え方 2026-09-28)。作った絵が
    #       プレイヤーの画面でどう出るかを確かめるには、この道が要る。
    #
    #   (以前あった preview_sim_fps = 0「小節の頭へ丸める」と MAX は
    #    2026-11-15 に無くした。下の「TNDE の時刻の読み方」を参照。)
    #
    # 格子へ落とすのは、小節が STROBE_MEASURE_MAX_SEC より短い所でだけ。
    # ふつうの譜面(1小節 1〜2秒)は格子へは落とさない。
    #
    # ------------------------------------------------------------------
    # TNDE の時刻の読み方(利用者の指定 2026-11-15)
    # ------------------------------------------------------------------
    # 格子へ落とすだけでは、TNDE と見え方が合わなかった。1小節 = 8.333ms
    # (BPM170 #MEASURE 17/2880)のストロボは、Neo では止まるのに TNDE では
    # 線が「ちょっとズレて戻る」。利用者の実機での切り分け(120fps):
    #   8.333ms … ぶれる   8ms … ぶれ小   8.35〜8.94ms … ぶれる
    #   9ms     … ぶれないが一方向に速く流れる
    #   約1.28ms(1/1100) / 約1.00ms(1/1412) … ぴたりと止まる
    # これは「TNDE は時刻を整数ミリ秒で読む」で全部説明がつく。120fps の
    # フレームは 8.333ms ごとだが、読める時刻は 8ms か 9ms ずつしか進まない。
    #
    # そこで、描く時刻を最後に**ミリ秒の整数へ切り捨てる**(_view_time)。
    # 切り捨てる時計は「曲の再生位置」(音声の時刻 = 譜面時刻 - OFFSET)。
    # TNDE が読むのは曲を鳴らしているタイマーの値で、OFFSET は音符の時刻の
    # 側に入る。譜面時刻のまま切ると、OFFSET の端数ぶん読み方がずれる。
    # これは格子と違って**譜面全体**に掛ける(TNDE は全部この時刻で描く)。
    # ふつうの譜面では 1ms 未満のずれで、目には見えない。
    # 音(打音)と再生位置そのものには触らない。描く時刻だけ。
    #: ここより短い小節が続く所を「ギミック区間」とみなす。LAMIA の刻みは
    #: 0.0012〜0.0375 秒なので、その全部が入るように 0.05 秒にしてある
    #: (ふつうの譜面は 1小節 1秒前後なので掛からない)。
    STROBE_MEASURE_MAX_SEC = 0.05

    # ------------------------------------------------------------------
    # レーンの小節番号(作譜モードのときだけ)
    # ------------------------------------------------------------------
    # PeepoDrumKit はゲーム画面の小節線のすぐ右に小節番号を出している
    # (chart_editor_widgets_game.cpp の DrawGamePreviewNumericText)。
    # 譜面を書いている最中は「いま画面に出ているのが何小節目か」が要るので
    # 同じものを出す。ふだんの再生では邪魔なので作譜モードのときだけ。
    #: 番号を出す間隔の下限(px)。これより詰まったら間引く。
    BAR_NUM_MIN_GAP = 26.0
    _bar_numbers = False
    #: 焼いた番号の絵。(文字, DPR, 色) -> (1枚, 上への持ち上げ)。
    #: **文字の組み立ては高い。** そのまま描いていたら作譜モードが 330 -> 260fps
    #: まで落ちた(LAMIA での実測)。画面に出る番号は数十通りしかなく、流れても
    #: 同じ番号が何コマも続くので、1枚に焼いて貼れば貼り付け1回で済む。
    _bar_num_cache = None
    BAR_NUM_CACHE_MAX = 512

    def _bar_num_pixmap(self, text, color):
        cache = self._bar_num_cache
        if cache is None:
            cache = self._bar_num_cache = {}
        dpr = max(1.0, self._dpr)      # 描き先の倍率。録画では窓の値と違う
        key = (text, round(dpr, 3), color.rgba())
        got = cache.get(key)
        if got is None:
            f = self._font(9)
            fm = QFontMetricsF(f)
            w = int(fm.horizontalAdvance(text)) + 2
            h = int(fm.height()) + 2
            pm = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            try:
                q.setFont(f)
                q.setPen(color)
                q.drawText(1, int(fm.ascent()) + 1, text)
            finally:
                q.end()
            if len(cache) > self.BAR_NUM_CACHE_MAX:
                cache.clear()
            got = (pm, int(fm.ascent()) + 1)
            cache[key] = got
        return got

    def set_bar_numbers(self, on: bool):
        on = bool(on)
        if on != self._bar_numbers:
            self._bar_numbers = on
            self.update()

    def _strobe_time(self, now: float) -> float:
        bars = self._bar_times
        if not self._strobe_snap or not bars:
            return now
        i = bisect.bisect_right(bars, now) - 1
        if i < 0 or i + 1 >= len(bars):
            return now
        if bars[i + 1] - bars[i] > self.STROBE_MEASURE_MAX_SEC:
            return now
        fps = self._sim_fps
        if fps and fps > 0:
            return math.floor(now * fps) / fps
        return bars[i]

    def _view_time(self, now: float) -> float:
        """描く時刻。シミュレータの刻みへ落としてから、TNDE と同じく
        曲の再生位置を整数ミリ秒へ切り捨てる(上の「TNDE の時刻の読み方」)。"""
        t = self._strobe_time(now)
        if not self._tnde_ms:
            return t
        off = self._offset
        return tnde_ms_floor(t - off) + off

    def _draw_t(self, t: float) -> float:
        """レーンに描くときの音符・小節線の時刻。TNDE(TJAPlayer3 系)は
        音符や小節線の時刻も曲の時刻の整数ミリ秒で持っているので、今の時刻
        (_view_time)と同じく切り捨てる。今の時刻だけ切り捨てると、1小節が
        1ms 前後のストロボ(幸福な死を: 1.2821ms)で線がコマごとに飛び、
        TNDE では止まって見える線が10本ほど散って見えていた(2026-12-03)。
        判定・打音・作譜ペインは本当の時刻のまま。"""
        if not self._tnde_ms:
            return t
        off = self._offset
        return tnde_ms_floor(t - off) + off

    def _bar_draw_times(self):
        """_bar_times を _draw_t で丸めたもの。OFFSET が変わるまで使い回す。"""
        key = (id(self._bar_times), len(self._bar_times), self._offset, self._tnde_ms)
        if getattr(self, "_bar_draw_key", None) != key:
            self._bar_draw_list = [self._draw_t(t) for t in self._bar_times]
            self._bar_draw_key = key
        return self._bar_draw_list

    def _note_draw_times(self):
        """_note_times を _draw_t で丸めたもの。譜面か OFFSET が変わるまで使い回す
        (可視窓の音符ぶん、毎コマ 40〜200 回の呼び出しになっていた)。"""
        times = self._note_times
        key = (len(times), self._offset, self._tnde_ms)
        if self._note_draw_src is not times or self._note_draw_key != key:
            self._note_draw_list = [self._draw_t(t) for t in times]
            self._note_draw_src, self._note_draw_key = times, key
        return self._note_draw_list

    _note_draw_src = None
    _note_draw_key = None
    _note_draw_list = ()

    def _speed(self, bpm: float, scroll: float = 1.0) -> float:
        b = bpm if bpm and bpm > 0 else DEFAULT_BPM
        # 等速モードでは HS(scroll)を 1.0 固定にする(表示だけ)。
        if self._constant_speed:
            s = 1.0
        else:
            s = scroll if scroll is not None else 1.0
        return self.BASE_PIXELS_PER_BEAT * b / 60.0 * s

    def toggle_constant_speed(self):
        """Tab: 等速モード(HS1固定表示)のオン/オフ。スパンの描画速度や可視窓は
        _speed に依存するので、切替時に前計算をやり直す。"""
        self._constant_speed = not self._constant_speed
        self._rebuild_span_draw_data()
        self._rebuild_min_vis_speed()
        self.show_toast("等速モード: " + ("ON (HS1固定)" if self._constant_speed else "OFF"), 1.5)
        self._request_repaint()

    def _speed_at(self, t: float) -> float:
        """On-screen speed implied by the BPM/SCROLL in effect at chart time
        `t`. build_preview_timeline already hands us sorted "bpm_changes" /
        "scroll_changes" for exactly this bisect lookup, so nothing here
        re-derives timing. Only ever called from _rebuild_span_draw_data
        (once per chart edit), never per frame."""
        bpm = self._bpm_changes[self._idx_at(self._bpm_times, t)][1]
        scroll = self._scroll_changes[self._idx_at(self._scroll_times, t)][1]
        return self._speed(bpm, scroll)

    def _rebuild_span_draw_data(self):
        """Resolve head/tail on-screen speeds for every roll/balloon/kusudama.

        Previously both ends of a span were positioned with the span's
        *starting* bpm+scroll, so a #SCROLL or #BPMCHANGE landing inside the
        span put the tail in the wrong place. PeepoDrumKit computes the head
        and tail lane coordinates completely independently
        (chart_editor_widgets_game.cpp:733-735, two separate
        GetNoteCoordinatesLane calls with the tail's own Tempo/ScrollSpeed),
        which is what this reproduces: the bar visibly stretches or
        compresses across a mid-span change.

        The head keeps the bpm/scroll the analyzer already attached to it
        (authoritative for mid-measure cases); only the tail needs a lookup.
        Both are resolved here, outside the paint loop, so the 144 Hz redraw
        just multiplies two precomputed floats."""
        # 最後に打数も持ち回る: 叩き込むほど帯を赤くする(ROLL_RED_HITS)ため、
        # 描画側で「今この連打を何打めまで叩いたか」を出すのに要る。
        self._roll_draw = [
            (r[0], r[1],
             self._speed(r[3], r[4]), self._speed_at(r[1]),
             self.NOTE_R_BIG if r[2] == "6" else self.NOTE_R_SMALL,
             float(r[-1]))
            for r in self._rolls
        ]
        # 風船/くす玉は打数(最後の要素)も持ち回る: 判定枠に固定されている間、
        # 残り打数をカウントダウン表示するため。
        self._balloon_draw = [
            (b[0], b[1], self._speed(b[2], b[3]), self._speed_at(b[1]), int(b[-1]))
            for b in self._balloons
        ]
        self._kusudama_draw = [
            (k[0], k[1], self._speed(k[2], k[3]), self._speed_at(k[1]), int(k[-1]))
            for k in self._kusudamas
        ]
        # 破裂時刻(= 最後の1打が入る時刻、譜面時間・昇順)。再生中に now が
        # ここを跨いだら破裂音を鳴らす。
        # 叩ききれなかったものは割れないので、鳴らす時刻に入れない。
        # **終点ではなく1打ぶん手前。** 終点は「最後の打の間隔が終わる所」で、
        # そこで鳴らすと最後のドンの1打あとに遅れて聞こえていた
        # (利用者の指定 2026-10-08: 最後の1打はドンではなく風船の音)。
        from neotja.tja_analyzer import balloon_pop_time as _pt
        self._pop_times = sorted(
            [t for t in
             ([_pt(b, self._roll_hit_speed)
               for b, ok in zip(self._balloons, self._balloon_pops) if ok]
              + [_pt(k, self._roll_hit_speed)
                 for k, ok in zip(self._kusudamas, self._kusudama_pops) if ok])
             if t is not None])
        self._last_pop_scan_t = None

    def _rebuild_min_vis_speed(self):
        """Slowest positive on-screen speed among the chart's notes and bars,
        capped at the 60-BPM reference. Drives the visible-time window so even
        very slow charts (low BPM or #SCROLL < 1) slide their notes in from the
        right edge instead of popping in mid-lane. Rebuilt once per chart edit.
        Non-positive speeds (#SCROLL <= 0 gimmicks) are ignored - those notes
        don't approach from the right edge, and the span cull handles them by
        pixel extent anyway."""
        ref = self.BASE_PIXELS_PER_BEAT * self.WINDOW_REF_BPM / 60.0
        # 音符ごとの見かけ速度は BPM と #SCROLL だけで決まる(等速モードでも
        # 一括で 1.0 固定になるだけ)。毎フレーム 300〜400 回 _speed() を
        # 呼んでいたので、ここで1本の配列にしておいて描画側は掛け算1つで済ます。
        # 同じ BPM・HS の組は同じ速さなので、組ごとに1回だけ計算する。
        memo = {}

        def speed(pair):
            v = memo.get(pair)
            if v is None:
                v = memo[pair] = self._speed(*pair)
            return v
        self._note_speeds = [speed(p) for p in zip(self._note_bpms, self._note_scrolls)]
        self._bar_speeds = [speed(p) for p in zip(self._bar_bpms, self._bar_scrolls)]
        slowest = ref
        for s in self._note_speeds:
            if 0.0 < s < slowest:
                slowest = s
        for s in self._bar_speeds:
            if 0.0 < s < slowest:
                slowest = s
        self._min_vis_speed = slowest

    def _visible_window(self, now, w, judge_x):
        # Convert the visible pixel span into a time window for the note/bar
        # bisect. Window width = pixels / speed, so the SLOWER the on-screen
        # speed, the WIDER the time window a note needs to be caught before it
        # reaches the right edge. Using a fixed 60-BPM reference used to
        # under-size the window for genuinely slow charts (low BPM or #SCROLL
        # < 1), so a slow note got culled until it had already scrolled partway
        # in - it "appeared mid-lane" instead of sliding in from the edge.
        # _min_vis_speed is the actual slowest on-screen speed in the chart
        # (never above the 60-BPM reference), so the window is always wide
        # enough for the slowest note; faster notes just get a few harmless
        # extra candidates bisected in (all clipped to the box anyway).
        speed = self._min_vis_speed
        # 右端は音符の半径ぶん(大音符の2つぶん)先まで拾う。中心が右端に
        # 来てから拾っていたので、半分欠けた音符が急に現れて見えた。
        pad = 2.0 * self.NOTE_R_BIG
        return now - (judge_x + pad) / speed, now + (w - judge_x + pad) / speed

    def _draw_balloon_sprite(self, painter, judge_x, mid_y, frame):
        """風船を1コマ描く。結び目(セル内 (20,141.5))を判定円に合わせる。"""
        spr = self._skin_balloon_seq[max(0, min(5, int(frame)))]
        if spr is None:
            return
        k = self.BALLOON_SPRITE_SCALE
        ax, ay = self.BALLOON_ANCHOR
        w = self.BALLOON_CELL * k
        painter.drawPixmap(QRectF(judge_x - ax * k, mid_y - ay * k, w, w),
                           spr, QRectF(spr.rect()))

    def _live_top_count(self, now):
        """上部読み出し(判定リングの右)に出す打数。連打・風船・くす玉で
        表記位置とデザインを共通化する。
        - 連打: 区間中は補間で数え上がる。
        - 風船/くす玉: 区間中は残り打数をカウントダウン(割れる終点で消える)。
        **今まさに進行中(now が [start,end] の中)** の区間だけを対象にする。
        以前は連打終了後 1 秒だけ最終打数を保持していたが、その保持中に直後の
        風船が流れてくると、風船の脇に連打の打数が出たままになり「風船の打数が
        連打の打数に影響される」ように見えるバグになっていた。保持はやめ、常に
        進行中の区間の値だけを出す。"""
        for r in self._rolls:
            start, end, hits = r[0], r[1], r[-1]
            if start <= now <= end:
                if end <= start:
                    return hits
                return int(hits * (now - start) / (end - start))
        for spans in (self._balloons, self._kusudamas):
            for s in spans:
                start, end, hits = s[0], s[1], s[-1]
                if start <= now < end:
                    # 秒速どおりに叩いた数を引く。叩ききれない区間では
                    # 0 に届かず、残りを抱えたまま終わる(本家と同じ)。
                    # 最初の1打は区間の頭で入る(打音・_cumulative_hits と同じ)
                    # ので +1。無いと頭から 1/秒速 のあいだ、もう1打叩いて
                    # いるのに必要打数のまま減らなかった(2026-11-13)。
                    done = int((now - start) * self._roll_hit_speed + 1e-6) + 1
                    rest = int(hits) - done
                    # 0 は出さない。その瞬間に割れる(balloon_sprite_state)。
                    return rest if rest > 0 else None
        return None

    def _cumulative_hits(self, now):
        # Running total across the whole song so far: full hits for every
        # roll/balloon that's already finished, plus the in-progress partial
        # count for whichever one (if any) is currently active - so it
        # climbs continuously during playback instead of jumping straight to
        # the whole-course total up front.
        total = 0
        for span in self._rolls:
            start, end, hits = span[0], span[1], span[-1]
            if end <= now:
                total += hits
            elif start <= now < end and end > start:
                total += int(hits * (now - start) / (end - start))
        for spans in (self._balloons, self._kusudamas):
            for span in spans:
                start, end, need = span[0], span[1], span[-1]
                if now < start:
                    continue
                # 打音と同じく区間内に入る打数だけを数える。必要打数を
                # 短い区間へ詰め込まず、最初の打は区間の頭に入る。
                speed = self._roll_hit_speed
                hits = min(int(need), int(max(0.0, end - start) * speed + 1e-6))
                total += min(max(0, hits), int((now - start) * speed + 1e-6) + 1)
        return total

    def set_info_update_cb(self, cb):
        self._info_update_cb = cb

    def set_frame_cb(self, cb):
        """毎フレーム(120fps)現在の音源時刻(秒)を受け取るコールバックを登録。
        作譜モードの波形をレーンと同じクロックで滑らかに追従させるのに使う。"""
        self._frame_cb = cb

    def set_hit_feedback_cb(self, cb):
        """操作フィードバックのドン/カ単発再生 cb(kind: 'don'|'ka')を登録。"""
        self._hit_feedback_cb = cb

    def set_fadein_play_cb(self, cb):
        """f/j 再生用: 小節頭の少し前からフェードインして再生する cb(measure_time)
        を登録。未登録なら f/j は通常再生にフォールバックする。"""
        self._fadein_play_cb = cb

    def set_checkpoints_changed_cb(self, cb):
        self._checkpoints_changed_cb = cb

    def set_checkpoints(self, times):
        """チェックポイント(音源時刻の列)を外部から設定する(将来のエディタ同期
        用の入口)。昇順に正規化して保持する。"""
        self._checkpoints = sorted(float(t) for t in (times or []))
        self._request_repaint()

    @staticmethod
    def _idx_at(times, now):
        # times is a sorted list with an entry at 0.0; index of the last one
        # at or before now.
        return max(0, min(bisect.bisect_right(times, now) - 1, len(times) - 1))

    def _push_realtime_info(self):
        if not self._info_update_cb:
            return
        now = self._current_chart_time()
        bpm = self._bpm_changes[self._idx_at(self._bpm_times, now)][1]
        scroll = self._scroll_changes[self._idx_at(self._scroll_times, now)][1]
        mi = self._idx_at(self._measure_times, now)
        # 字で渡す(小数の拍子 0.25/16 もそのまま出す)。
        m_num = fmt_part(Fraction(str(self._measure_changes[mi][1])))
        m_den = fmt_part(Fraction(str(self._measure_changes[mi][2])))
        cumulative_hits = self._cumulative_hits(now)
        # live_count (the in-progress roll/balloon tap count) is drawn
        # directly above the lane in paintEvent now, not routed through the
        # info bar below it, so it isn't passed here anymore.
        #
        # Only push when a displayed value actually changed - these update a
        # few times per second at most, so firing the info-bar QLabel setters
        # on every 8-16 ms tick would be almost entirely redundant work.
        info = (bpm, scroll, m_num, m_den, cumulative_hits)
        if info == self._last_info:
            return
        self._last_info = info
        self._info_update_cb(bpm, scroll, m_num, m_den, cumulative_hits)

    #: アレンジで「足した音符」を描くときの濃さ。1.0 で通常。
    #: 本家の音符を通常の濃さで残したまま、足したぶんだけ引くのが狙い。
    ARRANGE_DIM = 0.42

    def _draw_note(self, painter: QPainter, x: float, y: float, r: float, c: str, big: bool):
        sprite = sprite_for_dpr(
            (self._sprites_big if big else self._sprites_small).get(c), self._dpr)
        if sprite is not None:
            painter.drawPixmap(QPointF(x - r, y - r), sprite)  # sub-pixel placement
            return
        painter.setPen(QPen(self._color("fg_bright"), 2))
        painter.setBrush(QBrush(self._color(NOTE_COLOR[c])))
        d = int(round(r * 2))
        painter.drawEllipse(int(round(x - r)), int(round(y - r)), d, d)

    def _draw_roll_bar(self, painter: QPainter, x0: float, x1: float, cy: float, r: float, color: QColor):
        d = int(round(r * 2))
        # A negative/zero #SCROLL (or a big enough mid-span speed change) can
        # put the tail to the LEFT of the head, so the body rect is built
        # from the ordered pair rather than assuming x1 >= x0 - otherwise the
        # rect would collapse to the 1 px minimum and the bar would look
        # broken.
        lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawEllipse(int(x0 - r), int(cy - r), d, d)
        painter.drawRect(int(lo), int(cy - r), max(1, int(hi - lo)), d)
        painter.drawEllipse(int(x1 - r), int(cy - r), d, d)
        # Re-outline just the start point like a normal note (white border)
        # so it reads clearly as "the roll begins here", distinct from the
        # plain bar body and tail.
        painter.setPen(QPen(self._color("fg_bright"), 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(int(x0 - r), int(cy - r), d, d)

    def _draw_balloon_note(self, painter, x, cy):
        """A single 風船/くす玉 note centred at (x, cy): the balloon sprite's
        round face sized to a small note (no duration bar). Falls back to a
        procedural balloon-coloured circle when there's no skin."""
        r = self.NOTE_R_SMALL
        if self._skin_balloon is not None:
            scaled = self._skin_balloon["scaled"]
            face_r = self._skin_balloon["face_r"]
            painter.drawPixmap(QPointF(x - face_r, cy - scaled.height() / 2.0), scaled)
        else:
            painter.setPen(QPen(self._color("fg_bright"), 2))
            painter.setBrush(QBrush(self._color("balloon")))
            d = int(round(r * 2))
            painter.drawEllipse(int(round(x - r)), int(round(cy - r)), d, d)

    def set_repaint_cb(self, cb):
        """塗り直しの依頼先を差し替える。None で自分の update() に戻す。

        ゲーム画面へ畳むと、レーンは子ウィジェットではなくなる。その状態で
        self.update() を呼んでも Qt は「見えていないウィジェット」の更新として
        捨てるので、画面が止まる。畳んだ側が自分の update を渡すこと。
        """
        self._repaint_cb = cb

    def set_screen_cb(self, cb):
        """自分が出ている画面(QScreen)を返す関数。None で自分で調べる。"""
        self._screen_cb = cb
        self._apply_timer_interval()

    def _request_repaint(self):
        cb = self._repaint_cb
        if cb is None:
            self.update()
        else:
            cb()

    #: 録画で背景を敷くときだけ True。窓の地を塗らない。
    _rec_passthrough = False
    #: そのときのレーンの地の濃さ(1.0 = 今までどおり)。
    _rec_lane_opacity = 1.0

    def set_background_passthrough(self, on, lane_opacity=1.0):
        """録画で下に背景を敷くときの描き方へ切り替える。

        on=True で窓の地を塗らなくなる。lane_opacity はレーンの地の
        濃さ(1.0 で今までどおり、0 で地なし)。音符や判定の演出は
        薄くしない — 譜面が読めなくなるため。"""
        on = bool(on)
        try:
            a = max(0.0, min(1.0, float(lane_opacity)))
        except (TypeError, ValueError):
            a = 1.0
        if on == self._rec_passthrough and abs(a - self._rec_lane_opacity) < 1e-6:
            return
        self._rec_passthrough = on
        self._rec_lane_opacity = a
        self.update()

    def paintEvent(self, event):
        """単体のウィジェットとして塗るときの入口。

        ゲーム画面(GameScreenWidget)に入っているときはこちらを通らない。
        あちらは自分の QPainter で paint_lane() を直に呼ぶ — 子ウィジェット
        にすると半透明の合成が毎コマ乗るため、1枚に畳んである。
        """
        painter = QPainter(self)
        self.paint_lane(painter)
        painter.end()

    def paint_lane(self, painter):
        """レーン一式を painter へ描く。

        painter は**レーンの左上が原点**になるよう平行移動され、レーンの
        矩形でクリップされた状態で渡されること。ウィジェットとして自分で
        塗るときは QPainter(self) がその条件を満たしている。

        中の座標はすべてレーンローカル(LANE_WIDTH / TOP_MARGIN / JUDGE_X
        基準)で、ウィジェットの大きさには依存していない。self.rect() や
        self.width() を見ている数箇所も、setFixedSize() で固定してあるので
        親へ畳んだあとも同じ値を返す。
        """
        self.frames_painted += 1
        # 素材は起動時ではなくここで揃える(_ensure_skin の説明を参照)。
        # 2回目以降は真偽値を1つ見るだけなので、コマごとの負担にはならない。
        self._ensure_skin()
        painter.setRenderHint(QPainter.Antialiasing)
        # Sample note/roll/balloon sprites at sub-pixel offsets so a note gliding
        # across the lane moves smoothly instead of snapping a whole pixel at a
        # time - this makes the scroll look noticeably smoother at the SAME fps.
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        # この1コマの実効 devicePixelRatio。画面は 1.0、録画(1080p)は 1.5。
        # スプライトはこれに合わせた拡大済みを貼る(sprite_for_dpr)。
        # ウィジェットの devicePixelRatio() ではなく deviceTransform を見る理由は
        # sprite_for_dpr の説明と game_screen.paintEvent を参照。
        _xf = painter.deviceTransform()
        self._dpr = float(_xf.m11() or 1.0)
        # 実画素での原点。レーンは画面の中で x=333 にいるので、dpr=1.5 では
        # 499.5 という「半画素ずれ」から始まる。blit_fitted が格子へ寄せるのに使う。
        self._dev_off = (_xf.dx(), _xf.dy())
        w, h = self.width(), self.height()
        # The lane box is a fixed pixel size (LANE_WIDTH x LANE_HEIGHT), not
        # tied to the widget's actual size, so resizing/maximizing the
        # window just leaves blank space (or crops it) rather than
        # stretching the scale or revealing more lookahead.
        #
        # band_top/band_bottom are resolved to ints once, here, and
        # band_bottom is derived as band_top + band_h rather than computed
        # independently from mid_y - int(band_top) and int(band_bottom)
        # used to each round mid_y +/- band_h/2 separately, which could
        # disagree by a pixel and show up as the fill/border/notes not quite
        # lining up top vs. bottom.
        lane_w = int(self.LANE_WIDTH)
        judge_x = int(self.JUDGE_X)
        band_h = int(self.LANE_HEIGHT)
        # Fixed top margin (not vertically centered) - the leftover space
        # above the lane box is where the live roll/balloon tap count reads
        # out, so it needs to be consistently tall enough for that text
        # rather than shrinking to whatever's left after centering.
        band_top = int(self.TOP_MARGIN)
        band_bottom = band_top + band_h
        mid_y = band_top + band_h / 2.0
        # 打音表記の帯: 音符帯の直下、レーン枠の内側(PeepoDrumKit の
        # GameLaneSlice.Footer 相当)。band_bottom の線がそのまま MidBorder。
        # 打音表記がオフのときは帯そのものを確保しない(= ウィジェットが
        # 26px 低くなる。窓を大きくしたくないという要望のため)。
        footer_h = int(self.SE_FOOTER_HEIGHT) if self._se_text_enabled else 0
        footer_bottom = band_bottom + footer_h

        # 背景を敷く録画のときは、窓の地を塗らずに透明のまま残す。
        # 下に動画・画像が来る(recorder の overlay が重ねる)。
        if not self._rec_passthrough:
            painter.fillRect(self.rect(), self._color("bg"))

        now = (self.game_state()[0] if self._frame_open
               else self._view_time(self._current_chart_time()))
        # f/j リード再生: 再生開始位置(reveal_t)より前の音符/連打/風船だけを
        # 隠す。開始位置以降の音符は通常どおり右から流れてくる(いきなり全部が
        # 出現しない)。到達後(reveal_cb で None化)は全表示に戻る。
        reveal_t = self._reveal_time

        # 実測fps(paintEvent 間隔のEMA)。左上に小さく出す。実際にフレームが
        # 出ているかの目安 - 表示がカクつく時に「何fps出ているか」を可視化する。
        # 本家レイアウト(GameScreenWidget の中)では TOP_MARGIN=0 なので、この
        # fps 文字も下の打数も**画面外**にしか描けない。文字列組み立てと
        # drawText、さらに _live_top_count の全span走査ごと丸ごと省く。
        if self._show_fps and band_top > 0:
            wall = _clock()
            if self._fps_last_wall is not None:
                dt = wall - self._fps_last_wall
                if dt > 0.0:
                    inst = 1.0 / dt
                    self._fps_ema = inst if self._fps_ema <= 0.0 else self._fps_ema * 0.85 + inst * 0.15
            self._fps_last_wall = wall
            painter.setPen(self._color("fg_dim"))
            painter.setFont(self._font(10, True))
            painter.drawText(6, 2, 96, band_top - 4, Qt.AlignLeft | Qt.AlignVCenter,
                             f"{self._fps_ema:.0f} fps")

        # Live tap count, in the top margin to the RIGHT of the judgment ring,
        # so it no longer collides with the 良 judge pop that rises just above
        # the ring. Shared by 連打 (count up) and 風船/くす玉 (count down) with
        # the same position and design. Must be drawn before the lane clip
        # below (that clip starts at band_top, so top-margin text would
        # otherwise be clipped away).
        roll_count = self._live_top_count(now) if band_top > 0 else None
        if roll_count is not None:
            judge_r_top = self.NOTE_R_BIG + 5
            painter.setPen(self._color("roll"))
            painter.setFont(self._font(22, True))
            box_x = judge_x + judge_r_top + 8
            box_w = max(60, lane_w - box_x)
            painter.drawText(int(box_x), 2, int(box_w), band_top - 4,
                             Qt.AlignLeft | Qt.AlignVCenter, str(roll_count))

        # (The カレント/アンカー readout used to live here in the top margin.
        # Removed by request - the measure counter under the judgment ring and
        # the highlighted anchor bar line already convey the same thing.)

        # Transient toast badge, lane top-left. Drawn as a filled box so it
        # stays legible over whatever notes happen to be scrolling under it,
        # and before the lane clip so it isn't cut off.
        # 本家レイアウト(TOP_MARGIN=0)では描かない。レーンの左上は判定枠と
        # その演出で埋まっていて、ここへ描いても下に沈む(実測で1画素も
        # 見えなかった)。あちらは画面側が全部の上へ描く(game_screen の
        # _draw_toast)。
        if self._toast_text and band_top > 0:
            painter.setFont(self._font(15, True))
            tw = painter.fontMetrics().horizontalAdvance(self._toast_text) + 24
            th = 32
            tx, ty = self.PANEL_INSET, band_top + 8
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._color("bg2"))
            painter.drawRoundedRect(tx, ty, tw, th, 6, 6)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(self._color("accent"))
            painter.drawRoundedRect(tx, ty, tw, th, 6, 6)
            painter.setPen(self._color("fg_bright"))
            painter.drawText(tx, ty, tw, th, Qt.AlignCenter, self._toast_text)

        # Notes/rolls/bars are positioned by real formulas that can compute
        # an x past lane_w (the bisect window is deliberately sized
        # conservatively - see _visible_window - so a note whose own BPM
        # gives it a faster on-screen speed than that conservative estimate
        # can land beyond the box edge). Clipping to the box, rather than
        # trying to filter every element by its exact rendered x, guarantees
        # nothing ever draws outside the fixed-size lane regardless of
        # window size or per-note speed.
        painter.setClipRect(0, band_top, lane_w, band_h)

        # レーンの地。スキンに素材があればそれを敷く(本家と同じ色になる)。
        # **地だけ**薄くする(音符や判定の演出は今までどおりの濃さ)。
        skinned = self._skin_lane_main is not None
        _lane_a = self._rec_lane_opacity if self._rec_passthrough else 1.0
        if _lane_a < 0.999:
            painter.setOpacity(_lane_a)
        if skinned:
            blit_fitted(painter, 0, band_top, lane_w, band_h,
                        self._skin_lane_main, self._dpr, self._dev_off)
        else:
            painter.fillRect(0, band_top, lane_w, band_h, self._color("surface"))
        if _lane_a < 0.999:
            painter.setOpacity(1.0)

        # 譜面分岐。分岐している間だけ、地をその系統の色に差し替えて、右端に
        # 系統の字を出す(本家の映像どおり。利用者提供 2026-09-27)。
        self._draw_branch_lane(painter, now, lane_w, band_top, band_h)

        # ゴーゴー。本家の素材は「半透明の赤(左が濃く右へ薄れる)」なので、
        # 地に差し替えるのではなく地の上に重ねる。素材が無いときだけ、
        # 従来どおり画面全体を一色で染める。
        # 入り方はフェード(不透明度)ではなく、縦中央から上下へ帯が広がる
        # モーション(_gogo_open_scale、OpenTaiko 準拠の5段階)。横幅は常に
        # 全幅のまま、高さだけ band_h*倍率 に育つ - クリップ矩形をレーン
        # 中央で挟んで狭めることで実現している(横方向のクリップは常に
        # lane_w いっぱいなので、地の絵自体は動かさずに見える範囲だけを
        # 帯状に絞っている)。抜けるときは None になった時点で即座に描かなく
        # なる(閉じるモーションは無い - OpenTaiko も同様)。
        gogo_scale = self._gogo_open_scale(now)
        if gogo_scale is not None:
            open_h = band_h * gogo_scale
            y0 = mid_y - open_h / 2.0
            painter.save()
            painter.setClipRect(QRectF(0, y0, lane_w, open_h), Qt.IntersectClip)
            if self._skin_lane_gogo is not None:
                blit_fitted(painter, 0, band_top, lane_w, band_h,
                            self._skin_lane_gogo, self._dpr, self._dev_off)
            else:
                painter.fillRect(QRectF(0, band_top, lane_w, band_h), GOGO_TINT)
            painter.restore()

        # 叩いた瞬間の火花。地の上・音符の下に置く(本家も音符が上に来る)。
        # 音符帯へのクリップが効いているので、260px の絵は帯の高さで切れる。
        self._draw_hit_explosion(painter, now, judge_x, mid_y)

        # 枠線と中央の破線は自前で描いていたもの。素材を敷いているときは
        # 黒枠(Taiko_Frame)が外周を担当するし、本家に破線は無いので描かない。
        if not skinned:
            painter.setPen(QPen(self._color("border"), 2))
            painter.drawLine(0, band_top, lane_w, band_top)
            painter.drawLine(0, band_bottom, lane_w, band_bottom)
            painter.drawLine(lane_w, band_top, lane_w, band_bottom)
            painter.setPen(QPen(self._color("border"), 1, Qt.DashLine))
            painter.drawLine(0, int(mid_y), lane_w, int(mid_y))

        t_past, t_future = self._visible_window(now, lane_w, judge_x)

        # --- bar (measure) lines. #BARLINEOFF/#BARLINEON only hides the
        # visual line - the boundary itself always stays in _bar_times (and
        # therefore in _nav_points/measure navigation/the measure counter
        # below), so skipping a hidden entry here is purely cosmetic. ---
        lo_bar = bisect.bisect_left(self._bar_times, t_past)
        hi_bar = bisect.bisect_right(self._bar_times, t_future)
        hid = self._bars_hidden_from
        if hid is not None and now >= hid:
            hi_bar = lo_bar
        # チェックポイントの小節線は黄色で強調する(アンカーの代替)。
        # チェックポイントは音源時刻なので、小節の譜面時刻から OFFSET を引いて
        # 突き合わせる。
        cps = self._checkpoints
        snap = self.CHECKPOINT_SNAP
        if skinned:
            pen_bar = QPen(QColor(self.BAR_LINE_COLOR), self.BAR_LINE_WIDTH)
        else:
            pen_bar = QPen(self._color("fg_dim"), 2)
        pen_cp = QPen(self._color("checkpoint"), 3)
        # レーンの外に出る小節線はここで落とす。可視の時間窓は「譜面でいちばん
        # 遅い見かけ速度」に合わせて広く取ってあるので(_visible_window)、窓に
        # 入る小節線のほとんどはレーンの外にいる(実測: ある譜面で1フレーム
        # 1299本の候補のうち、レーンに掛かるのは 2.6本)。Qt のクリップ任せに
        # すると setPen + drawLine がその数だけ空振りして、これだけで1フレーム
        # 1ms 前後を食っていた。音符・連打が既にやっているのと同じ間引き。
        #   余白 8px は線の太さ(最大3)とアンチエイリアスのぶん。クリップ矩形は
        #   x=0..lane_w なので、そこに1画素でも掛かりうる範囲は必ず内側に入る。
        # 属性引きもループの外へ出す(1300回 x 3回引いていた)。
        bar_times = self._bar_draw_times()
        bar_speeds = self._bar_speeds
        bar_visible = self._bar_visible
        x_lo, x_hi = -8.0, lane_w + 8.0
        # 小節番号(作譜モードのときだけ)。詰まっている所では間引く —
        # ギミック区間は1画面に何百本も来るので、全部に数字を振ると読めない
        # 塊になるうえ、文字の組み立てだけでコマが落ちる。
        show_bar_nums = self._bar_numbers
        bar_num_x = -1e9
        col_num = self._color("fg_dim")
        # ペンは変わったときだけ立てる。チェックポイントは数個しかないので、
        # ほとんどの小節線は同じペンで引ける。1小節が 1px の譜面(幸福な死を:
        # 1秒に781本)では1コマ 2000本を越えるので、setPen を毎回呼ぶかどうかで
        # コマの値段が変わる。
        painter.setPen(pen_bar)
        pen_is_cp = False
        for i in range(lo_bar, hi_bar):
            if not bar_visible[i]:
                continue
            bt = bar_times[i]
            x = judge_x + (bt - now) * bar_speeds[i]
            if x < x_lo or x > x_hi:
                continue
            is_cp = False
            if cps:
                at = bt - self._offset
                for c in cps:
                    if abs(c - at) < snap:
                        is_cp = True
                        break
            if is_cp != pen_is_cp:
                painter.setPen(pen_cp if is_cp else pen_bar)
                pen_is_cp = is_cp
            painter.drawLine(int(x), band_top, int(x), band_bottom)
            # 小節番号。PeepoDrumKit のゲーム画面と同じで、線のすぐ右に出す
            # (あちらは DrawGamePreviewNumericText で BarIndex を描いている)。
            # 出すのは作譜モードのときだけ — 譜面を書いている最中は「いま
            # どの小節を見ているか」が要るが、ふだんの再生では邪魔になる。
            if show_bar_nums and x - bar_num_x >= self.BAR_NUM_MIN_GAP:
                pm_num, lift = self._bar_num_pixmap(str(i + 1), col_num)
                painter.drawPixmap(int(x) + 3, band_top + 10 - lift, pm_num)
                bar_num_x = x

        # --- judgment ring (drawn BEFORE notes/rolls so they pass over it,
        # like notes crossing the drum face in the real game). ---
        # 本家(TNDE)のキャプチャ実測: 外側の輪が半径53、内側の輪が半径35で、
        # 音符(直径52)がちょうど内側に収まる大きさ。従来は NOTE_R_BIG+5(=43)
        # と小さく、そのぶん音符が痩せて見えていた。JUDGE_RING_R を持たせて
        # おき、本家レイアウト以外でも同じ比率になるようにする。
        judge_r = self.JUDGE_RING_R
        judge_r_inner = self.JUDGE_RING_R_INNER
        if self._skin_judge_ring is not None:
            # 本家の判定円は Notes.png の左上1コマ目に入っている。しかも
            # **加算合成**で描かれている — レーンの地色に素材の値を足すと、
            # 本家キャプチャの画素と1の位まで一致する。通常のアルファ合成で
            # 描くと本家より暗い灰色の塊になってしまう。
            spr = self._skin_judge_ring
            painter.save()
            painter.setCompositionMode(QPainter.CompositionMode_Plus)
            blit_sprite(painter, int(judge_x - self.JUDGE_RING_SPRITE_CX),
                        int(mid_y - self.JUDGE_RING_SPRITE_CX), spr,
                        self._dpr, self._dev_off)
            painter.restore()
        else:
            painter.setPen(QPen(self._color("fg_bright"), 3))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(int(judge_x - judge_r), int(mid_y - judge_r),
                                judge_r * 2, judge_r * 2)
            painter.drawEllipse(int(judge_x - judge_r_inner), int(mid_y - judge_r_inner),
                                judge_r_inner * 2, judge_r_inner * 2)

        # --- GOGO judgment-ring pulse ------------------------------------
        # PeepoDrumKit pulses a flame sprite centered on the hit circle with
        # an ADSR-ish envelope (getGogoZoomAmount,
        # chart_editor_widgets_game.cpp:120-134; used at :640/:690 as the
        # Game_Lane_GogoFire sprite's scale). There is no sprite sheet here,
        # so the same envelope drives a QPainter glow ring instead: it grows
        # outward from the judgment circle and thickens, snapping bright on
        # every gogo entry and easing back to a steady hum while inside.
        # Drawn in the note "don" color, which is a saturated red in both the
        # light and dark palettes, and layered ON TOP of the flat GOGO_TINT
        # wash above (the wash is unchanged - it was explicitly requested).
        # NOTE: the lane-zoom half of getGogoZoomAmount (tAttLane) is
        # deliberately not ported - the lane's proportions are fixed.
        gogo_env = self.gogo_pulse(now)
        drew_fire = self.paint_gogo_fire(painter, now, judge_x, mid_y)
        if not drew_fire and gogo_env > 0.0:
            glow_r = int(judge_r + 4 + 11 * gogo_env)
            painter.setOpacity(0.18 + 0.55 * gogo_env)
            painter.setPen(QPen(self._color("don"), 2.0 + 5.0 * gogo_env))
            painter.drawEllipse(int(judge_x - glow_r), int(mid_y - glow_r), glow_r * 2, glow_r * 2)
            painter.setOpacity(0.30 + 0.60 * gogo_env)
            painter.setPen(QPen(self._color("don"), 3))
            painter.drawEllipse(int(judge_x - judge_r), int(mid_y - judge_r), judge_r * 2, judge_r * 2)
            painter.setOpacity(1.0)

        # --- notes, rolls, balloons and kusudama, drawn in ONE pass sorted
        # by time descending so earlier objects land on top of later ones -
        # exactly like the real game (太鼓の達人: 時間が早い音符ほど手前)。
        # Previously rolls/balloons were drawn in their own passes *before* all
        # notes, so an earlier roll that a #SCROLL let overtake a later note
        # got drawn UNDERNEATH that note ("後ろからぬかす"). Merging everything
        # into a single back-to-front pass fixes that ordering. Rolls/spans use
        # their START time as the z-key (an earlier-starting roll is in front).
        #
        # Roll head/tail are positioned INDEPENDENTLY from the on-screen speed
        # at their own time (precomputed in _rebuild_span_draw_data), so a
        # mid-span #SCROLL/#BPMCHANGE stretches the bar like the real game; the
        # cull is on the actual pixel extent (Camera.IsRangeVisibleOnLane,
        # chart_editor_widgets_game.cpp:779), not the time window.
        note_t_past = now - self.HIT_ANIM_DURATION
        if self._play_state is not None:
            # 演奏モードでは、叩かなかった音符は判定線で消えずに左へ流れ去る。
            # 飛ぶ演出の 0.25 秒だけでは足りないので、レーンの左端に出るまでの
            # ぶん(t_past)まで遡って拾う。
            note_t_past = min(note_t_past, t_past)
        lo = bisect.bisect_left(self._note_times, note_t_past)
        hi = bisect.bisect_right(self._note_times, t_future)
        rs = self.NOTE_R_SMALL
        draw_items = []
        for r_start, r_end, sp0, sp1, r, r_hits in self._roll_draw:
            x0 = judge_x + (r_start - now) * sp0
            x1 = judge_x + (r_end - now) * sp1
            if (x0 < -r and x1 < -r) or (x0 > lane_w + r and x1 > lane_w + r):
                continue
            # 叩き込み具合。区間に入る前は 0、入ってからは打数の補間
            # (上部読み出しの数字と同じ数え方)、抜けたあとは赤のまま。
            if self._play_state is not None:
                # 演奏モードでは、赤みは経過時間ではなく**叩いた手**で決まる。
                # 1打ごとに濃くなり、叩くのをやめると毎秒1.0の割合で黄色へ
                # 戻る(4打で最濃、上限1.5ぶん貯まるので手を止めても約0.5秒は
                # 最濃のまま)。時間で決めていたころは、一度も叩いていない
                # 連打まで真っ赤になっていた。
                sp = self._play_state.span_at_start(r_start)
                heat = 0.0 if sp is None else sp.color_at(now)
            elif now <= r_start:
                heat = 0.0
            elif now >= r_end or r_end <= r_start:
                heat = 1.0
            else:
                done = r_hits * (now - r_start) / (r_end - r_start)
                heat = min(1.0, done / ROLL_RED_HITS)
            draw_items.append((r_start, "roll", (x0, x1, r, r_start, r_end, heat)))
        # 風船・くす玉: 終点バーは出さず、風船ノーツ1個だけを描く。区間に入る
        # 前は右から流れてきて、区間中(now が [start,end])は判定枠に固定する。
        # 固定されている間ずっと表示されるので、いつまで残っているか分かる。
        # 割れたあとも少しだけ破片のコマを残す。
        burst = self.BALLOON_BURST_SEC if self._skin_balloon_seq is not None else 0.0
        for b_start, b_end, sp0, sp1, b_hits in self._balloon_draw:
            b_end = self._play_span_end(b_start, b_end)
            if now >= b_end + burst:
                continue
            x0 = judge_x + (b_start - now) * sp0
            if now < b_start and x0 > lane_w + rs:
                continue
            draw_items.append((b_start, "balloon", (b_start, b_end, sp0, b_hits)))
        for k_start, k_end, sp0, sp1, k_hits in self._kusudama_draw:
            k_end = self._play_span_end(k_start, k_end)
            if now >= k_end + burst:
                continue
            x0 = judge_x + (k_start - now) * sp0
            if now < k_start and x0 > lane_w + rs:
                continue
            draw_items.append((k_start, "kusudama", (k_start, k_end, sp0, k_hits)))
        # 音符もレーンの外に出るものはここで落とす。可視の時間窓は「譜面で
        # いちばん遅い見かけ速度」に合わせて広めに取ってあるので(_visible_window)、
        # 速い譜面では窓に入る音符の 6〜9 割がレーンの外にいる。Qt のクリップに
        # 任せると外の音符ぶんだけ drawPixmap と並べ替えが丸ごと無駄になる
        # (実測: ある譜面で 1フレーム 177個の候補のうち可視は 8.8個)。
        # x はここで一度だけ求め、描画側へ渡して二度計算しない。
        rb = self.NOTE_R_BIG
        st = self._play_state
        note_times, note_speeds = self._note_times, self._note_speeds
        note_draw = self._note_draw_times()
        for i in range(lo, hi):
            t = note_times[i]
            if t > now:
                x = judge_x + (note_draw[i] - now) * note_speeds[i]
                if x < -rb or x > lane_w + rb:
                    continue
                draw_items.append((t, "note", (i, x)))
            elif st is not None and st.hit_time(i) is None:
                # 演奏モード: まだ叩いていない音符は飛ばない。判定線を通り
                # 過ぎて左へ流れ去る(本家と同じ)。不可の窓を出たあとも消さ
                # ない — 消すと「間に合わなかった」のか「叩けた」のかが
                # 画面から分からなくなる。
                x = judge_x + (note_draw[i] - now) * note_speeds[i]
                if x < -rb:
                    continue
                draw_items.append((t, "note", (i, x)))
            else:
                # 叩いた後の飛んでいく音符。位置は経過時間から別に決まるので
                # ここでは落とさない(描画側で画面外なら飛ばす)。
                draw_items.append((t, "note", (i, None)))
        # Latest first -> earliest drawn last -> earliest ends up on top.
        if reveal_t is not None:
            # 開始位置より前に始まる音符/連打/風船を隠す(z キーは各要素の時刻/
            # 開始時刻なので、これで「開始位置から流れる」見え方になる)。
            draw_items = [d for d in draw_items if d[0] >= reveal_t]
        draw_items.sort(key=lambda d: d[0], reverse=True)
        sel_idx = self._sel_note_idx
        sel_boxes = [] if sel_idx else None
        for t0, kind, payload in draw_items:
            if kind == "roll":
                x0, x1, r, r_start, r_end, heat = payload
                if not self._draw_roll_sprite(painter, x0, x1, mid_y, r,
                                              r >= self.NOTE_R_BIG, heat):
                    # 素材が無いときの帯。こちらも叩き込むほど赤へ寄せる。
                    color = self._color("roll")
                    if heat > 0.0:
                        red = self._color("don")
                        color = QColor(
                            int(color.red() + (red.red() - color.red()) * heat),
                            int(color.green() + (red.green() - color.green()) * heat),
                            int(color.blue() + (red.blue() - color.blue()) * heat))
                    self._draw_roll_bar(painter, x0, x1, mid_y, r, color)
            elif kind in ("balloon", "kusudama"):
                # くす玉も風船と同じ見た目。区間に入る前は右から流れてきて、
                # 区間中(now が [start,end))は判定枠に固定し、残り打数を
                # カウントダウン表示する。終点(end)で割れる = 破裂音を鳴らして
                # 消す(描画対象からも外れている)。指定打数を叩ききれなかった
                # 場合だけ終点まで残る、という本家挙動を「等速で叩いて終点で
                # ちょうど割れる」前提で再現している。
                # 残り打数は上部読み出し(_live_top_count)に連打と同じ表記で
                # 出すので、面には数字を描かない。区間中は判定枠に固定。
                b_start, b_end, sp0, b_hits = payload
                bx = judge_x if now >= b_start else judge_x + (b_start - now) * sp0
                if self._play_state is not None:
                    # 演奏モード。ふくらみも割れる瞬間も叩いた数で決まる。
                    # まだ一度も叩いていない間は、顔つきの音符を判定枠に
                    # 留めておく(本家も、風船の絵が出るのは最初の1打から)。
                    sp = self._play_state.span_at_start(b_start)
                    if self._skin_balloon_seq is not None:
                        view = self._play_balloon_view(now)
                        if view is not None:
                            if self._hide_balloon_sprite:
                                continue
                            self._draw_balloon_sprite(painter, judge_x, mid_y,
                                                      view[0])
                            continue
                    # 絵を出さないのは「まだ叩いていない」ときだけ。割れた
                    # あとや、叩ききれずに終点を過ぎたあとは何も描かない
                    # (描くと割れた風船が顔の音符に戻って見える)。
                    if (sp is not None and not sp.begun
                            and now < self._play_span_end(b_start, b_end)):
                        self._draw_balloon_note(painter, bx, mid_y)
                    continue
                if self._skin_balloon_seq is not None and now >= b_start:
                    # 叩いている間は本家素材に差し替える。残り打数が減るほど
                    # 膨らみ、割れると破片のコマになる。流れてくる間は顔つきの
                    # 音符のままなので、絵が変わるのは判定枠に着いた一度だけ。
                    # 本家レイアウトでは、風船はどんちゃんより手前に出す。
                    # レーンに描くとどんちゃん(レーンより手前の板)に隠れるので、
                    # そちらの板で描いてもらう(balloon_sprite_state を見る)。
                    if self._hide_balloon_sprite:
                        continue
                    f = self.balloon_sprite_frame(now)
                    if f is None:
                        continue
                    self._draw_balloon_sprite(painter, judge_x, mid_y, f)
                else:
                    self._draw_balloon_note(painter, bx, mid_y)
            else:  # note - approach, then fly off after crossing the line.
                i, pre_x = payload
                t = self._note_times[i]
                c = self._note_chars[i]
                big = c in NOTE_BIG
                r = self.NOTE_R_BIG if big else self.NOTE_R_SMALL
                if pre_x is None:
                    # 本家レイアウトでは、叩いた音符は判定線から魂ゲージまで
                    # 一続きに飛ぶ。その飛行は画面側(game_screen.py)がレーンの
                    # 外まで描くので、こちらでは二重に出さない。
                    if self._hide_hit_fly:
                        continue
                    # 演奏モードでは「叩いた時刻」から飛ぶ。音符の時刻から
                    # 数えると、可で叩いたときに飛びかけの位置から出てしまう。
                    ht = st.hit_time(i) if st is not None else None
                    if ht is not None and st.judge_of(i) == "bad":
                        continue        # 不可で叩いた音符は飛ばずに消える
                    elapsed = now - (t if ht is None else ht)
                    dx, dy = self.hit_fly_offset(elapsed)
                    x = judge_x + dx
                    y = mid_y + dy   # path y is world-space (down positive), same as Qt
                    if y + r < band_top or y - r > band_bottom or x - r > lane_w:
                        continue
                    progress = elapsed / self.HIT_ANIM_DURATION
                    if progress > 1.0:
                        progress = 1.0
                    dim = self.ARRANGE_DIM if i in self._added_notes else 1.0
                    painter.setOpacity(max(0.0, 1.0 - progress) * dim)
                    self._draw_note(painter, x, y, max(1, int(r * (1.0 - 0.25 * progress))), c, big)
                    painter.setOpacity(1.0)
                elif i in self._added_notes:
                    # アレンジで足した音符。薄くして、本家の音符と見分ける。
                    painter.setOpacity(self.ARRANGE_DIM)
                    self._draw_note(painter, pre_x, mid_y, r, c, big)
                    painter.setOpacity(1.0)
                else:
                    self._draw_note(painter, pre_x, mid_y, r, c, big)
                if sel_boxes is not None and pre_x is not None and i in sel_idx:
                    sel_boxes.append((pre_x, r, i))
        if sel_boxes:
            self._draw_selected_notes(painter, sel_boxes, mid_y)

        # --- 叩いた瞬間の判定エフェクト (本家風) --------------------------
        # 直近ヒット音符からの経過時間だけで、判定枠から広がるしぶきと「良」の
        # ポップを描く。判定枠のすぐ上・レーンクリップ内なので他の演出の上に
        # 重なって出る。再生モードは全ノーツ自動ヒットのため判定は常に「良」。
        # 演奏モードでは、叩いて入ったときだけ出す(見送りと不可では出さない)。
        hit = self._splash_hit(now) if st is not None else self._recent_hit(now)
        if hit is not None and (reveal_t is None or (now - hit[0]) >= reveal_t):
            h_elapsed, h_char, _h_combo = hit
            h_big = h_char in NOTE_BIG
            h_base = self.NOTE_R_BIG if h_big else self.NOTE_R_SMALL
            # ヒットしぶき: 判定枠から外へ広がって消える閃光リング + 内側フラッシュ。
            # これは本家の火花(HitExplosion.png)が無いときの代用なので、
            # 素材があるときは描かない — 二重に出て濁って見えるため。
            if self._skin_explosion is None and 0.0 <= h_elapsed < self.HIT_BURST_DURATION:
                bp = h_elapsed / self.HIT_BURST_DURATION      # 0..1
                ring_r = int(h_base + 6 + 34 * bp)
                painter.setBrush(Qt.NoBrush)
                painter.setOpacity(max(0.0, 0.6 * (1.0 - bp)))
                painter.setPen(QPen(self._color("fg_bright"), 3))
                painter.drawEllipse(int(judge_x - ring_r), int(mid_y - ring_r), ring_r * 2, ring_r * 2)
                flash_r = int(judge_r_inner * (1.0 - 0.35 * bp))
                painter.setOpacity(max(0.0, 0.5 * (1.0 - bp)))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(self._color("fg_bright")))
                painter.drawEllipse(int(judge_x - flash_r), int(mid_y - flash_r), flash_r * 2, flash_r * 2)
                painter.setOpacity(1.0)
            # 判定文字「良」: 判定枠の上にポップし、上へ昇りながらフェード。
            # 上マージンへはみ出すので、この文字だけレーンクリップを一時解除して
            # 描き(本家でも判定文字はレーン枠の上に出る)、直後にクリップを戻す。
            # 本家レイアウトでは判定文字は画面側(game_screen.py)がレーンの上へ
            # 重ねて描く。ここで描くとレーン上端で切れて下端だけ残ってしまう。
            if not self._hide_lane_combo and 0.0 <= h_elapsed < self.JUDGE_POP_DURATION:
                jp = h_elapsed / self.JUDGE_POP_DURATION      # 0..1
                rise = 13.0 * (1.0 - (1.0 - jp) ** 2)         # ease-out で上昇(控えめ)
                painter.setClipRect(self.rect())
                painter.setOpacity(max(0.0, 1.0 - jp))
                if self._skin_judge_good is not None:
                    spr = self._skin_judge_good
                    jy = int(mid_y - judge_r - 6 - rise - spr.height())
                    painter.drawPixmap(int(judge_x - spr.width() / 2), jy, spr)
                else:
                    painter.setPen(JUDGE_GOOD)
                    painter.setFont(self._font(20, True))
                    jy = int(mid_y - judge_r - 8 - rise)
                    painter.drawText(int(judge_x - 40), jy, 80, 26, Qt.AlignCenter, "良")
                painter.setOpacity(1.0)
                painter.setClipRect(0, band_top, lane_w, band_h)

        # --- combo readout, covering the lane left of the judgment line
        # (like the real game's score/combo panel). A small gap separates
        # it from the judgment ring - safe now that passed notes fly off
        # instead of lingering there, so there's nothing left to flicker in
        # that gap - and it's inset from the widget's own left edge so it
        # reads as a floating card rather than edge-to-edge. The combo
        # itself is just "how many notes have a time <= now", which comes
        # straight out of the same bisect index already used to pick which
        # notes are visible, so it counts up live during playback and
        # re-syncs instantly on seeks without any extra state.
        #
        # Course/level moved below the lane (see the info bar under the
        # widget), so this panel is combo-only now.
        # 本家レイアウト(game_screen.py)ではコンボは左パネルの太鼓の上に出す
        # ので、レーンの中には描かない。単体表示のときだけ従来どおり出す。
        # 打音表記帯はコンボ表示の有無に関係なく描くので、ここで return しては
        # いけない(以前は return していて、本家レイアウトのときだけ帯が丸ごと
        # 消えていた)。コンボのパネルだけを飛ばす。
        if not self._hide_lane_combo:
            combo = bisect.bisect_right(self._note_times, now)
            panel_right = max(self.PANEL_INSET + 80, judge_x - judge_r - self.PANEL_GAP)
            panel_x = self.PANEL_INSET
            panel_w = panel_right - panel_x
            painter.setPen(QPen(self._color("accent"), 2))
            painter.setBrush(QBrush(self._color("surface")))
            painter.drawRect(int(panel_x), band_top, int(panel_w), band_h)

            painter.setPen(self._color("fg_dim"))
            painter.setFont(self._font(9))
            painter.drawText(int(panel_x), band_top + 6, int(panel_w), 18, Qt.AlignCenter, "コンボ")
            # コンボ数字はヒットのたびにポップ(拡大→等倍)する。直近ヒットからの
            # 経過で倍率を出すステートレス方式なので、シークでも余計な状態を持たない。
            pop = 1.0
            if combo > 0:
                ce = now - self._note_times[combo - 1]
                if 0.0 <= ce < self.COMBO_POP_DURATION:
                    pop = 1.0 + 0.14 * (1.0 - ce / self.COMBO_POP_DURATION)
            num_h = band_h - 28
            num_cx = panel_x + panel_w / 2.0
            num_cy = band_top + 24 + num_h / 2.0
            painter.setPen(self._color("fg_bright"))
            painter.setFont(self._font(22, True))
            if pop > 1.0:
                painter.save()
                painter.translate(num_cx, num_cy)
                painter.scale(pop, pop)
                painter.drawText(int(-panel_w / 2.0), int(-num_h / 2.0), int(panel_w), int(num_h),
                                 Qt.AlignCenter, str(combo))
                painter.restore()
            else:
                painter.drawText(int(panel_x), band_top + 24, int(panel_w), num_h,
                                 Qt.AlignCenter, str(combo))

        painter.setClipRect(self.rect())

        # --- 打音表記 (automatic SE text) -------------------------------
        # A footer strip inside the lane box, mirroring PeepoDrumKit's
        # GameLaneSlice.Footer: each syllable sits horizontally on its note's
        # x but vertically below the note band, so it never covers the note
        # art and never has to fight the red/blue fills for contrast in
        # either theme (it is drawn on `surface`, the same background the
        # notes themselves are drawn on, in the note's own don/ka color).
        # The strip costs height only while se_text_enabled is on - toggling
        # it re-fixes the widget height (see set_se_text_enabled) and the
        # containing window re-fits, rather than the window permanently
        # carrying 26 px of empty strip.
        if self._se_text_enabled:
            # ここまでは音符帯にクリップしたままなので、帯の地を描く前に
            # 打音表記帯の範囲へ切り替える(そうしないと丸ごと切り落とされる)。
            painter.setClipRect(0, band_bottom, lane_w, footer_h)
            # 打音表記帯の地。こちらもスキン素材があれば使う。
            _sub_a = (self._rec_lane_opacity if self._rec_passthrough
                      else 1.0)
            if _sub_a < 0.999:
                painter.setOpacity(_sub_a)
            if self._skin_lane_sub is not None:
                # 素材の高さ(26px)ぶんぴったり敷く。1px 空けると譜面レーンとの
                # 間に隙間の線が出て、本家の「地続き」の見え方にならない。
                blit_fitted(painter, 0, band_bottom, lane_w, footer_h,
                            self._skin_lane_sub, self._dpr, self._dev_off)
            else:
                painter.fillRect(0, band_bottom + 1, lane_w, footer_h - 1, self._color("surface"))
                painter.setPen(QPen(self._color("border"), 2))
                painter.drawLine(0, footer_bottom, lane_w, footer_bottom)
                painter.drawLine(lane_w, band_bottom, lane_w, footer_bottom)
            if _sub_a < 0.999:
                painter.setOpacity(1.0)
        if self._se_text_enabled and (self._note_se or self._span_se):
            painter.setClipRect(0, band_bottom, lane_w, footer_h)
            # 音符の色には合わせない。本家素材の帯(灰色)のときは本家と同じ白。
            # 素材が無いときはテーマの中立色(fg)。
            # 判定枠に重なって叩いた瞬間(t <= now)にラベルは消す - 通り過ぎた
            # 音符には SE 文字を残さない。
            painter.setPen(QColor("#ffffff") if self._skin_lane_sub is not None
                           else self._color("fg"))
            fy = int(band_bottom + footer_h / 2.0)
            # 事前スケール済みスプライトの貼り付け y(帯の上下中央)。ループ内で
            # 毎回計算しないよう1回だけ求める。
            _sh = footer_h * self.SE_SPRITE_SCALE
            se_y = band_bottom + (footer_h - _sh) / 2.0
            _st = self._play_state
            for i in range(hi - 1, lo - 1, -1):
                t = note_times[i]
                if t <= now and (_st is None or _st.hit_time(i) is not None):
                    # 叩いた(オートも)音符の文字は判定で消す。演奏モードで
                    # 叩かずに流れていく音符は、音符といっしょに文字も流す。
                    continue
                if reveal_t is not None and t < reveal_t:
                    continue   # リード再生中は開始位置より前の SE 表記も隠す
                label = self._note_se[i]
                if not label:
                    continue
                c = self._note_chars[i]
                big = c in NOTE_BIG
                x = judge_x + (note_draw[i] - now) * note_speeds[i]
                # 音符と同じ理由でレーンの外は描かない(上の draw_items の説明)。
                # 文字は音符より小さいので、音符の半径ぶん見ておけば足りる。
                if x < -rb or x > lane_w + rb:
                    continue
                spr = self._se_scaled(label, big, footer_h)
                if spr is not None:
                    # 帯の高さは固定なので倍率も定数。以前は音符1つごとに
                    # QRectF->QRectF の変倍 blit をしていた(可視音符ぶん毎フレーム)。
                    # 事前に縮小したものを等倍で貼るだけにする。
                    # 位置は小数のまま(サブピクセル)。整数へ丸めるとスクロール中に
                    # 文字がカクつき、元の見た目と変わってしまう。拡大縮小だけを
                    # 事前に済ませ、貼る位置の滑らかさは元のままにする。
                    painter.drawPixmap(
                        QPointF(x - spr.deviceIndependentSize().width() / 2.0,
                                self._se_draw_y(label, big, footer_h, se_y)), spr)
                    continue
                size = self.SE_FONT_SIZE_BIG if big else self.SE_FONT_SIZE_SMALL
                st = self._se_static_text(label, size)
                painter.setFont(self._font(size, True))
                sz = st.size()
                painter.drawStaticText(int(x - sz.width() / 2.0),
                                       int(self._se_text_top(fy, size)), st)
            # 連打・風船・くす玉。音符と同じで、判定枠を通り過ぎたら消す。
            # 数が少ないので音符のような二分探索はせず素直に舐める。
            for t0, t1, label, big, bpm, scroll in self._span_se:
                # 連打は**区間が終わるまで**出す。頭が判定線を通った時点で
                # 消していたので、叩いている最中に「連打ーーっ‼」が丸ごと
                # 消えていた。連打の表記は頭から尾まで伸びる帯なので、
                # 頭が通り過ぎても尾が残っているうちは出しておく。
                # 風船・くす玉は1語を頭の位置に置くだけなので、通り過ぎたら
                # 消す(左へ流れていくだけになり、残す意味が無い)。
                if (t1 if label == "れんだ" else t0) <= now:
                    continue
                if reveal_t is not None and t0 < reveal_t:
                    continue
                spd = self._speed(bpm, scroll)
                x0 = judge_x + (t0 - now) * spd
                x1 = judge_x + (t1 - now) * spd
                if max(x0, x1) < -rb or min(x0, x1) > lane_w + rb:
                    continue
                if label == "れんだ":
                    self._draw_roll_se(painter, x0, x1, big, se_y, fy, footer_h)
                    continue
                spr = self._se_scaled(label, big, footer_h)
                if spr is not None:
                    painter.drawPixmap(
                        QPointF(x0 - spr.deviceIndependentSize().width() / 2.0,
                                self._se_draw_y(label, big, footer_h, se_y)), spr)
                    continue
                size = self.SE_FONT_SIZE_BIG if big else self.SE_FONT_SIZE_SMALL
                st = self._se_static_text(label, size)
                painter.setFont(self._font(size, True))
                sz = st.size()
                painter.drawStaticText(int(x0 - sz.width() / 2.0),
                                       int(self._se_text_top(fy, size)), st)
            painter.setClipRect(self.rect())

        # 判定枠の演出(ゴーゴーの炎・叩いた火花)の、**打音表記帯にかかるぶん**。
        # どちらもレーンより大きい絵で、下へ 20px ほどはみ出す。帯はここまでで
        # 上塗りされるので、音符帯へ描いた1回目ではその部分が隠れてしまう。
        #
        # **順番は変わらない。** 音符は音符帯にクリップされていて帯の範囲には
        # 来ないので、ここで描き足しても「音符が火花の上」という前後関係は
        # そのまま。帯の外(レーンウィジェットの外)へ出るぶんは、画面側の
        # draw_judge_effects_back が背景の上に描く。
        if footer_h > 0:
            painter.save()
            painter.setClipRect(0, band_bottom, lane_w, footer_h)
            self.paint_gogo_fire(painter, now, judge_x, mid_y)
            self._draw_hit_explosion(painter, now, judge_x, mid_y)
            painter.restore()

        # Current measure / total measures ("15/90"), below the judgment
        # ring in the bottom margin - same bisect-over-bar_times approach as
        # seek_relative_measure, so "current measure" always agrees with
        # what PgUp/PgDn/wheel navigation would jump from.
        # 下マージンが無いレイアウト(本家画面)では画面外なので、f文字列と
        # drawText ごと省く。
        if self.BOTTOM_MARGIN > 0:
            if self._bar_times:
                measure_idx = min(len(self._bar_times), bisect.bisect_right(self._bar_times, now))
                measure_text = f"{measure_idx}/{len(self._bar_times)}"
            else:
                measure_text = "-"
            painter.setPen(self._color("fg_dim"))
            painter.setFont(self._font(12, True))
            box_w = 160
            painter.drawText(int(judge_x - box_w / 2), footer_bottom + 2, box_w,
                             self.BOTTOM_MARGIN - 4, Qt.AlignCenter, measure_text)

        # Focus indicator: matches the accent-colored :focus border the QSS
        # theme already gives the text editor (QPlainTextEdit:focus), so
        # whichever of the two panes has keyboard focus - and therefore
        # receives Space/Q/PgUp/PgDn - is visually obvious at a glance.
        # 本家レイアウトでは出さない(本家に無いものなので)。単体のレーン
        # 表示のときだけ、どちらのペインがキー入力を受けるかの目印として残す。
        if self.hasFocus() and not self._hide_lane_combo:
            pen = QPen(self._color("accent"), 3)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(1, 1, w - 2, h - 2)

        # 音源を読み込んでいるあいだは再生できないので、レーンにそう出す。
        # 譜面の上に暗幕を敷いてから字を置く(下に音符が透けていると、
        # 動いていないのか読み込み中なのか分からない)。
        if self._loading:
            painter.setClipRect(0, band_top, lane_w, band_h)
            painter.fillRect(0, band_top, int(lane_w), band_h, QColor(0, 0, 0, 170))
            painter.setPen(QColor(0, 0, 0, 200))
            painter.setFont(self._loading_font())
            painter.drawText(2, band_top + 2, int(lane_w), band_h,
                             Qt.AlignCenter, self.LOADING_TEXT)
            painter.setPen(QColor(255, 255, 255))
            painter.drawText(0, band_top, int(lane_w), band_h,
                             Qt.AlignCenter, self.LOADING_TEXT)
            painter.setClipRect(self.rect())
