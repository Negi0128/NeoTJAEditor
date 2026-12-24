"""変換の窓(ハイスピ変換など)の中で、譜面を音なしで繰り返し流す小さなレーン。

ゲーム画面と同じ ChartPreviewWidget に描かせるので、音符の絵・スクロールの
速さ・小節線の見え方は本番と同じになる。変換する範囲だけの小さな譜面を
組み立てて渡すため、長い譜面でも数字を1つ打つたびに作り直せる。
"""
import re
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

_CMD = re.compile(r"^\s*#\s*([A-Za-z]+)\s*(.*)$")
#: ここを越えて小節の残りを拾わない(コースや分岐の切れ目)。
_WALLS = {"START", "END", "BRANCHSTART", "BRANCHEND", "SECTION",
          "N", "E", "M", "LEVELHOLD"}

def _name(line):
    m = _CMD.match(line)
    return m.group(1).upper() if m else None


def _commas(lines):
    return sum(1 for s in lines
               if not s.lstrip().startswith("#") and "," in s.split("//")[0])


def _inner(lines):
    """分岐の行を除く(小さな譜面の中では対になる行が無いため)。"""
    return [s for s in lines if _name(s) not in _WALLS]


def _blank(line):
    """音符だけを 0 にする(長さはそのまま。命令の行は触らない)。"""
    if line.lstrip().startswith("#"):
        return line
    return re.sub(r"[0-9A-Za-z]", "0", line.split("//")[0])


def _open(lines):
    """最後の小節がカンマで閉じていないか。"""
    rest = "".join("" if s.lstrip().startswith("#") else s.split("//")[0]
                   for s in lines)
    return bool(rest.rsplit(",", 1)[-1].strip())


class PreviewContext:
    """範囲の頭で効いている値と、範囲が小節の途中で切れているときの残り。

    流すのは変換する範囲の音符だけ(利用者の指定 2026-12-24)。小節の途中から
    選ばれたときは、長さが変わらないよう残りを 0 で埋める。
    """

    def __init__(self, before="", after="", bpm=120.0, meter=(4, 4),
                 scroll=None, bar_line=True):
        self.before = [_blank(s) for s in before.split("\n")] if before else []
        self.after = [_blank(s) for s in after.split("\n")] if after else []
        self.bpm = float(bpm or 120.0)
        self.meter = tuple(meter or (4, 4))
        self.scroll = 1.0 if scroll is None else float(scroll)
        self.bar_line = bool(bar_line)

    @classmethod
    def from_text(cls, text, start, end, state_at):
        """本文 text の start〜end(文字の位置)を含む小節の残りを拾う。

        state_at(pos) は pos の手前で効いている (BPM, 拍子, スクロール)。
        """
        head = text[:start].split("\n")
        k = len(head)
        while k > 0:
            s = head[k - 1]
            if _name(s) in _WALLS or ":" in s.split("//")[0] or _commas([s]):
                break
            k -= 1
        before = "\n".join(head[k:])
        if k and _commas([head[k - 1]]) and k == len(head):
            # 1行に小節が並んでいて、その途中から選ばれた。
            before = head[-1].rsplit(",", 1)[1]
        pos = start - len(before)
        tail = []
        for s in text[end:].split("\n"):
            if _name(s) in _WALLS:
                break
            if _commas([s]):
                tail.append(s.split(",")[0] + ",")
                break
            tail.append(s)
        bar = True
        for m in re.finditer(r"(?im)^\s*#(BARLINEON|BARLINEOFF|START)\b",
                             text[:pos]):
            bar = m.group(1).upper() != "BARLINEOFF"
        bpm, meter, scroll = state_at(pos)
        return cls(before, "\n".join(tail), bpm, meter, scroll, bar)

    def build(self, analyzer, body):
        """(preview_data, 範囲の頭の時刻, 範囲の終わりの時刻)。"""
        mid = _inner(self.before) + _inner(body.split("\n"))
        if _open(mid):
            mid += _inner(self.after)
            if _open(mid):
                mid.append(",")
        # 頭の1小節は空き。範囲の終わりの時刻は、後ろに置く空の小節で分かる。
        pre = ["#MEASURE 4/4", "#BARLINEOFF", ",",
               "#MEASURE %g/%g" % self.meter, "#SCROLL %.6f" % self.scroll]
        if self.bar_line:
            pre.append("#BARLINEON")
        text = "\n".join(
            ["TITLE:preview", "BPM:%.6f" % self.bpm, "OFFSET:0",
             "COURSE:Oni", "LEVEL:1", "BALLOON:" + ",".join(["5"] * 200),
             "#START"] + pre + mid + ["#BARLINEOFF", ",", "#END", ""])
        data = analyzer.build_preview_timeline(text, course_key="Oni")
        bars = [b[0] for b in data["bar_times"]]

        def at(n):
            return float(bars[max(0, min(len(bars) - 1, n))]) if bars else 0.0
        return data, at(1), at(1 + max(1, _commas(mid)))


class _Lane(QWidget):
    """レーン1本。譜面の時刻 now の絵を、幅に合わせて縮めて描く。"""

    W, H, JUDGE = 947, 130, 81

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

    def resizeEvent(self, ev):
        self.setFixedHeight(max(20, round(self.width() * self.H / self.W)))
        super().resizeEvent(ev)

    def paintEvent(self, _ev):
        p = QPainter(self)
        try:
            p.scale(self.width() / self.W, self.height() / self.H)
            self.cp.paint_lane(p)
        finally:
            p.end()


class _SeekBar(QWidget):
    """再生位置。流し終えたところまで色が付く。"""

    moved = Signal(float)
    held = Signal(bool)
    PAD = 8.0

    def __init__(self, color, parent=None):
        super().__init__(parent)
        self._color = color
        self.lo, self.hi, self.now = 0.0, 1.0, 0.0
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
            p.drawRoundedRect(QRectF(self.PAD, y - 2,
                                     self.x_of(self.now) - self.PAD, 4), 2, 2)
            p.setBrush(self._color("fg"))
            p.drawEllipse(QPointF(self.x_of(self.now), y), 7, 7)
        finally:
            p.end()


class ConvertPreview(QWidget):
    """レーン・再生ボタン・シークバー。変換後の範囲だけを繰り返し流す。"""

    def __init__(self, analyzer, context, parent=None):
        super().__init__(parent)
        self._analyzer = analyzer
        self._ctx = context
        self._text = ""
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
    def set_text(self, text):
        if text != self._text:
            self._text = text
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
        sk.lo, sk.hi = lo, hi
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
