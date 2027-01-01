"""読み終わった素材の絵を、あとから作る画面へ写す。

Editor の再生画面がもう読んだ絵を、Player・録画の画面がもう一度読み直すと、
そのたびに 0.5 秒ほど止まり、同じ絵を二重に持つ。絵そのもの(QPixmap)は
ここに置かない(終了の片付けで落ちるため)。読んだ画面への弱い参照だけ持つ。
"""
import os
import weakref

from neotja import settings as settings_mod

_last = {}          # 種類 -> (素材の印, 画面への弱い参照)


def stamp():
    """いまの素材の印。フォルダか中身が替われば変わる。"""
    base = str(settings_mod.skin_dir())
    out = [base]
    for name in (".fingerprint.json", "Notes.png", "Background.png", "Lane_Main.png",
                 "Judge.png"):
        try:
            st = os.stat(os.path.join(base, name))
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def donor(kind):
    """同じ素材を読み終わっている画面。無ければ None。"""
    got = _last.get(kind)
    return got[1]() if got is not None and got[0] == stamp() else None


def loaded(kind, widget):
    _last[kind] = stamp(), weakref.ref(widget)
