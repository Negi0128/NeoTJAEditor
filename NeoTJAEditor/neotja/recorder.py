"""プレビューの再生画面(ゲーム画面)を動画ファイルとして書き出す。

画面をリアルタイムに録画するのではなく、**1コマずつ時刻を与えて描き直す**。
音声も同じ時間軸でオフライン合成するので、

  - 描画が何ms かかろうと映像は必ず一定fpsで揃う(コマ落ちが起きない)
  - 映像フレーム i と音声サンプルが同じ仮想時計から出るので、原理的に
    音ズレ(ドリフト)が起きない
  - 実時間より速く書き出せる(実測: 3分の譜面で 30秒程度)

仕組み:
  1) 曲を ffmpeg でデコードして PCM に(imageio-ffmpeg 同梱の exe を使うので
     追加インストールは不要)
  2) MixerCore に曲+打音を渡し、デバイス無しで render() を回して音声を作る
     (MixerCore はもともと Qt・sounddevice に依存しない純粋ミキサー)
  3) ChartPreviewWidget を画面外に1つ用意し、begin_offline_render() で
     「外から与えた時刻で描く」モードにして、フレームごとに QImage へ描く
  4) 生フレームを ffmpeg の標準入力へ流し込み、音声と多重化して mp4 に

中間ファイル(PNG の山)は作らない。音声だけ一時ファイルを1つ使う。
"""

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from neotja.audio_engine import ensure_don_wav, ensure_ka_wav
from neotja.mixer_engine import MixerCore, _load_sfx, _load_sfx_or_none

SAMPLE_RATE = 48000
# ffmpeg へ渡すブロック長。音声合成の粒度で、大きすぎても速くならない。
_AUDIO_BLOCK = 4096

# 出力の入れ物。譜面レーンは 908x212 前後の横長なので、上下に余白を付けて
# 一般的な動画サイズに収める(はみ出さないよう縮小してから中央寄せ)。
CANVAS_PRESETS = {
    "native": None,          # レーンそのままの大きさ
    "720p": (1280, 720),
    "1080p": (1920, 1080),
}


