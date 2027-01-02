"""選曲の見た目(左に選んでいるものを大きく、右に斜めの札)。

一覧の中身・選ぶ・決める・並べ替えは LibraryView と RowList の仕組みのままで、
ここはいまの一覧を1枚に描き、マウスの操作をその行へ渡すだけ。行の部品を
1つずつ描かないので、曲が何百あっても重さは変わらない。

寸法は 1920x1080 の絵の数(上の帯 look.BAND_H を含む)。倍率 s を掛けて描く。
"""
import math
import os
import time
from collections import OrderedDict

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (QColor, QFontMetricsF, QImageReader, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF)
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from neotja.player import look, song_lists

#: 斜めの傾き(下へ 1 進むと左へこれだけ)。
K = 0.157
#: 左の面の右の端・札の左の端(絵の上の端での x)。
EDGE, ROW_X = 930, 985
#: 札の高さ(普段・選んだとき)と間。
ROW_H, BIG_H, GAP = 88, 150, 16
#: 選んだ札が左へ出る長さ。
OUT = 34
#: 「戻る」の札。
BACK = QColor(0x24, 0x50, 0x6a)
ROW = QColor(40, 40, 41)
#: 曲ではない行(並び替え)を選んだときの色。選ぶ板と同じ青。
BLUE = QColor(0x1f, 0x6f, 0xc4)
#: 色の無い一覧の、面の境の線。
PLAIN = QColor(138, 138, 140)
#: 送る動きのやわらかさ(大きいほど速い)。
SOFT = 20.0
#: 選んでから大きな絵を読み始めるまで(ms)。続けて送るあいだは読まない。
ART_DELAY_MS = 120
ART_KEEP = 16
#: 覚えておく曲名の絵の数。
TEXT_KEEP = 24

#: 自己ベストの点の右の端と、王冠の真ん中(窓の右の端から)。
SCORE_X, CROWN_X = 300, 238


class _ArtWorker(QThread):
    """選んだ曲の背景とジャケットを読む(絵だけ)。"""

    loaded = Signal(str, object, object)

    def __init__(self, cfg, path, parent=None):
        super().__init__(parent)
        from neotja.player import thumbs
        self.cfg = thumbs.art_snapshot(cfg)
        self.path = path

    @staticmethod
    def _read(path, size):
        if not path:
            return None
        r = QImageReader(path)
        r.setAutoTransform(True)
        sz = r.size()
        if sz.isValid() and sz.width() > 0 and sz.height() > 0:
            k = max(size.width() / sz.width(), size.height() / sz.height())
            if k < 1.0:
                r.setScaledSize(QSize(max(1, round(sz.width() * k)),
                                      max(1, round(sz.height() * k))))
        img = r.read()
        return None if img.isNull() else img

    def run(self):
        from neotja.chart_art import existing_art
        jacket = bg = None
        try:
            jacket = self._read(existing_art(self.cfg, self.path, "jacket"), QSize(600, 600))
            bg = self._read(existing_art(self.cfg, self.path, "background"), QSize(1920, 1080))
        except Exception:  # noqa: BLE001 — 絵が無いのと同じ
            pass
        self.loaded.emit(self.path, jacket, bg)


class _CountWorker(QThread):
    """フォルダの中の曲の数を裏で数え、全部そろってから1度に渡す。"""

    counted = Signal(object)

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.paths = list(paths)
        self._stop = False

    def cancel(self):
        self._stop = True

    def _count(self, root):
        n, left = 0, [root]
        while left and not self._stop:
            try:
                with os.scandir(left.pop()) as it:
                    for e in it:
                        if e.name[-4:].lower() == ".tja":
                            n += 1
                        elif e.is_dir(follow_symlinks=False):
                            left.append(e.path)
            except OSError:
                continue
        return n

    def run(self):
        out = {path: self._count(path) for path in self.paths if not self._stop}
        if not self._stop:
            self.counted.emit(out)


def _plain(text):
    """ボタンの字から、前に付けた印(＋ ▶)を外す。"""
    return text.lstrip("＋▶ 　").strip()


def _lively(color):
    """暗い面の上の細い線でも見えるように、暗すぎるジャンルの色を明るくする。"""
    c = QColor(color)
    h, s, v, _a = c.getHsv()
    return QColor.fromHsv(max(0, h), s, max(v, 170)) if s > 30 else c


