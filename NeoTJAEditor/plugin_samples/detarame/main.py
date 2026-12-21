"""お手本: でたらめ。指定した小節を 16分の 1/2/0 でたらめ譜面に作り直す。

プラグインは setup(neo) を1つ書けば動く。neo でできることは
plugin_samples/README.md を参照。画面(小節番号を聞く小さな窓)は
PySide6 をそのまま使って作ってよい。
"""

import random
import re

#: 1小節の文字数(16分のグリッド)。
GRID = 16
#: 出る割合(既定は同じくらい)。neo.settings["weights"] で変えられる。
DEFAULT_WEIGHTS = {"1": 1.0, "2": 1.0, "0": 1.0}
#: 連打・風船の始まりと終わり。
_ROLL_START = set("5679")
_ROLL_END = "8"


class Measure:
    """譜面の中の1小節。"""

    def __init__(self, number, meter, in_branch, roll_at_start):
        self.number = number            # 1 始まり(Neo の小節番号と同じ数え方)
        self.meter = meter              # (分子, 分母)
        self.in_branch = in_branch
        self.roll = roll_at_start       # 連打の途中から始まる / 中で連打が出る
        self.spans = []                 # [(行, 始まりの桁, 終わりの桁)] 音符の文字の場所

    def skip_reason(self):
        if self.meter != (4, 4):
            return "4/4 ではない"
        if self.roll:
            return "連打・風船にかかる"
        if self.in_branch:
            return "分岐の中"
        if len({ln for ln, _a, _b in self.spans}) > 1:
            return "2行以上にまたがる"
        return None


def find_course(lines, line_no):
    """line_no のある #START〜#END の (始まりの行, 終わりの行)。外なら最初の1つ。"""
    blocks, start = [], None
    for i, line in enumerate(lines):
        head = line.strip().upper()
        if head.startswith("#START"):
            start = i
        elif head.startswith("#END") and start is not None:
            blocks.append((start, i))
            start = None
    for a, b in blocks:
        if a <= line_no <= b:
            return a, b
    return blocks[0] if blocks else None


def parse_measures(lines, start, end):
    """#START〜#END の中の小節を全部拾う。"""
    measures = []
    meter = (4, 4)
    in_branch = False
    rolling = False
    cur = None
    # 分岐の中は #N / #E / #M で同じ小節が3回書かれる。番号は1回ぶんだけ
    # 進める(Neo の小節番号と揃える)。
    count = 0
    branch_base = branch_max = 0
    for i in range(start + 1, end):
        raw = lines[i]
        body = raw.split("//")[0]
        head = body.strip()
        if head.startswith("#"):
            up = head.upper()
            if up.startswith("#MEASURE"):
                m = re.match(r"#MEASURE\s+(\d+)\s*/\s*(\d+)", head, re.I)
                if m:
                    meter = (int(m.group(1)), int(m.group(2)))
            elif up.startswith("#BRANCHSTART"):
                in_branch = True
                branch_base = branch_max = count
            elif up.startswith("#BRANCHEND"):
                in_branch = False
                count = max(count, branch_max)
            elif in_branch and up in ("#N", "#E", "#M"):
                branch_max = max(branch_max, count)
                count = branch_base
            continue
        if ":" in body and not head[:1].isdigit():
            continue                    # ヘッダの行
        col = 0
        while col < len(body):
            ch = body[col]
            if ch.isdigit() or ch == ",":
                if cur is None:
                    count += 1
                    cur = Measure(count, meter, in_branch, rolling)
                if ch == ",":
                    measures.append(cur)
                    cur = None
                    col += 1
                    continue
                a = col
                while col < len(body) and body[col].isdigit():
                    c = body[col]
                    if c in _ROLL_START:
                        rolling = True
                        cur.roll = True
                    elif c == _ROLL_END:
                        rolling = False
                        cur.roll = True
                    col += 1
                cur.spans.append((i, a, col))
                continue
            col += 1
    return measures


def detarame(weights, rng=random):
    keys = list(weights)
    return "".join(rng.choices(keys, [max(0.0, float(weights[k])) for k in keys], k=GRID))


