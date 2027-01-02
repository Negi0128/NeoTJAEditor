"""段位の成績の画面。1枚目 = 曲ごと、2枚目 = 合計と条件(並びは AC、色は成績の画面と同じ黒)。

1920x1080 の数で描く。棒と数の絵は演奏画面(dan_board)と同じもの。
"""
import time

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtWidgets import QWidget

from neotja.player import look, reveal
from neotja.player.dan_board import FAIL, GOLD, DanBoard, _ink, _solid, _text
from neotja.player.dan_view import (ORDER, _order, _round, _whole, paint_caption,
                                    paint_nameplate, paint_plate, paint_seal)
from neotja.player.difficulty import (FALLBACK_MARK, FlatButton, course_mark,
                                      outlined_path, title_font)
from neotja.player.results import LABELS, _kantei, _label_pm

#: 1枚目の板・2枚目の板(下にボタンが入る)・左の札。
SONGS = QRectF(390, 156, 1500, 853)
TOTAL = QRectF(390, 156, 1500, 777)
#: 2枚目の中身は、AC の画面(1333x747)で測った数で描いて、板の大きさへ伸ばす(横だけ 113 広い)。
AC = QRectF(242, 70, 1154, 598)
PLATE = QRectF(87.5, 156, 225, 513)
CARD, CELL, DARK = QColor(54, 54, 55), QColor(38, 38, 39), QColor(24, 24, 25)


def _label(p, i, x, cy, k):
    """「良」「可」などの字。i は LABELS の番目、5 は「叩けた数」。"""
    pm = _label_pm(i) if i < len(LABELS) else None
    if pm is not None:
        w, h = pm.width() * k, pm.height() * k
        p.drawPixmap(QRectF(x, cy - h / 2, w, h), pm, QRectF(pm.rect()))
    elif i < len(LABELS):
        _kantei(p, x, cy, LABELS[i][1], 22 * k, 4.5 * k, LABELS[i][2])
    else:
        _kantei(p, x, cy, "叩けた数", 20.5 * k, 4.2 * k, "#8ddc4e")


def paint_left(p, dan, plate, nameplate):
    """左の札(plate は利用者が選んだ絵と、その透けていない所。無ければ自前)と名札。"""
    if plate is not None:
        pm, box = plate
        k = min(PLATE.width() / box.width(), PLATE.height() / box.height())
        c, b = PLATE.center(), box.center()
        p.drawPixmap(QRectF(c.x() - b.x() * k, PLATE.y() - box.y() * k, pm.width() * k,
                            pm.height() * k), pm, QRectF(pm.rect()))
    else:
        paint_plate(p, PLATE, dan.title)
    p.save()
    p.translate(-20, SONGS.bottom() - 1050)
    paint_nameplate(p, nameplate)
    p.restore()


def paint_mark(p, seal, art, k=1.0):
    """合格・不合格の印。k は大きさ(押す動きのあいだ 1 より大きい)。"""
    p.save()
    p.translate(200, 620)
    p.scale(k, k)
    p.translate(-200, -620)
    fail = art.get("failed")
    if seal[0]:
        paint_seal(p, 202, 608, 510, seal, art.get("seals"))
    elif fail is not None:
        w, h = 360, 360 * fail.height() / fail.width()
        p.drawPixmap(QRectF(200 - w / 2, 664 - h / 2, w, h), fail, QRectF(fail.rect()))
    else:
        _kantei(p, 200, 664, "不合格", 100, 18, "#35a8f0", .5)
    p.restore()


def song_cards(dan):
    """1枚目の、曲ごとの板。"""
    r, n, gap = SONGS, max(3, len(dan.songs)), 18
    high = (r.height() - 56 - gap * (n - 1)) / n
    return [QRectF(r.x() + 20, r.y() + 28 + i * (high + gap), r.width() - 40, high)
            for i in range(len(dan.songs))]


