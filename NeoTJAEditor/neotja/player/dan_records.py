"""段位の成績の控え(合格の印と自己ベスト)。settings.json の隣の1枚。

段位は道ではなく**中身**(全部の曲の譜面と合格条件)で見分ける。フォルダを移しても
名前を変えても付いてきて、譜面か条件を直した段位は別の段位として数え直す。
オートの結果は入れない。
"""
import hashlib
import json
import os
import time

from neotja import settings as settings_mod

FILE = "player_dan_scores.json"


def signature(dan):
    sig = getattr(dan, "_record_sig", "")
    if not sig:
        h = hashlib.sha1(repr((dan.gauge, [(e.kind, e.limits) for e in dan.exams])).encode())
        for s in dan.songs:
            body = s.text.partition("#START")[2]
            h.update(("%s|%s" % (s.course, "".join(body.split()))).encode("utf-8", "replace"))
        sig = dan._record_sig = h.hexdigest()[:20]
    return sig


def _better(kind, a, b):
    from neotja.player.dan import LESS
    if a is None or b is None:
        return b if a is None else a
    return min(a, b) if kind in LESS else max(a, b)


def merge(kind, old, new):
    """2つの記録の良いほう。曲ごとの条件は、曲ごとに比べる。"""
    if isinstance(new, list):
        old = old if isinstance(old, list) and len(old) == len(new) else [None] * len(new)
        return [_better(kind, a, b) for a, b in zip(old, new)]
    return _better(kind, None if isinstance(old, list) else old, new)


class DanRecords:
    def __init__(self, path=None):
        self._path = path
        self._data = None

    def path(self):
        return str(self._path or settings_mod.settings_path().parent / FILE)

    def _load(self):
        if self._data is None:
            try:
                with open(self.path(), encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict) or not isinstance(data.get("dans"), dict):
                    raise ValueError("形が違う")
            except FileNotFoundError:
                data = None
            except (OSError, ValueError):       # 壊れている: 消さずによけておく
                data = None
                try:
                    os.replace(self.path(), self.path() + ".broken")
                except OSError:
                    pass
            self._data = data or {"v": 1, "dans": {}}
        return self._data

    def get(self, dan):
        """{"score", "seal": (合格, 輪) か None, "best": {条件: 値}}。まだなら None。"""
        e = self._load()["dans"].get(signature(dan))
        if not isinstance(e, dict):
            return None
        seal = e.get("seal")
        return {"score": int(e.get("score") or 0), "best": dict(e.get("best") or {}),
                "seal": tuple(seal) if isinstance(seal, list) and len(seal) == 2 else None}

    def add(self, dan, result):
        """1回ぶんを足す。(これまでの最高のスコアか None, 更新したか) を返す。"""
        was = self.get(dan) or {}
        old = was.get("score")
        best = was.get("best") or {}
        for kind, v in result["best"].items():
            best[kind] = merge(kind, best.get(kind), v)
        seal = max(was.get("seal") or (0, 0), tuple(result["seal"]))
        self._load()["dans"][signature(dan)] = {
            "score": max(old or 0, result["score"]), "best": best,
            "seal": list(seal) if seal[0] else None, "title": dan.title, "at": int(time.time())}
        tmp = self.path() + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.path())
        except OSError:
            pass
        return old, old is None or result["score"] > old
