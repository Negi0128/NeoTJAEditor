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
from neotja.player.dan_board import DanBoard, Row, _pic, _text

#: 秒。演奏画面が出てから、ふすまが開くまで・開ききるまで・曲名が出ている
#: あいだ・曲名が消え始めるまで・消えるまで・音源が鳴り始めるまで。
OPEN_AT, OPEN, TITLE, FADE_AT, FADE = 2.3, 0.25, 2.9, 2.0, 0.51
MUSIC_AT = 10.2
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
        #: 演奏画面が出てからの秒(ふすま)。None なら閉じたまま待つ。
        self.elapsed = 0.0
        self._t0 = time.perf_counter()

    def clock(self):
        return time.perf_counter() - self._t0

    def percent(self, screen, now):
        play = screen.chart_preview.play_state()
        hits = play.gauge_hits() if play is not None else screen.chart_preview.combo_at(now)
        return int(min(GAUGE_MAX, hits * self.gauge.rank) * 100 // GAUGE_MAX)

    def rows(self, screen, now):
        """いまの条件の行。"""
        st = screen.result_values(now)
        out = []
        for e in self.dan.exams:
            v = value_of(e.kind, st)
            out.append(Row(e.kind, e.limit(self.part)[0], e.less, e.per_song, v,
                           e.grade(v, self.part)))
        return out

    # --- ゲーム画面から呼ばれる -------------------------------------------
    def paint_top(self, p):
        self.board.paint_top(p, self.clock())

    def paint_badge(self, screen, p):
        """曲名の下。ジャンルの帯と「n曲目」が 4 秒で入れ替わる。"""
        u = self.clock() % 4.0
        a = max(0.0, min(1.0, (u - 1.6) / .4, (3.8 - u) / .4))
        p.save()
        if a < 1.0:
            p.setOpacity(1.0 - a)
            screen._draw_genre(p)
        if a > 0.0:
            p.setOpacity(a)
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
        self.board.paint(p, self.rows(screen, now), self.part, self.clock())


class DanSession(QObject):
    """段位1回ぶん。host は PlayerHost。"""

    TICK_MS = 6

    def __init__(self, host, dan, plate):
        super().__init__(host)
        self.host, self.dan, self.plate = host, dan, plate
        self.part = 0
        self.stage = None
        #: 曲を流し始めたか。
        self.playing = False
        self._last = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    def load(self):
        """1曲目を読む。読めなければ False。"""
        from neotja.constants import PLAY_MODE_PLAY, PLAY_MODE_WATCH
        from neotja.player import play_options
        host, core, song = self.host, self.host._core, self.dan.songs[self.part]
        notes = sum(len(core.analyzer.build_preview_timeline(s.text, None, s.course)["notes"])
                    for s in self.dan.songs)
        self.stage = DanStage(self.dan, self.plate, notes)
        self.stage.part = self.part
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
            st._gauge_cap = float(self.stage.gauge.notes_to_max)
        screen = core.dock.game_screen
        screen.set_dan(self.stage)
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
        self.host.sounds.play("dan_first")
        self._last = time.perf_counter()
        self._timer.start()

    def _tick(self):
        now = time.perf_counter()
        t = self.stage.elapsed + now - self._last
        self._last = now
        core = self.host._core
        if t >= OPEN_AT and self.stage.elapsed < OPEN_AT and not core.chart_ready():
            t = self.stage.elapsed          # 音源が読めるまで、閉じたまま待つ
        self.stage.elapsed = t
        start = MUSIC_AT - float(getattr(core.dock, "_lead_sec", 0.0) or 0.0)
        if t < start:
            self._show(t - start)
            return
        self._timer.stop()
        self.playing = True
        core.dock.chart_preview.end_offline_render()
        core.play_chart(0.0)
        self.host._finish_timer.start()

    def pause(self):
        self._timer.stop()

    def resume(self):
        """止めた所から続ける。曲がまだなら True(ふすまの時計だけ進める)。"""
        if self.playing:
            return False
        self._last = time.perf_counter()
        self._timer.start()
        return True

    def end(self):
        """画面をふつうの演奏へ戻す。"""
        self._timer.stop()
        dock = self.host._core.dock
        dock.chart_preview.end_offline_render()
        dock.game_screen.set_dan(None)
        self.deleteLater()
