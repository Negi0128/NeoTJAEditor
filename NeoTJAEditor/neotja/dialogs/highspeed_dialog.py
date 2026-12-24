import re

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit,
    QPlainTextEdit, QPushButton, QSpinBox, QToolButton, QVBoxLayout,
)

from neotja.measure_math import parse_measure_lines

CURVES = ("直線 (Linear)", "徐々に加速 (Ease-In)", "徐々に減速 (Ease-Out)", "S字 (Ease-In-Out)")

_CMD = re.compile(r"^\s*#\s*([A-Za-z]+)\s*(.*)$")


def _cmd_of(line):
    m = _CMD.match(str(line))
    return (m.group(1).upper(), m.group(2).strip()) if m else None


def _fmt_scroll(v):
    """開始の初期値の字面。分からなければ 1(TJA の既定)。"""
    if v is None:
        v = 1.0
    t = ("%.3f" % float(v)).rstrip("0").rstrip(".")
    return t or "0"


def _bpm_of(line):
    """#BPMCHANGE の行なら BPM。ほかは None。"""
    c = _cmd_of(line)
    if c is None or c[0] != "BPMCHANGE":
        return None
    try:
        v = float(c[1])
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _meter_of(line):
    """#MEASURE の行なら (分子, 分母)。ほかは None。"""
    c = _cmd_of(line)
    if c is None or c[0] != "MEASURE":
        return None
    parts = str(c[1]).replace(" ", "").split("/")
    if len(parts) != 2:
        return None
    try:
        n, d = float(parts[0]), float(parts[1])
    except (TypeError, ValueError):
        return None
    return (n, d) if n > 0 and d > 0 else None


