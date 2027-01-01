"""段位の演奏。ふすまが開いて曲が始まるまでの段取りと、条件の数。

DanStage はゲーム画面(game_screen の set_dan)へ段位のぶんを描く。
DanSession は曲を読み、ふすまの時計を進め、時刻が来たら曲を流す。
ふすまの動きと時刻は友達の段位道場(第33版)の計測を参考にした
(利用者の許可 2027-01-01)。
"""
import re
import time

from PySide6.QtCore import QObject, QRectF, Qt, QTimer

from neotja.gauge import GAUGE_MAX, GaugeModel
from neotja.player.dan_board import DanBoard, Row, _ink, _pic, _text

#: 秒。ふすまは、どの曲の前でも一度閉まってから開く(利用者の指定)。
#: 閉まりきるまで・次の曲に替わる時刻・開き始めるまで・開ききるまで。
CLOSE, SWITCH, OPEN_AT, OPEN = 1.0, 1.8, 3.3, 0.25
#: 開き始めてから、レーンの曲名が出ているあいだ・消え始めるまで・消えるまで。
TITLE, FADE_AT, FADE = 2.9, 2.0, 0.51
#: 音源が鳴り始める時刻と、それに合わせて右上の曲名が出てくる長さ。
MUSIC_AT, INFO_IN = 7.2, 0.5
#: 曲が替わったとき、曲ごとの条件が前の曲から入れ替わる長さ。
ROWS = 0.45
#: 最後の曲が終わってから出ていくまで(終わりの演出を見せるあいだ)。
ENDING = 6.0
#: 閉まるときの隙間(1/30 秒ごと、237 で全開)。勢いよく寄って、最後にゆっくり。
GAP = (237, 150, 117, 93, 75, 59, 47, 37, 29, 26, 25, 24, 24, 23, 23, 22, 22, 21, 21, 20,
       20, 19, 18, 18, 17, 14, 11, 8, 6, 4, 2, 0)
#: レーンの中(ふすまの出る所)。
LANE = QRectF(333, 196, 947, 130)
ART = ("Background", "Base", "SmallBase", "ExamCymbol", "Small_ExamCymbol", "ExamRange",
       "ExamType", "Failed", "Gauge_Base", "Gauge_Clear", "Gauge_Normal", "Gauge_Reach",
       "Number", "MiniNumber", "Small_Number", "Screen", "1P_Dan", "1P_Dan_Base",
       "1P_Dan_Clear", "1P_Dan_Clear_Base", "Up", "Songs")


def load_art():
    """利用者の System から取り出した絵。無いものは入れない。"""
    from neotja.player.results import _skin_pm
    art = {n: _skin_pm("Dan/%s.png" % n) for n in ART}
    art = {n: pm for n, pm in art.items() if pm is not None}
    rainbow = [_skin_pm("Dan/Rainbow/%d.png" % i) for i in range(21)]
    if all(rainbow):
        art["rainbow"] = rainbow
    return art


def song_text(song):
    """その曲だけの TJA。音源は段位のファイルの隣とは限らないので、道を全部書く。"""
    return re.sub(r"(?im)^WAVE:.*$", lambda _m: "WAVE:" + song.wave, song.text, count=1)


def value_of(kind, st):
    """条件の種類 → いまの数。"""
    return {"Great": st["good"], "Good": st["ok"], "Miss": st["bad"], "Score": st["score"],
            "Roll": st["rolls"], "HitCount": st["good"] + st["ok"] + st["rolls"],
            "MaxCombo": st["max_combo"]}.get(kind, 0)


def door(t):
    """ふすまの閉じ具合(1 = 閉まっている)。"""
    if t < CLOSE:
        f = max(0.0, t) / CLOSE * (len(GAP) - 1)
        i = min(int(f), len(GAP) - 2)
        return 1.0 - (GAP[i] + (GAP[i + 1] - GAP[i]) * (f - i)) / 237.0
    u = max(0.0, min(1.0, (t - OPEN_AT) / OPEN))
    return (1.0 - u) ** 2


def caption(t):
    """レーンの曲名の濃さ。"""
    t -= OPEN_AT
    return 0.0 if t <= 0 or t >= TITLE else min(1.0, t / OPEN, max(0.0, 1 - (t - FADE_AT) / FADE))


