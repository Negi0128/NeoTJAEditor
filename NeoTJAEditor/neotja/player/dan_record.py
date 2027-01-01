"""段位の録画。段位選択 → ふすま → 3曲 → 終わりの演出 → 成績2ページ を1本の動画に。

画面を撮るのではなく、仮の時計の時刻を渡して1コマずつ描く(DanShow)。音も同じ
時計で先に全部作る(make_audio)ので、遅いPCでもコマ落ちや音のずれは起きない。
演奏はオート。条件を落としても最後の曲まで続ける。
"""
import os
import tempfile
import time
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QLabel, QWidget

from neotja import recorder
from neotja.player import look
from neotja.player.dan_play import ENDING, MUSIC_AT, SWITCH, DanStage

#: 秒。段位選択: 札を1つ送る・決める・終わる。
MOVE_AT, DECIDE_AT, SELECT_END = 1.2, 3.2, 3.9
#: 黒く消える・明けるのにかける長さ。
DARK = 0.3
#: 成績: 1枚目を出し終えてから送るまで・2枚目が止まってから終わるまで。
HOLD1, HOLD2 = 2.6, 4.5
#: 段位選択・成績の画面を描く大きさ(1920x1080 の、上の帯の下)。
PAGE = (1920, 1080 - look.BAND_H)


@dataclass
class Part:
    """1曲ぶんの時刻(仮の時計の秒)。"""
    preview: dict
    offset: float
    wave: str
    #: ふすまの時計の 0・音源の頭・叩き終わり。
    door: float = 0.0
    music: float = 0.0
    over: float = 0.0


@dataclass
class Plan:
    parts: list = field(default_factory=list)
    #: 成績が始まる時刻・2枚目になる時刻・終わり。
    result_at: float = 0.0
    page2: float = 0.0
    end: float = 0.0
    result: dict = field(default_factory=dict)
    #: 鳴らす音 (時刻, 種類か wav の道)。
    cues: list = field(default_factory=list)


class _Stage(DanStage):
    """時計を外から進める DanStage。"""

    to_end = True
    now = 0.0

    def clock(self):
        return self.now


class _Dark(QWidget):
    rate = 0.0

    def paintEvent(self, _ev):
        if self.rate > 0:
            QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, int(255 * min(1.0, self.rate))))


