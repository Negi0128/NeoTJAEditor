"""自分で叩いた成績の控え(自己ベストとランキング)。settings.json の隣の1枚。

譜面は道ではなく**音符の並び**で見分ける(sig)。フォルダを移しても名前を変えても
成績は付いてきて、音符を直した譜面は別の譜面として数え直す。一覧が譜面を解析せずに
引けるよう、道とコースからの索引も持つ。オートの結果は入れない。
"""
import hashlib
import json
import os
import time

from neotja import settings as settings_mod

FILE = "player_scores.json"
#: 1つの譜面で覚えておく数。
KEEP = 100
KEYS = ("score", "good", "ok", "bad", "rolls", "max_combo", "note_count", "cleared")


def signature(preview, course=""):
    """譜面の見分け。曲の頭の空きや HS は見ない。"""
    notes = preview.get("notes") or []
    if not notes:
        return ""
    t0 = float(notes[0][0])
    h = hashlib.sha1(str(course).lower().encode("utf-8"))
    for n in notes:
        h.update(("%d%s," % (round((float(n[0]) - t0) * 1000), n[1])).encode("ascii", "replace"))
    for group in ("rolls", "balloons", "kusudamas"):
        h.update(group.encode("ascii"))
        for v in preview.get(group) or []:
            h.update(("%d-%d," % (round((float(v[0]) - t0) * 1000),
                                  round((float(v[1]) - t0) * 1000))).encode("ascii"))
    return h.hexdigest()[:20]


def _index_key(path, course):
    return os.path.normcase(os.path.abspath(path)) + "|" + str(course).lower()


class ScoreStore:
    def __init__(self, path=None):
        self._path = path
        self._data = None

    def path(self):
        return str(self._path or settings_mod.settings_path().parent / FILE)

    def _load(self):
        if self._data is not None:
            return self._data
        data = None
        try:
            with open(self.path(), encoding="utf-8") as f:
                data = json.load(f)
            if not (isinstance(data, dict) and isinstance(data.get("charts"), dict)
                    and isinstance(data.get("index"), dict)):
                raise ValueError("形が違う")
        except FileNotFoundError:
            data = None
        except (OSError, ValueError):       # 壊れている: 消さずによけておく
            data = None
            try:
                os.replace(self.path(), self.path() + ".broken")
            except OSError:
                pass
        self._data = data or {"v": 1, "charts": {}, "index": {}}
        return self._data

    def _save(self):
        tmp = self.path() + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.path())
            return True
        except OSError:
            return False

    def plays(self, sig):
        """その譜面の成績(点の高い順。同じ点なら先に出したほうが上)。"""
        got = self._load()["charts"].get(sig) or []
        return [e for e in got if isinstance(e, dict) and isinstance(e.get("score"), int)]

    def add(self, sig, path, course, values, icons=()):
        """1回ぶんを足す。(順位, これまでの自己ベストか None) を返す。"""
        plays = self.plays(sig)
        best = plays[0]["score"] if plays else None
        entry = {k: int(values.get(k) or 0) for k in KEYS}
        entry["options"] = list(icons)
        entry["at"] = int(time.time())
        rank = sum(1 for e in plays if e["score"] >= entry["score"])
        plays.insert(rank, entry)
        data = self._load()
        data["charts"][sig] = plays[:KEEP]
        data["index"][_index_key(path, course)] = sig
        self._save()
        return rank + 1, best

    def link(self, sig, path, course):
        """読み込んだ譜面が何だったかを索引へ。移した・名前を変えた譜面はここで
        成績とつながり、音符を直した譜面からは前の成績が外れる。"""
        data, key = self._load(), _index_key(path, course)
        now = sig if self.plays(sig) else None
        if data["index"].get(key) == now:
            return
        if now is None:
            del data["index"][key]
        else:
            data["index"][key] = now
        self._save()

    def best(self, path, course):
        """一覧用: (自己ベストの点, いちばん良い王冠か None)。まだなら None。
        王冠は点とは別に数える(フルコンボのあとで点だけ上がっても金のまま)。"""
        from neotja.player.results import CROWNS, crown_kind
        plays = self.plays(self._load()["index"].get(_index_key(path, course), ""))
        if not plays:
            return None
        return plays[0]["score"], max((crown_kind(e) for e in plays), key=CROWNS.index)


def table(plays, mine=None):
    """ランキングに出す3行 [(順位, 成績, 自分か)]。自分が4位より下なら 1・2・自分。"""
    top = [(i + 1, e, i + 1 == mine) for i, e in enumerate(plays[:3])]
    if mine is not None and mine > 3 and len(plays) >= mine:
        top = top[:2] + [(mine, plays[mine - 1], True)]
    return top
