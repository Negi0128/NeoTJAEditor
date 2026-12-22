"""曲の終わりの音から、どんちゃんの声だけを抜く。

TNDE の「フルコンボ」「ドンダフルコンボ」は、効果音と声が1本に混ざっている。
ただし 1P 用と 2P 用があって、**効果音は同じで声だけが違う**(実測: 声の前の
相関 0.98〜1.00)。両方に共通する大きさだけを残せば声が抜ける。2人の声の
高さが重なった所は細い線(倍音)で残るので、周りの大きさまで抑える。

素材は同梱できないので、利用者の System から取り出すときに作る(skin_cache)。
"""
from __future__ import annotations

import wave

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

_N, _H = 4096, 512
#: 声の区間の前後に付ける余白とつなぎ目(秒)。
_PAD, _FADE = 0.3, 0.04
#: 声の倍音を抑える上限の高さ(Hz)。
_VOICE_HZ = 5500
#: 声の前の効果音がこれより似ていなければ、別の素材とみなして作らない。
_MIN_MATCH = 0.9


def _read(path):
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("16bit ではない")
        ch, sr = w.getnchannels(), w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, ch)
    a = a.astype(np.float32) / 32768.0
    return (a[:, :2] if ch >= 2 else np.repeat(a, 2, axis=1)), sr


def _median(m, k):
    pad = np.pad(m, ((k, k), (0, 0)), mode="edge")
    return np.median(sliding_window_view(pad, 2 * k + 1, axis=0), axis=-1)


def _stft(x, win):
    x = np.concatenate([np.zeros(_N), x, np.zeros(2 * _N)])
    return np.fft.rfft(sliding_window_view(x, _N)[::_H] * win, axis=1)


def _istft(spec, win, length):
    frames = np.fft.irfft(spec, _N, axis=1) * win
    out = np.zeros(_H * (len(frames) - 1) + _N)
    norm = np.zeros_like(out)
    for i, f in enumerate(frames):
        out[i * _H:i * _H + _N] += f
        norm[i * _H:i * _H + _N] += win * win
    return (out / np.maximum(norm, 1e-6))[_N:_N + length]


def _common(a, b, sr):
    """a と b に共通する音(1チャンネル)。"""
    win = np.hanning(_N + 1)[:-1]
    sa, sb = _stft(a, win), _stft(b, win)
    ma, mb = np.abs(sa), np.abs(sb)
    m = np.minimum(ma, mb)
    m = np.minimum(m, 1.5 * _median(m, 8))
    k = int(_VOICE_HZ * _N / sr)
    m[:, :k] = np.minimum(m[:, :k], 1.25 * _median(m[:, :k + 40].T, 28).T[:, :k])
    src = np.where(ma <= mb, sa, sb)
    return _istft(src / np.maximum(np.abs(src), 1e-12) * m, win, len(a))


def _lag(x, y, sr):
    """y が x より何サンプル遅れているか(±0.1秒)と、その似かた(0〜1)。"""
    r = int(0.1 * sr)
    size = 1 << int(np.ceil(np.log2(len(x) + len(y) + r)))
    c = np.abs(np.fft.irfft(np.fft.rfft(y, size) * np.conj(np.fft.rfft(x, size)), size))
    c = np.concatenate([c[-r:], c[:r + 1]])
    j = int(np.argmax(c))
    power = float(np.sqrt((x * x).sum() * (y * y).sum()))
    return j - r, (float(c[j]) / power if power > 0 else 0.0)


def strip(a, b, sr, gain, t0, t1):
    """a(1P)の t0〜t1 秒を、b(2P)と共通の音だけにした (N, 2)。別の素材なら None。

    2本の頭のずれは、声の前の効果音どうしを重ねて測る。gain は b に掛けて
    a にそろえる倍率。"""
    n = len(a)
    head = int(min(t0, 0.8) * sr)
    lag, match = _lag(a[:head].sum(1), b[:head].sum(1), sr)
    if match < _MIN_MATCH:
        return None
    b = np.pad(b, ((max(0, -lag), 0), (0, 0)))[max(0, lag):][:n] * gain
    b = np.pad(b, ((0, n - len(b)), (0, 0)))
    i0, i1 = max(0, int((t0 - _PAD) * sr)), min(n, int((t1 + _PAD) * sr))
    t = np.arange(i0, i1) / sr
    w = (np.clip((t - t0 + _FADE) / _FADE, 0, 1)
         * np.clip((t1 + _FADE - t) / _FADE, 0, 1))
    out = np.array(a, dtype=np.float32)
    for c in (0, 1):
        out[i0:i1, c] = (a[i0:i1, c] * (1 - w)
                         + _common(a[i0:i1, c], b[i0:i1, c], sr) * w)
    return out


def make(path_1p, path_2p, out, gain, t0, t1):
    """wav 2本から声なしの wav を作る。作れたら True。"""
    a, sr = _read(path_1p)
    b, sr2 = _read(path_2p)
    got = strip(a, b, sr, gain, t0, t1) if sr == sr2 else None
    if got is None:
        return False
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(got, -1, 1) * 32767).astype("<i2").tobytes())
    return True
