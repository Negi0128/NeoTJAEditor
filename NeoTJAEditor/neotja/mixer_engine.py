"""単一のソフトウェアミキサーによる再生パス(sounddevice / WASAPI)。

これまでの再生は QMediaPlayer(曲) + QSoundEffect(打音・メトロノーム) の
2つの独立したクロックで動いていたため、両者のズレを BPM 依存の経験的な
レイテンシ補正で埋め合わせる必要があった。ここでは PeepoDrumKit と同じく、
曲と効果音をすべて1つのコールバックでサンプル単位でミックスする。効果音は
出力ブロック内の正確なサンプル位置に前もってスケジュールされるので、打音の
タイミング誤差は原理的に発生しない(補正の概念そのものが不要)。

構成:
- MixerCore: Qt にもデバイスにも依存しない純粋なミキサー本体。render(frames)
  が (frames, 2) float32 を返す。全タイミングロジックはここにあり、実機なしで
  単体テストできる(scratchpad/test_mixer.py)。
- MixerAudioEngine: MixerCore + sd.OutputStream を包み、AudioEngine と同じ
  シグナル/メソッドを提供する drop-in なファサード。打音/メトロノームは
  .hit_sounds / .metronome アダプタとして露出し、preview_dock の差分を最小化する。

スレッド安全性: sd のコールバックスレッドと GUI スレッドの間は「コマンド
キュー(collections.deque)」でやりとりする。GUI 側は append、render 側は
ブロック先頭で popleft してから音を作る(どちらも CPython の GIL 下で原子的)。
read_pos・イベントのカーソル・発音中ボイスなどの可変状態は render スレッド
だけが触るので競合しない。render 内では大きな配列確保やファイル I/O をしない
(出力バッファは事前確保、効果音はビューのスライスで足し込むだけ)。
"""

import bisect
import os
import time
import traceback
import wave
from collections import deque

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QMediaPlayer

from neotja.audio_engine import ensure_don_wav, ensure_ka_wav, ensure_click_wav

_MAX_VOICES = 32
_MAX_BLOCK = 4096
#: 同じ効果音(ドン / カッ / メトロノーム)を同時に鳴らせる数。
#: 打音の素材は 0.8 秒ほどあり、16分の連打では前の音の尾が残ったまま次が乗る。
#: 上限が全体の 32 しか無かったので密な譜面では 32 本に張り付き、打音だけで
#: 峰が 5 倍まで行って音が割れていた。重なった尾は新しい打音にかき消されて
#: 聞こえないので、数を絞っても聞こえ方はほとんど変わらない。
_MAX_VOICES_PER_SOUND = 4
#: 追い出すボイスを消すまでの長さ(秒)。ぶつ切りにすると波形が途中で
#: 途切れて「プチッ」と鳴るので、ごく短く絞ってから消す。
_EVICT_FADE_SEC = 0.005


def list_output_devices():
    """選択できる音声出力デバイスの一覧 [(name, label)]。name は settings.json の
    audio_output_device にそのまま入る識別子(番号ではなく名前で持つ — 番号は
    再起動や機器の抜き差しで簡単に変わるため)。label は UI 表示用に
    ホストAPI名を添えたもの。sounddevice が無ければ空リスト。

    同じ機器が MME / WASAPI / DirectSound と複数のホストAPIから見えるのは
    普通なので、名前が重複したものはひとつにまとめる。

    **WASAPI のものを先に拾う。** 以前は見つけた順(PortAudio は MME ->
    DirectSound -> WASAPI の順に並べる)で最初のものを採っていたので、
    必ず MME の名前が残っていた。MME の名前は 31 文字で切り詰められる
    (「test (4- High Definition Audio」)ため WASAPI 側のフル名と一致せず、
    _find_output_device の「WASAPI 優先」が一度も効いていなかった。
    結果として常に MME 経由で開いていて、遅延が 91ms あった(WASAPI なら
    22ms)。
    同じ機器の MME 名は WASAPI 名の頭と一致するので、それも重複として落とす。"""
    try:
        import sounddevice as sd
    except Exception:  # noqa: BLE001
        return []
    try:
        hostapis = sd.query_hostapis()
        devices = sd.query_devices()
    except Exception:  # noqa: BLE001
        return []
    cands = []
    for dev in devices:
        try:
            if int(dev.get("max_output_channels", 0)) < 1:
                continue
            name = str(dev.get("name", "")).strip()
        except Exception:  # noqa: BLE001
            continue
        if not name:
            continue
        try:
            host = hostapis[int(dev.get("hostapi", 0))]["name"]
        except Exception:  # noqa: BLE001
            host = ""
        cands.append((0 if "WASAPI" in host else 1, name, host))
    cands.sort(key=lambda c: c[0])          # WASAPI を先頭へ(安定ソート)
    out = []
    seen = []
    for _rank, name, host in cands:
        if name in seen:
            continue
        # 切り詰められた MME 名は、先に拾ったフル名の頭と一致する。
        if _looks_truncated(name) and any(f.startswith(name) for f in seen):
            continue
        seen.append(name)
        out.append((name, f"{name} ({host})" if host else name))
    return out


#: MME はデバイス名を 31 文字で切る(Win32 の WAVEOUTCAPS.szPname が32文字)。
#: 前後の空白を落とすと 29〜31 文字になる。
_MME_NAME_MIN_TRUNCATED = 29


def _looks_truncated(name: str) -> bool:
    """MME で切り詰められた名前かもしれない長さか。"""
    return len(name or "") >= _MME_NAME_MIN_TRUNCATED


def _find_output_device(sd, name: str):
    """デバイス名から (index, samplerate, ホストAPI名) を引く。無ければ None。
    WASAPI のものを優先する(排他モード等でこのアプリが使いたいのは大抵そちら)。

    **完全一致で見つからなければ前方一致も見る。** 12.1.6 までは設定に
    MME の切り詰め名(「test (4- High Definition Audio」)が保存されていた。
    それをそのまま WASAPI のフル名へつなぐための移行措置。短い名前で
    勝手に別の機器へつながないよう、切り詰めらしい長さのときだけ。
    """
    if not name:
        return None
    try:
        hostapis = sd.query_hostapis()
        devices = sd.query_devices()
    except Exception:  # noqa: BLE001
        return None

    def _scan(match):
        best = None
        for i, dev in enumerate(devices):
            if int(dev.get("max_output_channels", 0)) < 1:
                continue
            if not match(str(dev.get("name", "")).strip()):
                continue
            try:
                host = hostapis[int(dev.get("hostapi", 0))]["name"]
            except Exception:  # noqa: BLE001
                host = ""
            cand = (i, int(dev.get("default_samplerate") or 48000), host)
            if "WASAPI" in host:
                return cand
            if best is None:
                best = cand
        return best

    hit = _scan(lambda n: n == name)
    if hit is not None and "WASAPI" in hit[2]:
        return hit
    if _looks_truncated(name):
        # 完全一致が MME にしか無い(=保存されていたのが切り詰め名)なら、
        # 頭が一致する WASAPI のフル名を探す。
        full = _scan(lambda n: n != name and n.startswith(name))
        if full is not None and "WASAPI" in full[2]:
            return full
        if hit is None:
            return full
    return hit


def canonical_output_name(name: str) -> str:
    """設定に保存されている名前を、いまの一覧に並ぶ名前へ直す。

    MME の切り詰め名が残っている設定を、環境設定ダイアログで正しい項目に
    合わせるのに使う(保存すればフル名へ置き換わり、移行が済む)。
    見つからなければ渡された名前をそのまま返す。
    """
    if not name:
        return name
    listed = [n for n, _label in list_output_devices()]
    if name in listed:
        return name
    if _looks_truncated(name):
        for n in listed:
            if n.startswith(name):
                return n
    return name


