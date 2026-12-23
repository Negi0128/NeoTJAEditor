"""譜面ファイルの読み取り(本文・ヘッダ・コースごとのレベル)。Player の曲一覧が使う。"""


def _read_text(path):
    """TJA を読む。cp932 の譜面が多いので、UTF-8 で読めなければそちらへ。

    player/core.py にも同じものがあるが、あちらを import すると PreviewDock
    (= 音声エンジン一式)まで芋づるで読み込まれる。一覧を出すだけの画面に
    音声デバイスを開かせたくないので、ここでは独立に持つ。
    """
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "cp932", "shift_jis"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    # 全滅。壊れた譜面でも一覧には出したいので、読めない文字は潰して返す。
    return raw.decode("utf-8", errors="replace")


def _header_value(content, key):
    """ヘッダ(例 TITLE:)の最初の値を返す。無ければ空文字。"""
    prefix = key.upper() + ":"
    for line in content.splitlines():
        t = line.strip()
        if t.upper().startswith(prefix):
            return t[len(prefix):].strip()
    return ""


def _levels_by_course(content, analyzer):
    """コースキー -> LEVEL の対応を作る。

    レベルだけは parse_courses が返してくれない(実際に流して確認した戻り値の
    キーは key/label/color/data/notes/don_count/ka_count/measures/time/
    rolls_info/balloons_info で、level は無い)。level を持っているのは
    build_preview_timeline だが、あれはコース1つ分のタイムラインを丸ごと
    組み立てるので、一覧のために全譜面×全コースで回す代物ではない。
    そこでヘッダ行だけを拾う。COURSE: の解釈は analyzer.DIFF をそのまま
    使い、表記ゆれ(0/Easy など)の扱いが解析器とずれないようにしている。

    同じコースが2回出てくる譜面では最初のものを採る(後段の分岐用ダミー等で
    上書きされないように)。
    """
    levels = {}
    cur = "Oni"
    for raw in content.splitlines():
        s = raw.split("//")[0].strip()
        if s.upper().startswith("COURSE:"):
            cur = analyzer.course_key(s[7:])
        elif s.upper().startswith("LEVEL:"):
            try:
                levels.setdefault(cur, int(s[6:].strip()))
            except ValueError:
                # LEVEL が空、あるいは「9★」のような自由記述。レベル表示が
                # 空欄になるだけなので黙って捨てる。
                pass
    return levels
