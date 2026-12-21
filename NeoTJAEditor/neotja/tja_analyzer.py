from neotja.measure_value import MEASURE_PATTERN, fmt_meter, parse_meter
import bisect
import re
from decimal import Decimal

from neotja.se_text import compute_se_labels
from neotja.theme import COLORS


def _header_value(content, key):
    """TJA のヘッダ(例 TITLE:)の値を返す。無ければ空文字。"""
    prefix = key + ":"
    for line in (content or "").splitlines():
        t = line.strip()
        if t.upper().startswith(prefix):
            return t[len(prefix):].strip()
    return ""


def _subtitle(content):
    """SUBTITLE: の中身。先頭の "--" "++" は出し方の印なので外す。"""
    s = _header_value(content, "SUBTITLE")
    return s[2:].strip() if s.startswith(("--", "++")) else s


#: 譜面分岐の系統。本家の呼び名は 普通 / 玄人 / 達人。
BRANCH_LEVELS = ("N", "E", "M")
#: 「自動」= 本家と同じく #BRANCHSTART の条件で区間ごとに決める。
BRANCH_AUTO = "auto"


def _branch_cond(line):
    """`#BRANCHSTART r,2,3` → ("r", 2.0, 3.0)。読めなければ ("", None, None)。

    種類は r(連打数) / p(精度%) / s(スコア) など。しきい値は「以上」で、
    負の数を書くと必ず満たす = 強制分岐になる(`#BRANCHSTART r,-2,-1` なら
    いつでも達人)。書き方が壊れていても落とさない — 壊れた条件は「条件なし」
    として扱い、普通のまま流す。"""
    body = line.split("//", 1)[0].strip()
    parts = body.split(None, 1)
    if len(parts) < 2:
        return ("", None, None)
    args = [x.strip() for x in parts[1].split(",")]
    typ = args[0].lower() if args else ""

    def num(i):
        try:
            return float(args[i])
        except (IndexError, ValueError):
            return None
    return (typ, num(1), num(2))


#: 風船・くす玉を叩く速さの下限(打/秒)。
BALLOON_MIN_HIT_SPEED = 30.0


def balloon_hit_speed(roll_speed):
    """風船・くす玉を叩く速さ(打/秒)。設定の連打秒速が 30 未満なら 30、
    それ以上なら設定どおり(利用者の指定 2026-12-04)。黄色い連打は設定どおり
    のままで、これを使うのは風船・くす玉だけ。"""
    try:
        v = float(roll_speed)
    except (TypeError, ValueError):
        v = 45.0
    return max(BALLOON_MIN_HIT_SPEED, v)


def balloon_speed_of(data):
    """譜面データ → 風船・くす玉を叩く速さ。古いデータ(balloon_hit_speed を
    持たない)は roll_hit_speed から求める。"""
    data = data or {}
    if data.get("balloon_hit_speed") is not None:
        return float(data["balloon_hit_speed"])
    return balloon_hit_speed(data.get("roll_hit_speed", 45))


def balloon_pop_spans(spans, roll_hit_speed):
    """風船・くす玉の区間を「叩ききって割れる時刻」で切り詰めて返す。

    本家は指定打数を叩ききった瞬間に割れるので、TJA の区間([7]〜[8])を
    そのまま使うと必ず区間の終わりまで残ってしまう。設定の連打秒速で
    必要打数を割った時間で終わらせる。叩ききれないほど短い区間なら
    区間の終わりのまま。

    表示(レーン)と打音(スケジュール)の両方がこれを通ることが大事で、
    片方だけに掛けると「数字は 0 なのに音がまだ鳴る」ようにズレる。
    スコア(score.py)も加算のタイミングはこの切り詰めに合わせる(音が止まって
    から点だけ入り続けないように)。ただし**打数=合計点**は秒速に依存させたく
    ないので、あちらは打数だけ生の区間から秒速18打で数える。"""
    speed = max(1.0, float(roll_hit_speed or 45))
    out = []
    for sp in spans or []:
        sp = tuple(sp)
        need = int(sp[-1]) if len(sp) > 1 else 0
        end = float(sp[1])
        if need > 0:
            end = min(end, float(sp[0]) + need / speed)
        out.append((sp[0], end) + sp[2:])
    return out


def balloon_pop_time(span, roll_hit_speed):
    """その風船・くす玉が割れる(= 最後の1打が入る)時刻。割れないなら None。

    balloon_pop_spans を通した区間を渡す。打は区間の頭から 1/秒速 ごとに
    入るので、**最後の1打は終点の1打ぶん手前**。終点そのものは「最後の打の
    間隔が終わる所」で、音を鳴らす所ではない(利用者の指定 2026-10-08:
    最後の1打はドンではなく風船の音)。"""
    if not balloon_pops(span, roll_hit_speed):
        return None
    speed = max(1.0, float(roll_hit_speed or 45))
    return max(float(span[0]), float(span[1]) - 1.0 / speed)


def balloon_pops(span, roll_hit_speed):
    """その風船・くす玉を叩ききれるか(= 割れるか)。

    balloon_pop_spans を通したあとの区間を渡す。割れるものは
    end - start がちょうど 必要打数/秒速 になっているので、その長さで
    何打入るかを数えれば足りる。区間が短くて叩ききれなかったものは
    end が TJA の区間終わりのままなので、打数が必要数に届かない。"""
    need = int(span[-1]) if len(span) > 1 else 0
    if need <= 0:
        return False
    speed = max(1.0, float(roll_hit_speed or 45))
    # 浮動小数の丸めで 1 打足りなくならないよう、わずかに余裕を持たせる。
    return int((float(span[1]) - float(span[0])) * speed + 1e-6) >= need


def _meter_num(x):
    """拍子の分子・分母を外へ渡す形に。整数なら int、小数なら float。"""
    return int(x) if x == int(x) else float(x)


