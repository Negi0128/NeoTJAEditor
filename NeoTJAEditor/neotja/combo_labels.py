"""選んだ音符に出すコンボ番号の、間引きと枠のまとめ方(Qt を使わない計算だけ)。

作譜ペインと上のレーンの両方で同じ決め方をする(利用者の指定 2026-12-10:
「1と2で 作譜も同じに」)。

- 枠: 続けて選ばれていて(コンボ番号が連続)、枠どうしがくっつく音符は、
  1つの枠にまとめる。
- 数字: 隣とぶつかるときは間引く。1, 2, 5, 10, 20, 50 … の倍数のうち、
  ぶつからない最も細かい刻みを選ぶ。まとめた枠の最初と最後の番号は必ず出す
  (ぶつかる倍数のほうを落とす)。
"""

#: 数字の刻みの候補。
STEPS = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000)


def merge_runs(items, touch_gap=0.0):
    """枠をまとめる。

    items: 左から順に [(左端, 右端, コンボ番号)]。
    返り値: [(左端, 右端, 最初の番号, 最後の番号)]。番号が続いていて、
    前の右端 + touch_gap >= 次の左端 のものを1つにする。"""
    runs = []
    for x0, x1, n in items:
        if runs:
            a0, a1, n0, n1 = runs[-1]
            if n == n1 + 1 and a1 + touch_gap >= x0:
                runs[-1] = (a0, max(a1, x1), n0, n)
                continue
        runs.append((x0, x1, n, n))
    return runs


def pick_labels(items, ends, gap=4.0):
    """出す番号を選ぶ。

    items: 左から順に [(中心 x, 幅, 番号)](画面に入っているぶん)。
    ends: 必ず出す番号の集合(まとめた枠の最初と最後)。
    返り値: 出す番号の集合。"""
    if not items:
        return set()

    def clash(a, b):
        return a[0] + a[1] / 2 + gap > b[0] - b[1] / 2

    step = STEPS[-1]
    for s in STEPS:
        prev = None
        ok = True
        for it in items:
            if it[2] % s:
                continue
            if prev is not None and clash(prev, it):
                ok = False
                break
            prev = it
        if ok:
            step = s
            break
    # 端を先に置き、それとぶつかる倍数を落とす。
    shown = []
    for it in items:
        if it[2] in ends or it[2] % step == 0:
            if shown and clash(shown[-1], it):
                if it[2] in ends and shown[-1][2] not in ends:
                    shown[-1] = it
                    # 差し替えた端が、さらに手前の倍数ともぶつかるなら落とす。
                    while (len(shown) >= 2 and clash(shown[-2], shown[-1])
                           and shown[-2][2] not in ends):
                        del shown[-2]
                continue
            shown.append(it)
    return {it[2] for it in shown}
