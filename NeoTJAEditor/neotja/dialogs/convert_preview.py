"""変換の窓(ハイスピ変換など)の中で、譜面を音なしで繰り返し流す小さなレーン。

ゲーム画面と同じ ChartPreviewWidget に描かせるので、音符の絵・スクロールの
速さ・小節線の見え方は本番と同じになる。変換する範囲とその前後だけの小さな
譜面を組み立てて渡すため、長い譜面でも数字を1つ打つたびに作り直せる。
"""
import re
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

_CMD = re.compile(r"^\s*#\s*([A-Za-z]+)\s*(.*)$")
#: ここを越えて前後の譜面を拾わない(コースや分岐の切れ目)。
_WALLS = {"START", "END", "BRANCHSTART", "BRANCHEND", "SECTION",
          "N", "E", "M", "LEVELHOLD"}
#: 前後の譜面を拾う行数の上限。ストロボのように1行が一瞬の譜面で延びすぎない。
_CONTEXT_LINES = 400


def _name(line):
    m = _CMD.match(line)
    return m.group(1).upper() if m else None


def _commas(lines):
    return sum(1 for s in lines
               if not s.lstrip().startswith("#") and "," in s.split("//")[0])


def _inner(lines):
    """分岐の行を除く(小さな譜面の中では対になる行が無いため)。"""
    return [s for s in lines if _name(s) not in _WALLS]


class PreviewContext:
    """範囲の前後の譜面と、そこで効いている値。"""

    def __init__(self, before="", after="", bpm=120.0, meter=(4, 4),
                 scroll=None, bar_line=True):
        self.before = before.split("\n") if before else []
        self.after = after.split("\n") if after else []
        self.bpm = float(bpm or 120.0)
        self.meter = tuple(meter or (4, 4))
        self.scroll = 1.0 if scroll is None else float(scroll)
        self.bar_line = bool(bar_line)

    @classmethod
    def from_text(cls, text, start, end, state_at):
        """本文 text の start〜end(文字の位置)の前後を拾う。

        state_at(pos) は pos の手前で効いている (BPM, 拍子, スクロール)。
        """
        head = text[:start].split("\n")
        k = len(head)
        commas = 0
        while k > 0 and len(head) - k < _CONTEXT_LINES:
            if _name(head[k - 1]) in _WALLS or ":" in head[k - 1].split("//")[0]:
                break
            if "," in head[k - 1].split("//")[0] \
                    and not head[k - 1].lstrip().startswith("#"):
                # カンマの行は、その小節の終わり。2つ目に着いたら1小節ぶん。
                commas += 1
                if commas > 2:
                    break
            k -= 1
        before = "\n".join(head[k:])
        pos = start - len(before)
        tail = []
        commas = 0
        for s in text[end:].split("\n")[:_CONTEXT_LINES]:
            if _name(s) in _WALLS:
                break
            tail.append(s)
            commas += _commas([s])
            if commas >= 4:
                break
        bar = True
        for m in re.finditer(r"(?im)^\s*#(BARLINEON|BARLINEOFF|START)\b",
                             text[:pos]):
            bar = m.group(1).upper() != "BARLINEOFF"
        bpm, meter, scroll = state_at(pos)
        return cls(before, "\n".join(tail), bpm, meter, scroll, bar)

    def build(self, analyzer, body):
        """(preview_data, 本文 body の頭の時刻, 終わりの時刻)。"""
        before, mid, after = (_inner(self.before), _inner(body.split("\n")),
                              _inner(self.after))
        # 前が空でも音符が右から流れてくるよう、必ず1小節の空きを置く。
        pre = ["#MEASURE 4/4", "#BARLINEOFF", ",",
               "#MEASURE %g/%g" % self.meter, "#SCROLL %.6f" % self.scroll]
        if self.bar_line:
            pre.append("#BARLINEON")
        text = "\n".join(
            ["TITLE:preview", "BPM:%.6f" % self.bpm, "OFFSET:0",
             "COURSE:Oni", "LEVEL:1", "BALLOON:" + ",".join(["5"] * 200),
             "#START"] + pre + before + mid + after + [",", "#END", ""])
        data = analyzer.build_preview_timeline(text, course_key="Oni")
        bars = [b[0] for b in data["bar_times"]]

        def at(n):
            return float(bars[max(0, min(len(bars) - 1, n))]) if bars else 0.0
        n0 = 1 + _commas(before)
        return data, at(n0), at(n0 + max(1, _commas(mid)))


