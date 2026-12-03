import bisect
import math
import os
import random
import re
import struct
import subprocess
import sys
import tempfile
import wave

import numpy as np
from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat, QAudioOutput, QMediaPlayer, QSoundEffect

from neotja.waveform_data import WaveformMips

_DTYPE_BY_SAMPLE_FORMAT = {
    QAudioFormat.SampleFormat.UInt8: np.uint8,
    QAudioFormat.SampleFormat.Int16: np.int16,
    QAudioFormat.SampleFormat.Int32: np.int32,
    QAudioFormat.SampleFormat.Float: np.float32,
}


def _to_float_mono(raw: bytes, fmt: QAudioFormat) -> np.ndarray:
    dtype = _DTYPE_BY_SAMPLE_FORMAT.get(fmt.sampleFormat())
    if dtype is None:
        return np.zeros(0, dtype=np.float32)
    samples = np.frombuffer(raw, dtype=dtype)
    channels = max(1, fmt.channelCount())
    frame_count = samples.size // channels
    samples = samples[: frame_count * channels].reshape(frame_count, channels)

    if dtype == np.uint8:
        floats = (samples.astype(np.float32) - 128.0) / 128.0
    elif dtype == np.int16:
        floats = samples.astype(np.float32) / 32768.0
    elif dtype == np.int32:
        floats = samples.astype(np.float32) / 2147483648.0
    else:
        floats = samples.astype(np.float32)

    return floats.mean(axis=1)


def _to_float_stereo(raw: bytes, fmt: QAudioFormat) -> np.ndarray:
    """Like _to_float_mono but keeps stereo: returns an (frames, 2) float32
    array. Mono sources are duplicated to both channels; sources with more
    than 2 channels keep only the first two. Used by SongDecodeWorker to feed
    the software mixer while the same decode still produces mono peaks for the
    waveform."""
    dtype = _DTYPE_BY_SAMPLE_FORMAT.get(fmt.sampleFormat())
    if dtype is None:
        return np.zeros((0, 2), dtype=np.float32)
    samples = np.frombuffer(raw, dtype=dtype)
    channels = max(1, fmt.channelCount())
    frame_count = samples.size // channels
    samples = samples[: frame_count * channels].reshape(frame_count, channels)

    if dtype == np.uint8:
        floats = (samples.astype(np.float32) - 128.0) / 128.0
    elif dtype == np.int16:
        floats = samples.astype(np.float32) / 32768.0
    elif dtype == np.int32:
        floats = samples.astype(np.float32) / 2147483648.0
    else:
        floats = samples.astype(np.float32)

    if channels == 1:
        return np.repeat(floats, 2, axis=1)
    return np.ascontiguousarray(floats[:, :2], dtype=np.float32)


# ffmpeg が stderr へ出す入力ストリームの行から「サンプリングレート」と
# 「チャンネル配置」を拾う。例:
#   Stream #0:0: Audio: vorbis, 48000 Hz, stereo, fltp, 160 kb/s
_FF_AUDIO_STREAM_RE = re.compile(
    r"Stream #\d+:\d+.*?: Audio: .*?,\s*(\d+)\s*Hz,\s*([^,\r\n]+)")


def _no_window():
    """Windows で ffmpeg のコンソールが一瞬光るのを防ぐ(recorder.py と同じ)。"""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _as_wav(path: str) -> str:
    """wav ならそのまま、ogg 等なら wav へ直して返す。だめなら ""。

    QSoundEffect(レガシー経路)が wav しか鳴らせないため。デコード結果は
    skin_cache のキャッシュに残るので、2回目以降はファイルを見るだけ。"""
    if not path or not os.path.exists(path):
        return ""
    if os.path.splitext(path)[1].lower() == ".wav":
        return path
    try:
        from neotja import skin_cache
        return skin_cache.decoded_wav_for(path) or ""
    except Exception:  # noqa: BLE001
        return ""


def decode_stereo_ffmpeg(path: str, timeout_sec: float = 120.0):
    """曲を (frames, 2) float32 + サンプリングレートへデコードする。
    読めない/ffmpeg が居ない場合は None を返し、呼び出し側は QAudioDecoder へ
    退避する。

    **なぜ QAudioDecoder ではなく ffmpeg を直接叩くのか**
    Qt 6 の QAudioDecoder は中身が結局 FFmpeg なのに、デコード結果を
    「bufferReady シグナル1発 = 約18ms ぶんの音声」という細切れでイベント
    ループ越しに渡してくる。3分の曲で 9400 回のキュー渡し + Python 側の
    バッファ結合が入り、実測で 3.2 秒かかっていた(うち numpy 変換は 0.19 秒
    だけで、残りはほぼ往復のオーバーヘッド)。同じ曲を ffmpeg へ生 PCM で
    吐かせて一括で受け取ると 0.5 秒で済む。しかも Qt が内部で使っているのと
    同じ FFmpeg なので、出てくる標本は**1ビットも変わらない**(3分の曲
    8,253,450 フレームで max|差| = 0.0 を実測で確認済み)。

    サンプリングレートは変換せず入力のまま(-ar を渡さない)。ここでレートを
    固定すると再標本化が入って波形も再生も微妙に変わってしまう。
    チャンネルの畳み方も _to_float_stereo と厳密に合わせる:
    モノラルは左右へ複製、3ch 以上は先頭2chだけを採る。"""
    if not path or not os.path.exists(path):
        return None
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None

    # 1本のプロセスで PCM(stdout)とストリーム情報(stderr)の両方を受け取る。
    # -nostats は進捗行を止めるだけで、入力ストリームの情報行は残るので、
    # サンプリングレートとチャンネル配置は「デコードした本人」から読める。
    # わざわざ別プロセスで測りに行くと 1 回ぶん(数十 ms)無駄になる。
    base = [exe, "-hide_banner", "-nostats", "-nostdin", "-i", path]
    tail = ["-f", "f32le", "-acodec", "pcm_f32le"]

    def run(chan_args):
        try:
            return subprocess.run(base + tail + chan_args + ["-"], capture_output=True,
                                  timeout=timeout_sec, **_no_window())
        except (OSError, subprocess.SubprocessError):
            return None

    # ほぼすべての曲はモノラルかステレオなので、まず -ac 2 で一発で獲りにいく。
    # モノラルに対する -ac 2 は同じ標本を左右へ複製するだけで、
    # _to_float_stereo の np.repeat とまったく同じ結果になる。
    p = run(["-ac", "2"])
    if p is None or p.returncode != 0 or not p.stdout:
        return None
    info = (p.stderr or b"").decode("utf-8", "replace")
    m = _FF_AUDIO_STREAM_RE.search(info)
    if not m:
        return None            # 形式を読み取れないなら無理をせず Qt 側へ譲る
    sr = int(m.group(1))
    if sr <= 0:
        return None

    if m.group(2).strip() not in ("mono", "stereo"):
        # 3ch 以上だった(5.1 など)。-ac 2 では ffmpeg がダウンミックスして
        # しまい、_to_float_stereo の「先頭2ch をそのまま採る」と結果が
        # 変わってしまうので、pan フィルタで採り直す。滅多に通らない道。
        p = run(["-af", "pan=stereo|c0=c0|c1=c1"])
        if p is None or p.returncode != 0 or not p.stdout:
            return None

    pcm = np.frombuffer(p.stdout, dtype=np.float32)
    frames = pcm.size // 2
    if frames <= 0:
        return None
    # frombuffer は読み取り専用ビューなので copy して書き込み可能にする
    # (ミキサー側がそのまま持ち回るため)。
    return pcm[: frames * 2].reshape(frames, 2).copy(), sr


