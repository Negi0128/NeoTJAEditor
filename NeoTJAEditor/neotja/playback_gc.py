"""再生中だけ、Python の全体の後片付け(gc の第2世代)を先送りする。

長い譜面を開いていると全体を1回見て回るのに 40ms ほどかかり、再生中に来ると
画面がその場で止まって見えた(幸福な死をで実測 2026-12-24)。若い世代の
後片付け(1ms 未満)はそのまま動かすので、ごみが貯まり続けることはない。
止めれば元のしきい値に戻り、必要ならそのとき片付く。
"""
from __future__ import annotations

import gc
import weakref

#: 事実上来ない回数。
_NEVER = 1_000_000

_playing = weakref.WeakSet()
_saved = None


def set_playing(owner, on):
    """owner(プレビュー1つ)の再生が始まった/止まった。"""
    global _saved
    if on:
        _playing.add(owner)
    else:
        _playing.discard(owner)
    if len(_playing):
        if _saved is None:
            _saved = gc.get_threshold()
            gc.set_threshold(_saved[0], _saved[1], _NEVER)
    elif _saved is not None:
        gc.set_threshold(*_saved)
        _saved = None
