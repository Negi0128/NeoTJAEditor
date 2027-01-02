"""曲名表示と、プレイリストの連続再生で曲のあいだに出す画面。

曲名表示は、難易度の色の線で挟んだ帯に、ジャケット・曲名・副題・難易度・
演奏オプションの印。背景の絵は難易度選択と同じ(なし・OFF は黒)。

表示はちょうど 5 秒で、飛ばせない(キーもクリックも受け流す)。試聴は最初の
2 秒そのまま、残り 3 秒でまっすぐ 0 まで下げて止める。本編の準備はこのあいだに
進め、5 秒で間に合わなければ準備ができるまで出し続ける(IntroSequence)。
"""

import math
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap

from neotja.player import look, reveal
from neotja.player.canvas import Canvas, SongColumn, paint_course, paint_jacket
from neotja.player.difficulty import COURSE_COLOR, FlatButton, StageCard, paint_option_icons

#: 曲名表示の長さ(秒)。飛ばせない。
INTRO_SEC = 5.0
#: 試聴をそのままの音量で流す長さ(秒)。そのあと INTRO_SEC まで下げる。
HOLD_SEC = 2.0
#: 出てくる動き {部分: (始まり, 長さ)}(秒)。線が走り、帯が開いて、中身が入る。
OPEN = {"line": (0.0, 0.16), "band": (0.13, 0.30), "jacket": (0.26, 0.32),
        "title": (0.36, 0.34), "course": (0.56, 0.24)}
OPEN_SEC = max(a + b for a, b in OPEN.values())
#: 見張りの間合い(ms)。
TICK_MS = 30


def intro_volume(t, base, hold=HOLD_SEC, total=INTRO_SEC):
    """曲名表示の t 秒目の試聴の音量。hold まで base、total で 0(まっすぐ)。"""
    if t <= hold:
        return float(base)
    if t >= total:
        return 0.0
    return float(base) * (1.0 - (t - hold) / float(total - hold))


class IntroSequence(QObject):
    """曲名表示の段取り。時計は差し替えられる(試験用)。

    set_volume(v) … 試聴の音量を当てる
    stop_demo()   … 試聴を止める(5 秒で1回)
    begin_load()  … 本編の読み込みを始める(試聴を止めた直後に1回)。False なら失敗
    is_ready()    … 本編が鳴らせる状態か
    finished      … 5 秒たち、かつ準備ができたら1回
    failed        … 本編を読めなかった
    """

    finished = Signal()
    failed = Signal()

    def __init__(self, set_volume, base_volume, stop_demo, begin_load, is_ready,
                 clock=time.monotonic, parent=None, hold=HOLD_SEC, total=INTRO_SEC):
        super().__init__(parent)
        #: そのままの音量の長さと、全体の長さ(秒)。プレイリストの「再生する」
        #: のあとは短く(すぐ下げ始める)。
        self._hold = float(hold)
        self._total = float(total)
        self._set_volume = set_volume
        self._base = float(base_volume)
        self._stop_demo = stop_demo
        self._begin_load = begin_load
        self._is_ready = is_ready
        self._clock = clock
        self._t0 = None
        self._demo_stopped = False
        self._loading = False
        self.done = False
        self.aborted = False
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)

    def start(self):
        self._t0 = self._clock()
        self._set_volume(self._base)
        self._timer.start()

    def elapsed(self):
        return 0.0 if self._t0 is None else self._clock() - self._t0

    def tick(self):
        if self.done or self.aborted or self._t0 is None:
            return
        t = self.elapsed()
        if t < self._total:
            self._set_volume(intro_volume(t, self._base, self._hold, self._total))
            return
        if not self._demo_stopped:
            self._demo_stopped = True
            self._set_volume(0.0)
            self._stop_demo()
        if not self._loading:
            self._loading = True
            if not self._begin_load():
                self._finish(self.failed)
                return
        if self._is_ready():
            self._finish(self.finished)

    def _finish(self, signal):
        self.done = True
        self._timer.stop()
        signal.emit()

    def abort(self):
        """途中でやめる(Player を出た・窓を閉じた)。試聴も止める。"""
        if self.done or self.aborted:
            return
        self.aborted = True
        self._timer.stop()
        if not self._demo_stopped:
            self._demo_stopped = True
            self._stop_demo()