_FF_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def decode_segment_ffmpeg(path: str, start: float, length: float, timeout_sec: float = 30.0):
    """曲の一部(start 秒から length 秒)だけを (frames, 2) float32 で読む。

    NeoTJAPlayer の試聴を早く鳴らすためのもの(DEMOSTART から先だけ先に読み、
    全体の読み込みは裏で続ける)。-ss を入力の前に置くので、頭から読まずに
    その位置へ飛ぶ(ffmpeg は飛んだ先で余分な標本を捨てて、指定の時刻から
    出す)。全体の長さ(秒)も stderr の Duration から拾う。

    (pcm, sr, 全体の長さ) を返す。読めない・中身が無いときは None。"""
    if not path or not os.path.exists(path):
        return None
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None
    cmd = [exe, "-hide_banner", "-nostats", "-nostdin",
           "-ss", "%.6f" % max(0.0, float(start)), "-t", "%.6f" % max(0.0, float(length)),
           "-i", path, "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout_sec, **_no_window())
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0 or not p.stdout:
        return None
    info = (p.stderr or b"").decode("utf-8", "replace")
    m = _FF_AUDIO_STREAM_RE.search(info)
    d = _FF_DURATION_RE.search(info)
    if not m or not d:
        return None
    if m.group(2).strip() not in ("mono", "stereo"):
        return None        # 3ch 以上は全体の読み込みと畳み方が違うので使わない
    sr = int(m.group(1))
    total = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))
    pcm = np.frombuffer(p.stdout, dtype=np.float32)
    frames = pcm.size // 2
    if sr <= 0 or frames <= 0 or total <= 0:
        return None
    return pcm[: frames * 2].reshape(frames, 2).copy(), sr, total


class DecodeCache:
    """読み終わった曲(助走を足す前の PCM と波形の材料)を少しだけ持っておく。

    NeoTJAPlayer 用(PreviewDock.decode_cache に渡したときだけ使う。Editor は
    使わない)。試聴・曲名表示の先読み・本編で同じ曲を何度も読み直さないため。
    鍵は (道筋, 更新時刻, 大きさ) なので、ファイルが書き換わったら別物になる。
    曲1つでおよそ 85MB(4分のステレオ)あるので、数と合計の上限で古いものから
    捨てる。読み込みの係(別スレッド)からも触るので鍵を掛ける。"""

    def __init__(self, max_entries=3, max_bytes=300 * 1024 * 1024):
        import threading
        from collections import OrderedDict
        self.max_entries = int(max_entries)
        self.max_bytes = int(max_bytes)
        self._items = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size)

    @staticmethod
    def _size(data):
        pcm, mips = data[0], data[4]
        n = int(getattr(pcm, "nbytes", 0) or 0)
        try:
            for chain in mips.chains:
                for level in chain:
                    n += int(level.nbytes)
        except Exception:  # noqa: BLE001
            pass
        return n

    def get(self, path):
        k = self.key(path)
        if k is None:
            return None
        with self._lock:
            hit = self._items.get(k)
            if hit is None:
                return None
            self._items.move_to_end(k)
            return hit[0]

    def has(self, path):
        return self.get(path) is not None

    def put(self, path, data):
        """data = (pcm, sr, peaks, duration, mips)。"""
        k = self.key(path)
        if k is None:
            return
        size = self._size(data)
        if size > self.max_bytes:
            return
        with self._lock:
            # 同じ道筋の古い版(書き換わる前)は捨てる。
            for old in [o for o in self._items if o[0] == k[0] and o != k]:
                del self._items[old]
            self._items[k] = (data, size)
            self._items.move_to_end(k)
            while self._items and (len(self._items) > self.max_entries
                                   or sum(v[1] for v in self._items.values()) > self.max_bytes):
                self._items.popitem(last=False)

    def clear(self):
        with self._lock:
            self._items.clear()

    def total_bytes(self):
        with self._lock:
            return sum(v[1] for v in self._items.values())

    def __len__(self):
        with self._lock:
            return len(self._items)


class SegmentDecodeWorker(QThread):
    """decode_segment_ffmpeg を裏で回す。decoded(pcm, sr, 全体の長さ)。"""

    decoded = Signal(object, int, float)
    failed = Signal()

    def __init__(self, path, start, length, parent=None):
        super().__init__(parent)
        self.path = path
        self.start_sec = float(start)
        self.length = float(length)

    def run(self):
        got = decode_segment_ffmpeg(self.path, self.start_sec, self.length)
        if got is None:
            self.failed.emit()
            return
        self.decoded.emit(*got)