#: Windows で名前に使えない字。動画タイトルをそのままファイル名にするので
#: ここで "_" に置き換える(曲名に ":" や "?" が入っているのはよくある)。
_BAD_NAME_CHARS = '\\/:*?"<>|'
#: Windows が名前として受け付けない予約語(拡張子を付けても駄目)。
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {
    f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


def safe_file_stem(text, fallback="video"):
    """動画タイトルを、拡張子の前の名前として使える形にする。

    使えない字と制御文字は "_"、末尾の "." と空白は落とす(Windows は
    黙って削るので、付けたままだと思った名前と違うファイルになる)。
    CON などの予約語は後ろに "_" を足して避ける。空になったら fallback。"""
    s = "".join("_" if (c in _BAD_NAME_CHARS or ord(c) < 32) else c
                for c in str(text or ""))
    s = s.strip().rstrip(". ")
    if not s:
        s = str(fallback or "video")
    if s.split(".")[0].upper() in _RESERVED_NAMES:
        s += "_"
    return s


def part_path(out_path):
    """書き出している最中だけ使う名前。保存先と同じフォルダに作る。

    最初から保存先の名前へ書くと、上書きのときに元の動画が始めた瞬間に
    壊れ、中止や失敗で丸ごと消えていた(2026-12-20)。同じフォルダなのは、
    仕上げの入れ替えを名前の付け替えだけで済ませるため。"""
    ext = os.path.splitext(out_path)[1] or ".mp4"
    return os.path.join(os.path.dirname(out_path),
                        "書き出し中_" + uuid.uuid4().hex[:8] + ext)


def _free_name(path):
    """「名前 (2).mp4」のように、まだ無い名前を返す。"""
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists("%s (%d)%s" % (root, n, ext)):
        n += 1
    return "%s (%d)%s" % (root, n, ext)


def _put_in_place(part, out_path):
    """出来上がった part を保存先の名前にする。戻りは実際の道。

    元の動画を再生ソフトで開いていると Windows では入れ替えられない。
    長い書き出しを捨てるわけにはいかないので、少し待ってもだめなら
    「名前 (2).mp4」で残す。"""
    for wait in (0.0, 0.2, 0.5, 1.0):
        time.sleep(wait)
        try:
            os.replace(part, out_path)
            return out_path
        except OSError:
            pass
    other = _free_name(out_path)
    try:
        os.replace(part, other)
    except OSError as e:
        raise RecordingError(
            "保存先の名前にできませんでした。動画は次の名前で残っています:\n"
            "%s\n%s" % (part, e)) from e
    return other


def check_video(path, want_sec):
    """出来上がった動画を確かめる。おかしければ理由、よければ ""。

    映像と音声が入っていて、長さが足りているか。頭の情報だけ見るので
    一瞬で終わる。"""
    try:
        if os.path.getsize(path) <= 0:
            return "動画の中身が空です"
    except OSError:
        return "動画のファイルができていません"
    try:
        p = subprocess.run([_ffmpeg_exe(), "-nostdin", "-i", path],
                           capture_output=True, **_no_window())
    except OSError:
        return ""                  # 調べられないだけ。動画は捨てない
    text = (p.stderr or b"").decode("utf-8", "replace")
    if not re.search(r"Stream #.*Video:", text):
        return "映像が入っていません"
    if not re.search(r"Stream #.*Audio:", text):
        return "音声が入っていません"
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    if not m:
        return "動画の長さが読めません"
    sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    if sec < want_sec - 1.0:
        return "動画が途中で切れています(%.1f 秒 / %.1f 秒)" % (sec, want_sec)
    return ""


#: 動画の大きさの見積もり(1画素1コマあたりのビット数)。実測は背景なしで
#: 0.07、動画の背景で 0.13(crf 18・veryfast、2026-12-20)。動きの激しい
#: 背景でも足りるよう、倍ほどに取ってある。
_SIZE_BPP = 0.14
_SIZE_BPP_BG = 0.30
#: これだけは必ず空けておく(バイト)。
_SPACE_MARGIN = 100 * 1024 * 1024


def space_shortage(out_path, seconds, fps, canvas="720p", background=None):
    """空き容量が足りなさそうなら [(ドライブ, 要る量, 空き)]。足りれば []。

    動画の保存先と、音声の一時ファイルを置く場所を見る。同じドライブなら
    足して比べる。上書きでも、元の動画は終わるまで残るので引かない。"""
    w, h = CANVAS_PRESETS.get(canvas) or (1280, 720)
    bg = as_background(background)
    bpp = _SIZE_BPP_BG if (bg and not bg.is_image) else _SIZE_BPP
    seconds = max(0.0, float(seconds))
    video = w * h * fps * seconds * bpp / 8.0
    audio = SAMPLE_RATE * 8.0 * seconds
    need = {}
    for folder, size in ((os.path.dirname(os.path.abspath(out_path)), video),
                         (tempfile.gettempdir(), audio)):
        drive = os.path.splitdrive(folder)[0] or folder
        old = need.get(drive.upper())
        need[drive.upper()] = (folder, size + (old[1] if old else 0.0))
    out = []
    for drive, (folder, size) in need.items():
        try:
            free = shutil.disk_usage(folder).free
        except OSError:
            continue               # 調べられない場所は止めない
        if free < size + _SPACE_MARGIN:
            out.append((drive, int(size + _SPACE_MARGIN), free))
    return out


def probe_song_seconds(path: str) -> float:
    """曲の長さ(秒)を ffmpeg に聞く。分からなければ 0.0。

    プレビュー側の duration は音源の読み込みが終わるまで 0 のことがあり、
    それをそのまま範囲指定の上限にすると「何も選べない」状態になる。
    ここは全部デコードせずヘッダだけ見るので一瞬で返る。"""
    if not path or not os.path.exists(path):
        return 0.0
    try:
        p = subprocess.run([_ffmpeg_exe(), "-i", path], capture_output=True, **_no_window())
    except OSError:
        return 0.0
    for line in (p.stderr or b"").decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line.startswith("Duration:"):
            continue
        stamp = line.split("Duration:", 1)[1].split(",")[0].strip()
        try:
            hh, mm, ss = stamp.split(":")
            return int(hh) * 3600 + int(mm) * 60 + float(ss)
        except ValueError:
            return 0.0
    return 0.0


def chart_end_seconds(preview_data, offset, fallback=0.0):
    """譜面の終わり(=最終小節が終わる時刻)を音源時刻で返す。

    bar_times は小節の**開始**時刻しか持っていないので、最後の小節線の BPM と
    その時点の #MEASURE から 1 小節の長さ(240/BPM × 拍子)を足して求める。

    これを録画の終わりに使う。音源は譜面が終わったあとも鳴っていることが多く
    (フェードアウトや後奏)、そこまで録ると何も起きない映像が延々と続く。
    求められないときは fallback(ふつうは曲の長さ)を返す。"""
    bars = (preview_data or {}).get("bar_times") or []
    if not bars:
        return fallback
    try:
        last_t = float(bars[-1][0])
        bpm = float(bars[-1][1]) if len(bars[-1]) > 1 and bars[-1][1] else 0.0
    except (TypeError, ValueError, IndexError):
        return fallback
    if bpm <= 0:
        return fallback
    num, den = 4.0, 4.0
    for entry in ((preview_data or {}).get("measure_changes") or []):
        try:
            t, n, d = float(entry[0]), float(entry[1]), float(entry[2])
        except (TypeError, ValueError, IndexError):
            continue
        if t <= last_t + 1e-6 and d:
            num, den = n, d
    bar_len = (240.0 / bpm) * (num / den) if den else (240.0 / bpm)
    return max(0.0, last_t + bar_len - float(offset))


def base_bpm(preview_data):
    """譜面の基本BPM。ヘッダの BPM: を使い、無ければ譜面の頭の BPM、
    それも無ければ 120。"""
    data = preview_data or {}
    try:
        v = float(data.get("header_bpm") or 0.0)
    except (TypeError, ValueError):
        v = 0.0
    if v > 0:
        return v
    bars = data.get("bar_times") or []
    try:
        v = float(bars[0][1]) if bars and len(bars[0]) > 1 else 0.0
    except (TypeError, ValueError, IndexError):
        v = 0.0
    return v if v > 0 else 120.0


def record_tail_seconds(preview_data):
    """曲全体を録るとき、最後の小節のあとへ足す余白(秒)。基本BPMの
    4/4 拍子 1 小節ぶん(240 / BPM)。途中の #BPMCHANGE や #MEASURE は見ない。"""
    return 240.0 / base_bpm(preview_data)


def full_record_end(preview_data, offset, song_seconds):
    """曲全体を録るときの終わり(音源時刻)。

    利用者の指定 2026-11-15: 最後の小節が終わってから、基本BPM(ヘッダの
    BPM:)で 1 小節ぶん(240 / BPM 秒)を余白として足したところで終わる。

    音源の長さでは延ばさない。曲のほうが長ければ(後奏など)そこで切れる。
    譜面のほうが長い(音源が途中で切れている等)ときは、曲が終わったあとは
    無音で画面はそのまま流れる(prepare_recording が音源の後ろへ無音を
    継ぎ足す)。譜面の終わりが求められない(小節が無い)ときだけ、音源の
    長さを譜面の終わりの代わりに使う。"""
    song = max(0.0, float(song_seconds or 0.0))
    chart = chart_end_seconds(preview_data, offset, fallback=song)
    return max(0.0, chart) + record_tail_seconds(preview_data)


#: 曲の終わりの演出を最後まで見せるのに要る長さ(秒、演出の頭から)。
#: 録画(オート)で出るドンダフルコンボの声(TNDE の Donda Full Combo.ogg)が
#: 7.5秒あるので、それが鳴り終わるまで。
END_EFFECT_RECORD_SEC = 7.6


def end_effect_start(preview_data, offset, anchor="bar"):
    """曲の終わりの演出が始まる音源時刻。打つものが無ければ None。

    ゲーム画面(GameScreen._song_end_time)と同じ決まり: 最後の音符・連打の
    終わり・風船とくす玉が割れる時刻のいちばん遅いところから START_DELAY 後。
    録画のダイアログを開いた時点ではまだ画面が無いので、譜面データから求める。

    anchor が "bar"(既定)なら、最終小節が終わる時刻(打つものがそれより
    後ろまで伸びていればそちら)。"note" なら上の「最後の打つものから
    START_DELAY 後」。GameScreen._end_effect_time と同じ決まり。"""
    from neotja import end_effect
    from neotja.tja_analyzer import balloon_pop_spans, balloon_speed_of
    data = preview_data or {}
    ends = []
    for n in data.get("notes") or ():
        try:
            ends.append(float(n[0]))
        except (TypeError, ValueError, IndexError):
            pass
    speed = max(1.0, balloon_speed_of(data))
    spans = list(data.get("rolls") or ())
    for key in ("balloons", "kusudamas"):
        spans += balloon_pop_spans(data.get(key) or [], speed)
    for sp in spans:
        try:
            ends.append(float(sp[1]))
        except (TypeError, ValueError, IndexError):
            pass
    if not ends:
        return None
    return end_effect_time(max(ends), chart_end_seconds(data, 0.0, fallback=None),
                           anchor) - float(offset)


def end_effect_time(last_hit, chart_end, anchor="bar"):
    """曲の終わりの演出が始まる譜面時刻。

    last_hit は最後の打つもの(音符・連打の終わり・風船が割れる時刻)。
    "bar": 最終小節の終わり(chart_end)。それより打つものが後ろなら打つもの。
    "note": 最後の打つものから START_DELAY 後(TNDE の録画で測った間)。
    chart_end が分からないときは "note" と同じ。"""
    from neotja import end_effect
    if anchor != "note" and chart_end is not None:
        return max(float(chart_end), float(last_hit))
    return float(last_hit) + end_effect.START_DELAY


def end_effect_available():
    """手元のスキンに演出(ドンダフルコンボ)の絵があるか。無ければ演出は出ない。"""
    from neotja import end_effect
    from neotja import settings as settings_mod
    base = str(settings_mod.skin_dir())
    return all(os.path.isfile(os.path.join(base, end_effect.ART[k]))
               for k in ("gold", "bachi", "text"))


def make_offline_widget(preview_data, offset, se_text_enabled=True):
    """録画専用の画面を1つ、画面外に組み立てる。

    返すのは本家レイアウトの GameScreenWidget(1280x720)。中にレーンが
    入っていて、スコア・コンボ・太鼓・魂ゲージ・判定文字もそのまま乗る。
    時刻の出し入れ(begin_offline_render / set_render_time /
    end_offline_render)は画面側がレーンへ流してくれるので、録画側の手順は
    レーン1枚を録っていたときと変わらない。

    利用者が今見ているウィジェットを使い回さないのは、録画中に表示が
    書き換わってしまうため(録画は再生位置を勝手に動かす)。"""
    from neotja.chart_preview_widget import ChartPreviewWidget
    from neotja.game_screen import GameScreenWidget

    data = preview_data or {}
    cp = ChartPreviewWidget()
    cp.set_se_text_enabled(bool(se_text_enabled))
    cp.set_preview_data(data)
    cp.set_offset(offset)
    gs = GameScreenWidget(cp, compact=False)
    gs.set_chart(data, data.get("course_key"))
    return gs


def make_offline_multi_widget(previews, offset, se_text_enabled=True):
    """同時再生(難易度を縦に並べた画面)を録画用に、画面外へ組み立てる。

    previews は難易度ごとの preview_data を並べ順で並べたもの(2〜5個)。
    返すのは 1280x720 の MultiBandScreen で、時刻の出し入れ
    (begin_offline_render / set_render_time / end_offline_render)は
    GameScreenWidget と同じ約束なので、録画側の手順は1本のときと変わらない。

    画面に出ている窓を使い回さないのは通常の録画と同じ理由
    (make_offline_widget の説明を参照)。"""
    from neotja.multi_screen import MultiBandScreen, make_band_screen

    screens = [make_band_screen(d, offset, se_text_enabled)
               for d in (previews or []) if d]
    return MultiBandScreen(screens)


class _WaveRecordScreen(QWidget):
    """音声波形モードの見た目そのままで録画するための画面。

    上半分(1280x360)は compact のゲーム画面、下半分は音声波形モードの下画面
    (波形・譜面・命令の3段)。画面で見ているものと同じ構成にしてある。

    **画面のウィジェットを使い回さない**のは通常の録画と同じ理由で、書き出しは
    再生位置を勝手に動かすため(make_offline_widget の説明を参照)。

    高さを 720 にしているのは、実際の窓(692)と数十 px しか違わないうえ、
    720p の入れ物にぴったり収まって余白の付け足しが要らないため。差の 28px は
    波形の下の何も描かない場所に足されるだけなので見た目は変わらない。

    「合成」「OFFSET調整」ボタンは出さない。あれは触るためのものであって
    録りたい中身(波形・譜面・命令)ではない。
    """

    #: 上のゲーム画面。1280x360(compact)。
    GAME_H = 360
    #: 下画面での波形の位置と大きさ。画面(preview_dock._build_wave_page)の
    #: 余白 10/8 をそのまま写したもの。
    WAVE_RECT = (10, GAME_H + 8, 1260, 170)
    #: 背景。下画面の何も描かない場所を塗る色で、ffmpeg 側の余白と同じ。
    BG = "#0d1117"

    def __init__(self, game_screen, waveform, parent=None):
        super().__init__(parent)
        self.setFixedSize(1280, 720)
        self.setStyleSheet("background-color: %s;" % self.BG)
        self.game = game_screen
        self.game.setParent(self)
        self.game.setGeometry(0, 0, 1280, self.GAME_H)
        self.wave = waveform
        self.wave.setParent(self)
        self.wave.setGeometry(*self.WAVE_RECT)

    # ---- オフライン描画。GameScreenWidget と同じ約束 ----
    def begin_offline_render(self):
        self.game.begin_offline_render()

    def set_render_time(self, seconds):
        # 上のレーンと下の波形へ**同じ時刻**を配る。画面では
        # preview_dock._on_preview_frame が同じことをしている。
        self.game.set_render_time(seconds)
        # set_position ではなく smooth のほう。あちらは 30fps に間引く仕掛けが
        # 入っていて、1コマずつ時刻を与える書き出しとは相性が悪い。画面の
        # 音声波形モードも smooth 側で駆動している(preview_dock._on_preview_frame)。
        self.wave.set_position_smooth(seconds)

    def end_offline_render(self):
        self.game.end_offline_render()


def make_offline_wave_widget(preview_data, offset, mips=None,
                             se_text_enabled=True):
    """音声波形モードの見た目で録画するための画面を、画面外に1つ組み立てる。

    返すのは 1280x720 の _WaveRecordScreen。上が compact のゲーム画面、下が
    波形・譜面・命令の3段で、画面で見ているものと同じ配線・同じデータを流す。

    mips(WaveformMips)は曲の波形。無ければ波形の線だけが出ず、譜面と命令の帯は
    そのまま出る(音源が読めなかったときでも録画は成立させる)。
    """
    from neotja.chart_preview_widget import ChartPreviewWidget
    from neotja.game_screen import GameScreenWidget
    from neotja.waveform_data import bar_grid_clicks
    from neotja.waveform_widget import WaveformWidget

    data = preview_data or {}
    cp = ChartPreviewWidget()
    cp.set_se_text_enabled(bool(se_text_enabled))
    cp.set_preview_data(data)
    cp.set_offset(offset)
    # 画面の音声波形モードと同じ「軽量の描き方」にそろえる。あちらは
    # set_lite(True)+set_compact(True) で、どんちゃんも下の背景も出ない。
    gs = GameScreenWidget(cp, compact=True)
    gs.set_chart(data, data.get("course_key"))
    gs.set_lite(True)

    wf = WaveformWidget(force_dark=True)
    # 触るためのボタンは録画には要らない(録りたいのは波形・譜面・命令)。
    wf.btn_stereo.hide()
    wf.btn_offset.hide()
    if mips is not None:
        wf.set_mips(mips)
    wf.set_stereo_view(False)          # 画面の既定と同じ「合成」
    wf.set_follow_window(6.0)          # 画面の既定と同じ表示幅(秒)
    bars = data.get("bar_times") or []
    bpm = float(bars[0][1]) if bars and bars[0][1] else 120.0
    wf.set_beat_grid(bpm, offset,
                     bar_grid_clicks(bars, data.get("bpm_changes") or []))
    wf.set_notes(list(data.get("notes", [])))
    wf.set_spans(list(data.get("rolls", [])),
                 list(data.get("balloons", [])),
                 list(data.get("kusudamas", [])))
    wf.set_commands(list(data.get("bpm_changes", [])),
                    list(data.get("scroll_changes", [])),
                    list(data.get("measure_changes", [])),
                    list(data.get("gogo_regions", [])))
    return _WaveRecordScreen(gs, wf)


class RecordingCancelled(Exception):
    """利用者が途中で中止した。書きかけの出力は呼び出し側が消す。"""


class RecordingError(Exception):
    """ffmpeg が失敗した / 曲が読めない など。"""


class CancelToken:
    """下ごしらえ(prepare_recording)を外から止めるための札。

    曲のデコードは ffmpeg を待つだけの時間で、3分の曲でも1〜2秒、長い曲や
    遅いディスクだともっとかかる。ここを **止められない** と、書き出しを
    始めた直後にウィンドウを閉じた人はデコードが終わるまで待たされる
    (GUI スレッドがワーカーの終わりを待つため画面ごと固まる)。

    そこで走っている ffmpeg のプロセスをこの札に預けてもらい、cancel() で
    まとめて kill する。押さえておくのは2点:

      - 別スレッドから呼ばれる(cancel() は GUI スレッド、attach/detach は
        ワーカースレッド)ので、中身はロックで守る。
      - cancel() が attach() より先に来ることがある。そのときは attach() が
        False を返し、呼び出し側がその場で殺す。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = False
        self._proc = None

    @property
    def cancelled(self):
        with self._lock:
            return self._cancelled

    def cancel(self):
        """中止を申し込む。走っている子プロセスがあれば殺す。"""
        with self._lock:
            self._cancelled = True
            proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def attach(self, proc):
        """子プロセスを預ける。既に中止されていれば False(呼び出し側が殺す)。"""
        with self._lock:
            if self._cancelled:
                return False
            self._proc = proc
            return True

    def detach(self):
        """預けた子プロセスを外す(終わったので殺す相手が居なくなった)。"""
        with self._lock:
            self._proc = None

    def raise_if_cancelled(self):
        if self.cancelled:
            raise RecordingCancelled()


def _ffmpeg_exe() -> str:
    from neotja.tool_store import ffmpeg_exe
    return ffmpeg_exe()


def _no_window():
    """Windows で ffmpeg のコンソールが一瞬光るのを防ぐ。"""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def decode_song_pcm(path: str, sample_rate: int = SAMPLE_RATE,
                    cancel=None) -> np.ndarray:
    """曲を (N, 2) float32 へデコードする。読めなければ RecordingError。

    アプリ本体は QAudioDecoder で読んでいるが、こちらは ffmpeg を直接叩く。
    イベントループが要らず、同期で確実に読め、対応形式も広いため。

    cancel に CancelToken を渡すと、ここで走らせる ffmpeg をその札へ預ける。
    途中で cancel() されたら ffmpeg ごと殺され、RecordingCancelled を投げて
    すぐ戻る(subprocess.run で待ち込むと止める手立てが無くなるため、
    Popen + communicate で書いてある。読む中身は run と同じ)。"""
    if not path or not os.path.exists(path):
        return np.zeros((0, 2), dtype=np.float32)
    cmd = [
        _ffmpeg_exe(), "-v", "error", "-nostdin", "-i", path,
        "-f", "f32le", "-acodec", "pcm_f32le",
        "-ac", "2", "-ar", str(sample_rate), "-",
    ]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, **_no_window())
    except OSError as e:
        raise RecordingError(f"ffmpeg を起動できませんでした: {e}") from e
    if cancel is not None and not cancel.attach(p):
        # 預ける前に中止されていた。誰も殺してくれないので自分で。
        try:
            p.kill()
        except OSError:
            pass
    try:
        out, err = p.communicate()
    finally:
        if cancel is not None:
            cancel.detach()
    if cancel is not None:
        # 殺されたぶんの returncode を「読めなかった」と誤解しないよう、
        # 中止の判定を先に済ませる。
        cancel.raise_if_cancelled()
    if p.returncode != 0:
        msg = (err or b"").decode("utf-8", "replace").strip().splitlines()
        raise RecordingError("音源を読み込めませんでした: " + (msg[-1] if msg else "原因不明"))
    pcm = np.frombuffer(out, dtype=np.float32)
    return pcm[: (pcm.size // 2) * 2].reshape(-1, 2).copy()


def hit_schedule_from_preview(preview_data: dict, offset: float):
    """プレビュー用タイムラインから打音のスケジュール(音声時間, 種別)を作る。

    アプリ本体(preview_dock.set_preview_data → hit_sounds.set_schedule)と
    まったく同じ組み立てをする。連打/風船/くす玉は等間隔の連打音へ展開し、
    面(1/3)はドン、それ以外はカッ。音声時間 = 譜面時間 - OFFSET。

    **風船の割れる音("pop")もここに混ぜる。** 画面では別経路(QSoundEffect)
    で鳴らしているので録画には一切入っておらず、「録画すると風船の音が
    おかしい」の正体がこれだった(利用者の報告 2026-10-08)。"""
    from neotja.preview_dock import (_roll_tick_notes, balloon_tick_notes,
                                     balloon_pop_schedule)

    data = preview_data or {}
    notes = [(t, c, bpm) for t, c, bpm, _sc, _se in data.get("notes", [])]
    notes += _roll_tick_notes(data.get("rolls", []), bpm_index=3)
    # 風船は割れる時刻まで(表示と同じ切り詰め)。割れる区間の最後の1打は
    # ドンにしない — そこは風船の音。
    from neotja.tja_analyzer import balloon_speed_of
    spd = balloon_speed_of(data)
    notes += balloon_tick_notes(data.get("balloons", []), spd)
    notes += balloon_tick_notes(data.get("kusudamas", []), spd)

    from neotja.mixer_engine import hit_events
    pops = [(t, "P", 0.0) for t in balloon_pop_schedule(data, spd)]
    pairs = hit_events(notes + pops, offset)
    return [p[0] for p in pairs], [p[1] for p in pairs]


def multi_hit_schedule(previews, offset, muted=()):
    """同時再生の録画の打音スケジュール。(音声時間の一覧, 種別の一覧, 本数) を返す。

    画面の同時再生(preview_dock._rebuild_multi_notes)と同じ組み立てを
    する。難易度ぶんの打音を merge_multi_hit_notes で合流させ、同じ時刻・
    同じ音は1つにまとめる。muted は打音を切ってある帯の番号で、その難易度は
    混ぜない。本数は実際に混ぜた難易度の数で、2本以上なら呼び出し側が
    MULTI_HIT_GAIN を掛ける。

    風船の割れる音も難易度ぶん集め、同じ時刻のものは1つにする。"""
    from neotja.preview_dock import hit_notes_from_preview, merge_multi_hit_notes

    muted = {int(i) for i in (muted or ())}
    kept = [d or {} for i, d in enumerate(previews or []) if i not in muted]
    merged = merge_multi_hit_notes([hit_notes_from_preview(d) for d in kept])
    # 割れる音は hit_notes_from_preview が "P" として入れ、merge_multi_hit_notes
    # が同じ時刻のものを1つにまとめる。大音符は hit_events が2つにする。
    from neotja.mixer_engine import hit_events
    pairs = hit_events(merged, offset)
    return [p[0] for p in pairs], [p[1] for p in pairs], len(kept)


def render_audio(song_pcm, hit_times, hit_kinds, *, start_sec, end_sec,
                 don_path="", ka_path="", song_volume=0.8, sfx_volume=0.9,
                 hit_sounds=True, sample_rate=SAMPLE_RATE,
                 cancel=None, hit_gain=1.0) -> np.ndarray:
    """[start_sec, end_sec) の音声を (N, 2) float32 で作る。

    実機の再生とまったく同じ MixerCore を、デバイスに繋がずに回すだけ。
    そのため打音の鳴る位置は実際に聞いているものと1サンプルも違わない。

    cancel(CancelToken)を渡すと、ブロックを1つ作るごとに中止を見る。
    長い曲だとここも数秒かかるので、デコードと同じく途中で降りられる。"""
    core = MixerCore(sample_rate, max_block=_AUDIO_BLOCK)
    core.post(("song", np.ascontiguousarray(song_pcm, dtype=np.float32), sample_rate))
    core.post(("sfx", "don", _load_hit_pcm(don_path, ensure_don_wav, sample_rate)))
    core.post(("sfx", "ka", _load_hit_pcm(ka_path, ensure_ka_wav, sample_rate)))
    pop = _load_pop_pcm(sample_rate)
    if pop is not None:
        core.post(("sfx", "pop", pop))
    core.post(("hit_sched", list(hit_times), list(hit_kinds)))
    core.post(("hit_enabled", bool(hit_sounds)))
    core.post(("metro_enabled", False))
    core.post(("vol", "song", song_volume))
    core.post(("vol", "sfx", sfx_volume))
    # 打音だけの倍率(同時再生の MULTI_HIT_GAIN)。1.0 のときは何も積まない
    # ので、ふつうの録画は今までと同じ手順のまま。
    if hit_gain != 1.0:
        core.post(("hit_gain", float(hit_gain)))
    # song コマンドが read_pos を 0 に戻すので、seek はそのあとで積む。
    core.post(("seek", int(round(start_sec * sample_rate))))
    core.post(("play",))

    total = max(0, int(round((end_sec - start_sec) * sample_rate)))
    out = np.zeros((total, 2), dtype=np.float32)
    done = 0
    while done < total:
        if cancel is not None:
            cancel.raise_if_cancelled()
        n = min(_AUDIO_BLOCK, total - done)
        out[done:done + n] = core.render(n)
        done += n
    return out


def end_voice_path(kind):
    """曲の終わりの演出の声(スキンの取り出し先にある wav)。無ければ ""。"""
    from neotja import end_effect
    from neotja import settings as settings_mod
    rel = end_effect.SOUND.get(kind or "")
    if not rel:
        return ""
    path = os.path.join(str(settings_mod.skin_dir()), rel)
    return path if os.path.isfile(path) else ""


def mix_end_voice(audio, path, at_sec, start_sec, sfx_volume=0.9,
                  sample_rate=SAMPLE_RATE):
    """出来上がった音声(start_sec から始まる (N, 2))の at_sec に声を足す。

    実機は打音と同じミキサーのボイスとして鳴らしている(音量は sfx_volume)
    ので、ここでも同じ倍率で足す。録る範囲からはみ出すぶんは切る。"""
    if not path or audio is None or audio.size == 0:
        return audio
    pcm = _load_sfx_or_none(path, sample_rate)
    if pcm is None or pcm.shape[0] == 0:
        return audio
    i0 = int(round((float(at_sec) - float(start_sec)) * sample_rate))
    a0, p0 = max(0, i0), max(0, -i0)
    n = min(audio.shape[0] - a0, pcm.shape[0] - p0)
    if n > 0:
        audio[a0:a0 + n] += pcm[p0:p0 + n] * np.float32(sfx_volume)
    return audio


#: 録画の音量「自動」の目安。平均の音量(LUFS)と、音のピークの上限(dBTP)。
LOUDNESS_TARGET = -14.0
PEAK_LIMIT = -1.0


def loudness_gain_db(integrated, peak):
    """「自動」で掛ける音量(dB)。**下げるだけ**で、小さい曲は上げない。"""
    return min(0.0, LOUDNESS_TARGET - integrated, PEAK_LIMIT - peak)


def measure_loudness(path, sample_rate=SAMPLE_RATE, cancel=None):
    """f32 の音声ファイルの (平均の音量 LUFS, ピーク dBTP)。測れなければ None。"""
    cmd = [_ffmpeg_exe(), "-hide_banner", "-nostats", "-nostdin",
           "-f", "f32le", "-ar", str(sample_rate), "-ac", "2", "-i", path,
           "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE, **_no_window())
    except OSError:
        return None
    if cancel is not None and not cancel.attach(p):
        try:
            p.kill()
        except OSError:
            pass
    try:
        _out, err = p.communicate()
    finally:
        if cancel is not None:
            cancel.detach()
    if cancel is not None:
        cancel.raise_if_cancelled()
    text = (err or b"").decode("utf-8", "replace")
    text = text[text.rfind("Summary:"):]
    i = re.search(r"\bI:\s+(-?[\d.]+) LUFS", text)
    k = re.search(r"Peak:\s+(-?[\d.]+) dBFS", text)   # 無音なら -inf で当たらない
    if p.returncode != 0 or not i or not k:
        return None
    return float(i.group(1)), float(k.group(1))


def _load_pop_pcm(sample_rate):
    """風船の割れる音(skin/balloon.wav)。無ければ None。

    画面では QSoundEffect に ChartPreviewWidget.POP_BASE_GAIN を掛けて
    鳴らしている(balloon.wav は振幅いっぱいで、打音より倍近く大きいため)。
    録画は打音と同じ効果音バスを通るので、その下げ幅をあらかじめ波形へ
    掛けておく — 同じ音量設定なら実機とまったく同じ大きさで録れる。"""
    from neotja import settings as settings_mod
    path = os.path.join(str(settings_mod.skin_dir()), "balloon.wav")
    if not os.path.exists(path):
        return None
    pcm = _load_sfx_or_none(path, sample_rate)
    if pcm is None:
        return None
    from neotja.chart_preview_widget import ChartPreviewWidget
    gain = float(getattr(ChartPreviewWidget, "POP_BASE_GAIN", 0.55))
    return np.ascontiguousarray(pcm * gain, dtype=np.float32)


def _load_hit_pcm(path, synth_factory, sample_rate):
    """打音を読む。解決順は実機(_load_one_sfx)と同じ: 指定WAV → 合成音。"""
    if path and os.path.exists(path):
        pcm = _load_sfx_or_none(path, sample_rate)
        if pcm is not None:
            return pcm
    return _load_sfx(synth_factory(), sample_rate)


def _video_filter(canvas, src_w, src_h, bg="0x0d1117"):
    """出力サイズへ合わせるフィルタ。縦横比は保ったまま縮小し、余白は中央寄せ。
    yuv420p は幅・高さが偶数でないと使えないので、native でも偶数へ丸める。"""
    if canvas is None:
        w = src_w + (src_w & 1)
        h = src_h + (src_h & 1)
        if (w, h) == (src_w, src_h):
            return None
        return f"pad={w}:{h}:0:0:color={bg}"
    w, h = canvas
    if (w, h) == (src_w, src_h):
        # 描画解像度と出力解像度が同じならスケール不要。フィルタグラフごと
        # 省くと lanczos のコストが完全に消える。
        return None
    return (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={bg}")


#: 背景に使える画像の拡張子(これ以外は動画として扱う)。
BG_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".webp")


def _hex_color(v, fallback):
    """"#rrggbb" に正す。おかしな値は fallback(ffmpeg へ素で渡さない)。"""
    s = str(v or "").strip()
    if len(s) == 7 and s[0] == "#":
        try:
            int(s[1:], 16)
            return s.lower()
        except ValueError:
            pass
    return fallback


def _fade_secs(v):
    """フェードの長さ。おかしな値は「掛けない」(0)に倒す。"""
    try:
        return max(0.0, min(30.0, float(v or 0.0)))
    except (TypeError, ValueError):
        return 0.0


#: ジャケットの置き場所の既定(1080p の画素)。(0, 0) は**ゲーム画面の
#: 下背景(レーンの帯より下)の真ん中**(利用者の指定 2026-11-14「レーンに
#: 重ならない下側の背景の所の真ん中を0,0にしたい」)なので、既定はそこ。
#: 大きさ 30%・枠 6px なら 1080p で 336px 四方、下背景は 534px の高さが
#: あるので、上(レーンとの間)に 100px・下(画面の端)に 98px 余る(偶数へ
#: 寄せるぶん 1px ずれる)。720p は 228px 四方で上下とも 64px。
#: settings.default_settings() にも同じ数字を書いている(あちらは recorder を
#: 読み込まないので)。変えるときは両方。
ART_POS_DEFAULT = (0, 0)
#: 位置の数字の幅 ((横の最小, 最大), (縦の最小, 最大))。1080p で横 ±960、
#: 縦 -813〜+267(下背景の真ん中 y=813 から画面の上端・下端まで)。
#: recorder を読み込むだけで game_screen まで読ませないよう数字で書いて
#: ある。art_pos_range() が下背景の数字から出したものと同じ(試験で確かめる)。
ART_POS_RANGE = ((-960, 960), (-813, 267))


class RecordBackground:
    """録画の下に敷くもの。path が空なら「背景なし」= 今までどおりの経路。

    offset は「録画の 0 秒(= 音源の 0 秒)のときに背景動画の何秒目を
    出すか」。dim は暗さ(0〜0.8)で、譜面を見やすくするためのもの。
    tail は動画が先に終わったときに "loop"(頭から繰り返す)か
    "hold"(最後のコマで止める)か。"""

    #: 「既定にする」で覚える項目。**絵の道(path / art)と、その動画の
    #: 開始位置(offset)は入れない** — 曲ごとに選び直すもの
    #: (利用者の指定 2026-11-06「絵は選びなおしでよい」)。
    DEFAULT_KEYS = ("dim", "lane", "fade_in", "fade_out", "fade_target",
                    "art_pct", "art_pad", "art_x", "art_y",
                    "art_edge", "art_edge_color",
                    "wave", "wave_pct", "wave_color", "wave_alpha",
                    "motion", "show_dancers", "show_mob")

    def __init__(self, path="", offset=0.0, dim=0.0, lane=1.0,
                 fade_in=0.0, fade_out=0.0, fade_target="all",
                 art="", art_pct=30.0, art_pad=24,
                 art_x=ART_POS_DEFAULT[0], art_y=ART_POS_DEFAULT[1],
                 art_edge=6, art_edge_color="#ffffff",
                 wave=False, wave_pct=15.0, wave_color="#ffb300",
                 wave_alpha=70, art_track=None, motion="keep",
                 show_dancers=False, show_mob=False):
        self.path = str(path or "")
        try:
            self.offset = float(offset or 0.0)
        except (TypeError, ValueError):
            self.offset = 0.0
        try:
            self.dim = max(0.0, min(0.8, float(dim or 0.0)))
        except (TypeError, ValueError):
            self.dim = 0.0
        #: 録画より fps の低い背景動画の動き(利用者の承認 2026-12-20)。
        #: "keep" は同じコマを続けて出す、"blend" は前後のコマを混ぜる。
        self.motion = "blend" if str(motion) == "blend" else "keep"
        #: 背景の上に踊り子・モブ(満タンの観客)を出すか(利用者の指定
        #: 2026-12-23)。背景かジャケットがあるときだけ効き、ふだんは出さない
        #: (利用者の指定 2027-01-02)。前の版の dancers / mob は既定が「出す」で、
        #: 選んだ値か分からないので読まない。
        self.show_dancers = bool(show_dancers)
        self.show_mob = bool(show_mob)
        # 背景が先に終わったら**最後のコマで止める**。ループはしない
        # (利用者の決定 2026-10-24「短いときのループはいらない」)。
        #: 譜面レーンの地の濃さ(1.0 = 今までどおり、0 = 地なし)。
        #: 利用者の指定 2026-10-24「譜面レーンも半透明にしてほしい」。
        try:
            self.lane = max(0.0, min(1.0, float(lane)))
        except (TypeError, ValueError):
            self.lane = 1.0
        #: フェード(利用者の指定 2026-10-25)。0 なら掛けない。
        #: fade_target は "all"(画面全体が黒から明ける)か "bg"(背景だけ)。
        self.fade_in = _fade_secs(fade_in)
        self.fade_out = _fade_secs(fade_out)
        self.fade_target = "bg" if str(fade_target) == "bg" else "all"
        #: 下背景に置くジャケット写真(利用者の指定 2026-10-26)。空なら置かない。
        #: art_pct は画面の高さに対する割合、art_pad は端からの余白(画素)。
        self.art = str(art or "")
        try:
            self.art_pct = max(2.0, min(60.0, float(art_pct)))
        except (TypeError, ValueError):
            self.art_pct = 30.0
        try:
            self.art_pad = max(0, min(400, int(art_pad)))
        except (TypeError, ValueError):
            self.art_pad = 24
        #: 写真のまわりの枠(画素)と色。0 なら枠なし。
        try:
            self.art_edge = max(0, min(40, int(art_edge)))
        except (TypeError, ValueError):
            self.art_edge = 6
        self.art_edge_color = _hex_color(art_edge_color, "#ffffff")
        #: 置く場所。**(0, 0) がゲーム画面の下背景(レーンの帯より下)の
        #: 真ん中**で、右・下が +(利用者の指定 2026-11-14)。数字は
        #: **1080p の画素**で持ち、出来上がりの高さに合わせて縮める
        #: (art_xy)。720p と 1080p で同じ数字なら同じ所に来る。
        #: 既定は (0, 0)。古い決まりの値は settings の rec_bg_art_pos の
        #: 印で一度だけ既定へ戻す。
        def _pos(v, rng, d):
            try:
                return max(rng[0], min(rng[1], int(round(float(v)))))
            except (TypeError, ValueError):
                return d
        self.art_x = _pos(art_x, ART_POS_RANGE[0], ART_POS_DEFAULT[0])
        self.art_y = _pos(art_y, ART_POS_RANGE[1], ART_POS_DEFAULT[1])
        #: 歌詞に合わせて切り替えるジャケット(利用者の承認 2026-11-13)。
        #: [(始まり, 終わり, 道)] で、時刻は**音源の秒**(None は頭から /
        #: 最後まで)。lyric_jacket.jacket_segments で作る。空なら今までどおり
        #: art をずっと出す。道の "" はその区間は何も出さない。
        #: 見た目の項目ではないので DEFAULT_KEYS には入れない。
        self.art_track = list(art_track or ())
        #: 画面の下に出す「音に合わせて動く棒」(利用者の指定 2026-10-26)。
        #: wave_pct は画面の高さに対する高さ、wave_alpha は濃さ(%)。
        self.wave = bool(wave)
        try:
            self.wave_pct = max(3.0, min(50.0, float(wave_pct)))
        except (TypeError, ValueError):
            self.wave_pct = 15.0
        self.wave_color = _hex_color(wave_color, "#ffb300")
        try:
            self.wave_alpha = max(5, min(100, int(wave_alpha)))
        except (TypeError, ValueError):
            self.wave_alpha = 70

    def __bool__(self):
        return bool(self.path)

    @property
    def crowd(self):
        """(踊り子, モブ) を出すか。背景もジャケットも無ければ、いつもどおり出す。"""
        if not self.path and not self.art_track and not (
                self.art and os.path.exists(self.art)):
            return True, True
        return self.show_dancers, self.show_mob

    @property
    def is_image(self):
        return os.path.splitext(self.path)[1].lower() in BG_IMAGE_EXT

    def art_at(self, song_sec):
        """その時刻(音源の秒)に出すジャケットの道。出さないなら ""。

        途中から見ても区切りだけで決まる(確認の1コマもこれを使う)。"""
        if not self.art_track:
            return self.art
        from neotja.lyric_jacket import image_at
        return image_at(self.art_track, song_sec)

    def art_blend_at(self, song_sec):
        """その時刻に重ねるジャケット [(道, 不透明度)](下から順)。

        切り替わりのフェードの中なら2枚(録画の _art_fades と同じ決まり)。
        確認の1コマが本番と同じ混ざり方になるように。"""
        if not self.art_track:
            return ([(self.art, 1.0)]
                    if self.art and os.path.exists(self.art) else [])
        from neotja.lyric_jacket import blend_at, drop_missing
        return blend_at(drop_missing(self.art_track), song_sec)


def as_background(bg):
    """None / dict / RecordBackground のどれで渡されても受ける。

    戻りが falsy なら背景なし。**呼ぶ側はこれだけ見ればよい。**"""
    if bg is None:
        return RecordBackground()
    if isinstance(bg, RecordBackground):
        return bg
    if isinstance(bg, dict):
        # **全部拾う。** 以前はフェードを落としていて、dict で渡すと
        # 掛からなかった(2026-10-26 に気づいた)。
        return RecordBackground(
            bg.get("path", ""), bg.get("offset", 0.0),
            bg.get("dim", 0.0), bg.get("lane", 1.0),
            fade_in=bg.get("fade_in", 0.0), fade_out=bg.get("fade_out", 0.0),
            fade_target=bg.get("fade_target", "all"),
            art=bg.get("art", ""), art_pct=bg.get("art_pct", 30.0),
            art_pad=bg.get("art_pad", 24),
            art_x=bg.get("art_x", ART_POS_DEFAULT[0]),
            art_y=bg.get("art_y", ART_POS_DEFAULT[1]),
            art_edge=bg.get("art_edge", 6),
            art_edge_color=bg.get("art_edge_color", "#ffffff"),
            wave=bg.get("wave", False), wave_pct=bg.get("wave_pct", 15.0),
            wave_color=bg.get("wave_color", "#ffb300"),
            wave_alpha=bg.get("wave_alpha", 70),
            art_track=bg.get("art_track"), motion=bg.get("motion", "keep"),
            show_dancers=bg.get("show_dancers", False),
            show_mob=bg.get("show_mob", False))
    return RecordBackground(str(bg))


_FPS_CACHE = {}


def video_fps(path):
    """動画の fps。分からなければ 0.0。同じファイルは一度だけ調べる。"""
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
    except OSError:
        return 0.0
    if key not in _FPS_CACHE:
        fps = 0.0
        try:
            p = subprocess.run([_ffmpeg_exe(), "-nostdin", "-i", path],
                               capture_output=True, **_no_window())
            m = re.search(r"Stream #.*Video:.*?([\d.]+) fps",
                          (p.stderr or b"").decode("utf-8", "replace"))
            fps = float(m.group(1)) if m else 0.0
        except (OSError, ValueError):
            pass
        _FPS_CACHE[key] = fps
    return _FPS_CACHE[key]


def _bg_fps_filter(bg, fps):
    """背景のコマ数を録画に合わせるフィルタ。

    混ぜるのは背景の fps が録画より低いときだけ。ほぼ同じ(59.94 と 60 など)
    ものまで混ぜると、ぼけるだけで動きは変わらない。"""
    if bg.motion == "blend" and not bg.is_image:
        src = video_fps(bg.path)
        if 0.0 < src < float(fps) * 0.95:
            # 後ろの fps は時刻の刻みをそろえるため。無いと終わりに1コマ余る。
            return "framerate=fps=%s,fps=%s" % (fps, fps)
    return "fps=%s" % fps


def _bg_input_args(bg, start_sec):
    """背景の入力ぶんの ffmpeg 引数と、頭へ足す黒の秒数。

    録画は助走(RECORD_LEAD_SEC)から始まるので、渡す -ss は
    offset + start_sec。負(曲より背景が後から始まる)なら 0 にして、
    そのぶんを tpad で黒く足す。"""
    if bg.is_image:
        return ["-loop", "1", "-i", bg.path], 0.0
    ss = bg.offset + float(start_sec)
    args = []
    if ss > 0.0:
        # 背景の終わりより後ろから録ると1コマも出ず、動画が空になっていた
        # (2026-12-20)。最後のコマで止める決まりなので、終わりの手前から読む。
        dur = probe_song_seconds(bg.path)
        if dur > 0.0:
            ss = min(ss, max(0.0, dur - 0.5))
        args += ["-ss", "%.3f" % ss]
    args += ["-i", bg.path]
    return args, max(0.0, -ss)


def _art_input_args(bg):
    """ジャケットの入力ぶん(焼かない版)。置かないなら空。"""
    args = []
    for path, _windows in _art_layers(bg):
        args += ["-loop", "1", "-i", path]
    return args


def _art_layers(bg):
    """重ねるジャケット [(道, 出す区間 か None)]。None は「ずっと出す」。

    切り替えが無ければ今までどおり art を1枚。切り替えがあれば、
    **出てくる絵ごとに入力を1つ**(同じ絵が何度出ても1つ)にして、
    出す区間を並べる。ffmpeg は入力の数だけ絵を読むので、帯の数ではなく
    絵の数にしておけば、合作で同じ人が何十回出てきても重くならない。
    無い絵は飛ばす(その区間には何も出ない)。"""
    track = getattr(bg, "art_track", None)
    if not track:
        art = getattr(bg, "art", "")
        return [(art, None)] if art and os.path.exists(art) else []
    order, windows = [], {}
    for start, end, path in track:
        if not path or not os.path.exists(path):
            continue
        if path not in windows:
            order.append(path)
            windows[path] = []
        windows[path].append((start, end))
    out = []
    for path in order:
        ws = windows[path]
        # 頭から最後までずっと = 区間の印は要らない(式を短く)。
        out.append((path, None if ws == [(None, None)] else ws))
    return out


def _art_fades(bg):
    """[(道, 出す区間 か None, 薄くする所)] — _art_layers と同じ並び。

    切り替わりでフェードする(利用者の指定 2026-11-13)ための下ごしらえ。
    薄くする所は [(始まり, 終わり, "in" か "out")](音源の秒)。

    **2枚の混ぜ方**: 重ねる順は絵ごとに決まっていて(_art_layers の並び)、
    時間の順ではない。そこで切り替わりのたびに「下にいる方はフェードの
    あいだ**不透明のまま**出しておき、上にいる方だけを薄くする」。上が
    次の絵なら 0→1、上が前の絵なら 1→0。どちらでも結果は
        a*次 + (1-a)*前
    になり、真ん中で半々。両方を薄くすると(1-a と a)、あいだから下の
    画面や背景が透けて暗く沈むので、そうはしない。片方が無い(基本
    ジャケットも無い)ときは、ある方を薄くする = フェードイン/アウト。

    そのために、どの絵も出す区間をフェードの半分ずつ前後へ広げる
    (前の絵はフェードが終わるまで、次の絵はフェードの始まりから出す)。
    返す「出す区間」は**不透明で出す所だけ** — 薄くする所はそこから
    くり抜いてあり、そちらは _art_overlay_chain が別に重ねる。"""
    from neotja.lyric_jacket import (JACKET_FADE_SEC, drop_missing,
                                     jacket_switches)
    layers = _art_layers(bg)
    track = getattr(bg, "art_track", None)
    if not track:
        return [(p, w, []) for p, w in layers]
    segs = drop_missing(track)
    rank = {p: i for i, (p, _w) in enumerate(layers)}
    sw = {t: (d, old, new)
          for t, d, old, new in jacket_switches(segs, JACKET_FADE_SEC)}
    wins = {p: [] for p in rank}
    ramps = {p: [] for p in rank}
    for start, end, path in segs:
        if path not in wins:
            continue
        a = start - sw[start][0] / 2 if start in sw else start
        b = end + sw[end][0] / 2 if end in sw else end
        wins[path].append((a, b))
    for t, (d, old, new) in sw.items():
        a, b = t - d / 2.0, t + d / 2.0
        if old and new:
            up_new = rank.get(new, -1) > rank.get(old, -1)
            if up_new:
                ramps[new].append((a, b, "in"))
            else:
                ramps[old].append((a, b, "out"))
        elif new:
            ramps[new].append((a, b, "in"))
        elif old:
            ramps[old].append((a, b, "out"))
    out = []
    for p, w in layers:
        rs = sorted(ramps[p])
        ws = []
        for a, b in wins[p]:
            # 薄くする所は広げた区間の端にある(入りは頭、抜けは尻)。
            # そこを削った残りが不透明で出す所。帯がフェードより短いと
            # 何も残らないこともある(入ってすぐ抜ける)。
            for ra, rb, kind in rs:
                if kind == "in" and a == ra:
                    a = rb
                elif kind == "out" and b == rb:
                    b = ra
            if a is None or b is None or a < b:
                ws.append((a, b))
        out.append((p, None if (w is None or ws == [(None, None)]) else ws,
                    rs))
    return out


def _frame_index(vt, fps):
    """動画の秒 vt の**そこ以後で最初のコマ**の番号(コマ k は k/fps 秒)。

    ジャケットの切り替わり・フェードの区切りは、どれもこれでコマの刻みへ
    寄せる(利用者の報告 2026-11-13「切り替わりで一瞬前の絵が出る」)。
    以前はフェードの流れを trim(秒)で切り、隣の不透明な重ねは enable の
    lt(t,b) / gte(t,b) で切っていた。trim は秒をコマの刻みへ**四捨五入**
    するのに、enable は生の秒と比べるので、区切りが刻みの途中にあると
    両者が1コマずれ、フェードの終わりに前の絵が丸ごと1コマ出ていた。
    両方を同じ番号から作れば、どのコマも必ずどちらか一方に入る。
    1e-6 は 1.35*20 = 27.000000000000004 のような小数の誤差で、刻みに
    ちょうど乗っている区切りが次のコマへ逃げないための遊び。"""
    return int(math.ceil(float(vt) * float(fps) - 1e-6))


def _enable_expr(windows, t0, fps=None):
    """出す区間 → overlay の enable の式。t0 は録画の 0 秒の音源の秒。

    録画は助走(RECORD_LEAD_SEC)の分だけ曲より前から始まるので、
    動画の秒 = 音源の秒 - t0(t0 は負)。区間は [始まり, 終わり) で、
    between(t,a,b) ではなく gte*lt にしている — between は終わりも含む
    ので、切り替わりの瞬間のコマで前後の2枚が両方「出す」になり、後に
    重ねたほうが1コマ早く見える。区間が複数なら足し合わせる(0 以外 =
    出す)。

    fps を渡すと、区切りを _frame_index でコマへ寄せてから**半コマ手前**
    ((k-0.5)/fps)と比べる。コマの時刻 k/fps と比べると、小数の誤差で
    ちょうどその境のコマがどちらへ転ぶか分からないが、半コマずらせば
    コマとコマの真ん中なので迷わない。フェードの流れ(trim の start_pts /
    end_pts)も同じ番号で切るので、区切りが必ずそろう。"""
    def at(x):
        vt = float(x) - float(t0)
        if fps:
            return (_frame_index(vt, fps) - 0.5) / float(fps)
        return vt
    parts = []
    for start, end in windows:
        a = None if start is None else at(start)
        b = None if end is None else at(end)
        if a is not None and b is not None:
            parts.append("gte(t,%.4f)*lt(t,%.4f)" % (a, b))
        elif a is not None:
            parts.append("gte(t,%.4f)" % a)
        elif b is not None:
            parts.append("lt(t,%.4f)" % b)
        else:
            return ""
    return "+".join(parts) if parts else "0"


def _bg_out_size(canvas, src_w, src_h):
    """出来上がりの大きさ。フィルタと焼きで同じ値を使うためにここへ出す。"""
    if canvas is None:
        return src_w + (src_w & 1), src_h + (src_h & 1)
    return canvas


def bg_defaults(bg):
    """その背景の**見た目**を、既定として覚える形(dict)にする。"""
    return {k: getattr(bg, k) for k in RecordBackground.DEFAULT_KEYS
            if hasattr(bg, k)}


def bg_with_defaults(bg, saved):
    """覚えた既定を重ねた背景を作って返す。

    絵の道(path / art)と動画の開始位置(offset)は bg のまま — 既定には
    入れていないので、曲ごとに選んだものがそのまま残る。"""
    if not isinstance(saved, dict) or not saved:
        return bg
    kw = bg_defaults(bg)
    for k in RecordBackground.DEFAULT_KEYS:
        if k in saved:
            kw[k] = saved[k]
    return RecordBackground(path=bg.path, offset=bg.offset, art=bg.art,
                            art_track=getattr(bg, "art_track", None), **kw)


#: ジャケットの位置の数字を何 p の画素で数えるか。どの大きさで書き出しても
#: 同じ数字なら同じ所に来るよう、ここを基準にして出来上がりの高さで縮める。
ART_POS_REF_H = 1080

#: ゲーム画面の下背景の縦の範囲(画面の論理座標、1280x720 の上で)。
#: 上はレーンの帯の下端 = 左パネル(PANEL_Y..+PANEL_H = 188..363)の下端の
#: 364 で、ここより上はレーン・打音表記・枠。下は画面の下端 720。
#: game_screen の数字から出す(あちらを動かせば一緒に動く)。この 364 と
#: 720 の真ん中(y=542、横は画面の真ん中 640)がジャケットの (0, 0)。
def lower_area_logical():
    """下背景の (上, 下, 画面の横幅)。game_screen は重いので要るときに読む。"""
    from neotja.game_screen import PANEL_H, PANEL_Y, SCREEN_H_FULL, SCREEN_W
    return float(PANEL_Y + PANEL_H), float(SCREEN_H_FULL), float(SCREEN_W)


def art_lower_area(out_w, out_h, src_w=None, src_h=None):
    """出来上がりの絵の上での、ゲーム画面の下背景 (x0, y0, x1, y1)(小数)。

    src_w / src_h は録った画面の画素(ウィジェットの大きさ×倍率)。録画は
    それを**縦横比のまま出来上がりへ収めて真ん中に置く**(背景ありの
    scale+pad も、背景なしの _video_filter も同じ)ので、ここも同じ
    置き方で写す。渡さなければ画面が出来上がりいっぱいに入っている
    (1280x720 → 720p / 1080p)ものとする。

    画面の横幅はいつも論理 1280 なので、論理 → 録った画素の倍率は
    src_w / 1280。画面が 720 より低い(上半分だけの compact)ときは
    下背景が無いので、画面の下から出来上がりの下端までを使う。"""
    W, H = float(out_w), float(out_h)
    sw = float(src_w) if src_w else W
    sh = float(src_h) if src_h else H
    f = min(W / sw, H / sh)
    fw, fh = sw * f, sh * f
    ox, oy = (W - fw) / 2.0, (H - fh) / 2.0
    top, bot, lw = lower_area_logical()
    k = sw / lw * f             # 論理 1px が出来上がりの何画素か
    if sh * f >= bot * k - 0.5:
        y0, y1 = oy + top * k, oy + bot * k
    else:
        y0 = oy + min(top * k, fh)
        y1 = H
    return ox, y0, ox + fw, y1


def art_origin(out_w, out_h, src_w=None, src_h=None):
    """ジャケットの (0, 0) — 下背景の真ん中(出来上がりの画素、小数)。"""
    x0, y0, x1, y1 = art_lower_area(out_w, out_h, src_w, src_h)
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def art_xy(bg, out_w, out_h, side, src_w=None, src_h=None):
    """ジャケット(枠まで入れて side 四方)を置く左上の座標(整数)。

    (0, 0) で**ゲーム画面の下背景(レーンより下)の真ん中**にジャケットの
    真ん中が来る(art_origin)。art_x / art_y は 1080p の画素で右・下が +。
    src_w / src_h は録った画面の画素(背景あり・なしのどちらでも、画面を
    出来上がりへ収めた実際の場所から下背景を出す)。
    **確認の1コマ(Qt)と書き出し(ffmpeg)はどちらもこれを使う** — 式を
    2か所に書くと、見本と出来上がりで1画素ずつずれても気づけない。
    偶数へ寄せるのは、ffmpeg の overlay が yuv420 で重ねるときに奇数の
    座標を切り捨てるため(寄せておけば見本と同じ所に来る)。"""
    s = float(out_h) / ART_POS_REF_H
    cx, cy = art_origin(out_w, out_h, src_w, src_h)
    x = cx - side / 2.0 + float(bg.art_x) * s
    y = cy - side / 2.0 + float(bg.art_y) * s
    return (2 * int(math.floor(x / 2.0 + 0.5)),
            2 * int(math.floor(y / 2.0 + 0.5)))


#: 焼いたジャケットの覚え。同じ見た目なら作り直さない。
_ART_BAKED = {}


def _bake_art(bg, out_h, path=None):
    """出来上がりの大きさ・枠つきで1枚だけ焼いて、その道を返す。

    **毎コマの scale/pad をやめるため。** 焼けなければ空を返して、
    呼び手は今までどおり元の絵を渡す(見た目は同じ、少し重いだけ)。
    path を渡せばその絵を(歌詞ごとのジャケット)、無ければ bg.art を焼く。
    大きさ・枠は同じ bg の値なので、切り替えても見た目はそろう。"""
    src = path or bg.art
    try:
        key = (src, os.path.getmtime(src), int(out_h),
               round(float(bg.art_pct), 3), int(bg.art_edge),
               bg.art_edge_color)
    except OSError:
        return ""
    got = _ART_BAKED.get(key)
    if got and os.path.exists(got):
        return got
    ah = max(8, int(round(out_h * bg.art_pct / 100.0)))
    e = int(bg.art_edge)
    # **真ん中から取れる一番大きい正方形**にしてから縮める(利用者の希望
    # 2026-11-06)。crop は既定で中央を取る。横長・縦長のジャケットでも
    # 正方形で出るので、置き場所の計算も縦横おなじで済む。
    vf = "crop='min(iw,ih)':'min(iw,ih)',scale=%d:%d" % (ah, ah)
    if e > 0:
        vf += (",pad=iw+%d:ih+%d:%d:%d:color=%s"
               % (e * 2, e * 2, e, e, bg.art_edge_color))
    out = os.path.join(tempfile.gettempdir(),
                       "neotja_art_%08x.png" % (abs(hash(key)) & 0xffffffff))
    try:
        subprocess.run([_ffmpeg_exe(), "-v", "error", "-y", "-nostdin",
                        "-i", src, "-vf", vf, "-frames:v", "1", out],
                       capture_output=True, timeout=60, **_no_window())
    except (OSError, subprocess.SubprocessError):
        return ""
    if not os.path.exists(out) or os.path.getsize(out) <= 0:
        return ""
    _ART_BAKED[key] = out
    return out


def wants_wave(bg, aud_idx):
    """棒を出すか。音の入力が無ければ出せない。"""
    return bool(getattr(bg, "wave", False)) and aud_idx is not None


def _wave_chain(bg, aud_idx, w, h, cur):
    """音から棒を作って cur の上へ重ねる一節と、次の名札を返す。

    音は asplit で2つに分ける — 片方は出力の音、片方は棒の絵。
    こうしないと同じ音を二度使えない。"""
    wh = max(8, int(round(h * bg.wave_pct / 100.0)))
    col = "0x" + bg.wave_color[1:]
    a = max(0.05, min(1.0, bg.wave_alpha / 100.0))
    nxt = cur + "w"
    # **棒用はモノラルにまとめる。** ステレオのままだと左右で2組の棒が
    # 描かれ、色の指定は1つ目にしか当たらないので2つ目が既定の白になり、
    # 重なって白く見えた(実測 2026-10-26: (255,255,255))。
    s = ("[%d:a]asplit=2[aout][avis];" % aud_idx
         + "[avis]aformat=channel_layouts=mono,"
           "showfreqs=s=%dx%d:mode=bar:ascale=log:fscale=log"
           ":colors=%s[wv0];" % (w, wh, col)
         + "[wv0]format=rgba,colorchannelmixer=aa=%.3f[wv];" % a
         + "[%s][wv]overlay=0:%d[%s];" % (cur, h - wh, nxt))
    return s, nxt


def _art_plan(bg, out_h):
    """(入力の引数, [(焼いてあるか, 出す区間 か None)])。

    ジャケット1枚につき入力が1つ(_art_layers)。焼けていれば毎コマの
    scale が要らない。置かないなら ([], [])。"""
    args, arts = [], []
    for path, windows, ramps in _art_fades(bg):
        baked = _bake_art(bg, out_h, path)
        args += ["-loop", "1", "-i", baked or path]
        # 薄くする所があれば (区間, 薄くする所) の組で渡す。無ければ今までの
        # 形(区間だけ)— 切り替えの無いジャケットのフィルタは1文字も変えない。
        arts.append((bool(baked), (windows, ramps) if ramps else windows))
    return args, arts


def _bg_filter_complex(canvas, src_w, src_h, fps, bg, pre_black, dur_sec,
                       art_idx=None, art_baked=False, aud_idx=None,
                       arts=None, t0=0.0):
    """背景の上に画面を重ねるフィルタ。入力 0 が画面、1 が背景。

    ジャケットは arts = [(入力の番号, 焼いてあるか, 出す区間 か None)]。
    区間の時刻は音源の秒で、t0(録画の 0 秒の音源の秒)を引いて動画の
    秒に直す。art_idx / art_baked は1枚だけの古い渡し方(区間なし)。

    画面の側は **premultiplied のまま** ffmpeg へ渡しているので、
    overlay に alpha=premultiplied を付ける(付け忘れると縁が黒ずむ)。"""
    if canvas is None:
        w = src_w + (src_w & 1)
        h = src_h + (src_h & 1)
    else:
        w, h = canvas
    # **上下を合わせて、余る左右は黒**(利用者の指定 2026-10-25)。録画の
    # 画面は 16:9 より横長なので、敷き詰めると MV の上下が大きく切れる。
    # 高さをぴったり合わせ、足りない左右は黒のまま残す。横長すぎる素材は
    # 次の crop で左右を切る(pad は縮められないので max で逃がす)。
    parts = ["scale=-2:%d" % h,
             "pad=max(iw\\,%d):%d:(ow-iw)/2:0:color=black" % (w, h),
             "crop=%d:%d" % (w, h), "setsar=1", _bg_fps_filter(bg, fps)]
    if pre_black > 0.001:
        parts.append("tpad=start_duration=%.3f:color=black" % pre_black)
    if not bg.is_image:
        # 背景が先に終わったら最後のコマで止める。これが無いと overlay の
        # shortest=1 でそこから先が**丸ごと切れる**。
        parts.append("tpad=stop_mode=clone:stop_duration=%.3f" % dur_sec)
    d = 1.0 - bg.dim
    if d < 0.999:
        parts.append("colorchannelmixer=rr=%.3f:gg=%.3f:bb=%.3f" % (d, d, d))
    if bg.fade_target == "bg":
        # 背景だけを明滅させる。譜面はずっとはっきり見えたまま。
        parts += _fade_parts(bg, dur_sec)
    graph = "[1:v]" + ",".join(parts) + "[bg];"
    if (w, h) == (src_w, src_h):
        graph += "[0:v]null[fg];"
    else:
        # 余白は**透明**で足す。黒で足すと背景がそこだけ隠れる。
        graph += ("[0:v]scale=%d:%d:force_original_aspect_ratio=decrease:"
                  "flags=lanczos,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:"
                  "color=black@0[fg];" % (w, h, w, h))
    # **format=rgb を明に。** auto だと主入力(背景)が yuv の動画のとき
    # yuv で重ねることになり、こちらの premultiplied なアルファが潰れて
    # 画面ぜんぶが黒になった(実測 2026-10-24: 画像の背景は出るのに
    # 動画の背景だけ真っ黒)。画面は rgba なので rgb で重ねるのが筋。
    tail = ""
    if bg.fade_target == "all":
        # 画面ごと黒から明ける / 黒へ沈む。重ねたあとに掛ける。
        tail = "".join("," + f for f in _fade_parts(bg, dur_sec))
    # **画面をいちばん上に重ねる。** 飾り(棒・ジャケット)を画面より後に
    # 重ねると、画面の下のほうにある歌詞(#LYRIC)が隠れる(利用者の指定
    # 2026-10-26「LYRIC の文字は一番手前に表示して」)。
    # 背景 → 棒 → ジャケット → 画面 の順。画面は背景を描いていないので、
    # 字も音符も無い所では飾りがそのまま見える。
    cur = "bg"
    if wants_wave(bg, aud_idx):
        chain, cur = _wave_chain(bg, aud_idx, w, h, cur)
        graph += chain
    if arts is None:
        arts = ([(art_idx, art_baked, None)]
                if art_idx is not None and _art_input_args(bg) else [])
    chain, cur = _art_overlay_chain(bg, h, cur, arts, t0, fps, w=w,
                                    src=(src_w, src_h))
    graph += chain
    graph += ("[%s][fg]overlay=format=rgb:alpha=premultiplied:shortest=1"
              % cur + tail + ",format=yuv420p[v]")
    return graph


def _art_overlay_chain(bg, h, cur, arts, t0, fps=60, w=None, src=None):
    """cur の上へジャケットを重ねる一節と、次の名札を返す。

    背景ありの経路(背景の上・画面の下)と、背景なしの経路(画面の上)で
    同じものを使う — 大きさ・置き場所・枠・切り替えの区間がどちらでも
    1画素も違わないようにするため。"""
    graph = ""
    # フェードの区切りをコマの番号へ直しておく(_frame_index)。録画の頭より
    # 前に済むもの・1コマにも満たないものは、流れを作っても1コマも出ない
    # ので最初から作らない(隣の不透明な区間が同じ番号で接している)。
    def _ramp_frames(ramps):
        out = []
        for a, b, kind in ramps:
            ka = _frame_index(float(a) - float(t0), fps)
            kb = _frame_index(float(b) - float(t0), fps)
            if kb > max(0, ka):
                out.append((a, b, kind, max(0, ka), kb))
        return out
    # 置き場所は art_x / art_y(下背景の真ん中が 0、1080p の画素 — art_xy)。
    # 高さは画面に対する割合で、絵は正方形に切ってある。歌詞ごとの
    # ジャケットも同じ大きさ・同じ場所・同じ枠 — 切り替わっても位置が
    # ぶれない。
    ah = max(8, int(round(h * bg.art_pct / 100.0)))
    e = int(bg.art_edge)
    # 大きさ(枠込みで ah+2e 四方)は先に分かるので、座標は数字で渡す。
    # ffmpeg の式((W-w)/2 …)にすると、丸め方が確認の1コマと食い違う。
    if w is None:
        w = h * 16 // 9
    sw, sh = src if src else (None, None)
    ex, ey = ("%d" % v for v in art_xy(bg, w, h, ah + e * 2, sw, sh))
    for k, (idx, baked, windows) in enumerate(arts):
        # 切り替わりでフェードする絵は (区間, 薄くする所) の組で来る。
        ramps = ()
        if isinstance(windows, tuple):
            windows, ramps = windows
            ramps = _ramp_frames(ramps)
        if baked:
            # もう出来上がりの大きさで焼いてある。触らずに重ねるだけ。
            art_chain = "[%d:v]null" % idx
        else:
            art_chain = ("[%d:v]crop='min(iw,ih)':'min(iw,ih)',"
                         "scale=%d:%d" % (idx, ah, ah))
            if e > 0:
                art_chain += (",pad=iw+%d:ih+%d:%d:%d:color=%s"
                              % (e * 2, e * 2, e, e, bg.art_edge_color))
        # 1枚目は今までと同じ名札(art / 末尾 a)。2枚目からは番号を足す。
        tag = "art" if k == 0 else "art%d" % k
        nxt = cur + ("a" if k == 0 else "a%d" % k)
        if ramps:
            # 不透明の分と、フェードごとの分へ分ける。
            art_chain += ",split=%d[%s]" % (len(ramps) + 1, tag)
            art_chain += "".join("[%sf%d]" % (tag, n)
                                 for n in range(len(ramps)))
        # 区間があれば、そのあいだだけ出す。区間どうしは重ならないので
        # (lyric_jacket.jacket_segments)、どの瞬間も不透明で出ているのは
        # 1枚だけ。フェードのあいだは下の絵が不透明・上の絵が薄く(_art_fades)。
        en = _enable_expr(windows, t0, fps) if windows is not None else ""
        en = (":enable='%s'" % en) if en else ""
        graph += ((art_chain + ";") if ramps else (art_chain + "[%s];" % tag)
                  ) + ("[%s][%s]overlay=x=%s:y=%s%s[%s];"
                       % (cur, tag, ex, ey, en, nxt))
        cur = nxt
        # フェード(利用者の指定 2026-11-13): 切り替わり1回ごとに、その
        # 0.3 秒だけの短い流れを作って重ねる。
        # - fps: -loop 1 の絵は 25fps で来るので、そのままだと薄くなる
        #   のが 0.04 秒刻みでカクつく。録画と同じ fps にそろえてから切る
        #   (切ってからだと、切り口が 25fps の刻みにずれて頭のコマが抜ける)。
        # - trim: フェードのあいだのコマだけにする。時刻は動画の秒のまま。
        #   切るのは**コマの番号**(start_pts / end_pts。fps の後は1コマ =
        #   pts 1)。秒で切ると ffmpeg が刻みへ四捨五入し、enable の区切りと
        #   1コマずれて前の絵がちらついた(_frame_index の説明)。
        #   終わったら overlay は eof_action=pass で下をそのまま通す。
        #   こうすると不透明度つきの重ねは 0.3 秒ぶんしか動かない。
        #   ずっと流す形(geq / blend を enable で切る)も試したが、フェード
        #   の外でも毎コマ変換と重ねが走り、10 秒 720p で 0.8 秒ほど重く
        #   なった。出番ごとに流れを分けるのもこのため。
        # - 不透明度: 「1画素の白」を同じ時刻だけ作り、geq で時刻の式
        #   (入りは (t-始まり)/長さ、抜けは (終わり-t)/長さ)を不透明度に
        #   して、絵の大きさへ広げ、blend で**不透明度の面だけ**掛け合わせる。
        #   色の面は絵のまま = 枠も絵も色は変わらず、元から透ける所は
        #   透けたまま。式を解くのは1コマ1回(1画素)で済む。
        #   fade=alpha=1 は使わない — 「st 以後の最初のコマ」から数え直す
        #   ので、切り替わりの時刻がコマの刻みに乗っていないと1コマぶん
        #   遅れ、真ん中が半々にならなかった(実測 10fps: 0.33)。
        side = ah + e * 2
        for n, (a, b, kind, ka, kb) in enumerate(ramps):
            a, b = float(a) - float(t0), float(b) - float(t0)
            d = max(b - a, 1e-6)
            ftag = "%sf%d" % (tag, n)
            fnxt = "%sf%d" % (cur, n)
            # 濃さは生の秒の式のまま(確認の1コマ lyric_jacket.blend_at と
            # 同じ値になる)。区切りだけがコマへ寄っている。
            ramp = (("(T-%.6f)/%.6f" % (a, d)) if kind == "in"
                    else ("(%.6f-T)/%.6f" % (b, d)))
            cut = "trim=start_pts=%d:end_pts=%d" % (ka, kb)
            graph += ("[%s]fps=%s,%s,format=gbrap[%sx];"
                      "color=c=white:s=1x1:r=%s,%s,format=gbrap,"
                      "geq=r=255:g=255:b=255:a='255*clip(%s,0,1)',"
                      "scale=%d:%d:flags=neighbor[%sm];"
                      "[%sx][%sm]blend=c3_mode=multiply:shortest=1[%sy];"
                      "[%s][%sy]overlay=x=%s:y=%s:eof_action=pass[%s];"
                      % (ftag, fps, cut, ftag,
                         fps, cut, ramp, side, side, ftag,
                         ftag, ftag, ftag,
                         cur, ftag, ex, ey, fnxt))
            cur = fnxt
    return graph, cur


def wants_art_only(bg):
    """背景は無いがジャケットはある(利用者の指定 2026-11-13「背景なしで
    デフォルト背景でもジャケットつけられるようにしてほしい」)。

    このときだけ「いつもの画面 + ジャケット」の経路にする。ジャケットも
    無ければ False で、**今までの経路(-vf)がそのまま**使われる。"""
    return (not bg) and bool(_art_layers(bg))


def _art_only_filter_complex(canvas, src_w, src_h, bg, arts, t0=0.0,
                             fps=60):
    """背景なしで、いつもの画面の**上**へジャケットを重ねるフィルタ。

    入力 0 が画面(背景も描いた不透明な絵)。arts は _bg_filter_complex と
    同じ [(入力の番号, 焼いてあるか, 出す区間 か None)]。

    いつもの背景(スキンの上下の絵・提灯・踊り子)は**画面が自分で描く**
    ので、背景ありのときのように「背景 → ジャケット → 画面」と下へ敷く
    ことはできない(画面の下半分は不透明な下背景で埋まっていて、下に
    敷いても1画素も見えない)。下背景を透明にすると今度は「いつもの見た目」
    でなくなる。なので画面を出来上がりの大きさへ合わせたあと(余白の色も
    今までと同じ)、**同じ座標・同じ大きさ・同じ枠**で上から重ねる。既定の
    (0, 0) は下背景の真ん中で、レーンも点数も無い。"""
    w, h = _bg_out_size(canvas, src_w, src_h)
    vf = _video_filter(canvas, src_w, src_h)
    graph = "[0:v]%s[base];" % (vf or "null")
    chain, cur = _art_overlay_chain(bg, h, "base", arts, t0, fps, w=w,
                                    src=(src_w, src_h))
    graph += chain
    graph += "[%s]format=yuv420p[v]" % cur
    return graph


def _fade_parts(bg, dur_sec):
    """フェードのフィルタ(利用者の指定 2026-10-25)。掛けないなら空。

    時刻は**録画の頭から**数える(助走のぶんも含む)。終わりの秒数が
    録画より長いときは掛けない — 頭から暗いままになるため。"""
    out = []
    if bg.fade_in > 0.001:
        out.append("fade=t=in:st=0:d=%.3f" % bg.fade_in)
    if bg.fade_out > 0.001 and dur_sec > bg.fade_out:
        out.append("fade=t=out:st=%.3f:d=%.3f"
                   % (dur_sec - bg.fade_out, bg.fade_out))
    return out


def set_background_passthrough(widget, on, lane_opacity=1.0, dancers=True,
                               mob=True):
    """録画用の画面に「背景を描くな」と言う。持っていなければ何もしない。

    dancers / mob は、踊り子・モブを出すか(on=False だけなら元へ戻る)。

    録画の画面は3通りある: ゲーム画面そのもの / 音声波形モードの包み
    (_WaveRecordScreen.game) / 同時再生の並び(MultiBandScreen._screens)。
    どれでも届くように、中に居る画面まで見に行く。"""
    targets = [widget]
    targets.append(getattr(widget, "game", None))
    targets.extend(list(getattr(widget, "_screens", None) or []))
    seen = []
    for obj in targets:
        if obj is None or any(o is obj for o in seen):
            continue
        seen.append(obj)
        crowd = getattr(obj, "set_crowd_visible", None)
        if callable(crowd):
            crowd(dancers, mob)
        fn = getattr(obj, "set_background_passthrough", None)
        if callable(fn):
            try:
                fn(bool(on), lane_opacity)
            except TypeError:
                fn(bool(on))      # 古い形(レーンの濃さを取らない)
            except Exception:  # noqa: BLE001
                pass


def frame_pixel_size(widget, supersample=1.0):
    """録画で実際に描く画素数。VideoRecording と1pxも違わない丸め方をする。

    見積もり(FrameCostProbe)は「本番とまったく同じ大きさ・同じ
    devicePixelRatio」で測らないと意味がないので、丸めをここに集約して
    両方から呼ぶ。"""
    ss = max(1.0, float(supersample))
    pw = int(round(widget.width() * ss))
    ph = int(round(widget.height() * ss))
    return pw + (pw & 1), ph + (ph & 1), ss


def _new_frame_image(pw, ph, ss, alpha=False):
    """1コマぶんの描画先を作る。

    alpha=True は**背景を敷くとき**だけ。画面は背景を描かずに透明の
    まま残すので、入れ物もアルファ付き(ARGB32_Premultiplied)にして、
    毎コマ透明で塗り直してから描く。中身の並びは RGB32 と同じ
    B,G,R,A なので、ffmpeg へは変わらず "bgra" で渡せる。

    Format_RGB32 なのは速さのため。Qt のラスタエンジンが素で扱えるのは
    ARGB32_Premultiplied 系(= RGB32 と同じ B,G,R,X 並び)で、以前使っていた
    RGBA8888 は毎回 非プリマルチプライ経路へ落ちるぶん 2〜3割 遅かった
    (1920x1080 で 17.0ms/コマ → 13.4ms/コマ の実測)。しかも RGB32 は画面の
    バックストア(ARGB32_Premultiplied)と1bitも違わない絵になるので、
    エディタ上で見えているものと動画が完全に一致する。
    ffmpeg 側へは "bgra" として渡す(このメモリ配置そのまま)。

    描画側(GameScreenWidget / ChartPreviewWidget)は毎フレーム全面を塗る
    (WA_OpaquePaintEvent + paintEvent 冒頭の fillRect)ので、毎コマの
    fill() は不要。ただし ss が小数のとき端に 1px 塗り残る可能性があるので、
    最初の1回だけ塗って未初期化メモリを避ける。"""
    img = QImage(pw, ph, (QImage.Format_ARGB32_Premultiplied if alpha
                          else QImage.Format_RGB32))
    # devicePixelRatio を上げると、Qt は同じ論理座標のまま ss 倍の細かさで
    # 描いてくれる(円も文字も本当に高精細になる。単なる拡大ではない)。
    img.setDevicePixelRatio(ss)
    img.fill(0)
    return img


def _record_cmd(pw, ph, fps, canvas_wh, bg, start_sec, total_frames,
                audio_in, queue=64):
    """録画の ffmpeg コマンドの前半(入力・フィルタ・map)を組む。

    **本番(VideoRecording)と見積もり(FrameCostProbe)で同じ関数を使う。**
    以前は見積もりのほうに別の組み立てを持っていて、ジャケットの切り替え・
    背景なしのジャケット・フェードが本番だけに入り、見積もりは古い形の
    まま測っていた。組み立てを1つにしておけば、この先フィルタが増えても
    見積もりは勝手に本番と同じものを測る。

    audio_in は音声の入力の引数(本番は合成した f32、見積もりは無音)。
    違うのは呼び手が足す後ろ(エンコードの出力先)だけ。"""
    # 背景なしでもジャケットがあれば、画面はいつもどおり(背景も描いた
    # 不透明な絵)のまま、ffmpeg でその上へ重ねる(_art_only_filter_complex)。
    art_only = wants_art_only(bg)
    vf = None if (bg or art_only) else _video_filter(canvas_wh, pw, ph)
    cmd = [
        _ffmpeg_exe(), "-v", "error", "-y", "-nostdin",
        # bgra = QImage.Format_RGB32 のメモリ配置そのまま(リトルエンディアンで
        # B,G,R,X の順)。_new_frame_image の説明を参照。
        "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{pw}x{ph}",
        # 入力キューを深くしておくと、こちらの書き込みとエンコードが
        # 重なりやすくなる(既定は浅くて待ちが生じる)。
        "-thread_queue_size", str(int(queue)),
        "-r", str(fps), "-i", "-",
    ]
    pre = 0.0
    if bg:
        # 入力 1 が背景、2 が音声。**背景の音は map しない**
        # (利用者の決定: 音は譜面の曲 + 打音だけ)。
        args, pre = _bg_input_args(bg, start_sec)
        cmd += args
    cmd += list(audio_in)
    # ジャケットは**音のうしろ**。前に入れると -map 2:a がずれる。
    # 歌詞に合わせて切り替えるときは絵の数だけ入力が並ぶ(3, 4, …)。
    art_args, arts = (
        _art_plan(bg, _bg_out_size(canvas_wh, pw, ph)[1])
        if (bg or art_only) else ([], []))
    cmd += art_args
    if bg:
        dur = total_frames / float(fps or 60)
        # 棒を出すときは音を asplit で分けるので、出力の音は
        # 入力そのものではなく [aout] のほうを map する。
        a_out = "[aout]" if wants_wave(bg, 2) else "2:a"
        cmd += ["-filter_complex",
                _bg_filter_complex(canvas_wh, pw, ph, fps, bg, pre, dur,
                                   aud_idx=2, t0=start_sec,
                                   arts=[(3 + i, b, wnd) for i, (b, wnd)
                                         in enumerate(arts)]),
                "-map", "[v]", "-map", a_out]
    elif art_only:
        # 背景の入力が無いので、音が 1、ジャケットが 2 から。
        cmd += ["-filter_complex",
                _art_only_filter_complex(
                    canvas_wh, pw, ph, bg,
                    [(2 + i, b, wnd) for i, (b, wnd) in enumerate(arts)],
                    t0=start_sec, fps=fps),
                "-map", "[v]", "-map", "1:a"]
    if vf:
        cmd += ["-vf", vf]
    return cmd


def add_edge_fades(cmd, sec, dur_sec):
    """_record_cmd の結果へ、動画の頭と終わりを黒から/黒へ sec 秒で明け暗みさせる
    フィルタを足す(終わりは音も)。背景・ジャケットの有無にかかわらず画面全体に掛かる。
    短すぎる動画(sec の2倍以下)はそのまま。"""
    if sec <= 0.001 or dur_sec <= sec * 2:
        return cmd
    cmd = list(cmd)
    out = dur_sec - sec
    v = "fade=t=in:st=0:d=%.3f,fade=t=out:st=%.3f:d=%.3f" % (sec, out, sec)
    a = "afade=t=out:st=%.3f:d=%.3f" % (out, sec)
    if "-filter_complex" not in cmd:
        if "-vf" in cmd:
            cmd[cmd.index("-vf") + 1] += "," + v
        else:
            cmd += ["-vf", v]
        return cmd + ["-af", a]
    maps = [i + 1 for i, c in enumerate(cmd) if c == "-map"]
    src = cmd[maps[1]]
    cmd[cmd.index("-filter_complex") + 1] += ";[v]%s[vedge];%s%s[aedge]" % (
        v, src if src.startswith("[") else "[%s]" % src, a)
    cmd[maps[0]], cmd[maps[1]] = "[vedge]", "[aedge]"
    return cmd


def cost_key(bg):
    """見積もりを測り直すべきかを決める鍵。1コマの重さを変える所だけ。

    背景の有無・種類(動画か絵か)・暗さ・フェード・棒、ジャケットの枚数と
    切り替えの回数、ジャケットの大きさ。置き場所や色、切り替わりの**時刻**は
    入れない — 重さは変わらないのに、歌詞の帯を少し動かすたびに測り直す
    ことになるため。"""
    bg = as_background(bg)
    try:
        fades = _art_fades(bg)
    except Exception:  # noqa: BLE001
        fades = []
    return repr((
        bool(bg), bg.is_image if bg else None,
        round(float(bg.dim), 3) if bg else None,
        round(float(bg.lane), 3) if bg else None,
        (bg.fade_in, bg.fade_out, bg.fade_target) if bg else None,
        (bool(bg.wave), bg.wave_pct) if bg else None,
        bg.motion if bg else None, bg.crowd,
        len(fades), tuple(len(r) for _p, _w, r in fades),
        (round(float(bg.art_pct), 3), int(bg.art_edge)) if fades else None))


#: ジャケットで ffmpeg 側に増える重さ(1コマあたりの倍率)。2026-11-13 に
#: 72 秒の譜面で測った本番の値から: 背景なしでジャケット1枚は +3〜18%
#: (平均 +10%)、切り替え6回(フェード込み)はさらに +1〜12%。背景あり
#: でも同じくらい(+7〜15%)。見積もりの捨て描きでは測れない分(上の
#: FrameCostProbe.ms_per_frame の説明)なので、ここだけ数字で足す。
ART_COST_BASE = 0.10
ART_COST_PER_SWITCH = 0.01
ART_COST_SWITCH_MAX = 0.10


def art_cost_factor(bg):
    """ジャケットの重ね(と切り替えのフェード)で1コマが何倍になるか。"""
    bg = as_background(bg)
    try:
        fades = _art_fades(bg)
    except Exception:  # noqa: BLE001
        return 1.0
    if not fades:
        return 1.0
    switches = sum(len(r) for _p, _w, r in fades)
    return (1.0 + ART_COST_BASE
            + min(ART_COST_SWITCH_MAX, ART_COST_PER_SWITCH * switches))


# 描画の前後にかかる、コマ数によらない分。曲のデコードと音声合成(曲の長さに
# ほぼ比例する)と、仕上げで mp4 の頭へ索引を書き直す(+faststart、ファイルの
# 大きさ = 長さにほぼ比例)ぶん。ffmpeg の中に溜まっていたコマを吐き切るまでの
# 待ちは、見積もりの捨て描きで実際に測る(FrameCostProbe.drain_sec)。
SETUP_PER_SONG_SEC = 0.030
SETUP_FIXED_SEC = 1.5


def estimate_seconds(ms_per_frame, song_seconds, fps, drain_sec=1.0):
    """1コマの実測(ms)から、書き出し全体にかかる秒数を見積もる。

    ms_per_frame は FrameCostProbe の値で、**描く側と ffmpeg の遅いほう**に
    なっている(ffmpeg が追いつかなければパイプへの書き込みが待たされ、その
    待ちごと測るため)。だからエンコードの時間を別に足すと二重に数えることに
    なる。最後に ffmpeg が溜めていたコマを吐き切る待ち(drain_sec)だけは
    コマ数によらないので、別に足す。"""
    frames = max(0.0, float(song_seconds)) * float(fps)
    draw = frames * (max(0.0, float(ms_per_frame)) / 1000.0)
    setup = SETUP_FIXED_SEC + SETUP_PER_SONG_SEC * max(0.0, float(song_seconds))
    return draw + setup + max(0.0, float(drain_sec))


class FrameCostProbe:
    """「この PC・この譜面・この画質・この背景とジャケットで1コマ何ms か」を
    その場で測る。

    固定の係数表(以前の time_factor)を捨てたのは、1コマの重さが PC の速さだけ
    でなく譜面の密度・スキンの有無・supersample・解像度で何倍も動くため。
    書いた本人の PC で測った数字は他所ではまるで当たらない。

    **本番とまったく同じ ffmpeg を裏で回して測る**のが肝。コマンドは本番と
    同じ _record_cmd で組む(違うのは音が無音なのと、出力を -f null で捨てる
    ことだけ)。背景・歌詞ごとのジャケット・切り替わりのフェードも、本番と
    同じ入力・同じフィルタ・同じ時刻で入る。

    **ffmpeg が立ち上がってから測る**。立ち上がり(入力を開く・x264 の
    用意。重い PC だと数秒)のあいだは書き込みが待たされたり、逆に全部が
    入力キューに溜まったりして、数字が何倍にも振れる。ffmpeg の
    -progress の最初の知らせを合図に時計を回す(_ff_started)。

    ジャケットの重ねで ffmpeg 側に増える分は、数十コマの捨て描きでは
    測れない(本番の入力キュー 64 コマに収まってしまい、切り替えのフェード
    は始まりにまとめて絵を作るので逆に何倍にも見える)。そこは本番で
    測った倍率(art_cost_factor)を見積もり側で掛ける。

    測る時間は**時計の経過**で取る(コマとコマのあいだにイベントループへ
    戻っている時間も含む)。本番も同じようにイベントループを挟みながら
    描くので、描画そのものの時間だけを足すと短く出る。

    描く時刻は、区間の中へ散らした数か所で**続けて**数コマずつ。頭は音符が
    無くて軽いので散らす。一方で1コマずつ飛び飛びにすると、x264 には毎コマ
    場面が変わったように見えて本番より重く出るので、続きのコマで描く。

    UI を固めないよう step() で少しずつ進める。描き終えたら ffmpeg が溜めた
    分を吐き切るまでの時間も、待たずに(step のたびに覗いて)測る。
    """

    #: 1か所で続けて描くコマ数。
    _RUN = 6
    #: 吐き切りを待つ上限(秒)。これを過ぎたら殺して、そこまでの値を使う。
    _DRAIN_LIMIT = 8.0
    #: ffmpeg の立ち上がりを待つ上限(秒)。過ぎたら待たずに測り始める。
    _START_LIMIT = 10.0

    def __init__(self, widget, *, supersample=1.0, song_seconds=0.0,
                 warmup=30, samples=36, crf=18, preset="veryfast",
                 background=None, canvas="720p", fps=60, start_sec=0.0):
        self.widget = widget
        self.warmup = max(1, int(warmup))
        self.samples = max(1, int(samples))
        fps = int(fps or 60)
        self.fps = fps
        pw, ph, ss = frame_pixel_size(widget, supersample)
        bg = as_background(background)
        self._bg_alpha = bool(bg)
        self._img = _new_frame_image(pw, ph, ss, alpha=self._bg_alpha)
        self._passthrough = bool(bg) or bg.crowd != (True, True)
        if self._passthrough:
            set_background_passthrough(widget, bool(bg), bg.lane, *bg.crowd)
        # 描く時刻: 区間の 20%〜80% に散らした数か所で、_RUN コマずつ続けて。
        start = float(start_sec)
        span = max(1.0, float(song_seconds))
        # warmup のコマを渡したら、ffmpeg が最初のコマを吐き出すまで待って
        # から時計を回す(_ff_started)。ffmpeg の立ち上がり(入力を開く・
        # x264 の用意と先読み。重い PC だと数秒)のあいだは書き込みが待た
        # されたり、逆に全部キューに溜まったりして、描く側の数字が何倍にも
        # 振れた。本番は数千コマあるので、立ち上がりの分は無視できる。
        total = self._max_total = self.warmup + self.samples
        runs = max(1, -(-total // self._RUN))
        self._times = []
        for r in range(runs):
            at = start + span * (0.2 + 0.6 * r / max(1, runs - 1))
            self._times += [at + k / float(fps) for k in range(self._RUN)]
        self._times = self._times[:total]
        self._i = 0
        self._t_mark = None
        self._first_timed = None
        self._elapsed = 0.0
        self._started = False
        self._closed_at = None
        self.drain_sec = 0.0
        self.done = False
        # ffmpeg の時刻の 0 秒は本番と同じく録画の頭(start_sec)。ジャケットの
        # 出す区間・フェードもその基準で入る。
        #
        # 音は本番と同じく**有限の f32 ファイル**(無音)にして -shortest で
        # 止める。背景なしのジャケットは画面の入力が終わっても絵の入力
        # (-loop 1)が続くので、本番は音の長さで止まっている。以前の見積もり
        # は音を付けておらず、ここで ffmpeg が止まらなかった(親が先に落ちると
        # 誰にも殺されず、CPU を食い続けて残る)。無限の無音(lavfi)を
        # -shortest で止める形も試したが、まれに止まらなくなった。
        # -t は念のための保険。
        dur = total / float(fps)
        self._tmp_dir = tempfile.mkdtemp(prefix="neotja_probe_")
        silent = os.path.join(self._tmp_dir, "silent.f32")
        try:
            with open(silent, "wb") as f:
                f.write(b"\x00" * (8 * int(SAMPLE_RATE * (dur + 1.0))))
        except OSError:
            pass
        cmd = _record_cmd(
            pw, ph, fps, CANVAS_PRESETS.get(canvas), bg, start, total,
            ["-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2",
             "-i", silent])
        cmd += [
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-t", "%.3f" % dur, "-f", "null", "-",
            # 0.1 秒ごとの知らせ。立ち上がったかを見るのに使う(_ff_started)。
            "-progress", "pipe:1", "-stats_period", "0.1", "-nostats",
        ]
        #: ffmpeg が知らせてきた [(時刻, 処理し終えたコマ数)]。
        self._progress = []
        try:
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, **_no_window())
        except OSError:
            # ffmpeg が起動できなくても見積もりは出したい。描画だけの数字に
            # なるぶん短めに出るが、無いよりはるかにまし。
            self._proc = None
        else:
            # 読み手が居ないとパイプが詰まって ffmpeg が止まるので、
            # 別スレッドで読み続ける(Qt には触らない)。
            threading.Thread(target=self._read_progress,
                             args=(self._proc.stdout,), daemon=True).start()
        self._t_begin = time.perf_counter()

    def step(self, count=3) -> bool:
        """最大 count コマ測る。まだ続きがあれば True。"""
        if self.done:
            return False
        if self._closed_at is not None:
            return self._poll_drain()
        if not self._started:
            self.widget.begin_offline_render()
            self._started = True
        total = self._max_total
        end = min(self._i + max(1, int(count)), total)
        while self._i < end:
            if self._first_timed is None and self._i >= self.warmup:
                if (not self._ff_started() and time.perf_counter()
                        - self._t_begin < self._START_LIMIT):
                    break            # まだ立ち上がり中。次の step でまた見る
                # ここから時計を回す。前の step から今までの、イベント
                # ループへ戻っていた時間は数えない(まだ warmup の続き)。
                self._t_mark = time.perf_counter()
                self._first_timed = self._i
            self.widget.set_render_time(self._times[self._i])
            if self._bg_alpha:
                self._img.fill(0)        # 透明。背景は ffmpeg が敷く
            self.widget.render(self._img)
            if self._proc is not None:
                try:
                    self._proc.stdin.write(self._img.constBits())
                except (BrokenPipeError, OSError, ValueError):
                    self._kill()     # 以後は描画だけ測る
            self._i += 1
        if self._t_mark is not None:
            # 時計の経過(イベントループへ戻っていた時間も込み)。
            now = time.perf_counter()
            self._elapsed += now - self._t_mark
            self._t_mark = now
        if self._i < total:
            return True
        self._t_mark = None
        self._release_widget()
        if self._proc is None:
            self._finish()
            return False
        try:
            self._proc.stdin.close()
        except OSError:
            pass
        self._closed_at = time.perf_counter()
        return self._poll_drain()

    def _timed(self):
        """時計を回してから描いたコマ数。"""
        return 0 if self._first_timed is None else self._i - self._first_timed

    def _ff_started(self):
        """ffmpeg が立ち上がって入力を読み始めたか(ffmpeg が無ければ True)。

        -progress の最初の知らせ(frame=0 でもよい)で判断する。x264 は先読みの
        ぶん 20〜40 コマ溜めてから吐き出すので、「1コマ吐いた」を待つと
        warmup を渡しきっても来ないことがある。"""
        return self._proc is None or bool(self._progress)

    def _read_progress(self, pipe):
        """-progress の行から frame=N を拾って、届いた時刻と一緒に貯める。"""
        try:
            for raw in iter(pipe.readline, b""):
                if raw.startswith(b"frame="):
                    try:
                        n = int(raw[6:].strip())
                    except ValueError:
                        continue
                    self._progress.append((time.perf_counter(), n))
        except (OSError, ValueError):
            pass

    def _kill(self):
        """ffmpeg を止めて片付ける(待たない)。"""
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self._tmp_dir:
            _cleanup(self._tmp_dir)
            self._tmp_dir = None

    def _poll_drain(self):
        """ffmpeg が溜めた分を吐き切ったか覗く。終わっていなければ True。"""
        if self._proc is None:
            self._finish()
            return False
        waited = time.perf_counter() - self._closed_at
        if self._proc.poll() is None and waited < self._DRAIN_LIMIT:
            return True
        self.drain_sec = waited
        self._kill()
        self._finish()
        return False

    def _release_widget(self):
        if not self._started:
            return
        self._started = False
        try:
            self.widget.end_offline_render()
        except RuntimeError:
            pass                      # ウィジェットが先に消えていた
        if self._passthrough:
            set_background_passthrough(self.widget, False)
            self._passthrough = False
        self._img = None

    def _finish(self):
        self.done = True
        self._t_end = time.perf_counter()
        self._kill()
        self._release_widget()

    def _teardown(self):
        # 打ち切り。吐き切るのを待つ必要はないので、すぐ殺す(見積もりで
        # 待たされたら本末転倒)。ffmpeg を先に止めてから絵の入れ物を手放す
        # (書き込み中のスレッドが入れ物を読んでいることがあるため)。
        self._kill()
        self._release_widget()
        self.done = True
        self._t_end = time.perf_counter()

    def cancel(self):
        if not self.done:
            self._teardown()

    @property
    def draw_ms_per_frame(self) -> float:
        n = self._timed()
        if n:
            return self._elapsed / n * 1000.0
        # warmup のうちに ffmpeg が固まって打ち切った等で、測った分が無い。
        # 頭からの経過で割る(初回の読み込みぶん重く出るが、出ないよりよい)。
        if self.done and self._i:
            return (self._t_end - self._t_begin) / self._i * 1000.0
        return 0.0

    @property
    def ms_per_frame(self) -> float:
        """1コマの重さ(ms)。時計の経過で測った描く側の数字。

        裏で同じ ffmpeg が走っているので、x264 や背景の重ねに CPU と
        メモリ帯域を取られて描く側が遅くなる分はここに入る。ffmpeg 側の
        速さそのもの(-progress)を採るのはやめた: 切り替えのあるジャケットは
        フェードの流れ(trim)が始まりに絵を何百枚もまとめて作るので、
        数十コマの捨て描きでは ffmpeg 側が本番の 2〜4倍遅く見えた(本番は
        数千コマでならされる)。ジャケットで ffmpeg 側に増える分は
        art_cost_factor で足す。"""
        return self.draw_ms_per_frame

    @property
    def tail_sec(self) -> float:
        """最後に ffmpeg が吐き切るのを待つ分(秒)。"""
        return self.drain_sec


class RecordingPlan:
    """録画の「下ごしらえ」だけを持つ入れ物。曲のデコードと音声の合成の結果。

    VideoRecording から切り出してあるのは、**この部分だけが Qt に一切
    触らない**ため。絵を描くのは GUI スレッドからしかできない(QWidget.render)
    が、曲のデコード(ffmpeg)と音声のオフライン合成(MixerCore)は純粋な
    計算なので、ワーカースレッドで先に済ませておける。3分の曲で 2秒ほど
    かかるところなので、ここを別スレッドへ追い出せると「書き出すボタンを
    押した瞬間にアプリが固まる」のが無くなる。

    出来上がりの音声は先に丸ごと作ってしまう。映像フレーム i と音声サンプルは
    どちらも同じ仮想時計から出るので、途中で何が起きても音ズレは発生しない。
    """

    def __init__(self, tmp_dir, audio_path, start_sec, end_sec, fps, total_frames,
                 mips=None):
        self.tmp_dir = tmp_dir
        self.audio_path = audio_path
        self.start_sec = start_sec
        self.end_sec = end_sec
        self.fps = fps
        self.total_frames = total_frames
        # 音声波形モードの録画で下画面に描く波形(WaveformMips)。要らない
        # ときは None。ここで作るのは、曲の PCM がこの時点にしか無いから
        # (下ごしらえが済むと捨ててしまう)。WaveformMips は Qt に触らない
        # ので、ワーカースレッドで作れる。
        self.mips = mips

    def discard(self):
        """使わずに捨てる(用意し終わる前に中止された等)。一時音声を消す。"""
        if self.tmp_dir:
            _cleanup(self.tmp_dir)
            self.tmp_dir = None


#: 頭から録るときに、曲の前へ足す助走の秒数。
#:
#: いきなり曲が始まると音符が流れ込む様子が入らず、動画として頭が詰まって
#: 見える。ここぶんだけ前から絵を回して、その間は無音にする。
#:
#: 音源より前に音符がある譜面(OFFSET が負)では、その音符も入るように
#: 「いちばん早い音符の3秒前」まで下げる。逆に音符を基準に一律で決めると、
#: イントロの長い曲で頭が切れてしまうので、既定はあくまで音源の3秒前。
RECORD_LEAD_SEC = 3.0


def prepare_recording(*, preview_data, offset, song_path, start_sec=0.0,
                      end_sec=None, fps=60, don_path="", ka_path="",
                      song_volume=0.8, sfx_volume=0.9, hit_sounds=True,
                      cancel=None, want_mips=False,
                      lead_sec=RECORD_LEAD_SEC, multi_previews=None,
                      multi_muted=(), auto_loudness=False, end_voice=None):
    """曲を読み、音声を作り、RecordingPlan を返す。**Qt には触らない**ので
    ワーカースレッドから呼んでよい(GUI スレッドから呼んでも同じ結果)。

    end_voice=(声の wav, 音源の秒) なら、曲の終わりの演出の声をそこへ混ぜる
    (画面の演出と同じ瞬間。GUI スレッドで GameScreen.end_effect_cue から求めて渡す)。

    auto_loudness なら、出来上がった音(曲 + 打音)を丸ごと測り、大きすぎる
    ぶんだけ全体を同じだけ下げる(loudness_gain_db)。途中で音量は変わらない。

    cancel(CancelToken)を渡すと途中で降りられる。降りるときは
    RecordingCancelled を投げ、**作りかけの一時ファイルは自分で片付ける**
    (中止されたということは、受け取って discard() してくれる相手がもう
    居ないため。数十MB の audio.f32 が %TEMP% に居座るのを防ぐ)。"""
    song = decode_song_pcm(song_path, cancel=cancel)
    song_sec = song.shape[0] / float(SAMPLE_RATE) if song.shape[0] else 0.0
    if end_sec is None:
        end_sec = song_sec
    hit_gain = 1.0
    if multi_previews:
        # 同時再生の録画は、並べた難易度ぶんの打音を画面と同じに合流させ、
        # 2本以上なら打音だけ MULTI_HIT_GAIN 倍にする。以前は1つの難易度の
        # 打音しか入っていなかった(2026-11-14)。
        from neotja.preview_dock import MULTI_HIT_GAIN
        hit_times, hit_kinds, live = multi_hit_schedule(
            multi_previews, offset, multi_muted)
        if live >= 2:
            hit_gain = MULTI_HIT_GAIN
    else:
        hit_times, hit_kinds = hit_schedule_from_preview(preview_data, offset)

    # 助走は「頭から録るとき」だけ。範囲を指定して途中だけ録るときに勝手に
    # 前へ伸ばすと、指定した範囲と食い違う。
    lead = max(0.0, float(lead_sec))
    start_sec = float(start_sec)
    if lead > 0.0 and start_sec <= 0.0:
        first = min(hit_times) if hit_times else 0.0
        start_sec = min(0.0, float(first)) - lead
    else:
        start_sec = max(0.0, start_sec)
    end_sec = max(start_sec, float(end_sec))
    if end_sec - start_sec < 1.0 / fps:
        raise RecordingError("録画する範囲が短すぎます。")

    # 0 より前から録るぶんは、音源の頭へ無音を継ぎ足して打音の予定も同じだけ
    # 後ろへずらす。ミキサーは負の位置へ seek できないので、「曲そのものを
    # 遅らせて 0 から回す」という形にして辻褄を合わせる。こうすると音源より
    # 前にある音符の打音もそのまま鳴る。
    pad_sec = max(0.0, -start_sec)
    song_for_audio, at_times = song, hit_times
    if pad_sec > 0.0:
        pad_n = int(round(pad_sec * SAMPLE_RATE))
        ch = song.shape[1] if song.ndim > 1 else 1
        song_for_audio = np.vstack(
            [np.zeros((pad_n, ch), dtype=np.float32), song]) if song.size             else np.zeros((pad_n, 2), dtype=np.float32)
        at_times = [t + pad_sec for t in hit_times]
    # 終わりが音源より後ろ(曲全体の録画は「遅いほう + 5 秒」まで録る)なら、
    # 後ろにも無音を継ぎ足す。ミキサーは曲の終わりで止まり、そこから先の
    # 打音の予定も鳴らさなくなるので、譜面が音源より長いと終わりの音符の
    # 打音が消えてしまう。無音を足しておけば曲は「鳴り続けて」打音も鳴る。
    need_n = int(round((end_sec + pad_sec) * SAMPLE_RATE)) + 1
    have_n = song_for_audio.shape[0]
    if need_n > have_n:
        ch = song_for_audio.shape[1] if song_for_audio.ndim > 1 else 2
        song_for_audio = np.vstack(
            [song_for_audio.reshape(have_n, ch) if have_n else
             np.zeros((0, ch), dtype=np.float32),
             np.zeros((need_n - have_n, ch), dtype=np.float32)])
    audio = render_audio(song_for_audio, at_times, hit_kinds,
                         start_sec=start_sec + pad_sec,
                         end_sec=end_sec + pad_sec,
                         don_path=don_path, ka_path=ka_path,
                         song_volume=song_volume, sfx_volume=sfx_volume,
                         hit_sounds=hit_sounds, cancel=cancel,
                         hit_gain=hit_gain)
    if end_voice:
        mix_end_voice(audio, end_voice[0], end_voice[1], start_sec,
                      sfx_volume=sfx_volume)
    tmp_dir = tempfile.mkdtemp(prefix="neotja_rec_")
    audio_path = os.path.join(tmp_dir, "audio.f32")
    with open(audio_path, "wb") as f:
        f.write(np.ascontiguousarray(audio, dtype=np.float32).tobytes())
    if auto_loudness:
        try:
            found = measure_loudness(audio_path, cancel=cancel)
        except RecordingCancelled:
            _cleanup(tmp_dir)
            raise
        # 測れなかった・無音のときは、そのままの音量で録る。
        gain = loudness_gain_db(*found) if found else 0.0
        if gain < -0.05:
            audio *= np.float32(10.0 ** (gain / 20.0))
            with open(audio_path, "wb") as f:
                f.write(np.ascontiguousarray(audio, dtype=np.float32).tobytes())
    # 波形は曲の PCM からしか作れないので、捨てる前にここで作る。
    mips = None
    if want_mips:
        try:
            from neotja.waveform_data import WaveformMips
            mips = WaveformMips.build(song, SAMPLE_RATE)
        except Exception:  # noqa: BLE001
            # 波形が出ないだけで録画そのものは成立する。ここで諦めない。
            mips = None
    del audio, song, song_for_audio
    plan = RecordingPlan(tmp_dir, audio_path, start_sec, end_sec, int(fps),
                         int(round((end_sec - start_sec) * fps)), mips=mips)
    if cancel is not None and cancel.cancelled:
        # 書き終えた直後に中止された。渡す先がもう居ないので自分で捨てる。
        plan.discard()
        raise RecordingCancelled()
    return plan


class VideoRecording:
    """少しずつ進められる録画セッション。

    **なぜ「少しずつ」なのか**: 絵を描くのは QWidget.render() で、これは Qt の
    決まりで GUI スレッドからしか呼べない(別スレッドから触ると壊れる)。かと
    いって全フレームを一息に描くと、その間ずっとアプリが無反応になる。そこで
    step() で数コマずつ描き、あいだにイベントループへ戻れるようにしてある。
    呼び出し側は QTimer で step() を回し、進捗表示と中止を面倒みる。

    音声は plan(RecordingPlan)として先に用意しておく。plan を渡さなければ
    ここで作る(GUI 無しの同期版・テスト用の従来どおりの呼び方)。
    """

    def __init__(self, widget, out_path, *, plan=None, preview_data=None,
                 offset=0.0, song_path="", start_sec=0.0, end_sec=None, fps=60,
                 canvas="720p", don_path="", ka_path="", song_volume=0.8,
                 sfx_volume=0.9, hit_sounds=True, crf=18, supersample=1,
                 preset="medium", background=None, title="", edge_fade=0.0):
        if plan is None:
            plan = prepare_recording(
                preview_data=preview_data, offset=offset, song_path=song_path,
                start_sec=start_sec, end_sec=end_sec, fps=fps,
                don_path=don_path, ka_path=ka_path, song_volume=song_volume,
                sfx_volume=sfx_volume, hit_sounds=hit_sounds)

        self.widget = widget
        self.out_path = out_path
        # 終わるまでは別の名前へ書く(part_path の説明)。
        self._part = part_path(out_path)
        self.start_sec = plan.start_sec
        self.fps = plan.fps
        self.total_frames = plan.total_frames
        self.frame = 0
        self._done = False
        self._tmp_dir = plan.tmp_dir
        audio_path = plan.audio_path
        fps = plan.fps

        w, h = widget.width(), widget.height()
        if w <= 0 or h <= 0:
            _cleanup(self._tmp_dir)
            raise RecordingError("描画用ウィジェットの大きさが未設定です。")
        # レーンは 908px 幅しかないので、1080p などへ引き伸ばすとぼやける。
        # 描くときの解像度だけ ss 倍にして(=文字も円も細かく描き直される)、
        # ffmpeg 側で目的の大きさへ縮小する。レイアウトは論理座標のままなので
        # 見た目の配置は 1 倍のときと 1px も変わらない。
        # supersample は小数も許す。1080p を ss=1.5 (1280x720 -> 1920x1080) の
        # ように「出力と同じ画素数」で描ければ、ffmpeg 側の lanczos 縮小が丸ごと
        # 不要になり、パイプに流すデータ量も大きく減る(整数丸めだと 2 倍固定に
        # なってしまい、出力の4倍を描いて捨てていた)。
        pw, ph, ss = frame_pixel_size(widget, supersample)
        canvas_wh = CANVAS_PRESETS.get(canvas, CANVAS_PRESETS["720p"])
        # 背景を敷くときは、画面を透明のまま描いて ffmpeg の overlay で
        # 重ねる。**背景なしの経路は今までどおり**(RGB32・-vf)。
        bg = as_background(background)
        self._bg_alpha = bool(bg)
        self._passthrough = False
        # 入力・フィルタ・map は見積もり(FrameCostProbe)と同じ関数で組む。
        cmd = _record_cmd(
            pw, ph, fps, canvas_wh, bg, self.start_sec, self.total_frames,
            ["-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2",
             "-i", audio_path])
        cmd = add_edge_fades(cmd, float(edge_fade or 0.0),
                             self.total_frames / float(self.fps))
        cmd += [
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-movflags", "+faststart",
        ]
        # 動画タイトル(録画の窓で入れたもの)を mp4 の title に書く。再生ソフトや
        # 投稿先がファイル名ではなくこちらを題名として出すことがあるため。
        # 改行は1行に潰す(ffmpeg の metadata は1行の値として扱われる)。
        title = " ".join(str(title or "").split())
        if title:
            cmd += ["-metadata", f"title={title}"]
        cmd.append(self._part)
        try:
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, **_no_window())
        except OSError as e:
            _cleanup(self._tmp_dir)
            raise RecordingError(f"ffmpeg を起動できませんでした: {e}") from e

        self._img = _new_frame_image(pw, ph, ss, alpha=self._bg_alpha)
        if self._bg_alpha or bg.crowd != (True, True):
            set_background_passthrough(widget, self._bg_alpha, bg.lane, *bg.crowd)
            self._passthrough = True
        widget.begin_offline_render()

    def step(self, max_frames=8) -> bool:
        """最大 max_frames コマ進める。まだ続きがあれば True。

        ffmpeg 側が落ちたときはそこで打ち切り、finish() が理由を報告する。"""
        if self._done:
            return False
        end = min(self.frame + max(1, int(max_frames)), self.total_frames)
        while self.frame < end:
            self.widget.set_render_time(self.start_sec + self.frame / float(self.fps))
            if self._bg_alpha:
                self._img.fill(0)        # 透明。背景は ffmpeg が敷く
            self.widget.render(self._img)
            try:
                self._proc.stdin.write(self._img.constBits())
            except (BrokenPipeError, OSError):
                self._done = True
                return False
            self.frame += 1
        if self.frame >= self.total_frames:
            self._done = True
            return False
        return True

    def finish(self) -> str:
        """書き出しを閉じ、確かめてから保存先の名前にする。

        失敗していれば RecordingError(元の動画はそのまま)。戻りは実際に
        保存した道で、元の動画が開かれていたときは別の名前になる。"""
        err, code = self._teardown()
        if code != 0:
            _unlink(self._part)
            text = (err or b"").decode("utf-8", "replace").strip()
            if "No space left" in text:
                raise RecordingError("保存先の空き容量が足りなくなりました。")
            msg = text.splitlines()
            raise RecordingError("動画の書き出しに失敗しました: " + (msg[-1] if msg else "原因不明"))
        bad = check_video(self._part, self.total_frames / float(self.fps))
        if bad:
            _unlink(self._part)
            raise RecordingError("動画の書き出しに失敗しました: " + bad)
        self.out_path = _put_in_place(self._part, self.out_path)
        return self.out_path

    def abort(self):
        """中止する。書きかけの出力は残さない(上書き前の動画はそのまま)。

        ffmpeg は**待たずに殺す**。出来上がりは捨てるので吐き切らせる意味が
        なく、しかも背景なし+ジャケットの経路は1コマも描かずに止めると
        ffmpeg が終わらない(画面の入力が空のままでは、ジャケットの絵
        (-loop 1)と音だけでは出力が始まらず、閉じもしない)。以前は
        ここで終わりを待っていたので、書き出しの直後に中止すると後始末が
        返らず「中止しています...」のまま固まった(2026-11-13 に見つけた)。"""
        self._teardown(kill=True)
        _unlink(self._part)

    def detach_widget(self):
        """描画用ウィジェットを offline モードから戻す。**GUI スレッド専用**。

        finish()/abort() から切り離してあるのは、そちらをワーカースレッドへ
        回せるようにするため。ffmpeg がファイルを閉じ切るのを待つ数百 ms は
        Qt に一切関係ないので裏でやれるが、ウィジェットに触るこの一行だけは
        GUI スレッドに残さなければならない。先にここを呼んでおけば、
        _teardown はスレッドの区別なく呼べる。"""
        if getattr(self, "_widget_detached", False):
            return
        self._widget_detached = True
        if getattr(self, "_passthrough", False):
            set_background_passthrough(self.widget, False)
            self._passthrough = False
        try:
            self.widget.end_offline_render()
        except RuntimeError:
            pass                      # ウィジェットが先に消えていた

    def _teardown(self, kill=False):
        if getattr(self, "_torn", False):
            return b"", self._proc.returncode
        self._torn = True
        self._done = True
        self.detach_widget()
        if kill:
            # 先に殺す(abort の説明)。stdin を閉じるより前にしないと、
            # 閉じたあと stderr の読みで終わらない ffmpeg を待つことになる。
            try:
                self._proc.kill()
            except OSError:
                pass
        try:
            self._proc.stdin.close()
        except OSError:
            pass
        err = self._proc.stderr.read()
        self._proc.wait()
        self._proc.stderr.close()
        _cleanup(self._tmp_dir)
        return err, self._proc.returncode


def _cleanup(tmp_dir):
    try:
        for name in os.listdir(tmp_dir):
            _unlink(os.path.join(tmp_dir, name))
        os.rmdir(tmp_dir)
    except OSError:
        pass


def _unlink(path):
    try:
        os.remove(path)
    except OSError:
        pass
