"""Editor の作譜・再生のキー(設定の editor_keys)。

作譜ペインと再生画面は、決まったキー(F・J など)だけを見ている。割り当てた
キーが押されたら、ここでその決まったキーに読み替えて渡す。Ctrl の付いた
ショートカットと、TJA 欄などの字を打つ所には触らない。"""
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeyEvent

from neotja.player.key_config import (MAX, _KEEP, _MARK, _NUMPAD, _TYPES, code_of,
                                      text_of)

CFG = "editor_keys"
#: (見出し, ((合図, 名前, 決まったキー), ...))。決まったキーが2つある所は左右で、
#: 割り当ての1つ目が左、2つ目が右、…と交互に回す。
GROUPS = (
    ("音符配置キー", (
        ("don", "ドン", (Qt.Key_F, Qt.Key_J)),
        ("ka", "カッ", (Qt.Key_D, Qt.Key_K)),
        ("roll", "連打", (Qt.Key_R, Qt.Key_U)),
        ("balloon", "風船", (Qt.Key_E, Qt.Key_I)))),
    ("音符編集キー", (
        ("flip", "あべこべ反転", (Qt.Key_W,)),
        ("size", "音符サイズ切替", (Qt.Key_Q,)),
        ("range", "範囲選択", (Qt.Key_Tab,)),
        ("delete", "削除", (Qt.Key_Delete,)))),
    ("再生・移動キー", (
        ("play", "再生・停止", (Qt.Key_Space,)),
        ("prev", "前へ", (Qt.Key_Left,)),
        ("next", "次へ", (Qt.Key_Right,)),
        ("first", "先頭へ", (Qt.Key_Home,)),
        ("last", "末尾へ", (Qt.Key_End,)),
        ("faster", "再生速度を上げる", (Qt.Key_C,)),
        ("slower", "再生速度を下げる", (Qt.Key_Z,)))),
    ("命令キー", (
        ("gogo", "GOGO", (Qt.Key_G,)),
        ("barline", "小節線", (Qt.Key_S,)),
        ("lyric", "LYRIC", (Qt.Key_L,)))),
)
BASE = {a: tuple(int(k) for k in keys) for _g, rows in GROUPS for a, _n, keys in rows}
NAMES = {a: n for _g, rows in GROUPS for a, n, _k in rows}
#: Alt(大きい音符)・Shift と一緒に押せるもの。
PLACE = ("don", "ka", "roll", "balloon")
#: 効く所。再生画面では、打面と再生・移動だけ(Tab などは再生画面の別の役目)。
SCOPE = {"edit": tuple(BASE),
         "play": ("don", "ka", "play", "prev", "next", "first", "last", "faster", "slower")}

#: ほかの役目が決まっているキー。割り当てられない。
TAKEN = {int(Qt.Key_H): "凡例", int(Qt.Key_P): "チェックポイント",
         int(Qt.Key_Backspace): "カーソルの音符を消す", int(Qt.Key_PageUp): "小節移動",
         int(Qt.Key_PageDown): "小節移動", int(Qt.Key_Up): "音符の間隔",
         int(Qt.Key_Down): "音符の間隔", int(Qt.Key_Return): "一時停止",
         int(Qt.Key_Enter): "一時停止"}
TAKEN.update({int(Qt.Key_0) + i: "音符の数字" for i in range(10)})
TAKEN.update({int(Qt.Key_F1) + i: "ファンクションキー" for i in range(12)})


def default():
    return {a: list(keys) for a, keys in BASE.items()}


def refused(code):
    """割り当てられない理由。割り当てられるなら ""。"""
    k = code & ~_NUMPAD
    if any(k in keys for keys in BASE.values()):
        return ""
    if k in TAKEN:
        return "%s は「%s」で使っています" % (text_of(k), TAKEN[k])
    return "このキーは使えません" if k in _KEEP or k == int(Qt.Key_Backtab) else ""


def load(cfg):
    """{合図: [キー]}。無い項目は初期設定、同じキーは先のほうだけ。"""
    raw = cfg.get(CFG)
    raw = raw if isinstance(raw, dict) else {}
    out, seen = {}, set()
    for a, base in BASE.items():
        got = raw.get(a)
        keys = []
        for k in got if isinstance(got, (list, tuple)) else base:
            if (isinstance(k, int) and not isinstance(k, bool) and not refused(k)
                    and k not in seen and len(keys) < MAX):
                seen.add(k)
                keys.append(k)
        out[a] = keys
    return out


def add(keys, action, code):
    """足した写し。ほかの所で使っていたら、そちらから消える。"""
    if code in keys[action] or len(keys[action]) >= MAX:
        return {a: list(v) for a, v in keys.items()}
    out = {a: [k for k in v if k != code] for a, v in keys.items()}
    out[action].append(code)
    return out


def translate(cfg, obj, ev):
    """割り当てたキーを読み替えて送り直す。ここで使ったら True(元は止める)。

    MainWindow のアプリ全体のフィルタから、Player を出していないときに呼ぶ。"""
    scope = SCOPE.get(getattr(obj, "editor_key_scope", None))
    t = ev.type()
    if scope is None or t not in _TYPES or ev.nativeModifiers() == _MARK:
        return False
    mods = ev.modifiers()
    if mods & (Qt.ControlModifier | Qt.MetaModifier):
        return False
    keys = load(cfg)
    if keys == default():
        return False
    code = code_of(ev)
    for a in scope:
        if code in keys[a]:
            break
    else:
        # 割り当てから外した元のキー。効かせない(Alt+R などの窓のショートカットは残す)。
        return any(code in BASE[a] for a in scope)
    if mods & Qt.AltModifier and a not in PLACE:
        return False
    to = BASE[a][keys[a].index(code) % len(BASE[a])]
    if to == code:
        return False
    ev.accept()
    if t != QEvent.ShortcutOverride:
        QCoreApplication.sendEvent(obj, QKeyEvent(
            t, to, mods & ~Qt.KeypadModifier, ev.nativeScanCode(), ev.nativeVirtualKey(),
            _MARK, "", ev.isAutoRepeat(), ev.count()))
    return True