class _Lane(QWidget):
    """レーン1本。譜面の時刻 now の絵を、幅に合わせて縮めて描く。"""

    W, H, JUDGE = 947, 130, 81
    #: 範囲の線を音符の中心からどれだけ離すか(音符の半径より少し外)。
    EDGE = 46

    def __init__(self, parent=None):
        super().__init__(parent)
        from neotja.chart_preview_widget import ChartPreviewWidget
        cp = self.cp = ChartPreviewWidget()
        cp.set_pop_enabled(False)
        cp.set_se_text_enabled(False)
        cp._hide_lane_combo = True      # 判定枠に重なるコンボの箱は出さない
        cp.set_lane_geometry(self.W, self.H, self.JUDGE)
        cp.begin_offline_render()
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setFixedHeight(84)
        self.edges = ()         # 範囲の両端 (時刻, 流れる速さ, 横のずらし)

    def set_range(self, a, b, whole):
        """範囲の両端を、そこの音符と一緒に流れる線として覚える。

        whole=True は終わりの時刻にある音符まで範囲に入っている、の意味。
        """
        notes = [n for n in (self.cp._preview_data_cache or {}).get("notes", ())
                 if n[1] != "0"]
        eps = 1e-4
        first = next((n for n in notes if n[0] >= a - eps), None)
        if whole:
            last = next((n for n in reversed(notes) if n[0] <= b + eps), None)
        else:
            last = next((n for n in notes if n[0] >= b - eps), first)

        def speed(n):
            return self.cp._speed(n[2], n[3]) if n else self.cp._speed(120.0)
        self.edges = ((a, speed(first), -self.EDGE),
                      (b, speed(last), self.EDGE if whole else -self.EDGE))

    def edge_x(self):
        now = self.cp._render_time or 0.0
        # SCROLL が負なら左から流れてくるので、ずらす向きも逆。
        return [self.JUDGE + (t - now) * v + (dx if v >= 0 else -dx)
                for t, v, dx in self.edges]

    def resizeEvent(self, ev):
        self.setFixedHeight(max(20, round(self.width() * self.H / self.W)))
        super().resizeEvent(ev)

    def paintEvent(self, _ev):
        p = QPainter(self)
        try:
            p.scale(self.width() / self.W, self.height() / self.H)
            self.cp.paint_lane(p)
            self._paint_range(p)
        finally:
            p.end()


    def _paint_range(self, p):
        """変換する範囲に色を敷き、両端に線を立てる。"""
        if not self.edges:
            return
        a, b = self.edge_x()
        color = QColor(self.cp._color("accent"))
        p.setPen(Qt.NoPen)
        lo, hi = max(0.0, min(a, b)), min(float(self.W), max(a, b))
        if hi > lo:
            color.setAlpha(34)
            p.setBrush(color)
            p.drawRect(QRectF(lo, 0, hi - lo, self.H))
        color.setAlpha(255)
        p.setBrush(color)
        for x in (a, b):
            if -4 <= x <= self.W + 4:
                p.drawRect(QRectF(x - 3, 0, 6, self.H))


class _SeekBar(QWidget):
    """再生位置。変換する範囲だけ色を変えてある。"""

    moved = Signal(float)
    held = Signal(bool)
    PAD = 8.0

    def __init__(self, color, parent=None):
        super().__init__(parent)
        self._color = color
        self.lo, self.hi, self.a, self.b, self.now = 0.0, 1.0, 0.0, 1.0, 0.0
        self.setFixedHeight(24)
        self.setCursor(Qt.PointingHandCursor)

    def x_of(self, t):
        k = (t - self.lo) / max(1e-9, self.hi - self.lo)
        return self.PAD + max(0.0, min(1.0, k)) * (self.width() - 2 * self.PAD)

    def _go(self, ev):
        k = (ev.position().x() - self.PAD) / max(1.0, self.width() - 2 * self.PAD)
        self.moved.emit(self.lo + max(0.0, min(1.0, k)) * (self.hi - self.lo))

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.held.emit(True)
            self._go(ev)

    def mouseMoveEvent(self, ev):
        if ev.buttons() & Qt.LeftButton:
            self._go(ev)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.held.emit(False)

    def paintEvent(self, _ev):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            y = self.height() / 2.0
            p.setBrush(self._color("border"))
            p.drawRoundedRect(QRectF(self.PAD, y - 2, self.width() - 2 * self.PAD, 4), 2, 2)
            p.setBrush(self._color("accent"))
            a, b = self.x_of(self.a), self.x_of(self.b)
            p.drawRoundedRect(QRectF(a, y - 2, max(2.0, b - a), 4), 2, 2)
            p.setBrush(self._color("fg"))
            p.drawEllipse(QPointF(self.x_of(self.now), y), 7, 7)
        finally:
            p.end()


