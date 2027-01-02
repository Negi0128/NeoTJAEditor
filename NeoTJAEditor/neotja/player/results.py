"""成績画面。上の帯に曲名と副題、左に AC の成績を簡単にした板、右に
Analysis(叩いたずれ)と Ranking(自分の上位3つ)。左の板の下に2つのボタン。

値は**再生画面の HUD と同じ計算**から譜面の終わりの時刻で引いたもの
(game_screen.result_values)。順位は score_store。ここでは数えない。

王冠: 未クリアは無し / 銀 = クリア / 金 = フルコンボ / 虹 = 全良。絵は利用者の
TNDE の 6_Result(skin キャッシュの Result_*)。無ければ自前で描く。

画面は 1920x1080 の数で決めて、倍率 s を掛ける(look と同じ)。
"""

import math
import os
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFontMetricsF, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QLineEdit, QWidget

from neotja import settings as settings_mod
from neotja.player import look, reveal, song_lists
from neotja.player.difficulty import (FALLBACK_MARK, NAVY, SLOT_NAMES, FlatButton,
                                      course_mark, draw_outlined, paint_option_icons, title_font)

#: 王冠の素材(skin キャッシュの中の名前)と、使う左の列の切り出し(x, y, w, h)。
CROWN_FILE = "Result_Crown.png"
CROWN_RECTS = {"silver": (0, 0, 101, 92), "gold": (0, 92, 101, 92),
               "rainbow": (0, 184, 101, 92)}
SMALL_TEXT = QColor("#c4c4c4")
FAST, LATE = QColor("#5cc8ff"), QColor("#ff5a5a")
#: 見出しの字(Result_Labels.png の上からの順)と、素材が無いときの色。
LABELS = (("good", "良", "#ff9b3c"), ("ok", "可", "#f0f0f0"), ("bad", "不可", "#78aaff"),
          ("rolls", "連打数", "#ffd23c"), ("max_combo", "最大コンボ数", "#ff8a3c"))
#: 判定の幅(ms)。Analysis の明るい帯と、数える範囲。
GOOD_MS, OK_MS, BIN_MS = 25.0, 75.0, 5.0

_crown_cache = {}
#: ランクの字と色(素材が無いとき)。score.rank_of の番号の順。
RANKS = (("粋", "#e8e8e8"), ("粋", "#d99a5b"), ("粋", "#ffd23c"), ("雅", "#ff8ac0"),
         ("雅", "#c98aff"), ("雅", "#8a5cff"), ("極", "#7fe3ff"))
#: 王冠の良い順(右ほど良い)。
CROWNS = (None, "silver", "gold", "rainbow")


def crown_kind(values):
    """王冠の種類。未クリアは None、クリア = silver、フルコンボ(不可 0 で全部の
    音符を叩いた)= gold、全良(全部 良)= rainbow。"""
    v = values or {}
    if not v.get("cleared"):
        return None
    n = int(v.get("note_count") or 0)
    good, ok, bad = int(v.get("good") or 0), int(v.get("ok") or 0), int(v.get("bad") or 0)
    if n > 0 and bad == 0 and good + ok >= n:
        return "rainbow" if ok == 0 else "gold"
    return "silver"


def crown_sheet_path():
    try:
        return os.path.join(str(settings_mod.skin_dir()), CROWN_FILE)
    except Exception:  # noqa: BLE001
        return ""


def crown_pixmap(kind, sheet=None):
    """王冠の絵(101x92・透明の余白ごと)。素材が無ければ None。"""
    if kind not in CROWN_RECTS:
        return None
    path = sheet or crown_sheet_path()
    key = (path, kind)
    if key in _crown_cache:
        return _crown_cache[key]
    pm = None
    if path and os.path.exists(path):
        full = QPixmap(path)
        if not full.isNull():
            x, y, w, h = CROWN_RECTS[kind]
            if full.width() >= x + w and full.height() >= y + h:
                pm = full.copy(x, y, w, h)
    _crown_cache[key] = pm
    return pm


def _crown_path(rect):
    r = QRectF(rect)
    w, h = r.width() * 0.82, r.height() * 0.72
    x0, y0 = r.center().x() - w / 2, r.center().y() - h / 2
    path = QPainterPath()
    path.moveTo(x0, y0 + h * 0.18)
    path.lineTo(x0 + w * 0.28, y0 + h * 0.48)
    path.lineTo(x0 + w * 0.5, y0)
    path.lineTo(x0 + w * 0.72, y0 + h * 0.48)
    path.lineTo(x0 + w, y0 + h * 0.18)
    path.lineTo(x0 + w * 0.9, y0 + h * 0.78)
    path.lineTo(x0 + w * 0.1, y0 + h * 0.78)
    path.closeSubpath()
    path.addRect(QRectF(x0 + w * 0.1, y0 + h * 0.86, w * 0.8, h * 0.14))
    return path


