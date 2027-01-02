# -*- coding: utf-8 -*-
"""演奏モードの「叩いた記録」。

**なぜ別の入れ物にするのか**
再生モードの画面は、コンボもスコアも魂ゲージも「良」のポップも、
すべて *いまの時刻* から二分探索で導いている。状態を持たないから、
どこへシークしても矛盾しないし、録画がフレームを飛び飛びに描いても
成立する。判定はその逆で、「どの音符をいつ何で叩いたか」という状態が
要る。混ぜると再生側の性質(シーク安全・録画可能)が壊れるので、
演奏のぶんだけをここに閉じ込め、画面は演奏モードのときだけここを見る。

判定窓は難易度で変えず、**すべて鬼の値**を使う(利用者の指定)。
"""

import bisect
from array import array
from operator import itemgetter

from neotja.constants import KIND_DON
from neotja.gauge import GaugeModel
from neotja.score import ROLL_HIT_SCORE, compute_scoring

#: 面(ドン)の音符と縁(カツ)の音符。大音符も同じ扱いにする。
DON_CHARS = frozenset("13")
KA_CHARS = frozenset("24")

#: 入力の種類。定義は constants(譜面プレビュー側も使うため)。

#: 判定の名前。画面の絵(Judge.png)の段の並びと同じ順。
JUDGE_GOOD = "good"
JUDGE_OK = "ok"
JUDGE_BAD = "bad"

#: 窓の端ちょうどを、小数の誤差で外さないためのゆとり(秒)。
EPS = 1e-9

#: 連打の帯が赤くなる速さ。1打で足すぶんと、毎秒戻るぶんと、ためられる上限。
#: Anasoko(Notes.cs / GameKeyProc.cs)の値をそのまま採った。叩けば 0.25 ずつ
#: 濃くなり、手を止めると毎秒 1.0 の割合で黄色へ戻る。最濃(1.0)は素早い4打で
#: ほぼ届く程度で、上限 1.5 まで貯められるぶん、手を止めてもしばらくは最濃の
#: まま — 「4打ちょうどで最濃」ではない(減衰があるので届かない)。
ROLL_COLOR_PER_HIT = 0.25
ROLL_COLOR_DECAY = 1.0          # 毎秒
ROLL_COLOR_CAP = 1.5


class _Span:
    """連打・風船・くす玉の1区間ぶんの記録。

    数だけでは足りなくなったので入れ物にした。風船は「いつ割れたか」、
    連打は「いまどれだけ赤いか」を持つ必要があり、どちらも叩いた時刻に
    依存する(画面はあとから任意の時刻で引きに来る)。"""

    __slots__ = ("start", "end", "need", "hits", "don_only",
                 "color", "color_t", "begun", "pop_t")

    def __init__(self, start, end, need, don_only):
        self.start = float(start)
        self.end = float(end)
        #: 必要打数。連打は 0(いくらでも叩ける)。
        self.need = int(need)
        #: 風船・くす玉は面でしか叩けない(縁は無反応)。連打は両方。
        self.don_only = bool(don_only)
        self.reset()

    def reset(self):
        self.hits = 0
        #: 連打の赤み。color_t 時点の値で、そこから毎秒 ROLL_COLOR_DECAY 戻る。
        self.color = 0.0
        self.color_t = self.start
        #: 一度でも叩いたか。風船は叩くまで画面に出さない。
        self.begun = False
        #: 叩ききって割れた譜面時刻。割れていなければ None。
        self.pop_t = None

    def _color_raw(self, now):
        """now 時点の貯め値。**1.0 で頭打ちにしない** — 上限は 1.5 で、
        1.0 を超えたぶんが「手を止めてもしばらく最濃のまま」の猶予になる。
        ここで 1.0 に丸めると猶予が貯まらない(一度そう書いて取りこぼした)。"""
        v = self.color - ROLL_COLOR_DECAY * max(0.0, float(now) - self.color_t)
        return max(0.0, v)

    def color_at(self, now):
        """now 時点の赤み 0..1。画面が色を混ぜるのに使う表示用の値。"""
        return min(1.0, self._color_raw(now))

    def hit(self, now):
        """1打入れる。入らなかった(叩ききっている)なら False。"""
        if self.need > 0 and self.hits >= self.need:
            return False
        self.hits += 1
        self.begun = True
        self.color = min(ROLL_COLOR_CAP, self._color_raw(now) + ROLL_COLOR_PER_HIT)
        self.color_t = float(now)
        if self.need > 0 and self.hits >= self.need and self.pop_t is None:
            self.pop_t = float(now)
        return True


