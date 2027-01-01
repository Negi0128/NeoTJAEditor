"""演奏オプション(オート・はやさ・ドロン・あべこべ・ランダム・クリアボイス)。

譜面データ(build_preview_timeline の形)を、選んだオプションのとおりに
作り替える。TJA のファイルには触らない。
"""

import random

from neotja.se_text import compute_se_labels

#: はやさ。譜面の HS(#SCROLL)に掛ける倍率。
SPEEDS = tuple(round(0.5 + i * 0.1, 1) for i in range(16)) + (2.5, 3.0, 3.5, 4.0)
#: ランダムの名前と、音符1つずつが入れ替わる割合。
RANDOMS = (("なし", 0.0), ("きまぐれ", 0.2), ("でたらめ", 0.5))
ON_OFF = ((False, "しない"), (True, "する"))

#: 設定のキー, 名前, 選べる値(値, 字), 既定。
ITEMS = (
    ("player_auto", "オート", ON_OFF, True),
    ("player_opt_speed", "はやさ", tuple((v, "%.1f" % v) for v in SPEEDS), 1.0),
    ("player_opt_doron", "ドロン", ON_OFF, False),
    ("player_opt_abekobe", "あべこべ", ON_OFF, False),
    ("player_opt_random", "ランダム", tuple((i, r[0]) for i, r in enumerate(RANDOMS)), 0),
    ("player_clear_voice", "クリアボイス", ON_OFF, True),
)

_SWAP = {"1": "2", "2": "1", "3": "4", "4": "3"}


def value(cfg, key):
    """設定の値。選べない値が入っていたら既定。"""
    _k, _name, values, default = next(i for i in ITEMS if i[0] == key)
    v = cfg.get(key, default)
    return v if any(v == x for x, _t in values) else default


def badges(cfg):
    """難易度選択に出す字(印の素材が無いとき)。icons() と同じ並び。"""
    out = []
    if value(cfg, "player_opt_speed") != 1.0:
        out.append("はやさ %.1f" % value(cfg, "player_opt_speed"))
    if value(cfg, "player_opt_doron"):
        out.append("ドロン")
    if value(cfg, "player_opt_abekobe"):
        out.append("あべこべ")
    if value(cfg, "player_opt_random"):
        out.append(RANDOMS[value(cfg, "player_opt_random")][0])
    if value(cfg, "player_auto"):
        out.append("オート")
    return out


def icons(cfg):
    """演奏画面に並べる印(スキンの ModeSymbol の中の名前)。はやさ・ドロン・
    あべこべ・ランダム・オートの順。切っているものは詰める。"""
    speed = value(cfg, "player_opt_speed")
    out = [] if speed == 1.0 else ["Speed/%d" % round(speed * 10)]
    for key, name in (("player_opt_doron", "Doron"), ("player_opt_abekobe", "Mirror")):
        if value(cfg, key):
            out.append(name)
    r = value(cfg, "player_opt_random")
    if r:
        out.append("Random" if r == 1 else "Hyper_Random")
    if value(cfg, "player_auto"):
        out.append("Auto")
    return out


def icon_text(name):
    """印の名前を字に(素材が無いとき)。"""
    if name.startswith("Speed/"):
        return "はやさ %.1f" % (int(name[6:]) / 10.0)
    return {"Doron": "ドロン", "Mirror": "あべこべ", "Random": RANDOMS[1][0],
            "Hyper_Random": RANDOMS[2][0], "Auto": "オート"}.get(name, name)


def chosen(cfg):
    """譜面に効くオプションだけを抜き出したもの(PlayerCore.play_options へ)。"""
    return {"speed": value(cfg, "player_opt_speed"),
            "doron": value(cfg, "player_opt_doron"),
            "abekobe": value(cfg, "player_opt_abekobe"),
            "random": RANDOMS[value(cfg, "player_opt_random")][1],
            "icons": icons(cfg)}


def _scaled(rows, at, k):
    """各行の at 番目(HS)に k を掛ける。"""
    return [r[:at] + (r[at] * k,) + r[at + 1:] for r in rows]


def apply(preview, opts, rng=None):
    """譜面データをオプションのとおりに作り替えた写しを返す。"""
    out = dict(preview)
    notes = list(preview.get("notes") or ())
    rate, flip = opts.get("random") or 0.0, bool(opts.get("abekobe"))
    if rate or flip:
        rng = rng or random
        notes = [n[:1] + (_SWAP.get(n[1], n[1])
                          if flip != (rate > 0 and rng.random() < rate) else n[1],) + n[2:]
                 for n in notes]
        # 打音の字(ド・カッ…)は並びで決まるので付け直す。HS を掛ける前の値で。
        labels = compute_se_labels([n[:4] for n in notes], preview.get("rolls") or (),
                                   preview.get("balloons") or (),
                                   preview.get("kusudamas") or ())[0]
        notes = [n[:4] + (lb,) + n[5:] for n, lb in zip(notes, labels)]
    k = float(opts.get("speed") or 1.0)
    if k != 1.0:
        notes = _scaled(notes, 3, k)
        for key, at in (("rolls", 4), ("balloons", 3), ("kusudamas", 3), ("span_se", 5),
                        ("bar_times", 2), ("scroll_changes", 1)):
            if preview.get(key):
                out[key] = _scaled(preview[key], at, k)
    out["notes"] = notes
    out["option_icons"] = list(opts.get("icons") or ())
    return out