# ----------------------------------------------------------------------
# WAV 読み込み / リサンプル(いずれも load 時のみ。render では呼ばない)
# ----------------------------------------------------------------------
def _load_wav_stereo(path: str):
    """stdlib の wave で WAV を (frames, 2) float32 として読み込む。8/16/24/32bit
    PCM に対応。モノラルは左右複製、多チャンネルは先頭2chを採用。読めなければ
    (None, sr)。"""
    try:
        with wave.open(path, "rb") as w:
            nch = w.getnchannels()
            sw = w.getsampwidth()
            sr = w.getframerate()
            raw = w.readframes(w.getnframes())
    except Exception:
        return None, 44100

    if sw == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8)
        n = b.size // 3 * 3
        b = b[:n].reshape(-1, 3).astype(np.int32)
        val = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        val = np.where(val & 0x800000, val - 0x1000000, val)
        a = val.astype(np.float32) / 8388608.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        return None, sr

    nch = max(1, nch)
    fc = a.size // nch
    if fc == 0:
        return None, sr
    a = a[: fc * nch].reshape(fc, nch)
    if nch == 1:
        st = np.repeat(a, 2, axis=1)
    else:
        st = a[:, :2]
    return np.ascontiguousarray(st, dtype=np.float32), sr


def _resample_linear(x: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """(N, 2) float32 を線形補間で src_sr -> dst_sr にリサンプル。"""
    if x is None or x.shape[0] == 0:
        return np.zeros((0, 2), dtype=np.float32)
    if src_sr == dst_sr:
        return np.ascontiguousarray(x, dtype=np.float32)
    n = x.shape[0]
    m = int(round(n * dst_sr / float(src_sr)))
    if m <= 0:
        return np.zeros((0, 2), dtype=np.float32)
    idx = np.arange(m, dtype=np.float64) * (src_sr / float(dst_sr))
    i0 = np.floor(idx).astype(np.int64)
    frac = (idx - i0).astype(np.float32)[:, None]
    i0 = np.clip(i0, 0, n - 1)
    i1 = np.clip(i0 + 1, 0, n - 1)
    return np.ascontiguousarray(x[i0] * (1.0 - frac) + x[i1] * frac, dtype=np.float32)


def _load_sfx_or_none(path: str, device_sr: int):
    """読めれば device_sr の (M, 2) float32、壊れていて解釈できなければ None。
    「読めなかった」ことを呼び出し側が区別できるようにするための版
    (存在しないファイルと同じく合成音へフォールバックさせたい)。

    **WAV 以外もそのまま読める。** System の打音は ogg(TNDE-R/Sounds/Taiko/
    <音色>/dong.ogg, ka.ogg)なので、wave で読めなかったら曲と同じ ffmpeg の
    デコードへ回す。以前は wav しか読めず、System をスキンとして読んでいるのに
    打音だけ別途 wav を用意する格好になっていた(利用者の指摘 2026-10-02)。"""
    st, sr = _load_wav_stereo(path)
    if st is None:
        # wav で読めないものは ffmpeg で wav へ直してから読む(ogg 等)。
        # **曲用の decode_stereo_ffmpeg は使わない** — あちらは -ac 2 なので、
        # モノラルの打音をステレオへ広げるときに ffmpeg が -3dB かけてしまい、
        # 音が小さくなる(skin_cache.decoded_wav_for の説明を参照)。
        try:
            from neotja import skin_cache
            got = skin_cache.decoded_wav_for(path)
        except Exception:  # noqa: BLE001
            got = ""
        if not got:
            return None
        st, sr = _load_wav_stereo(got)
        if st is None:
            return None
    return _resample_linear(st, sr, device_sr)


def _load_sfx(path: str, device_sr: int) -> np.ndarray:
    pcm = _load_sfx_or_none(path, device_sr)
    if pcm is None:
        return np.zeros((1, 2), dtype=np.float32)
    return pcm


# ----------------------------------------------------------------------
# MixerCore: デバイス非依存の純粋ミキサー
# ----------------------------------------------------------------------
class MixerCore:
    """出力1フレームごとに read_pos を song_sr/device_sr*rate だけ進め、曲を
    線形補間で読み出しつつ、スケジュールされた効果音をブロック内の正確な
    サンプル位置から発音する。Qt・sounddevice に一切依存しないので、実機なしで
    render() を直接叩いてテストできる。"""

    def __init__(self, device_sr: int, max_block: int = _MAX_BLOCK):
        self.device_sr = int(device_sr)
        self._alloc_scratch(max(1, int(max_block)))

        # --- 曲 ---
        self.song = None            # (N, 2) float32 or None
        self.song_sr = 44100
        self.read_pos = 0.0         # 曲フレーム単位(float)
        self.rate = 1.0
        self.playing = False
        self.ended = False          # 曲末尾に到達した(GUI側がポーリングして通知)

        # --- 音量 ---
        self.vol_song = 0.8
        self.vol_sfx = 0.9
        self.vol_metro = 0.9
        self.vol_master = 1.0
        # 打音だけに掛ける倍率(メトロノームには掛けない)。同時再生で 1.5 に
        # する(preview_dock.MULTI_HIT_GAIN)。vol_* と違って 1.0 を超えてよい
        # ので別に持つ。超えたぶんは最後のリミッターが 0.98 に収める。
        self.hit_gain = 1.0
        # リミッターがいま掛けているゲイン。1.0 = 何もしていない。
        self._lim_gain = 1.0

        # --- 効果音バンク(すべて device_sr の (M, 2) float32)---
        self.bank = {
            "don": np.zeros((1, 2), dtype=np.float32),
            "ka": np.zeros((1, 2), dtype=np.float32),
            "click": np.zeros((1, 2), dtype=np.float32),
        }

        # --- スケジュール(いずれも音声時間 seconds でソート済み)---
        self.hit_times = []
        self.hit_kinds = []         # 'don'/'ka' の並列リスト
        self.metro_times = []
        self.hit_enabled = True
        self.metro_enabled = False
        # f/j のリード再生用。この音声時刻より前の打音だけ、カーソルは進めた
        # まま発音を飛ばす(_HitSoundAdapter.set_mute_before 参照)。
        self.hit_mute_before = None
        self._hit_cursor = 0
        self._metro_cursor = 0

        # --- 発音中ボイス: [pcm, pos(int), is_metro(bool), delay(int),
        #                    fade(int: 追い出し中の残りサンプル、0 = していない)] ---
        self.voices = []

        # --- コマンドキュー(GUI -> render)---
        self._cmds = deque()

    # ---- スクラッチバッファ(render 内で確保しないための事前確保)----
    def _alloc_scratch(self, cap: int):
        """render() が使う一時配列を最大ブロック長ぶんまとめて確保する。
        モジュール冒頭の「render 内では大きな配列確保をしない」という約束を
        守るため、曲の線形補間に必要な作業領域はすべてここに置き、
        毎ブロック numpy の out= で使い回す。"""
        self._cap = cap
        self._out = np.zeros((cap, 2), dtype=np.float32)
        # 出力フレーム番号 0..cap-1。inc を掛けるだけなので一度作れば不変。
        self._k = np.arange(cap, dtype=np.float64)
        self._pos = np.zeros(cap, dtype=np.float64)      # 曲フレーム位置(小数)
        self._posf = np.zeros(cap, dtype=np.float64)     # floor(pos)
        self._i0 = np.zeros(cap, dtype=np.int64)         # 補間の左側インデックス
        self._i1 = np.zeros(cap, dtype=np.int64)         # 同 右側 (= i0 + 1)
        self._frac64 = np.zeros(cap, dtype=np.float64)   # pos - i0 (倍精度)
        self._frac = np.zeros((cap, 1), dtype=np.float32)   # 同 単精度・列ベクトル
        self._inv_frac = np.zeros((cap, 1), dtype=np.float32)  # 1 - frac
        self._g0 = np.zeros((cap, 2), dtype=np.float32)   # song[i0]
        self._g1 = np.zeros((cap, 2), dtype=np.float32)   # song[i1]
        self._abs = np.zeros((cap, 2), dtype=np.float32)  # リミッターの峰取り用
        self._ramp = np.zeros((cap, 1), dtype=np.float32)  # 同 ゲインの傾き

    def _ensure_capacity(self, frames: int):
        if frames > self._cap:
            self._alloc_scratch(int(frames))

    # ---- GUI スレッドから呼ぶ(append のみ)----
    def post(self, cmd):
        self._cmds.append(cmd)

    # ---- コマンド適用(render スレッド上)----
    def _drain_commands(self):
        while self._cmds:
            cmd = self._cmds.popleft()
            op = cmd[0]
            if op == "seek":
                self._apply_seek(cmd[1])
                self._fade_end_voices()
                # 沈んだままシーク先の頭を小さく出さない。飛んだ先の音は
                # 直前の音とつながっていないので、掛けていた減衰も持ち越さない。
                self._lim_gain = 1.0
            elif op == "play":
                self.ended = False
                self.playing = True
                self._recompute_cursors()
                self._lim_gain = 1.0
            elif op == "pause":
                self.playing = False
                self._fade_end_voices()
            elif op == "rate":
                self.rate = max(0.25, min(2.0, float(cmd[1])))
            elif op == "vol":
                setattr(self, "vol_" + cmd[1], max(0.0, min(1.0, float(cmd[2]))))
            elif op == "hit_gain":
                self.hit_gain = max(0.0, min(2.0, float(cmd[1])))
            elif op == "hit_sched":
                self.hit_times = cmd[1]
                self.hit_kinds = cmd[2]
                self._recompute_cursors()
            elif op == "metro_sched":
                self.metro_times = cmd[1]
                self._recompute_cursors()
            elif op == "hit_enabled":
                self.hit_enabled = bool(cmd[1])
            elif op == "hit_mute_before":
                self.hit_mute_before = None if cmd[1] is None else float(cmd[1])
            elif op == "metro_enabled":
                self.metro_enabled = bool(cmd[1])
            elif op == "sfx":
                self.bank[cmd[1]] = cmd[2]
                if cmd[1] in ("don", "ka"):
                    # 大音符の上乗せぶん(hit_events)。元の音を BIG_HIT_EXTRA 倍に。
                    pcm = cmd[2]
                    self.bank[cmd[1] + BIG_SUFFIX] = (
                        None if pcm is None
                        else (pcm * BIG_HIT_EXTRA).astype(np.float32))
            elif op == "sfx_now":
                # 機能1(エディタでのノーツ入力音): hit_times/hit_kinds の
                # スケジュールには一切触れず、ボイスを直接1つ生やすだけ。
                # 再生中でも停止中でも動作し、スケジュール済み打音や
                # read_pos には影響しない。F1トグル(hit_enabled)はここでも
                # 尊重する - コマンドは順序通り処理されるので、直前に届いた
                # "hit_enabled" コマンドとの整合も保たれる。
                if self.hit_enabled:
                    self._spawn(self.bank.get(cmd[1]), 0, False)
            elif op == "ui_now":
                # Player の操作音(ピ・ドン)。sfx_now と同じく今すぐ1つ鳴らすが、
                # 打音の ON/OFF(F1 の hit_enabled)は見ない — 操作の手応えで
                # あって譜面の打音ではないため。Editor はこの命令を使わない。
                self._spawn(self.bank.get(cmd[1]), 0, False)
            elif op == "song":
                self.song = cmd[1]
                self.song_sr = int(cmd[2])
                self.read_pos = 0.0
                self.ended = False
                self.voices = []
                self._recompute_cursors()
            elif op == "song_swap":
                # 中身だけ差し替える(位置・鳴っている効果音はそのまま)。
                # NeoTJAPlayer の試聴で、先に読んだ一部分から全体へ移るとき。
                old_sr = self.song_sr
                self.song = cmd[1]
                self.song_sr = int(cmd[2])
                if old_sr and old_sr != self.song_sr:
                    self.read_pos = self.read_pos * self.song_sr / float(old_sr)
                n = self.song.shape[0] if self.song is not None else 0
                self.read_pos = float(max(0.0, min(self.read_pos, n)))
                self._recompute_cursors()

    def _apply_seek(self, frame: float):
        n = self.song.shape[0] if self.song is not None else 0
        self.read_pos = float(max(0, min(frame, n)))
        self.ended = False
        # 発音中のボイスは消さずに自然に鳴らし切る。以前はシークのたびに
        # self.voices=[] で全消去していたため、小節移動キーの操作音(ドン/カ)が
        # 直後のシークで途切れて「一瞬だけ聞こえる」状態になっていた。飛び越えた
        # 効果音を鳴らさない(バースト防止)のは _recompute_cursors のカーソル
        # スキップで担保されるので、ここでの全消去は不要。
        self._recompute_cursors()

    def _recompute_cursors(self):
        # 現在位置より前のイベントは「消費済み」とし、以降のみ発音対象にする。
        t = self.read_pos / self.song_sr if self.song_sr else 0.0
        self._hit_cursor = bisect.bisect_left(self.hit_times, t)
        self._metro_cursor = bisect.bisect_left(self.metro_times, t)

    # ---- ボイス生成 ----
    def _fade_end_voices(self):
        """曲の終わりの演出の声(bank の "end_*")を、追い出しと同じ短い
        フェードで消す。止めた・シークしたときに呼ぶ。

        効果音は止めても最後まで鳴らす作り(打音の余韻をぶつっと切らない)
        だが、終わりの声は4〜7秒あるので、止めたあとも鳴り続けてしまう。"""
        ends = [pcm for k, pcm in self.bank.items()
                if isinstance(k, str) and k.startswith("end_") and pcm is not None]
        if not ends:
            return
        fade = max(1, int(self.device_sr * _EVICT_FADE_SEC))
        for v in self.voices:
            if v[4] == 0 and any(v[0] is pcm for pcm in ends):
                v[4] = fade

    def _spawn(self, pcm: np.ndarray, offset: int, is_metro: bool):
        """ボイスを1本足す。要素は [pcm, 読み位置, メトロノームか, 開始の遅れ,
        フェードの残り(0 = フェードしていない)]。"""
        if pcm is None or pcm.shape[0] == 0:
            return
        # 同じ素材が鳴りすぎていたら、いちばん古いものを短く絞って消す。
        # フェード中のものは数えない(もう消えていく途中なので)。
        same = [v for v in self.voices if v[0] is pcm and v[4] == 0]
        if len(same) >= _MAX_VOICES_PER_SOUND:
            same[0][4] = max(1, int(self.device_sr * _EVICT_FADE_SEC))
        if len(self.voices) >= _MAX_VOICES:
            self.voices.pop(0)     # 最古を奪う(ここまで来るのは想定外の保険)
        self.voices.append([pcm, 0, is_metro, int(offset), 0])

    def _fire_events(self, times, kinds, cursor_attr, is_metro, enabled,
                     block_start_time, block_end_time, frames, mute_before=None):
        cursor = getattr(self, cursor_attr)
        ntimes = len(times)
        while cursor < ntimes and times[cursor] < block_end_time:
            et = times[cursor]
            if mute_before is not None and et < mute_before:
                cursor += 1
                continue
            if et >= block_start_time and enabled and frames > 0:
                # 出力フレーム k の音声時間は (read_pos + inc*k)/song_sr。これを
                # et について解くと k = (et - block_start_time)*device_sr/rate。
                offset = int(round((et - block_start_time) * self.device_sr / self.rate))
                # ブロックの終端ちょうどに来たイベントは、丸めで offset が
                # frames になる(ループ条件 et < block_end_time は浮動小数の
                # 都合で通ってしまう)。以前はこれを範囲外として捨てていたため、
                # ブロック長の倍数の時刻に置かれた打音だけが 1曲に十数個
                # 無音になっていた。ここに来た時点で「このブロックのイベント」
                # なのは確定なので、端へ寄せて必ず鳴らす。ずれても最大1サンプル
                # (48kHz で 0.02ms)で、聴いて分かる差にはならない。
                offset = min(frames - 1, max(0, offset))
                pcm = self.bank["click"] if is_metro else self.bank.get(kinds[cursor], None)
                self._spawn(pcm, offset, is_metro)
            cursor += 1
        setattr(self, cursor_attr, cursor)

    # ---- 出力1ブロック生成 ----
    def render(self, frames: int) -> np.ndarray:
        self._ensure_capacity(frames)
        out = self._out[:frames]
        out[:] = 0.0

        self._drain_commands()

        # --- 曲本体 + イベント発火(再生中のみ)---
        if self.playing and self.song is not None and self.song_sr > 0:
            song = self.song
            n = song.shape[0]
            inc = self.song_sr / float(self.device_sr) * self.rate
            block_start_time = self.read_pos / self.song_sr
            end_pos = self.read_pos + inc * frames
            block_end_time = end_pos / self.song_sr

            # 以下、事前確保したスクラッチだけを out= で使い回す(新規確保なし)。
            # 計算そのものは
            #     pos = read_pos + inc*k ; i0 = floor(pos) ; f = pos - i0
            #     out = song[i0]*(1-f) + song[i0+1]*f
            # と、演算の順序も型も従来のベクトル式と1対1で同じ。
            #
            # inc は必ず正(rate は 0.25..2.0 にクランプ済み、song_sr>0)で
            # read_pos >= 0 なので pos は単調増加かつ非負。よって従来の
            # valid = (i0 >= 0) & (i0 < n-1) は必ず先頭からの連続区間になり、
            # その長さは searchsorted 一発で求まる。
            k = self._k[:frames]
            pos = self._pos[:frames]
            np.multiply(k, inc, out=pos)
            np.add(pos, self.read_pos, out=pos)

            posf = self._posf[:frames]
            np.floor(pos, out=posf)
            i0 = self._i0[:frames]
            np.copyto(i0, posf, casting="unsafe")

            m = int(np.searchsorted(i0, n - 1, side="left"))
            if m > 0:
                iv = i0[:m]
                i1 = self._i1[:m]
                np.add(iv, 1, out=i1)

                f64 = self._frac64[:m]
                np.subtract(pos[:m], iv, out=f64)
                fv = self._frac[:m]
                np.copyto(fv[:, 0], f64, casting="unsafe")   # float64 -> float32
                inv = self._inv_frac[:m]
                np.subtract(np.float32(1.0), fv, out=inv)

                g0 = self._g0[:m]
                g1 = self._g1[:m]
                np.take(song, iv, axis=0, out=g0, mode="clip")
                np.take(song, i1, axis=0, out=g1, mode="clip")
                np.multiply(g0, inv, out=g0)
                np.multiply(g1, fv, out=g1)
                np.add(g0, g1, out=out[:m])
            out *= (self.vol_song * self.vol_master)

            # イベントはカーソルを常に前進させる(無効でも消費)。有効なときだけ
            # 発音するので、途中で ON にしても溜まった打音がバーストしない。
            self._fire_events(self.hit_times, self.hit_kinds, "_hit_cursor", False,
                              self.hit_enabled, block_start_time, block_end_time, frames,
                              mute_before=self.hit_mute_before)
            self._fire_events(self.metro_times, None, "_metro_cursor", True,
                              self.metro_enabled, block_start_time, block_end_time, frames)

            self.read_pos = end_pos
            if end_pos >= n - 1:
                self.read_pos = float(n)
                self.playing = False
                self.ended = True

        # --- 効果音ボイス(停止中でも鳴らして減衰を残す)---
        # (下の足し込みのあと、_limit() で 1.0 に収める)
        if self.voices:
            master = self.vol_master
            fade_total = max(1, int(self.device_sr * _EVICT_FADE_SEC))
            gain_sfx = self.vol_sfx * self.hit_gain * master
            gain_metro = self.vol_metro * master
            remaining = []
            for v in self.voices:
                pcm, vpos, is_metro, delay, fade = v
                start = delay
                if start >= frames:
                    v[3] = delay - frames
                    remaining.append(v)
                    continue
                avail = pcm.shape[0] - vpos
                nmix = min(avail, frames - start)
                if fade > 0:
                    # 追い出し中。残りのフェード長で打ち切る。
                    nmix = min(nmix, fade)
                if nmix > 0:
                    gain = gain_metro if is_metro else gain_sfx
                    seg = pcm[vpos:vpos + nmix] * gain
                    if fade > 0:
                        # 全体 fade_total サンプルかけて 1 -> 0 へ。残り fade から
                        # 数えるので、ブロックをまたいでも続きから下がる
                        # (分母を「残り」にすると2ブロック目で 1.0 に跳ね戻る)。
                        seg *= (np.arange(fade, fade - nmix, -1,
                                          dtype=np.float32) / np.float32(fade_total)
                                )[:, None]
                        v[4] = fade - nmix
                    out[start:start + nmix] += seg
                    v[1] = vpos + nmix
                v[3] = 0
                if fade > 0 and v[4] <= 0:
                    continue                    # 絞りきった。捨てる
                if v[1] < pcm.shape[0]:
                    remaining.append(v)
            self.voices = remaining

        self._limit(out, frames)
        return out

    #: リミッターが目指す上限。1.0 ぴったりだと丸めで超えることがある。
    LIMIT_CEILING = 0.98
    #: 下げたゲインを戻す速さ。**512サンプルあたり**の倍率で持つ。
    #: 速すぎると音が波打って聞こえ、遅すぎると1発の打音のあと曲がしばらく
    #: 小さいままになる。デバイスが1回に要求してくるサンプル数は環境で違う
    #: (このマシンは 480、256 や 1024 のこともある)ので、ブロック数ではなく
    #: **時間**で揃える — でないと同じ設定でも機械によって復帰の速さが
    #: 3倍変わる。1.02/512サンプルで、-6dB からの復帰が約 0.35 秒。
    LIMIT_RELEASE = 1.02
    LIMIT_RELEASE_FRAMES = 512.0

    def _limit(self, out, frames):
        """足し合わせた結果を 1.0 に収める。

        **なぜ要るか。** 曲と打音をそのまま足しているので、合計は簡単に
        1.0 を超える。超えたぶんはデバイス側で切られて歪む(実測: 密な譜面
        では打音だけで 5.0 まで行く。`don.wav` が 0.83 秒あり、16分の連打で
        尾を引いたまま次が乗って同時発音が 32 本に張り付くため)。音量を
        下げても重なった音も一緒に下がるだけなので、比率は変わらない —
        「全体を小さくしても密なところだけ割れ続ける」状態だった。

        **先読みはしない。** 1ブロック先を見るやり方だと確実に収まるが、
        その1ブロック(約10ms)ぶん音が遅れる。譜面を合わせる道具で音を
        遅らせたくない。代わりに「このブロックの峰」から必要なゲインを出し、
        **下げるときは即座に、戻すときはゆっくり**掛ける。ブロックの両端とも
        必要なゲイン以下にするので、途中も超えない(線形の傾きなので両端の
        大きいほうを越えない)。

        割れない場面では何もしない(ゲイン 1.0 のまま)。実測で、割れる曲は
        -0.19dB、割れない曲は 0.00dB。
        """
        n = int(frames)
        if n <= 0:
            return
        blk = out[:n]
        peak = float(np.abs(blk, out=self._abs[:n]).max())
        # 戻しの倍率。ブロックの長さぶんだけ進める(上の説明を参照)。
        rel = self.LIMIT_RELEASE ** (n / self.LIMIT_RELEASE_FRAMES)
        if peak <= 1e-9:
            self._lim_gain = min(1.0, self._lim_gain * rel)
            return
        allowed = min(1.0, self.LIMIT_CEILING / peak)
        # 下げは即座に(このブロックの頭から効かせる)。戻しは少しずつ。
        g0 = min(self._lim_gain, allowed)
        g1 = min(self._lim_gain * rel, 1.0, allowed)
        self._lim_gain = g1
        if g0 >= 1.0 and g1 >= 1.0:
            return                      # 何もしなくてよい場面(大多数)
        if g0 == g1:
            blk *= np.float32(g0)
        else:
            ramp = self._ramp[:n]
            ramp[:, 0] = np.linspace(g0, g1, n, dtype=np.float32)
            blk *= ramp
        # 念のための最終段。上の計算で超えないはずだが、浮動小数の誤差まで
        # デバイスへ渡さない。
        np.clip(blk, -1.0, 1.0, out=blk)


# ----------------------------------------------------------------------
# 打音 / メトロノーム アダプタ(preview_dock が使う set_* を MixerCore へ転送)
# ----------------------------------------------------------------------
#: 大音符の打音は1打の何倍の大きさにするか、から1を引いたもの。2つ目の音を
#: この倍率で重ねる(同じ音・同じ時刻なので足し算でそのまま 1+これ 倍になる)。
#: はじめは同じ音を2つで2倍だったが、1.5倍くらいに(利用者の指定 2026-12-04)。
BIG_HIT_EXTRA = 0.5
BIG_SUFFIX = "_big"


def hit_events(notes, offset: float):
    """打音の予定 [(譜面時刻, 文字, BPM)] → [(音声時刻, 音の種類)](昇順)。

    - "1"/"3" はドン、"2"/"4" はカ、"P" は風船の割れる音。
    - 大音符("3"/"4")は同じ音をもう1つ、BIG_HIT_EXTRA 倍の大きさで重ねる
      (両手で叩く。合わせて 1.5 倍。利用者の指定 2026-12-04)。連打・風船の
      刻みは "1" で入ってくるので1つのまま。

    画面(_HitSoundAdapter)と録画(recorder)の両方がここを通る。"""
    out = []
    for t, c, _bpm in (notes or []):
        a = t - offset
        if c == "P":
            out.append((a, "pop"))
            continue
        kind = "don" if c in "13" else "ka"
        out.append((a, kind))
        if c in "34":
            out.append((a, kind + BIG_SUFFIX))
    out.sort()
    return out


class _HitSoundAdapter:
    """HitSoundEngine と同じ呼び出し面(set_schedule/set_sound_files/set_enabled/
    set_playback_rate/check_and_play)を持つが、実体は MixerCore への薄い転送。
    ミキサー経路では打音はサンプル単位で前もってスケジュールされるため、
    レイテンシ補正も 16ms tick からの check_and_play も不要(check_and_play は
    no-op)。"""

    def __init__(self, engine: "MixerAudioEngine"):
        self._engine = engine
        self.enabled = True

    def set_schedule(self, notes, offset: float):
        # notes: [(chart_time, char, bpm)]。音声時間 = chart_time - OFFSET。
        # 補正は一切かけない(原理的に不要)。char in "13" は面(ドン)、他は縁(カッ)。
        # "P" は風船の割れる音(preview_dock.POP_CHAR)。打音と同じ予定表に
        # 載せ、同じ出口・同じ音量で鳴らす(利用者の指定 2026-12-04)。
        # 大音符は2つ同時(hit_events)。
        pairs = hit_events(notes, offset)
        times = [p[0] for p in pairs]
        kinds = [p[1] for p in pairs]
        self._engine.core.post(("hit_sched", times, kinds))

    def set_sound_files(self, don_path: str, ka_path: str):
        self._engine._reload_hit_bank(don_path, ka_path)

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        self._engine.core.post(("hit_enabled", bool(enabled)))

    def set_mute_before(self, audio_time):
        """この音声時刻より前の打音だけ発音を飛ばす(None で解除)。

        f/j のリード再生用。以前はリードの間 set_enabled(False) にして、開始
        位置に着いた時点で戻していたが、ミキサーは打音をサンプル単位で先に
        並べているので、戻すコマンドが届く頃には開始位置ちょうどの1打目を
        通り過ぎており、その1打が鳴らなかった。再生を始める前に「ここより
        前だけ黙らせる」と決めておけば、この取りこぼしが起きない。"""
        self._engine.core.post(("hit_mute_before",
                                None if audio_time is None else float(audio_time)))

    def set_playback_rate(self, rate: float):
        # ミキサーではスケジュールは音声時間のまま正しいので何もしない。
        pass

    def check_and_play(self, audio_time_sec: float):
        pass

    def play_once(self, kind: str):
        """指定した SFX ('don'/'ka') を今すぐ1回だけ鳴らす(機能1: エディタで
        ノーツ文字を打鍵した瞬間のプレビュー音)。hit_times/hit_kinds の
        スケジュールにもカーソルにも触れないコマンド('sfx_now')を投げるだけ
        なので、再生中のスケジュール済み打音やサンプル精度のタイミングを
        一切乱さない。F1トグル(このアダプタの enabled)を尊重する。SE音量は
        MixerCore.render() 側の vol_sfx がボイス全体に一様にかかるので、
        ここで別途扱う必要はない。"""
        if not self.enabled:
            return
        self._engine.core.post(("sfx_now", kind))


class _MetronomeAdapter:
    def __init__(self, engine: "MixerAudioEngine"):
        self._engine = engine
        self.enabled = False

    def set_schedule(self, chart_clicks, offset: float):
        # chart_clicks: [(chart_time, is_measure_start)]。音声時間 = chart_time - OFFSET。
        times = sorted(t - offset for t, _is_measure in (chart_clicks or []))
        self._engine.core.post(("metro_sched", times))

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        self._engine.core.post(("metro_enabled", bool(enabled)))

    def set_playback_rate(self, rate: float):
        pass

    def on_position_changed(self, ms: int):
        # ミキサーが内部でサンプル単位に処理するので positionChanged 駆動は不要。
        pass


# ----------------------------------------------------------------------
# MixerAudioEngine: AudioEngine と drop-in 互換のファサード
# ----------------------------------------------------------------------
class MixerAudioEngine(QObject):
    """AudioEngine(QMediaPlayer ラッパ)と同じシグナル/メソッドを提供しつつ、
    実体は sounddevice の単一ミキサー。打音/メトロノームは .hit_sounds /
    .metronome アダプタとして露出する。ストリームが開けなければ __init__ が
    例外を投げるので、preview_dock 側でレガシー三点セットへフォールバックできる。"""

    positionChanged = Signal(int)        # ms
    durationChanged = Signal(int)        # ms
    playingChanged = Signal(bool)
    mediaStatusChanged = Signal(object)  # QMediaPlayer.MediaStatus 互換
    audioError = Signal(str)             # 音声コールバックが死んだ(1回だけ)
    sfxLoadFailed = Signal(str)          # 打音WAVを解釈できず合成音に戻した
    outputRecovered = Signal(str)        # 止まった出力を自動で開き直した(結果の文)

    #: 排他モードのブロック(フレーム)。48kHz で 4ms。
    EXCLUSIVE_BLOCK = 192
    _exclusive = False
    _suspended = False

    def __init__(self, parent=None, device_name: str = ""):
        super().__init__(parent)
        import sounddevice as sd  # ここで ImportError ならフォールバックさせる
        self._sd = sd

        # 使いたい出力デバイス名(空 = 既定)。settings.json の audio_output_device。
        self._device_name = device_name or ""
        # 打音WAVのパスを覚えておく。デバイスを開き直してサンプリングレートが
        # 変わったとき、バンクをそのレートで読み直す必要があるため。
        self._hit_paths = ("", "")
        # ワイヤレス調整(出力遅延の補正、ms)。position() に足すだけ — 曲も打音も
        # メトロノームも同じストリームから出るので、この1つで全部まとめてずれる。
        self._output_offset_ms = 0.0

        # render が例外を投げたときの受け渡し。コールバック側は「例外オブジェクトを
        # 1つ置いてフラグを立てる」だけ(I/O もフォーマットもしない)。GUI 側の
        # タイマがそれを拾って一度だけ audioError を出す。
        self._render_exc = None
        self._render_failed = False
        self._render_reported = False

        self._stream, self.device_sr, self._latency_ms = self._open_stream(sd)
        self.core = MixerCore(self.device_sr)

        self.hit_sounds = _HitSoundAdapter(self)
        self.metronome = _MetronomeAdapter(self)

        self._playing = False
        self._duration_ms = 0
        self._song_frames = 0
        self._song_sr = 44100
        self._loaded = False

        # 既定の効果音バンク(合成音)を読み込む。set_sound_files で差し替え可能。
        self._reload_hit_bank("", "")
        self.core.post(("sfx", "click", _load_sfx(ensure_click_wav(), self.device_sr)))

        # GUI 側の位置通知タイマ(~60Hz)。再生中に positionChanged を出し、曲末尾
        # 到達もここでポーリングして検知する。
        self._pos_timer = QTimer(self)
        self._pos_timer.setInterval(16)
        self._pos_timer.timeout.connect(self._on_pos_tick)

        # 音声コールバックの死活監視。_pos_timer は再生中しか回らないので、
        # 停止中に起きた失敗も拾えるよう常時回す軽いタイマを別に持つ。
        self._err_timer = QTimer(self)
        self._err_timer.setInterval(500)
        self._err_timer.timeout.connect(self._check_render_error)
        self._err_timer.start()

        # 出力そのものの死活監視。スリープからの復帰や USB の抜き差しで
        # デバイスが消えると、ストリームは黙って止まる(コールバックが
        # 呼ばれなくなる)。以前はそれに気づく仕組みが無く、利用者が
        # 「音声を再接続」を押すまで無音のままだった。
        self._cb_count = 0
        self._cb_seen = -1
        self._cb_stall = 0
        self._last_recover = 0.0
        self._recover_gap = self.RECOVER_MIN_GAP_SEC
        self._recover_failed_notified = False
        self._closed = False
        self._health_timer = QTimer(self)
        self._health_timer.setInterval(1000)
        self._health_timer.timeout.connect(self._check_stream_alive)
        self._health_timer.start()

        self._stream.start()

    @staticmethod
    def _host_of(sd, dev_index):
        """デバイス番号からホストAPI名を引く。分からなければ空文字。"""
        try:
            info = sd.query_devices(dev_index)
            return str(sd.query_hostapis()[int(info.get("hostapi", 0))]["name"])
        except Exception:  # noqa: BLE001
            return ""

    # ---- ストリームを開く(指定デバイス -> WASAPI native -> default -> auto_convert@44100)----
    def _open_stream(self, sd):
        attempts = []

        def _wasapi_kw(dev_index, host):
            """auto_convert 付きの保険。**WASAPI のときだけ**付ける。

            WASAPI 専用の設定なので、MME や DirectSound のデバイスに渡すと
            PortAudio が -9984(Incompatible host API specific stream info)で
            必ず弾く。以前は相手を見ずに付けていたので、この保険は一度も
            働かないまま毎回失敗していた。
            """
            if "WASAPI" not in (host or ""):
                return None
            try:
                kw = dict(samplerate=44100, channels=2, dtype="float32",
                          latency="low",
                          extra_settings=sd.WasapiSettings(auto_convert=True))
                if dev_index is not None:
                    kw["device"] = dev_index
                return kw
            except Exception:  # noqa: BLE001
                return None

        # 0) 明示的に選ばれたデバイス(settings.json の audio_output_device)。
        #    見つからなければ以下の既定デバイスの試行へ落ちる。
        picked_attempts = 0
        picked = _find_output_device(sd, self._device_name)
        exclusive = self._exclusive_attempts(sd, picked) if self._exclusive else []
        attempts += exclusive
        if picked is not None:
            dev, native_sr, host = picked
            attempts.append(dict(device=dev, samplerate=native_sr,
                                 channels=2, dtype="float32", latency="low"))
            kw = _wasapi_kw(dev, host)
            if kw is not None:
                attempts.append(kw)
        # ここまでが「選ばれたデバイス」の試行。これより後で開けたなら、
        # 望みどおりの口ではない。
        picked_attempts = len(attempts) if picked is not None else 0

        # 1) WASAPI ホストの既定出力デバイスをネイティブレートで low latency
        try:
            wasapi = None
            for i, ha in enumerate(sd.query_hostapis()):
                if "WASAPI" in ha["name"]:
                    wasapi = (i, ha)
                    break
            if wasapi is not None:
                dev = wasapi[1].get("default_output_device", -1)
                if dev is not None and dev >= 0:
                    info = sd.query_devices(dev)
                    native_sr = int(info.get("default_samplerate") or 48000)
                    attempts.append(dict(device=dev, samplerate=native_sr,
                                         channels=2, dtype="float32", latency="low"))
        except Exception:
            pass

        # 2) 既定デバイス/ホスト
        try:
            info = sd.query_devices(kind="output")
            default_sr = int(info.get("default_samplerate") or 48000)
        except Exception:
            default_sr = 48000
        attempts.append(dict(samplerate=default_sr, channels=2, dtype="float32", latency="low"))

        # 3) auto_convert 付き 44100(WASAPI が 44100 を直接開けない場合の保険)
        try:
            info = sd.query_devices(kind="output")
            kw = _wasapi_kw(None, self._host_of(sd, info.get("index")))
            if kw is not None:
                attempts.append(kw)
        except Exception:  # noqa: BLE001
            pass

        # **どこで開けたのかを必ず残す。** 選んだデバイスが使えずに既定へ
        # 落ちても、以前は何も伝わらず無言で別の口から鳴っていた
        # (「時々内蔵音声に切り替わる」の正体がこれだった)。
        self.output_info = {}
        last_err = None
        errors = []
        for i, kw in enumerate(attempts):
            try:
                stream = sd.OutputStream(callback=self._callback, **kw)
                latency_ms = float(getattr(stream, "latency", 0.0) or 0.0) * 1000.0
                dev_index = kw.get("device")
                if dev_index is None:
                    dev_index = getattr(stream, "device", None)
                try:
                    dev_name = str(sd.query_devices(dev_index).get("name", "?"))
                except Exception:  # noqa: BLE001
                    dev_name = "?"
                self.output_info = {
                    "name": dev_name,
                    "host": self._host_of(sd, dev_index),
                    "samplerate": int(stream.samplerate),
                    "latency_ms": latency_ms,
                    "exclusive": i < len(exclusive),
                    # 選ばれたデバイスで開けたか。
                    "as_requested": bool(picked is not None
                                         and i < picked_attempts),
                    "requested": self._device_name or "",
                    "errors": errors,
                }
                return stream, int(stream.samplerate), latency_ms
            except Exception as e:  # noqa: BLE001
                last_err = e
                errors.append(str(e))
                continue
        raise RuntimeError(f"出力ストリームを開けませんでした: {last_err}")

    def _exclusive_attempts(self, sd, picked):
        """WASAPI 排他で開く試行。WASAPI の口が無ければ空(= 共有で開く)。

        排他は機器のそのままのレートでしか開けないことが多いので、既定の
        レートから順に試す。ほかのアプリが掴んでいれば全部失敗して共有へ落ちる。"""
        try:
            if picked is not None:
                dev, native_sr, host = picked
                if "WASAPI" not in (host or ""):
                    return []
            else:
                ha = next(h for h in sd.query_hostapis() if "WASAPI" in h["name"])
                dev = ha.get("default_output_device", -1)
                if dev is None or dev < 0:
                    return []
                native_sr = int(sd.query_devices(dev).get("default_samplerate") or 48000)
            out = []
            for sr in dict.fromkeys((native_sr, 48000, 44100)):
                for block in (self.EXCLUSIVE_BLOCK, 0):
                    out.append(dict(device=dev, samplerate=sr, channels=2, dtype="float32",
                                    latency="low", blocksize=block,
                                    extra_settings=sd.WasapiSettings(exclusive=True)))
            return out
        except Exception:  # noqa: BLE001
            return []

    def is_exclusive(self):
        """いま排他で開けているか。"""
        return bool((getattr(self, "output_info", None) or {}).get("exclusive"))

    def set_exclusive(self, on):
        """WASAPI 排他モードを入れる・切る。頼んだとおりに開けたら True。

        排他では機器をこのストリームだけが掴む。同じプロセスのほかの
        ストリームは先に suspend() しておくこと。"""
        on = bool(on)
        if on == self._exclusive and on == self.is_exclusive():
            return True
        self._exclusive = on
        ok, _msg = self.reopen_stream()
        return ok and self.is_exclusive() == on

    def suspend(self):
        """出力を手放す(別のストリームが排他で開くため)。監視も止める。"""
        if self._suspended or self._closed:
            return
        if self._playing:
            self.pause()
        self._suspended = True
        self._health_timer.stop()
        for fn in (self._stream.stop, self._stream.close):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def resume(self):
        """suspend() から戻す。"""
        if not self._suspended or self._closed:
            return
        self._suspended = False
        self.reopen_stream()
        self._cb_seen = self._cb_count
        self._cb_stall = 0
        self._health_timer.start()

    def describe_output(self):
        """いまどこから音を出しているかの1行。分からなければ空文字。"""
        info = getattr(self, "output_info", None) or {}
        if not info:
            return ""
        host = info.get("host") or ""
        return "音声出力: %s%s %dHz" % (
            info.get("name", "?"), " (%s)" % host if host else "",
            int(info.get("samplerate") or 0))

    def output_fallback_notice(self):
        """選んだデバイスで開けず別の口へ落ちたときの説明。無ければ空文字。"""
        info = getattr(self, "output_info", None) or {}
        want = info.get("requested") or ""
        if not want or info.get("as_requested"):
            return ""
        got = info.get("name", "") or "既定のデバイス"
        errors = info.get("errors") or []
        if got == want:
            # 同じ機器の別の開き方で通った。落ちたとは言えないので、
            # 「A を開けなかったので A で再生します」にならないようにする。
            return ""
        if not errors:
            # 選んだ機器の試行が1つも無かった = 一覧に居なかった(つながって
            # いない)。「開けなかった」ではなく「見つからない」と言う。
            return ("設定の出力デバイス「%s」が見つからないため、%s で再生します。"
                    % (want, got))
        return ("設定の出力デバイス「%s」を開けなかったため、%s で再生します。（%s）"
                % (want, got, errors[0]))

    # ---- sd コールバック(render に委譲するだけ)----
    def _callback(self, outdata, frames, time_info, status):  # noqa: ARG002
        # 生きている印。GUI 側の _check_stream_alive が、これが進まなくなった
        # ことで「出力が止まった」と気づく(整数の加算だけなので実時間を邪魔しない)。
        self._cb_count += 1
        try:
            buf = self.core.render(frames)
            outdata[:] = buf
        except Exception as e:  # noqa: BLE001
            # 無音を出して落ちないようにするのは従来通り。ただし以前は例外を
            # 完全に握り潰していたため、render のバグが「音量が0になった?」と
            # しか見えない永久無音になっていた。ここでは例外を1つ置くだけに
            # 留め(I/O もトレース整形もしない = リアルタイムスレッドを止めない)、
            # 通知は GUI スレッドのタイマに任せる。2回目以降は上書きしない。
            outdata.fill(0)
            if not self._render_failed:
                self._render_exc = e
                self._render_failed = True

    # ---- 効果音バンク差し替え ----
    def _reload_hit_bank(self, don_path: str, ka_path: str):
        # HitSoundEngine.set_sound_files と同じ解決順: 指定 WAV(存在すれば)->合成音。
        self._hit_paths = (don_path or "", ka_path or "")
        self._load_one_sfx("don", don_path, ensure_don_wav)
        self._load_one_sfx("ka", ka_path, ensure_ka_wav)
        self._load_pop_sfx()

    def _load_pop_sfx(self):
        """風船の割れる音(skin/balloon.wav)を "pop" に積む。無ければ空
        (割れても音は出ない — 以前の QSoundEffect と同じ)。"""
        pcm = None
        try:
            from neotja import settings as settings_mod
            path = os.path.join(str(settings_mod.skin_dir()), "balloon.wav")
            if os.path.exists(path):
                pcm = _load_sfx_or_none(path, self.device_sr)
        except Exception:  # noqa: BLE001
            pcm = None
        self.core.post(("sfx", "pop", pcm))

    def _load_one_sfx(self, slot: str, path: str, synth_factory):
        """指定された打音 WAV を読む。ファイルが無いときだけでなく、あっても
        壊れていて解釈できないときも合成音へフォールバックする。以前は後者が
        「1サンプルの無音」になっていて、打音だけが理由もわからず消えていた。"""
        if path and os.path.exists(path):
            pcm = _load_sfx_or_none(path, self.device_sr)
            if pcm is not None:
                self.core.post(("sfx", slot, pcm))
                return
            self.sfxLoadFailed.emit(os.path.basename(path))
        self.core.post(("sfx", slot, _load_sfx(synth_factory(), self.device_sr)))

    # ---- AudioEngine 互換 API ----
    def load(self, path: str):
        # 曲 PCM は preview_dock 側の SongDecodeWorker から set_song_pcm で届く。
        # ここでは読み込み中状態にリセットするだけ。
        self._loaded = False
        self._duration_ms = 0
        self._playing = False
        self.core.post(("pause",))
        self.core.post(("seek", 0))
        self.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.LoadingMedia)

    def set_song_pcm(self, pcm: np.ndarray, sr: int, keep_position: bool = False):
        """デコード済みステレオ PCM をミキサーに渡す(preview_dock から)。

        keep_position=True は位置を頭へ戻さずに中身だけ差し替える(Player の
        試聴で、先に読んだ一部分から全体へ移るとき)。既定は今までどおり。"""
        if pcm is None or pcm.shape[0] == 0:
            self.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.InvalidMedia)
            return
        pcm = np.ascontiguousarray(pcm, dtype=np.float32)
        self._song_frames = pcm.shape[0]
        self._song_sr = int(sr)
        self._duration_ms = int(self._song_frames / float(sr) * 1000.0)
        self.core.post(("song_swap" if keep_position else "song", pcm, int(sr)))
        self._loaded = True
        self.durationChanged.emit(self._duration_ms)
        self.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.LoadedMedia)
        self._emit_position()

    def play(self):
        if not self._loaded:
            return
        # 末尾で止まっている場合は先頭付近へ戻さず、そのまま。QMediaPlayer と同様。
        self.core.post(("play",))
        if not self._playing:
            self._playing = True
            self.playingChanged.emit(True)
        self._pos_timer.start()

    def pause(self):
        self.core.post(("pause",))
        if self._playing:
            self._playing = False
            self.playingChanged.emit(False)
        self._pos_timer.stop()
        self._emit_position()

    def stop(self):
        self.pause()
        self.seek(0)

    def toggle_play_pause(self):
        if self._playing:
            self.pause()
        else:
            self.play()

    def seek(self, ms: int):
        frame = int(max(0, ms) / 1000.0 * self._song_sr)
        self.core.post(("seek", frame))
        self._emit_position()

    def set_playback_rate(self, rate: float):
        self.core.post(("rate", float(rate)))

    def set_volume(self, volume: float):
        self.core.post(("vol", "song", float(volume)))

    def set_sfx_volume(self, volume: float):
        v = max(0.0, min(1.0, float(volume)))
        self.core.post(("vol", "sfx", v))
        self.core.post(("vol", "metro", v))

    def set_hit_gain(self, gain: float):
        """打音だけの倍率(1.0 = そのまま)。同時再生のときに使う。"""
        self.core.post(("hit_gain", float(gain)))

    def set_master_volume(self, volume: float):
        """マスターボリューム。MixerCore.render() が曲にもボイス(打音/メトロ
        ノーム)にも一様に掛けるので、ここに投げるだけで全部に効く。"""
        self.core.post(("vol", "master", max(0.0, min(1.0, float(volume)))))

    def set_output_offset_ms(self, ms: float):
        """ワイヤレス調整(出力遅延の補正)。正の値 = 出力がその ms だけ遅れて
        耳に届くとみなす。

        ミキサー経路では曲・打音・メトロノームがすべて同じストリームの同じ
        コールバックから出るので、Bluetooth の遅延は3つに等しく乗り、音どうしの
        相対関係はずれない。ずれるのは「音と画面」だけ。したがって、報告する
        再生位置をこのぶん余計に手前へ戻す(= 既存の出力レイテンシ補正
        _latency_ms と同じ扱いにする)のが、3つまとめて一律にずらすことと同じに
        なる。打音のサンプル単位スケジュール自体には手を触れないので、既存の
        タイミング精度も壊れない。"""
        self._output_offset_ms = float(ms)

    def position(self) -> int:
        if self._song_sr <= 0:
            return 0
        # 出力レイテンシ分だけ引いて、耳に聞こえる音と視覚を合わせる。低速再生では
        # 音声時間の進みが遅くなるので rate を掛けて実時間レイテンシを音声時間へ換算。
        # ワイヤレス調整も同じ「実時間の出力遅れ」なので、同じ扱いで足し込む。
        ms = self.core.read_pos / self._song_sr * 1000.0
        ms -= (self._latency_ms + self._output_offset_ms) * self.core.rate
        return int(max(0.0, ms))

    # ---- 出力デバイスの開き直し / 選択 ----
    def output_device_name(self) -> str:
        return self._device_name

    #: 何回続けてコールバックが進まなければ「止まった」とみなすか(1秒刻み)。
    #: 1回だけだと、重い処理で一瞬詰まっただけのときも開き直してしまう。
    STALL_TICKS = 2
    #: 開き直しを試す最短の間隔(秒)。デバイスが消えたままのとき、毎秒
    #: 開き直そうとして重くならないように。
    RECOVER_MIN_GAP_SEC = 3.0

    #: 失敗し続けるときの間隔の上限(秒)。倍々に延ばしてここで止める。
    RECOVER_MAX_GAP_SEC = 60.0

    def _check_stream_alive(self):
        """出力が止まっていたら開き直す(GUI スレッド、1秒ごと)。"""
        if getattr(self, "_closed", False):
            return
        stream = getattr(self, "_stream", None)
        if stream is None:
            return
        try:
            active = bool(stream.active)
        except Exception:  # noqa: BLE001
            active = False
        count = self._cb_count
        if active and count != self._cb_seen:
            self._cb_seen = count
            self._cb_stall = 0
            return
        self._cb_stall += 1
        if active and self._cb_stall < self.STALL_TICKS:
            return
        now = time.monotonic()
        if now - self._last_recover < self._recover_gap:
            return
        self._last_recover = now
        self._cb_stall = 0
        # デバイスの一覧から読み直す — PortAudio は一覧を起動時に1回しか
        # 読まないので、そのままでは挿し直した機器が見えない。
        ok, msg = self.reopen_stream(rescan=True)
        self._cb_seen = self._cb_count
        if ok:
            self._recover_gap = self.RECOVER_MIN_GAP_SEC
            self._recover_failed_notified = False
            self.outputRecovered.emit("音声出力が止まったため開き直しました。 " + msg)
            return
        # 開けないまま。デバイスが消えたままなら何度試しても同じなので、
        # 間隔を倍々に延ばす(以前は3秒ごとに PortAudio の初期化し直しと
        # トーストが無期限に続いていた)。知らせるのは最初の1回だけ。
        self._recover_gap = min(self.RECOVER_MAX_GAP_SEC, self._recover_gap * 2.0)
        if not self._recover_failed_notified:
            self._recover_failed_notified = True
            self.outputRecovered.emit(
                "音声出力が止まり、開き直せませんでした。 " + msg
                + " 機器をつなぎ直したら「音声を再接続」を押してください。")

    def _rescan_devices(self):
        """PortAudio を初期化し直して、デバイスの一覧を読み直す。

        **ストリームを閉じてから呼ぶこと。** 初期化し直すと、開いている
        ストリームはすべて無効になる。挿し直した USB 機器や、スリープ明けに
        番号が変わった機器を見えるようにするためのもの。
        """
        sd = self._sd
        try:
            sd._terminate()
        except Exception:  # noqa: BLE001
            pass
        try:
            sd._initialize()
        except Exception:  # noqa: BLE001
            pass

    def reopen_stream(self, device_name=None, rescan=False):
        """音声出力を開き直す。(成功したか, メッセージ) を返す。

        WASAPI 排他モードへの切替などで PortAudio のストリームが死ぬと、以後
        いくら再生しても無音になる。MixerCore は再生位置・音量・スケジュール・
        発音中ボイスをすべて自分で持っていてデバイスには依存しないので、
        ストリームだけ差し替えれば状態はそのまま復帰できる。唯一デバイス依存
        なのは効果音バンク(device_sr へリサンプル済み)とレンダのレート換算なので、
        サンプリングレートが変わったときだけバンクを読み直す。

        開けなかったときは停止状態にして False を返す(黙って無音にしない)。"""
        if device_name is not None:
            self._device_name = device_name or ""

        was_playing = self._playing
        # 古いストリームは何があっても手放す。閉じられなくても先へ進む
        # (開き直せないより、開き直しを試みるほうがまし)。
        try:
            self._stream.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._stream.close()
        except Exception:  # noqa: BLE001
            pass
        if rescan:
            self._rescan_devices()

        try:
            stream, device_sr, latency_ms = self._open_stream(self._sd)
        except Exception as e:  # noqa: BLE001
            # 開けなかった: 再生中だったなら止めた状態で戻し、UI に伝える。
            self.core.post(("pause",))
            if self._playing:
                self._playing = False
                self.playingChanged.emit(False)
            self._pos_timer.stop()
            return False, f"音声デバイスを開けませんでした: {e}"

        self._stream = stream
        self._latency_ms = latency_ms
        if device_sr != self.device_sr:
            # 効果音は device_sr へリサンプル済みなので、レートが変わったら
            # 読み直さないとピッチも長さも狂う。
            self.device_sr = device_sr
            self.core.device_sr = device_sr
            self._reload_hit_bank(*self._hit_paths)
            self.core.post(("sfx", "click", _load_sfx(ensure_click_wav(), device_sr)))

        # コールバックが死んでいた場合の後始末: 監視フラグを戻し、次に何かあれば
        # またちゃんと通知が出るようにする。
        self._render_exc = None
        self._render_failed = False
        self._render_reported = False
        self._err_timer.start()

        try:
            self._stream.start()
        except Exception as e:  # noqa: BLE001
            self.core.post(("pause",))
            if self._playing:
                self._playing = False
                self.playingChanged.emit(False)
            self._pos_timer.stop()
            return False, f"音声ストリームを開始できませんでした: {e}"

        # 再生位置(core.read_pos)もスケジュールも触っていないので、再生中
        # だったならそのまま続きから鳴らし直すだけでよい。
        if was_playing:
            self.core.post(("play",))
            self._pos_timer.start()
        # どこで開いたのかを正直に返す。指定のデバイスが見つからなかったときに
        # 「開き直しました(その名前)」と言うと、指定どおりに繋がったように読めて
        # しまうので、既定へ落ちたことをはっきり書く。
        # 「見つかるか」ではなく **実際にどこで開けたか** から答える。
        # 名前が一覧にあっても他のアプリが掴んでいて開けないことがあり、
        # 以前はその場合に「開き直しました(その名前)」と嘘を言っていた。
        notice = self.output_fallback_notice()
        if notice:
            return True, notice
        desc = self.describe_output()
        if not self._device_name:
            return True, "音声出力を開き直しました(既定のデバイス)。" + (
                " " + desc if desc else "")
        return True, "音声出力を開き直しました。" + (desc or self._device_name)

    def duration(self) -> int:
        return self._duration_ms

    def is_playing(self) -> bool:
        return self._playing

    # ---- 内部 ----
    def _emit_position(self):
        self.positionChanged.emit(self.position())

    def _check_render_error(self):
        """GUI スレッド側。コールバックが立てたフラグを見て、一度だけ通知する。
        トレースの整形(重い)もここでやる - コールバック内では絶対にしない。"""
        if not self._render_failed or self._render_reported:
            return
        self._render_reported = True
        self._err_timer.stop()
        exc = self._render_exc
        try:
            traceback.print_exception(type(exc), exc, exc.__traceback__)
        except Exception:  # noqa: BLE001
            pass
        self.audioError.emit(f"{type(exc).__name__}: {exc}")

    def _on_pos_tick(self):
        # 曲末尾に到達したか(render スレッドが立てる ended フラグ)を先に見る。
        if self.core.ended and self._playing:
            self._playing = False
            self.playingChanged.emit(False)
            self.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)
            self._emit_position()
            self._pos_timer.stop()
            return
        self._emit_position()

    def close(self):
        # 死活監視を先に止める。止めずに閉じると、監視が「止まった」と
        # 見なして閉じたはずのストリームを開き直してしまう(実測で、終了
        # 処理の 0.9 秒後にストリームが開き直され、トーストまで出ていた)。
        self._closed = True
        try:
            self._health_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._pos_timer.stop()
            self._err_timer.stop()
            self._stream.stop()
            self._stream.close()
        except Exception:  # noqa: BLE001
            pass
