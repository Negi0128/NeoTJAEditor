# -*- coding: utf-8 -*-
"""歌詞とジャケットの一覧(利用者の指定 2026-12-30)。

中身の下書きは neotja/lyric_sheet.py。ここは見せて触らせるだけで、譜面へ
書くのは呼ぶ側(MainWindow.open_lyric_sheet)が渡す commit。
"""
import os
from functools import lru_cache

from PySide6.QtCore import QAbstractTableModel, QItemSelectionModel, QModelIndex, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QStyledItemDelegate, QTableView, QVBoxLayout,
)

from neotja.dialogs import set_default_button
from neotja.dialogs.glass import apply_glass, card_title, field_label, glass_qss, make_card
from neotja.dialogs.lyric_jacket_dialog import square_pixmap
from neotja.lyric_jacket import IMAGE_EXT, IMAGE_FILTER
from neotja.lyric_sheet import checked
from neotja.theme import COLORS, glass_colors, rgba

TITLE = "歌詞とジャケットの一覧"
C_LINE, C_COURSE, C_MEASURE, C_TIME, C_TEXT, C_JACKET = range(6)
THUMB = 30
STOP = "（歌詞を消す）"


def _dropped(event):
    urls = event.mimeData().urls()
    if len(urls) == 1 and urls[0].isLocalFile():
        p = urls[0].toLocalFile()
        if p.lower().endswith(IMAGE_EXT):
            return p
    return ""


class _Picture(QLabel):
    """押すと選ぶ、絵を落とすと付く正方形。"""

    def __init__(self, side, pick, drop, parent=None):
        super().__init__(parent)
        self.setFixedSize(side, side)
        self._pick, self._drop = pick, drop
        self._pm, self._word = None, "画像なし"
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)

    def show_path(self, path, word="画像なし"):
        self._word = word
        self._pm = (square_pixmap(path, self.width(), 10, self.devicePixelRatioF())
                    if path else None)
        if path and self._pm is None:
            self._word = "見つかりません"
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self._pm is not None:
            if not self.isEnabled():
                p.setOpacity(0.5)
            p.drawPixmap(0, 0, self._pm)
            return
        p.setPen(QPen(QColor(COLORS["fg_dim"]), 1, Qt.DashLine))
        r = self.rect().adjusted(1, 1, -1, -1)
        p.drawRoundedRect(r, 10, 10)
        p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, self._word)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._pick()

    def dragEnterEvent(self, ev):
        if _dropped(ev):
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        path = _dropped(ev)
        if path:
            ev.acceptProposedAction()
            self._drop(path)


class _Model(QAbstractTableModel):
    HEADS = ("行", "コース", "小節", "時刻", "歌詞", "ジャケット")

    def __init__(self, ui):
        super().__init__(ui)
        self.ui = ui
        self.ids = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.ids)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADS)

    def headerData(self, i, way, role=Qt.DisplayRole):
        if way == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADS[i]
        if way == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        return None

    def flags(self, index):
        f = super().flags(index)
        if index.column() == C_TEXT and not self.ui.readonly:
            f |= Qt.ItemIsEditable
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.ids):
            return None
        d, c = self.ui.draft, index.column()
        row = d.by_id.get(self.ids[index.row()])
        if row is None:
            return None
        if role == Qt.EditRole:
            return row.text if c == C_TEXT else None
        own = d.jackets.image_for(row.text)
        path = own or d.jackets.base
        if role == Qt.DisplayRole:
            if c == C_LINE:
                return "追加" if row.uid < 0 else str(row.line + 1)
            if c == C_COURSE:
                return d.sections.get(row.section, "")
            if c == C_MEASURE:
                return str(d.measures[row.line] or "")
            if c == C_TIME:
                return row.time
            if c == C_TEXT:
                return row.text or STOP
            if path and self.ui.thumb(path) is None:
                return "見つかりません"
            return "" if own else ("基本" if path else "")
        if role == Qt.DecorationRole and c == C_JACKET and path:
            return self.ui.thumb(path)
        if role == Qt.ToolTipRole and c == C_JACKET and path:
            return path
        if role == Qt.ForegroundRole:
            if row.uid < 0 and c == C_LINE:
                return QColor(COLORS["accent"])
            if c != C_TEXT or not row.text:
                return QColor(COLORS["fg_dim"])
        return None

    def setData(self, index, value, role=Qt.EditRole):
        ui = self.ui
        if role != Qt.EditRole or ui.readonly or index.column() != C_TEXT:
            return False
        try:
            if not ui.draft.rename(self.ids[index.row()], checked(value)):
                return True
        except ValueError as ex:
            ui.bad_text = True
            QMessageBox.warning(ui, TITLE, str(ex))
            return False
        # 同じ歌詞の行の絵も変わることがあるので、表の全部を塗り直す。
        self.dataChanged.emit(self.index(0, 0),
                              self.index(len(self.ids) - 1, C_JACKET))
        ui.sync()
        return True