def paint_numbers(p, dan, songs, t=1e9):
    """1枚目の、曲ごとの数だけ。t は始めてからの秒(省くと全部出終わった絵)。"""
    for i, (got, c) in enumerate(zip(songs, song_cards(dan))):
        k = c.height() / 285
        for j, (key, b) in enumerate(_cells(c)):
            u = (t - FIRST - EVERY * i - STEP * j) / POP
            if u <= 0:
                continue
            text, x, cy = "{:,}".format(got[key]), b.right() - 20, b.center().y()
            half = QFontMetricsF(title_font(46 * k)).horizontalAdvance(text) / 2
            reveal.pop(p, x - half, cy, u, lambda: _kantei(p, x, cy, text, 46 * k, 9 * k, align=1))


def _cells(c):
    k, x0 = c.height() / 285, c.x() + 142
    w = (c.right() - 24 - x0 - 3 * 14) / 4
    return [(key, QRectF(x0 + j * (w + 14), c.y() + 178 * k, w, 68 * k))
            for j, key in enumerate(("good", "ok", "bad", "rolls"))]


def paint_songs(p, dan, songs):
    """1枚目の中身(数は paint_numbers)。songs は叩いていない曲のぶん短いまま。"""
    for i, (s, c) in enumerate(zip(dan.songs, song_cards(dan))):
        k = c.height() / 285
        _round(p, c, CARD, 18)
        cy = c.y() + 82 * k
        _order(p, c.x() + 78, cy, i, 44 * k)
        mark, mx = course_mark(s.course), c.x() + 186
        m = QRectF(mx - 36 * k, cy - 54 * k, 72 * k, 72 * k)
        if mark is not None:
            p.drawPixmap(m, mark, QRectF(mark.rect()))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(FALLBACK_MARK.get(s.course, "#e6248c")))
            p.drawEllipse(m.adjusted(5, 5, -5, -5))
        if s.level is not None:
            _kantei(p, mx, cy + 36 * k, "★%d" % s.level, 30 * k, 5.5 * k, align=.5)
        got = songs[i] if i < len(songs) else None
        look.draw_song(p, c.x() + 262, cy, c.width() - 300, 104 * k,
                       "？？？" if got is None else s.title, "", 58 * k, 22, 1., 1.5)
        for j, (_key, b) in enumerate(_cells(c)):
            _round(p, b, CELL, 12)
            _label(p, j, b.x() + 18, b.center().y(), 1.7 * k)
            if got is None:
                _kantei(p, b.right() - 20, b.center().y(), "－", 46 * k, 9 * k, align=1)


def _bar(p, board, r, row, now, move, grow):
    """条件の棒。row が None なら叩いていない曲。move は動くほう(色と数)を描く番。"""
    k = r.height() / 62
    b = r.adjusted(4, 4, -4, -4)
    inner = QPainterPath()
    inner.addRoundedRect(b, 8 * k, 8 * k)
    if not move:
        _round(p, r, QColor("#0c0c0d"), 11 * k)
        p.fillPath(inner, QColor(68, 68, 70))
        if row is None:
            _kantei(p, b.x() + 16, b.center().y(), "－", 40 * k, 8 * k, "#a8a8a8")
        return
    if row is None:
        return
    value, ratio, grade = row.shown()
    if grade == FAIL:
        if grow >= 1:
            _text(p, b.center().x(), b.center().y(), "達成失敗", 42 * k, 9 * k, "#ff3324", .5)
        return
    p.save()
    p.setClipPath(inner)
    board._fill(p, b.x(), b.y(), b.width(), b.height(), ratio * grow, grade, now)
    p.restore()
    # 数は AC と同じで、棒の左上から少しはみ出す。
    board._count(p, round(value * grow), b.x() + (10 if k > .8 else 4), b.y() - 9.5 * k,
                 b.width() - 12, "Number", 47 * k, 58 * k, 37 * k, grade == GOLD)