def draw_crown_outline(p, rect, s=1.0):
    """クリアできなかったとき: 王冠の形の灰色の線だけ。"""
    path = _crown_path(rect)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(SMALL_TEXT, 2.4 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.restore()


def draw_crown_fallback(p, rect, kind):
    """素材が無いときの王冠の代わり: 銀・金・虹色に塗った王冠の形。"""
    r = QRectF(rect)
    d = min(r.width(), r.height())
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if kind == "rainbow":
        g = QLinearGradient(r.topLeft(), r.topRight())
        for i, col in enumerate(("#ff5a5a", "#ffb43c", "#ffe95a", "#5ae67a",
                                 "#4ac8ff", "#8a6cff", "#ff5ad2", "#ff5a5a")):
            g.setColorAt(i / 7.0, QColor(col))
        brush = QBrush(g)
    else:
        top, bot = (("#f9f9f9", "#a3a3a3") if kind == "silver" else ("#ffe58a", "#c98a12"))
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, QColor(top))
        g.setColorAt(1, QColor(bot))
        brush = QBrush(g)
    path = _crown_path(r)
    p.setPen(QPen(QColor(20, 20, 20), max(1.0, d * 0.07), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.fillPath(path, brush)
    p.restore()


def paint_crown(p, rect, kind):
    """王冠を1つ(素材が無ければ代わりの絵)。無い種類なら何も描かない。"""
    pm = crown_pixmap(kind)
    if pm is not None:
        p.drawPixmap(QRectF(rect), pm, QRectF(pm.rect()))
    elif kind:
        draw_crown_fallback(p, rect, kind)


_art = {}


def _skin_pm(name):
    """skin キャッシュの絵。無ければ None。"""
    path = os.path.join(str(settings_mod.skin_dir()), name)
    if path not in _art:
        pm = QPixmap(path) if os.path.exists(path) else QPixmap()
        _art[path] = None if pm.isNull() else pm
    return _art[path]


def _label_pm(i):
    """見出しの字の絵。地の灰色を外側から抜き、余白を落とす。無ければ None。"""
    key = (str(settings_mod.skin_dir()), "label", i)
    if key in _art:
        return _art[key]
    _art[key] = None
    sheet = _skin_pm("Result_Labels.png")
    if sheet is not None and sheet.width() >= 150 and sheet.height() >= 199:
        im = sheet.copy(0, int(i * 41.5), 150, 33 if i else 32).toImage().convertToFormat(
            QImage.Format_ARGB32)
        _art[key] = QPixmap.fromImage(_cut_ground(im))
    return _art[key]


def _cut_ground(im):
    w, h = im.width(), im.height()
    ground = max(1.0, sum(im.pixelColor(w - 1, h // 2).getRgb()[:3]) / 3)
    todo = [(x, y) for x in range(w) for y in (0, h - 1)] + [
        (x, y) for y in range(h) for x in (0, w - 1)]
    seen = set(todo)
    while todo:
        x, y = todo.pop()
        rgb = im.pixelColor(x, y).getRgb()[:3]
        v = sum(rgb) / 3
        if max(rgb) - min(rgb) > 24:
            continue
        a = 255 if v < 30 else max(0, min(255, int(255 * (1 - v / ground))))
        im.setPixelColor(x, y, QColor(0, 0, 0, a))
        if v < 60:          # 字の黒い縁。この先へは進まない
            continue
        for q in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= q[0] < w and 0 <= q[1] < h and q not in seen:
                seen.add(q)
                todo.append(q)
    return _trim(_drop_specks(im))


def _drop_specks(im, least=12):
    """字から離れて残った小さな点(元の絵の地のざらつき)を消す。"""
    w, h = im.width(), im.height()
    left = {(x, y) for x in range(w) for y in range(h) if im.pixelColor(x, y).alpha() > 8}
    while left:
        part = [left.pop()]
        for x, y in part:
            for q in ((x + a, y + b) for a in (-1, 0, 1) for b in (-1, 0, 1)):
                if q in left:
                    left.remove(q)
                    part.append(q)
        if len(part) < least:
            for x, y in part:
                im.setPixelColor(x, y, QColor(0, 0, 0, 0))
    return im


def _trim(im):
    """見えている所だけにする。"""
    import numpy as np
    im = im.convertToFormat(QImage.Format_ARGB32)
    a = np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())
    ys, xs = np.nonzero(a[:, 3:im.width() * 4:4] > 50)
    if not len(ys):
        return im
    return im.copy(int(xs.min()), int(ys.min()), int(xs.max() - xs.min()) + 1,
                   int(ys.max() - ys.min()) + 1)


def nameplate_pixmap(cfg):
    """自分の名札(2倍の大きさ)。素材が無ければ None。"""
    try:
        from neotja import game_screen as gs
        from neotja.player.difficulty import kantei_family
        sheet = gs.nameplate_sheet()
        if sheet is None or sheet.isNull():
            return None
        r = gs.NameplateRenderer()
        r.sheet, r.data, r.family = sheet, gs.nameplate_data_from(cfg), kantei_family()
        im = QImage(1400, 1000, QImage.Format_ARGB32_Premultiplied)
        im.fill(Qt.transparent)
        p = QPainter(im)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.scale(2, 2)
        r.draw(p)
        p.end()
        return QPixmap.fromImage(_trim(im))
    except Exception:  # noqa: BLE001 — 名札が無いだけで成績は出す
        return None


def timing(offsets):
    """叩いたずれ(ms) → {"bins": 5ms ごとの数, fast, late, mean}。無ければ None。"""
    v = [float(o) for o in offsets or () if abs(float(o)) <= OK_MS]
    if not v:
        return None
    n = int(OK_MS / BIN_MS)
    bins = [0] * (n * 2)
    for o in v:
        bins[max(0, min(n * 2 - 1, int(math.floor(o / BIN_MS)) + n))] += 1
    return {"bins": bins, "fast": sum(1 for o in v if o < 0),
            "late": sum(1 for o in v if o > 0), "mean": sum(v) / len(v)}


def _fmt(n):
    return "{:,}".format(int(n or 0))


#: 王冠の光の色。
SHINE = {"silver": "#dfe8f5", "gold": "#ffd45a", "rainbow": "#ff9ae6"}

def _ordinal(n):
    if n % 100 not in (11, 12, 13):
        return "%d%s" % (n, {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))
    return "%dth" % n


def _kantei(p, x, cy, text, px, edge=0.0, color="#ffffff", align=0):
    """勘亭流を1行。align は 0 = 左、0.5 = 真ん中、1 = 右。"""
    f = title_font(px)
    fm = QFontMetricsF(f)
    x -= fm.horizontalAdvance(text) * align
    base = cy + (fm.ascent() - fm.descent()) / 2
    if edge:
        draw_outlined(p, text, f, x, base, edge, fill=color, outline="#000000")
    else:
        p.setFont(f)
        p.setPen(QColor(color))
        p.drawText(QPointF(x, base), text)


class ResultsPage(QWidget):
    retry_requested = Signal()
    library_requested = Signal()
    #: 配信リクエストの曲で、送った人への返事を書いた。
    reply_sent = Signal(str)
    #: 操作音("don" 決定 / "ka" 選ぶ)。
    sound_requested = Signal(str)

    #: 左の板・右の2枚(1920x1080 のとき)。
    PANEL = QRectF(50, 190, 960, 760)
    CHART = QRectF(1050, 190, 820, 486)
    TABLE = QRectF(1050, 692, 820, 359)
    BTN_Y, BTN_H, BTN_GAP = 975, 76, 16
    #: 配信リクエストの曲: 返事の枠と、書くボタン。
    REPLY = QRectF(1080, 872, 760, 84)
    REPLY_BTN = QRectF(1080, 972, 760, 62)
    #: 動くもの(虹のゲージと魂の炎)を描き直す間隔。
    ANIM_MS = 50

    def __init__(self, config_data, parent=None):
        super().__init__(parent)
        self.setObjectName("resultsPage")
        self.cfg = config_data
        self.path = self.title = self.subtitle = ""
        #: 曲名に使える幅。右上に受付の札が出ているあいだは狭める。
        self.title_room = 1800
        self.course, self.level = "Oni", None
        self.values = {}
        self.crown = self.rank = self.timing = self.best = self.mine = None
        self.table, self.icons = [], []
        self._plate = None
        self._bg = self._video_bg = self._bg_scaled = None
        self._still, self._still_key = None, None
        self._frame = 0
        #: 王冠の素材の場所(試験で差し替える)。None なら skin キャッシュ。
        self.crown_sheet = None
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setTimerType(Qt.PreciseTimer)
        self._reveal_timer.timeout.connect(self._reveal_tick)
        #: 出す順の時刻表 {名前: (始まり, 長さ)} と、鳴らす音 [(時刻, 種類)]。
        self._plan, self._cues = {}, []
        #: 始めた時刻。None なら全部出ている。まだ始めていなければ _wait。
        self._t0, self._wait = None, False
        #: 動かない絵(_still)に、もう描き込んだもの。
        self._inked = set()
        self._anim = QTimer(self)
        self._anim.setInterval(self.ANIM_MS)
        self._anim.timeout.connect(self._animate)
        self.setFocusPolicy(Qt.StrongFocus)
        self.btn_retry = FlatButton("もう一度", parent=self)
        self.btn_back = FlatButton("選曲へ", parent=self)
        self.btn_retry.clicked.connect(lambda: self.sound_requested.emit("don"))
        self.btn_retry.clicked.connect(self.retry_requested)
        self.btn_back.clicked.connect(lambda: self.sound_requested.emit("back"))
        self.btn_back.clicked.connect(self.library_requested)
        #: 配信リクエストの曲: {"sender", "comment", "reply"}。無ければ None(順位を出す)。
        self.request = None
        self.btn_reply = FlatButton("コメントを書く", parent=self)
        self.btn_reply.clicked.connect(self._write)
        self.edit = QLineEdit(self)
        self.edit.setMaxLength(60)
        for b in (self.btn_retry, self.btn_back, self.btn_reply, self.edit):
            b.installEventFilter(self)
        self.btn_reply.hide()
        self.edit.hide()

    # ------------------------------------------------------------------
    def set_result(self, path, course, level, values, table=(), best=None, mine=None, icons=()):
        """結果を流し込む。values は game_screen.result_values() の形。table は
        score_store.table の3行、mine は今回の順位(オートなら None)、best は
        今回より前の自己ベスト、icons は演奏オプションの印の名前。"""
        from neotja.score import rank_of
        info = song_lists.song_info(path)
        self.path = path
        self.title = info.get("title", "")
        self.subtitle = info.get("subtitle", "")
        self.course, self.level = course, level
        self.values = dict(values or {})
        self.crown = crown_kind(self.values)
        self.rank = rank_of(int(self.values.get("score") or 0),
                            int(self.values.get("full_score") or 0))
        self.timing = timing(self.values.get("offsets"))
        self.table, self.best, self.mine, self.icons = list(table), best, mine, list(icons)
        self.set_request(None)
        self._reveal_timer.stop()
        self._t0, self._wait = None, False
        self._make_plan()
        self._plate = nameplate_pixmap(self.cfg)

        from neotja.player.demo_video import is_video_path
        art = song_lists.existing_art(self.cfg, path, "background")
        # 動画は DemoVideo が1コマずつ渡す。
        pm = QPixmap(art) if art and not is_video_path(art) else QPixmap()
        self._bg = None if pm.isNull() else pm
        self._video_bg = self._bg_scaled = self._still = None
        self.btn_retry.setFocus(Qt.OtherFocusReason)
        self.update()

    # --- 配信リクエスト: 順位の代わりに、コメントと返事 -------------------
    def set_request(self, info):
        self.request = dict(info) if info else None
        self.edit.hide()
        self.btn_reply.setVisible(self.request is not None)
        self._sync_reply()

    def _sync_reply(self):
        self.btn_reply.setText(
            "送る" if not self.edit.isHidden() else
            "コメントを直す" if self.request and self.request["reply"] else "コメントを書く")
        self._still = None
        self.update()

    def _write(self):
        if not self.edit.isHidden():
            self._written(True)
            return
        if self.revealing():
            self.finish_reveal()
        self.sound_requested.emit("don")
        s = self._place()[0]
        f = look.song_font(max(11, 32 * s))
        self.edit.setStyleSheet(
            'QLineEdit { background: #f0f0f1; color: #121213; border: %dpx solid #f14830;'
            ' padding: 0 %dpx; font-family: "%s"; font-size: %dpx; }'
            % (max(2, int(4 * s)), int(18 * s), f.family(), f.pixelSize()))
        self.edit.setText(self.request["reply"])
        self.edit.show()
        self.edit.setFocus(Qt.OtherFocusReason)
        self.edit.selectAll()
        self._sync_reply()

    def _written(self, keep):
        """書き終えた。keep が False なら書く前のまま。"""
        if self.edit.isHidden():
            return
        text = " ".join("".join(c if c.isprintable() else " " for c in self.edit.text()).split())
        self.edit.hide()
        self.btn_reply.setFocus(Qt.OtherFocusReason)
        if keep and text != self.request["reply"]:
            self.request["reply"] = text
            self.reply_sent.emit(text)
        self.sound_requested.emit("don" if keep else "back")
        self._sync_reply()

    def new_best(self):
        """自己ベストを超えたか(初めての曲も)。"""
        return self.mine == 1 and (self.best is None
                                   or int(self.values.get("score") or 0) > self.best)

    # ------------------------------------------------------------------
    # 出てくる動き。ゲージが伸びる → 数が1つずつ → スコアが回って止まる →
    # ランク・グラフ・順位 → 王冠 → ベストスコア更新。F・J で残りをいっぺんに出す。
    #: 時計(絵の試験と動画では差し替える)。
    _clock = staticmethod(time.perf_counter)
    #: ゲージの「ドン」が鳴る時刻。数と数の間。
    GAUGE_S, EVERY_S = 1.2, 0.16

    def _make_plan(self):
        plan, cues = {"gauge": (0.0, self.GAUGE_S)}, [(0.0, "gauge")]
        t = self.GAUGE_S + 0.2
        for key, _text, _c in LABELS:
            plan[key] = (t, 0.22)
            cues.append((t, "pom"))
            t += self.EVERY_S
        plan["score"] = (t + 0.05, 0.6)
        t += 0.65
        cues.append((t, "pom"))
        plan["chart"], plan["table"] = (t + 0.15, 0.5), (t + 0.15, 0.55)
        if self.rank is not None:
            plan["rank"] = (t + 0.15, 0.6)
            cues.append((t + 0.24, "rank"))
            t += 0.6
        # 王冠の音は、鳴らしてから 0.1 秒で山が来る。
        plan["crown"] = (t + 0.15, 1.1 if self.crown else 0.3)
        cues.append((t + 0.15 + (1.1 * reveal.HIT - 0.1 if self.crown else 0.0),
                     "crown_" + self.crown if self.crown else "fail"))
        t += 0.15 + 1.1 * reveal.HIT
        if self.new_best():
            plan["best"] = (t + 0.75, 0.4)
            cues.append((t + 0.75, "best"))
        self._plan, self._cues = plan, cues

    def _u(self, name):
        """その部分の進み(0 = まだ、1 = 出終わった)。"""
        if self._wait:
            return 0.0
        if self._t0 is None:
            return 1.0
        at, long = self._plan[name]
        return max(0.0, min(1.0, (self._clock() - self._t0 - at) / long))

    def _area(self, name):
        """その部分が動くあいだに触る所。"""
        r = self.PANEL
        x, y = r.left(), r.top() + 204
        if name == "gauge":
            return self.GAUGE_AREA
        if name in ("score", "best"):
            return QRectF(x, y - 20, 490, 210)
        if name in ("rank", "crown"):
            return QRectF(x - 50, y + 20, 720, 540)
        if name == "chart":
            return self.CHART
        if name == "table":
            return self.TABLE
        i = [k for k, _t, _c in LABELS].index(name)
        return QRectF(r.right() - 330, y + i * 74 - 30, 330, 134)

    def revealing(self):
        return self._wait or self._t0 is not None

    def hide_values(self):
        """数字と王冠をまだ出さない(画面が開くまで)。"""
        self._wait, self._t0, self._still = True, None, None
        self.update()

    def start_reveal(self):
        self._wait, self._t0 = False, self._clock()
        self._make_plan()
        self._reveal_timer.start(look.tick_ms(self))
        self._reveal_tick()

    def _reveal_tick(self):
        if not self.isVisible():
            self._reveal_timer.stop()
            self._t0, self._wait = None, False
            return
        now = self._clock() - self._t0
        for name, (at, long) in self._plan.items():     # 動いている所だけ描き直す
            if at <= now <= at + long + .5:
                self.update(self._map(self._area(name)).toAlignedRect())
        while self._cues and self._cues[0][0] <= now:
            self.sound_requested.emit(self._cues.pop(0)[1])
        if now >= max(a + n for a, n in self._plan.values()):
            self._reveal_timer.stop()
            self._t0 = None
            self.update()

    def finish_reveal(self):
        """残りをいっぺんに出す。"""
        self._reveal_timer.stop()
        last = [k for _t, k in self._cues if k.startswith("crown_")]
        self._t0, self._wait, self._cues = None, False, []
        if last:
            self.sound_requested.emit(last[0])
        self.update()

    def crown_pixmap(self):
        return crown_pixmap(self.crown, self.crown_sheet)

    def set_video_frame(self, image):
        """背景動画の1コマ(PlayerHost の DemoVideo から。無音・ループ)。"""
        if image is None or image.isNull():
            return
        self._video_bg = image      # QPixmap へ直さずに、そのまま敷く(demo_video.draw_cover)
        self._bg_scaled = None
        self.update()

    def clear_video_frame(self):
        if self._video_bg is not None:
            self._video_bg = None
            self._bg_scaled = None
            self.update()

    # ------------------------------------------------------------------
    # キー: Esc = 選曲画面に戻る、矢印・Tab で2つを行き来、Enter/Space で押す。
    def eventFilter(self, obj, ev):
        if obj is self.edit:
            if (ev.type() in (ev.Type.KeyPress, ev.Type.ShortcutOverride)
                    and ev.key() in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter)):
                ev.accept()
                if ev.type() == ev.Type.KeyPress:
                    self._written(ev.key() != Qt.Key_Escape)
                return True
            return False
        if ev.type() == ev.Type.KeyPress and obj in self._buttons():
            if self._key(ev):
                return True
        return False

    def keyPressEvent(self, ev):
        if self.edit.isHidden():        # 書いているあいだは、上下の矢印などで動かない
            self._key(ev)
        ev.accept()

    def _buttons(self):
        return [self.btn_retry, self.btn_back] + ([self.btn_reply] if self.request else [])

    def _key(self, ev):
        k, row = ev.key(), self._buttons()
        at = next((i for i, b in enumerate(row) if b.hasFocus()), 0)
        if k == Qt.Key_Escape:
            self.sound_requested.emit("back")
            self.library_requested.emit()
            return True
        if k in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right, Qt.Key_Tab,
                 Qt.Key_Backtab, Qt.Key_D, Qt.Key_K):
            back = k in (Qt.Key_Up, Qt.Key_Left, Qt.Key_Backtab, Qt.Key_D)
            row[(at + (-1 if back else 1)) % len(row)].setFocus(Qt.TabFocusReason)
            self.sound_requested.emit("ka")
            for b in row:
                b.update()
            return True
        if k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_F, Qt.Key_J):
            if ev.isAutoRepeat():
                return True
            if self.revealing():        # 出し切る前の1打は、残りを出すだけ
                self.finish_reveal()
                return True
            row[at].click()
            return True
        return False

    def focusNextPrevChild(self, nxt):
        return False         # Tab は _key でボタンのあいだを行き来する

    # ------------------------------------------------------------------
    def _place(self):
        """(倍率, 左のずれ, 上のずれ)。16:9 でない窓では真ん中に置く。"""
        s = max(0.3, min(self.width() / 1920.0, self.height() / 1080.0))
        return s, (self.width() - 1920 * s) / 2, max(0.0, (self.height() - 1080 * s) / 2)

    def _map(self, r):
        s, ox, oy = self._place()
        return QRectF(ox + r.left() * s, oy + r.top() * s, r.width() * s, r.height() * s)

    def panel_rect(self):
        return self._map(self.PANEL)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._bg_scaled = self._still = None
        w = (self.PANEL.width() - self.BTN_GAP) / 2
        for i, b in enumerate((self.btn_retry, self.btn_back)):
            b.scale = self._place()[0]
            b.setGeometry(self._map(QRectF(self.PANEL.left() + i * (w + self.BTN_GAP),
                                           self.BTN_Y, w, self.BTN_H)).toRect())
        self.btn_reply.scale = self._place()[0]
        self.btn_reply.setGeometry(self._map(self.REPLY_BTN).toRect())
        self.edit.setGeometry(self._map(self.REPLY).toRect())

    def showEvent(self, ev):
        super().showEvent(ev)
        self._anim.start()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._anim.stop()

    def _animate(self):
        if float(self.values.get("gauge_ratio") or 0.0) >= 1.0:
            self._frame += 1
            self.update(self._map(self.GAUGE_AREA).toAlignedRect())

    def _bg_pixmap(self):
        source = self._bg
        if source is None:
            return None
        size = self.size()
        if self._bg_scaled is None or self._bg_scaled.size() != size:
            sc = source.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x = (sc.width() - size.width()) // 2
            y = (sc.height() - size.height()) // 2
            self._bg_scaled = sc.copy(x, y, size.width(), size.height())
        return self._bg_scaled

    def paintEvent(self, ev):
        from neotja.player import look
        look.own_all(self)
        s, ox, oy = self._place()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        show = self.cfg.get("player_show_bg", True)
        vid = self._video_bg if show else None
        bg = self._bg_pixmap() if show and vid is None else None
        if vid is not None:
            from neotja.player.demo_video import draw_cover
            draw_cover(p, self.width(), self.height(), vid)
        elif bg is not None:
            p.drawPixmap(0, 0, bg)
        else:
            p.fillRect(self.rect(), NAVY)
        over = vid is not None or bg is not None
        if over:
            p.fillRect(self.rect(), QColor(18, 18, 19, 140))
        still = self._still_pixmap(over)
        todo = [n for n in self._plan if n != "gauge" and n not in self._inked]
        done = [n for n in todo if self._u(n) >= 1.0]
        if done:                        # 出終わった物は、動かない絵に描き込む
            q = QPainter(still)
            q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            q.translate(ox, oy)
            q.scale(s, s)
            for n in done:
                self._paint_part(q, n, 1.0)
            q.end()
            self._inked.update(done)
        p.drawPixmap(0, 0, still)
        p.translate(ox, oy)
        p.scale(s, s)
        for n in todo:
            u = self._u(n)
            if 0.0 < u < 1.0:
                self._paint_part(p, n, u)
        self._paint_gauge(p)
        p.end()

    def _still_pixmap(self, over):
        """動かない所をまとめて描いた絵(背景の動画の1コマごとに描き直さない)。"""
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, over, self.title_room)
        if self._still is not None and self._still_key == key:
            return self._still
        s, ox, oy = self._place()
        pm = QPixmap(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(QRectF(0, 0, self.width(), oy + 130 * s), QColor(28, 28, 29, 225 if over else 255))
        p.fillRect(QRectF(0, oy + 130 * s, self.width(), 3 * s), QColor(120, 120, 121))
        p.translate(ox, oy)
        p.scale(s, s)
        self._paint_head(p)
        self._paint_panel(p)
        self._paint_chart(p)
        self._paint_table(p)
        p.end()
        self._still, self._still_key, self._inked = pm, key, set()
        return pm

    def _paint_head(self, p):
        """曲名と副題。どちらも省略しない(縮め、足りなければ折る)。"""
        for text, px, edge, high, cy in (
                (self.title, 60, .15, 82, 48 if self.subtitle else 65),
                (self.subtitle, 28, .24, 40, 103)):
            if not text:
                continue
            size, lines = look.fit_text(text, title_font, px, self.title_room, high)
            top = cy - (len(lines) - 1) * size * look.LINE / 2
            for i, v in enumerate(lines):
                _kantei(p, 960, top + i * size * look.LINE, v, size, size * edge, align=.5)

    def _paint_panel(self, p):
        r, v = self.PANEL, self.values
        x, y = r.left(), r.top()
        p.fillRect(r, QColor(44, 44, 45))
        p.fillRect(QRectF(x, y, r.width(), 176), QColor(82, 82, 83))
        mark = course_mark(self.course)
        mr = QRectF(x + 18, y + 10, 72, 72)
        if mark is not None:
            p.drawPixmap(mr, mark, QRectF(mark.rect()))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(FALLBACK_MARK.get(self.course, "#e6248c")))
            p.drawEllipse(mr)
        name = SLOT_NAMES.get(self.course, self.course)
        _kantei(p, x + 104, y + 46, name, 42, 7)
        tx = x + 104 + QFontMetricsF(title_font(42)).horizontalAdvance(name) + 32
        if self.level is not None:
            star = "★%d" % self.level
            _kantei(p, tx, y + 46, star, 42, 7)
            tx += QFontMetricsF(title_font(42)).horizontalAdvance(star) + 32
        paint_option_icons(p, tx, y + 44, self.icons, 52)

        # スコア(自己ベストを超えたら上に帯)
        sx, sw, sy = x + 24, 440, y + 204
        p.fillRect(QRectF(sx, sy, sw, 170), QColor(24, 24, 25))
        # 良・可・不可・連打数・最大コンボ数
        nx, nw, high = x + 490, r.width() - 490 - 24, 74
        for i, (key, _text, _c) in enumerate(LABELS):
            ny = sy + i * high
            p.fillRect(QRectF(nx, ny, nw, high), QColor(62, 62, 63) if i % 2 == 0
                       else QColor(50, 50, 51))
            self._paint_label(p, i, nx + 16, ny + high / 2, 1.62, 0)
        if self._plate is not None:
            k = min(.95, 440 / self._plate.width(), 150 / self._plate.height())
            h = self._plate.height() * k
            p.drawPixmap(QRectF(sx, r.bottom() - 22 - h, self._plate.width() * k, h), self._plate,
                         QRectF(self._plate.rect()))

    def _paint_part(self, p, name, u):
        """出てくる部分を1つ。u = 1 なら出終わった絵。"""
        r, v = self.PANEL, self.values
        sx, sy, sw = r.left() + 24, r.top() + 204, 440
        keys = [k for k, _t, _c in LABELS]
        if name in keys:
            x, cy = r.right() - 46, sy + keys.index(name) * 74 + 37
            text = _fmt(v.get(name))
            half = QFontMetricsF(title_font(46)).horizontalAdvance(text) / 2
            reveal.pop(p, x - half, cy, u, lambda: _kantei(p, x, cy, text, 46, 12, align=1))
        elif name == "score":
            text, cy = _fmt(v.get("score")), sy + (107 if self.new_best() else 85)
            x = sx + sw / 2 - QFontMetricsF(title_font(74)).horizontalAdvance(text) / 2
            shown = reveal.rolling(text, u / 0.7, int(u * 24))
            reveal.pop(p, sx + sw / 2, cy, 1.0 if u < 0.7 else min(1.0, .3 + (u - .7) / .3 * .7),
                       lambda: _kantei(p, x, cy, shown, 74, 16), .3)
        elif name == "best":
            p.save()
            p.setClipRect(QRectF(sx, sy, sw * reveal.out(u), 44))
            p.fillRect(QRectF(sx, sy, sw, 44), look.SELECT)
            _kantei(p, sx + 16, sy + 22, "ベストスコア更新！", 26, color="#121213")
            if self.best is not None:
                _kantei(p, sx + sw - 14, sy + 22, "+" + _fmt(int(v.get("score") or 0) - self.best),
                        26, color="#121213", align=1)
            if u < 1.0:                 # 光が左から右へ通る
                p.fillRect(QRectF(sx + sw * reveal.out(u) - 90, sy, 90, 44),
                           QColor(255, 255, 255, int(230 * (1 - u))))
            p.restore()
        elif name == "rank":
            self._paint_rank(p, QRectF(sx + 20, sy + 196, 190, 163), u)
        elif name == "crown":
            self._paint_crown(p, QRectF(sx + 236, sy + 201, 178, 162), u)
        elif name == "chart":
            self._paint_bars(p, u)
        elif name == "table":
            self._paint_rows(p, u)

    def _paint_rank(self, p, r, u):
        sheet, c = _skin_pm("ScoreRank.png"), r.center()

        def draw():
            if sheet is not None:
                p.drawPixmap(r, sheet, QRectF(0, self.rank * 120, 140, 120))
            else:
                _kantei(p, c.x(), c.y(), RANKS[self.rank][0], 110, 16, RANKS[self.rank][1], .5)
        reveal.burst(p, c.x(), c.y(), 78, (u - reveal.HIT) / (1 - reveal.HIT), RANKS[self.rank][1])
        reveal.stamp(p, c.x(), c.y(), u, draw)

    def _paint_crown(self, p, r, u):
        pm, c = self.crown_pixmap(), r.center()
        if not self.crown:
            p.save()
            p.setOpacity(u)
            if self.values:
                draw_crown_outline(p, r, 1.6)
            p.restore()
            return

        def draw(white=0.0):
            if pm is None:
                draw_crown_fallback(p, r, self.crown)
                return
            p.drawPixmap(r, pm, QRectF(pm.rect()))
            if white > 0:
                p.save()
                p.setOpacity(white)
                p.drawPixmap(r, reveal.whiten(pm), QRectF(pm.rect()))
                p.restore()
        v = (u - reveal.HIT) / (1 - reveal.HIT)
        reveal.burst(p, c.x(), c.y(), 86, v, SHINE[self.crown],
                     {"silver": 0, "gold": 14, "rainbow": 22}[self.crown])
        reveal.stamp(p, c.x(), c.y(), u, lambda: draw(max(0.0, 1 - v * 3) if 0 <= v < 1 else 0.0))

    def _paint_label(self, p, i, x, cy, k, align):
        pm = _label_pm(i)
        if pm is None:
            _kantei(p, x, cy, LABELS[i][1], 25 * k if k > 1 else 24, 5 * k, LABELS[i][2], align)
            return
        w, h = pm.width() * k, pm.height() * k
        p.drawPixmap(QRectF(x - w * align, cy - h / 2, w, h), pm, QRectF(pm.rect()))

    def _paint_chart(self, p):
        """叩いたずれ。左が早い・右が遅い、明るい帯が良の幅。"""
        r = self.CHART
        p.fillRect(r, QColor(36, 36, 37, 238))
        mid, top, base = r.center().x(), r.top() + 34, r.top() + 366
        edge = GOOD_MS * 5.0
        p.fillRect(QRectF(mid - edge, top, edge * 2, base - top), QColor(56, 56, 57))
        p.setPen(QPen(QColor(235, 235, 236), 2))
        p.drawLine(QPointF(mid, top), QPointF(mid, base))
        p.setPen(QPen(QColor(150, 150, 151), 2, Qt.DashLine))
        for d in (-edge, edge):
            p.drawLine(QPointF(mid + d, top), QPointF(mid + d, base))
        look.text_at(p, r.left() + 30, r.top() + 36, "Analysis", 30, QColor(235, 235, 236))
        for x, right, name, col in ((r.left() + 30, False, "FAST", FAST),
                                    (r.right() - 30, True, "LATE", LATE)):
            look.text_at(p, x, base + 38, name, 28, col, right=right)
        look.text_mid(p, mid, base + 38, "Average", 28, QColor(190, 190, 191))

    def _paint_bars(self, p, u):
        """グラフの棒が真ん中から順に伸び、数が濃くなる。"""
        t = self.timing
        if t is None:
            return
        r = self.CHART
        mid, k, base = r.center().x(), 5.0, r.top() + 366
        most, n = max(t["bins"]), len(t["bins"]) // 2
        for i, v in enumerate(t["bins"]):
            ms = (i - n) * BIN_MS
            col = QColor(FAST if ms < 0 else LATE)
            if not -GOOD_MS <= ms < GOOD_MS:
                col = col.darker(200)
            late = abs(i - n + .5) / n * .4
            h = 310.0 * v / most * reveal.out((u - late) / .6) if v else 0.0
            p.fillRect(QRectF(mid + ms * k + 2, base - max(h, 3.0), BIN_MS * k - 4,
                              max(h, 3.0)), col)
        p.setPen(QPen(QColor(235, 235, 236), 2))        # 棒に隠れた線
        p.drawLine(QPointF(mid, r.top() + 34), QPointF(mid, base))
        p.setPen(QPen(QColor(150, 150, 151), 2, Qt.DashLine))
        for d in (-GOOD_MS * k, GOOD_MS * k):
            p.drawLine(QPointF(mid + d, r.top() + 34), QPointF(mid + d, base))
        p.save()
        p.setOpacity(min(1.0, u * 2))
        look.text_at(p, r.left() + 30, base + 82, str(t["fast"]), 42, FAST)
        look.text_at(p, r.right() - 30, base + 82, str(t["late"]), 42, LATE, right=True)
        look.text_mid(p, mid, base + 82, "%+.1fms" % t["mean"], 42, QColor(235, 235, 236))
        p.restore()

    def _paint_table(self, p):
        r = self.TABLE
        x, head = r.left(), 64
        p.fillRect(r, QColor(36, 36, 37, 238))
        look.text_at(p, x + 30, r.top() + head / 2 + 2, "Comment" if self.request else "Ranking",
                     30, QColor(235, 235, 236))
        if self.request:
            p.fillRect(QRectF(x, r.top() + head, r.width(), 104), QColor(50, 50, 51))
            p.fillRect(self.REPLY, QColor(24, 24, 25))
            return
        cols = (x + 440, x + 548, x + 650, x + 762)
        for i, cx in enumerate(cols):
            self._paint_label(p, i, cx, r.top() + head / 2 + 2, 1.0, .5)
        high = (r.height() - head) / 3
        for i in range(3):
            p.fillRect(QRectF(x, r.top() + head + i * high, r.width(), high - 4 if i < 2 else high),
                       QColor(50, 50, 51))

    def _paint_rows(self, p, u):
        """順位の行が右から1つずつ入る。"""
        r, head = self.TABLE, 64
        if self.request:
            self._paint_talk(p, u)
            return
        x, high = r.left(), (r.height() - head) / 3
        cols = (x + 440, x + 548, x + 650, x + 762)
        for i, row in enumerate(self.table[:3]):
            v = reveal.out((u - i * .2) / .6)
            if v > 0:
                p.save()
                p.setClipRect(r)
                p.setOpacity(v)
                p.translate(160 * (1 - v), 0)
                self._paint_row(p, i, row, x, r.top() + head + i * high, high, cols)
                p.restore()

    def _paint_talk(self, p, u):
        """送った人の名前とコメント、その下に自分の返事。"""
        from neotja.player.request_panel import RequestPanel
        q, r = self.request, self.TABLE
        mid = r.top() + 64 + 52
        for i, (text, cy) in enumerate(((q["comment"], mid), (q["reply"], self.REPLY.center().y()))):
            v = reveal.out((u - i * .25) / .6)
            if v <= 0:
                continue
            p.save()
            p.setClipRect(r)
            p.setOpacity(v)
            p.translate(160 * (1 - v), 0)
            x, ink = r.left() + 30, QColor(245, 245, 246)
            if i == 0:
                RequestPanel._who(p, x, mid - 26 if text else mid, q["sender"], 26,
                                  QColor(196, 196, 197), 700)
                cy = mid + 20
            else:
                x += 20
            if text:
                room = r.right() - 50 - x
                size, lines = look.fit_text(text, look.song_font, 34 if i else 32, room,
                                            74 if i else 54, keep=.5)
                look.draw_lines(p, x, cy - len(lines) * size * look.LINE / 2, lines, size,
                                look.song_font, ink)
            p.restore()

    def _paint_row(self, p, i, row, x, y, high, cols):
        r, me = self.TABLE, row[2]
        p.fillRect(QRectF(x, y, r.width(), high - 4 if i < 2 else high),
                   look.SELECT if me else QColor(50, 50, 51))
        cy, ink = y + high / 2, look.TEXT_ON if me else QColor(230, 230, 231)
        look.text_at(p, x + 30, cy, _ordinal(row[0]), 34, ink)
        p.fillRect(QRectF(x + 116, y + 20, 2, high - 44),
                   QColor(150, 150, 151) if me else QColor(100, 100, 101))
        _kantei(p, x + 140, cy, _fmt(row[1]["score"]), 46, color=ink.name())
        for (key, _t, _c), cx in zip(LABELS, cols):
            look.text_mid(p, cx, cy, str(row[1].get(key, 0)), 36, ink, width=100)

    # 魂ゲージ。素材の原点は虹のコマ(487x31)に合わせてある。
    GAUGE_K = (960 - 150) / 487.0
    GAUGE_AREA = QRectF(60, 190, 950, 180)

    def _paint_gauge(self, p):
        k = self.GAUGE_K
        gx, gy, bd = self.PANEL.left() + 28, self.PANEL.top() + 98, 8
        grown = self._u("gauge")
        ratio = max(0.0, min(1.0, float(self.values.get("gauge_ratio") or 0.0))) * grown
        cleared = bool(self.values.get("cleared")) and grown >= 1.0
        cut, low, w, h = 381 * k, 13 * k, 487 * k, 31 * k
        edge = QPainterPath()
        edge.setFillRule(Qt.WindingFill)
        edge.addRoundedRect(QRectF(gx - bd, gy + low - bd, w + bd * 2 + 60, h - low + bd * 2), 8, 8)
        edge.addRoundedRect(QRectF(gx + cut - bd, gy - bd, w - cut + bd * 2 + 60, h + bd * 2),
                            10, 10)
        p.fillPath(edge.simplified(), QColor(0, 0, 0))
        full = ratio >= 1.0
        rainbow = _skin_pm("Result_Rainbow/%d.png" % (self._frame % 41)) if full else None
        base, bar = _skin_pm("Result_Gauge_Base.png"), _skin_pm("Result_Gauge.png")
        filled = math.floor(ratio * 50 + 1e-6) / 50 * 487
        if rainbow is not None:
            p.drawPixmap(QRectF(gx, gy, w, h), rainbow, QRectF(rainbow.rect()))
        elif base is not None and bar is not None:
            p.drawPixmap(QRectF(gx, gy, w, h), base, QRectF(1, 3, 487, 31))
            p.drawPixmap(QRectF(gx, gy, filled * k, h), bar, QRectF(2, 4, filled, 31))
            p.drawPixmap(QRectF(gx + 384 * k, gy + 1.5 * k, 33 * k, 16 * k), bar,
                         QRectF(2 if cleared else 45, 39, 33, 16))
        else:
            p.fillRect(QRectF(gx, gy + low, filled * k, h - low), QColor("#ff5a3c"))
            if filled * k > cut:
                p.fillRect(QRectF(gx + cut, gy, filled * k - cut, h), QColor("#ffe24a"))
        sx, sy = gx + w + 46, gy + h / 2 + 2
        fire, soul = _skin_pm("Result_Soul_Fire.png"), _skin_pm("Result_Soul_Text.png")
        if full and fire is not None:
            p.drawPixmap(QRectF(sx - 111, sy - 97.5, 225, 196.5), fire,
                         QRectF(self._frame % 8 * 150, 0, 150, 131))
        flash = (self._clock() - self._t0 - self.GAUGE_S) / .45 if self._t0 is not None else 1.0
        if cleared:
            reveal.burst(p, sx, sy, 44, flash, "#ffb43c")
        if soul is not None:
            p.drawPixmap(QRectF(sx - 36, sy - 36, 72, 72), soul,
                         QRectF(37 if cleared else 0, 0, 37, 37))
        else:
            _kantei(p, sx, sy, "魂", 52, 8, "#ffffff" if cleared else "#8c8c8c", .5)