class _TextDelegate(QStyledItemDelegate):
    """歌詞の欄。打ち始めたら〔譜面に反映〕を押せるようにする(打ちかけの
    まま押しても、打った字ごと反映されるように)。"""

    def createEditor(self, parent, _option, _index):
        ed = QLineEdit(parent)
        ed.textEdited.connect(lambda _t: self.parent().btn_ok.setEnabled(True))
        return ed


class _ManyDialog(QDialog):
    """選んだ歌詞をまとめて直す。左が元の歌詞、右の1行が1つの歌詞。"""

    def __init__(self, ui, ids):
        super().__init__(ui)
        self.setWindowTitle("まとめて編集")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.draft, self.ids = ui.draft, list(ids)
        old = [self.draft.by_id[i].text for i in self.ids]
        self._old = old
        lay = QVBoxLayout(self)
        apply_glass(self)
        c, g = COLORS, glass_colors()
        self.setStyleSheet(glass_qss() + (
            "QPlainTextEdit {{ background: {f}; color: {fg}; border: 1px solid {b};"
            " border-radius: 8px; padding: 4px; }}"
            "QPlainTextEdit:focus {{ border: 1px solid {a}; }}"
            "QPlainTextEdit:read-only {{ background: transparent; color: {d}; }}"
        ).format(f=rgba(g["field_fill"]), fg=c["fg"], b=rgba(g["field_border"]),
                 a=c["accent"], d=c["fg_dim"]))
        card, grid = make_card()
        grid.setColumnStretch(0, 1)
        self.find, self.to = QLineEdit(), QLineEdit()
        self.find.setPlaceholderText("検索")
        self.to.setPlaceholderText("置換")
        self.btn_all = QPushButton("すべて置換")
        self.btn_all.clicked.connect(self._replace)
        row = QHBoxLayout()
        row.addWidget(self.find, 1)
        row.addWidget(self.to, 1)
        row.addWidget(self.btn_all)
        grid.addLayout(row, 0, 0, 1, 2)
        self.before, self.after = QPlainTextEdit(), QPlainTextEdit()
        self.before.setPlainText("\n".join(
            "%d  %s" % (self.draft.by_id[i].line + 1, t or STOP)
            for i, t in zip(self.ids, old)))
        self.before.setReadOnly(True)
        self.after.setPlainText("\n".join(old))
        for i, (box, other) in enumerate(((self.before, self.after),
                                          (self.after, self.before))):
            box.setLineWrapMode(QPlainTextEdit.NoWrap)
            # 片方だけ横の棒が出ると、下のほうで行がずれて見える。
            box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            box.setTabChangesFocus(True)
            box.verticalScrollBar().valueChanged.connect(
                other.verticalScrollBar().setValue)
            grid.addWidget(box, 1, i)
        lay.addWidget(card, 1)
        row = QHBoxLayout()
        self.note = QLabel()
        self.note.setObjectName("dim")
        row.addWidget(self.note)
        row.addStretch(1)
        self.ok = QPushButton("OK")
        self.ok.setObjectName("accentButton")
        self.ok.clicked.connect(self._apply)
        no = QPushButton("キャンセル")
        no.clicked.connect(self.reject)
        row.addWidget(self.ok)
        row.addWidget(no)
        lay.addLayout(row)
        set_default_button(self, self.ok)
        QShortcut(QKeySequence("Ctrl+Return"), self).activated.connect(self._apply)
        self.after.textChanged.connect(self._show)
        self.find.textChanged.connect(self._show)
        self.to.textChanged.connect(self._show)
        room = self.screen().availableGeometry()
        self.resize(min(720, room.width() - 40), min(460, room.height() - 60))
        self._show()
        self.after.setFocus()

    def values(self):
        rows = self.after.toPlainText().split("\n")
        # 貼り付けた文章の最後の改行1つは数えない。
        if len(rows) == len(self.ids) + 1 and not rows[-1]:
            rows.pop()
        return rows

    def _show(self):
        rows, n = self.values(), len(self.ids)
        self.note.setText("%d / %d 行" % (len(rows), n))
        self.ok.setEnabled(len(rows) == n and rows != self._old)
        a = self.find.text()
        self.btn_all.setEnabled(bool(a) and a != self.to.text()
                                and a in self.after.toPlainText())

    def _replace(self):
        text = self.after.toPlainText().replace(self.find.text(), self.to.text())
        c = self.after.textCursor()          # 元に戻す(Ctrl+Z)が効くように
        c.select(QTextCursor.Document)
        c.insertText(text)

    def _apply(self):
        if not self.ok.isEnabled():
            return
        try:
            self.draft.rename_many(self.ids, self.values())
        except ValueError as ex:
            QMessageBox.warning(self, self.windowTitle(), str(ex))
            return
        self.accept()