class DanStage:
    """ゲーム画面へ描くもの。part は何曲目か(0 から)。"""

    def __init__(self, dan, plate, total_notes, art=None):
        from neotja.player.results import _skin_pm
        self.dan, self.part = dan, 0
        self.board = DanBoard(load_art() if art is None else art)
        self.board.set_dan(dan, plate)
        #: ゲーム画面の絵のうち、段位のあいだ差し替えるもの。
        self.skin = {"panel": _skin_pm("Dan/Dan_Background.png"),
                     "lane_frame": _skin_pm("Dan/Dan_Frame.png"),
                     "soul": _skin_pm("Dan/Dan_Soul.png")}
        self.course_sym = _skin_pm("Dan/Dan.png")
        #: 魂ゲージは全部の曲で1本。伸び方も全部の音符の数で決まる。
        self.gauge = GaugeModel({"notes": range(total_notes)})
        #: ふすまが閉まり始めてからの秒。
        self.elapsed = 0.0
        #: 叩き終えた曲の、曲ごとの数。
        self.past = []
        #: いまの曲を叩き終えたか / 段位のぶんを全部叩き終えたか。
        self.song_done = self.all_done = False
        #: 前の曲から続くもの。
        self.carry = {"combo": 0, "max_combo": 0, "score": 0, "gauge": 0.0}
        #: 前の曲の条件の見た目 [rows, 何曲目, 薄くし始めた時刻]。消えたら None。
        self._old = None
        #: もう落とした条件 {(番目, 曲ごとなら何曲目か)}。
        self.lost = set()
        self._t0 = time.perf_counter()

    def clock(self):
        return time.perf_counter() - self._t0

    def percent(self, screen, now):
        play = screen.chart_preview.play_state()
        hits = (play.gauge_hits() if play is not None
                else self.carry["gauge"] + screen.chart_preview.combo_at(now))
        return int(min(GAUGE_MAX, hits * self.gauge.rank) * 100 // GAUGE_MAX)

    def song_values(self, screen, now=None):
        """いまの曲だけの数。"""
        st, play = dict(screen.result_values(now)), screen.chart_preview.play_state()
        if play is not None:            # 記録は前の曲からの続きなので、引いて戻す
            st["score"] -= self.carry["score"]
            st["max_combo"] = play.song_max_combo
        return st

    def rows(self, screen, now):
        """いまの条件の行。通しの条件は、前の曲までのぶんを足す。"""
        st, play = self.song_values(screen, now), screen.chart_preview.play_state()
        out = []
        for e in self.dan.exams:
            v = value_of(e.kind, st)
            if e.per_song:
                past = []
                for i, old in enumerate(self.past):
                    n = value_of(e.kind, old)
                    past.append((n, e.limit(i)[0], e.grade(n, i)))
                done = self.song_done
            else:
                past, done = [], self.all_done
                if e.kind == "MaxCombo":
                    v = play.max_combo if play is not None else self.carry["combo"] + v
                else:
                    v += sum(value_of(e.kind, old) for old in self.past)
            out.append(Row(e.kind, e.limit(self.part)[0], e.less, e.per_song, v,
                           e.grade(v, self.part), done, past))
        return out

    #: 途中の曲で条件を落としても、最後の曲まで続けるか。
    to_end = False

    @property
    def last(self):
        return self.part + 1 >= len(self.dan.songs)

    def end_kind(self, screen):
        """曲のあとの演出。途中の曲では、条件を落としたときの失敗だけ(ほかは None。
        to_end なら落としても None で、次の曲へ進む)。
        最後の曲では段位の合否で決め、合格なら全部の曲の可・不可で選ぶ。"""
        if not self.last:
            return "failed" if not self.to_end and self.failed(screen) else None
        rows = self.rows(screen, None)
        if (any(not r.grade or any(not grade for _v, _limit, grade in r.past) for r in rows)
                or self.percent(screen, screen.RESULT_END_TIME) < self.dan.gauge[0]):
            return "failed"
        songs = self.past + [self.song_values(screen)]
        if any(s["bad"] or s["good"] + s["ok"] < s["note_count"] for s in songs):
            return "clear"
        return "fullcombo" if any(s["ok"] for s in songs) else "donda"

    def result(self, screen):
        """成績の画面へ渡す数(dan_result.paint_total の result)。いまの曲まで。"""
        dan = self.dan
        songs = self.past + [self.song_values(screen)]
        rows = self.rows(screen, None)
        whole = len(songs) >= len(dan.songs)
        pct = self.percent(screen, screen.RESULT_END_TIME)
        red, gold = dan.gauge
        gauge = 2 if pct >= gold else int(pct >= red)
        out, best, grades = [], {"Gauge": pct} if whole else {}, [gauge]
        for e, row in zip(dan.exams, rows):
            if e.per_song:
                vals = [value_of(e.kind, s) for s in songs]
                line = [Row(e.kind, e.limit(i)[0], e.less, True, v, e.grade(v, i), True)
                        for i, v in enumerate(vals)]
                rest = [None] * (len(e.limits) - len(vals))
                out.append(line + rest)
                best[e.kind] = vals + rest
                grades += [r.grade for r in line] + [0] * len(rest)
            else:
                out.append([row])
                grades.append(row.grade)
                if whole:       # 途中までの「不可 2」などは、自己ベストにしない
                    best[e.kind] = row.value
        total = {k: sum(s[k] for s in songs) for k in ("score", "good", "ok", "bad", "rolls")}
        play = screen.chart_preview.play_state()
        grade = min(grades) if whole else 0
        ring = {"donda": 2, "fullcombo": 1}.get(self.end_kind(screen), 0) if grade else 0
        return dict(total, songs=songs, rows=out, gauge=(pct, gauge), best=best,
                    hits=total["good"] + total["ok"] + total["rolls"], seal=(grade, ring),
                    max_combo=play.max_combo if play is not None
                    else self.carry["combo"] + songs[-1]["combo"])

    def newly_lost(self, screen, now):
        """前に見たあとで、新しく「達成失敗」になった条件があるか。"""
        lost = {(i, self.part if r.per_song else -1)
                for i, r in enumerate(self.rows(screen, now)) if not r.grade and (r.less or r.done)}
        new = lost - self.lost
        self.lost |= new
        return bool(new)

    def failed(self, screen):
        """もう合格できないと決まったか(曲ごとの条件を落とした・「未満」を超えた)。"""
        return any(not r.grade and (r.per_song or r.less) for r in self.rows(screen, None))

    def next_song(self, screen):
        """いまの曲の結果をしまって、次の曲の番にする。"""
        play, c = screen.chart_preview.play_state(), self.carry
        self._old = [self.rows(screen, None), self.part, None]
        now = self.song_values(screen)
        self.past.append(now)
        if play is not None:
            self.carry = {"combo": play.combo, "max_combo": play.max_combo,
                          "score": play.score, "gauge": play.gauge_hits()}
        else:
            self.carry = {"combo": c["combo"] + now["combo"], "max_combo": c["combo"] + now["combo"],
                          "score": c["score"] + now["score"], "gauge": c["gauge"] + now["combo"]}
        self.part += 1
        self.song_done = False

    # --- ゲーム画面から呼ばれる -------------------------------------------
    def paint_top(self, p):
        self.board.paint_top(p, self.clock())

    def info(self):
        """右上の曲名・ジャンル・「n曲目」の濃さ。ふすまが閉まると消え、曲と一緒に出る。"""
        if self.song_done and self.elapsed < SWITCH:
            return max(0.0, 1.0 - self.elapsed / CLOSE)
        return max(0.0, min(1.0, (self.elapsed - MUSIC_AT) / INFO_IN))

    def paint_badge(self, screen, p):
        """右上の曲名と、その下の帯。ジャンルと「n曲目」が 4 秒で入れ替わる。"""
        show = self.info()
        if show <= 0.0:
            return
        u, song = self.clock() % 4.0, self.dan.songs[self.part]
        a = max(0.0, min(1.0, (u - 1.6) / .4, (3.8 - u) / .4))
        p.save()
        p.setOpacity(show)
        _ink(p, ("title", self.dan.path, self.part, song.title), QRectF(560, 0, 720, 110),
             screen._draw_title)
        if a < 1.0:
            p.setOpacity(show * (1.0 - a))
            _ink(p, ("genre", song.genre), QRectF(980, 62, 300, 46), screen._draw_genre)
        if a > 0.0:
            p.setOpacity(show * a)
            self.board.paint_badge(p, self.part, len(self.dan.songs))
        p.restore()

    def paint_gauge(self, screen, p, now):
        """魂ゲージ。魂の字を光らせるかどうかの割合を返す。"""
        pct, red = self.percent(screen, now), self.dan.gauge[0]
        p.save()
        self.board.paint_gauge(p, pct, red, self.clock())
        p.restore()
        return float(pct >= red)

    def paint_lane(self, p):
        """レーンの曲名と、その手前のふすま。"""
        t, song = self.elapsed, self.dan.songs[self.part]
        a, shut = caption(t), door(t)
        if a <= 0 and shut <= 0:
            return
        p.save()
        p.setClipRect(LANE, Qt.IntersectClip)
        if a > 0:
            p.setOpacity(a)
            self._line(p, song.title, 256.8 if song.subtitle else 265, 41, 9.5)
            if song.subtitle:
                self._line(p, song.subtitle, 302, 28, 7)
            p.setOpacity(1.0)
        if shut > 0:
            pm = self.board.art.get("Screen")
            for side in (0, 1):
                x = LANE.x() + side * 474 + (1 - shut) * 474 * (2 * side - 1)
                if pm is not None:
                    _pic(p, pm, x, LANE.y(), 474, 130, side * 474, 0, 474, 130)
                else:
                    from PySide6.QtGui import QColor
                    p.fillRect(QRectF(x, LANE.y(), 474, 130), QColor("#95231d"))
                    p.fillRect(QRectF(x + 8, LANE.y() + 8, 458, 114), QColor("#b0392c"))
        p.restore()

    @staticmethod
    def _line(p, text, cy, px, edge):
        from PySide6.QtGui import QFontMetricsF
        from neotja.player.difficulty import title_font
        wide = QFontMetricsF(title_font(px)).horizontalAdvance(text)
        k = min(1.0, 858 / max(1.0, wide))
        _text(p, LANE.center().x(), cy, text, px * k, edge * k, "#ffffff", .5)

    def paint_board(self, screen, p, now):
        t, old = self.clock(), None
        if self._old is not None:
            rows, part, t0 = self._old
            if t0 is None:          # 次の曲を読む時間を数えないように、初めて描いた時から
                t0 = self._old[2] = t
            u = (t - t0) / ROWS
            if u < 1:
                old = (id(self), part, t0), rows, part, 1 - u * u * (3 - 2 * u)
            else:
                self._old = None
        self.board.paint(p, self.rows(screen, now), self.part, t, old)


class DanSession(QObject):
    """段位1回ぶん。host は PlayerHost。"""

    TICK_MS = 6
    #: 演奏中に、曲の終わりを見る間隔。
    WATCH_MS = 20

    def __init__(self, host, dan, plate):
        super().__init__(host)
        self.host, self.dan, self.plate = host, dan, plate
        self.part = 0
        self.stage = None
        #: 曲を流しているか(曲間の、次を読むまでを含む)。
        self.playing = False
        #: 曲が終わって、ふすまが閉まり始めた。
        self._closing = False
        #: 終わりの演出(最後の曲・条件を落とした曲)が始まってからの秒。まだなら None。
        self._ending = None
        self._last = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    def load(self):
        """いまの番の曲を読む。読めなければ False。"""
        from neotja.constants import PLAY_MODE_PLAY, PLAY_MODE_WATCH
        from neotja.player import play_options
        host, core, song = self.host, self.host._core, self.dan.songs[self.part]
        if self.stage is None:
            notes = sum(len(core.analyzer.build_preview_timeline(s.text, None, s.course)["notes"])
                        for s in self.dan.songs)
            self.stage = DanStage(self.dan, self.plate, notes)
        self.stage.to_end = bool(host.cfg.get("player_dan_to_end", False))
        # 段位で効く演奏オプションは、はやさ・ドロン・オートだけ。
        cfg = dict(host.cfg, player_opt_abekobe=False, player_opt_random=0)
        core.play_options = play_options.chosen(cfg)
        core.genre_name = song.genre
        mode = PLAY_MODE_PLAY if host.manual_play() else PLAY_MODE_WATCH
        if not core.load(self.dan.path, course_key=song.course, play_mode=mode,
                         content=song_text(song)):
            return False
        st = core.dock.chart_preview.play_state()
        if st is not None:
            st.start_from(cap=self.stage.gauge.notes_to_max, **self.stage.carry)
        screen = core.dock.game_screen
        screen.set_dan(self.stage)
        core.dock.chart_preview.hide_loading = True
        screen.set_chart(core.dock._last_preview_data, song.course)
        self._show(0.0)
        return True

    def _show(self, audio_sec):
        """曲が鳴り出す前の、譜面の時計(音源の頭が 0)。"""
        dock = self.host._core.dock
        dock.chart_preview.set_render_time(audio_sec)
        dock.game_screen.update()

    def run(self):
        """画面が明けた。ふすまの時計を進める。"""
        self.host.sounds.play("dan_door")
        self._last = time.perf_counter()
        self._timer.start()

    def _tick(self):
        now = time.perf_counter()
        was, self._last = self._last, now
        t = self.stage.elapsed + now - was
        core = self.host._core
        if self._closing:
            self._close(t)
            return
        if self._ending is not None:
            self.stage.elapsed = t
            self._ending += now - was
            self._fade((self._ending - (ENDING - 1.0)))
            if self._ending >= ENDING:
                self._leave()
            return
        if self.playing:
            self.stage.elapsed = t
            self._watch(core.dock.chart_preview._current_chart_time())
            if self._song_over():
                self.song_over()
            return
        if t >= OPEN_AT > self.stage.elapsed and not core.chart_ready():
            t = max(self.stage.elapsed, OPEN_AT - 1e-3)     # 音源が読めるまで、閉じたまま待つ
        self.stage.elapsed = t
        start = MUSIC_AT - float(getattr(core.dock, "_lead_sec", 0.0) or 0.0)
        if t < start:
            self._show(t - start)
            return
        self.playing = True
        self._timer.setInterval(self.WATCH_MS)
        core.dock.chart_preview.end_offline_render()
        core.play_chart(0.0)
        self.host._finish_timer.start()
        if self.part + 1 < len(self.dan.songs):     # 次の音源を、鳴らしながら読んでおく
            core.dock.predecode_wave(self.dan.songs[self.part + 1].wave)

    def _watch(self, now):
        """条件を落とした瞬間に音を鳴らす。"""
        if self.stage.newly_lost(self.host._core.dock.game_screen, now):
            self.host.sounds.play("dan_miss")

    def _song_over(self):
        """譜面の終わりまで来たか(音源の余韻は待たない)。"""
        dock = self.host._core.dock
        cp, last = dock.chart_preview, dock.game_screen._song_end_time()
        end = max(cp._chart_end or 0.0, (last or 0.0) + 0.5)
        return cp._current_chart_time() >= end

    def song_over(self):
        """いまの曲を叩き終えた。次があれば、ふすまを閉め始める。"""
        if self._ending is not None:
            self._leave()               # 演出の途中で音源が終わった
            return
        if self._closing or not self.playing:
            return
        host, stage = self.host, self.stage
        screen = host._core.dock.game_screen
        stage.song_done, stage.all_done = True, stage.last
        self._watch(None)
        if stage.end_kind(screen):
            self._ending = 0.0          # ふすまは出さず、終わりの演出(game_screen)を見せる
            return
        host._finish_timer.stop()
        self._closing = True
        stage.elapsed = 0.0
        self._last = time.perf_counter()
        self._timer.setInterval(self.TICK_MS)
        host.sounds.play("dan_door")

    def _fade(self, done):
        """曲の音を、done(0〜1)のぶんだけ小さくする。"""
        vol = float(self.host.cfg.get("preview_volume", 0.8) or 0.0)
        self.host._set_demo_volume(vol * (1.0 - max(0.0, min(1.0, done))))

    def _leave(self):
        self._timer.stop()
        self.host._show_dan_result()

    def _close(self, t):
        """ふすまが閉まる。曲の残りは小さくしながら消し、閉まったら次の曲に替える。"""
        host, core, stage = self.host, self.host._core, self.stage
        stage.elapsed = t
        self._fade(t / SWITCH)
        core.dock.game_screen.update()
        if t < SWITCH:
            return
        self._timer.stop()
        core.stop_audio()
        stage.next_song(core.dock.game_screen)
        self.part = stage.part
        self._closing = self.playing = False
        try:
            core.dock.chart_preview.reset_to_start()
            ok = self.load()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            ok = False
        if not ok:
            host.sounds.play("error")
            host._leave_dan()
            return
        host.apply_audio_settings()
        self._last = time.perf_counter()    # 読んでいたあいだは、ふすまの時計を止める
        self._timer.start()

    def pause(self):
        self._timer.stop()

    def resume(self):
        """止めた所から続ける。曲がまだなら True(ふすまの時計だけ進める)。"""
        self._last = time.perf_counter()
        self._timer.start()
        return not self.playing

    def stop(self):
        """進めるのをやめる(画面はそのまま)。"""
        self._timer.stop()

    def end(self):
        """画面をふつうの演奏へ戻す。"""
        self._timer.stop()
        dock = self.host._core.dock
        dock.chart_preview.end_offline_render()
        dock.chart_preview.hide_loading = False
        dock.game_screen.set_dan(None)
        self.deleteLater()
