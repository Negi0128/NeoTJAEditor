"""太鼓のキー(D・K = 縁 / F・J = 面)で、並んだ部品を選んで決める係。

D で前へ、K で次へ、F・J で決定。端まで行ったら反対の端へ回る。
数や音量のように値を持つ部品(pad_step があるもの)は、決定で「直している
あいだ」に入り、D・K で値を変えて、もう一度決定で終わる。

選んでいる印は各部品のフォーカスの見た目をそのまま使う。
"""

from PySide6.QtCore import Qt

MOVE = {Qt.Key_D: -1, Qt.Key_K: 1}
DECIDE = (Qt.Key_F, Qt.Key_J)


def is_pad_key(ev):
    return not ev.modifiers() and (ev.key() in MOVE or ev.key() in DECIDE)


class PadNav:
    """items() が返す部品を順にたどる。sound("ka"/"don") は音の口。"""

    #: 太鼓のキーで部品を選んだあとに呼ぶ(部品)。
    moved = None

    def __init__(self, items, sound, first=None):
        self._items = items
        self._sound = sound
        #: どこも選んでいないときに、最初に選ぶ部品(無ければ端から)。
        self._first = first
        self._editing = None

    def items(self):
        return [w for w in self._items() if w.isVisible() and w.isEnabled()]

    def current(self):
        return next((w for w in self.items() if w.hasFocus()), None)

    def editing(self):
        w = self._editing
        if w is not None and not w.hasFocus():
            self.stop_editing()
        return self._editing

    def stop_editing(self):
        w, self._editing = self._editing, None
        if w is not None:
            w.pad_editing = False
            w.update()

    def key(self, ev):
        """太鼓のキーなら使って True。"""
        if not is_pad_key(ev):
            return False
        if ev.key() in MOVE:
            self.move(MOVE[ev.key()])
        elif not ev.isAutoRepeat():
            self.decide()
        return True

    def move(self, d):
        w = self.editing()
        if w is not None:
            before = w.value()
            w.pad_step(d)
            if w.value() != before:
                self._sound("ka")
            return
        items = self.items()
        if not items:
            return
        cur = self.current()
        if cur is None:
            first = self._first() if self._first is not None else None
            new = first if first in items else items[0 if d > 0 else -1]
        else:
            new = items[(items.index(cur) + d) % len(items)]
        if new is not cur:
            self._sound("ka")
            new.setFocus(Qt.TabFocusReason)
            if self.moved is not None:
                self.moved(new)

    def decide(self):
        if self.editing() is not None:
            self.stop_editing()
            self._sound("don")
            return
        w = self.current()
        if w is None:
            self.move(1)        # まだ何も選んでいない: まず見える所を選ぶ
        elif hasattr(w, "pad_step"):
            self._editing = w
            w.pad_editing = True
            w.update()
            self._sound("don")
        else:
            w.click()           # 音は押したボタンの側で鳴る


def sound_of(w):
    """w の上にある画面(PlayerHost)の操作音の口。無ければ何もしない。"""
    while w is not None:
        s = getattr(w, "sounds", None)
        if s is not None and hasattr(s, "play"):
            return s.play
        w = w.parentWidget()
    return lambda _kind: None


class DialogPad:
    """小さな窓の太鼓のキー。押しボタンを見た目の順(左から)にたどる。

    hold_ms: 開いた直後に受け付けない間。叩き終わりの1打で決まらないように。"""

    def __init__(self, dialog, hold_ms=0):
        self.dialog = dialog
        self.hold_ms = hold_ms
        self._shown = None
        self.decided = False
        self.nav = PadNav(self._buttons, lambda k: sound_of(dialog.parentWidget())(k),
                          first=lambda: getattr(dialog, "btn_ok", None))

    def _buttons(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QPushButton
        out = [b for b in self.dialog.findChildren(QPushButton) if b.isVisible()]
        return sorted(out, key=lambda b: (lambda p: (p.y(), p.x()))(
            b.mapTo(self.dialog, QPoint(0, 0))))

    def shown(self):
        import time
        self._shown = time.monotonic()

    def key(self, ev):
        import time
        if not is_pad_key(ev):
            return False
        if self._shown is not None and (time.monotonic() - self._shown) * 1000 < self.hold_ms:
            return True
        if ev.key() in DECIDE and not ev.isAutoRepeat() and self.nav.current() is not None:
            self.decided = True
            self.nav._sound("don")
        return self.nav.key(ev)
