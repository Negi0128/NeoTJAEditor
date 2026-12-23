"""作譜ペインの「ギミック」表示: スクロールの線(計算は gimmick.py)。

ChartEditWaveform の中に1つ居て、スクロールの行の描画と操作を受け持つ。
動かしているあいだは本文に触らず、上のレーンだけを仮の値で見せる。離した
ときに1回だけ書く(Undo も1回で戻る)。
"""
from __future__ import annotations

import bisect
import math

from PySide6.QtCore import QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

from neotja import gimmick as gk


class GimmickRow:
    #: はじめに見える値の範囲。
    VIEW = (0.0, 4.0)
    #: 点をつかめる広さ・線を押せる広さ(px)。
    GRAB_PX = 9
    LINE_PX = 7
    #: 横へ動き出すまでの遊び(px)。上下に動かすだけで時刻がずれないように。
    SIDE_SLOP = 8
    #: ホイールで値を変えたあと、本文へ書くまでの間合い(ms)。
    WHEEL_COMMIT_MS = 350
    LINE = "#59c2ff"
    SELECTED = "#ffd24a"

    def __init__(self, pane):
        self.pane = pane
        self.on = False
        #: 点を足すときの変わり方。
        self.curve = gk.S
        self.lo, self.hi = self.VIEW
        self.sel = None
        self.hover = None
        #: 動かしている途中の点の並び(None なら本文どおり)。
        self.work = None
        self.drag = None
        self._keys = []
        self._points = []
        self._src = None
        self._memo = {}
        self._pending = None
        #: 上のレーンへ仮の値を渡す先(preview_dock が差す)。
        self.preview_cb = None
        #: 本文の変更をいますぐ画面へ反映させる(preview_dock が差す)。
        self.sync_cb = None
        self._edge = QTimer(pane)
        self._edge.setInterval(30)
        self._edge.timeout.connect(self._edge_tick)
        self._late = QTimer(pane)
        self._late.setSingleShot(True)
        self._late.setInterval(self.WHEEL_COMMIT_MS)
        self._late.timeout.connect(self.flush)

    # --- データ ---------------------------------------------------------
    def _rebuild(self):
        p = self.pane
        raw = p._scroll_raw
        src = (raw, p._notes_raw, p._spans_raw)
        if self._src is not None and all(a is b for a, b in zip(src, self._src)):
            return
        self._src = src
        pts = []
        for i, (t, v) in enumerate(raw or [(0.0, 1.0)]):
            if pts and abs(pts[-1][0] - t) < 1e-7:
                pts[-1] = (t, v, False)
            else:
                pts.append((t, v, i == 0))
        self._points = pts
        sig = hash(tuple((round(t, 5), v) for t, v, _b in pts))
        keys = self._memo.get(sig)
        if keys is None and self._pending is not None:
            keys = self._adopt(self._pending, pts)
        self._pending = None
        if keys is None:
            notes = sorted(t for t, _c in (p._notes_raw or ()))
            keys = [gk.Key(pts[i][0], pts[i][1], c, None, pts[i][2])
                    for i, c in gk.detect([q[:2] for q in pts], notes)]
        self._memo[sig] = keys
        while len(self._memo) > 64:
            self._memo.pop(next(iter(self._memo)))
        self._keys = keys
        if self.drag is None:
            self.work = None
            self._late.stop()
        if self.sel is not None and self.sel >= len(keys):
            self.sel = None

    @staticmethod
    def _adopt(want, pts):
        """いま書いた形が本文にそのまま入っているなら、その形を使う。"""
        times = [q[0] for q in pts]
        out = []
        for k in want:
            i = bisect.bisect_left(times, k.t - 1e-4)
            if i >= len(pts) or abs(times[i] - k.t) > 1e-4 \
                    or abs(pts[i][1] - k.v) > 1e-6:
                return None
            out.append(gk.replace(k, t=times[i], v=pts[i][1], virtual=pts[i][2]))
        return out

    def keys(self):
        self._rebuild()
        return self.work if self.work is not None else self._keys

    # --- 座標 -----------------------------------------------------------
    def rect(self):
        p = self.pane
        top, h = p._row_rects()["scroll"]
        return QRect(p.LANE_X0, top, p._lane_w(), h)

    def _y(self, v):
        r = self.rect()
        pad = 8
        u = (v - self.lo) / (self.hi - self.lo)
        return r.bottom() - pad - u * (r.height() - 2 * pad)

    def _per_px(self):
        return (self.hi - self.lo) / max(1.0, self.rect().height() - 16.0)

    def _x(self, t):
        return self.pane._sec_to_x(t - self.pane.offset)

    def _time(self, x):
        return self.pane._x_to_sec(x) + self.pane.offset

    def fit(self):
        """見えている点が入る範囲から始める。"""
        p = self.pane
        t0 = p.view_start + p.offset
        t1 = t0 + p._visible_span()
        vs = [k.v for k in self.keys()
              if t0 <= k.t <= t1 and gk.VALUE_MIN <= k.v <= gk.VALUE_MAX]
        vs.append(gk.value_at(self.keys(), t0))
        self.lo = max(gk.VALUE_MIN, min(self.VIEW[0], math.floor(min(vs))))
        self.hi = min(gk.VALUE_MAX, max(self.VIEW[1], math.ceil(max(vs))))

    def key_at(self, x, y):
        best, bd = None, self.GRAB_PX ** 2 + 1
        keys = self.keys()
        t0, t1 = self._time(x - 12), self._time(x + 12)
        lo = bisect.bisect_left([k.t for k in keys], t0)
        for i in range(lo, len(keys)):
            if keys[i].t > t1:
                break
            d = (self._x(keys[i].t) - x) ** 2 + (self._y(keys[i].v) - y) ** 2
            if d < bd:
                best, bd = i, d
        return best

    def _on_line(self, x, y):
        keys = self.keys()
        ys = [self._y(gk.value_at(keys, self._time(x + d))) for d in (-2, 0, 2)]
        return min(ys) - self.LINE_PX <= y <= max(ys) + self.LINE_PX

    def _snap(self, x):
        """押した x に近い置き場所(音符・グリッド)の譜面時刻。"""
        p = self.pane
        t = p._x_to_sec(x)
        best = None
        notes = p._note_audio or ()
        i = bisect.bisect_left(notes, (t,))
        for n in notes[max(0, i - 1):i + 1]:
            if abs(p._sec_to_x(n[0]) - x) <= 6:
                if best is None or abs(n[0] - t) < abs(best - t):
                    best = n[0]
        if best is None:
            addr = p._address_from_time(max(0.0, t), nearest=True)
            if addr is None:
                return None
            best = p._address_time(addr[0], addr[1], p._measure_grid(addr[0]))
        return None if best is None else best + p.offset

    def sync(self):
        """つかむ前に、書きかけと本文の変更をぜんぶ反映させる。

        元に戻した直後などは線がまだ前の形なので、そのまま書くと
        本文と食い違う。"""
        self.flush()
        if self.sync_cb is not None:
            self.sync_cb()

    # --- 編集 -----------------------------------------------------------
    def _anchors(self, t0, t1):
        """途中の命令を置く所(音符・連打の頭・見えている小節線)の時刻。"""
        p = self.pane
        out = {round(t, 7): t for t, _c in (p._notes_raw or ()) if t0 < t < t1}
        for sp in (p._spans_raw or ()):
            if t0 < sp[0] < t1:
                out.setdefault(round(sp[0], 7), sp[0])
        hidden = p._barline_audio or ()
        for ta in p._bar_times or ():
            t = ta + p.offset
            if t0 < t < t1 and not any(s - 1e-6 <= ta < e - 1e-6
                                       for s, e in hidden):
                out.setdefault(round(t, 7), t)
        return [(t, t) for t in sorted(out.values())]

    def _plan(self, new):
        """本文の点の並び(_keys)から new への違い。
        (始まり, 終わり, その間の新しい命令 [(時刻, 値)]) か None。"""
        old = self._keys
        same = lambda a, b: (abs(a.t - b.t) < 1e-7 and a.v == b.v
                             and a.curve == b.curve
                             and a.virtual == b.virtual)
        n = min(len(old), len(new))
        a = 0
        while a < n and same(old[a], new[a]):
            a += 1
        if a == len(old) == len(new):
            return None
        b = 0
        while b < n - a and same(old[-1 - b], new[-1 - b]):
            b += 1
        t0 = old[a - 1].t if a else -1e9
        end = len(new) - b
        t1 = new[end].t if b else 1e9
        cmds = []
        anchors = self._anchors(t0, min(t1, new[-1].t))
        for i in range(max(0, a - 1), end):
            k = new[i]
            if i >= a and not k.virtual:
                cmds.append((k.t, k.v))
            if i + 1 < len(new):
                cmds.extend((t, float(s))
                            for t, s in gk.segment(k, new[i + 1], anchors))
        return t0, t1, cmds

    def _show(self, new):
        """途中の形を見せる(本文はまだ変えない)。"""
        self.work = new
        plan = self._plan(new)
        if self.preview_cb is not None:
            if plan is None:
                self.preview_cb(None)
            else:
                t0, t1, cmds = plan
                pts = [(t, v) for t, v, _b in self._points if t <= t0 + 1e-7]
                if not pts:
                    pts = [(self._points[0][0], new[0].v)]
                pts += cmds
                pts += [(t, v) for t, v, _b in self._points if t >= t1 - 1e-7]
                self.preview_cb((pts, t0, t1))
        self.pane.update()

    def flush(self):
        """見せている形を本文へ書く。"""
        self._late.stop()
        new, self.work = self.work, None
        if new is None:
            return
        plan = self._plan(new)
        if plan is not None:
            t0, t1, cmds = plan
            p = self.pane
            pos = lambda t: p._pos_of_time(t - p.offset)
            want = {pos(t): v for t, v in cmds}
            have = {pos(t): v for t, v, base in self._points
                    if not base and t0 + 1e-7 < t < t1 - 1e-7}
            items = [(q, None) for q in have if q not in want]
            items += [(q, v) for q, v in want.items()
                      if q not in have or abs(have[q] - v) > 1e-9]
            if items:
                self._pending = new
                p._run_op({"kind": "scroll_points", "a": (0, 0), "points": [
                    ((q.numerator, q.denominator), v) for q, v in items]})
            else:
                # 値が同じところの変わり方だけを変えた。本文は変わらない。
                self._keys = new
        if self.preview_cb is not None:
            self.preview_cb(None)
        self.pane._bump_strip()
        self.pane.update()

    def cancel(self):
        self.drag = None
        self.work = None
        self._edge.stop()
        self._late.stop()
        if self.preview_cb is not None:
            self.preview_cb(None)
        self.pane._bump_strip()
        self.pane.update()

    def _with_point(self, t, v=None, step=False):
        """時刻 t に点がある並びと、その番号。"""
        keys = list(self.keys())
        for i, k in enumerate(keys):
            if abs(k.t - t) < 1e-6:
                return keys, i
        i = bisect.bisect_right([k.t for k in keys], t)
        prev = keys[i - 1] if i else keys[0]
        curve = prev.curve
        if curve == gk.STEP and not step:
            curve = self.curve
        if v is None:
            v = round(gk.value_at(keys, t), 2)
        keys.insert(i, gk.Key(t, v, curve))
        return keys, i

    def set_value(self, t, v):
        """時刻 t の値を決める(レーンの音符・小節線をつかんだとき)。"""
        keys, i = self._with_point(t, step=True)
        keys[i] = gk.replace(keys[i], v=gk.clamp(v), virtual=False)
        self.sel = i
        self._show(keys)

    def remove(self, i):
        keys = list(self.keys())
        if not (0 <= i < len(keys)) or keys[i].virtual:
            return
        if i == 0:
            raw = self.pane._scroll_raw
            keys[0] = gk.Key(keys[0].t, raw[0][1] if raw else 1.0,
                             keys[0].curve, None, True)
            self._show(keys)
        else:
            del keys[i]
            self._show(keys)
        self.sel = None
        self.flush()

    def set_curve(self, curve):
        self.curve = curve
        if self.sel is not None and not self.pane._read_only:
            self.sync()
            keys = list(self.keys())
            if self.sel < len(keys) and keys[self.sel].curve != curve:
                keys[self.sel] = gk.replace(keys[self.sel], curve=curve)
                self._show(keys)
                self.flush()
        self.pane.update()

    # --- マウス ---------------------------------------------------------
    def curve_rects(self):
        """左の列に並べる、変わり方のボタン。"""
        p = self.pane
        top, _h = p._row_rects()["scroll"]
        bh, w = p.spx(24), p.spx(58)
        return [(c, name, QRect(p.LANE_X0 - w - p.spx(34),
                                top + p.spx(34) + i * (bh + p.spx(4)), w, bh))
                for i, (c, name) in enumerate(gk.CURVE_NAMES)]

    def press(self, x, y, mods):
        """左を押した。受けたら True。"""
        p = self.pane
        if x < p.LANE_X0:
            for c, _n, r in self.curve_rects():
                if r.contains(int(x), int(y)):
                    self.set_curve(c)
                    return True
            return False
        if p._row_at(y) != "scroll":
            self.sel = None
            return False
        self.sync()
        if p._read_only:
            return True
        p.clear_selection()
        i = self.key_at(x, y)
        fresh = False
        if i is None:
            t = self._snap(x) if self._on_line(x, y) else None
            if t is None:
                self.sel = None
                p.update()
                return False
            keys, i = self._with_point(t)
            fresh = True
            self._show(keys)
        self.sel = i
        k = self.keys()[i]
        self.drag = {"i": i, "x": x, "y": y, "v": k.v, "side": False,
                     "moved": fresh, "base": list(self.keys())}
        p._bump_strip()
        p.setCursor(Qt.SizeAllCursor)
        p.update()
        return True

    def move(self, x, y, mods):
        p = self.pane
        d = self.drag
        if d is None:
            hov = self.key_at(x, y) if p._row_at(y) == "scroll" \
                and x >= p.LANE_X0 else None
            if hov != self.hover:
                self.hover = hov
                p.update()
            return False
        fine = bool(mods & Qt.ShiftModifier)
        d["v"] -= (y - d["y"]) * self._per_px() * (0.1 if fine else 1.0)
        d["y"] = y
        d["mx"] = x
        d["fine"] = fine
        if not d["side"] and abs(x - d["x"]) >= self.SIDE_SLOP:
            d["side"] = True
        r = self.rect()
        d["edge"] = (1 if y <= r.top() + 6 else -1 if y >= r.bottom() - 6 else 0)
        if d["edge"] and not fine:
            if not self._edge.isActive():
                self._edge.start()
        else:
            self._edge.stop()
        self._place()
        return True

    def _place(self):
        d = self.drag
        keys = list(d["base"])
        i = d["i"]
        k = keys[i]
        d["v"] = gk.clamp(d["v"])
        step = 0.01 if d["fine"] else 0.05
        v = round(round(d["v"] / step) * step, 3) + 0.0
        t = k.t
        if d["side"] and i > 0:
            got = self._snap(d["mx"])
            hi = keys[i + 1].t if i + 1 < len(keys) else 1e9
            if got is not None and keys[i - 1].t + 1e-6 < got < hi - 1e-6:
                t = got
        if v == self.keys()[i].v and t == self.keys()[i].t:
            return
        d["moved"] = True
        keys[i] = gk.replace(k, t=t, v=v, virtual=False)
        self._show(keys)

    def _edge_tick(self):
        """端に当てているあいだ、見える範囲を広げる。"""
        d = self.drag
        if d is None or not d.get("edge"):
            self._edge.stop()
            return
        by = (self.hi - self.lo) * 0.03
        if d["edge"] > 0:
            self.hi = min(gk.VALUE_MAX, self.hi + by)
            d["v"] = self.hi
        else:
            self.lo = max(gk.VALUE_MIN, self.lo - by)
            d["v"] = self.lo
        self.pane._bump_strip()
        self._place()
        self.pane.update()

    def release(self):
        if self.drag is None:
            return False
        d, self.drag = self.drag, None
        self._edge.stop()
        self.pane.unsetCursor()
        if d["moved"]:
            self.flush()
        else:
            self.work = None
            self.pane._bump_strip()
            self.pane.update()
        return True

    def double_click(self, x, y):
        if self.pane._row_at(y) != "scroll" or self.pane._read_only:
            return False
        i = self.key_at(x, y)
        if i is not None:
            self.remove(i)
        return True

    def wheel(self, x, y, notches, mods):
        """notches は奥へ回すと正。"""
        p = self.pane
        if p._row_at(y) != "scroll" or x < p.LANE_X0:
            return False
        if mods & Qt.ControlModifier:
            f = 0.8 ** notches
            c = 0.0 if self.lo <= 0.0 <= self.hi else (self.lo + self.hi) / 2.0
            lo = max(gk.VALUE_MIN, c + (self.lo - c) * f)
            hi = min(gk.VALUE_MAX, c + (self.hi - c) * f)
            if hi - lo >= 0.2:
                self.lo, self.hi = lo, hi
                p._bump_strip()
                p.update()
            return True
        i = self.key_at(x, y) if self.drag is None else None
        if i is None or p._read_only or mods & Qt.AltModifier:
            return False
        keys = list(self.keys())
        step = 0.01 if mods & Qt.ShiftModifier else 0.1
        v = gk.clamp(round(keys[i].v + step * (1 if notches > 0 else -1), 3))
        keys[i] = gk.replace(keys[i], v=v, virtual=False)
        self.sel = i
        if not self.lo <= v <= self.hi:
            self.lo, self.hi = min(self.lo, v), max(self.hi, v)
        p._bump_strip()
        self._show(keys)
        self._late.start()
        return True

    # --- 描画 -----------------------------------------------------------
    def live(self):
        """線を毎コマ描くか(動かしている途中)。それ以外は帯に焼く。"""
        return self.drag is not None or self.work is not None

    def strip_key(self):
        return (self.on, self.live(), self.lo, self.hi)

    def paint_grid(self, p, w, t0, t1):
        pane = self.pane
        top, h = pane._row_rects()["scroll"]
        p.fillRect(pane.LANE_X0, top, w - pane.LANE_X0, h,
                   QColor(pane._pal["bg"]))
        for v in gk.ticks(self.lo, self.hi):
            y = int(self._y(v))
            p.setPen(QColor(255, 255, 255, 60 if v in (0.0, 1.0) else 24))
            p.drawLine(pane.LANE_X0, y, w, y)
        pane._draw_measure_lines(p, top, h, t0, t1)
        if not self.live():
            self.paint_line(p, w, t0, t1)

    def paint_line(self, p, w, t0, t1):
        pane = self.pane
        keys = self.keys()
        t0 += pane.offset
        t1 += pane.offset
        times = [k.t for k in keys]
        lo = max(0, bisect.bisect_right(times, t0) - 1)
        hi = bisect.bisect_right(times, t1)
        r = self.rect()
        pts, dots = [], []
        last = -1e9
        for i in range(lo, hi):
            k = keys[i]
            x, y = self._x(k.t), self._y(k.v)
            nx = self._x(keys[i + 1].t) if i + 1 < len(keys) else w
            pts.append((x, y))
            if x - last >= 7 or nx - x >= 7:
                dots.append((x, y, k.virtual))
                last = x
            if k.curve == gk.STEP or i + 1 >= len(keys):
                pts.append((nx, y))
            elif nx - x > 2:
                b = keys[i + 1]
                n = max(2, min(64, int((nx - x) / 4)))
                for j in range(1, n):
                    u = j / float(n)
                    pts.append((x + (nx - x) * u, self._y(
                        k.v + (b.v - k.v) * gk.ease(k.curve, u))))
        p.save()
        p.setClipRect(pane.LANE_X0, r.top() + 1, w - pane.LANE_X0,
                      r.height() - 1)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(self.LINE), 2))
        p.drawPolyline(QPolygonF([QPointF(x, max(-2000.0, min(2000.0, y)))
                                  for x, y in pts]))
        for x, y, virtual in dots:
            p.setBrush(QColor(pane._pal["bg"] if virtual else self.LINE))
            p.drawEllipse(QPointF(x, y), 4, 4)
        p.restore()

    def paint_live(self, p, w, t0, t1):
        """毎コマ描くぶん(動かしている線・選んだ点・値・目盛りの数字)。"""
        pane = self.pane
        if self.live():
            self.paint_line(p, w, t0, t1)
        r = self.rect()
        keys = self.keys()
        for i in {self.hover, self.sel} - {None}:
            if i >= len(keys):
                continue
            k = keys[i]
            x, y = self._x(k.t), self._y(k.v)
            if x < r.left() - 6 or x > r.right() + 6:
                continue
            p.save()
            p.setClipRect(r)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(QPen(QColor(self.SELECTED), 2))
            p.setBrush(QColor(self.SELECTED if i == self.sel else self.LINE))
            p.drawEllipse(QPointF(x, y), 6, 6)
            f = pane.font()
            f.setPixelSize(pane.fpx(13))
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(pane._pal["fg"]))
            ty = y - 26 if y - 26 > r.top() else y + 8
            p.drawText(int(x) + 9, int(ty), 80, 18,
                       Qt.AlignVCenter | Qt.AlignLeft, gk.fmt(k.v))
            p.restore()

    def _shown_curve(self):
        keys = self.keys()
        if self.sel is not None and self.sel < len(keys):
            return keys[self.sel].curve
        return self.curve

    def label_key(self):
        return (self.lo, self.hi, self._shown_curve()) if self.on else None

    def paint_labels(self, p):
        """左の列: 値の目盛りと、変わり方のボタン(焼いて使い回す)。"""
        pane = self.pane
        cur = self._shown_curve()
        f = pane.font()
        f.setPixelSize(pane.fpx(10))
        p.setFont(f)
        p.setPen(QColor(pane._pal["fg_dim"]))
        for v in gk.ticks(self.lo, self.hi):
            p.drawText(pane.LANE_X0 - 34, int(self._y(v)) - 7, 30, 14,
                       Qt.AlignRight | Qt.AlignVCenter, gk.fmt(v))
        f.setPixelSize(pane.fpx(12))
        p.setFont(f)
        for c, name, r in self.curve_rects():
            on = c == cur
            p.fillRect(r, QColor("#2f6f86" if on else pane._pal["bg"]))
            p.setPen(QColor(pane._pal["border"]))
            p.drawRect(r)
            p.setPen(QColor("#ffffff" if on else pane._pal["fg"]))
            p.drawText(r, Qt.AlignCenter, name)