class ConvertPreview(QWidget):
    """レーン・再生ボタン・シークバー。変換後の譜面を、範囲の前後から流す。"""

    #: 範囲の前後に流す長さの上限(秒)。
    LEAD, TAIL = 1.4, 1.0

    def __init__(self, analyzer, context, parent=None):
        super().__init__(parent)
        self._analyzer = analyzer
        self._ctx = context
        self._text = ""
        self._marks = (0.0, None, False)
        self._playing = True
        self._held = False
        self._wall = None
        self._fresh = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.lane = _Lane(self)
        lay.addWidget(self.lane)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_play = QPushButton("❚❚")
        self.btn_play.setFixedWidth(44)
        self.btn_play.setToolTip("再生 / 停止")
        self.btn_play.clicked.connect(self.toggle_play)
        row.addWidget(self.btn_play)
        self.seek = _SeekBar(self.lane.cp._color, self)
        self.seek.moved.connect(self.set_time)
        self.seek.held.connect(self._hold)
        row.addWidget(self.seek, 1)
        lay.addLayout(row)
        # 数字を打っている欄から、ボタンやシークバーがカーソルを奪わない。
        for w in (self.btn_play, self.seek):
            w.setFocusPolicy(Qt.NoFocus)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(8)
        self._timer.timeout.connect(self._tick)
        self._rebuild_timer = QTimer(self)
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.setInterval(60)
        self._rebuild_timer.timeout.connect(self.rebuild)

    # -- 中身 -----------------------------------------------------------
    def set_text(self, text, a=0.0, b=None, whole=False):
        """変換後の本文 text と、その中で変える範囲(本文の頭からの秒)。

        b が None なら本文の終わりまで。whole は _Lane.set_range を参照。
        """
        marks = (a, b, whole)
        if (text, marks) != (self._text, self._marks):
            self._text, self._marks = text, marks
            self._rebuild_timer.start()

    def rebuild(self):
        self._rebuild_timer.stop()
        try:
            data, lo, hi = self._ctx.build(self._analyzer, self._text)
        except Exception:  # noqa: BLE001 - 書きかけの本文。前の絵を残す
            from neotja import crashlog
            crashlog.log_handled("変換の窓のプレビュー")
            return
        cp, sk = self.lane.cp, self.seek
        cp.set_preview_data(data)
        cp.set_offset(0.0)
        a, b, whole = self._marks
        sk.a, sk.b = lo + a, hi if b is None else lo + b
        sk.lo, sk.hi = max(0.0, sk.a - self.LEAD), sk.b + self.TAIL
        self.lane.set_range(sk.a, sk.b, whole)
        if self._fresh:
            self._fresh = False
            sk.now = sk.lo
        self.set_time(sk.now)

    # -- 再生 -----------------------------------------------------------
    def set_time(self, t):
        sk = self.seek
        sk.now = max(sk.lo, min(sk.hi, float(t)))
        self.lane.cp.set_render_time(sk.now)
        self.lane.update()
        sk.update()

    def _hold(self, on):
        self._held = bool(on)
        self._wall = None

    def toggle_play(self):
        self._playing = not self._playing
        self._wall = None
        self.btn_play.setText("❚❚" if self._playing else "▶")

    def _tick(self):
        now = time.perf_counter()
        last, self._wall = self._wall, now
        if not self._playing or self._held or last is None:
            return
        # 窓が固まったあとで一気に飛ばないよう、1回ぶんに上限を置く。
        t = self.seek.now + min(0.1, now - last)
        self.set_time(self.seek.lo if t >= self.seek.hi else t)

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._fresh:
            self.rebuild()
        self._wall = None
        self._timer.start()

    def hideEvent(self, ev):
        self._timer.stop()
        super().hideEvent(ev)
