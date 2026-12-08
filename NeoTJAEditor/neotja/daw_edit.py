"""DAW の切り貼りで、つなぎ目を短いクロスフェードでなめらかにする(2026-12-08)。

音の波は 0 以外の所で切れることがほとんどなので、そのままつなぐと継ぎ目で
波形が段になり「プチッ」と鳴る。REAPER などは編集のたびに短いクロスフェードを
自動で掛けている。ここでも継ぎ目の前後 JOIN_FADE_SEC ずつを重ねて入れ替える。

長さは変えない(つないだ結果は素直に並べたときと同じ長さ)。OFFSET の計算や
選んだ範囲の位置がずれないように。
"""
import numpy as np

#: 継ぎ目の片側の長さ(秒)。前後合わせて 10ms 重ねる。聞いて分かる長さではない。
JOIN_FADE_SEC = 0.005


def fade_frames(sr):
    return max(1, int(round(JOIN_FADE_SEC * sr)))


def _ramps(length, ndim):
    """直線の 1→0 と 0→1(足すと常に 1)。同じ曲の中をつなぐと前後が似た音に
    なりやすく、等パワー(cos/sin)だと重なった所が最大 1.4 倍に膨らんで割れる
    ことがある。直線なら膨らまない(似ていない音どうしでも 10ms のへこみで、
    聞き分けられない)。"""
    t = (np.arange(length, dtype=np.float32) + 0.5) / length
    fi = t.astype(np.float32)
    fo = (1.0 - t).astype(np.float32)
    if ndim == 2:
        fo, fi = fo[:, None], fi[:, None]
    return fo, fi


def join(left, le, right, rs, sr):
    """left[:le] の後ろに right[rs:] をつなぐ。継ぎ目のまわり 2h フレームは、
    left の続き(le より後ろ)と right の手前(rs より前)を重ねて入れ替える。

    重ねる窓は継ぎ目の前後半分ずつが基本。片側に音が無いとき(貼り付ける音の
    手前・曲の終わりの後ろなど)は、両方に音がある側へ窓をずらす。0 で埋めて
    重ねると、無い側の音が窓の真ん中で急に立ち上がって段になる。

    結果の長さは le + (len(right) - rs)。"""
    # 片側が空(曲の頭へ貼る・終わりへ貼る)なら、重ねる相手がいない。
    # 空の側の向こうの音を混ぜると、そこに無いはずの音が聞こえるので、
    # 残る側の端を立ち上げる / 下げるだけにする。
    if le <= 0:
        return fade_head(right[rs:].astype(np.float32, copy=True), sr)
    if rs >= right.shape[0]:
        return fade_tail(left[:le].astype(np.float32, copy=True), sr)
    h = fade_frames(sr)
    w = 2 * h
    # 継ぎ目より前に置ける長さ p は「right の手前」と「left の頭から」で決まり、
    # 後ろに置ける長さ q は「left の続き」と「right の残り」で決まる。
    p_max = min(rs, le)
    q_max = min(left.shape[0] - le, right.shape[0] - rs)
    p = min(h, p_max)
    q = min(w - p, q_max)
    p = min(w - q, p_max)
    if p + q <= 0:
        # 重ねる音がどちらにも無い: 左の終わりを下げ、右の頭を立ち上げる。
        a = fade_tail(left[:le].astype(np.float32, copy=True), sr)
        b = fade_head(right[rs:].astype(np.float32, copy=True), sr)
        return np.concatenate([a, b], axis=0)
    fo, fi = _ramps(p + q, left.ndim)
    mid = left[le - p:le + q] * fo + right[rs - p:rs + q] * fi
    return np.concatenate([left[:le - p], mid, right[rs + q:]], axis=0).astype(np.float32)


def fade_head(pcm, sr):
    """頭を 0 から立ち上げる(頭を削って、曲の途中から始まるようになったとき)。"""
    h = min(fade_frames(sr) * 2, pcm.shape[0])
    if h > 0:
        _fo, fi = _ramps(h, pcm.ndim)
        pcm[:h] *= fi
    return pcm


def fade_tail(pcm, sr):
    """終わりを 0 まで下げる(後ろを削って、曲の途中で終わるようになったとき)。"""
    h = min(fade_frames(sr) * 2, pcm.shape[0])
    if h > 0:
        fo, _fi = _ramps(h, pcm.ndim)
        pcm[pcm.shape[0] - h:] *= fo
    return pcm


def cut(pcm, i0, i1, sr):
    """pcm の [i0, i1) を消して詰める。頭や終わりを削ったら、その端を立ち上げ /
    下げる。"""
    n = pcm.shape[0]
    if i0 <= 0:
        return fade_head(pcm[i1:].astype(np.float32, copy=True), sr)
    if i1 >= n:
        return fade_tail(pcm[:i0].astype(np.float32, copy=True), sr)
    return join(pcm, i0, pcm, i1, sr)


def insert(pcm, i0, i1, clip, sr):
    """pcm の [i0, i1) を clip に置き換える(i0 == i1 なら挟むだけ)。
    継ぎ目は2か所とも重ねてつなぐ。"""
    clip = clip.astype(np.float32, copy=False)
    a = join(pcm, i0, clip, 0, sr)
    return join(a, i0 + clip.shape[0], pcm, i1, sr)
