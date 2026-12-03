"""判定の自動調整(InputLagFrame を叩いて決める)。

短い譜面をメトロノームに合わせて叩いてもらい、音符の時刻からのずれの
平均を InputLagFrame の候補にする。譜面は利用者の指定(2026-12-03)、
音は無音(メトロノームは要らないと利用者 2026-12-03)。時計を回すためだけの
無音の WAV をここで作る。
"""
import math
import wave
from pathlib import Path

BPM = 200.0
#: 頭の空き(秒)。少し間を置いてから音符が来る。
LEAD = 2.4

CHART = """\
1000200010102000,
1011201020101120,
2000100020201020,
1020112110102000,
1000200010102010,
2010201011102010,
2022102020102010,
1012221210403040,
3,
"""

#: これより少ない打数なら値を出さない。
MIN_HITS = 20
#: 打ちのばらつき(標準偏差 ms)がこれを超えたら値を出さない。
MAX_SPREAD_MS = 45.0

RATE = 44100


def calib_dir() -> Path:
    from neotja import settings
    return settings.crash_log_path().parent / "calibration"


def _measures() -> int:
    return CHART.count(",")


def _write_wav(path: Path):
    """譜面の長さぶんの無音。再生位置(=判定の時計)を回すためだけに要る。"""
    total = LEAD + _measures() * 4 * 60.0 / BPM + 1.5
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(2) * int(total * RATE))


def prepare() -> Path:
    """調整用の TJA(と無音の WAV)を書いて、その TJA の場所を返す。"""
    d = calib_dir()
    d.mkdir(parents=True, exist_ok=True)
    wav = d / "silence.wav"
    if not wav.exists():
        _write_wav(wav)
    tja = d / "判定調整.tja"
    tja.write_text(
        "TITLE:判定調整\nBPM:%g\nWAVE:silence.wav\nOFFSET:%g\n"
        "COURSE:Oni\nLEVEL:1\n\n#START\n#BPMCHANGE %g\n#SCROLL 1\n#MEASURE 4/4\n%s#END\n"
        % (BPM, -LEAD, BPM, CHART, ),
        encoding="utf-8")
    return tja


def suggest(offsets_sec):
    """叩いたずれ(秒、+が遅れ)から InputLagFrame(ms)の候補を出す。

    戻り値 (値 or None, 平均ms, 打数, ばらつきms)。値が None なら出せない。
    InputLagFrame は「叩いた時刻からこれだけ引く」ので、平均のずれがそのまま
    候補になる(早く叩く癖 = 平均がマイナス → マイナスを入れる)。"""
    ms = [o * 1000.0 for o in offsets_sec]
    n = len(ms)
    if n == 0:
        return None, 0.0, 0, 0.0
    mean = sum(ms) / n
    sd = math.sqrt(sum((m - mean) ** 2 for m in ms) / n)
    if n < MIN_HITS or sd > MAX_SPREAD_MS:
        return None, mean, n, sd
    return int(round(max(-200, min(200, mean)))), mean, n, sd