class TJACourseAnalyzer:
    #: COURSE: に書ける名前 → こちらの呼び名。大文字小文字は問わない
    #: (下の course_key を通すこと)。"Ura" / "Ura Oni" / "Oni_Ura" は
    #: 裏譜面のよくある書き方で、対応表に無かったため「おに」と同じものと
    #: 見なされていた。同じコースが2つになるので、裏を選ぶと表が出て、
    #: 風船の打数も表のものが出ていた(利用者の報告 2026-11-06)。
    DIFF = {"0": "Easy", "Easy": "Easy", "1": "Normal", "Normal": "Normal",
            "2": "Hard", "Hard": "Hard", "3": "Oni", "Oni": "Oni",
            "4": "Edit", "Edit": "Edit",
            "Ura": "Edit", "UraOni": "Edit", "Ura Oni": "Edit",
            "Oni_Ura": "Edit", "OniUra": "Edit", "Edit Oni": "Edit"}
    #: 大文字小文字を無視して引くための控え。
    _DIFF_CI = {k.lower().replace(" ", "").replace("_", ""): v
                for k, v in DIFF.items()}

    @classmethod
    def course_key(cls, name, fallback="Oni"):
        """COURSE: の中身 → こちらの呼び名。大文字小文字と空白は問わない。"""
        s = str(name or "").strip()
        if s in cls.DIFF:
            return cls.DIFF[s]
        return cls._DIFF_CI.get(
            s.lower().replace(" ", "").replace("_", ""), fallback)
    DIFF_LABEL = {"Easy": "かんたん", "Normal": "ふつう", "Hard": "むずかしい", "Oni": "おに", "Edit": "おに(裏)"}
    # かんたん=赤, ふつう=黄緑, むずかしい=水色, おに=ピンク, おに(裏)=紫
    DIFF_COLOR = {"Easy": "#F44336", "Normal": "#9ACD32", "Hard": "#4FC3F7", "Oni": "#FF80AB", "Edit": "#9C27B0"}
    # サイドバーの表示順: 裏(4) > おに(3) > むずかしい(2) > ふつう(1) > かんたん(0)
    DIFF_RANK = {"Edit": 4, "Oni": 3, "Hard": 2, "Normal": 1, "Easy": 0}

    def __init__(self, config_data: dict):
        self.config_data = config_data

    @staticmethod
    def _parse_balloon_line(s):
        """BALLOON: の行 → 打数のリスト。"""
        return [int(x.strip()) for x in s.split(":", 1)[1].split(",")
                if x.strip().isdigit()]

    @classmethod
    def balloon_defs_for(cls, lines, start_idx):
        """その譜面に効く BALLOON: の値(start_idx = #START の行番号、0始まり)。

        **コースごとに別の BALLOON: を持てる**(鬼表と鬼裏など)。#START から
        上へたどり、ひとつ前の #END より上へは行かない。そこに無ければ、
        最初の COURSE: より上に書いてある BALLOON:(1コースだけのファイルで
        よくある形)を使う。

        前はファイル全体から最初の1本を拾っていたので、2つ目以降のコースが
        1つ目の打数を使っていた(利用者の報告 2026-11-06「鬼裏の風船が鬼表の
        風船打数に吸われている」)。
        """
        i = min(int(start_idx), len(lines)) - 1
        while i >= 0:
            s = lines[i].split("//", 1)[0].strip()
            if s.startswith("#END"):
                break                      # ここより上は別のコース
            if s.upper().startswith("BALLOON:"):
                return cls._parse_balloon_line(s)
            i -= 1
        for l in lines[:max(0, int(start_idx))]:
            s = l.split("//", 1)[0].strip()
            if s.upper().startswith("COURSE:"):
                break                      # コースが始まったら、そこまで
            if s.upper().startswith("BALLOON:"):
                return cls._parse_balloon_line(s)
        return []

    def parse_courses(self, content):
        lines = content.split('\n')
        result = []
        buffer = []
        cname = "Oni"
        in_score = False

        start_idx = 0
        starts = []
        for idx, line in enumerate(lines):
            s = line.strip()
            if s.startswith("COURSE:"):
                if buffer:
                    result.append({"key": cname, "data": buffer})
                    starts.append(start_idx)
                cname = self.course_key(s[7:])
                buffer = []
                in_score = False
            elif s.startswith("#START"):
                in_score = True
                start_idx = idx
                buffer.append(s)
            elif s.startswith("#END"):
                buffer.append(s)
                in_score = False
            elif in_score:
                buffer.append(s)
        if buffer:
            result.append({"key": cname, "data": buffer})
            starts.append(start_idx)

        out = []
        for c, st in zip(result, starts):
            stats = self._analyze(c["data"], lines,
                                  balloon_defs=self.balloon_defs_for(lines, st))
            out.append({
                "key": c["key"],
                "label": self.DIFF_LABEL.get(c["key"], c["key"]),
                "color": self.DIFF_COLOR.get(c["key"], COLORS["fg"]),
                "data": c["data"],
                **stats
            })
        return out

    def _pick_branch(self, cond, roll_hits, forced, available=None):
        """#BRANCHSTART の条件から、その区間で流す系統を決める。

        自動演奏(全部「良」)として見るので:
          p(精度%)  … 常に 100%
          r(連打数) … **そこまでの連打の打数の合計**(連打秒速の設定から出す。
                      風船・くす玉の打数も足す)
          その他    … 100 扱い(最良。s=スコアなどはここに落ちる)
        しきい値は「以上」。負の数なら必ず満たすので強制分岐になる。
        どちらも満たさなければ普通(命令が来るまでも普通)。

        forced に "N"/"E"/"M" が入っていれば条件を見ずにそれで固定する
        (作譜モードで系統を選んで編集するときに使う)。

        available はその区間に書かれている系統の集合。選んだ系統が書かれて
        いなければ、下の系統へ落とす(達人→玄人→普通)。"""
        if forced in BRANCH_LEVELS:
            want = forced
        else:
            typ, x, y = cond if cond else ("", None, None)
            val = float(roll_hits) if typ == "r" else 100.0
            if y is not None and val >= y:
                want = "M"
            elif x is not None and val >= x:
                want = "E"
            else:
                want = "N"
        if available:
            for lv in ("M", "E", "N")[("M", "E", "N").index(want):]:
                if lv in available:
                    return lv
        return want

    def _roll_hits(self, duration: float) -> int:
        """連打の打数。長さ(秒) × 連打秒速 の切り捨て。

        コースカード(_analyze)とプレビュー(build_preview_timeline)の両方が
        ここを通るので、2つの数字がずれない。打音・太鼓の光・スコアの加算も
        プレビューの区間に入ったこの打数をそのまま使う。

        **どんなに短くても1打は返す**(利用者の指定 2026-10-31
        「すごく短い連打でも1打は叩いてほしい」)。切り捨てだけだと
        秒速より短い連打が 0打になり、音も打数も出なかった。

        以前あった「短い連打の補正」(0.15秒以下だけ秒速50〜60で数える
        short_roll_comp)はやめた(利用者の報告 2026-11-13)。BPM 200 以上の
        2マスの連打がその枠に入り、連打秒速より速く数えられていたうえ、
        短い連打のほうが長い連打より打数が多くなることまであった。今は
        長さに対して打数が必ず増える一本の式だけにしてある。
        1e-6 は浮動小数の丸めで 0.125×40 が 4.999… になり1打減るのを防ぐ。"""
        rs = self.config_data.get("roll_speed", 45)
        if duration <= 0:
            return 0
        return max(1, int(duration * rs + 1e-6))

    def _analyze(self, data, all_lines, branch_level: str = "M",
                 balloon_defs=None):
        bpm = Decimal("120")
        # BALLOON: は**そのコースのもの**を外から渡してもらう(渡されなければ
        # ファイル全体から拾う従来の読み方)。鬼表と鬼裏のように同じ譜面に
        # 2つ以上あるとき、全体から拾うと後ろのコースが前のを使ってしまう。
        balloon_defs = list(balloon_defs) if balloon_defs else []

        for l in all_lines:
            if l.startswith("BPM:"):
                try:
                    bpm = Decimal(l[4:].strip())
                except Exception:
                    pass
            elif l.startswith("BALLOON:") and not balloon_defs:
                balloon_defs = self._parse_balloon_line(l.strip())

        events = []
        # Same branch handling as build_preview_timeline() (see its
        # docstring): only branch_level's notes/commas count, so a chart
        # with #BRANCHSTART doesn't triple-count notes/measures across
        # Normal+Expert+Master. No branch selector exists for the sidebar,
        # so this always assumes the hardest (Master) branch.
        branch_active = True
        for line in data:
            line = line.split("//")[0].strip()
            if not line:
                continue
            if line.startswith("#"):
                if line.startswith("#BPMCHANGE"):
                    try:
                        events.append(("#BPMCHANGE", Decimal(line.split()[1])))
                    except Exception:
                        pass
                elif line.startswith("#MEASURE"):
                    m = re.search(MEASURE_PATTERN, line)
                    # 分母0 (`#MEASURE 4/0`) は書きかけのタイプミスとして普通に
                    # 起こりうる。Decimal の既定コンテキストは 0 除算を送出するので、
                    # 素直に割ると解析全体が例外で落ちる。不正な #MEASURE は無視して
                    # 直前の拍子を保つ(他のディレクティブの try/except と同じ方針)。
                    if m and Decimal(m.group(2)) != 0:
                        events.append(("#MEASURE", Decimal(m.group(1)) / Decimal(m.group(2))))
                elif line.startswith("#DELAY"):
                    try:
                        events.append(("#DELAY", Decimal(line.split()[1])))
                    except Exception:
                        pass
                elif line.startswith("#BRANCHSTART"):
                    branch_active = False
                elif line.startswith("#BRANCHEND"):
                    branch_active = True
                elif line == "#N":
                    branch_active = (branch_level == "N")
                elif line == "#E":
                    branch_active = (branch_level == "E")
                elif line == "#M":
                    branch_active = (branch_level == "M")
                continue

            for c in line:
                if c in "0123456789":
                    if not branch_active:
                        if c in "79":
                            # 流さない系統の風船も BALLOON: の番号は進める
                            # (譜面の頭から本文の順に割り当てる)。
                            events.append(("BSKIP", c))
                        continue
                    events.append(("NOTE", c))
                elif c == ",":
                    if not branch_active:
                        continue
                    events.append(("COMMA", None))

        measures = []
        cur_m = []
        for ev in events:
            if ev[0] == "COMMA":
                measures.append(cur_m)
                cur_m = []
            else:
                cur_m.append(ev)
        if cur_m:
            measures.append(cur_m)

        total_time = Decimal("0")
        curr_bpm = bpm
        measure_val = Decimal("1")
        # BPM の幅(利用者の希望 2026-11-04)。#BPMCHANGE で通った値を全部見る
        # — 音符が無い所の変化も曲の速さには違いないので数える。
        bpm_seen = [float(bpm)] if bpm else []

        don = 0
        ka = 0
        big_don = 0
        big_ka = 0
        # 平均密度を出すための両端(利用者の指定 2026-10-25)。連打や風船は
        # 数に入れないので、端も音符(1〜4)だけで取る。
        first_note_t = None
        last_note_t = None
        roll_start_time = None
        balloon_start_time = None
        b_idx = 0

        rolls_info = []
        balloons_info = []

        for m_events in measures:
            n_len = sum(1 for ev in m_events if ev[0] == "NOTE")
            for ev in m_events:
                if ev[0] == "#BPMCHANGE":
                    curr_bpm = ev[1]
                    if curr_bpm:
                        bpm_seen.append(float(curr_bpm))
                elif ev[0] == "#MEASURE":
                    measure_val = ev[1]
                elif ev[0] == "#DELAY":
                    total_time += ev[1]
                elif ev[0] == "BSKIP":
                    b_idx += 1
                elif ev[0] == "NOTE":
                    # `#BPMCHANGE 0` でも落ちないよう curr_bpm > 0 を見る
                    # (直下の空小節加算 / build_preview_timeline と同じ防御)。
                    time_per_note = ((Decimal("240") * measure_val / curr_bpm) / n_len
                                     if (n_len > 0 and curr_bpm > 0) else Decimal("0"))
                    c = ev[1]
                    if c in "1234":
                        if first_note_t is None:
                            first_note_t = total_time
                        last_note_t = total_time
                    if c == "1":
                        don += 1
                    elif c == "2":
                        ka += 1
                    elif c == "3":
                        big_don += 1
                    elif c == "4":
                        big_ka += 1
                    elif c in "56":
                        roll_start_time = total_time
                    elif c == "7":
                        balloon_start_time = total_time
                        hits = balloon_defs[b_idx] if b_idx < len(balloon_defs) else 0
                        balloons_info.append({"duration": 0.0, "hits": hits})
                        b_idx += 1
                    elif c == "9":
                        b_idx += 1
                    elif c == "8":
                        if roll_start_time is not None:
                            dur = float(total_time - roll_start_time)
                            hits = self._roll_hits(dur)
                            rolls_info.append({"duration": dur, "hits": hits})
                            roll_start_time = None
                        elif balloon_start_time is not None:
                            dur = float(total_time - balloon_start_time)
                            if balloons_info:
                                balloons_info[-1]["duration"] = dur
                            balloon_start_time = None
                    total_time += time_per_note
            if n_len == 0 and curr_bpm > 0:
                # A measure with no NOTE events (e.g. a bar-line-only measure)
                # still occupies real time, but the per-note total_time +=
                # time_per_note loop above never runs for it - without this
                # it got skipped entirely, playing everything after it early
                # by exactly this measure's length.
                total_time += Decimal("240") * measure_val / curr_bpm

        f = float(total_time)
        m, s = divmod(int(f), 60)
        ms = int((total_time - int(total_time)) * 1000)
        time_str = f"{m}:{s:02}.{ms:03}"

        # 平均密度。**最初の音符から最後の音符まで**で割る
        # (利用者の指定 2026-10-25)。前奏・後奏の長さに引きずられない。
        #
        # 割る数は音符の数ではなく **音符の数 - 1**(利用者の指定 2026-11-01)。
        # 譜面とかWiki の数え方で、tja-tools
        # (https://whmhammer.github.io/tja-tools/) もこれに揃えている。
        # 間隔の数は音符の数より1つ少ないので、こちらが本来の「1秒あたり」。
        n_notes = don + ka + big_don + big_ka
        if first_note_t is None or last_note_t is None:
            note_span = 0.0
        else:
            note_span = float(last_note_t - first_note_t)
        density = ((n_notes - 1) / note_span) if note_span > 0 else 0.0

        return {
            "notes": n_notes,
            "density": density,
            "note_span": note_span,
            # ドン/カッは**大音符も含めた数**(tja-tools の Don+DON / Ka+KA と
            # 同じ数え方)。大音符だけの数は別に出す(利用者の希望 2026-11-04)。
            "don_count": don + big_don,
            "ka_count": ka + big_ka,
            "big_count": big_don + big_ka,
            "bpm_min": (min(bpm_seen) if bpm_seen else 0.0),
            "bpm_max": (max(bpm_seen) if bpm_seen else 0.0),
            "measures": len(measures),
            "time": time_str,
            "rolls_info": rolls_info,
            "balloons_info": balloons_info,
        }

    def course_line_range(self, content: str, course_key: str):
        """Returns (start_line, end_line) - the 1-indexed line numbers of
        `#START` and `#END` themselves - for the first course matching
        `course_key` (e.g. "Oni"), or None if no such course exists. Same
        COURSE:/#START/#END scanning idiom as build_preview_timeline()'s
        course_bounds, pulled out standalone since callers that just need to
        locate one course's body (to splice new note data into it) don't
        need everything else that method computes.

        作譜の1音ごとに呼ばれるので、直前の本文の答えを覚えておく。変わった
        のが「# も COURSE も含まない1行の中」だけなら(数字を書き換えた、
        など)、どのコースの #START/#END の行番号も変わらないのでそのまま
        返す。28万字の譜面で1回 20ms かかっていた(実測 2026-11-14)。"""
        memo = getattr(self, "_line_range_memo", None)
        table = None
        if memo is not None:
            m_content, m_table = memo
            if m_content is content:
                table = m_table
            elif len(m_content) == len(content) and m_content == content:
                table = m_table
            else:
                from neotja import note_edit
                if note_edit._line_local_change(
                        m_content, content, ("#", "COURSE")) is not None:
                    table = m_table
        if table is None:
            table = {}
        self._line_range_memo = (content, table)
        if course_key in table:
            return table[course_key]
        got = self._scan_course_line_range(content, course_key)
        table[course_key] = got
        return got

    def _scan_course_line_range(self, content: str, course_key: str):
        """course_line_range の中身(本文を頭から読む)。"""
        lines = content.split('\n')
        start = None
        cur_key = "Oni"
        for idx, raw in enumerate(lines, start=1):
            # 譜面の本文(数字の行)が大半なので、関係のある字を含む行だけを
            # 調べる。全行で split+strip していたころは、3万行の譜面で
            # 1操作あたり 40ms をここで使っていた(実測 2026-10-03)。
            if "#" not in raw and "COURSE" not in raw:
                continue
            s = raw.split("//")[0].strip()
            if s.startswith("COURSE:"):
                cur_key = self.course_key(s[7:])
            elif s.startswith("#START"):
                start = idx
            elif s.startswith("#END") and start is not None:
                if cur_key == course_key:
                    return (start, idx)
                start = None
        return None

    def line_in_course_body(self, content: str, line_no: int) -> bool:
        """True if `line_no` (1-indexed) falls strictly between some course's
        `#START` and `#END` lines (exclusive of those two directive lines
        themselves) - i.e. it's a chart body line, not a header/comment/
        directive line and not inside a course but outside any #START..#END
        span. Same COURSE:/#START/#END scanning idiom as course_line_range()/
        time_at_cursor() above, but course-key agnostic (any course counts)
        and doesn't need the timing math, since the only caller (機能1's
        note-input sound) just needs a yes/no "is this a place where typing a
        note character means anything" check.

        Used to gate the instant note-typing SFX (see main_window._on_note_typed):
        typing in headers, comments, or outside any course must stay silent."""
        lines = content.split('\n')
        start = None
        for idx, raw in enumerate(lines, start=1):
            s = raw.split("//")[0].strip()
            if s.startswith("#START"):
                start = idx
            elif s.startswith("#END") and start is not None:
                if start < line_no < idx:
                    return True
                start = None
        return False

    def measure_at_cursor(self, content: str, line_no: int):
        """カーソル行が属する小節の1始まり番号を返す。#START..#END の外なら
        None。ステータスバーの位置表示用なので、タイミング計算はせずカンマ数
        だけ数える(その行より前のカンマ数 + 1 = その行が入る小節)。"""
        lines = content.split('\n')
        bounds = []
        start = None
        for idx, raw in enumerate(lines, start=1):
            s = raw.split("//")[0].strip()
            if s.startswith("#START"):
                start = idx
            elif s.startswith("#END") and start is not None:
                bounds.append((start, idx))
                start = None
        target = next(((a, b) for a, b in bounds if a <= line_no <= b), None)
        if target is None:
            return None
        a, b = target
        measure = 1
        # 譜面分岐は「同じ小節の別案」なので、3系統ぶん数えてはいけない。
        # #BRANCHSTART で頭を控え、系統が変わるたびそこへ戻し、分岐が閉じたら
        # いちばん進んだところから続ける(プレビューは選んだ系統だけを数える
        # ので、こうしないと分岐のある譜面で小節番号が何十もずれる)。
        br_base = br_max = None
        for idx in range(a + 1, b):
            if idx >= line_no:
                break
            code = lines[idx - 1].split("//")[0]
            s = code.strip()
            if s.startswith("#"):
                head = s.split()[0].split(",")[0]
                if head == "#BRANCHSTART":
                    if br_base is not None:      # #BRANCHEND を書かない譜面向け
                        measure = max(br_max, measure)
                    br_base = br_max = measure
                elif head in ("#N", "#E", "#M") and br_base is not None:
                    br_max = max(br_max, measure)
                    measure = br_base
                elif head == "#BRANCHEND" and br_base is not None:
                    measure = max(br_max, measure)
                    br_base = br_max = None
                # 命令行のカンマは小節の区切りではない(`#BRANCHSTART r,-2,-1`)。
                continue
            measure += code.count(",")
        return measure

    def time_at_cursor(self, content: str, line_no: int):
        """Returns the chart-time (seconds, float) at the start of the measure
        that contains `line_no` (1-indexed), or None if the line isn't inside
        any course's #START..#END body. Reuses the same BPM/#MEASURE/#DELAY
        timeline math as _analyze(), but walks the original lines (instead of
        a pre-stripped course buffer) so it can pinpoint which line lands in
        which measure."""
        lines = content.split('\n')

        course_bounds = []
        start = None
        for idx, raw in enumerate(lines, start=1):
            s = raw.split("//")[0].strip()
            if s.startswith("#START"):
                start = idx
            elif s.startswith("#END") and start is not None:
                course_bounds.append((start, idx))
                start = None

        target = next(((a, b) for a, b in course_bounds if a <= line_no <= b), None)
        if target is None:
            return None
        a, b = target

        bpm = Decimal("120")
        for l in lines:
            if l.startswith("BPM:"):
                try:
                    bpm = Decimal(l[4:].strip())
                except Exception:
                    pass
                break

        total_time = Decimal("0")
        curr_bpm = bpm
        measure_val = Decimal("1")
        cur_events = []
        found = None

        def flush():
            nonlocal total_time, curr_bpm, measure_val
            n_len = sum(1 for t, _ in cur_events if t == "NOTE")
            for t, v in cur_events:
                if t == "#BPMCHANGE":
                    curr_bpm = v
                elif t == "#MEASURE":
                    measure_val = v
                elif t == "#DELAY":
                    total_time += v
                elif t == "NOTE":
                    total_time += ((Decimal("240") * measure_val / curr_bpm) / n_len
                                   if (n_len > 0 and curr_bpm > 0) else Decimal("0"))
            if n_len == 0 and curr_bpm > 0:
                # 数字が1つも無い小節(「,」だけの行)も1小節ぶんの時間を持つ。
                # 上のループは NOTE ごとに足す作りなので、ここで足さないと
                # その小節が丸ごと 0 秒になり、以降の時刻が小節ぶん手前へ
                # ずれる(_analyze / build_preview_timeline は既に同じ手当てを
                # している。ステータスバーの時刻と「カーソル位置から再生」だけが
                # 数小節ずれていたのはこれが原因)。
                total_time += Decimal("240") * measure_val / curr_bpm

        # 譜面分岐の扱いは measure_at_cursor と同じ考え方(同じ小節の別案なので
        # 3系統ぶん時間を足さない)。足していたため、分岐のある譜面では
        # #BRANCHEND 以降の時刻が分岐区間の2倍ぶん先へずれていた
        # (実測: 最終小節が 121.7秒の譜面で 186.9秒と出ていた)。
        br_base_t = br_max_t = None
        br_base_bpm, br_base_mv = curr_bpm, measure_val

        for idx in range(a, b + 1):
            if idx == a or idx == b:
                continue
            s = lines[idx - 1].split("//")[0].strip()
            if not s:
                continue

            if found is None and idx >= line_no:
                found = total_time

            if s.startswith("#"):
                head = s.split()[0].split(",")[0]
                if head == "#BRANCHSTART":
                    if br_base_t is not None:
                        total_time = max(br_max_t, total_time)
                    br_base_t = br_max_t = total_time
                    # 系統ごとの命令を持ち越さない。#N に書いた
                    # #BPMCHANGE が #E にも効いて、分岐のあとが別の
                    # 速さで進んでいた(利用者の報告 2026-10-31)。
                    # どの系統も #BRANCHSTART の時点の値から始める。
                    br_base_bpm, br_base_mv = curr_bpm, measure_val
                    cur_events = []
                    continue
                if head in ("#N", "#E", "#M") and br_base_t is not None:
                    br_max_t = max(br_max_t, total_time)
                    total_time = br_base_t
                    curr_bpm, measure_val = br_base_bpm, br_base_mv
                    cur_events = []
                    continue
                if head == "#BRANCHEND" and br_base_t is not None:
                    total_time = max(br_max_t, total_time)
                    br_base_t = br_max_t = None
                    cur_events = []
                    continue
                if s.startswith("#BPMCHANGE"):
                    try:
                        cur_events.append(("#BPMCHANGE", Decimal(s.split()[1])))
                    except Exception:
                        pass
                elif s.startswith("#MEASURE"):
                    m = re.search(MEASURE_PATTERN, s)
                    if m and Decimal(m.group(2)) != 0:   # 分母0は無視(_analyze と同じ)
                        cur_events.append(("#MEASURE", Decimal(m.group(1)) / Decimal(m.group(2))))
                elif s.startswith("#DELAY"):
                    try:
                        # その場で足す。小節の終わり(カンマ)まで保留していたため、
                        # #DELAY の直後の行にカーソルを置くと、待ち時間ぶん手前の
                        # 時刻が返っていた(小節線・メトロノームは反映済みなので
                        # そこだけ食い違っていた)。
                        total_time += Decimal(s.split()[1])
                    except Exception:
                        pass
                continue

            for c in s:
                if c in "0123456789":
                    cur_events.append(("NOTE", c))
                elif c == ",":
                    flush()
                    cur_events = []

        if found is None:
            found = total_time
        return float(found)

    def build_cursor_index(self, content: str) -> dict:
        """行番号 → (小節番号, 譜面時刻[秒], コース番号) の索引を1パスで作る。

        ステータスバーは measure_at_cursor()/time_at_cursor() をカーソル移動の
        たびに呼んでいたが、どちらも文書全体を走査するため数万行の譜面では
        合計70ms 以上かかり、方向キーを押すたびに画面が固まっていた。解析パス
        (600ms デバウンス)の中で一度だけこの索引を作り、以後は O(1) で引く。

        小節番号・時刻の求め方は measure_at_cursor()/time_at_cursor() と
        完全に同じ(各行を「処理する前」の値を記録する)。3 番目のコース番号は
        「カーソルがどのコース本文に居るか」で、プレビュー/メトロノームの
        再構築が必要かどうかの判定に使う(同じコース内の移動なら不要)。

        #START..#END の外の行は索引に入らない(= None 扱い)。"""
        lines = content.split('\n')

        bpm = Decimal("120")
        for l in lines:
            if l.startswith("BPM:"):
                try:
                    bpm = Decimal(l[4:].strip())
                except Exception:
                    pass
                break

        bounds = []
        start = None
        for idx, raw in enumerate(lines, start=1):
            # 音符行の大半は '#' を含まないので、split/strip を作る前に弾く。
            if "#" not in raw:
                continue
            s = raw.split("//")[0].strip()
            if s.startswith("#START"):
                start = idx
            elif s.startswith("#END") and start is not None:
                bounds.append((start, idx))
                start = None

        index = {}
        for course_ord, (a, b) in enumerate(bounds):
            total_time = Decimal("0")
            curr_bpm = bpm
            measure_val = Decimal("1")
            measure = 1
            cur_events = []
            index[a] = (1, 0.0, course_ord)
            # total_time が動くのは小節の切れ目(カンマ)だけなので、float 変換は
            # 変わったときだけ行う。prec=50 の Decimal -> float は 1 回が地味に
            # 重く、数万行ぶん毎行やると索引作りが 3 割増しになる。
            time_f = 0.0
            time_d = total_time
            # 譜面分岐(同じ小節の別案)を3系統ぶん数えない。詳しくは
            # measure_at_cursor / time_at_cursor の同じ箇所の説明。
            br_base_t = br_max_t = None
            br_base_m = br_max_m = None
            br_base_bpm, br_base_mv = curr_bpm, measure_val

            for idx in range(a + 1, b):
                raw = lines[idx - 1]
                code = raw.split("//")[0] if "//" in raw else raw
                # 記録はこの行を処理する前の値(= time/measure_at_cursor と同じ)。
                if total_time is not time_d:
                    time_d = total_time
                    time_f = float(total_time)
                index[idx] = (measure, time_f, course_ord)
                s = code.strip()
                # 命令行のカンマは小節の区切りではない(measure_at_cursor の
                # 同じ箇所の説明を参照)。
                if "," in code and not s.startswith("#"):
                    measure += code.count(",")
                if not s:
                    continue

                if s[0] == "#":
                    head = s.split()[0].split(",")[0]
                    if head == "#BRANCHSTART":
                        if br_base_t is not None:
                            total_time = max(br_max_t, total_time)
                            measure = max(br_max_m, measure)
                        br_base_t = br_max_t = total_time
                        br_base_m = br_max_m = measure
                    # 系統ごとの命令を持ち越さない。#N に書いた
                    # #BPMCHANGE が #E にも効いて、分岐のあとが別の
                    # 速さで進んでいた(利用者の報告 2026-10-31)。
                    # どの系統も #BRANCHSTART の時点の値から始める。
                        br_base_bpm, br_base_mv = curr_bpm, measure_val
                        cur_events = []
                        continue
                    if head in ("#N", "#E", "#M") and br_base_t is not None:
                        br_max_t = max(br_max_t, total_time)
                        br_max_m = max(br_max_m, measure)
                        total_time = br_base_t
                        measure = br_base_m
                        curr_bpm, measure_val = br_base_bpm, br_base_mv
                        cur_events = []
                        continue
                    if head == "#BRANCHEND" and br_base_t is not None:
                        total_time = max(br_max_t, total_time)
                        measure = max(br_max_m, measure)
                        br_base_t = br_max_t = br_base_m = br_max_m = None
                        cur_events = []
                        continue
                    if s.startswith("#BPMCHANGE"):
                        try:
                            cur_events.append(("#BPMCHANGE", Decimal(s.split()[1])))
                        except Exception:
                            pass
                    elif s.startswith("#MEASURE"):
                        m = re.search(MEASURE_PATTERN, s)
                        if m and Decimal(m.group(2)) != 0:   # 分母0は無視(_analyze と同じ)
                            cur_events.append(("#MEASURE", Decimal(m.group(1)) / Decimal(m.group(2))))
                    elif s.startswith("#DELAY"):
                        try:
                            # time_at_cursor と同じくその場で足す(同じ箇所の説明)。
                            total_time += Decimal(s.split()[1])
                        except Exception:
                            pass
                    continue

                for c in s:
                    if c in "0123456789":
                        cur_events.append(("NOTE", c))
                    elif c == ",":
                        n_len = 0
                        for t, _v in cur_events:
                            if t == "NOTE":
                                n_len += 1
                        for t, v in cur_events:
                            if t == "#BPMCHANGE":
                                curr_bpm = v
                            elif t == "#MEASURE":
                                measure_val = v
                            elif t == "#DELAY":
                                total_time += v
                            elif t == "NOTE":
                                total_time += ((Decimal("240") * measure_val / curr_bpm) / n_len
                                               if (n_len > 0 and curr_bpm > 0) else Decimal("0"))
                        if n_len == 0 and curr_bpm > 0:
                            # 数字の無い小節(「,」だけ)も1小節ぶんの時間を持つ。
                            # time_at_cursor の同じ箇所の説明を参照。
                            total_time += Decimal("240") * measure_val / curr_bpm
                        cur_events = []

            index[b] = (measure, float(total_time), course_ord)


        return index

    def build_metronome_clicks(self, content: str, cursor_line: int = None, min_duration_seconds: float = 0.0) -> list:
        """Returns a list of (chart_time_seconds, is_measure_start) at
        1/4-note resolution, honoring #MEASURE (defaults to 4/4 where
        unspecified), #BPMCHANGE and #DELAY. A measure's leftover fractional
        beat (e.g. the trailing .5 beat in a 7/8 measure) is not clicked.

        TJA files commonly have several COURSE blocks (Easy/Normal/.../Oni)
        that can each declare their own #MEASURE/#BPMCHANGE, so this uses
        whichever course the cursor is currently in (falling back to the
        first course) rather than always the first one - otherwise editing
        e.g. Oni's #MEASURE would have no effect if Easy comes first.

        Once the actual chart data (or the whole file, if there's none yet)
        runs out, quarter-note clicks keep going at the last known tempo
        until `min_duration_seconds` (typically the loaded song's duration),
        so the metronome/beat-grid still work over an un-charted intro,
        outro, or a brand new file with no measures written yet."""
        lines = content.split('\n')

        course_bounds = []
        start = None
        for idx, raw in enumerate(lines, start=1):
            s = raw.split("//")[0].strip()
            if s.startswith("#START"):
                start = idx
            elif s.startswith("#END") and start is not None:
                course_bounds.append((start, idx))
                start = None

        bpm = Decimal("120")
        for l in lines:
            if l.startswith("BPM:"):
                try:
                    bpm = Decimal(l[4:].strip())
                except Exception:
                    pass
                break

        total_time = Decimal("0")
        curr_bpm = bpm
        measure_val = Decimal("1")
        clicks = []

        # 小節内で #BPMCHANGE があると 1 小節の実時間は「音符スロットごとの
        # BPM で積算」しないと正しくない(build_preview_timeline と同じ)。以前は
        # 小節末の 1 つの BPM で 240*measure_val/bpm と一括計算していたため、
        # 小節途中で BPM が変わる曲(SUPERNOVA 等)で小節の頭が音符とずれ、
        # メトロノーム音・波形グリッドが実際の小節線からずれていた。
        #
        # ここでは 1 小節を (音符数, その区間の BPM) のセグメントに分けて集計し、
        # 小節の実時間 dur = Σ (count/N) * 240*measure_val/bpm を求める。拍(4分)
        # は求めた dur を等分して打つ(小節の頭は必ず正確。BPM 変化が小節途中に
        # ある「ギミック」小節の中間拍だけ等間隔近似になるが、頭は音符と一致)。
        seg = []          # [(note_count, bpm)] 現在処理中の小節
        cur_count = 0     # 現在のセグメントの音符スロット数
        cur_seg_bpm = curr_bpm

        def finalize_measure():
            nonlocal total_time, seg, cur_count, cur_seg_bpm
            if cur_count > 0:
                seg.append((cur_count, cur_seg_bpm))
            mv = measure_val
            n_total = sum(c for c, _ in seg)
            if mv <= 0:
                seg = []; cur_count = 0; cur_seg_bpm = curr_bpm
                return
            if n_total == 0:
                dur = (Decimal(240) * mv / curr_bpm) if curr_bpm > 0 else Decimal(0)
            else:
                dur = Decimal(0)
                for c, bp in seg:
                    if bp > 0:
                        dur += Decimal(c) * Decimal(240) * mv / bp / Decimal(n_total)
            n_quarters = int(Decimal(4) * mv)  # floor
            if n_quarters > 0:
                beat = (dur / (Decimal(4) * mv)) if dur > 0 else Decimal(0)
                for k in range(n_quarters):
                    clicks.append((total_time + k * beat, k == 0))
            total_time += dur
            seg = []; cur_count = 0; cur_seg_bpm = curr_bpm

        if course_bounds:
            target = None
            if cursor_line is not None:
                target = next((cb for cb in course_bounds if cb[0] <= cursor_line <= cb[1]), None)
            a, b = target if target is not None else course_bounds[0]

            # 譜面分岐は「同じ小節の別案」。3系統ぶん時間を積むと、分岐の
            # あとのクリックが実際の小節線から大きくずれる(実測: 最終小節線が
            # 121.7秒の譜面で 186.0秒)。分岐の頭を控え、系統が変わるたびそこへ
            # 戻し、閉じたらいちばん進んだところから続ける。
            # 打つクリックは最初の系統ぶんだけ残す(どの系統でも小節の割り方は
            # 同じなので、これで小節の頭は正しい位置に来る)。
            br_base_t = br_max_t = None
            br_base_clicks = None
            br_base_bpm, br_base_mv = curr_bpm, measure_val

            for idx in range(a + 1, b):
                s = lines[idx - 1].split("//")[0].strip()
                if not s:
                    continue
                if s.startswith("#"):
                    head = s.split()[0].split(",")[0]
                    if head == "#BRANCHSTART":
                        if br_base_t is not None:
                            total_time = max(br_max_t, total_time)
                        br_base_t = br_max_t = total_time
                        br_base_clicks = len(clicks)
                        # 系統ごとの命令を持ち越さない(利用者の報告
                        # 2026-10-31)。どの系統も #BRANCHSTART の時点の
                        # 値から始める。
                        br_base_bpm, br_base_mv = curr_bpm, measure_val
                        seg = []; cur_count = 0; cur_seg_bpm = curr_bpm
                        continue
                    if head in ("#N", "#E", "#M") and br_base_t is not None:
                        br_max_t = max(br_max_t, total_time)
                        total_time = br_base_t
                        curr_bpm, measure_val = br_base_bpm, br_base_mv
                        # 2系統目以降のクリックは捨てる(同じ位置に重なるだけ)。
                        del clicks[br_base_clicks:]
                        seg = []; cur_count = 0; cur_seg_bpm = curr_bpm
                        continue
                    if head == "#BRANCHEND" and br_base_t is not None:
                        total_time = max(br_max_t, total_time)
                        br_base_t = br_max_t = br_base_clicks = None
                        seg = []; cur_count = 0; cur_seg_bpm = curr_bpm
                        continue
                    if s.startswith("#BPMCHANGE"):
                        try:
                            new_bpm = Decimal(s.split()[1])
                            # 小節途中の変化: 直前までを旧BPMのセグメントとして確定。
                            if cur_count > 0:
                                seg.append((cur_count, cur_seg_bpm))
                                cur_count = 0
                            curr_bpm = new_bpm
                            cur_seg_bpm = new_bpm
                        except Exception:
                            pass
                    elif s.startswith("#MEASURE"):
                        m = re.search(MEASURE_PATTERN, s)
                        if m and Decimal(m.group(2)) != 0:   # 分母0は無視(_analyze と同じ)
                            measure_val = Decimal(m.group(1)) / Decimal(m.group(2))
                    elif s.startswith("#DELAY"):
                        try:
                            total_time += Decimal(s.split()[1])
                        except Exception:
                            pass
                    continue
                for c in s:
                    if c in "0123456789":
                        cur_count += 1
                    elif c == ",":
                        finalize_measure()

        min_dur = Decimal(str(min_duration_seconds))
        if curr_bpm > 0:
            quarter_sec = Decimal(60) / curr_bpm
            beat_i = 0
            while total_time < min_dur:
                clicks.append((total_time, beat_i % 4 == 0))
                total_time += quarter_sec
                beat_i += 1

        return [(float(t), is_measure) for t, is_measure in clicks]

    def build_preview_timeline(self, content: str, cursor_line: int = None, course_key: str = None,
                                branch_level: str = BRANCH_AUTO) -> dict:
        """Returns everything the real-time scrolling chart preview needs.
        Course selection: `course_key` (e.g. "Oni") wins if given and present;
        otherwise whichever course contains cursor_line; otherwise the first
        course in the file. Uses the same #BPMCHANGE/#MEASURE/#DELAY timing
        math as build_metronome_clicks:
          - "notes": [(chart_time_seconds, char, bpm, scroll, se_text)] for
            don/ka/big-don/big-ka ('1'-'4'). `se_text` is the automatic 打音
            表記 syllable ("ド"/"ドン"/"コ"/"カ"/"カッ", or None) computed by
            neotja.se_text.compute_note_se_labels, a port of PeepoDrumKit's
            RecalculateSENotes - see that module's docstring for the full
            spec. It is computed once here (not per frame in the preview
            widget) because classifying a note needs its neighbours' visual
            spacing, which never changes between repaints.
          - "rolls": [(start_seconds, end_seconds, char, bpm, scroll, hits)] for roll/
            big-roll ('5'/'6') spans closed by a '8' tail (an unclosed roll runs to the
            end of the course)
          - "gogo_regions": [(start_seconds, end_seconds)] from #GOGOSTART/#GOGOEND
          - "lyrics": [(chart_time_seconds, text)] from #LYRIC. An empty
            text clears the current line (that is how real charts use it).
          - "branch_regions": [(start_seconds, end_seconds)] 分岐している区間
            (#BRANCHSTART 〜 #BRANCHEND)。本家はこの間だけレーンの地が系統の
            色になり、右端に「普通譜面/玄人譜面/達人譜面」の字が出る。
          - "bar_times": [(chart_time_seconds, bpm, scroll, visible), ...] one entry per
            measure boundary. `visible` (bool) reflects #BARLINEOFF/#BARLINEON state at
            that boundary (see below) - always True if the chart never uses them. This
            is a rendering hint only: every entry, hidden or not, is still a real measure
            boundary for navigation purposes (see ChartPreviewWidget._nav_points).
          - "balloons": [(start_seconds, end_seconds, bpm, scroll, hits)] for '7' spans closed by '8'
          - "kusudamas": [(start_seconds, end_seconds, bpm, scroll, hits)] for '9' spans
            closed by '8', same shape as "balloons" - kusudama draws like a balloon/roll
            (a capsule bar) but in its own color, and consumes BALLOON: entries from the
            same shared counter/order as '7' (whichever of '7'/'9' appears first in the
            chart claims the first BALLOON: value, and so on)
          - "bpm_changes"/"measure_changes"/"scroll_changes": [(chart_time_seconds, ...)],
            sorted, one entry at time 0 plus one per #BPMCHANGE/#MEASURE/#SCROLL - for
            looking up "what was BPM/MEASURE/SCROLL at time T" (bisect) to drive a
            real-time readout. measure_changes entries are (time, num, den). Each
            note/roll/bar/balloon's own bpm+scroll (rather than these bisect-lookup
            tables) is what actually drives its on-screen position/speed.
          - "course_key"/"course_label"/"course_color"/"level": the course actually used
          - "available_courses": [{"key","label","color"}, ...] every course in the file,
            in file order, for building a course picker
          - "has_branches"/"branch_level": whether this course has any #BRANCHSTART
            section at all, and which of "N"/"E"/"M" (Normal/Expert/Master) was used
        Chart branching (#BRANCHSTART/#N/#E/#M/#BRANCHEND): this is a static,
        non-interactive preview (every note is assumed hit), so simulating the
        real game's accuracy-based branch switching would always just resolve
        to the best branch - not useful. Instead `branch_level` statically
        picks one of "N"/"E"/"M" for the whole course; only that branch's
        note/comma events are kept, the other two are skipped entirely (their
        commas don't count as measure boundaries either), so measure count/
        duration reflect a single branch's worth of chart, not all three
        concatenated. #BRANCHSTART's condition/thresholds are intentionally
        never parsed since nothing here switches branches dynamically. If a
        given #BRANCHSTART section doesn't define `branch_level` at all, that
        section simply contributes zero notes (no fallback to another level).
        Commands: #BPMCHANGE と #MEASURE だけは系統を問わず適用する(この2つが
        系統ごとに違うと譜面そのものが成立しないので、取りこぼしへの保険)。
        #DELAY / #SCROLL / #GOGOSTART / #GOGOEND / #BARLINEOFF / #BARLINEON は
        いま選んでいる系統のものだけを効かせる。以前は全部を系統を問わず拾って
        いたため、分岐の中に #DELAY があると待ち時間が系統の数だけ足され
        (3系統なら3倍)、#SCROLL は最後の系統の値が勝ち、ゴーゴーは開始/終了が
        3回ずつ入る、という食い違いが起きていた。
        Each note/roll/bar carries the BPM active when it occurred so the
        preview widget can space notes by beat (PeepoDrumKit-style: pixel
        speed scales with tempo) instead of a single fixed real-time scroll
        speed, which would otherwise cram fast sections and over-space slow
        ones.
        #BARLINEOFF/#BARLINEON: #BARLINEOFF hides subsequently-recorded bar
        lines (the "visible" flag on each "bar_times" entry), #BARLINEON
        restores them; the state persists across measures until changed
        again, and defaults to visible (a chart that never uses either
        command behaves exactly as before). Like #BPMCHANGE/#SCROLL/
        #MEASURE, a #BARLINEOFF/#BARLINEON placed before a measure's first
        note takes effect for that same measure's bar line (see the
        `bar_recorded` comment below); this is a visual instruction only and
        never removes a measure boundary from the underlying timeline."""
        lines = content.split('\n')

        course_bounds = []  # (start, end, key, level, scoreinit, scoremode)
        start = None
        cur_key = "Oni"
        cur_level = None
        # 配点。SCOREINIT の2つめが真打の基礎点(1打あたりの点)で、譜面ごとに
        # 違う。SCOREMODE は曲に1つ(コースの前)に書かれることが多いので、
        # コースが変わってもリセットしない。
        cur_init = ()
        cur_mode = None
        for idx, raw in enumerate(lines, start=1):
            s = raw.split("//")[0].strip()
            if s.startswith("COURSE:"):
                cur_key = self.course_key(s[7:])
                cur_level = None
                cur_init = ()
            elif s.startswith("LEVEL:"):
                try:
                    cur_level = int(s[6:].strip())
                except Exception:
                    pass
            elif s.startswith("SCOREINIT:"):
                cur_init = tuple(int(x.strip()) for x in s[10:].split(",")
                                 if x.strip().lstrip("-").isdigit())
            elif s.startswith("SCOREMODE:"):
                try:
                    cur_mode = int(s[10:].strip())
                except Exception:
                    pass
            elif s.startswith("#START"):
                start = idx
            elif s.startswith("#END") and start is not None:
                course_bounds.append((start, idx, cur_key, cur_level,
                                      cur_init, cur_mode))
                start = None

        empty = {
            "notes": [], "rolls": [], "balloons": [], "kusudamas": [], "gogo_regions": [], "region_marks": [],
            "lyrics": [],
            "branch_regions": [], "branch_path": [], "bar_times": [],
            "roll_hit_speed": float(self.config_data.get("roll_speed", 45)),
            "balloon_hit_speed": balloon_hit_speed(self.config_data.get("roll_speed", 45)),
            "title": _header_value(content, "TITLE"),
            "subtitle": _subtitle(content),
            "bpm_changes": [], "measure_changes": [], "scroll_changes": [],
            "score_init": (), "score_mode": None,
            "course_key": None, "course_label": "", "course_color": COLORS["fg_bright"],
            "level": None, "available_courses": [], "has_branches": False, "branch_level": branch_level,
        }
        if not course_bounds:
            return empty

        seen = set()
        available_courses = []
        for cb in course_bounds:
            k = cb[2]
            if k not in seen:
                seen.add(k)
                available_courses.append({"key": k, "label": self.DIFF_LABEL.get(k, k), "color": self.DIFF_COLOR.get(k, COLORS["fg"])})
        # Same top-to-bottom rank order as the sidebar, so clicking through
        # the preview's course picker cycles Ura -> Oni -> Hard -> Normal ->
        # Easy -> (wrap) rather than file order.
        available_courses.sort(key=lambda c: -self.DIFF_RANK.get(c["key"], -1))

        target = None
        if course_key is not None:
            target = next((cb for cb in course_bounds if cb[2] == course_key), None)
        if target is None and cursor_line is not None:
            target = next((cb for cb in course_bounds if cb[0] <= cursor_line <= cb[1]), None)
        a, b, sel_key, sel_level, sel_init, sel_mode = (
            target if target is not None else course_bounds[0])

        bpm = Decimal("120")
        # ヘッダの BPM:(書いてなければ None)。録画の最後の余白(1小節)に使う。
        header_bpm = None
        for l in lines:
            if l.startswith("BPM:"):
                try:
                    bpm = Decimal(l[4:].strip())
                    header_bpm = float(bpm)
                except Exception:
                    pass
                break

        # **選んだコースの** BALLOON: を使う(鬼表と鬼裏で別々に持てる)。
        balloon_defs = self.balloon_defs_for(lines, a - 1)

        # Pre-split into measures via COMMA (like _analyze()) instead of a
        # single streaming pass, so a command that lands mid-measure - most
        # visibly #GOGOSTART/#GOGOEND, but also #BPMCHANGE/#MEASURE/#DELAY -
        # gets the correct timestamp. A note's duration depends on how many
        # notes are in its *whole* measure, which isn't known until the
        # measure's closing comma is reached; a streaming pass that advances
        # time command-by-command as it's encountered ends up using a stale
        # total_time for anything after notes that haven't been "paid for"
        # yet, which is what made GOGO regions land in the wrong place when
        # #GOGOSTART/#GOGOEND fell between two note-bearing lines.
        events = []
        has_branches = False
        # 収集の段階では系統で捨てない。**どの系統の行か**を BLOCK の印で
        # 流しておき、どれを流すかは下の時間割り当ての段階で決める
        # (#BRANCHSTART の条件は「直前の小節の連打数」で決まることがあり、
        # それは時間が決まってからでないと分からないため)。選ばれなかった
        # 系統の小節は、そこで時間も音符も数えない(カンマも小節にしない)ので、
        # 3系統ぶんつながった譜面にはならない。
        branch_active = True        # 互換のため残す(いまは常に True)
        for idx in range(a + 1, b):
            s = lines[idx - 1].split("//")[0].strip()
            if not s:
                continue
            if s.startswith("#"):
                if s.startswith("#BPMCHANGE"):
                    try:
                        events.append(("BPMCHANGE", Decimal(s.split()[1])))
                    except Exception:
                        pass
                elif s.startswith("#MEASURE"):
                    m = re.search(MEASURE_PATTERN, s)
                    if m and Decimal(m.group(2)) != 0:   # 分母0は無視(_analyze と同じ)
                        events.append(("MEASURE", (Decimal(m.group(1)), Decimal(m.group(2)))))
                elif s.startswith("#DELAY"):
                    try:
                        # #DELAY は「足す」命令なので、選んでいない系統のぶんまで
                        # 拾うと分岐の数だけ待ち時間が増える(3系統なら3倍)。
                        # 同じ理由で、見た目だけの #SCROLL / ゴーゴー / 小節線の
                        # 表示切替も、いま流している系統のものだけを効かせる。
                        # #BPMCHANGE と #MEASURE は系統をまたいで同じでないと
                        # そもそも譜面が成立しないので、従来どおり系統を問わず
                        # 適用する(取りこぼしへの保険)。
                        events.append(("DELAY", Decimal(s.split()[1])))
                    except Exception:
                        pass
                elif s.startswith("#SCROLL"):
                    try:
                        events.append(("SCROLL", Decimal(s.split()[1])))
                    except Exception:
                        pass
                elif s.startswith("#LYRIC"):
                    # **命令名のあと、行末までが丸ごと歌詞。**
                    # 途中の空白もそのまま残す。文字列が無ければ消去
                    # (実譜面での使われ方どおり)。
                    events.append(("LYRIC", s[len("#LYRIC"):].strip()))
                elif s.startswith("#GOGOSTART"):
                    events.append(("GOGOSTART", None))
                elif s.startswith("#GOGOEND"):
                    events.append(("GOGOEND", None))
                elif s.startswith("#BARLINEOFF"):
                    events.append(("BARLINEOFF", None))
                elif s.startswith("#BARLINEON"):
                    events.append(("BARLINEON", None))
                elif s.startswith("#BRANCHSTART"):
                    has_branches = True
                    # 条件(種類, 玄人のしきい値, 達人のしきい値)ごと持っておく。
                    events.append(("BRANCHSTART", _branch_cond(s)))
                    events.append(("BLOCK", "?"))   # #N/#E/#M が来るまでは宙ぶらりん
                elif s.startswith("#BRANCHEND"):
                    events.append(("BRANCHEND", None))
                    events.append(("BLOCK", None))  # 共通へ戻る
                elif s in ("#N", "#E", "#M"):
                    events.append(("BLOCK", s[1:]))
                continue
            # 行番号を混ぜておく。小節の開始が「エディタの何行目か」を後で
            # 引けるようにするため(譜面プレビューのチェックポイントを
            # エディタの行と共通にするのに要る)。NOTE/COMMA と同じ列に
            # 流すだけなので、これを読まない側は素通りする。
            events.append(("LINE", idx))
            for c in s:
                if c in "0123456789":
                    events.append(("NOTE", c))
                elif c == ",":
                    events.append(("COMMA", None))

        # 小節に切り分ける。1小節は (どの系統の小節か, イベント列)。
        # 系統は None(共通) / "N" / "E" / "M" / "?"(#BRANCHSTART の直後、
        # まだ #N/#E/#M が来ていない所)。
        measures = []
        cur_m = []
        cur_blk = None
        blk_of_m = None
        def _only_marks(evs):
            """まだ中身(音符・行)が無いか。印(BRANCHSTART/BRANCHEND)は数えない。

            #BRANCHSTART / #BRANCHEND は #N や共通の行より**前**に来るので、
            これを中身と数えると、その後に来る #N/#E/#M の印でその小節の系統を
            付け直せなくなる(分岐の小節が共通として流れてしまう)。"""
            return all(e[0] in ("BRANCHSTART", "BRANCHEND") for e in evs)

        for ev in events:
            if ev[0] == "BLOCK":
                if not _only_marks(cur_m):
                    # 前の系統の最後のカンマより後ろに書かれた命令
                    # (#GOGOEND など)。そのままだと、この続きに来る
                    # **次の系統の1小節目**まで前の系統の小節として
                    # 数えてしまい、選んだ系統の1小節目が飛んで以降が
                    # 丸ごとずれる(利用者の報告 2026-10-31
                    # 「分岐すると最初の一小節だけ違う譜面が流れて
                    # 全部ズレる」)。命令は前の系統の最後の小節へ
                    # ぶら下げて、新しい系統は空から始める。
                    marks = [e for e in cur_m
                             if e[0] in ("BRANCHSTART", "BRANCHEND")]
                    rest = [e for e in cur_m
                            if e[0] not in ("BRANCHSTART", "BRANCHEND")]
                    if measures and rest:
                        measures[-1][1].extend(rest)
                    cur_m = marks
                cur_blk = ev[1]
                blk_of_m = cur_blk
                continue
            if _only_marks(cur_m):
                blk_of_m = cur_blk
            if ev[0] == "COMMA":
                measures.append((blk_of_m, cur_m))
                cur_m = []
                blk_of_m = cur_blk
            else:
                cur_m.append(ev)
        # 最後のカンマより後ろに残ったものも1小節として扱う。ただし分岐の印
        # (BRANCHSTART/BRANCHEND)**だけ**の残りでは小節を作らない — 譜面の
        # 末尾に #BRANCHEND を書く譜面で小節が1つ増え、bar_times が実際より
        # 1本多くなってしまうため(印は区間の時刻を拾うためだけのもの)。
        if any(ev[0] not in ("BRANCHSTART", "BRANCHEND") for ev in cur_m):
            measures.append((blk_of_m, cur_m))
        elif cur_m and measures:
            measures[-1][1].extend(cur_m)

        # 区間ごとに、書いてある系統(#N/#E/#M のどれがあるか)を控えておく。
        # 選ばれた系統がその区間に書かれていないときの落とし先に使う。
        sec_blocks = []
        cur_set = None
        for blk, evs in measures:
            if any(e[0] == "BRANCHSTART" for e in evs):
                cur_set = set()
                sec_blocks.append(cur_set)
            if cur_set is not None and blk in ("N", "E", "M"):
                cur_set.add(blk)
            if any(e[0] == "BRANCHEND" for e in evs):
                cur_set = None

        total_time = Decimal("0")
        curr_bpm = bpm
        measure_val = Decimal("1")
        curr_num, curr_den = Decimal(4), Decimal(4)
        curr_scroll = Decimal(1)
        curr_bar_visible = True
        notes = []
        rolls = []
        balloons = []
        kusudamas = []
        bar_times = []
        # bar_times と同じ長さの「その小節が始まるエディタの行番号(1始まり)」。
        # 本文の先頭行を初期値にしておく(最初の小節の前に LINE が来ない
        # 書き方でも None にならないように)。
        bar_lines = []
        curr_line = a + 1
        gogo_regions = []
        # #GOGOSTART/#GOGOEND/#BARLINEOFF/#BARLINEON を **書いてある順に
        # 1本残らず** [(譜面時刻, 名前)] で持つ。gogo_regions と bar_times の
        # 「見えているか」の旗は“結果としてこうなった範囲”なので、重なった
        # 命令や小節の途中の命令はそこから戻せない。作譜ペインの札はこちらを
        # 見る(利用者の報告 2026-11-05「#BARLINEON だけ移動できない」
        # 「重複する命令の後ろのほうが消える」)。
        region_marks = []
        #: [(譜面時刻, 歌詞)] 。空文字は消去の合図。
        lyrics = []
        bpm_changes = [(Decimal(0), bpm)]
        measure_changes = [(Decimal(0), curr_num, curr_den)]
        scroll_changes = [(Decimal(0), curr_scroll)]
        gogo_start = None
        # 分岐している区間 [(始まり, 終わり, その区間で流した系統)]。
        branch_regions = []
        branch_start = None
        branch_start_level = None
        active_roll = None
        active_balloon = None
        active_kusudama = None
        # 終端 8 が無いまま同じ種類の次の頭に上書きされた長い音符 (時刻, 文字)。
        orphan_heads = []
        balloon_idx = 0

        # いま流している系統(共通の所は None)。auto のときは #BRANCHSTART の
        # 条件で決まり、"N"/"E"/"M" を指定されたときはそれで固定する。
        chosen = None
        sec_idx = -1
        branch_path = []
        # r 条件(連打数)の判定に使う、**そこまでの連打の打数の合計**
        # (利用者の指定 2026-09-27: 「r はそれまでの連打合計、すべて」)。
        # 自動演奏なので連打は全部拾える前提で数える。風船・くす玉も、割る
        # までの打数をそのまま足す。流していない系統のぶんは数えない。
        roll_hits_total = 0
        for blk, m_events in measures:
            # 分岐の印は、どの系統の小節に書いてあっても効かせる。ただし
            # **書いてある位置のまま**にする — 小節の音符より前に書いてあれば
            # その小節の前、後ろに書いてあれば後ろ。末尾の #BRANCHEND は
            # 直前の小節へぶら下げてあるので、これを先に効かせてしまうと
            # その小節ごと「選ばれていない系統」として捨ててしまう。
            head_marks, tail_marks = [], []
            seen_content = False
            for ev in m_events:
                if ev[0] in ("BRANCHSTART", "BRANCHEND"):
                    (tail_marks if seen_content else head_marks).append(ev)
                elif ev[0] in ("NOTE", "LINE"):
                    seen_content = True
            for t, v in head_marks:
                if t == "BRANCHSTART":
                    sec_idx += 1
                    avail = sec_blocks[sec_idx] if sec_idx < len(sec_blocks) else None
                    chosen = self._pick_branch(v, roll_hits_total, branch_level, avail)
                    branch_path.append(chosen)
                    # #BRANCHEND を書かずに次の #BRANCHSTART が来る書き方が
                    # ある。そのときは前の区間をここで閉じて、新しい系統で
                    # 開き直す(でないと区間が1本につながって、系統が変わった
                    # ことがレーンに出ない)。
                    if branch_start is not None and chosen != branch_start_level:
                        branch_regions.append((branch_start, total_time,
                                               branch_start_level))
                        branch_start = None
                    if branch_start is None:
                        branch_start = total_time
                        branch_start_level = chosen
                else:
                    if branch_start is not None:
                        branch_regions.append((branch_start, total_time,
                                               branch_start_level))
                        branch_start = None
                    chosen = None
            if blk in ("N", "E", "M", "?") and blk != chosen:
                # BALLOON: は譜面の頭から本文の順に割り当てる(利用者の指定
                # 2026-12-22)。流さない系統の風船・くす玉も番号だけは進める。
                balloon_idx += sum(1 for t, v in m_events
                                   if t == "NOTE" and v in ("7", "9"))
                # 選ばれていない系統の小節。時間も音符も数えない。
                # **命令も効かせない。** 系統ごとに #BPMCHANGE を書いてある
                # 譜面で、流していない系統の BPM が残ったまま次の系統へ入り、
                # そこから最後の BPM で進んでいた(利用者の報告 2026-10-31
                # 「2小節目から BPM 300 で進行してしまう」。この譜面は
                # #N の中にゴーゴーの #BPMCHANGE 300 があり、流すのは #E
                # なのに 300 が残っていた)。本家も流していない系統の命令は
                # 効かない。
                #
                # ただし #BRANCHSTART と #N/#E/#M のあいだ("?")は、どの系統
                # にも属さない共通の所なので今までどおり効かせる。
                if blk == "?":
                    for t, v in m_events:
                        if t == "BPMCHANGE":
                            curr_bpm = v
                            bpm_changes.append((total_time, curr_bpm))
                        elif t == "MEASURE" and v[1] != 0:
                            curr_num, curr_den = v
                            measure_val = curr_num / curr_den
                            measure_changes.append((total_time, curr_num, curr_den))
                for t, v in tail_marks:
                    if t == "BRANCHEND":
                        if branch_start is not None:
                            branch_regions.append((branch_start, total_time,
                                                   branch_start_level))
                            branch_start = None
                        chosen = None
                continue
            # Recorded once we reach this measure's first NOTE (or at the
            # end, if it has none) rather than unconditionally up front - a
            # #SCROLL/#BPMCHANGE/#MEASURE command placed before this
            # measure's notes (the usual TJA style) takes effect *for this
            # measure*, so the bar line marking its start should reflect
            # that new value too, not the previous measure's, which is what
            # made the bar line look like it was lagging a beat behind.
            bar_recorded = False
            n_len = sum(1 for t, _ in m_events if t == "NOTE")
            for t, v in m_events:
                if t == "LINE":
                    curr_line = v
                    continue
                if not bar_recorded and t == "NOTE":
                    bar_times.append((total_time, curr_bpm, curr_scroll, curr_bar_visible))
                    bar_lines.append(curr_line)
                    bar_recorded = True
                if t == "BPMCHANGE":
                    curr_bpm = v
                    bpm_changes.append((total_time, curr_bpm))
                elif t == "MEASURE":
                    if v[1] == 0:      # 分母0は取り込み側で弾いているが二重に防ぐ
                        continue
                    curr_num, curr_den = v
                    measure_val = curr_num / curr_den
                    measure_changes.append((total_time, curr_num, curr_den))
                elif t == "DELAY":
                    total_time += v
                elif t == "SCROLL":
                    curr_scroll = v
                    scroll_changes.append((total_time, curr_scroll))
                elif t == "LYRIC":
                    # 次の #LYRIC が来るまで出し続ける。空なら消去。
                    lyrics.append((total_time, v))
                elif t == "GOGOSTART":
                    region_marks.append((total_time, "GOGOSTART"))
                    if gogo_start is None:
                        gogo_start = total_time
                elif t == "GOGOEND":
                    region_marks.append((total_time, "GOGOEND"))
                    if gogo_start is not None:
                        gogo_regions.append((gogo_start, total_time))
                        gogo_start = None
                elif t in ("BRANCHSTART", "BRANCHEND"):
                    continue        # 上の「先に効かせる」で処理済み
                elif t == "BARLINEOFF":
                    region_marks.append((total_time, "BARLINEOFF"))
                    curr_bar_visible = False
                elif t == "BARLINEON":
                    region_marks.append((total_time, "BARLINEON"))
                    curr_bar_visible = True
                elif t == "NOTE":
                    time_per_note = Decimal(240) * measure_val / curr_bpm / n_len if (n_len > 0 and curr_bpm > 0) else Decimal("0")
                    if v in "1234":
                        notes.append((total_time, v, curr_bpm, curr_scroll))
                    elif v in "56":
                        if active_roll is not None:
                            # 終端 8 の無い連打が次の連打に上書きされる。区間としては
                            # 今までどおり返さないが、作譜ペインが頭を描けるよう印は残す。
                            orphan_heads.append((float(active_roll[0]), active_roll[1]))
                        active_roll = (total_time, v, curr_bpm, curr_scroll)
                    elif v == "7":
                        hits = balloon_defs[balloon_idx] if balloon_idx < len(balloon_defs) else 0
                        if active_balloon is not None:
                            orphan_heads.append((float(active_balloon[0]), "7"))
                        active_balloon = (total_time, hits, curr_bpm, curr_scroll)
                        balloon_idx += 1
                    elif v == "9":
                        hits = balloon_defs[balloon_idx] if balloon_idx < len(balloon_defs) else 0
                        if active_kusudama is not None:
                            orphan_heads.append((float(active_kusudama[0]), "9"))
                        active_kusudama = (total_time, hits, curr_bpm, curr_scroll)
                        balloon_idx += 1
                    elif v == "8":
                        if active_roll is not None:
                            dur = float(total_time - active_roll[0])
                            hits = self._roll_hits(dur)
                            rolls.append((active_roll[0], total_time, active_roll[1], active_roll[2], active_roll[3], hits))
                            active_roll = None
                            # r 条件の合計へ足す。自動演奏なので
                            # 「叩ける数 = 連打秒速 × 長さ」をそのまま数える。
                            roll_hits_total += hits
                        elif active_balloon is not None:
                            balloons.append((active_balloon[0], total_time, active_balloon[2], active_balloon[3], active_balloon[1]))
                            roll_hits_total += int(active_balloon[1] or 0)
                            active_balloon = None
                        elif active_kusudama is not None:
                            kusudamas.append((active_kusudama[0], total_time, active_kusudama[2], active_kusudama[3], active_kusudama[1]))
                            roll_hits_total += int(active_kusudama[1] or 0)
                            active_kusudama = None
                    total_time += time_per_note
            for t, v in tail_marks:
                if t == "BRANCHEND":
                    if branch_start is not None:
                        branch_regions.append((branch_start, total_time,
                                               branch_start_level))
                        branch_start = None
                    chosen = None
                elif t == "BRANCHSTART":
                    sec_idx += 1
                    avail = sec_blocks[sec_idx] if sec_idx < len(sec_blocks) else None
                    chosen = self._pick_branch(v, roll_hits_total, branch_level, avail)
                    branch_path.append(chosen)
                    if branch_start is not None and chosen != branch_start_level:
                        branch_regions.append((branch_start, total_time,
                                               branch_start_level))
                        branch_start = None
                    if branch_start is None:
                        branch_start = total_time
                        branch_start_level = chosen
            if not bar_recorded:
                bar_times.append((total_time, curr_bpm, curr_scroll, curr_bar_visible))
                bar_lines.append(curr_line)
                # n_len == 0 here (that's exactly when no NOTE event ever ran
                # to set bar_recorded) - a measure with no notes still
                # occupies real time, but nothing above advances total_time
                # for it. Without this, an empty leading (or any empty)
                # measure got skipped entirely and everything after it played
                # early by exactly that measure's length.
                if curr_bpm > 0:
                    total_time += Decimal(240) * measure_val / curr_bpm

        # 終端 8 が無いまま譜面が終わった長い音符の開始時刻。区間の形は
        # 今までどおり「コースの終わりまで」で返し、別にこの印だけを足す
        # (作譜ペインは、書きかけの連打を先頭の音符だけで描きたい)。
        # 要素は (開始時刻, 頭の文字)。途中で上書きされた頭も含める。
        open_spans = list(orphan_heads)
        if active_roll is not None:
            dur = float(total_time - active_roll[0])
            rolls.append((active_roll[0], total_time, active_roll[1], active_roll[2], active_roll[3], self._roll_hits(dur)))
            open_spans.append((float(active_roll[0]), active_roll[1]))
        if active_balloon is not None:
            balloons.append((active_balloon[0], total_time, active_balloon[2], active_balloon[3], active_balloon[1]))
            open_spans.append((float(active_balloon[0]), "7"))
        if active_kusudama is not None:
            kusudamas.append((active_kusudama[0], total_time, active_kusudama[2], active_kusudama[3], active_kusudama[1]))
            open_spans.append((float(active_kusudama[0]), "9"))
        if gogo_start is not None:
            gogo_regions.append((gogo_start, total_time))
        if branch_start is not None:      # #BRANCHEND を書かない譜面
            branch_regions.append((branch_start, total_time, branch_start_level))

        out_notes = [(float(t), c, float(bpm_), float(sc)) for t, c, bpm_, sc in notes]
        out_rolls = [(float(s0), float(e0), c, float(bpm_), float(sc), hits) for s0, e0, c, bpm_, sc, hits in rolls]
        out_balloons = [(float(s0), float(e0), float(bpm_), float(sc), hits) for s0, e0, bpm_, sc, hits in balloons]
        out_kusudamas = [(float(s0), float(e0), float(bpm_), float(sc), hits) for s0, e0, bpm_, sc, hits in kusudamas]
        # 打音表記 (SE text) is classified here, once per chart edit, rather
        # than in ChartPreviewWidget.paintEvent - that repaints at up to
        # 144 Hz and must not run an O(n) neighbour scan per frame. See
        # neotja/se_text.py for the ported PeepoDrumKit algorithm.
        se_labels, roll_se, balloon_se, kusudama_se = compute_se_labels(
            out_notes, out_rolls, out_balloons, out_kusudamas)
        # 連打・風船・くす玉に出す打音表記。音符の tuple と違って各種スパンの
        # tuple には足さない — 帯の tuple は形を決め打ちで読んでいる箇所が
        # 多いので、独立した列として持たせる。
        # (開始, 終了, 表記, 大か, BPM, SCROLL)。終了まで持たせるのは、連打の
        # 表記が「連打ーーーっ!!」と区間いっぱいに伸びるため(x はレーン側が
        # 速度から出す)。
        span_se = ([(float(r[0]), float(r[1]), lb, r[2] == "6", float(r[3]), float(r[4]))
                    for r, lb in zip(out_rolls, roll_se) if lb]
                   + [(float(b[0]), float(b[1]), lb, False, float(b[2]), float(b[3]))
                      for b, lb in zip(out_balloons, balloon_se) if lb]
                   + [(float(k[0]), float(k[1]), lb, False, float(k[2]), float(k[3]))
                      for k, lb in zip(out_kusudamas, kusudama_se) if lb])
        span_se.sort(key=lambda e: e[0])

        return {
            "notes": [n + (se,) for n, se in zip(out_notes, se_labels)],
            "span_se": span_se,
            "rolls": out_rolls,
            "balloons": out_balloons,
            "kusudamas": out_kusudamas,
            "open_spans": open_spans,
            "gogo_regions": [(float(s0), float(e0)) for s0, e0 in gogo_regions],
            # 範囲の命令そのもの(重なったものも小節の途中のものも全部)。
            "region_marks": [(float(t0), n) for t0, n in region_marks],
            # #LYRIC。[(譜面時刻, 歌詞)]。空文字はそこで消す合図。
            "lyrics": [(float(t0), txt) for t0, txt in lyrics],
            "branch_regions": [(float(s0), float(e0), lv) for s0, e0, lv in branch_regions],
            # 区間ごとに流した系統の並び(作譜モードの書き込み先に使う)。
            "branch_path": list(branch_path),
            # 風船が割れるまでの時間を出すのに使う秒間打数(環境設定の連打秒速)。
            # 譜面と一緒に持たせておくと、描く側が設定を読み直さずに済む。
            "roll_hit_speed": float(self.config_data.get("roll_speed", 45)),
            "balloon_hit_speed": balloon_hit_speed(self.config_data.get("roll_speed", 45)),
            # 曲名(録画画面の右上に出す)。ヘッダは曲に1つなので素直に拾う。
            "title": _header_value(content, "TITLE"),
            "subtitle": _subtitle(content),
            # ヘッダの BPM:(基本BPM)。無ければ None。
            "header_bpm": header_bpm if header_bpm and header_bpm > 0 else None,
            "bar_times": [(float(t), float(bpm_), float(sc), bool(vis)) for t, bpm_, sc, vis in bar_times],
            # bar_times と同じ並びの「その小節が始まる行番号(1始まり)」。
            # 譜面プレビューのチェックポイントをエディタの行と結び付けるのに使う。
            "bar_lines": [int(ln) for ln in bar_lines],
            "bpm_changes": [(float(t), float(v)) for t, v in bpm_changes],
            # 拍子は整数ならそのまま int、小数(0.25/16)なら float。
            "measure_changes": [(float(t), _meter_num(num), _meter_num(den))
                                for t, num, den in measure_changes],
            "scroll_changes": [(float(t), float(v)) for t, v in scroll_changes],
            # 配点。SCOREINIT の2つめが真打の基礎点で、譜面作者が本家の値を
            # 書いていることが多い。書いてあればそれが正解なので、こちらの
            # 自動計算より優先する(score.compute_scoring 参照)。
            "score_init": sel_init,
            "score_mode": sel_mode,
            "course_key": sel_key,
            "course_label": self.DIFF_LABEL.get(sel_key, sel_key),
            "course_color": self.DIFF_COLOR.get(sel_key, COLORS["fg"]),
            "level": sel_level,
            "available_courses": available_courses,
            "has_branches": has_branches,
            "branch_level": branch_level,
        }


