"""環境設定の「キー設定」のページの中身。"""
from PySide6.QtCore import QEvent, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from neotja import editor_keys as ek
from neotja import theme as theme_mod


class KeyChip(QPushButton):
    """キーの札。押すと消える(上に来ると右上に × が出る)。"""

    def __init__(self, text, parent=None):
        super().__init__(text.replace("&", "&&"), parent)
        self.setObjectName("keyChip")
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not (self.underMouse() or self.hasFocus()):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(theme_mod.COLORS["err"]), 1.4))
        x, y, r = self.width() - 7.5, 7.5, 2.5
        p.drawLine(QPointF(x - r, y - r), QPointF(x + r, y + r))
        p.drawLine(QPointF(x - r, y + r), QPointF(x + r, y - r))
        p.end()


class AddKey(QPushButton):
    """「＋」。押すと「キーを押す」になり、次に押したキーを渡す。"""
    got = Signal(int)

    def __init__(self, parent=None):
        super().__init__("＋", parent)
        self.setObjectName("keyAdd")
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.waiting = False
        self.clicked.connect(lambda: self.wait(True))

    def wait(self, on):
        self.waiting = on
        self.setText("キーを押す" if on else "＋")
        self.setProperty("waiting", on)
        self.style().unpolish(self)
        self.style().polish(self)
        if on:
            self.setFocus()

    def event(self, ev):
        # Tab・Esc・Enter と窓のショートカットより先に受け取る。
        if getattr(self, "waiting", False):
            if ev.type() == QEvent.ShortcutOverride:
                ev.accept()
                return True
            if ev.type() == QEvent.KeyRelease:
                return True
            if ev.type() == QEvent.KeyPress:
                ev.accept()
                if ev.key() == Qt.Key_Escape:
                    self.wait(False)
                elif not ev.isAutoRepeat() and ev.key() not in (
                        Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
                    self.got.emit(ek.code_of(ev))
                return True
        return super().event(ev)

    def focusOutEvent(self, ev):
        if self.waiting:
            self.wait(False)
        super().focusOutEvent(ev)


class KeySettings(QWidget):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.keys = ek.load(cfg)
        self.rows = {}
        cols = QHBoxLayout()
        cols.setSpacing(28)
        sides = [QVBoxLayout(), QVBoxLayout()]
        for i, (title, rows) in enumerate(ek.GROUPS):
            box = QGroupBox(title)
            grid = QGridLayout(box)
            grid.setContentsMargins(0, 8, 0, 0)
            grid.setVerticalSpacing(8)
            grid.setColumnStretch(1, 1)
            grid.setColumnMinimumWidth(0, 112)
            for n, (action, name, _k) in enumerate(rows):
                grid.addWidget(QLabel(name), n, 0)
                line = QHBoxLayout()
                line.setSpacing(5)
                grid.addLayout(line, n, 1)
                self.rows[action] = line
            sides[i // 2].addWidget(box)
        for side in sides:
            side.addStretch(1)
            cols.addLayout(side, 1)
        self.note = QLabel()
        self.note.setObjectName("keyNote")
        reset = QPushButton("初期設定に戻す")
        reset.setAutoDefault(False)
        reset.clicked.connect(self.reset)
        foot = QHBoxLayout()
        foot.addWidget(self.note, 1)
        foot.addWidget(reset)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(cols)
        outer.addSpacing(14)
        outer.addLayout(foot)
        self.setStyleSheet(self._qss())
        for action in self.rows:
            self._fill(action)

    @staticmethod
    def _qss():
        c = theme_mod.COLORS
        return """
        QPushButton#keyChip, QPushButton#keyAdd {{ min-height: 24px; max-height: 24px;
            padding: 0 11px; border-radius: 4px; font-weight: bold; color: {fg};
            background-color: {surface}; border: 1px solid {border}; }}
        QPushButton#keyAdd {{ background: transparent; border-style: dashed; padding: 0 8px; }}
        QPushButton#keyAdd[waiting="true"] {{ color: {accent}; border: 1px solid {accent}; }}
        QPushButton#keyChip:hover, QPushButton#keyAdd:hover,
        QPushButton#keyChip:focus, QPushButton#keyAdd:focus {{ border-color: {accent}; }}
        QLabel#keyNote {{ color: {err}; }}
        """.format(**{k: c[k] for k in ("fg", "surface", "border", "accent", "err")})

    def add_button(self, action):
        line = self.rows[action]
        for i in range(line.count()):
            w = line.itemAt(i).widget()
            if isinstance(w, AddKey):
                return w
        return None

    def chips(self, action):
        line = self.rows[action]
        return [w for w in (line.itemAt(i).widget() for i in range(line.count()))
                if isinstance(w, KeyChip)]

    def _fill(self, action):
        line = self.rows[action]
        while line.count():
            w = line.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        for code in self.keys[action]:
            chip = KeyChip(ek.text_of(code))
            chip.setAccessibleName("%s %s" % (ek.NAMES[action], ek.text_of(code)))
            chip.clicked.connect(lambda _=False, c=code: self.remove(action, c))
            line.addWidget(chip)
        if len(self.keys[action]) < ek.MAX:
            b = AddKey()
            b.setAccessibleName("%s ＋" % ek.NAMES[action])
            b.got.connect(lambda code: self.take(action, code))
            line.addWidget(b)
        line.addStretch(1)

    def _set(self, keys):
        old, self.keys = self.keys, keys
        for a in self.rows:
            if old[a] != keys[a]:
                self._fill(a)
        self.note.clear()

    def take(self, action, code):
        why = ek.refused(code)
        if why:
            self.note.setText(why)      # 待ったまま。別のキーを押せる
            return
        b = self.add_button(action)
        if b is not None:
            b.wait(False)
        self._set(ek.add(self.keys, action, code))
        self._focus(action)

    def remove(self, action, code):
        keys = {a: list(v) for a, v in self.keys.items()}
        keys[action].remove(code)
        self._set(keys)
        self._focus(action)

    def _focus(self, action):
        w = self.add_button(action) or self.chips(action)[-1]
        w.setFocus()

    def reset(self):
        self._set(ek.default())