#: 連続再生の右の板(曲順)の左の端と、左側の中身の幅(1920x1080 のとき)。
PANEL_X, LEFT_X, LEFT_W = 1090, 90, 930
#: コースの札の倍率(難易度選択の札に対して)と、札を並べる高さ。
CARD_K, CARD_Y, BTN_Y = 0.9, 562, 920


class CountdownButton(FlatButton):
    """「再生する」。自動のときは右の端に、残りの秒と減っていく輪を描く。"""

    #: 残りの割合(1→0)と秒。None なら描かない。
    ratio, secs = None, 0

    def set_countdown(self, ratio, secs):
        self.ratio, self.secs = ratio, secs
        self.update()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if self.ratio is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.hasFocus()
        h = self.height()
        d = h * 0.7
        r = QRectF(self.width() - h * 0.15 - d, (h - d) / 2, d, d)
        pen = max(2.0, d * 0.09)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 45) if on else QColor(255, 255, 255, 50), pen))
        p.drawEllipse(r)
        p.setPen(QPen(QColor("#2f7fd6" if on else "#4aa3ff"), pen, Qt.SolidLine, Qt.FlatCap))
        p.drawArc(r, 90 * 16, int(360 * 16 * max(0.0, min(1.0, self.ratio))))
        # 字の送り幅でそろえると左へ寄って見えるので、見えている形の
        # 真ん中を輪の真ん中に合わせる。
        path = QPainterPath()
        path.addText(QPointF(0, 0), look.ui_font(d * 0.46), str(int(self.secs)))
        path.translate(r.center() - path.boundingRect().center())
        p.fillPath(path, look.TEXT_ON if on else QColor(235, 235, 236))
        p.end()