class _AddDialog(QDialog):
    def __init__(self, ui, line):
        super().__init__(ui)
        self.setWindowTitle("歌詞を追加")
        self.draft = ui.draft
        lay = QVBoxLayout(self)
        apply_glass(self)
        card, grid = make_card()
        self.spin = QSpinBox()
        self.spin.setRange(1, len(self.draft.lines))
        self.spin.setValue(line + 1)
        self.measure = QSpinBox()
        self.measure.setRange(1, 1)
        at = QHBoxLayout()
        at.addWidget(self.measure)
        at.addWidget(QLabel("小節目"))
        at.addSpacing(12)
        at.addWidget(self.spin)
        at.addWidget(QLabel("行目の前"))
        at.addStretch(1)
        grid.addWidget(field_label("位置"), 0, 0)
        grid.addLayout(at, 0, 1)
        self.where = QLabel()
        self.where.setObjectName("dim")
        self.where.setTextFormat(Qt.PlainText)
        grid.addWidget(self.where, 1, 1)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("空なら、ここで歌詞を消す")
        self.edit.setMinimumWidth(300)
        grid.addWidget(field_label("歌詞"), 2, 0)
        grid.addWidget(self.edit, 2, 1)
        lay.addWidget(card)
        row = QHBoxLayout()
        row.addStretch(1)
        self.ok = QPushButton("追加")
        self.ok.setObjectName("accentButton")
        self.ok.clicked.connect(self._add)
        no = QPushButton("キャンセル")
        no.clicked.connect(self.reject)
        row.addWidget(self.ok)
        row.addWidget(no)
        lay.addLayout(row)
        set_default_button(self, self.ok)
        self.spin.valueChanged.connect(self._show)
        self.measure.valueChanged.connect(self._to_measure)
        self._show()
        self.edit.setFocus()

    def _to_measure(self, measure):
        """小節番号を変えたら、その小節の最初の行へ。"""
        line = self.draft.measure_line(self._section, measure)
        if line is not None:
            self.spin.setValue(line + 1)

    def _show(self, *_a):
        i = self.spin.value() - 1
        self._section = s = self.draft.section_at(i)
        self.measure.setEnabled(s is not None)
        if s is not None:
            last = self.draft.last_measure(s)
            self.measure.blockSignals(True)
            self.measure.setRange(1, last)
            self.measure.setValue(self.draft.measures[i] or last)
            self.measure.blockSignals(False)
        text = ("%s  %s" % (self.draft.sections[s], self.draft.lines[i].strip())
                if s else "#START から #END の間ではありません")
        self.where.setText(self.where.fontMetrics().elidedText(text, Qt.ElideRight, 300))
        self.ok.setEnabled(s is not None)

    def _add(self):
        try:
            self.uid = self.draft.add(self.spin.value() - 1, self.edit.text())
        except ValueError as ex:
            QMessageBox.warning(self, self.windowTitle(), str(ex))
            return
        self.accept()