class LaneGrab:
    """上のレーンの音符・小節線をつかんで、その #SCROLL を決める。"""
    BAR_PX = 5

    def __init__(self, preview, row):
        self.cp = preview
        self.row = row
        self.drag = None

    def _hit(self, x):
        """(譜面時刻, 描く時刻, いまの x, 値1あたりの px/秒) か None。"""
        cp = self.cp
        now = cp.game_state()[0]
        jx = int(cp.JUDGE_X)
        far = cp._visible_window(now, int(cp.LANE_WIDTH), jx)[1]
        for times, draws, speeds, bpms, reach, vis in (
                (cp._bar_times, cp._bar_draw_times(), cp._bar_speeds,
                 cp._bar_bpms, lambda i: self.BAR_PX, cp._bar_visible),
                (cp._note_times, cp._note_draw_times(), cp._note_speeds,
                 cp._note_bpms, lambda i: cp.NOTE_R_BIG
                 if cp._note_chars[i] in "34" else cp.NOTE_R_SMALL, None)):
            best = None
            for i in range(bisect.bisect_right(times, now + 1e-4),
                           bisect.bisect_right(times, far)):
                if vis is not None and not vis[i]:
                    continue
                d = abs(jx + (draws[i] - now) * speeds[i] - x)
                if d <= reach(i) and (best is None or d < best[0]):
                    best = (d, i)
                    if vis is None:
                        break           # 手前(早い)の音符が上に見えている
            if best is not None:
                i = best[1]
                unit = cp.BASE_PIXELS_PER_BEAT * bpms[i] / 60.0
                return (times[i], draws[i],
                        jx + (draws[i] - now) * speeds[i], unit)
        return None

    def ready(self):
        cp, pane = self.cp, self.row.pane
        return (self.row.on and not cp._playing and not cp._constant_speed
                and not pane._read_only and not pane.offset_mode)

    def hover(self, x):
        return self.ready() and self._hit(x) is not None

    def press(self, x):
        if not self.ready():
            return False
        self.row.sync()
        got = self._hit(x)
        if got is None:
            self.drag = {"pan": x, "sec": self.row.pane.position_sec}
            return True
        t, td, x0, unit = got
        self.drag = {"t": t, "td": td, "x0": x0, "at": x0, "mx": x,
                     "unit": unit, "moved": False}
        return True

    def move(self, x, fine):
        d = self.drag
        if d is None:
            return
        cp = self.cp
        if "pan" in d:
            pane = self.row.pane
            now = cp.game_state()[0]
            bpm = cp._bpm_changes[cp._idx_at(cp._bpm_times, now)][1]
            sec = d["sec"] - (x - d["pan"]) / (
                cp.BASE_PIXELS_PER_BEAT * bpm / 60.0)
            pane.seek_to_grid(sec)
            return
        d["at"] += (x - d["mx"]) * (0.1 if fine else 1.0)
        d["mx"] = x
        gap = d["td"] - cp.game_state()[0]
        if gap <= 1e-6 or (not d["moved"] and abs(d["at"] - d["x0"]) < 2):
            return
        d["moved"] = True
        jx = int(cp.JUDGE_X)
        v = gk.clamp(round((d["at"] - jx) / (gap * d["unit"]),
                           3 if fine else 2)) + 0.0
        self.row.set_value(d["t"], v)
        cp.set_grab_mark((d["x0"], jx + gap * d["unit"] * v,
                          "SCROLL " + gk.fmt(v)))

    def release(self):
        d, self.drag = self.drag, None
        if d is None:
            return
        self.cp.set_grab_mark(None)
        if d.get("moved"):
            self.row.flush()


__all__ = ["GimmickRow", "LaneGrab"]