class IntroPage(Canvas):
    """曲名表示の画面。キーもクリックも受け流す(飛ばせない)。

    プレイリストの連続再生(set_playlist)では、左に曲とコースの札・「再生する」・
    「やめる」、右に曲順を出す。このときは待つ(5 秒で進まない)。太鼓のキーの
    ほか、Enter=再生する・Esc=やめる・←→=コース。"""

    #: プレイリストの「再生する」/「やめる」/ コースを替えた / 操作音。
    play_requested = Signal()
    quit_requested = Signal()
    course_changed = Signal(str)
    sound_requested = Signal(str)

    #: 録画の曲名表示に出す (何曲目, 全部で何曲)。None なら出さない。
    counter = None

    def __init__(self, config_data, parent=None):
        super().__init__(config_data, parent)
        self.course = "Oni"
        self.level = None
        #: 効いている演奏オプションの印(play_options.icons)。
        self.icons = []
        #: プレイリストの連続再生のときの (何曲目, 全部で何曲)。None なら普段の曲名表示。
        self.playlist = None
        self.pl_title = ""
        #: 選べるコース [(名前, レベル)](難しい順でなく かんたん→裏)。
        self.pl_courses = []
        self._pl_cards = {}
        self.btn_play = None
        self.btn_quit = None
        self.column = None
        self.pl_auto = False
        #: 自動(完全オート)の待ち。(始めた時刻, 秒) または None。
        self._countdown = None
        self._cd_timer = QTimer(self)
        self._cd_timer.setInterval(50)
        self._cd_timer.timeout.connect(self._tick_countdown)
        self._move = QTimer(self)
        self._move.setInterval(15)
        self._move.timeout.connect(self._tick_cards)
        self._last = 0.0
        from neotja.player.pad_nav import PadNav
        self.pad = PadNav(self._pad_items, self.sound_requested.emit,
                          first=lambda: self.btn_play)
        #: 時計(試験で差し替える)。
        self.clock = time.monotonic
        #: 出てくる動きの秒。None なら出そろっている(録画はいつもこれ)。
        self._open = None
        self._open_t0 = 0.0
        self._layers = {}
        self._open_timer = QTimer(self)
        self._open_timer.setTimerType(Qt.PreciseTimer)
        self._open_timer.timeout.connect(self._tick_open)

    @property
    def DIM(self):
        return 90 if self.playlist is None else 150

    # ------------------------------------------------------------------
    # プレイリスト
    def set_playlist(self, index, total, courses, auto=False, title="", entries=()):
        """連続再生の曲名表示にする。index は 1 から。courses は song_info の並び。
        title はプレイリストの名前、entries は曲順(playlist_overview.entries_of)。
        auto(完全オート)ではコースの札を出さない(変えない)。"""
        self.stop_countdown()
        self.playlist = (int(index), int(total))
        self.pl_title = title
        self.pl_auto = bool(auto)
        levels = dict(courses or [])
        self.pl_courses = [] if auto else [(k, levels[k]) for k in COURSE_COLOR if k in levels]
        if self.btn_play is None:
            self.btn_play = CountdownButton("再生する", parent=self)
            self.btn_play.clicked.connect(self.request_play)
            self.btn_quit = FlatButton("やめる", True, self)
            self.btn_quit.clicked.connect(self.request_quit)
            for b in (self.btn_play, self.btn_quit):
                b.setFocusPolicy(Qt.TabFocus)
            self.column = SongColumn(self)
        self._drop_cards()
        for k, lv in self.pl_courses:
            c = StageCard(k, self)
            c.set_state(k, True, lv, k == self.course)
            c.setFocusPolicy(Qt.TabFocus)
            c.clicked.connect(self.pick_course)
            c.show()
            self._pl_cards[k] = c
        self.column.set_entries(entries)
        self.btn_play.show()
        self.btn_quit.show()
        self.column.show()
        self.layout_parts()
        self.column.set_now(self.playlist[0] - 1)
        if self.hasFocus():
            self.btn_play.setFocus(Qt.OtherFocusReason)
        self._step_cards(0, jump=True)
        self.touch()

    def _drop_cards(self):
        for c in self._pl_cards.values():
            c.setParent(None)
            c.deleteLater()
        self._pl_cards = {}

    def _pad_items(self):
        """見た目の上から: コース・再生する・やめる。"""
        return ([self._pl_cards[k] for k, _l in self.pl_courses]
                + [self.btn_play, self.btn_quit])

    def _pad_key(self, ev):
        """太鼓のキー。札へ移ったらそのコースを選ぶ(難易度選択と同じ)。ボタンから
        札へ入るときは、いま選んでいるコースの札へ。札で叩いたら再生する。"""
        from neotja.player.pad_nav import is_pad_key, MOVE
        before = self.pad.current()
        if isinstance(before, StageCard) and is_pad_key(ev) and ev.key() not in MOVE:
            if not ev.isAutoRepeat():
                self.request_play()
            return True
        if not self.pad.key(ev):
            return False
        now = self.pad.current()
        if isinstance(now, StageCard) and now is not before:
            if isinstance(before, StageCard):
                self._choose(now.slot)
            elif self.course in self._pl_cards:
                self._pl_cards[self.course].setFocus(Qt.TabFocusReason)
        return True

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        if self.playlist is not None and self.btn_play is not None:
            self.btn_play.setFocus(Qt.OtherFocusReason)     # 開いたらすぐ叩ける

    def clear_playlist(self):
        """普段の曲名表示へ戻す(曲順やボタンを隠す)。"""
        self.stop_countdown()
        self._move.stop()
        self.playlist = None
        self._drop_cards()
        self.pl_courses = []
        if self.btn_play is not None:
            for w in (self.btn_play, self.btn_quit, self.column):
                w.hide()
        self.touch()

    def set_course(self, course, level):
        self.course = course
        self.level = level
        for k, c in self._pl_cards.items():
            c.selected = k == course
        if self.playlist is not None and self.column is not None:
            i = self.playlist[0] - 1
            if 0 <= i < len(self.column.rows):
                self.column.rows[i].set_course(course, level)
        self._start_move()
        self.touch()

    def _choose(self, key):
        levels = dict(self.pl_courses)
        if key not in levels or key == self.course:
            return False
        self.set_course(key, levels[key])
        self.course_changed.emit(key)
        return True

    def pick_course(self, key):
        if self._choose(key):
            self.sound_requested.emit("ka")

    def _step_course(self, d):
        keys = [k for k, _l in self.pl_courses]
        if not keys:
            return
        i = keys.index(self.course) if self.course in keys else 0
        j = max(0, min(len(keys) - 1, i + d))
        if j != i:
            self.pick_course(keys[j])

    # --- 札の伸び縮み(難易度選択と同じ動き) ---------------------------------
    def _start_move(self):
        if self._pl_cards and not self._move.isActive():
            self._last = time.perf_counter()
            self._move.start()

    def _tick_cards(self):
        now = time.perf_counter()
        self._step_cards(min(0.05, now - self._last))
        self._last = now

    def _step_cards(self, dt, jump=False):
        e = 0.0 if jump else math.exp(-18.0 * dt)
        busy = False
        for k, c in self._pl_cards.items():
            t = lit = 1.0 if k == self.course else 0.0
            if c.t == t and c.lit == lit:
                continue
            c.t, c.lit = t + (c.t - t) * e, lit + (c.lit - lit) * e
            if abs(c.t - t) < .004 and abs(c.lit - lit) < .004:
                c.t, c.lit = t, lit
            else:
                busy = True
            c.update()
        if not busy:
            self._move.stop()

    def request_play(self):
        if self.playlist is None:
            return
        self.stop_countdown()
        self.sound_requested.emit("don")
        self.play_requested.emit()

    def request_quit(self):
        if self.playlist is None:
            return
        self.stop_countdown()
        self.sound_requested.emit("back")
        self.quit_requested.emit()

    # --- 自動の待ち ---------------------------------------------------------
    def start_countdown(self, secs):
        """secs 秒たったら自分で「再生する」。「再生する」ならすぐ、やめるで取り消し。"""
        if self.playlist is None or self.btn_play is None:
            return
        self._countdown = (self.clock(), max(0.0, float(secs)))
        self._tick_countdown()
        if self._countdown is not None:
            self._cd_timer.start()

    def stop_countdown(self):
        self._countdown = None
        self._cd_timer.stop()
        if self.btn_play is not None:
            self.btn_play.set_countdown(None, 0)

    def countdown_left(self):
        """残りの秒。待っていなければ None。"""
        if self._countdown is None:
            return None
        t0, total = self._countdown
        return max(0.0, total - (self.clock() - t0))

    def _tick_countdown(self):
        import math
        left = self.countdown_left()
        if left is None:
            self._cd_timer.stop()
            return
        total = self._countdown[1]
        if left <= 0.0:
            self.request_play()
            return
        self.btn_play.set_countdown(left / total if total > 0 else 0.0, math.ceil(left))

    # ------------------------------------------------------------------
    def jacket_box(self):
        """ジャケットの四角(1920x1080 の数)。"""
        if self.playlist is None:
            return QRectF(110, 250, 580, 580)
        return QRectF(LEFT_X, 110, 520, 520) if self.pl_auto else QRectF(LEFT_X, 90, 400, 400)

    def jacket_rect(self):
        r = self.jacket_box()
        return self.map_rect(r.x(), r.y(), r.width(), r.height())

    def layout_parts(self):
        if self.playlist is None or self.btn_play is None:
            return
        s, ox, _oy = self.place()
        n = len(self._pl_cards)
        w = min(300.0, (LEFT_W - 16 * (n - 1)) / max(1, n))
        for i, (k, _lv) in enumerate(self.pl_courses):
            c = self._pl_cards[k]
            self.put(c, LEFT_X + i * (w + 16), CARD_Y, w, StageCard.HIGH * CARD_K)
            c.scale = s * CARD_K
        self.put(self.btn_play, LEFT_X, BTN_Y, 600, 92)
        self.put(self.btn_quit, LEFT_X + 620, BTN_Y, 310, 92)
        r = self.map_rect(PANEL_X + 40, 152, 740, 888)
        self.column.set_scale(s)
        self.column.setGeometry(r.toRect())

    def set_song(self, path, course, level):
        self.load_song(path)
        self.course = course
        self.level = level

    # 飛ばせない: 何を押されても受け流す(親へも渡さない)。
    # プレイリストの曲名表示だけ、太鼓のキー・Enter / Esc / ←→ を使う。
    def keyPressEvent(self, ev):
        if self.playlist is not None and self._pad_key(ev):
            ev.accept()
            return
        if self.playlist is not None and not ev.isAutoRepeat():
            k = ev.key()
            if k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                if self.pad.current() is self.btn_quit:
                    self.request_quit()
                else:
                    self.request_play()
            elif k == Qt.Key_Escape:
                self.request_quit()
            elif k in (Qt.Key_Left, Qt.Key_Right):
                self._step_course(-1 if k == Qt.Key_Left else 1)
        ev.accept()

    def keyReleaseEvent(self, ev):
        ev.accept()

    def mousePressEvent(self, ev):
        ev.accept()

    def mouseReleaseEvent(self, ev):
        ev.accept()

    def mouseDoubleClickEvent(self, ev):
        ev.accept()

    def wheelEvent(self, ev):
        ev.accept()

    # ------------------------------------------------------------------
    # --- 出てくる動き -------------------------------------------------------
    def hold_open(self):
        """まだ何も出ていない画面にする(この画面へ替えるあいだ)。"""
        self._open_timer.stop()
        self._layers = {}
        self._open = 0.0
        self.touch()

    def start_open(self):
        if self._open is not None:
            self._open_t0 = time.perf_counter()
            self._open_timer.start(look.tick_ms(self))

    def _tick_open(self):
        self.step_open(time.perf_counter() - self._open_t0)

    def step_open(self, t):
        if t < OPEN_SEC and self._open is not None:
            self._open = t
            self.update()
            return
        self._open_timer.stop()
        key, pm = self._still
        if self._open is not None and key is not None and key[-1]:
            # 止まった絵は、いまの絵の部品から作る(字を描き直すと重い)。
            self._open = OPEN_SEC
            q = QPainter(pm)
            self.paint_moving(q, key[3] or key[4] is not None)
            q.end()
            self._still = (key[:-1] + (False,), pm)
        self._open, self._layers = None, {}
        self.update()

    def moving(self):
        return self._open is not None and self.playlist is None

    def _layer(self, name, r, draw):
        """中身を1枚の絵にしておく(縁取りの字は毎コマ描くと重い)。"""
        pm = self._layers.get(name)
        if pm is None:
            k = self.place()[0] * self.devicePixelRatioF()
            pm = QPixmap(max(1, math.ceil(r.width() * k)), max(1, math.ceil(r.height() * k)))
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            q.scale(k, k)
            q.translate(-r.topLeft())
            draw(q)
            q.end()
            self._layers[name] = pm
        return pm

    def paint_moving(self, p, over):
        t, full = self._open, self.full()
        u = {k: max(0.0, min(1.0, (t - a) / b)) for k, (a, b) in OPEN.items()}
        s, ox, oy = self.place()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.translate(ox, oy)
        p.scale(s, s)
        # 線が左から走り、2本に分かれて帯が開く。
        edge = QColor(COURSE_COLOR.get(self.course, "#888888"))
        v = reveal.out(u["band"])
        wide = full.width() * reveal.out(u["line"])
        if v > 0:
            p.fillRect(QRectF(full.x(), 540 - 240 * v, full.width(), 480 * v),
                       QColor(22, 22, 23, 238) if over else QColor(44, 44, 45))
        for y in (535 - 235 * v, 535 + 235 * v):
            p.fillRect(QRectF(full.x(), y, wide, 10), edge)
        for name, r, draw, dx in (
                ("jacket", self.jacket_box().adjusted(-4, -4, 4, 4),
                 lambda q: paint_jacket(q, self._jacket, self.jacket_box(), 60), -160),
                ("title", QRectF(730, 312, 1190, 300), self._paint_title, 140),
                ("course", QRectF(730, 620, 1190, 140), self._paint_course, 0)):
            pm = self._layer(name, r, draw)
            if u[name] <= 0:
                continue
            p.save()
            if dx:
                p.setOpacity(min(1.0, u[name] * 1.8))
                p.translate(dx * (1 - reveal.out(u[name])), 0)
                p.drawPixmap(r, pm, QRectF(pm.rect()))
            else:
                reveal.pop(p, 1000, 690, u[name],
                           lambda: p.drawPixmap(r, pm, QRectF(pm.rect())), .35)
            p.restore()

    def paint_still(self, p, over):
        if self.moving():
            return
        if self.playlist is None:
            self._paint_card(p, over)
        else:
            self._paint_playlist(p, over)

    def _paint_card(self, p, over):
        """普段の曲名表示: 横いっぱいの帯に、ジャケットと曲名。"""
        full = self.full()
        edge = QColor(COURSE_COLOR.get(self.course, "#888888"))
        p.fillRect(QRectF(full.x(), 300, full.width(), 480),
                   QColor(22, 22, 23, 238) if over else QColor(44, 44, 45))
        for y in (300, 770):
            p.fillRect(QRectF(full.x(), y, full.width(), 10), edge)
        paint_jacket(p, self._jacket, self.jacket_box(), 60)
        self._paint_title(p)
        self._paint_course(p)
        if self.counter:
            look.text_at(p, 1810, 250, "%d / %d" % tuple(self.counter), 54,
                         QColor(240, 240, 241), right=True)

    def _paint_title(self, p):
        look.draw_head(p, 760, 460, self.title, self.subtitle, 1)

    def _paint_course(self, p):
        x = paint_course(p, 756, 690, self.course, self.level) + 6
        paint_option_icons(p, x, 690, self.icons, 60)

    def _paint_playlist(self, p, over):
        """連続再生: 左に曲、右に曲順の板。"""
        full = self.full()
        p.fillRect(QRectF(PANEL_X, full.y(), full.right() - PANEL_X, full.height()),
                   QColor(28, 28, 29, 235) if over else QColor(38, 38, 39))
        ink = QColor(240, 240, 241)
        tw = look.text_at(p, 1870, 76, "%d / %d" % self.playlist, 54, ink, right=True)
        room = 700 - tw
        px, lines = look.fit_text(self.pl_title, look.song_font, 42, room, 92, keep=.8)
        look.draw_lines(p, 1130, 76 - len(lines) * px * look.LINE / 2, lines, px, look.song_font, ink)
        p.fillRect(QRectF(1130, 124, 740, 2), QColor(90, 90, 91))
        r = self.jacket_box()
        paint_jacket(p, self._jacket, r)
        if self.pl_auto:
            look.draw_song(p, LEFT_X, 758, LEFT_W, 210, self.title, self.subtitle, 96, 36, 1)
            paint_course(p, r.right() + 30, r.bottom() - 46, self.course, self.level)
        else:
            x = r.right() + 40
            look.draw_song(p, x, 230, LEFT_X + LEFT_W - x, 270, self.title, self.subtitle, 96, 36, 1)
            paint_course(p, x, r.bottom() - 46, self.course, self.level)