class PlayState:
    """1つの譜面を叩いている最中の記録。

    使い方は2つだけ。

      advance(now)      … 時間を進める。通り過ぎた音符を不可にする
      press(now, kind)  … 叩いた。判定して結果を返す

    どちらも譜面時刻(秒)で呼ぶ。判定の結果は音符の番号ごとに覚えるので、
    画面側は judge_of(i) で引ける。
    """

    #: 判定窓(秒、片側)。すべて鬼の値。
    GOOD_SEC = 0.0250
    OK_SEC = 0.0750
    BAD_SEC = 0.1083

    #: 可のときのスコア。良の半分を10点単位に切り捨てる(本家と同じ刻み)。
    OK_SCORE_RATIO = 0.5
    SCORE_UNIT = 10

    #: 魂ゲージの重み。良を1として、可は半分、不可は2つぶん減らす。
    #: 本家の減り方は難易度と譜面で変わるが、そこまでは寄せていない。
    GAUGE_GOOD = 1.0
    GAUGE_OK = 0.5
    GAUGE_BAD = -2.0

    def __init__(self, preview_data: dict, roll_hit_speed: float = 45.0):
        data = preview_data or {}
        # 画面(ChartPreviewWidget)と同じ並べ方。負の #DELAY で前後しても番号がずれない。
        notes = sorted(data.get("notes") or (), key=itemgetter(0))
        self._times = [float(n[0]) for n in notes]
        self._chars = [str(n[1]) for n in notes]
        self.note_count = len(self._times)

        self.scoring = compute_scoring(data)
        self._per_note = int(self.scoring.get("per_note") or 0)
        self._ok_score = (int(self._per_note * self.OK_SCORE_RATIO)
                          // self.SCORE_UNIT * self.SCORE_UNIT)

        # 連打・風船・くす玉。
        self._spans = []
        for group in ("rolls", "balloons", "kusudamas"):
            is_roll = (group == "rolls")
            for span in data.get(group) or []:
                self._spans.append(_Span(
                    span[0], span[1],
                    0 if is_roll else int(span[-1]),
                    don_only=not is_roll))
        self._spans.sort(key=lambda s: s.start)
        self._span_starts = [s.start for s in self._spans]

        # 魂ゲージは「走っている値」。上限は入魂に要る打数で、そこで頭打ちに
        # する(頭打ちにしないと、満タンから不可を出しても目盛が減らない)。
        self._gauge_cap = float(GaugeModel(data).notes_to_max)

        self.reset()

    # ------------------------------------------------------------------
    def timing_summary(self):
        """hit_offsets を ms でまとめる。叩いていなければ None。"""
        offs = sorted(o * 1000.0 for o in getattr(self, "hit_offsets", []))
        if not offs:
            return None
        n = len(offs)
        return {"n": n, "mean": sum(offs) / n, "median": offs[n // 2],
                "early": sum(1 for o in offs if o < 0),
                "late": sum(1 for o in offs if o > 0)}

    def dump_timing(self):
        """計測結果を %LOCALAPPDATA%\\NeoTJAEditor\\judge_timing.log へ足す。"""
        s = self.timing_summary()
        if s is None:
            return
        try:
            import datetime
            from neotja import settings
            path = settings.crash_log_path().parent / "judge_timing.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            offs = " ".join(f"{o * 1000:+.0f}" for o in self.hit_offsets)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} "
                        f"打数 {s['n']}  平均 {s['mean']:+.1f}ms  "
                        f"中央 {s['median']:+.1f}ms  早 {s['early']} / 遅 {s['late']}\n"
                        f"  {offs}\n")
        except OSError:
            pass
        self.hit_offsets = []

    def reset(self):
        """頭から叩き直す。"""
        if getattr(self, "hit_offsets", None):
            self.dump_timing()
        #: 叩いた音符ごとの (押した時刻 − 音符の時刻) 秒。+ が遅れ。
        #: 判定がずれて感じるという報告(2026-12-03)の計測用。
        self.hit_offsets = []
        self._judge = [None] * self.note_count
        self._hit_at = [None] * self.note_count
        #: ここより前の音符は判定が済んでいる(不可の見送りを含む)。
        self._cursor = 0
        #: ここより前の音符は、コンボとゲージへ足し終えている。
        self._settled = 0
        #: 叩いた音符の番号(譜面の順)。画面が直近の打を探すのに使う。
        self.hit_notes = array("I")
        self.combo = 0
        self.max_combo = 0
        self.score = 0
        self.good = 0
        self.ok = 0
        self.bad = 0
        self.roll_hits = 0
        #: 直近の判定 (譜面時刻, 判定, 音符の文字, コンボ番号)。無ければ None。
        self.last_judge = None
        #: 直近の入力 (譜面時刻, 種類)。太鼓を光らせるのに使う。
        self.last_press = None
        self._presses = []
        #: 点が入った (譜面時刻, 点)。加算の表示に使う(0 点は入れない)。
        self._gains = []
        #: 魂ゲージの走っている値(良を1とした「叩いた数」)。式で出し直さず
        #: 打つたびに足し引きする — **毎打ごとに0で止める**ので、一度崩れた
        #: あとでも叩けば戻る。式のままだと引き算が残って戻らなかった。
        self._gauge = 0.0
        #: 前の曲から続いているコンボ(段位)。切れたら 0。
        self._carry = 0
        #: この曲だけで数えた最大コンボ。
        self.song_max_combo = 0
        for s in self._spans:
            s.reset()

    def start_from(self, combo=0, max_combo=0, score=0, gauge=0.0, cap=None):
        """前の曲の続きから始める(段位)。叩き始める前に1回だけ呼ぶ。"""
        self.combo = self._carry = int(combo)
        self.max_combo, self.score = int(max_combo), int(score)
        if cap is not None:
            self._gauge_cap = float(cap)
        self._gauge = min(self._gauge_cap, float(gauge))

    # ------------------------------------------------------------------
    def advance(self, now: float):
        """時間を進める。不可の窓を出た未判定の音符を不可にする。

        コンボとゲージは**譜面の順に**足す。先の音符を見逃したまま次を叩いたとき、
        見逃しが後から来て、叩けた音符のコンボまで消すのを防ぐ。"""
        limit = float(now) - self.BAD_SEC - EPS
        i = self._settled
        while i < self.note_count:
            res = self._judge[i]
            if res is None:
                if self._times[i] >= limit:
                    break
                self._miss(i, self._times[i] + self.BAD_SEC)
            elif res == JUDGE_BAD:          # 叩いて出した不可(数は press で足した)
                self.combo = self._carry = 0
                self._add_gauge(self.GAUGE_BAD)
            else:
                self.combo += 1
                self.max_combo = max(self.max_combo, self.combo)
                self.song_max_combo = max(self.song_max_combo, self.combo - self._carry)
                self._add_gauge(self.GAUGE_GOOD if res == JUDGE_GOOD else self.GAUGE_OK)
            i += 1
        self._settled = i
        c = self._cursor
        while c < i and self._times[c] < limit:
            c += 1
        self._cursor = c

    def _miss(self, i, when):
        """不可の窓を出た音符を見送りにする。

        **last_judge は動かさない。** 本家は判定文字を「叩いたとき」だけ
        出していて、見送りでは「不可」の文字も火花も出ない。ここを動かすと
        画面がそれを拾って出してしまう(実際に出ていた)。"""
        self._judge[i] = JUDGE_BAD
        self.bad += 1
        self.combo = self._carry = 0
        self._add_gauge(self.GAUGE_BAD)

    def _add_gauge(self, delta):
        """魂ゲージを動かす。0 と入魂で止める。

        **足し引きのたびに止めるのが肝。** まとめて式で出すと、大きく崩れた
        ぶんの引き算が残り、そのあとどれだけ叩いても戻らなかった。"""
        self._gauge = max(0.0, min(self._gauge_cap, self._gauge + float(delta)))

    # ------------------------------------------------------------------
    def press(self, now: float, kind: str, side: int = 0, shown=None):
        """叩いた。結果を返す。

        戻り値は次のどれか。
          ("note", 音符の番号, 判定)   … 音符を叩いた
          ("roll", 区間の番号)         … 連打・風船を叩いた
          ("empty", None)              … 何も無いところを叩いた(空打ち)

        空打ちでも打音は鳴らす(本家と同じ)ので、呼び出し側は戻り値に
        関わらず音を出してよい。

        side は叩いた側(0=左 / 1=右)。判定には使わず、太鼓のどちらの半分を
        光らせるかにだけ使う。

        now は**判定に使う**時刻(インプットラグを引いたもの)。shown は実際に
        押した時刻で、光・飛ぶ音符・点など**画面に出す**記録はこちらで残す
        (now で残すと、引いたぶんだけ演出が進んだ所から始まる)。
        """
        now = float(now)
        shown = now if shown is None else float(shown)
        self.last_press = (shown, kind)
        self._presses.append((shown, kind, int(side)))
        if len(self._presses) > 64:
            del self._presses[:-64]

        # --- 連打・風船が先。区間の中では音符の判定より優先する ---
        j = self._span_at(now)
        popped = False
        if j is not None:
            span = self._spans[j]
            # 割れた後の風船は、すぐ後ろの音符の早打ちを飲み込まない。
            popped = span.need > 0 and span.hits >= span.need
            if not popped:
                # 風船・くす玉は面でしか叩けない。縁は区間の中でも素通りさせる
                # (打音だけ鳴って何も起きない)。連打は面でも縁でも1打。
                if span.don_only and kind != KIND_DON:
                    return ("empty", None)
                if span.hit(shown):
                    self.roll_hits += 1
                    self.score += ROLL_HIT_SCORE
                    self._gain(shown, ROLL_HIT_SCORE)
                return ("roll", j)

        # --- 「その面の」未判定の音符 ---
        # **面と縁を取り違えても音符は消費しない。** 本家は面用と縁用の
        # ねらいを別々に持っていて、ドンの音符しか窓に無いところでカツを
        # 叩いても、音符には一切触れず空打ち音だけが鳴る。
        i = self._nearest(now, kind == KIND_DON)
        if i is None:
            return ("empty", None)
        off = now - self._times[i]
        dt = abs(off)
        # 割れた後の余分な連打を、後ろの音符の早すぎる不可にしない。
        if popped and dt > self.OK_SEC + EPS:
            return ("empty", None)
        self.hit_offsets.append(off)

        if dt <= self.GOOD_SEC + EPS:
            res, gain = JUDGE_GOOD, self._per_note
            self.good += 1
        elif dt <= self.OK_SEC + EPS:
            res, gain = JUDGE_OK, self._ok_score
            self.ok += 1
        else:
            res, gain = JUDGE_BAD, 0
            self.bad += 1
        self._judge[i] = res
        self._hit_at[i] = shown
        if not self.hit_notes or i > self.hit_notes[-1]:
            self.hit_notes.append(i)
        else:
            bisect.insort(self.hit_notes, i)
        if gain:
            self.score += gain
            self._gain(shown, gain)
        self.advance(now)
        self.last_judge = (shown, res, self._chars[i], self.combo)
        return ("note", i, res)

    def _gain(self, now, pts):
        if pts > 0:
            self._gains.append((float(now), int(pts)))
            if len(self._gains) > 256:
                del self._gains[:-128]

    def gains_in(self, t0, t1):
        """t0〜t1 に入った点 [(時刻, 点)]。不可(0 点)は入っていない。"""
        return [g for g in self._gains if t0 <= g[0] <= t1]

    def _nearest(self, now, want_don):
        """叩いた面と同じ種類の未判定の音符から、狙ったはずの1つを選ぶ。

        ふだんはいちばん近いもの。ただし細かい配置(24分など)を一定に遅れて
        叩くと、次の音符のほうが近くなって1打ずつずれる。可の窓が重なる所では
        先に来た音符を優先する(ゆぅさんの修正案を参考、2027-01-03)。

        種類が違う音符は、窓の中にあっても無かったことにして素通りさせる。"""
        reach = self.BAD_SEC + EPS
        half = self.OK_SEC * 0.5 + EPS
        lo = bisect.bisect_left(self._times, now - reach, self._settled)
        hi = bisect.bisect_right(self._times, now + reach, lo)
        best = due = None
        best_dt = float("inf")
        for i in range(lo, hi):
            if self._judge[i] is not None or (self._chars[i] in DON_CHARS) != bool(want_don):
                continue
            off = now - self._times[i]
            if due is None and 0 < off <= self.OK_SEC + EPS:
                if off <= half:
                    due = i
                elif self._same_pace(i, off):
                    return i
            if abs(off) < best_dt:
                best, best_dt = i, abs(off)
            if off <= EPS:              # これより後ろは遠くなるだけ
                break
        if due is None or due == best:
            return best
        late = now - self._times[due]
        if late <= self.GOOD_SEC + EPS:
            return due
        close = self._times[best] - self._times[due] <= self.OK_SEC + EPS
        return due if late <= half and close else best

    def _same_pace(self, i, off):
        """1つ前の音符から、同じくらいの遅れで叩き続けているか。

        見逃した直後・離れた配置・間隔が変わったときは False。"""
        return (i > 0 and self.last_judge is not None and bool(self.hit_offsets)
                and self._hit_at[i - 1] == self.last_judge[0]
                and self._judge[i - 1] in (JUDGE_GOOD, JUDGE_OK)
                and 0 < self._times[i] - self._times[i - 1] <= self.OK_SEC + EPS
                and abs(off - self.hit_offsets[-1]) <= self.GOOD_SEC * 0.5 + EPS)

    def _span_at(self, now):
        """now が入っている連打・風船の区間。無ければ None。"""
        if not self._spans:
            return None
        i = bisect.bisect_right(self._span_starts, now) - 1
        if i < 0:
            return None
        return i if now <= self._spans[i].end else None

    # ------------------------------------------------------------------
    def judge_of(self, i):
        """音符 i の判定。まだなら None。"""
        return self._judge[i] if 0 <= i < self.note_count else None

    def hit_time(self, i):
        """音符 i を叩いた譜面時刻。叩いていなければ None(見送りの不可を含む)。"""
        return self._hit_at[i] if 0 <= i < self.note_count else None

    #: 開始時刻を突き合わせるときの許容。譜面データは同じ計算から来るので
    #: 本来ぴたり一致するが、浮動小数の往復で末尾がずれても拾えるようにする。
    SPAN_MATCH_SEC = 1e-6

    def span_at(self, now):
        """now が入っている区間。無ければ None。画面から引くための公開口。"""
        j = self._span_at(now)
        return None if j is None else self._spans[j]

    def span_at_start(self, start: float):
        """開始時刻 start の区間。無ければ None。

        レーンの描画は区間を「開始時刻」で持っているので、こちらの通し番号
        ではなく時刻で引けるようにする。"""
        if not self._spans:
            return None
        i = bisect.bisect_left(self._span_starts, start - self.SPAN_MATCH_SEC)
        if i >= len(self._spans):
            return None
        if abs(self._span_starts[i] - start) > self.SPAN_MATCH_SEC:
            return None
        return self._spans[i]

    def recent_presses(self, now, window):
        """window 秒以内の入力 [(経過秒, 種類, 側), ...]、新しい順。太鼓の光用。"""
        out = []
        for t, kind, side in reversed(self._presses):
            el = now - t
            if el < 0.0:
                continue
            if el >= window:
                break
            out.append((el, kind, side))
        return out

    def gauge_hits(self):
        """魂ゲージへ渡す「叩いた数」。良を1、可を半分、不可を引き算で。

        数え直しではなく、打つたびに動かして 0 と入魂で止めた値をそのまま
        返す(_add_gauge を参照)。"""
        return self._gauge

    def finished(self, now):
        """最後の音符の不可窓を過ぎたか。リザルトを出す合図に使う。"""
        if not self._times:
            return True
        return self._times[-1] < float(now) - self.BAD_SEC - EPS