class DanShow(QWidget):
    """録画する画面。recorder.VideoRecording が時刻を渡して1コマずつ描かせる。"""

    def __init__(self, cfg, dan, plate, title="", dans=None, record_of=None):
        from neotja.player.dan_page import DanPage
        from neotja.player.dan_result import DanResultPage
        from neotja.tja_analyzer import TJACourseAnalyzer
        super().__init__()
        self.setFixedSize(1280, 720)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.cfg, self.dan, self.plate, self.title = cfg, dan, plate, title
        self.now = 0.0
        self._band = None
        self._image = QImage(PAGE[0], PAGE[1], QImage.Format_RGB32)
        self._page = None
        an = TJACourseAnalyzer(cfg)
        self.screens, self.plan = [], Plan()
        for song in dan.songs:
            data = an.build_preview_timeline(song.text, None, song.course, branch_level="M")
            data["genre"] = song.genre
            off = float(recorder_offset(song.text))
            s = recorder.make_offline_widget(data, off, bool(cfg.get("se_text_enabled", True)))
            s.chart_preview.hide_loading = True
            s.setParent(self)
            s.hide()
            self.screens.append(s)
            self.plan.parts.append(Part(data, off, song.wave))
        self._notes = sum(len(x.preview["notes"]) for x in self.plan.parts)
        self._make_plan()
        self.stage = self._new_stage()

        clock = lambda: self.now                    # noqa: E731
        self.select = DanPage(cfg)
        self.select._clock = clock
        if record_of is not None:
            self.select.record_of = record_of
        self.select.resize(*PAGE)
        dans = list(dans or [dan])
        at = next((i for i, d in enumerate(dans) if d is dan or d.path == dan.path), 0)
        from neotja.player.dan import DanSet
        self.select.set_dans(DanSet(title, dan.path, dans))
        self.select.select(at)                      # 1つ手前から始めて、送る
        self._target = at + 1
        self.result = DanResultPage(cfg)
        self.result._clock = clock
        self.result.resize(*PAGE)
        self.result.set_result(dan, plate, self.plan.result)
        self._dark = _Dark(self)
        self._dark.setGeometry(0, 0, 1280, 720)
        self._dark.raise_()
        self._at = -1                               # 出している曲
        self._started = self._turned = False

    def _new_stage(self):
        st = _Stage(self.dan, self.plate, self._notes)
        for s in self.screens:
            s.set_dan(st)
        return st

    def _make_plan(self):
        """時刻と、鳴らす音と、成績の数を先に決める。"""
        from neotja.player.dan_result import EVERY, FIRST, LAND, POP, SEAL_AT, STAMP
        plan, st, t = self.plan, self._new_stage(), SELECT_END
        plan.cues += [(MOVE_AT, "ka"), (DECIDE_AT, "don")]
        for i, (part, s) in enumerate(zip(plan.parts, self.screens)):
            # 2曲目からは、前の曲を叩き終えた所からふすまの時計が始まる。
            part.door, part.music = t, t + MUSIC_AT
            plan.cues.append((t, "dan_door"))
            last = s._song_end_time() or 0.0
            over = max(s.chart_preview._chart_end or 0.0, last + .5) - part.offset
            part.over = t = part.music + over
            st.song_done, st.all_done = True, st.last
            if st.newly_lost(s, None):
                plan.cues.append((part.over, "dan_miss"))
            if not st.last:
                st.next_song(s)
        cue = s.end_effect_cue() if self.cfg.get("player_clear_voice", True) else None
        voice = recorder.end_voice_path(cue[0]) if cue else ""
        if voice:
            plan.cues.append((plan.parts[-1].music + cue[1], voice))
        plan.result = dict(st.result(s), best_score=None, new=False)
        plan.result_at = t + ENDING
        show = plan.result_at + DARK
        plan.cues += [(show + FIRST + EVERY * i, "pom") for i in range(len(plan.parts))]
        plan.page2 = show + FIRST + EVERY * (len(plan.parts) - 1) + POP + HOLD1
        plan.cues.append((plan.page2, "don"))
        plan.cues.append((plan.page2 + SEAL_AT,
                          ("dan_fail", "dan_red", "dan_gold")[plan.result["seal"][0]]))
        plan.end = plan.page2 + SEAL_AT + LAND + STAMP + HOLD2

    # --- 時刻を渡す ----------------------------------------------------------
    def begin_offline_render(self):
        for s in self.screens:
            s.begin_offline_render()

    def end_offline_render(self):
        for s in self.screens:
            s.end_offline_render()

    def set_render_time(self, t):
        """t へ進める(戻ることはできない)。"""
        self.now, plan = t, self.plan
        if t < SELECT_END:
            if t >= MOVE_AT and self.select.index != self._target:
                self.select.move_to(self._target)
            self._show_page(self.select)
            self._set_dark((t - (SELECT_END - DARK)) / DARK)
        elif t < plan.result_at:
            self._play(t)
            self._set_dark(max(1 - (t - SELECT_END) / DARK, (t - (plan.result_at - DARK)) / DARK))
        else:
            self._result(t)
            self._set_dark(1 - (t - plan.result_at) / DARK)

    def _set_dark(self, rate):
        self._dark.rate = max(0.0, min(1.0, rate))

    def _play(self, t):
        st, parts = self.stage, self.plan.parts
        self._page = None
        if self._at < 0:
            self._put(0)
        while self._at + 1 < len(parts) and t >= parts[self._at + 1].door + SWITCH:
            st.song_done = True
            st.next_song(self.screens[self._at])
            self._put(self._at + 1)
        part = parts[self._at]
        over = t >= part.over
        st.now = t
        st.song_done, st.all_done = over, over and st.last
        # 曲のあとは、次の曲のぶんの時計(ふすまが閉まる)。最後の曲はそのまま進む。
        st.elapsed = t - (part.over if over and not st.last else part.door)
        self.screens[self._at].set_render_time(t - part.music)

    def _put(self, i):
        for k, s in enumerate(self.screens):
            s.setVisible(k == i)
        self._at = i

    def _result(self, t):
        r = self.result
        if not self._started:
            self._started = True
            for s in self.screens:
                s.hide()
            self.now = self.plan.result_at + DARK
            r.start()
            self.now = t
        if t >= self.plan.page2 and not self._turned:
            self._turned = True
            r.next_page()
            r.btn_retry.hide()
            r.btn_back.hide()
        r._tick()
        r._timer.stop()
        self._show_page(r)

    def _show_page(self, page):
        self._page = page
        page.render(self._image)

    def paintEvent(self, _ev):
        if self._page is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        h = 720 * look.BAND_H / 1080
        if self._band is None:
            self._band = self._make_band()
        p.drawImage(QRectF(0, 0, 1280, h), self._band)
        p.drawImage(QRectF(0, h, 1280, 720 - h), self._image)

    def _make_band(self):
        """上の帯。左に NeoTJAPlayer、右に段位道場の名前(Player と同じ)。"""
        from neotja.theme import COLORS
        from neotja.player.results import _kantei
        im = QImage(1920, look.BAND_H, QImage.Format_RGB32)
        im.fill(look.BAND)
        p = QPainter(im)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        lbl = QLabel('<span style="font-size:48px; font-weight:300; color:#fff">NeoTJA</span>'
                     '<span style="font-size:48px; font-weight:600; color:%s">Player</span>'
                     % COLORS["accent"])
        lbl.setAttribute(Qt.WA_TranslucentBackground)
        lbl.adjustSize()
        pm = lbl.grab()
        p.drawPixmap(56, (look.BAND_H - pm.height()) // 2, pm)
        _kantei(p, 1880, look.BAND_H / 2, self.title, 42, 0, "#ffffff", 1)
        p.fillRect(0, look.BAND_H - 1, 1920, 1, look.BAND_LINE)
        p.end()
        return im

    def dispose(self):
        for s in self.screens:
            try:
                chara = getattr(s, "_chara", None)
                if chara is not None:
                    chara.sprites.cancel_preload()
            except Exception:  # noqa: BLE001
                pass
        for w in (self.select, self.result, self):
            w.deleteLater()


def recorder_offset(text):
    from neotja.preview_dock import parse_preview_headers
    return parse_preview_headers(text).get("offset", 0.0) or 0.0


def make_audio(plan, sounds, don, ka, song_volume, sfx_volume, fps, cancel=None):
    """全部の音を1本にする(Qt に触らない。裏で呼ぶ)。RecordingPlan を返す。"""
    from neotja.mixer_engine import _load_sfx_or_none
    sr = recorder.SAMPLE_RATE
    out = np.zeros((int(round(plan.end * sr)), 2), dtype=np.float32)

    def put(pcm, at):
        i = int(round(at * sr))
        a, b = max(0, i), max(0, -i)
        n = min(out.shape[0] - a, pcm.shape[0] - b)
        if n > 0:
            out[a:a + n] += pcm[b:b + n]

    for k, part in enumerate(plan.parts):
        song = recorder.decode_song_pcm(part.wave, cancel=cancel)
        last = k + 1 == len(plan.parts)
        times, kinds = recorder.hit_schedule_from_preview(part.preview, part.offset)
        pad = max([0.0] + [-x for x in times]) + .1     # 音源より前の音符のぶん
        tail = ENDING if last else SWITCH
        sec = part.over - part.music + tail + pad
        whole = np.zeros((int(round(sec * sr)) + 1, 2), dtype=np.float32)
        i = int(round(pad * sr))
        n = min(whole.shape[0] - i, song.shape[0])
        whole[i:i + n] = song[:n]
        pcm = recorder.render_audio(whole, [x + pad for x in times], kinds, start_sec=0.0,
                                    end_sec=sec, don_path=don, ka_path=ka,
                                    song_volume=song_volume, sfx_volume=sfx_volume, cancel=cancel)
        # 曲のあとは小さくしながら消す(Player と同じ長さ)。
        fade = 1.0 if last else SWITCH
        f = int(fade * sr)
        pcm[-f:] *= np.linspace(1.0, 0.0, f, dtype=np.float32)[:, None]
        put(pcm, part.music - pad)
    loaded = {}
    for at, kind in plan.cues:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if kind not in loaded:
            if kind in ("don", "ka"):
                synth = recorder.ensure_don_wav if kind == "don" else recorder.ensure_ka_wav
                loaded[kind] = recorder._load_hit_pcm(don if kind == "don" else ka, synth, sr)
            else:
                path = sounds.get(kind) or (kind if os.path.isfile(kind) else "")
                loaded[kind] = _load_sfx_or_none(path, sr) if path else None
        if loaded[kind] is not None:
            put(loaded[kind] * np.float32(sfx_volume), at)
    np.clip(out, -1.0, 1.0, out=out)
    tmp = tempfile.mkdtemp(prefix="neotja_rec_")
    path = os.path.join(tmp, "audio.f32")
    with open(path, "wb") as f:
        f.write(out.tobytes())
    made = recorder.RecordingPlan(tmp, path, 0.0, plan.end, int(fps), int(round(plan.end * fps)))
    if cancel is not None and cancel.cancelled:
        made.discard()
        raise recorder.RecordingCancelled()
    return made


class DanRecorder(QObject):
    """段位1つを録画する。終わりは finished({"combined", "songs", "failed",
    "cancelled", "out_dir"})(プレイリストの録画と同じ形)。"""

    progress = Signal(float)
    finished = Signal(object)
    #: True を返すあいだは描かない(演奏の邪魔をしない)。
    busy = staticmethod(lambda: False)

    def __init__(self, cfg, dan, plate, title, out_path, *, dans=None, record_of=None,
                 quality=None, parent=None):
        super().__init__(parent)
        from neotja.dialogs.record_dialog import DEFAULT_QUALITY, QUALITY_PRESETS
        self.cfg, self.dan, self.title, self.out_path = cfg, dan, title, out_path
        self._args = plate, title, dans, record_of
        self.quality = dict(quality or QUALITY_PRESETS[DEFAULT_QUALITY][1])
        self.rate = 0.0
        self.running = False
        self.show = self._rec = self._task = self._token = None
        self._batch = 1
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._tick)

    def start(self):
        from neotja import settings as settings_mod
        from neotja.dialogs.record_dialog import _Task
        from neotja.player.ui_sound import UiSounds
        self.running = True
        try:
            self.show = DanShow(self.cfg, self.dan, *self._args)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self._done(why="%s: %s" % (type(exc).__name__, exc))
            return
        don, ka = settings_mod.effective_hit_sound_paths(self.cfg)
        sounds, plan, fps = UiSounds(None, self.cfg)._paths(), self.show.plan, self.quality["fps"]
        song = float(self.cfg.get("preview_volume", 0.8))
        sfx = float(self.cfg.get("sfx_volume", 0.9))
        token = self._token = recorder.CancelToken()
        task = self._task = _Task(
            lambda: make_audio(plan, sounds, don, ka, song, sfx, fps, token), self,
            cancel=token.cancel, discard=lambda made: made.discard())
        task.ok.connect(self._on_audio)
        task.ng.connect(lambda msg: self._done(why=msg))
        task.start()

    def _on_audio(self, made):
        if not self.running:
            made.discard()
            return
        q = self.quality
        try:
            os.makedirs(os.path.dirname(self.out_path), exist_ok=True)
            self._rec = recorder.VideoRecording(
                self.show, self.out_path, plan=made, canvas=q["canvas"],
                supersample=q["supersample"], preset=q["preset"], title=self.title,
                edge_fade=DARK)
        except Exception as exc:  # noqa: BLE001
            made.discard()
            self._done(why="%s: %s" % (type(exc).__name__, exc))
            return
        self._timer.start()

    def _tick(self):
        if self._rec is None:
            self._timer.stop()
            return
        if self.busy():
            self._timer.setInterval(200)
            return
        self._timer.setInterval(0)
        t0 = time.perf_counter()
        try:
            more = self._rec.step(self._batch)
        except Exception as exc:  # noqa: BLE001
            self._done(why="%s: %s" % (type(exc).__name__, exc))
            return
        dt = time.perf_counter() - t0
        self._batch = (min(self._batch + 1, 16) if dt < .02 else
                       max(1, self._batch - 1) if dt > .05 else self._batch)
        rate = self._rec.frame / float(max(1, self._rec.total_frames))
        if int(rate * 100) != int(self.rate * 100) or not more:
            self.rate = rate
            self.progress.emit(rate)
        if more:
            return
        rec, self._rec = self._rec, None
        self._timer.stop()
        try:
            self._done(path=rec.finish())
        except Exception as exc:  # noqa: BLE001
            self._done(why=str(exc))

    def cancel(self):
        if self.running:
            self._done(cancelled=True)

    def _done(self, path="", why="", cancelled=False):
        if not self.running:
            return
        self.running = False
        self._timer.stop()
        rec, self._rec = self._rec, None
        if rec is not None:
            try:
                rec.abort()
            except Exception:  # noqa: BLE001
                pass
        task, self._task = self._task, None
        if task is not None:
            from neotja.dialogs.record_dialog import _join_task
            task.cancel()
            _join_task(task)
        if self.show is not None:
            self.show.dispose()
            self.show = None
        self.finished.emit({"combined": path, "songs": [], "cancelled": cancelled,
                            "failed": [(self.dan.path, why)] if why else [],
                            "out_dir": os.path.dirname(self.out_path)})