# ----------------------------------------------------------------------
# アレンジ譜面
# ----------------------------------------------------------------------
#: コース選択に出す擬似コースのキー。TJA の COURSE: には無い値なので、
#: 本物のコースと取り違える心配がない。
ARRANGE_COURSE_KEY = "ArrangeRef"
#: 画面に出す名前。
ARRANGE_COURSE_NAME = "アレンジ"
#: コースボタンに出すときの色。コース選択のカードに掛ける色と同じ。
ARRANGE_COURSE_COLOR = "#46CDBE"
#: 本家(おに)側の課程 / アレンジ(うら)側の課程。TJA では裏譜面を
#: COURSE:Edit で書くのが通例。
ARRANGE_BASE_COURSE = "Oni"
ARRANGE_OVER_COURSE = "Edit"


def _match_tolerance(bpm):
    """2つの課程の音符を「同じ位置」とみなす許容差(秒)。

    同じ TJA なら BPM も OFFSET も同じなので、本来は誤差ゼロで一致する。
    それでも幅を持たせるのは、小節の刻み方が違う(16分と32分で書いた)
    ときの端数と、#DELAY のような書き方の揺れを吸収するため。拍の
    1/16 を目安にし、極端な BPM でも 5〜30ms に収める。
    """
    try:
        b = float(bpm)
    except (TypeError, ValueError):
        b = 0.0
    if b <= 0.0:
        b = 120.0
    return max(0.005, min(0.030, 60.0 / b / 16.0))


def arrange_added_notes(base_preview, over_preview):
    """アレンジ側にだけある音符の番号(0始まり)を返す。

    base(本家=おに)に同じ位置の音符が無い音符を「アレンジで足した音符」と
    みなす。**種類の違いは見ない** — 同じ位置の カツ→ドン や 小→大 は
    「足した」ではなく「変えた」なので、薄くする対象にしない。

    アレンジは音符を足すだけで消すことはない(叩く負荷が上がるため)ので、
    本家にあってアレンジに無い音符は数えていない。
    """
    base = [float(n[0]) for n in (base_preview or {}).get("notes") or []]
    over = (over_preview or {}).get("notes") or []
    if not over:
        return []
    bpms = (over_preview or {}).get("bpm_changes") or [(0.0, 120.0)]
    bpm_times = [float(c[0]) for c in bpms]
    base.sort()
    added = []
    for i, n in enumerate(over):
        t = float(n[0])
        j = bisect.bisect_right(bpm_times, t) - 1
        tol = _match_tolerance(bpms[j][1] if j >= 0 else 120.0)
        k = bisect.bisect_left(base, t - tol)
        if k < len(base) and base[k] <= t + tol:
            continue                    # 本家にもある
        added.append(i)
    return added