def rewrite(text, line_no, first, last, weights, rng=random):
    """first〜last 小節(1 始まり)を作り直した文字と、(作り直した数, 飛ばした [(番号, 理由)])。"""
    lines = text.split("\n")
    course = find_course(lines, line_no)
    if course is None:
        raise ValueError("#START 〜 #END が見つかりません")
    measures = parse_measures(lines, *course)
    done, skipped = 0, []
    # 同じ行の中は右から書き換える(桁がずれないように)。
    targets = [m for m in measures if first <= m.number <= last]
    for m in sorted(targets, key=lambda m: (m.spans[0] if m.spans else (0, 0, 0)), reverse=True):
        why = m.skip_reason()
        if why:
            skipped.append((m.number, why))
            continue
        if not m.spans:                 # 「,」だけの空の小節
            continue
        ln, a, b = m.spans[0]
        lines[ln] = lines[ln][:a] + detarame(weights, rng) + lines[ln][b:]
        done += 1
    empty = [m for m in targets if not m.spans and not m.skip_reason()]
    for m in empty:
        skipped.append((m.number, "音符の無い「,」だけの小節"))
    return "\n".join(lines), done, sorted(skipped), len(measures)


def _ask_range(neo, default, total):
    """小節の範囲を聞く小さな窓。(最初, 最後) か None。"""
    from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout,
                                   QLabel, QSpinBox, QVBoxLayout)
    dlg = QDialog(neo.main_window)
    dlg.setWindowTitle("でたらめ")
    lay = QVBoxLayout(dlg)
    row = QHBoxLayout()
    a, b = QSpinBox(), QSpinBox()
    for sp in (a, b):
        sp.setRange(1, max(1, total))
    a.setValue(default[0])
    b.setValue(default[1])
    row.addWidget(a)
    row.addWidget(QLabel("〜"))
    row.addWidget(b)
    row.addWidget(QLabel(f"小節  / 全{total}小節"))
    lay.addLayout(row)
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText("でたらめにする")
    box.button(QDialogButtonBox.Cancel).setText("キャンセル")
    box.accepted.connect(dlg.accept)
    box.rejected.connect(dlg.reject)
    lay.addWidget(box)
    if dlg.exec() != QDialog.Accepted:
        return None
    return min(a.value(), b.value()), max(a.value(), b.value())


def _settings_page(neo):
    """プラグイン設定の「設定...」に出す画面。1・2・0 の出やすさ。"""
    def make(parent):
        from PySide6.QtWidgets import QFormLayout, QLabel, QSpinBox, QWidget
        w = QWidget(parent)
        form = QFormLayout(w)
        form.addRow(QLabel("でたらめで並べるときの出やすさ(数が大きいほど多く出る)"))
        weights = dict(DEFAULT_WEIGHTS)
        weights.update(neo.settings.get("weights") or {})
        for key, label in (("1", "1 ドン"), ("2", "2 カッ"), ("0", "0 休み")):
            sp = QSpinBox()
            sp.setRange(0, 10)
            sp.setValue(int(round(float(weights.get(key, 1)))))

            def changed(v, k=key):
                cur = dict(DEFAULT_WEIGHTS)
                cur.update(neo.settings.get("weights") or {})
                cur[k] = float(v)
                if sum(cur.values()) <= 0:
                    cur = dict(DEFAULT_WEIGHTS)
                neo.settings["weights"] = cur

            sp.valueChanged.connect(changed)
            form.addRow(label, sp)
        return w
    return make


def setup(neo):
    neo.set_settings_page(_settings_page(neo))

    def run():
        text = neo.get_text()
        lines = text.split("\n")
        line_no = neo.cursor_line()
        course = find_course(lines, line_no)
        if course is None:
            neo.message("#START 〜 #END が見つかりません。")
            return
        measures = parse_measures(lines, *course)
        if not measures:
            neo.message("小節がありません。")
            return
        # 範囲を選んでいれば、その行にかかる小節を最初から入れておく。
        default = (1, max(m.number for m in measures))
        sel = neo.selection_lines()
        if sel is not None:
            hit = [m.number for m in measures
                   if any(sel[0] <= ln <= sel[1] for ln, _a, _b in m.spans)]
            if hit:
                default = (min(hit), max(hit))
        total = max(m.number for m in measures)
        rng = _ask_range(neo, default, total)
        if rng is None:
            return
        weights = dict(DEFAULT_WEIGHTS)
        weights.update(neo.settings.get("weights") or {})
        if sum(max(0.0, float(v)) for v in weights.values()) <= 0:
            weights = dict(DEFAULT_WEIGHTS)
        new, done, skipped, _total = rewrite(text, line_no, rng[0], rng[1], weights)
        if done:
            neo.set_text(new)
        msg = f"{done} 小節をでたらめにしました。"
        if skipped:
            msg += "\n\nそのまま残した小節:\n" + "\n".join(
                f"  {n} 小節目({why})" for n, why in skipped[:20])
            if len(skipped) > 20:
                msg += f"\n  ほか {len(skipped) - 20} 小節"
        neo.message(msg)

    neo.add_command("でたらめ", run)