def downsample_peaks(mono: np.ndarray, target_columns: int) -> list:
    if mono.size == 0 or target_columns <= 0:
        return []
    bucket = max(1, mono.size // target_columns)
    usable = (mono.size // bucket) * bucket
    if usable == 0:
        peak = float(np.max(np.abs(mono))) if mono.size else 0.0
        return [(-peak, peak)]
    chunks = mono[:usable].reshape(-1, bucket)
    mins = chunks.min(axis=1)
    maxs = chunks.max(axis=1)
    return list(zip(mins.tolist(), maxs.tolist()))


def _onset_envelope(mono: np.ndarray, sample_rate: int, hop: int = 256):
    """Shared first stage for both detect_bpm_offset() and the AI chart
    generator (neotja/ai_chart_gen.py): a cheap onset-strength envelope -
    half-wave-rectified frame-to-frame energy increase, a stand-in for
    spectral flux that doesn't need an FFT per frame. Returns
    (onset: np.ndarray, frame_rate: float), or (None, None) if there isn't
    enough signal (too short, silent, or flat) to say anything useful."""
    n_frames = mono.size // hop
    if n_frames < 8:
        return None, None
    usable = n_frames * hop
    frames = mono[:usable].reshape(n_frames, hop).astype(np.float64)
    energy = np.sqrt(np.mean(frames * frames, axis=1))
    frame_rate = sample_rate / hop

    onset = np.diff(energy, prepend=energy[0])
    np.clip(onset, 0.0, None, out=onset)
    if onset.std() < 1e-9:
        return None, None  # silence or a flat/constant signal
    return onset, frame_rate


def detect_bpm_offset(mono: np.ndarray, sample_rate: int, bpm_min: float = 60.0, bpm_max: float = 300.0):
    """Estimates tempo (BPM) and OFFSET from a decoded mono audio signal,
    using only numpy (no scipy/librosa dependency): a simple energy-onset
    envelope, autocorrelated to find the dominant beat period, plus the
    time of the first strong onset as the downbeat for OFFSET. Returns
    (bpm, offset_seconds) as (float, float), or (None, None) if the audio is
    too short/quiet to analyze.

    This is intentionally lightweight and explicitly experimental - real
    tempo trackers handle syncopation, tempo drift and octave errors (half/
    double-tempo confusion) far better. It's meant as a fast first guess to
    hand-correct via the existing tap-BPM/waveform-OFFSET tools, not a
    guaranteed-correct result.

    OFFSET convention (matches the rest of this app): audio_time =
    chart_time - OFFSET, so a first beat at audio_time T corresponds to
    OFFSET = -T."""
    onset, frame_rate = _onset_envelope(mono, sample_rate)
    if onset is None:
        return None, None

    # Autocorrelation via FFT (much faster than a direct O(n^2) loop for a
    # multi-minute song's worth of frames).
    centered = onset - onset.mean()
    fsize = 1
    while fsize < 2 * onset.size:
        fsize *= 2
    spectrum = np.fft.rfft(centered, fsize)
    autocorr = np.fft.irfft(spectrum * np.conj(spectrum))[: onset.size]

    # A 3-tap smoothing pass before picking the peak: a real period that
    # isn't an exact whole number of frames splits its correlation across
    # two adjacent lag bins ("picket fence" leakage), which can otherwise
    # make a nearby integer-multiple lag (half tempo) look taller than the
    # true, split fundamental. Smoothing recombines the split energy so the
    # fundamental wins again.
    kernel = np.ones(3) / 3.0
    smoothed = np.convolve(autocorr, kernel, mode="same")

    lag_min = max(1, int(frame_rate * 60.0 / bpm_max))
    lag_max = min(onset.size - 2, int(frame_rate * 60.0 / bpm_min))
    if lag_max <= lag_min:
        return None, None
    best_i = lag_min + int(np.argmax(smoothed[lag_min : lag_max + 1]))
    # Parabolic interpolation around the winning integer lag for sub-frame
    # precision - at hop=256 a single frame is already a few BPM wide near
    # the top of the search range, so this materially improves accuracy
    # there instead of quantizing to whatever the nearest frame allows.
    if 0 < best_i < len(smoothed) - 1:
        y0, y1, y2 = smoothed[best_i - 1], smoothed[best_i], smoothed[best_i + 1]
        denom = y0 - 2 * y1 + y2
        refined_lag = best_i + (0.5 * (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0)
    else:
        refined_lag = float(best_i)
    bpm = 60.0 * frame_rate / refined_lag

    threshold = onset.mean() + onset.std() * 1.5
    strong = np.flatnonzero(onset > threshold)
    first_idx = int(strong[0]) if strong.size else int(np.argmax(onset))
    first_beat_time = first_idx / frame_rate

    return round(bpm, 2), round(-first_beat_time, 3)


def _decode_audio_file_sync(path: str, timeout_ms: int = 20000):
    """Decodes an audio file to a mono float array on the calling thread
    (blocking - callers run this from within a QThread.run(), not the GUI
    thread), via the same QAudioDecoder pattern used by WaveformDecodeWorker.
    Shared by BpmOffsetDetectWorker and ChartGenWorker so the decode-with-
    timeout-and-explicit-release dance only lives in one place. Returns
    (mono: np.ndarray | None, sample_rate: int, error: str | None) - exactly
    one of (mono, error) is set on return."""
    loop = QEventLoop()
    decoder = QAudioDecoder()
    decoder.setSource(QUrl.fromLocalFile(path))

    chunks = []
    sample_rate = [44100]
    error_holder = []
    # 片付けたあとに遅れて届く bufferReady を弾く(WaveformDecodeWorker の
    # 同じ箇所の説明を参照)。
    alive = [True]

    def on_buffer_ready():
        if not alive[0]:
            return
        buf = decoder.read()
        fmt = buf.format()
        sample_rate[0] = fmt.sampleRate() or sample_rate[0]
        raw = bytes(buf.constData())
        chunks.append(_to_float_mono(raw, fmt))

    def on_finished():
        loop.quit()

    def on_error(_err):
        if not alive[0]:
            return
        error_holder.append(decoder.errorString())
        loop.quit()

    # Guards against QAudioDecoder never firing finished/error for some
    # malformed or unusual file - without this, loop.exec() below could
    # block this worker thread forever, which (since callers disable their
    # "go" button until detected/generated/failed fires) would leave that
    # button stuck disabled indefinitely with no way out.
    timed_out = []
    timeout_timer = QTimer()
    timeout_timer.setSingleShot(True)
    timeout_timer.timeout.connect(lambda: (timed_out.append(True), loop.quit()))

    decoder.bufferReady.connect(on_buffer_ready)
    decoder.finished.connect(on_finished)
    decoder.error.connect(on_error)
    timeout_timer.start(timeout_ms)
    decoder.start()
    loop.exec()
    timeout_timer.stop()

    # Explicitly release the decoder (and, on Windows, its underlying Media
    # Foundation file handle) as soon as decoding is done, rather than
    # waiting for Python's cyclic GC to eventually collect it - the
    # on_buffer_ready/on_error closures above hold a reference back to
    # decoder, which without this can keep the file locked well past when
    # this method returns. That lock caused a real bug: the new-project
    # wizard moves this same file into its song folder immediately after
    # detection finishes, and hit "PermissionError: [WinError 32] the
    # process cannot access the file" because the decoder was still holding
    # it open.
    alive[0] = False
    try:
        decoder.stop()
        decoder.bufferReady.disconnect(on_buffer_ready)
        decoder.finished.disconnect(on_finished)
        decoder.error.disconnect(on_error)
        decoder.setSource(QUrl())
    except RuntimeError:
        pass
    del decoder

    if timed_out:
        return None, sample_rate[0], "音声の解析がタイムアウトしました。"
    if error_holder:
        return None, sample_rate[0], error_holder[0]
    if not chunks:
        return None, sample_rate[0], "音声データを読み取れませんでした。"
    return np.concatenate(chunks), sample_rate[0], None


class BpmOffsetDetectWorker(QThread):
    """Decodes an audio file and runs detect_bpm_offset() on it in a
    background thread, so analyzing a multi-minute song doesn't freeze the
    UI. Same QAudioDecoder decode pattern as WaveformDecodeWorker."""

    detected = Signal(float, float)  # bpm, offset_seconds
    failed = Signal(str)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self):
        mono, sample_rate, error = _decode_audio_file_sync(self.path)
        if error:
            self.failed.emit(error)
            return

        bpm, offset = detect_bpm_offset(mono, sample_rate)
        if bpm is None:
            self.failed.emit("BPM/OFFSETを検出できませんでした(無音または短すぎる可能性があります)。")
            return
        self.detected.emit(bpm, offset)


class ChartGenWorker(QThread):
    """Decodes an audio file and runs the experimental AI chart draft
    generator (neotja/ai_chart_gen.py) on it in a background thread. Same
    decode pattern as BpmOffsetDetectWorker (via _decode_audio_file_sync)."""

    generated = Signal(str)  # generated TJA course body text
    failed = Signal(str)

    def __init__(self, path: str, bpm: float, offset: float, subdivision: int = 16,
                 density: float = 0.5, measure_num: int = 4, measure_den: int = 4, parent=None):
        super().__init__(parent)
        self.path = path
        self.bpm = bpm
        self.offset = offset
        self.subdivision = subdivision
        self.density = density
        self.measure_num = measure_num
        self.measure_den = measure_den

    def run(self):
        # Imported here, not at module level, since ai_chart_gen imports
        # _onset_envelope from this module - a top-level import here would
        # be circular.
        from neotja.ai_chart_gen import format_tja_body, generate_notes

        mono, sample_rate, error = _decode_audio_file_sync(self.path)
        if error:
            self.failed.emit(error)
            return

        duration = mono.size / sample_rate
        notes = generate_notes(mono, sample_rate, self.bpm, self.offset,
                                subdivision=self.subdivision, density=self.density)
        if not notes:
            self.failed.emit("ノーツを生成できませんでした(無音または短すぎる可能性があります)。")
            return
        body = format_tja_body(notes, self.bpm, subdivision=self.subdivision,
                                measure_num=self.measure_num, measure_den=self.measure_den,
                                duration_seconds=duration)
        self.generated.emit(body)


class WaveformDecodeWorker(QThread):
    """Decodes an audio file to a peak (min, max) envelope in a background
    thread so a multi-minute song doesn't freeze the UI while loading."""

    decoded = Signal(list, float)  # peaks, duration_seconds
    failed = Signal(str)

    def __init__(self, path: str, target_columns: int = 2000, parent=None):
        super().__init__(parent)
        self.path = path
        self.target_columns = target_columns

    def run(self):
        # SongDecodeWorker と同じ理由で、まず ffmpeg 直叩きを試す。
        # こちらはモノラルのピーク列しか要らないので、ステレオで受けてから
        # 平均する。1〜2ch(実質すべての曲)では _to_float_mono と同じ畳み方に
        # なる。3ch 以上のときだけ「全ch平均」ではなく「先頭2chの平均」に
        # なるが、これは波形表示の包絡線にしか使わない値で、しかもこの経路は
        # レガシー(Qt)バックエンド専用なので実害はない。
        fast = decode_stereo_ffmpeg(self.path)
        if fast is not None:
            stereo, sr = fast
            mono = stereo.mean(axis=1)
            self.decoded.emit(downsample_peaks(mono, self.target_columns),
                              mono.size / float(sr))
            return

        loop = QEventLoop()
        decoder = QAudioDecoder()
        decoder.setSource(QUrl.fromLocalFile(self.path))

        chunks = []
        sample_rate = [44100]
        error_holder = []

        def on_buffer_ready():
            buf = decoder.read()
            fmt = buf.format()
            sample_rate[0] = fmt.sampleRate() or sample_rate[0]
            raw = bytes(buf.constData())
            chunks.append(_to_float_mono(raw, fmt))

        def on_finished():
            loop.quit()

        def on_error(_err):
            error_holder.append(decoder.errorString())
            loop.quit()

        decoder.bufferReady.connect(on_buffer_ready)
        decoder.finished.connect(on_finished)
        decoder.error.connect(on_error)
        decoder.start()
        loop.exec()

        if error_holder:
            self.failed.emit(error_holder[0])
            return
        if not chunks:
            self.failed.emit("音声データを読み取れませんでした。")
            return

        mono = np.concatenate(chunks)
        duration = mono.size / float(sample_rate[0])
        peaks = downsample_peaks(mono, self.target_columns)
        self.decoded.emit(peaks, duration)


class SongDecodeWorker(QThread):
    """Decodes an audio file ONCE into stereo float32 PCM (for the software
    mixer) plus a mono peak envelope + duration (for the waveform widget), so
    the mixer path never adds a second full decode of the song. Same
    QAudioDecoder pattern as WaveformDecodeWorker; the legacy (Qt) backend
    simply ignores the PCM and uses only the peaks/duration.

    波形のミップチェイン(WaveformMips)もここで作る: デコード直後の PCM から
    このスレッド上で組めるので、GUI スレッドを止めずに済み、曲を2度デコードする
    こともない。ドック側とゲーム窓側の2つの波形は同じオブジェクトを共有する。"""

    # stereo pcm (N,2), sr, peaks, duration, WaveformMips
    decoded = Signal(object, int, list, float, object)
    failed = Signal(str)

    def __init__(self, path: str, target_columns: int = 2000, parent=None, cache=None):
        super().__init__(parent)
        self.path = path
        self.target_columns = target_columns
        #: DecodeCache(Player だけ)。あれば読み直さずにそれを渡し、読んだら入れる。
        self.cache = cache

    def run(self):
        cache = self.cache
        if cache is not None:
            hit = cache.get(self.path)
            if hit is not None:
                self.decoded.emit(*hit)
                return
        # まず ffmpeg 直叩きで一括デコードを試す(下の QAudioDecoder 経路の
        # 6倍速く、出てくる標本は同一)。ffmpeg が無い/読めない形式のときだけ
        # 従来どおり QAudioDecoder へ落ちる。
        fast = decode_stereo_ffmpeg(self.path)
        if fast is not None:
            stereo, sr = fast
            self._emit_result(stereo, sr)
            return

        loop = QEventLoop()
        decoder = QAudioDecoder()
        decoder.setSource(QUrl.fromLocalFile(self.path))

        chunks = []
        sample_rate = [44100]
        error_holder = []
        # QAudioDecoder は(Windows の Media Foundation バックエンドでは)自前の
        # スレッドから bufferReady を出すため、接続は自動でキュー渡しになる。
        # disconnect() は **すでにキューに積まれた呼び出しまでは取り消せない**
        # ので、片付けたあとに 1発だけ遅れて slot が呼ばれ、そこで
        # 「Internal C++ object already deleted」が出ていた。生存フラグで弾く。
        alive = [True]

        def on_buffer_ready():
            if not alive[0]:
                return
            buf = decoder.read()
            fmt = buf.format()
            sample_rate[0] = fmt.sampleRate() or sample_rate[0]
            raw = bytes(buf.constData())
            chunks.append(_to_float_stereo(raw, fmt))

        def on_finished():
            loop.quit()

        def on_error(_err):
            if not alive[0]:
                return
            error_holder.append(decoder.errorString())
            loop.quit()

        decoder.bufferReady.connect(on_buffer_ready)
        decoder.finished.connect(on_finished)
        decoder.error.connect(on_error)
        decoder.start()
        loop.exec()

        # Explicitly release the decoder / underlying file handle (Windows
        # Media Foundation), same rationale as _decode_audio_file_sync.
        alive[0] = False
        try:
            decoder.stop()
            decoder.bufferReady.disconnect(on_buffer_ready)
            decoder.finished.disconnect(on_finished)
            decoder.error.disconnect(on_error)
            decoder.setSource(QUrl())
        except RuntimeError:
            pass
        del decoder

        if error_holder:
            self.failed.emit(error_holder[0])
            return
        if not chunks:
            self.failed.emit("音声データを読み取れませんでした。")
            return

        stereo = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        self._emit_result(stereo, int(sample_rate[0]))

    def _emit_result(self, stereo, sr):
        """デコード済み PCM から派生物(長さ・ピーク列・ミップチェイン)を作って
        流す。ffmpeg 経路と QAudioDecoder 経路で完全に同じ計算を通すために
        切り出してある。"""
        duration = stereo.shape[0] / float(sr)
        mono = stereo.mean(axis=1)
        peaks = downsample_peaks(mono, self.target_columns)
        mips = WaveformMips.build(stereo, sr)
        if self.cache is not None:
            self.cache.put(self.path, (stereo, sr, peaks, duration, mips))
        self.decoded.emit(stereo, sr, peaks, duration, mips)


class AudioEngine(QObject):
    """Thin wrapper around QMediaPlayer + QAudioOutput for song playback."""

    positionChanged = Signal(int)   # ms
    durationChanged = Signal(int)   # ms
    playingChanged = Signal(bool)
    mediaStatusChanged = Signal(object)  # QMediaPlayer.MediaStatus

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)

        # 曲の音量は「マスターに対する比率」。実際に出る音量 = マスター × 比率。
        self._volume_ratio = 1.0
        self._master_volume = 1.0
        # ワイヤレス調整(出力遅延の補正、ms)。再生位置の報告をこのぶん遅らせる
        # ことで実装する(set_output_offset_ms のコメント参照)。
        self._output_offset_ms = 0.0
        self._playback_rate = 1.0

        self.player.positionChanged.connect(lambda p: self.positionChanged.emit(self._shift_ms(p)))
        self.player.durationChanged.connect(lambda d: self.durationChanged.emit(int(d)))
        self.player.playingChanged.connect(lambda playing: self.playingChanged.emit(bool(playing)))
        self.player.mediaStatusChanged.connect(self.mediaStatusChanged.emit)

    def _shift_ms(self, ms) -> int:
        """QMediaPlayer の生の再生位置に、ワイヤレス調整ぶんの遅れを織り込む。
        オフセットは実時間basisなので、音声時間へ直すために再生倍率を掛ける
        (HitSoundEngine._rebuild_schedule と同じ換算)。"""
        return int(max(0.0, ms - self._output_offset_ms * self._playback_rate))

    def load(self, path: str):
        self.player.setSource(QUrl.fromLocalFile(path))

    def play(self):
        self.player.play()

    def pause(self):
        self.player.pause()

    def stop(self):
        self.player.stop()

    def toggle_play_pause(self):
        if self.player.isPlaying():
            self.pause()
        else:
            self.play()

    def seek(self, ms: int):
        self.player.setPosition(ms)

    def set_playback_rate(self, rate: float):
        # 作譜モードの速度スライダー/[ ] キー用。ピッチは変わる仕様(確定)。
        self._playback_rate = float(rate)
        self.player.setPlaybackRate(rate)

    def set_volume(self, volume: float):
        """曲の音量「比率」(0.0〜1.0)。実際に出る音量はマスター × この値。"""
        self._volume_ratio = max(0.0, min(1.0, float(volume)))
        self._apply_volume()

    def set_master_volume(self, volume: float):
        self._master_volume = max(0.0, min(1.0, float(volume)))
        self._apply_volume()

    def _apply_volume(self):
        self.audio_output.setVolume(self._volume_ratio * self._master_volume)

    def set_output_offset_ms(self, ms: float):
        """ワイヤレス調整(出力遅延の補正)。正の値 = 出力がその ms だけ遅れて
        耳に届くとみなす。

        レガシー経路では、曲は QMediaPlayer、打音/メトロノームは QSoundEffect と
        別々の口から出るが、Bluetooth の遅延はそのどちらにも同じだけ乗るので、
        音どうしの相対関係はずれない(ずれるのは「音と画面」だけ)。そこでこの
        オフセットは再生位置の報告を遅らせる形で入れる = レーンの表示が耳に
        届く音と合う。打音/メトロノームは同じ報告位置で駆動されているため、
        そのままだと一緒に遅れてしまうので、各エンジンの set_output_offset で
        スケジュール側を同じだけ手前へ戻して打ち消す(既存の BPM 依存補正には
        触らない)。"""
        self._output_offset_ms = float(ms)

    def position(self) -> int:
        return self._shift_ms(self.player.position())

    def reopen_output(self):
        """音声出力を開き直す(WASAPI排他モードへの切替などで鳴らなくなった
        ときの復帰操作)。QAudioOutput を作り直して差し替えるだけで、再生位置・
        音量・再生中かどうかは引き継ぐ。(成功したか, メッセージ) を返す。"""
        try:
            was_playing = self.player.isPlaying()
            pos = self.player.position()
            old = self.audio_output
            self.audio_output = QAudioOutput(self)
            self._apply_volume()
            self.player.setAudioOutput(self.audio_output)
            old.deleteLater()
            self.player.setPosition(pos)
            if was_playing:
                self.player.play()
            return True, "音声出力を開き直しました。"
        except Exception as e:  # noqa: BLE001
            return False, f"音声出力を開き直せませんでした: {e}"

    def duration(self) -> int:
        return self.player.duration()

    def is_playing(self) -> bool:
        return self.player.isPlaying()


def ensure_silence_wav(seconds: float) -> str:
    """まるごと無音の WAV を作って、その道筋を返す。

    音源が無い(WAVE: が空・ファイルが見つからない)譜面でも再生できるように
    するためのもの(利用者の指定 2026-10-31)。再生の仕組みは全部
    QMediaPlayer の再生位置で動いているので、鳴らす中身だけ無音に
    差し替えれば、譜面も打音もメトロノームもそのまま流れる。

    長さは 10 秒単位に切り上げて使い回す(譜面ごとに作り直さない)。
    """
    sec = max(10, int(math.ceil(float(seconds) / 10.0) * 10))
    path = os.path.join(tempfile.gettempdir(),
                        "neotja_silence_%ds.wav" % sec)
    if os.path.exists(path):
        return path
    sample_rate = 8000
    with wave.open(path, "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        f.writeframes(bytes(2 * sample_rate * sec))
    return path


def ensure_click_wav() -> str:
    """Synthesizes a short decaying-sine click sound into a temp WAV (stdlib
    only: wave/struct/math) and returns its path, generating it once and
    reusing it on subsequent calls. The filename is version-tagged so tuning
    the synthesis parameters below doesn't get masked by a stale cached file
    from a previous run."""
    path = os.path.join(tempfile.gettempdir(), "neotja_metronome_click_v2.wav")
    if os.path.exists(path):
        return path

    sample_rate = 44100
    duration = 0.02
    freq = 1800.0
    n = int(sample_rate * duration)

    with wave.open(path, "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n):
            t = i / sample_rate
            envelope = math.exp(-t * 200.0)
            sample = int(32767 * 0.8 * envelope * math.sin(2 * math.pi * freq * t))
            frames += struct.pack("<h", sample)
        f.writeframes(bytes(frames))
    return path


def _synth_wav(filename: str, duration: float, freq: float, decay: float, amplitude: float,
                noise_mix: float = 0.0) -> str:
    """Shared synthesis helper behind ensure_click_wav/ensure_don_wav/ensure_ka_wav:
    a decaying sine (optionally blended with white noise for a more percussive,
    less pure-tone attack) rendered to a temp WAV via stdlib only."""
    path = os.path.join(tempfile.gettempdir(), filename)
    if os.path.exists(path):
        return path

    sample_rate = 44100
    n = int(sample_rate * duration)

    with wave.open(path, "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n):
            t = i / sample_rate
            envelope = math.exp(-t * decay)
            tone = math.sin(2 * math.pi * freq * t)
            noise = random.uniform(-1.0, 1.0)
            wave_val = tone * (1.0 - noise_mix) + noise * noise_mix
            sample = int(32767 * amplitude * envelope * wave_val)
            sample = max(-32768, min(32767, sample))
            frames += struct.pack("<h", sample)
        f.writeframes(bytes(frames))
    return path


def _write_mono_wav(path: str, samples, sample_rate: int = 44100) -> str:
    """Write a float sample array (nominally in [-1, 1]) to a 16-bit mono WAV."""
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(path, "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        f.writeframes(pcm.tobytes())
    return path


def ensure_don_wav() -> str:
    """Taiko-style center hit (ドン) for the preview's don (1/3) notes.

    A plain decaying sine reads as a beep; a real struck drum head has a
    fast downward pitch glide plus a broadband attack transient, so this
    models both - a ~190->85 Hz glide with a light 2nd harmonic for the
    body 'boom', a short noise 'thwack' at the very start, and a soft-clip
    for punch. The _v2 suffix forces a regenerate over any cached _v1 file."""
    path = os.path.join(tempfile.gettempdir(), "neotja_hit_don_v2.wav")
    if os.path.exists(path):
        return path
    sr = 44100
    t = np.arange(int(sr * 0.22)) / sr
    inst_freq = 85.0 + (190.0 - 85.0) * np.exp(-t * 45.0)
    phase = 2 * np.pi * np.cumsum(inst_freq) / sr
    body = (np.sin(phase) + 0.35 * np.sin(2 * phase)) * np.exp(-t * 20.0)
    attack = np.random.uniform(-1.0, 1.0, t.shape) * np.exp(-t * 500.0)
    sig = np.tanh((0.9 * body + 0.45 * attack) * 1.3)
    return _write_mono_wav(path, sig * 0.85, sr)


def ensure_ka_wav() -> str:
    """Taiko-style rim hit (カッ) for the preview's ka (2/4) notes.

    A short, dry, high 'clack': mostly high-passed noise (first-difference
    filter) with a very fast decay, plus a faint ~950 Hz tonal ping so it
    still cuts through. _v2 suffix forces a regenerate over cached _v1."""
    path = os.path.join(tempfile.gettempdir(), "neotja_hit_ka_v2.wav")
    if os.path.exists(path):
        return path
    sr = 44100
    t = np.arange(int(sr * 0.05)) / sr
    noise = np.random.uniform(-1.0, 1.0, t.shape)
    hp = np.diff(noise, prepend=noise[0])
    tone = 0.25 * np.sin(2 * np.pi * 950.0 * t)
    sig = np.tanh(((0.9 * hp + tone) * np.exp(-t * 85.0)) * 1.2)
    return _write_mono_wav(path, sig * 0.8, sr)


class HitSoundEngine(QObject):
    """Plays a don/ka hit sound exactly when a note crosses the judgment line
    during game-preview playback - same bisect + jitter-tolerance pattern as
    MetronomeEngine (see its docstring), just with two sounds selected
    per-note instead of one fixed click.

    This needs its own (smaller, negative, and - unlike the metronome's -
    BPM-dependent) compensation rather than reusing MetronomeEngine's fixed
    +0.025. Calibrated from two real measurements, each against a different
    song, using the same method: OFFSET that lines up the metronome (always
    at the metronome's own fixed +0.025s compensation) vs. OFFSET that lines
    up the don/ka hit sound *at whatever LATENCY_COMPENSATION_SEC this class
    was actually using at the time of that measurement* - not always
    +0.025s, since the two measurements were taken in different sessions
    after this value had already been tuned once. Getting that baseline
    wrong (assuming +0.025 for both) is what caused an earlier version of
    this formula to wildly over-delay high-BPM notes. Since offset and this
    compensation shift the trigger point the same way,
      comp_new = comp_baseline - (offset_hitsound - offset_metronome)
      BPM 140: offsets -1.755 (metronome) / -1.720 (hit sound), measured
               while comp_baseline was still +0.025 (the as-yet-untuned
               default copied from the metronome)
               -> comp = 0.025 - 0.035 = -0.010
      BPM 290: offsets -8.19 (metronome) / -8.199 (hit sound), measured
               while comp_baseline was already -0.015 (this class's own
               value from the previous tuning round)
               -> comp = -0.015 - (-0.009) = -0.006
    The BPM 140 point was then nudged by a further -0.001s after listening
    (-0.010 -> -0.011), same as the earlier single-constant tuning rounds
    did before this became BPM-dependent. The two points don't match a
    single constant, so instead of one fixed value this fits a straight line
    through them and interpolates/extrapolates from whichever BPM is active
    at each note, via _compensation_for_bpm(). Likely still needs further
    by-ear correction outside this 140-290 BPM range."""

    _CAL_BPM_1, _CAL_COMP_1 = 140.0, -0.011
    _CAL_BPM_2, _CAL_COMP_2 = 290.0, -0.006
    _COMP_SLOPE = (_CAL_COMP_2 - _CAL_COMP_1) / (_CAL_BPM_2 - _CAL_BPM_1)
    _COMP_INTERCEPT = _CAL_COMP_1 - _COMP_SLOPE * _CAL_BPM_1
    JITTER_TOLERANCE = 2

    @classmethod
    def _compensation_for_bpm(cls, bpm) -> float:
        b = bpm if bpm and bpm > 0 else cls._CAL_BPM_1
        return cls._COMP_INTERCEPT + cls._COMP_SLOPE * b

    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled = True
        self._note_times = []  # audio-time seconds, sorted
        self._note_is_don = []  # parallel bool list
        self._last_idx = None
        self._last_audio_time = None
        # Kept so the schedule can be rebuilt when the playback rate changes
        # (the compensation baked into _note_times depends on it).
        self._raw_notes = []
        self._offset = 0.0
        self._playback_rate = 1.0
        # f/j のリード再生用。この音声時刻より前の音符は、スケジュールを進めた
        # まま発音だけ飛ばす(set_mute_before 参照)。
        self._mute_before = None
        self._note_plain_times = []   # 補正なしの音声時刻(mute 判定用)
        # ワイヤレス調整(実時間 秒)。AudioEngine.set_output_offset_ms の説明を
        # 参照。BPM 依存の _compensation_for_bpm とは別に、一律で足す。
        self._output_offset = 0.0
        # 実際に出る音量 = マスター × SE比率。呼び出し側(preview_dock)が掛けた
        # ものをそのまま受け取る。
        self.volume = 0.9

        self.sound_don = QSoundEffect(self)
        self.sound_ka = QSoundEffect(self)
        self.set_sound_files("", "")

    def set_sound_files(self, don_path: str, ka_path: str):
        """Uses the given WAV files if they're set and exist (e.g. pointed at
        a real simulator's own sound assets) so the preview can sound exactly
        like the user's usual setup, falling back to the built-in synthesized
        click otherwise. Referenced by absolute path rather than bundled into
        the app, since a real simulator's sound assets aren't ours to
        redistribute."""
        # QSoundEffect は wav しか鳴らせない。ogg を渡されたら wav へ直してから
        # 読む(ミキサー経路と同じキャッシュを使う)。
        don = _as_wav(don_path) or ensure_don_wav()
        ka = _as_wav(ka_path) or ensure_ka_wav()
        self.sound_don.setSource(QUrl.fromLocalFile(don))
        self.sound_ka.setSource(QUrl.fromLocalFile(ka))
        self._apply_volume()

    def set_volume(self, volume: float):
        """打音の実効音量(0.0〜1.0)。従来この経路の音量は 0.9 固定で、SE音量
        スライダーはミキサー経路でしか効かなかった。マスターボリュームを全経路
        で効かせるため、レガシーでもここから設定できるようにした。"""
        self.volume = max(0.0, min(1.0, float(volume)))
        self._apply_volume()

    def _apply_volume(self):
        self.sound_don.setVolume(self.volume)
        self.sound_ka.setVolume(self.volume)

    def set_output_offset(self, seconds: float):
        """ワイヤレス調整(秒)。値そのものは AudioEngine 側で再生位置を遅らせる
        のに使われており、こちらはそのぶんスケジュールを手前へ戻して、打音が
        曲に対して余計に遅れないようにするためのもの。"""
        seconds = float(seconds)
        if seconds == self._output_offset:
            return
        self._output_offset = seconds
        self._rebuild_schedule()

    def set_schedule(self, notes, offset: float):
        """`notes` is [(chart_time_seconds, note_char, bpm)] for '1'-'4'
        (don/ka/big-don/big-ka), as built from build_preview_timeline()'s
        "notes" (bpm carried along per-note so the compensation can vary with
        it - see _compensation_for_bpm). OFFSET convention:
        audio_time = chart_time - OFFSET."""
        self._raw_notes = list(notes or [])
        self._offset = offset
        self._rebuild_schedule()

    def set_playback_rate(self, rate: float):
        """Slowing playback down stretches audio time against the wall clock,
        so the compensation - which is a real-world output-latency lead - has
        to be re-expressed in the new units (see _rebuild_schedule)."""
        rate = max(0.25, min(1.0, rate))
        if rate == self._playback_rate:
            return
        self._playback_rate = rate
        self._rebuild_schedule()

    def _rebuild_schedule(self):
        # The compensation is scaled by the playback rate because it stands
        # for a fixed *wall-clock* lead (the delay between play() and the
        # sound reaching the speakers), while _note_times is in audio-time
        # seconds. At rate r, one audio-second lasts 1/r wall-seconds, so a
        # lead of L wall-seconds is L*r audio-seconds. Without this, playing
        # at 0.5x left the hit sounds leading the notes by twice as much as
        # they should.
        r = self._playback_rate
        # ワイヤレス調整ぶんは、再生位置の報告が同じだけ遅れている(AudioEngine.
        # _shift_ms)のを打ち消すために引く。実時間basisなので rate 換算するのは
        # BPM 依存補正と同じ。
        w = self._output_offset * r
        pairs = sorted(
            (t - self._offset + self._compensation_for_bpm(bpm) * r - w, c in "13", t - self._offset)
            for t, c, bpm in self._raw_notes
            # 風船の割れる音("P")はミキサーだけが鳴らす。こちらの経路では
            # 画面側(QSoundEffect)が鳴らすので、カとして鳴らさないよう外す。
            if c != "P"
        )
        self._note_times = [p[0] for p in pairs]
        self._note_is_don = [p[1] for p in pairs]
        # 補正前の音声時刻。mute の境目は「音符が判定線に来る時刻」で決めたい
        # (補正込みの時刻で比べると、境目の1打が補正ぶんだけ手前に落ちて
        # 黙ってしまう)。
        self._note_plain_times = [p[2] for p in pairs]
        self._last_idx = None
        self._last_audio_time = None

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        self._last_idx = None
        self._last_audio_time = None

    def set_mute_before(self, audio_time):
        """この音声時刻より前の音符だけ発音を飛ばす(None で解除)。

        f/j のリード再生で使う。以前は set_enabled(False) でエンジンごと止めて
        いたが、開始位置に着いてから戻すため、**開始位置ちょうどの1打目**まで
        黙ってしまっていた。スケジュールの進行には手を触れず発音だけ抑えるので、
        境目の1打がきちんと鳴る。"""
        self._mute_before = None if audio_time is None else float(audio_time)

    # A seek/cursor-jump/measure-jump can move audio_time_sec by seconds in
    # a single tick, which used to make check_and_play below play every note
    # in between all at once (a burst) since it just looked at how far the
    # bisect index moved. Real forward playback only ever advances by about
    # one tick's worth (~16ms) between calls, so anything far bigger than
    # that is unambiguously a jump, not playback - resync silently instead.
    SEEK_JUMP_THRESHOLD_SEC = 0.5

    def check_and_play(self, audio_time_sec: float):
        """Called from ChartPreviewWidget's own smoothly-interpolated 16ms
        tick (the same "now" that drives the scrolling visuals) rather than
        QMediaPlayer's raw positionChanged signal, which fires irregularly
        and coarsely enough that several notes could land in the same
        update - firing them all in one burst instead of at their real
        individual times, which is what made playback feel uneven/laggy."""
        if not self.enabled or not self._note_times:
            self._last_audio_time = audio_time_sec
            return
        idx = bisect.bisect_right(self._note_times, audio_time_sec)
        if self._last_idx is None:
            self._last_idx = idx
            self._last_audio_time = audio_time_sec
            return
        jumped = (
            self._last_audio_time is not None
            and abs(audio_time_sec - self._last_audio_time) > self.SEEK_JUMP_THRESHOLD_SEC
        )
        if jumped:
            self._last_idx = idx
        elif idx > self._last_idx:
            mute = self._mute_before
            for i in range(self._last_idx, idx):
                if mute is not None and self._note_plain_times[i] < mute:
                    continue
                (self.sound_don if self._note_is_don[i] else self.sound_ka).play()
            self._last_idx = idx
        elif idx < self._last_idx - self.JITTER_TOLERANCE:
            self._last_idx = idx
        self._last_audio_time = audio_time_sec

    def play_once(self, kind: str):
        """指定した SFX ('don'/'ka') を今すぐ1回だけ鳴らす(機能1: エディタで
        ノーツ文字を打鍵した瞬間のプレビュー音)。_note_times/_last_idx の
        スケジュール状態には一切触れないので、check_and_play が追っている
        再生中のスケジュール進行に影響しない。レガシー経路(QSoundEffect)
        フォールバック用。"""
        if not self.enabled:
            return
        (self.sound_don if kind == "don" else self.sound_ka).play()


class MetronomeEngine(QObject):
    """Plays a click on every scheduled beat while audio is playing. The
    schedule is a precomputed list of 1/4-note click times (see
    TJACourseAnalyzer.build_metronome_clicks) that honors #MEASURE (default
    4/4), #BPMCHANGE and #DELAY, so it stays in sync across tempo/measure
    changes instead of assuming a single constant tempo for the whole song.

    QMediaPlayer's reported position leads what's actually audible from the
    speakers (output buffering), while the short click sound plays back with
    near-zero latency, so clicks fire perceptibly early unless compensated.
    Calibrated empirically against real songs (~25ms)."""

    LATENCY_COMPENSATION_SEC = 0.025

    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled = False
        self._click_times = []  # audio-time seconds, sorted, offset+latency already applied
        self._last_click_idx = None
        # Kept so the schedule can be rebuilt when the playback rate changes.
        self._raw_clicks = []
        self._offset = 0.0
        self._playback_rate = 1.0
        # ワイヤレス調整(実時間 秒)。HitSoundEngine.set_output_offset と同じ役割。
        self._output_offset = 0.0
        self.volume = 0.9

        self.sound = QSoundEffect(self)
        self.sound.setSource(QUrl.fromLocalFile(ensure_click_wav()))
        self.sound.setVolume(self.volume)

    def set_volume(self, volume: float):
        """メトロノームの実効音量(0.0〜1.0)。マスターボリュームを全経路で
        効かせるためにレガシー経路でも設定できるようにした(従来は 0.9 固定)。"""
        self.volume = max(0.0, min(1.0, float(volume)))
        self.sound.setVolume(self.volume)

    def set_output_offset(self, seconds: float):
        seconds = float(seconds)
        if seconds == self._output_offset:
            return
        self._output_offset = seconds
        self._rebuild_schedule()

    def set_schedule(self, chart_clicks, offset: float):
        """`chart_clicks` are (chart_time_seconds, is_measure_start) tuples
        from measure-0 start, as returned by build_metronome_clicks. OFFSET
        convention: chart_time = audio_time + OFFSET, so
        audio_time = chart_time - OFFSET."""
        self._raw_clicks = list(chart_clicks or [])
        self._offset = offset
        self._rebuild_schedule()

    def set_playback_rate(self, rate: float):
        rate = max(0.25, min(1.0, rate))
        if rate == self._playback_rate:
            return
        self._playback_rate = rate
        self._rebuild_schedule()

    def _rebuild_schedule(self):
        # Scaled by the playback rate for the same reason as HitSoundEngine's
        # compensation - see _rebuild_schedule there.
        # ワイヤレス調整ぶんの引き算は HitSoundEngine._rebuild_schedule と同じ。
        w = self._output_offset * self._playback_rate
        self._click_times = sorted(
            t - self._offset + self.LATENCY_COMPENSATION_SEC * self._playback_rate - w
            for t, _is_measure in self._raw_clicks
        )
        self._last_click_idx = None

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        self._last_click_idx = None

    # QMediaPlayer's reported position can wobble by a tick or two instead of
    # advancing perfectly monotonically. At high BPM, beats are close enough
    # together in time that this wobble crosses back and forth over a beat's
    # threshold, which used to fire the same click twice. Only resync
    # _last_click_idx backward on a real seek (a big jump), not on jitter.
    JITTER_TOLERANCE = 2

    def on_position_changed(self, ms: int):
        if not self.enabled or not self._click_times:
            return
        sec = ms / 1000.0
        idx = bisect.bisect_right(self._click_times, sec)
        if self._last_click_idx is None:
            self._last_click_idx = idx
            return
        if idx > self._last_click_idx:
            self.sound.play()
            self._last_click_idx = idx
        elif idx < self._last_click_idx - self.JITTER_TOLERANCE:
            self._last_click_idx = idx
