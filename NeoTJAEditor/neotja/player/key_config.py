"""太鼓の4か所に割り当てたキー(設定の player_keys)。

Player の画面はどれも D・F・J・K だけを見ている。割り当てたキーが押されたら、
ここでその場所の D・F・J・K に読み替えてから渡すので、演奏にもメニューにも効く。
Esc・F1・F11・Enter・矢印は、割り当てに関係なくいつでも使えるように断る。
"""
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QLineEdit,
                               QPlainTextEdit, QTextEdit, QWidget)

CFG = "player_keys"
#: 場所の名前と、Player の中で使うキー(左の縁・左の面・右の面・右の縁)。
NAMES = ("左カッ", "左ドン", "右ドン", "右カッ")
PADS = tuple(int(k) for k in (Qt.Key_D, Qt.Key_F, Qt.Key_J, Qt.Key_K))
#: 1か所に入るキーの数。
MAX = 4
#: テンキーの数字は、上の段の数字と別のキーとして覚える。
_NUMPAD = 0x20000000
#: 読み替えて送り直したキーの印(もう一度読み替えないため)。
_MARK = 0x4E54
_TYPES = (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride)
_KEEP = frozenset(int(k) for k in (
    Qt.Key_Escape, Qt.Key_F1, Qt.Key_F2, Qt.Key_F11, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Left,
    Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt,
    Qt.Key_AltGr, Qt.Key_Meta, Qt.Key_CapsLock, Qt.Key_NumLock, Qt.Key_ScrollLock,
    Qt.Key_unknown, 0))
_TEXT = {int(Qt.Key_Left): "←", int(Qt.Key_Right): "→",
         int(Qt.Key_Backspace): "BS", int(Qt.Key_Delete): "Del", int(Qt.Key_Insert): "Ins",
         int(Qt.Key_PageUp): "PgUp", int(Qt.Key_PageDown): "PgDn",
         int(Qt.Key_Henkan): "変換", int(Qt.Key_Muhenkan): "無変換",
         int(Qt.Key_Hiragana_Katakana): "かな"}


def default():
    return [[k] for k in PADS]


def load(cfg):
    """割り当て。[[左カッ], [左ドン], [右ドン], [右カッ]]。壊れていたら初期設定。"""
    raw = cfg.get(CFG)
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return default()
    out, seen = [], set()
    for pad in raw:
        keys = []
        for k in pad if isinstance(pad, (list, tuple)) else ():
            if (isinstance(k, int) and not isinstance(k, bool) and allowed(k)
                    and k not in seen and len(keys) < MAX):
                seen.add(k)
                keys.append(k)
        out.append(keys)
    return out


def allowed(code):
    return (code & ~_NUMPAD) not in _KEEP


def code_of(ev):
    """押されたキーの番号。"""
    k = int(ev.key())
    return k | _NUMPAD if ev.modifiers() & Qt.KeypadModifier else k


def text_of(code):
    k = code & ~_NUMPAD
    name = _TEXT.get(k) or QKeySequence(k).toString() or "?"
    return "Num " + name if code & _NUMPAD else name


def add(pads, at, code):
    """at の場所へ足した写し。ほかの場所で使っていたら、そちらから消える。"""
    if code in pads[at] or len(pads[at]) >= MAX:
        return [list(p) for p in pads]
    out = [[k for k in p if k != code] for p in pads]
    out[at].append(code)
    return out


def _typing(w):
    """字や数を打っている所か(そこへは、押したキーのまま渡す)。"""
    return (isinstance(w, (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit))
            or isinstance(w, QComboBox) and w.isEditable()
            or w.testAttribute(Qt.WA_InputMethodEnabled))


def translate(cfg, obj, ev):
    """割り当てたキーを読み替えて送り直す。ここで使ったら True(元のキーは止める)。

    MainWindow のアプリ全体のフィルタから、Player を出しているあいだだけ呼ぶ。"""
    t = ev.type()
    if t not in _TYPES or not isinstance(obj, QWidget) or ev.nativeModifiers() == _MARK:
        return False
    if ev.modifiers() & ~Qt.KeypadModifier:
        return False
    pads = load(cfg)
    if pads == default():
        return False
    code = code_of(ev)
    at = next((i for i, keys in enumerate(pads) if code in keys), None)
    if at is None and code not in PADS:
        return False
    focus = QApplication.focusWidget() or obj
    raw = getattr(focus, "raw_key", None)       # 画面が生のキーを欲しいとき
    if _typing(focus) or raw is not None and raw(code):
        return False
    if at is not None and code == PADS[at]:
        return False
    if t == QEvent.ShortcutOverride:
        if at is not None:
            ev.accept()         # 同じキーのショートカットより先に受け取る
        return at is not None
    if at is not None:
        QCoreApplication.sendEvent(obj, QKeyEvent(
            t, PADS[at], Qt.NoModifier, ev.nativeScanCode(), ev.nativeVirtualKey(), _MARK,
            "", ev.isAutoRepeat(), ev.count()))
    ev.accept()                 # 割り当てから外した D・F・J・K は効かない
    return True