def _percent(p, x, cy, text, grade):
    """魂ゲージの割合の字。金合格に届いたら、棒の数と同じ黄から赤の色。"""
    px, edge = 37, 7.5
    if grade != GOLD:
        _text(p, x, cy, text, px, edge, "#ffffff" if grade else "#ff5a4a")
        return

    def paint(q):
        f = title_font(px)
        fm = QFontMetricsF(f)
        path = outlined_path(text, f, x, cy + (fm.ascent() - fm.descent()) / 2)
        box = path.boundingRect()
        g = QLinearGradient(0, box.top(), 0, box.bottom())
        for at, c in ((0, "#fff200"), (.35, "#ffc814"), (.7, "#ff6a3c"), (1, "#f5367a")):
            g.setColorAt(at, QColor(c))
        q.strokePath(path, QPen(QColor(0, 0, 0), edge, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        q.fillPath(path, g)
    _ink(p, ("dan-gold", text), QRectF(x - 10, cy - 46, 190, 92), paint)


def _head(p, cx, cy, w, song=None):
    """丸と、右へ薄れていく色の帯。"""
    rad = 19
    color = QColor("#ffcf4a" if song is None else ORDER[song % 3][1])
    g = QLinearGradient(cx, 0, cx + w, 0)
    color.setAlpha(100)
    g.setColorAt(0, color)
    color.setAlpha(0)
    g.setColorAt(1, color)
    _round(p, QRectF(cx - rad, cy - rad, w + rad, rad * 2), g, rad)
    if song is None:
        _whole(p, cx, cy, rad)
    else:
        _order(p, cx, cy, song, rad)


def _gauge(p, board, y, percent, red, grade, soul, now, move, grow):
    """魂ゲージの行の中身。50 本の目盛りと、合格の線。y は行の上。"""
    top, x, w, h = y + 50, 388, 825, 23
    if not move:
        _head(p, 310, y + 62, 50)
        _round(p, QRectF(360, y + 45, 985, 33), QColor(0, 0, 0), 5)
        p.fillRect(QRectF(x, top, w, h), QColor("#3a0d08"))
        return
    fill, done = (int(percent * grow) // 2) / 50, grow >= 1
    if grade == GOLD and percent >= 100 and board.rainbow:
        board._fill(p, x, top, w, h, fill, GOLD, now)
    else:
        p.fillRect(QRectF(x, top, w * fill, h), QColor("#ffd83a" if grade else "#ff5a3c"))
    for i in range(1, 50):
        p.fillRect(QRectF(x + w * i / 50 - 1.5, top, 3, h), QColor(20, 6, 4, 120))
    mark = x + w * red / 100
    p.fillRect(QRectF(mark - 1, top - 3, 9, h + 6), QColor("#ffffff"))
    fire, text = soul
    sx, cy, lit = 1265, y + 53, grade if done else 0
    if lit and fire is not None:
        p.drawPixmap(QRectF(sx - 118, cy - 104, 240, 209.6), fire,
                     QRectF(int(now * 15) % 8 * 150, 0, 150, 131))
    if text is not None:            # 灰・白・金
        p.drawPixmap(QRectF(sx - 27, cy - 27, 54, 54), text, QRectF(37 * lit, 0, 37, 37))
    else:
        _text(p, sx, cy, "魂", 46, 7, ("#8c8c8c", "#ffffff", "#fff3b0")[lit], .5)
    _percent(p, 540, y + 23, "%d%%" % int(percent * grow), grade if done else 1)
    _text(p, mark + 45, y + 80, "%d%%以上" % red, 18, 4, align=1)


_BOXES = ((658, 320, (0, 1, 2)), (989, 372, (3, 4, 5)))
NAMES = ("good", "ok", "bad", "rolls", "max_combo", "hits")


def _numbers(p, result, t=None):
    """上の段。スコアと、数の表(3行ずつ)。t が None なら地だけ、数なら t 秒のときの数。"""
    if t is None:
        _round(p, QRectF(277, 88, 370, 98), DARK, 10)
        for bx, bw, keys in _BOXES:
            box = QPainterPath()
            box.addRoundedRect(QRectF(bx, 88, bw, 129), 10, 10)
            p.save()
            p.setClipPath(box)
            for i, key in enumerate(keys):
                p.fillRect(QRectF(bx, 88 + i * 43, bw, 43),
                           QColor(62, 62, 63) if i % 2 == 0 else QColor(50, 50, 51))
                _label(p, key, bx + 9, 110 + i * 43, 1.05)
            p.restore()
        return
    for bx, bw, keys in _BOXES:
        for i, key in enumerate(keys):
            u = (t - COUNT_AT - COUNT * key) / POP
            if u > 0:
                text, x, cy = "{:,}".format(result[NAMES[key]]), bx + bw - 11, 109.5 + i * 43
                half = QFontMetricsF(title_font(29)).horizontalAdvance(text) / 2
                reveal.pop(p, x - half, cy, u, lambda: _kantei(p, x, cy, text, 29, 6, align=1))
    u = (t - SCORE_AT) / ROLL
    if u > 0:
        text, cy = "{:,}".format(result["score"]), 151 if result["new"] else 137
        x = 462 - QFontMetricsF(title_font(48)).horizontalAdvance(text) / 2
        shown = reveal.rolling(text, u, int(u * 12))
        v = 1.0 if u < 1 else min(1.0, .3 + (t - SCORE_AT - ROLL) / .18 * .7)
        reveal.pop(p, 462, cy, v, lambda: _kantei(p, x, cy, shown, 48, 9.5), .3)
    u = reveal.out((t - BEST_AT) / .4)
    if result["new"] and u > 0:
        p.save()
        p.setClipRect(QRectF(277, 88, 370 * u, 29))
        _round(p, QRectF(277, 88, 370, 29), look.SELECT, 10)
        p.fillRect(QRectF(277, 103, 370, 14), look.SELECT)
        gain = "" if result["best_score"] is None else "+{:,}".format(result["score"] - result["best_score"])
        _kantei(p, 289 if gain else 462, 102.5, "ベストスコア更新", 18, 0, "#121213",
                0 if gain else .5)
        _kantei(p, 635, 102.5, gain, 18, 0, "#121213", 1)
        p.restore()


def _to_ac(p):
    """AC の画面の数で描けるようにする。"""
    p.translate(TOTAL.topLeft())
    p.scale(TOTAL.height() / AC.height(), TOTAL.height() / AC.height())
    p.translate(-AC.topLeft())


def paint_counts(p, result, t=1e9):
    """2枚目の上の段の数(t は2枚目に替わってからの秒)。"""
    p.save()
    _to_ac(p)
    _numbers(p, result, t)
    p.restore()


def paint_total(p, dan, board, result, soul=(None, None), now=0.0, move=False, grow=1.0):
    """2枚目。result: score・best_score(前の自己ベスト。無ければ None)・new(更新したか)・
    good ok bad rolls max_combo hits、gauge = (割合, 判定)、
    rows = 条件ごとの [Row か None](曲ごとの条件は曲の数だけ)。

    止まっているぶんは1回だけ描けばよいように、動くぶん(move)と分けて描く。
    grow は棒の伸び(0〜1)。"""
    if not move:
        _round(p, TOTAL, look.PLANE, 18)
        paint_caption(p, dan.caption, *CAPTION)
    p.save()
    _to_ac(p)
    if not move:
        _numbers(p, result)

    # 魂ゲージと条件。4行より多いときだけ、入るように縦横とも縮める。
    rows = 1 + len(dan.exams)
    if rows > 4:
        k = 416 / (rows * 104)
        p.translate(819, 234)
        p.scale(k, k)
        p.translate(-819, -234)
    for j in range(rows):
        y = 234 + j * 104
        e = dan.exams[j - 1] if j else None
        if not move:
            _round(p, QRectF(277, y, 1084, 98), CARD, 10)
            _round(p, QRectF(277, y - 1, 256, 29), QColor(104, 104, 106), 14.5)
            _kantei(p, 405, y + 13.5, e.name if j else "魂ゲージ", 20, 4, align=.5)
        if not j:
            _gauge(p, board, y, result["gauge"][0], dan.gauge[0], result["gauge"][1], soul, now,
                   move, grow)
            continue
        unit, got = "未満" if e.less else "以上", result["rows"][j - 1]
        if not e.per_song:
            if not move:
                _head(p, 310, y + 63, 100)
                _kantei(p, 529, y + 65, "{:,}{}".format(e.limit()[0], unit), 27, 5.5, align=1)
            _bar(p, board, QRectF(552, y + 21, 794, 64), got[0], now, move, grow)
            continue
        step = 1084 / max(1, len(e.limits))
        for i, lim in enumerate(e.limits):
            x = 277 + i * step
            if not move:
                _head(p, x + 33, y + 61, 50, i)
            _bar(p, board, QRectF(x + 83, y + 39, step - 97, 44), got[i], now, move, grow)
            if move:                # 棒の上に重なる
                _text(p, x + step - 18, y + 85, "{:,}{}".format(lim[0], unit), 18, 4, align=1)
    p.restore()


#: 段位の題のブロックの右の端と、真ん中の高さ(パネルの右上に重なる)。
CAPTION = 1868, 151
#: 1枚目: 最初の曲の数が出る時刻・次の曲までの間・曲の中の次の数までの間・出てくる長さ。
FIRST, EVERY, STEP, POP = 0.6, 2.0, 0.14, 0.22
#: 1曲の数が出そろうまで。
SONG = STEP * 3 + POP
#: 出そろってから、この間の入力は受けない(続けて叩いた面で先へ進まないように)。
REST = 0.35
#: 2枚目: 1枚目から溶けて替わる長さ・棒が伸び始める時刻と長さ(ゲージの音は 1.2 秒で
#: 「ドン」)・印の音・音から印が押されるまで。
TURN, GROW_AT, GROW, SEAL_AT, LAND = 0.4, 1.75, 1.2, 3.35, 0.2
STAMP = 0.14
#: 2枚目の上の段: 数の始まりと間・スコアが回り始める時刻と長さ・更新の帯・印の光の長さ。
COUNT_AT, COUNT, SCORE_AT, ROLL, BEST_AT, GLOW = 0.45, 0.1, 1.05, 0.45, 1.6, 0.8


def song_cues(n):
    """1枚目の音 [(秒, 種類)]。録画も同じものを使う。"""
    return [(FIRST + EVERY * i + STEP * j, "pom") for i in range(n) for j in range(4)]


def total_cues(seal):
    """2枚目の音。"""
    return ([(COUNT_AT + COUNT * i, "pom") for i in range(6)]
            + [(SCORE_AT + ROLL, "pom"), (GROW_AT, "gauge"),
               (SEAL_AT, ("dan_fail", "dan_red", "dan_gold")[seal])])


class _Veil(QWidget):
    """1枚目の絵。上にかぶせて薄くしていき、2枚目へ溶けるように替える。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.pixmap, self.rate = None, 0.0
        self.hide()

    def cover(self, pixmap):
        self.pixmap, self.rate = pixmap, 1.0
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()

    def fade(self, rate):
        self.rate = rate
        if rate <= 0:
            self.pixmap = None
            self.hide()
        self.update()

    def paintEvent(self, _ev):
        if self.pixmap is not None:
            p = QPainter(self)
            p.setOpacity(self.rate)
            p.drawPixmap(0, 0, self.pixmap)


class DanResultPage(QWidget):
    """段位の成績。1枚目 → F・J → 2枚目 → ボタン。"""
    #: 時計(録画では、仮の時計に差し替える)。
    _clock = staticmethod(time.perf_counter)


    sound_requested = Signal(str)
    retry_requested = Signal()
    back_requested = Signal()

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg, self.dan = cfg, None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.result, self._plate, self._nameplate, self._art = {}, None, None, {}
        self._board, self._soul = None, (None, None)
        #: 0 = 曲ごと、1 = 合計。
        self.page = 0
        self._t0, self._started = 0.0, False
        #: まだ鳴らしていない音 [(秒, 種類)]。
        self._cues = []
        self._layers = {}
        self.btn_retry, self.btn_back = FlatButton("もう一度"), FlatButton("段位選択へ")
        for b in (self.btn_retry, self.btn_back):
            b.setParent(self)
            b.installEventFilter(self)
            b.hide()
        self._veil = _Veil(self)
        self.btn_retry.clicked.connect(self._retry)
        self.btn_back.clicked.connect(self._back)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    def set_result(self, dan, plate, result):
        """出す成績。数の中身は dan_play.DanStage.result。"""
        from neotja.player.dan_play import load_art
        from neotja.player.results import _skin_pm, nameplate_pixmap
        self.dan, self.result = dan, result
        im = QImage(plate) if plate else QImage()
        self._plate = None if im.isNull() else (QPixmap.fromImage(im), _solid(im))
        self._nameplate = nameplate_pixmap(self.cfg)
        self._board = DanBoard(load_art())
        self._soul = _skin_pm("Result_Soul_Fire.png"), _skin_pm("Result_Soul_Text.png")
        self._art = {"seals": _skin_pm("Result_DanRank.png"),
                     "failed": _skin_pm("Result_DanFailed.png")}
        self.page, self._started, self._cues = 0, False, []
        self._veil.fade(0)
        self._layers = {}
        self._timer.stop()
        for b in (self.btn_retry, self.btn_back):
            b.hide()
        self.update()

    def start(self):
        """画面が明けた。数を1曲ずつ出す。"""
        self._started, self._t0 = True, self._clock()
        self._cues = song_cues(len(self.result["songs"]))
        self._timer.start(8)
        self.update()

    def _now(self):
        return self._clock() - self._t0 if self._started else 0.0

    def _length(self):
        """いまのページの動きが終わる時刻。"""
        if self.page:
            return SEAL_AT + LAND + STAMP
        return FIRST + EVERY * (len(self.result["songs"]) - 1) + SONG

    def moving(self):
        return self._now() < self._length()

    def next_page(self):
        """合計のページへ。"""
        self._veil.cover(self.grab())
        self.page, self._t0 = 1, self._clock()
        self._cues = total_cues(self.result["seal"][0])
        for b in (self.btn_retry, self.btn_back):
            b.show()
        self.btn_retry.setFocus(Qt.OtherFocusReason)
        self._timer.start(8)
        self.update()

    def finish(self):
        """残りの動きをとばす。"""
        self._t0 = min(self._t0, self._clock() - self._length())
        if self._cues:                  # 残りの音は、最後の1つだけ
            self.sound_requested.emit(self._cues[-1][1])
            self._cues = []
        self.update()

    def _tick(self):
        now = self._now()
        while self._cues and self._cues[0][0] <= now:
            self.sound_requested.emit(self._cues.pop(0)[1])
        if not self._veil.isHidden():           # 録画では画面に出ていない
            self._veil.fade(1 - self._now() / TURN)
        if not self.moving():
            if not self.page:
                self._timer.stop()
            elif now > self._length() + GLOW and self._timer.interval() < 30:
                self._timer.start(33)       # あとは虹と炎だけ
        self.update()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._timer.stop()

    def _retry(self):
        self.sound_requested.emit("don")
        self.retry_requested.emit()

    def _back(self):
        self.sound_requested.emit("back")
        self.back_requested.emit()

    # --- 操作 ------------------------------------------------------------
    def eventFilter(self, obj, ev):
        return ev.type() == ev.Type.KeyPress and self._key(ev)

    def keyPressEvent(self, ev):
        if not self._key(ev):
            super().keyPressEvent(ev)

    def focusNextPrevChild(self, _nxt):
        return False

    def _key(self, ev):
        k = ev.key()
        if not self._started or ev.isAutoRepeat():
            return k != Qt.Key_F1
        if k == Qt.Key_Escape:
            self._back()
        elif k in (Qt.Key_F, Qt.Key_J, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.decide()
        elif k in (Qt.Key_D, Qt.Key_K, Qt.Key_Left, Qt.Key_Right, Qt.Key_Tab, Qt.Key_Backtab):
            if self.page:
                (self.btn_back if self.btn_retry.hasFocus() else self.btn_retry).setFocus()
                self.sound_requested.emit("ka")
        else:
            return False
        return True

    def decide(self):
        """F・J。動いているあいだは残りを出すだけ。"""
        if self.moving():
            self.finish()
        elif self._now() < self._length() + REST:
            return
        elif not self.page:
            self.sound_requested.emit("don")
            self.next_page()
        else:
            (self._back if self.btn_back.hasFocus() else self._retry)()

    def mousePressEvent(self, ev):
        if self._started and ev.button() == Qt.LeftButton and (not self.page or self.moving()):
            self.decide()

    # --- 描く ------------------------------------------------------------
    def _place(self):
        s = max(0.3, min(self.width() / 1920.0, self.height() / float(1080 - look.BAND_H)))
        return s, (self.width() - 1920 * s) / 2, -look.BAND_H * s

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._layers = {}
        self._veil.fade(0)
        s, ox, oy = self._place()
        w = (TOTAL.width() - 18) / 2
        for i, b in enumerate((self.btn_retry, self.btn_back)):
            b.scale = s
            b.setGeometry(QRectF(ox + (TOTAL.x() + i * (w + 18)) * s, oy + 951 * s, w * s,
                                 58 * s).toRect())

    def _layer(self, key, paint, fill=Qt.transparent):
        pm = self._layers.get(key)
        if pm is None:
            s, ox, oy = self._place()
            dpr = self.devicePixelRatioF()
            pm = QPixmap(int(self.width() * dpr + .5), int(self.height() * dpr + .5))
            pm.setDevicePixelRatio(dpr)
            pm.fill(fill)
            p = QPainter(pm)
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            p.translate(ox, oy)
            p.scale(s, s)
            paint(p)
            p.end()
            self._layers[key] = pm
        return pm

    def _paint_numbers(self, p, t):
        if not self._started:
            return
        songs = self.result["songs"]
        done = sum(t >= FIRST + EVERY * i + SONG for i in range(len(songs)))
        # 出そろった曲は絵にしておく。
        p.drawPixmap(0, 0, self._layer(("numbers", done), lambda q: paint_numbers(
            q, self.dan, songs[:done])))
        if done < len(songs):
            s, ox, oy = self._place()
            p.save()
            p.translate(ox, oy)
            p.scale(s, s)
            c = song_cards(self.dan)[done]
            p.setClipRect(c)
            paint_numbers(p, self.dan, songs, t)
            p.restore()

    def paintEvent(self, _ev):
        look.own_all(self)
        p = QPainter(self)
        if self.dan is None:
            p.fillRect(self.rect(), look.BASE)
            return
        s, ox, oy = self._place()
        t = self._now()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)

        def base(q):
            paint_left(q, self.dan, self._plate, self._nameplate)
            if not self.page:
                _round(q, SONGS, look.PLANE, 18)
                paint_songs(q, self.dan, self.result["songs"])
                paint_caption(q, self.dan.caption, *CAPTION)
        p.drawPixmap(0, 0, self._layer(("base", self.page), base, look.BASE))
        if not self.page:
            self._paint_numbers(p, t)
            return
        p.drawPixmap(0, 0, self._layer("total", lambda q: paint_total(
            q, self.dan, self._board, self.result)))
        counted = t >= BEST_AT + .4
        if counted:
            p.drawPixmap(0, 0, self._layer("counts", lambda q: paint_counts(q, self.result)))
        p.translate(ox, oy)
        p.scale(s, s)
        if not counted:
            paint_counts(p, self.result, t)
        u = max(0.0, min(1.0, (t - GROW_AT) / GROW))
        paint_total(p, self.dan, self._board, self.result, self._soul, t, True, 1 - (1 - u) ** 2)
        u = (t - SEAL_AT - LAND) / STAMP + 1        # 音の山で押し終わる
        if u > 0:
            u = min(1.0, u)
            p.setOpacity(u)
            paint_mark(p, self.result["seal"], self._art, 1 + 1.3 * (1 - u) ** 2)
            p.setOpacity(1.0)
            grade = self.result["seal"][0]
            if grade:
                reveal.burst(p, 200, 620, 150, (t - SEAL_AT - LAND) / GLOW,
                             ("", "#ff5a3c", "#ffd45a")[grade], 12 + 10 * (grade == 2))
        p.end()