class LyricSheetDialog(QDialog):
    def __init__(self, draft, commit, why=None, start_dir="", parent=None):
        """why() は書けない理由(書けるなら空)。合作の途中で変わる。"""
        super().__init__(parent)
        self.draft, self._commit = draft, commit
        self._why = why or (lambda: "")
        self.readonly = bool(self._why())
        #: 欄に打った歌詞が使えなかった(反映を取りやめる印)。
        self.bad_text = False
        self._dir = str(start_dir or "")
        self._busy = False
        self.setWindowTitle(TITLE)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        dpr = self.devicePixelRatioF()

        @lru_cache(maxsize=128)
        def thumb(path):
            pm = square_pixmap(path, THUMB, 5, dpr)
            if pm is None:
                return None
            icon = QIcon(pm)
            icon.addPixmap(pm, QIcon.Selected)   # 選んだ行でも絵の色のまま
            return icon
        self.thumb = thumb

        lay = QVBoxLayout(self)
        apply_glass(self)
        self.setStyleSheet(glass_qss() + self._table_qss())
        body = QHBoxLayout()
        body.setSpacing(12)
        lay.addLayout(body, 1)

        left, grid = make_card()
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("検索")
        self.search.setClearButtonEnabled(True)
        self.course = QComboBox()
        self.course.addItem("全コース", None)
        for k, name in draft.sections.items():
            self.course.addItem(name, k)
        self.course.setVisible(len(draft.sections) > 1)
        self.show_what = QComboBox()
        for name in ("すべて", "ジャケットあり", "ジャケットなし", "見つからない画像"):
            self.show_what.addItem(name)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.course)
        top.addWidget(self.show_what)
        grid.addLayout(top, 0, 0, 1, 2)

        self.table = t = QTableView()
        self.model = _Model(self)
        t.setModel(self.model)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.setIconSize(QSize(THUMB, THUMB))
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setEditTriggers(QAbstractItemView.DoubleClicked
                          | QAbstractItemView.EditKeyPressed)
        t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(THUMB + 10)
        head = t.horizontalHeader()
        head.setHighlightSections(False)
        head.setFixedHeight(32)
        for c, w in ((C_LINE, 58), (C_COURSE, 92), (C_MEASURE, 58), (C_TIME, 78), (C_JACKET, 128)):
            t.setColumnWidth(c, w)
        head.setSectionResizeMode(C_TEXT, QHeaderView.Stretch)
        t.setColumnHidden(C_COURSE, len(draft.sections) < 2)
        t.setMinimumSize(420, 220)
        t.setItemDelegateForColumn(C_TEXT, _TextDelegate(self))
        t.doubleClicked.connect(self._double)
        t.selectionModel().selectionChanged.connect(self.sync)
        grid.addWidget(t, 1, 0, 1, 2)
        self.btn_add = QPushButton("歌詞を追加")
        self.btn_add.clicked.connect(self._add)
        self.btn_many = QPushButton("まとめて編集…")
        self.btn_many.clicked.connect(self._many)
        self.btn_del = QPushButton("歌詞を削除")
        self.btn_del.clicked.connect(self._remove)
        self.btn_undo = QPushButton("元に戻す")
        self.btn_undo.clicked.connect(lambda: self._history(False))
        self.btn_redo = QPushButton("やり直す")
        self.btn_redo.clicked.connect(lambda: self._history(True))
        row = QHBoxLayout()
        for b in (self.btn_add, self.btn_many, self.btn_del):
            row.addWidget(b)
        row.addStretch(1)
        for b in (self.btn_undo, self.btn_redo):
            row.addWidget(b)
        grid.addLayout(row, 2, 0, 1, 2)
        body.addWidget(left, 1)

        side = QVBoxLayout()
        side.setSpacing(12)
        card, g = make_card()
        g.addWidget(card_title("ジャケット"), 0, 0, 1, 2)
        self.pic = _Picture(188, self._pick, lambda p: self._assign(p))
        g.addWidget(self.pic, 1, 0, 1, 2, Qt.AlignHCenter)
        self.count = QLabel()
        self.count.setObjectName("dim")
        g.addWidget(self.count, 2, 0, 1, 2)
        self.btn_pick = QPushButton("画像を選ぶ…")
        self.btn_pick.clicked.connect(self._pick)
        self.btn_off = QPushButton("外す")
        self.btn_off.clicked.connect(lambda: self._assign(""))
        g.addWidget(self.btn_pick, 3, 0)
        g.addWidget(self.btn_off, 3, 1)
        side.addWidget(card)
        card, g = make_card()
        g.addWidget(card_title("基本ジャケット"), 0, 0, 1, 2)
        self.base = _Picture(72, self._pick_base, lambda p: self._set_base(p))
        g.addWidget(self.base, 1, 0, 2, 1)
        self.btn_base = QPushButton("画像を選ぶ…")
        self.btn_base.clicked.connect(self._pick_base)
        self.btn_base_off = QPushButton("外す")
        self.btn_base_off.clicked.connect(lambda: self._set_base(""))
        g.addWidget(self.btn_base, 1, 1)
        g.addWidget(self.btn_base_off, 2, 1)
        side.addWidget(card)
        side.addStretch(1)
        body.addLayout(side)

        row = QHBoxLayout()
        self.note = QLabel()
        self.note.setObjectName("dim")
        row.addWidget(self.note)
        row.addStretch(1)
        self.btn_ok = QPushButton("譜面に反映")
        self.btn_ok.setObjectName("accentButton")
        self.btn_ok.clicked.connect(self.accept)
        self.btn_no = QPushButton("閉じる")
        self.btn_no.clicked.connect(self.reject)
        self.btn_no.setMinimumWidth(96)       # 「閉じる」「キャンセル」で動かない
        row.addWidget(self.btn_ok)
        row.addWidget(self.btn_no)
        lay.addLayout(row)
        # Enter は歌詞を打ち終えるのに使うので、押しボタンには渡さない。
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)

        self.search.textChanged.connect(self.refresh)
        self.course.currentIndexChanged.connect(self.refresh)
        self.show_what.currentIndexChanged.connect(self.refresh)
        for key, redo in (("Ctrl+Z", False), ("Ctrl+Y", True), ("Ctrl+Shift+Z", True)):
            QShortcut(QKeySequence(key), self).activated.connect(
                lambda r=redo: self._history(r))
        QShortcut(QKeySequence("Ctrl+E"), self).activated.connect(self._many)
        QShortcut(QKeySequence("Delete"), t, context=Qt.WidgetShortcut
                  ).activated.connect(self._remove)
        room = (parent or self).screen().availableGeometry()
        self.resize(min(980, room.width() - 40), min(640, room.height() - 60))
        near = min(draft.rows, key=lambda r: abs(r.line - draft.cursor), default=None)
        self.refresh(select={near.uid} if near else set())
        t.setFocus()

    @staticmethod
    def _table_qss():
        g, c = glass_colors(), COLORS
        return (
            "QTableView {{ background: transparent; border: none; outline: none;"
            " selection-background-color: {sel}; selection-color: {hi}; }}"
            "QTableView::item {{ padding: 0 6px; border: none; }}"
            "QTableView::item:hover:!selected {{ background: {hover}; }}"
            "QTableView::item:selected {{ background: {sel}; color: {hi}; }}"
            "QHeaderView, QHeaderView::section {{ background: transparent;"
            " color: {dim}; border: none; border-bottom: 1px solid {line};"
            " padding: 5px 6px; }}"
            "QTableView QLineEdit {{ background: {bg}; border: 1px solid {accent};"
            " border-radius: 4px; padding: 2px 6px; }}"
        ).format(sel=rgba(QColor(c["select"])), hi=c["fg_bright"],
                 hover=rgba(g["btn_fill"]), dim=c["fg_dim"],
                 line=rgba(g["field_border"]), bg=c["bg"], accent=c["accent"])

    # ---- 表 -------------------------------------------------------------
    def selected(self):
        ids = self.model.ids
        return {ids[i.row()] for i in self.table.selectionModel().selectedRows()
                if i.row() < len(ids)}

    def _shown(self, r):
        d = self.draft
        want = self.course.currentData()
        if want is not None and r.section != want:
            return False
        word = self.search.text().strip().casefold()
        if word and word not in r.text.casefold():
            return False
        own, what = d.jackets.image_for(r.text), self.show_what.currentIndex()
        if what == 1:
            return bool(own)
        if what == 2:
            return bool(r.text) and not own
        if what == 3:
            path = own or d.jackets.base
            return bool(path) and not os.path.isfile(path)
        return True

    def refresh(self, *_a, select=None):
        keep = self.selected() if select is None else set(select)
        self._busy = True
        m, t = self.model, self.table
        old = t.verticalScrollBar().value()
        m.beginResetModel()
        m.ids = [r.uid for r in self.draft.rows if self._shown(r)]
        m.endResetModel()
        rows = [i for i, uid in enumerate(m.ids) if uid in keep] or ([0] if m.ids else [])
        if rows:
            t.setCurrentIndex(m.index(rows[0], C_TEXT))
            for i in rows[1:]:
                t.selectionModel().select(
                    m.index(i, C_TEXT),
                    QItemSelectionModel.Select | QItemSelectionModel.Rows)
            t.verticalScrollBar().setValue(old)
            t.scrollTo(m.index(rows[0], C_TEXT))
        self._busy = False
        self.sync()

    def sync(self, *_a):
        """選んでいる行に合わせて、絵とボタンをそろえる。"""
        if self._busy:
            return
        why = self._why()
        self.readonly = bool(why)
        self.note.setText(why)
        d, ids, can = self.draft, self.selected(), not self.readonly
        words = {d.by_id[i].text for i in ids if i in d.by_id} - {""}
        own = [d.jackets.image_for(w) for w in words]
        paths = {d.effective(w) for w in words}
        self.pic.show_path(next(iter(paths)) if len(paths) == 1 else "",
                           "いろいろ" if len(paths) > 1 else "画像なし")
        self.base.show_path(d.jackets.base)
        n = sum(d.count[w] for w in words)
        self.count.setText("同じ歌詞 %d か所に付きます" % n if n > len(ids) else "")
        for w, on in ((self.pic, words), (self.btn_pick, words), (self.btn_off, any(own)),
                      (self.base, True), (self.btn_base, True),
                      (self.btn_base_off, d.jackets.base), (self.btn_add, d.ranges),
                      (self.btn_del, ids), (self.btn_many, ids), (self.btn_undo, d.can_undo()),
                      (self.btn_redo, d.can_redo()), (self.btn_ok, d.changed())):
            w.setEnabled(can and bool(on))
        self.btn_no.setText("キャンセル" if d.changed() else "閉じる")

    # ---- 押したとき -----------------------------------------------------
    def _double(self, index):
        if index.column() == C_JACKET and self.btn_pick.isEnabled():
            self._pick()

    def _history(self, redo):
        if not self.readonly:
            self.draft.step(redo)
            self.refresh()

    def _add(self):
        d, i = self.draft, self.table.currentIndex()
        line = d.cursor
        if d.section_at(line) is None:
            line = (d.by_id[self.model.ids[i.row()]].line if i.isValid()
                    else d.ranges[0][0])
        dlg = _AddDialog(self, line)
        if dlg.exec() == QDialog.Accepted:
            self.search.clear()
            self.course.setCurrentIndex(0)
            self.show_what.setCurrentIndex(0)
            self.refresh(select={dlg.uid})
        dlg.deleteLater()

    def _many(self):
        keep = self.selected()
        ids = [i for i in self.model.ids if i in keep]
        if self.readonly or not ids:
            return
        dlg = _ManyDialog(self, ids)
        if dlg.exec() == QDialog.Accepted:
            self.refresh(select=keep)
        dlg.deleteLater()

    def _remove(self):
        ids = self.selected()
        if self.readonly or not ids:
            return
        at = min(self.model.ids.index(i) for i in ids)
        rest = [i for i in self.model.ids if i not in ids]
        self.draft.remove(ids)
        self.refresh(select={rest[min(at, len(rest) - 1)]} if rest else set())

    def _browse(self):
        got, _f = QFileDialog.getOpenFileName(self, "ジャケットの画像", self._dir,
                                              IMAGE_FILTER)
        return got

    def _usable(self, path):
        """読める絵なら絶対の道、駄目なら知らせて None。空(外す)は空のまま。"""
        if not path:
            return ""
        path = os.path.normpath(os.path.abspath(path))
        self.thumb.cache_clear()
        if self.thumb(path) is None:
            QMessageBox.warning(self, TITLE, "この画像は読み込めません。")
            return None
        self._dir = os.path.dirname(path)
        return path

    def _pick(self):
        got = self._browse()
        if got:
            self._assign(got)

    def _pick_base(self):
        got = self._browse()
        if got:
            self._set_base(got)

    def _assign(self, path):
        path = self._usable(path)
        if path is not None and not self.readonly:
            ids = self.selected()
            self.draft.assign(ids, path)
            self.refresh(select=ids)

    def _set_base(self, path):
        path = self._usable(path)
        if path is not None and not self.readonly:
            self.draft.set_base(path)
            self.refresh()

    # ---- 閉じる ---------------------------------------------------------
    def accept(self):
        self.bad_text = False
        self.table.setFocus()                # 打ちかけの歌詞を確定させる
        self.sync()
        if self.bad_text or self.readonly or not self.draft.changed():
            return
        try:
            self._commit(self.draft)
        except ValueError as ex:
            QMessageBox.warning(self, TITLE, str(ex))
            return
        super().accept()

    def reject(self):
        if self.draft.changed() and QMessageBox.question(
                self, TITLE, "まだ反映していない変更を捨てますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        super().reject()