class SongStage(QWidget):
    """LibraryView の上に重ねる、選曲の絵。"""

    def __init__(self, lib):
        super().__init__(lib)
        self.lib = lib
        self.setObjectName("songStage")
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)
        #: いま描いている行の部品と、選んでいる番目。
        self.items = []
        self.index = -1
        self._key = None
        #: 選んでいる所・見ている所(動いているあいだは端数)とその速さ。
        self._sel = [0.0, 0.0]
        self._view = [0.0, 0.0]
        self._goal = self._view_goal = 0.0
        self._enter = 0.0
        #: 選んだ札の大きさの出具合(何も選んでいなければ 0)。
        self._grow = 0.0
        self._last = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(6)
        self._timer.timeout.connect(self._tick)
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(0)
        self._sync_timer.timeout.connect(self.sync)
        self._art = OrderedDict()       # 道 → (ジャケット, 背景)
        self._jackets = {}              # 道 → ジャケットのファイルがあるか
        self._art_late = ""             # 動いているあいだに届いた曲(止まってから出す)
        self._art_worker = None
        self._art_timer = QTimer(self)
        self._art_timer.setSingleShot(True)
        self._art_timer.setInterval(ART_DELAY_MS)
        self._art_timer.timeout.connect(self._load_art)
        self._counts = {}
        self._want_counts = set()
        self._count_worker = None
        #: 左の大きな曲名の絵。止まっているあいだに、前後の曲のぶんも作っておく。
        self._texts = OrderedDict()
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(4)
        self._text_timer.timeout.connect(self._make_texts)
        self._left = None               # 左の面を描いた絵
        self._left_key = None
        #: 止まっている札の絵と、行の中身(どちらも描くたびに作り直さない)。
        self._sprites = OrderedDict()
        self._sprite_env = None
        self._desc = {}
        self._save_rect = self._jacket_rect = None
        self._press = None
        self._drag = None               # 並べ替え: (行, 落とす番目)
        self.drop_hot = False

    # --- 中身 ------------------------------------------------------------
    def touch(self):
        """一覧や選んでいるものが変わった。まとめて1回だけ読み直す。"""
        if not self._sync_timer.isActive():
            self._sync_timer.start()

    def sync(self):
        lib = self.lib
        items = lib.stage_items()
        cur = lib.stage_current()
        index = next((i for i, w in enumerate(items) if w is cur), -1)
        key = lib.stage_key()
        rest = index
        if rest < 0:            # まだ何も選んでいない: 最初の中身が真ん中
            rest = next((i for i, w in enumerate(items) if lib.stage_is_content(w)), 0)
        if key != self._key:
            self._key = key
            self._snap(rest)
            self._grow = 1.0 if index >= 0 else 0.0
        elif len(items) != len(self.items) or any(a is not b for a, b in zip(items, self.items)):
            old = self.items[int(round(self._goal))] if (
                0 <= int(round(self._goal)) < len(self.items)) else None
            at = next((i for i, w in enumerate(items) if w is old), None)
            if at is None or self.index < 0:
                self._snap(rest)
            else:               # 行が増えた・並べ替わった: 同じ行のまま、場所だけずらす
                d = at - self._goal
                self._sel[0] += d
                self._view[0] += d
                self._goal += d
                self._view_goal += d
        self.items, moved = items, index != self.index
        self.index = index
        if rest != self._goal or moved:
            self._goal = self._view_goal = float(rest)
            for a in (self._sel, self._view):       # 端から端へは、近くまで飛ばす
                if abs(a[0] - rest) > 6:
                    a[0] = rest + math.copysign(6, a[0] - rest)
            self._run()
        path = self._song_path()
        if path and path not in self._art:
            self._art_timer.start()
        self._count()
        self._desc = {}
        self.update()

    def _snap(self, at):
        self._goal = self._view_goal = float(at)
        self._sel = [float(at), 0.0]
        self._view = [float(at), 0.0]

    def enter(self, step):
        """一覧を替えた。札が横から入ってくる。"""
        self._enter = 150.0 * step
        self._run()

    def _run(self):
        if not self._timer.isActive():
            self._last = time.perf_counter()
            self._timer.start(look.tick_ms(self))

    def _tick(self):
        now = time.perf_counter()
        self.step(min(0.05, now - self._last))
        self._last = now

    def step(self, dt):
        e = math.exp(-SOFT * dt)
        busy = False
        for a, goal in ((self._sel, self._goal), (self._view, self._view_goal)):
            d = a[0] - goal
            k = a[1] + SOFT * d
            a[0] = goal + (d + k * dt) * e
            a[1] = (a[1] - SOFT * k * dt) * e
            if abs(a[0] - goal) < 0.002 and abs(a[1]) < 0.05:
                a[0], a[1] = goal, 0.0
            else:
                busy = True
        self._enter *= e
        want = 1.0 if self.index >= 0 else 0.0
        self._grow = want + (self._grow - want) * e
        if abs(self._grow - want) < 0.002:
            self._grow = want
        else:
            busy = True
        if abs(self._enter) < 0.5:
            self._enter = 0.0
        else:
            busy = True
        if not busy:
            self._timer.stop()
            self._art_late = ""
            self._text_timer.start()
        self.update()

    def _text_of(self, row):
        """曲の行 → (曲名の絵, 高さの真ん中)。絵はまだできていないことがある。"""
        s, dpr = self._s(), self.devicePixelRatioF()
        room, high, px, sub = look.HEAD
        args = (room * s, high * s, row.info.get("title") or "",
                row.info.get("subtitle") or "", px * s, sub * s, s)
        got = self._texts.get((args, dpr))
        if got is None:
            got = self._texts[args, dpr] = look.SongText(args, dpr)
            while len(self._texts) > TEXT_KEEP:
                self._texts.popitem(last=False)
        else:
            self._texts.move_to_end((args, dpr))
        return got, ((700 if self._has_jacket(row) else 500) - 10 - look.BAND_H) * s

    def _has_jacket(self, row):
        """ジャケットのある曲か。読み込む前からわかる(届いたときに曲名が動かないように)。"""
        if row.path in self._art:
            have = self._art[row.path][0] is not None
        else:
            have = self._jackets.get(row.path)
            if have is None:
                from neotja.chart_art import existing_art
                have = self._jackets[row.path] = bool(existing_art(self.lib.cfg, row.path, "jacket"))
        return have or row.thumb.pixmap is not None

    def _make_texts(self):
        """曲名の絵を少しずつ作る。動いているあいだは、いまの曲のぶんだけ。"""
        cur = self._song_row()
        if cur is None or not self.isVisible():
            return
        moving = self._timer.isActive()
        until = time.perf_counter() + 0.003
        for d in (0,) if moving else (0, 1, -1, 2, -2, 3, -3):
            i = self.index + d
            w = self.items[i] if 0 <= i < len(self.items) else None
            if w is None or not hasattr(w, "thumb"):
                continue
            text = self._text_of(w)[0]
            if text.pm is not None:
                continue
            if text.work(until) and d == 0:
                self.update()
            if time.perf_counter() >= until:
                self._text_timer.start()
                return

    def _song_path(self):
        w = self.items[self.index] if 0 <= self.index < len(self.items) else None
        return w.path if w is not None and hasattr(w, "thumb") else ""

    # --- 絵・数を裏で読む -------------------------------------------------
    def _load_art(self):
        path = self._song_path()
        if not path or path in self._art or self._art_worker is not None:
            return              # 読んでいる途中なら、終わってから次
        w = _ArtWorker(self.lib.cfg, path, self)
        w.loaded.connect(self._on_art)
        w.finished.connect(self._art_done)
        self._art_worker = w
        w.start()

    def _on_art(self, path, jacket, bg):
        self._art[path] = tuple(None if i is None else QPixmap.fromImage(i)
                                for i in (jacket, bg))
        while len(self._art) > ART_KEEP:
            self._art.popitem(last=False)
        if path == self._song_path():
            if self._timer.isActive():
                self._art_late = path
            self.update()

    def _art_done(self):
        w, self._art_worker = self._art_worker, None
        if w is not None:
            w.deleteLater()
        path = self._song_path()
        if path and path not in self._art:
            self._load_art()

    def forget_art(self, path):
        """背景・ジャケットを指定し直した曲。"""
        self._art.pop(path, None)
        self._jackets.pop(path, None)
        self.touch()

    def reload(self):
        """絵を忘れて、曲の数を数え直す(設定の「曲を再読み込み」)。"""
        self._art.clear()
        self._jackets.clear()
        old = list(self._counts)
        if self._count_worker is not None:
            self._counts.clear()        # 数えている途中: 終わってから数え直す
        self.count_folders(old)
        self.touch()

    def busy(self):
        return self._count_worker is not None or self._art_worker is not None

    def _count(self):
        """いまの一覧のフォルダで、まだ数えていないもの。"""
        self.count_folders([p for p in (self._folder_of(w) for w in self.items)
                            if p and p not in self._counts])

    def count_folders(self, paths):
        """数える。数え直しのあいだは前の数を出したままにする。"""
        self._want_counts.update(p for p in paths if p)
        if self._count_worker is not None or not self._want_counts:
            return
        w = _CountWorker(self._want_counts, self)
        self._want_counts = set()
        w.counted.connect(self._on_counts)
        w.finished.connect(self._count_done)
        self._count_worker = w
        w.start()

    def _on_counts(self, got):
        self._counts.update(got)
        self._desc = {}
        self.update()

    def _count_done(self):
        w, self._count_worker = self._count_worker, None
        if w is not None:
            w.deleteLater()
        self._want_counts -= set(self._counts)
        self.count_folders(())

    def shutdown(self):
        from neotja.player.library_view import detach_worker
        self._timer.stop()
        self._sync_timer.stop()
        self._art_timer.stop()
        self._text_timer.stop()
        if self._count_worker is not None:
            self._count_worker.finished.disconnect()
            self._count_worker.counted.disconnect()
            detach_worker(self._count_worker)
            self._count_worker = None
        if self._art_worker is not None:
            self._art_worker.finished.disconnect()
            self._art_worker.loaded.disconnect()
            detach_worker(self._art_worker)
            self._art_worker = None

    @staticmethod
    def _folder_of(w):
        """曲の数を出すフォルダ。無ければ ""。"""
        from neotja.player.library_view import FolderRow, GenreRow
        if isinstance(w, (FolderRow, GenreRow)) or getattr(w, "kind", "") == "folder":
            return getattr(w, "path", "") or ""
        return ""

    #: (道, コース) → (自己ベストの点, 王冠) か None。PlayerHost が入れる。
    best_of = staticmethod(lambda _path, _course: None)

    def describe(self, w):
        """行の部品 → 描くもの。song は勘亭流で書く(曲・ジャンル・フォルダ・
        プレイリストの名前)。ボタンの字はスーラのまま。"""
        from neotja.player.library_view import (BackRow, CategoryHead, DanSetRow, GenreRow,
                                                PlaylistSongRow, SongRow)
        from neotja.player.playlist_view import PlaylistRow
        d = {"text": "", "right": "", "chip": None, "song": False, "back": False, "dim": False,
             "num": "", "flash": False, "head": False, "tool": False, "score": "",
             "crown": None, "icon": ""}
        if isinstance(w, BackRow):
            d.update(text="戻る", back=True)
        elif isinstance(w, SongRow):
            c = w.course_cell
            d.update(text=w.info.get("title") or "", song=True, dim=w.missing,
                     right="ファイルなし" if w.missing else
                     ("★%d" % c.level if c.level is not None else ""),
                     flash=w._flash or w.held,
                     num=str(w.index + 1) if isinstance(w, PlaylistSongRow) else "")
            best = self.best_of(w.path, c.course) if c.course and not w.missing else None
            if best is not None:
                d.update(score="{:,}".format(best[0]), crown=best[1])
        elif isinstance(w, PlaylistRow):
            d.update(text=w.pl.get("title") or "", song=True, right="%d曲" % len(w.pl.get("items") or ()),
                     icon="playlists")
        elif isinstance(w, CategoryHead):
            d.update(text=w.name, song=True, head=True, right="▶" if w.collapsed else "▼")
        elif isinstance(w, DanSetRow):
            d.update(text=w.name, song=True, icon="dans", right=(
                "%d / %d段位" % (w.count, w.count + w.failed) if w.failed else "%d段位" % w.count))
        elif isinstance(w, GenreRow):
            d.update(text=w.name, song=True, chip=w.color())
        elif hasattr(w, "name"):
            d.update(text=w.name, song=True)
        elif isinstance(w, QPushButton):
            # 曲ではない行(ボタン)は、縁だけの札にして左に印を付ける。
            d.update(text=_plain(w.text()), chip=getattr(w, "dot_color", None),
                     icon=getattr(w, "stage_icon", "") or getattr(w, "kind", ""),
                     right=getattr(w, "stage_right", ""),
                     tool=not self._folder_of(w))
        folder = self._folder_of(w)
        if folder:
            d.update(song=True, icon="folder")
        if folder in self._counts:
            d["right"] = "%d曲" % self._counts[folder]
        return d

    # --- 並び ------------------------------------------------------------
    def _s(self):
        return max(0.3, min(self.width() / 1920.0,
                            self.height() / float(1080 - look.BAND_H)))

    def _top(self, i):
        """i 番目の札の上の端(0番目の上の端から。絵の数)。"""
        return i * (ROW_H + GAP) + ((BIG_H - ROW_H) * self._grow
                                     * max(0.0, min(1.0, i - self._sel[0])))

    def _height(self, i):
        return ROW_H + (BIG_H - ROW_H) * self._weight(i)

    def _weight(self, i):
        return max(0.0, 1.0 - abs(i - self._sel[0])) * self._grow

    def _mid(self, v):
        lo = math.floor(v)
        a = self._top(lo) + self._height(lo) / 2
        b = self._top(lo + 1) + self._height(lo + 1) / 2
        return a + (b - a) * (v - lo)

    def _rows(self):
        """見えている札 (番目, x, y, h, 選ばれ具合)。画面の数。"""
        s = self._s()
        yc = self.height() / 2 - 6 * s
        base = self._mid(self._view[0])
        out = []
        for i in range(len(self.items)):
            h = self._height(i) * s
            y = yc + (self._top(i) - base) * s
            if y + h < 0:
                continue
            if y > self.height():
                break
            t = self._weight(i)
            x = (ROW_X - K * (y / s + look.BAND_H) - OUT * t) * s + self._enter * s
            out.append((i, x, y, h, t))
        return out

    def row_at(self, pos):
        """その場所の札の番目。無ければ -1。"""
        for i, x, y, h, _t in self._rows():
            if y <= pos.y() < y + h and pos.x() >= x - (pos.y() - y) * K:
                return i
        return -1

    # --- マウス ----------------------------------------------------------
    def mousePressEvent(self, ev):
        pos = ev.position()
        if ev.button() == Qt.RightButton:
            return
        if ev.button() != Qt.LeftButton:
            super().mousePressEvent(ev)
            return
        self._press = None
        song = self._song_row()
        if song is not None and self._save_rect is not None and self._save_rect.contains(pos):
            song.btn_star.click()
            self.touch()
            return
        if song is not None and self._jacket_rect is not None and self._jacket_rect.contains(pos):
            song.mark_clicked.emit(song.path)       # 試聴を止める・流し直す
            return
        i = self.row_at(pos)
        if i < 0:
            self.lib.focus_current()
            return
        from neotja.player.library_view import PlaylistSongRow
        if isinstance(self.items[i], PlaylistSongRow):
            self._press = (i, pos)                  # 離したら選ぶ・動かしたら並べ替え
            return
        self.lib.stage_click(self.items[i])

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        if self._press is not None and ev.buttons() & Qt.LeftButton:
            i, at = self._press
            if self._drag is None and abs(pos.y() - at.y()) >= QApplication.startDragDistance():
                self._drag = (self.items[i], self.items[i].index)
            if self._drag is not None:
                self._drag = (self._drag[0], self._drop_index(pos))
                self.update()
            return
        on = self.row_at(pos) >= 0 or any(
            r is not None and r.contains(pos) for r in (self._save_rect, self._jacket_rect))
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

    def _drop_index(self, pos):
        """落とす先(元の並びでの「この前」の番目)。"""
        last = 0
        for i, _x, y, h, _t in self._rows():
            n = getattr(self.items[i], "index", None)
            if n is None:
                continue
            if pos.y() < y + h / 2:
                return n
            last = n + 1
        return last

    def mouseReleaseEvent(self, ev):
        press, self._press = self._press, None
        drag, self._drag = self._drag, None
        if ev.button() != Qt.LeftButton or press is None:
            return
        self.update()
        if drag is not None:
            src, before = drag[0].index, drag[1]
            dst = before - 1 if before > src else before
            if dst != src:
                self.lib.move_playlist_item(src, dst)
            return
        if press[0] < len(self.items):
            self.lib.stage_click(self.items[press[0]])

    def contextMenuEvent(self, ev):
        i = self.row_at(QPointF(ev.pos()))
        if i >= 0:
            w, at = self.items[i], ev.globalPos()
            if w.contextMenuPolicy() == Qt.CustomContextMenu:
                w.customContextMenuRequested.emit(w.mapFromGlobal(at))
            else:
                w.contextMenuEvent(ev)
        ev.accept()

    def wheelEvent(self, ev):
        """見る所だけを送る(選んでいる曲はそのまま)。"""
        d = ev.angleDelta().y()
        if d and self.items:
            self._view_goal = max(0.0, min(len(self.items) - 1.0,
                                           round(self._view_goal) - d / 120.0 * 2))
            self._run()
        ev.accept()

    def _song_row(self):
        w = self.items[self.index] if 0 <= self.index < len(self.items) else None
        return w if w is not None and hasattr(w, "thumb") else None

    # --- 描く ------------------------------------------------------------
    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.FontChange:
            self._left_key = self._sprite_env = None
            self._texts.clear()
            self.update()

    def paintEvent(self, ev):
        look.own_all(self)
        s = self._s()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), look.BASE)
        env = (self.width(), self.height(), self.devicePixelRatioF())
        if env != self._sprite_env:
            self._sprite_env = env
            self._sprites.clear()
        for row in self._rows():
            self._paint_row(p, s, *row)
        self._paint_drop(p, s)
        key = env + self._left_sign()
        if self._left is None or self._left_key != key:
            self._left = self._paint_left(s, key)
            self._left_key = key
            self._last = time.perf_counter()    # 描いた時間のぶん、動きを飛ばさない
        p.drawPixmap(0, 0, self._left)
        song = self._song_row()
        if song is not None:
            text, cy = self._text_of(song)
            if text.pm is not None or not self._timer.isActive() and text.work():
                text.paint(p, 84 * s, cy)
            self._text_timer.start()
        if self.drop_hot:
            p.setPen(QPen(QColor(127, 227, 255), 8 * s))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self.rect())
        p.end()

    def _described(self, w):
        d = self._desc.get(w)
        if d is None:
            d = self._desc[w] = self.describe(w)
        if hasattr(w, "_flash"):
            d["flash"] = w._flash or getattr(w, "held", False)
        return d

    def _left_sign(self):
        """左の面に出ているもの。同じなら描き直さない。"""
        cur = self.items[self.index] if 0 <= self.index < len(self.items) else None
        d = tuple(v for v in self._described(cur).values()
                  if not isinstance(v, QColor)) if cur is not None else ()
        song = self._song_row()
        if song is not None:
            c, pm = song.course_cell, song.thumb.pixmap
            d += (song.path, song.info.get("subtitle"), c.course, c.level,
                  bool(getattr(song, "_saved", False)), song.path in self._art and song.path != self._art_late,
                  0 if pm is None else pm.cacheKey())
        jacket = getattr(cur, "jacket", None)
        if jacket is not None and jacket.pixmap is not None:
            d += (jacket.pixmap.cacheKey(),)
        return (id(cur), self.lib.stage_title(), self.lib.stage_sub()) + d

    def _paint_row(self, p, s, i, x, y, h, t):
        """止まっている札は覚えた絵を置くだけ。大きさが変わる途中の札は描く。"""
        d = self._described(self.items[i])
        if 0.0 < t < 1.0:
            self._draw_row(p, s, d, x, y, h, t, float(self.width()))
            return
        key = (t,) + tuple(v.rgb() if isinstance(v, QColor) else v for v in d.values())
        got = self._sprites.get(key)
        if got is None:
            got = self._sprites[key] = self._sprite(s, d, h, t)
            while len(self._sprites) > 160:
                self._sprites.popitem(last=False)
        else:
            self._sprites.move_to_end(key)
        left, right, pad = got
        dpr = self._sprite_env[2]
        px = round((x - pad) * dpr) / dpr
        py = round(y * dpr) / dpr
        p.drawPixmap(QPointF(px, py), left)
        if right is not None:
            p.drawPixmap(QPointF(self.width() - right.width() / dpr, py), right)

    def _sprite(self, s, d, h, t):
        """(札の絵, 右の字の絵, 札の絵の左の余白)。札は窓の右へはみ出す長さで作る。"""
        dpr = self._sprite_env[2]
        pad = h * K + 2
        # いちばん右に寄ったとき(上の端)の左の端。曲名の省略はここに合わせる。
        x = (ROW_X - K * look.BAND_H) * s
        room = self.width() - x
        out = []
        for part, width in (("left", self.width() - (ROW_X - K * 1080 - OUT - 150) * s + pad),
                            ("right", (620 if d["score"] else 420) * s)):
            if part == "right" and not d["right"]:
                out.append(None)
                continue
            pm = QPixmap(max(1, int(math.ceil(width * dpr))), max(1, int(math.ceil((h + 1) * dpr))))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            if part == "left":
                self._draw_row(q, s, d, pad, 0.0, h, t, pad + room, "left", width)
            else:
                self._draw_row(q, s, d, 0.0, 0.0, h, t, pm.width() / dpr, "right")
            q.end()
            out.append(pm)
        return out[0], out[1], pad

    def _draw_row(self, p, s, d, x, y, h, t, right, part="", edge=None):
        """札を1枚描く。right は右の字の基準(窓の右の端)、edge は塗りの右の端。
        part が "left" なら右の字を、"right" なら右の字のほかを描かない。"""
        on = t
        fill = look.mix(BACK if d["back"] else ROW, look.SELECT, on)
        ink = look.mix(QColor(225, 225, 226), look.TEXT_ON, on)
        if d["tool"]:           # 曲ではない行: 塗らずに縁だけ。選ぶと青
            fill, ink = look.mix(look.BASE, BLUE, on), QColor(235, 235, 236)
        if d["dim"]:
            ink = look.mix(ink, fill, 0.55)
        if d["flash"]:
            fill = look.mix(fill, QColor(127, 227, 255), 0.45)
        end = (right if edge is None else edge) + 2
        if part != "right":
            poly = QPainterPath()
            poly.addPolygon(QPolygonF([QPointF(x, y), QPointF(end, y),
                                       QPointF(end, y + h), QPointF(x - h * K, y + h)]))
            p.fillPath(poly, look.BASE if d["head"] and on < 0.01 else fill)
            if d["tool"]:
                p.setPen(QPen(look.mix(QColor(110, 110, 111), BLUE, on), max(1.0, 2.5 * s)))
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(QPolygonF([QPointF(end, y + 1), QPointF(x, y + 1),
                                          QPointF(x - h * K, y + h - 1), QPointF(end, y + h - 1)]))
        if part == "right":
            look.text_at(p, right - 60 * s, y + h / 2, d["right"],
                         (36 + 18 * t) * s * (.6 if d["dim"] else .85), ink, right=True)
            self._draw_best(p, s, d, y + h / 2, t, right, ink, fill)
            return
        if d["chip"] is not None:
            w = 16 * s
            c = QPainterPath()
            c.addPolygon(QPolygonF([QPointF(x, y), QPointF(x + w, y),
                                    QPointF(x + w - h * K, y + h), QPointF(x - h * K, y + h)]))
            p.fillPath(c, _lively(d["chip"]))
        cy = y + h / 2
        px = (36 + 18 * t) * s
        tx = x + 48 * s
        if d["back"]:
            r = h * .17
            p.setPen(QPen(ink, h * .075, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            ax = x + 56 * s
            p.drawPolyline(QPolygonF([QPointF(ax + r, cy - r * 1.25), QPointF(ax - r * .3, cy),
                                      QPointF(ax + r, cy + r * 1.25)]))
            tx = ax + r + 26 * s
        if d["icon"] and d["icon"] != "sort":
            r = h * .2
            look.draw_icon(p, d["icon"], tx + r * 1.1, cy, r * 1.15, ink, fill=d["icon"] == "play")
            tx += r * 2.2 + 26 * s
        elif d["icon"]:         # 上下の矢印
            r = h * .2
            p.setPen(QPen(ink, h * .05, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            for ax, e in ((tx + r * .5, -1), (tx + r * 1.7, 1)):
                p.drawLine(QPointF(ax, cy - r), QPointF(ax, cy + r))
                p.drawPolyline(QPolygonF([QPointF(ax - r * .45, cy + e * r * .5),
                                          QPointF(ax, cy + e * r),
                                          QPointF(ax + r * .45, cy + e * r * .5)]))
            tx += r * 2.2 + 26 * s
        if d["num"]:
            look.text_at(p, tx, cy, d["num"], px * .62, look.mix(ink, fill, .35))
            tx += 64 * s
        if d["right"] and not part:
            look.text_at(p, right - 60 * s, cy, d["right"], px * (.6 if d["dim"] else .85), ink,
                         right=True)
            self._draw_best(p, s, d, cy, t, right, ink, fill)
        font = look.song_font if d["song"] else look.ui_font
        size, lines = self._title_fit(s, d, t)
        if len(lines) == 1:
            look.text_at(p, tx, cy, lines[0], size, ink, font=font)
        else:
            look.draw_lines(p, tx, cy - len(lines) * size * look.LINE / 2, lines, size, font, ink)

    def _title_fit(self, s, d, t):
        """札の曲名の (字の大きさ, 行)。札は斜めに並ぶので、いまの左の端から
        測ると動いているあいだと止まったあとで大きさが変わる。いつもいちばん
        狭い所(上の端)で測り、選ばれていく途中は前後の大きさのあいだを取る。"""
        if 0.0 < t < 1.0:
            a, b = self._title_fit(s, d, 0.0), self._title_fit(s, d, 1.0)
            return a[0] + (b[0] - a[0]) * t, (b if t >= .5 else a)[1]
        h = (ROW_H + (BIG_H - ROW_H) * t) * s
        px = (36 + 18 * t) * s
        left = (ROW_X - K * look.BAND_H + 48 - OUT * t) * s     # 選ぶと左へ出る
        if d["back"]:
            left += 34 * s + h * .17
        if d["icon"]:
            left += h * .44 + 26 * s
        if d["num"]:
            left += 64 * s
        rx = self.width() - 60 * s
        if d["score"]:
            rx = self.width() - (SCORE_X + 24) * s - QFontMetricsF(
                look.ui_font(self._score_px(t) * s)).horizontalAdvance(d["score"])
        elif d["right"]:
            k = (.84 if d["tool"] else 1) * (.6 if d["dim"] else .85)
            rx -= QFontMetricsF(look.ui_font(px * k)).horizontalAdvance(d["right"]) + 40 * s
        size = px * (1 if d["song"] else .94 * .84 if d["tool"] else .94)
        return look.fit_text(d["text"], look.song_font if d["song"] else look.ui_font, size,
                             max(20.0, rx - left), h * .9)

    @staticmethod
    def _score_px(t):
        return 27 + 8 * t

    def _draw_best(self, p, s, d, cy, t, right, ink, fill):
        """自己ベストの点と王冠(★の左。桁や王冠の有無で動かない列)。"""
        if not d["score"]:
            return
        from neotja.player.results import paint_crown
        look.text_at(p, right - SCORE_X * s, cy, d["score"], self._score_px(t) * s,
                     look.mix(ink, fill, .3 * (1 - t)), right=True)
        w = (62 + 36 * t) * s
        paint_crown(p, QRectF(right - CROWN_X * s - w / 2, cy - w * .455, w, w * .91), d["crown"])

    def _paint_drop(self, p, s):
        if self._drag is None:
            return
        for i, x, y, h, _t in self._rows():
            n = getattr(self.items[i], "index", None)
            if n is not None and self._drag[1] in (n, n + 1):
                at = y - GAP * s / 2 if self._drag[1] == n else y + h + GAP * s / 2
                if self._drag[1] == n + 1 and i + 1 < len(self.items):
                    continue
                p.fillRect(QRectF(x, at - 2 * s, self.width() - x, 4 * s), QColor(127, 227, 255))
                return

    # 左の面
    def _plane(self, s, x0):
        """絵の上の端で x0 を通る斜めの線の、面の上と下での x。"""
        b = look.BAND_H
        return (x0 - K * b) * s, (x0 - K * b) * s - K * self.height()

    def _paint_left(self, s, key):
        dpr = key[2]
        w_all = int(EDGE * s) + 30
        pm = QPixmap(max(1, int(w_all * dpr)), max(1, int(key[1] * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        h = float(self.height())
        a, b = self._plane(s, EDGE)
        plane = QPainterPath()
        plane.addPolygon(QPolygonF([QPointF(0, 0), QPointF(a, 0), QPointF(b, h), QPointF(0, h)]))
        p.fillPath(plane, look.PLANE)
        self._save_rect = self._jacket_rect = None
        song = self._song_row()
        cur = self.items[self.index] if 0 <= self.index < len(self.items) else None
        color = None
        if song is not None:
            color = self._paint_song(p, s, song, plane)
        else:
            color = self._paint_item(p, s, cur)
        line = QPainterPath()
        line.addPolygon(QPolygonF([QPointF(a, 0), QPointF(a + 16 * s, 0),
                                   QPointF(b + 16 * s, h), QPointF(b, h)]))
        p.fillPath(line, _lively(color) if color else PLAIN)
        p.end()
        return pm

    def _paint_song(self, p, s, row, plane):
        from neotja.player.canvas import paint_mark
        from neotja.player.difficulty import draw_outlined
        from neotja.player.library_view import genre_color
        dy = look.BAND_H
        x = 84 * s
        jacket, bg = (None, None) if row.path == self._art_late else self._art.get(
            row.path, (None, None))
        small = jacket or row.thumb.pixmap
        if bg is not None:
            p.save()
            p.setClipPath(plane)
            H = float(self.height())
            k = max(H / bg.height(), EDGE * s / bg.width())
            bw, bh = bg.width() * k, bg.height() * k
            p.drawPixmap(QRectF((EDGE - 100) * s / 2 - bw / 2, (H - bh) / 2, bw, bh), bg,
                         QRectF(bg.rect()))
            p.fillRect(QRectF(0, 0, EDGE * s, H), QColor(20, 20, 21, 135))
            p.restore()
        look.text_at(p, x, (136 - dy) * s, self.lib.stage_title(), 32 * s, QColor(250, 250, 250),
                     width=720 * s, font=look.song_font)
        if small is not None:
            r = QRectF(x, (178 - dy) * s, 390 * s, 390 * s)
            side = min(small.width(), small.height())
            p.drawPixmap(r, small, QRectF((small.width() - side) / 2, (small.height() - side) / 2,
                                          side, side))
            p.setPen(QPen(QColor(255, 255, 255, 120), 2 * s))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
            self._jacket_rect = r
        c = row.course_cell
        if c.course and not row.missing:
            paint_mark(p, c.course, QRectF(74 * s, (806 - dy) * s, 112 * s, 112 * s))
            if c.level is not None:
                draw_outlined(p, "★%d" % c.level, look.song_font(76 * s),
                              206 * s, (890 - dy) * s, 76 * look.EDGE_LEVEL * s)
        d = self._described(row)
        if d["score"]:
            from neotja.player.results import paint_crown
            cy = (990 - dy) * s
            if d["crown"]:
                paint_crown(p, QRectF(78 * s, cy - 47 * s, 104 * s, 94 * s), d["crown"])
            draw_outlined(p, d["score"], look.song_font(60 * s), (206 if d["crown"] else 84) * s,
                          cy + 22 * s, 60 * look.EDGE_LEVEL * s)
        if getattr(row, "btn_star", None) is not None:
            self._paint_save(p, s, row)
        color = genre_color(row.path)
        return QColor(color) if color else None

    def _paint_save(self, p, s, row):
        saved = bool(row._saved)
        r = QRectF(520 * s, (826 - look.BAND_H) * s, 220 * s, 72 * s)
        p.fillRect(r, QColor(62, 62, 63))
        gold = QColor("#ffd34d")
        look.draw_icon(p, "saved", r.left() + 38 * s, r.center().y(), 20 * s, gold, fill=saved)
        look.text_at(p, r.left() + 72 * s, r.center().y(), "保存済み" if saved else "保存する",
                     28 * s, QColor(240, 240, 241))
        self._save_rect = r

    def _paint_item(self, p, s, w):
        """曲以外を選んでいるとき: その名前を大きく。"""
        from neotja.player.playlist_view import PlaylistRow
        dy, x = look.BAND_H, 84 * s
        d = self.describe(w) if w is not None else None
        plain = d is None or d["back"] or d["head"] or isinstance(w, QPushButton) and not (
            self._folder_of(w))
        title = self.lib.stage_title() if plain else d["text"]
        sub = self.lib.stage_sub() if plain else d["right"]
        y = 540
        pm = w.jacket.pixmap if isinstance(w, PlaylistRow) else None
        if pm is not None and not pm.isNull():
            r = QRectF(x, (170 - dy) * s, 400 * s, 400 * s)
            p.drawPixmap(r, pm, QRectF(pm.rect()))
            p.setPen(QPen(QColor(255, 255, 255, 120), 2 * s))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
            y = 670
        px, lines = look.fit_text(title, look.song_font, 110 * s, 690 * s, 330 * s)
        top = (y - dy) * s - px * look.LINE / 2
        if len(lines) > 1 and pm is None:       # 折ったぶんは上へも広げる
            top -= (len(lines) - 1) * px * look.LINE / 2
        top = look.draw_lines(p, x, top, lines, px, look.song_font, QColor(250, 250, 250))
        if sub:
            look.text_at(p, x, top + 40 * s, sub, 44 * s, QColor(200, 200, 201), width=690 * s)
        return d["chip"] if d is not None and not plain else None