class HighSpeedDialog(QDialog):
    def __init__(self, main_window, initial_text, apply_cb, parent=None,
                 span=None, base_bpm=None, base_meter=None,
                 base_scroll=None, on_scrolls=False,
                 analyzer=None, context=None):
        """span を渡すと、その範囲に入っている音符だけに #SCROLL を入れる。

        形は ((小節の番号, 小節内の割合), (小節の番号, 割合))。小節の番号は
        **渡した本文の中での** 0 始まり、割合は 0.0〜1.0。作譜ペインで選んだ
        音符をそのまま渡せるよう、文字数ではなく割合で受ける(小節の分割数と
        画面のグリッドが違っても、同じ所を指せる)。

        on_scrolls=True は「作譜ペインで **HS の札** を選んで呼んだ」の意味。
        音符ではなく、範囲に入っている**元からの #SCROLL 行**の所だけに値を
        刻む(利用者の報告 2026-11-04「選択したSCROLL以外にもSCROLLが
        ついてしまう」)。札を選んだのに帯の中の音符ぜんぶに付いていた。
        """
        super().__init__(parent or main_window)
        self.apply_cb = apply_cb
        self._span = span
        self._on_scrolls = bool(on_scrolls)
        # 範囲の**手前**で効いている値。本文(選んだ小節)だけでは分からない
        # ので、呼ぶ側が渡す。なめらかハイスピが「時間」で刻むのに要る
        # (利用者の指定 2026-10-15)。
        self._base_bpm = float(base_bpm) if base_bpm else 120.0
        self._base_meter = tuple(base_meter or (4, 4))
        self._base_scroll = (float(base_scroll)
                             if base_scroll is not None else None)
        self.setWindowTitle("ハイスピ変換")
        self.setMinimumWidth(480)
        self.resize(640, 0)

        layout = QVBoxLayout(self)
        # 並びは利用者の指定(2026-12-24)。上から プレビュー → 開始・終了 →
        # 区切り線 → ふだん触らない設定 → 譜面データ(畳んである)。
        self.preview = None
        if analyzer is not None and context is not None:
            from neotja.dialogs.convert_preview import ConvertPreview
            self.preview = ConvertPreview(analyzer, context, self)
            self._section(layout, "プレビュー", self.preview, opened=True)

        self.txt_before = QPlainTextEdit(initial_text)
        self.txt_before.setFixedHeight(130)

        form = QFormLayout()
        # 変換モードの欄は廃止し、「なめらか」(時間で刻む)で固定(利用者の
        # 指定 2026-12-24)。「ノーツ毎」は 2026-10-15 に廃止済み。

        # 開始は**範囲の手前で効いている値**を初期値にする。そこから
        # 動かさないなら命令を置く意味が無いので、同じ値なら置かない。
        #
        # ただし**札モードでは1本目の印が既にある #SCROLL そのもの**。
        # 手前の値を初期値にすると、その1本が「1個前の値」に書き換わり、
        # しかも手前と同じ値なので消され、以降が丸ごと1個ずれる
        # (利用者の報告 2026-11-05)。札モードは1本目の札の値から。
        self.ed_start = QLineEdit(self._start_default_text(initial_text))
        form.addRow("開始 SCROLL", self.ed_start)
        # 終了は空欄で始める(どこまで持っていくかは毎回ちがうため)。
        self.ed_end = QLineEdit("")
        self.ed_end.setPlaceholderText("ここに終わりの値を入れる")
        form.addRow("終了 SCROLL", self.ed_end)

        # 変化カーブの欄は廃止(利用者の指定 2026-10-15)。常に直線。

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setObjectName("convertLine")
        from neotja import theme as theme_mod
        line.setStyleSheet("#convertLine { border: none; max-height: 1px; "
                           "background: %s; margin: 5px 0; }"
                           % theme_mod.COLORS["border"])
        line.setFixedHeight(11)
        form.addRow(line)

        # 終わりの値(例 2.00)を**どこに届かせるか**。
        #
        #   最後の音符に合わせる … 選んだ範囲の最後の音符が終わりの値になる。
        #                         1111, を 1→2 なら 1 / 1.33 / 1.67 / 2.00
        #   範囲の次に合わせる   … 範囲の**直後**が終わりの値になる。つまり
        #                         1 / 1.25 / 1.50 / 1.75 と刻んで、次の小節の
        #                         頭から 2.00 が効く。
        #
        # 「2小節目の頭から 2 にしたい」が多いので後者を足した(利用者の指定
        # 2026-10-04)。以前ここに置いていた「最後の音符の後ろに置く」は
        # **値はそのままで行の位置だけ**動かすもので、狙いが違っていた。
        self.cb_tail = QComboBox()
        self.cb_tail.addItems(["最後の音符に合わせる", "範囲の次に合わせる"])
        # 既定は「最後の音符に合わせる」。「範囲の次」を既定にしていた
        # ところ、終わりの値の1行が余って見える・刻みが 1/N になるのが
        # 分かりにくいという報告があったため戻した(利用者の指定
        # 2026-10-31)。
        self.cb_tail.setCurrentIndex(0)
        self.cb_tail.setToolTip(
            "1111, を 1 → 2 にしたとき\n"
            "  最後の音符に合わせる: 1 / 1.33 / 1.67 / 2.00\n"
            "  範囲の次に合わせる:   1 / 1.25 / 1.50 / 1.75 → 次から 2.00")
        form.addRow("終わりの値", self.cb_tail)

        self.sp_prec = QSpinBox()
        self.sp_prec.setRange(1, 5)
        self.sp_prec.setValue(3)
        form.addRow("小数点以下", self.sp_prec)

        layout.addLayout(form)
        self.txt_after = QPlainTextEdit()
        self.txt_after.setFixedHeight(180)
        self._section(layout, "変換前の譜面データ（編集可）", self.txt_before)
        self._section(layout, "変換後の譜面データ", self.txt_after)
        layout.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("キャンセル")
        btn_cancel.clicked.connect(self.reject)
        btn_apply = QPushButton("エディタに適用")
        btn_apply.setObjectName("accentButton")
        btn_apply.clicked.connect(self._apply)
        btn_row.addWidget(btn_apply)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)
        # 開始 → Enter → 終了 → Enter で適用(利用者の指定 2026-12-24)。
        # 既定のボタンが Enter を拾う前に、欄のほうで受ける(eventFilter)。
        # 本文の欄(QPlainTextEdit)の中では今までどおり改行が入る。
        from neotja.dialogs import set_default_button
        set_default_button(self, btn_apply)
        for ed in (self.ed_start, self.ed_end):
            ed.installEventFilter(self)

        self.txt_before.textChanged.connect(self._preview)
        for w, sig in (
            (self.ed_start, self.ed_start.textChanged),
            (self.ed_end, self.ed_end.textChanged),
            (self.sp_prec, self.sp_prec.valueChanged),
            (self.cb_tail, self.cb_tail.currentTextChanged),
        ):
            sig.connect(self._preview)

        self._preview()

    def _section(self, layout, title, body, opened=False):
        """見出しを押すと開け閉めできる欄。"""
        btn = QToolButton()
        btn.setText(title)
        btn.setCheckable(True)
        btn.setChecked(opened)
        btn.setAutoRaise(True)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        btn.setStyleSheet("QToolButton, QToolButton:checked, QToolButton:hover "
                          "{ background: transparent; border: none; padding: 2px 0; }")

        def flip(on):
            btn.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
            body.setVisible(on)
            # 開け閉めしたぶんだけ窓の高さを合わせる(幅はそのまま)。
            QTimer.singleShot(0, self._fit_height)
        btn.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)
        layout.addWidget(btn)
        layout.addWidget(body)
        body.setVisible(opened)
        btn.toggled.connect(flip)
        return btn

    def _fit_height(self):
        self.layout().activate()
        self.resize(self.width(), self.minimumSizeHint().height())

    def showEvent(self, ev):
        super().showEvent(ev)
        self._fit_height()
        self._focus(self.ed_start)

    @staticmethod
    def _focus(ed):
        ed.setFocus()
        ed.selectAll()

    @staticmethod
    def _number(ed):
        try:
            v = float(ed.text())
        except ValueError:
            return None
        return v if abs(v) < 1e9 else None      # nan / inf は数として扱わない

    def eventFilter(self, obj, ev):
        if (ev.type() == QEvent.KeyPress
                and ev.key() in (Qt.Key_Return, Qt.Key_Enter)
                and obj in (self.ed_start, self.ed_end)):
            if ev.isAutoRepeat():
                return True     # 押しっぱなしで2つの欄を通り過ぎない
            if obj is self.ed_start:
                self._focus(self.ed_end)
            else:
                self._apply()
            return True
        return super().eventFilter(obj, ev)

    def _first_scroll_text(self, raw):
        """範囲に入っている1本目の #SCROLL の値の字面。無ければ手前の値。"""
        try:
            marks = self._scroll_marks(parse_measure_lines(raw.strip()))
        except Exception:
            marks = []
        for _mi, _i, v in marks:
            try:
                return _fmt_scroll(float(v))
            except (TypeError, ValueError):
                continue
        return _fmt_scroll(self._base_scroll)

    def _scroll_positions(self, parsed):
        """範囲の中にある #SCROLL の所と値 [(小節, 何文字目, 値の字面)]。

        span では切らない(範囲の中ぜんぶ)。開始の初期値を決めるのに使う。
        小節と小節のあいだの行は **次の小節の頭** に効く。
        """
        out = []
        mi = -1
        pend = None
        for item in parsed:
            if item["type"] != "measure":
                c = _cmd_of(item.get("text", ""))
                if c is not None and c[0] == "SCROLL":
                    pend = c[1]
                continue
            mi += 1
            notes = item["notes"]
            if not notes:
                continue
            if pend is not None:
                out.append((mi, 0, pend))
                pend = None
            for idx, line in item["breaks"]:
                c = _cmd_of(line)
                if c is not None and c[0] == "SCROLL":
                    out.append((mi, min(idx, len(notes) - 1), c[1]))
        out.sort(key=lambda v: (v[0], v[1]))
        return out

    def _start_default_text(self, raw):
        """開始 SCROLL の初期値の字面。

        **1本目の印の所で効いている値**を使う。呼ぶ側が渡す手前の値
        (base_scroll)は「選んだ範囲のひとつ前」の値なので、小節の頭に
        #SCROLL が書いてあると1個前に戻ってしまう。その #SCROLL の所へ
        1本目の印が置かれ、元の値が消える(= 吸われる)。
        札モードは 2026-11-05 に直したが、**音符を選んで変換する道**が
        同じ形で残っていた(利用者の報告 2026-11-07)。
        """
        if self._on_scrolls:
            return self._first_scroll_text(raw)
        try:
            parsed = parse_measure_lines(raw.strip())
            marks = self._marks_for(parsed)
        except Exception:
            return _fmt_scroll(self._base_scroll)
        if not marks:
            return _fmt_scroll(self._base_scroll)
        head = (marks[0][0], marks[0][1])
        val = None
        for mi, i, v in self._scroll_positions(parsed):
            if (mi, i) <= head:
                val = v
        if val is None:
            return _fmt_scroll(self._base_scroll)
        try:
            return _fmt_scroll(float(val))
        except (TypeError, ValueError):
            return _fmt_scroll(self._base_scroll)

    # #SCROLL を差し込む対象の文字(休符 0 と終端 8 は除く)。
    _ACTIVE = "12345679"

    def _preview(self, *_):
        self._convert()
        if self.preview is not None:
            self.preview.set_texts(self.txt_before.toPlainText(),
                                   self.txt_after.toPlainText())

    def _convert(self):
        raw0 = self.txt_before.toPlainText().strip()
        if not self.ed_end.text().strip():
            # 終わりの値がまだ空。何も足さずに元の本文を見せる。
            self.txt_after.setPlainText(raw0)
            return
        try:
            s = float(self.ed_start.text())
            e = float(self.ed_end.text())
            p = int(self.sp_prec.value())
        except ValueError:
            return

        raw = raw0
        # 命令行(#BPMCHANGE 等)やコメントを落とさずに小節へ分ける。以前は
        # raw から数字とカンマだけを拾っていたため、`#BPMCHANGE 180` の 180 が
        # そのまま音符3個に化け、命令行自体も消えていた。
        parsed = parse_measure_lines(raw)
        if not any(m["type"] == "measure" and m["notes"] for m in parsed):
            return

        marks = self._marks_for(parsed)
        if not marks:
            self.txt_after.setPlainText(raw)
            return
        total = len(marks)
        # 終わりの値をどこへ届かせるか(cb_tail の説明を参照)。
        #   最後の音符に合わせる … 最後の音符が e。
        #   範囲の次に合わせる   … **範囲の次**が e。
        tail_next = "次" in self.cb_tail.currentText()

        # **時間で刻む**(利用者の指定 2026-10-15)。文字数の多い小節が
        # 変化を余計に受け持ってしまうのを直したもの。
        tmap = self._time_map(parsed)
        t0, t_end = self._span_times(tmap)
        at = []
        for mi, i in marks:
            times = tmap[mi][1] if mi < len(tmap) else []
            at.append(times[i] if i < len(times) else t0)
        # 「範囲の次に合わせる」の“次”は、**最後の音符の1つ先**。
        # 範囲の終わり(span)は最後の音符そのものを指しているので、
        # 最後の間隔ぶん伸ばした所を終わりとみなす。等間隔の譜面なら
        # 今までの 1 / 1.25 / 1.5 / 1.75 → 次が 2.0 と同じになる。
        if self._on_scrolls and at:
            # 1本目の印は札そのもの。範囲の端に持たせた余裕
            # (±1/384)が混ざると、1本目が開始値きっかりに
            # ならない(利用者の報告 2026-11-05)。
            t0 = at[0]
        if tail_next:
            if len(at) >= 2:
                goal = at[-1] + (at[-1] - at[-2])
            elif at and tmap:
                mi = marks[-1][0]
                n = max(1, len(tmap[mi][1])) if mi < len(tmap) else 1
                goal = at[-1] + (tmap[mi][2] / n if mi < len(tmap) else 1.0)
            else:
                goal = t_end
        else:
            goal = at[-1] if at else t_end
        width = goal - t0

        def ratio(k):
            if k >= total:
                return 1.0
            if width <= 1e-9:
                return 0.0
            return max(0.0, min(1.0, (at[k] - t0) / width))

        def scroll_at(i):
            # 変化は常に直線(カーブの欄は廃止。利用者の指定 2026-10-15)。
            return "#SCROLL %.*f" % (p, s + (e - s) * ratio(i))

        # 範囲の次に合わせるときは、最後の音符の後ろへ終わりの値を1本置く。
        # そこが次の小節の頭なので、そこから e が効く。ただし後ろに譜面が
        # 残っていないなら、何も効かない #SCROLL が末尾にぶら下がるだけ
        # なので置かない(利用者の指摘 2026-10-31)。
        tail_line = (scroll_at(total)
                     if tail_next and self._has_after(parsed, marks[-1])
                     else None)
        lines = self._render_marks(parsed, marks, scroll_at, tail_line)
        self.txt_after.setPlainText("\n".join(self._drop_same(lines, p)))

    @staticmethod
    def _has_after(parsed, last):
        """最後に #SCROLL を置いた所より後ろに、まだ譜面が残っているか。

        残っていなければ「範囲の次」に置くものが無い。
        """
        if not last:
            return False
        mi0, i0 = last
        mi = -1
        for item in parsed:
            if item["type"] != "measure":
                continue
            mi += 1
            if mi < mi0:
                continue
            notes = item["notes"]
            if mi == mi0:
                if notes[i0 + 1:]:
                    return True
            elif notes:
                return True
        return False

    def _drop_same(self, lines, prec):
        """直前と同じ値になる #SCROLL は置かない。

        「開始点の数字が変わらないなら、その命令は意味をなさない」
        (利用者の指定 2026-10-15)。範囲の手前で効いていた値が分かって
        いれば、1本目もそれと比べる。

        lines は (行, 変換が入れた行か) の組。**元から譜面にあった行は
        消さない** — 消していいのは変換が入れた行だけ(利用者の報告
        2026-11-01「最初の SCROLL に吸われる」)。

        比べるのは字面ではなく **数** 。`1.0` と `1.00` を別物と見て
        いたため、同じ値の #SCROLL が二重に残っていた(同じ報告)。
        """
        def val(line):
            """#SCROLL の値。丸めた字面で返す。#SCROLL でなければ None。"""
            c = _cmd_of(line)
            if c is None or c[0] != "SCROLL":
                return None
            try:
                return "%.*f" % (prec, float(c[1]))
            except (TypeError, ValueError):
                # 数として読めないものには触らない(そのまま通す)。
                return None

        out = []
        cur = None
        if self._base_scroll is not None:
            cur = "%.*f" % (prec, self._base_scroll)
        n = len(lines)
        skip = set()
        for k, (line, is_new) in enumerate(lines):
            if k in skip:
                continue
            v = val(line)
            if v is not None:
                nxt = val(lines[k + 1][0]) if k + 1 < n else None
                if nxt is not None:
                    # #SCROLL が2本並んだら、後ろのほうしか効かない。
                    #   値が同じ … 前の1本(譜面に元からある行)を残し、
                    #               後ろの1本を外す。
                    #   値が違う … 前の1本は1音符も効かないので外す。
                    if nxt != v:
                        continue
                    skip.add(k + 1)
                elif is_new and cur is not None and v == cur:
                    # 変換が入れた行で、値が手前と同じ。意味が無いので
                    # 置かない。元からある行はここでは消さない。
                    continue
                cur = v
            out.append(line)
        return out

    def _time_map(self, parsed):
        """小節ごとの [(頭の時刻, 1文字ぶんの時刻の並び)] を作る。

        戻りは [(小節の頭の時刻, [その小節の各文字の頭の時刻], 小節の長さ)]。
        拍子(#MEASURE)と BPM(#BPMCHANGE)を追いながら積む。小節の途中に
        置かれた #BPMCHANGE は、**その文字から後ろ**だけ刻みが変わる。
        #MEASURE は小節の頭にあるものだけその小節へ当てる(途中のものは
        次の小節から)。単位は秒だが、使うのは比だけ。
        """
        bpm = self._base_bpm
        meter = self._base_meter
        t = 0.0
        out = []
        for item in parsed:
            if item["type"] != "measure":
                # 小節と小節のあいだに置かれた命令(#BPMCHANGE など)は
                # ここに来る。小節の中の命令は item["breaks"]。
                line = item.get("text", "")
                got = _bpm_of(line)
                if got:
                    bpm = got
                got = _meter_of(line)
                if got:
                    meter = got
                continue
            notes = item["notes"]
            n = len(notes)
            breaks = dict()
            for idx, line in item.get("breaks") or []:
                breaks.setdefault(idx, []).append(line)
            # 頭に置かれた #MEASURE はこの小節から効く。
            for line in breaks.get(0, []):
                got = _meter_of(line)
                if got:
                    meter = got
            # 小節まるごとの長さ(秒)。4/4 で 4拍。
            def beat():
                return 60.0 / max(1e-6, bpm)
            full = beat() * 4.0 * meter[0] / float(meter[1])
            start = t
            times = []
            if n <= 0:
                t += full
                out.append((start, times, full))
                continue
            for i in range(n):
                for line in breaks.get(i, []):
                    got = _bpm_of(line)
                    if got:
                        bpm = got
                        full = beat() * 4.0 * meter[0] / float(meter[1])
                times.append(t)
                t += full / n
            # 小節の最後に置かれた命令(位置 n)も読む。
            for line in breaks.get(n, []):
                got = _bpm_of(line)
                if got:
                    bpm = got
                got = _meter_of(line)
                if got:
                    meter = got
            out.append((start, times, t - start))
        return out

    def _span_times(self, tmap):
        """選んだ範囲の (頭の時刻, 終わりの時刻)。範囲が無ければ全体。"""
        if not tmap:
            return 0.0, 0.0
        sp = self._span
        if not sp:
            last = tmap[-1]
            return tmap[0][0], last[0] + last[2]
        (m0, f0), (m1, f1) = sp
        m0 = max(0, min(len(tmap) - 1, int(m0)))
        m1 = max(0, min(len(tmap) - 1, int(m1)))
        t0 = tmap[m0][0] + tmap[m0][2] * max(0.0, min(1.0, float(f0)))
        t1 = tmap[m1][0] + tmap[m1][2] * max(0.0, min(1.0, float(f1)))
        return t0, t1

    def _in_span(self, mi, i, length):
        """(小節の番号, 小節内の何文字目) が span の中か。span が無ければ常に真。"""
        sp = self._span
        if not sp:
            return True
        (m0, f0), (m1, f1) = sp
        pos = (mi, (i / length) if length else 0.0)
        eps = 1e-9
        if pos[0] < m0 or (pos[0] == m0 and pos[1] < f0 - eps):
            return False
        if pos[0] > m1 or (pos[0] == m1 and pos[1] > f1 + eps):
            return False
        return True

    def _scroll_marks(self, parsed):
        """元からある #SCROLL の所 [(小節の番号, 何文字目, 値の字面)]。

        札モード(_on_scrolls)専用。印の位置だけでなく **元の値** も返す。
        開始の初期値に「選んだ1本目の札の値」を使うため(利用者の報告
        2026-11-05「1個前の値に吸われる」)。
        """
        marks = []
        seen = set()
        mi = -1
        # **元からある #SCROLL の所だけ。** 印は音符と同じ
        # (小節の番号, 小節内の何文字目)で表せるので、_render_marks は
        # そのまま使える。
        #
        # 元の #SCROLL は2通りの形で来る:
        #   ・小節と小節のあいだの行(keep) … **次の小節の頭**に効く
        #   ・小節の中の行(breaks)         … その小節の何文字目かに効く
        pending = False          # 手前の行に #SCROLL があった
        pend_val = None          # その #SCROLL の値
        for item in parsed:
            if item["type"] != "measure":
                c = _cmd_of(item.get("text", ""))
                if c is not None and c[0] == "SCROLL":
                    pending = True
                    pend_val = c[1]
                continue
            mi += 1
            notes = item["notes"]
            if not notes:
                # 音符の無い小節には入れ直す場所が無い。次の小節へ持ち越す。
                continue
            if pending and self._in_span(mi, 0, len(notes)):
                marks.append((mi, 0, pend_val))
                seen.add((mi, 0))
            pending = False
            for idx, line in item["breaks"]:
                c = _cmd_of(line)
                if c is None or c[0] != "SCROLL":
                    continue
                # 小節の終わりにぶら下がっている行は、入れ直す場所が
                # 無い(最後の音符の後ろ)。最後の音符の所とみなす。
                i = min(idx, len(notes) - 1)
                if self._in_span(mi, i, len(notes)) and (mi, i) not in seen:
                    marks.append((mi, i, c[1]))
                    seen.add((mi, i))
        marks.sort()
        return marks

    def _marks_for(self, parsed):
        """#SCROLL を入れる所 [(小節の番号, 小節内の何文字目)] を順に。
        """
        if self._on_scrolls:
            return [(mi, i) for mi, i, _v in self._scroll_marks(parsed)]
        marks = []
        mi = -1
        for item in parsed:
            if item["type"] != "measure":
                continue
            mi += 1
            notes = item["notes"]
            if not notes:
                # 数字が1つも無い小節(「,」だけの行)も1スロットぶんとして
                # 数える。文字が無いと挿す場所が無く、その小節が丸ごと
                # 飛ばされていた("0," と書かないと効かない、という症状)。
                # 「ノーツ毎」では 0 は音符ではないので従来どおり効かない。
                # 音符が1つも無い小節には何も置かない(利用者の指定
                # 2026-10-15: 小節の頭や音符以外には付けなくてよい)。
                continue
            # なめらか: **音符の所だけ**。小節の頭・休符・連打の
            # 終端には置かない(利用者の指定 2026-10-15)。
            idxs = [i for i, ch in enumerate(notes) if ch in self._ACTIVE]
            for i in idxs:
                if self._in_span(mi, i, len(notes)):
                    marks.append((mi, i))
        return marks

    @staticmethod
    def _render_marks(parsed, marks, scroll_at, tail_line=None):
        """marks の所へ #SCROLL を入れて組み立て直す。

        tail_line を渡すと、**範囲の最後の音符の後ろ**にその1行を足す。
        「範囲の次に合わせる」で、次の小節の頭から終わりの値を効かせるため。

        戻りは (行, 変換が入れた行か) の組の並び。どちらが元の譜面の行か
        _drop_same が知る必要がある(元の行は勝手に消さない)。
        """
        order = {pos: k for k, pos in enumerate(marks)}
        first = marks[0] if marks else None
        last = marks[-1] if marks else None
        out = []
        buf = ""

        def keep_break(mi, idx, line):
            """元からあった命令行を残すか。#SCROLL 以外は必ず残す。

            変換した範囲の中に元の #SCROLL が残っていると、新しい値を
            置かない所(休符・連打の終端・小節の終わり)で加速を断ち切って
            しまう(利用者の報告 2026-11-01)。範囲の**頭**の1本だけは
            残して、_drop_same に元の行と新しい行のどちらを残すか
            決めさせる。
            """
            c = _cmd_of(line)
            if c is None or c[0] != "SCROLL":
                return True
            if first is None:
                return True
            return not (first < (mi, idx) <= last)

        def flush():
            nonlocal buf
            if buf:
                out.append((buf, False))
                buf = ""

        def append_tail(tail):
            """カンマ/コメントは最後の**音符行**に付ける(命令行には付けない)。"""
            nonlocal buf
            if buf:
                buf += tail
                return
            for j in range(len(out) - 1, -1, -1):
                sj = out[j][0].strip()
                if sj and not sj.startswith("#") and not sj.startswith("//"):
                    out[j] = (out[j][0] + tail, out[j][1])
                    return
            out.append((tail, False))

        mi = -1
        for item in parsed:
            if item["type"] == "keep":
                flush()
                out.append((item["text"], False))
                continue
            mi += 1
            breaks = {}
            for idx, line in item["breaks"]:
                breaks.setdefault(idx, []).append(line)
            notes = item["notes"]
            empty_measure = not notes
            if empty_measure and (mi, 0) in order:
                flush()
                out.append((scroll_at(order[(mi, 0)]), True))
            for i, ch in enumerate(notes):
                for line in breaks.get(i, ()):
                    if not keep_break(mi, i, line):
                        continue
                    flush()
                    out.append((line, False))
                k = order.get((mi, i))
                if k is not None:
                    flush()
                    out.append((scroll_at(k), True))
                    buf = ch
                else:
                    buf += ch
                if tail_line is not None and (mi, i) == last:
                    # 範囲の最後の音符の**次**から終わりの値を効かせる。
                    flush()
                    out.append((tail_line, True))
            for idx, line in item["breaks"]:
                if idx >= len(notes):
                    if not keep_break(mi, idx, line):
                        continue
                    flush()
                    out.append((line, False))
            tail = ("," if item["has_comma"] else "")
            if item["comment"]:
                tail += (" " if tail else "") + item["comment"]
            if tail:
                if empty_measure:
                    flush()
                    out.append((tail, False))
                else:
                    append_tail(tail)
            flush()
        return out

    def _apply(self):
        # 数字が入っていない欄があれば、閉じずにそこへカーソルを移す。
        for ed in (self.ed_start, self.ed_end):
            if self._number(ed) is None:
                self._focus(ed)
                return
        t = self.txt_after.toPlainText().strip()
        if t:
            self.apply_cb(t)
            self.accept()
