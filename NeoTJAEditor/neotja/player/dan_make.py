"""段位を作る。下書き(Draft)を、TNDE と Anasoko の2つの形で書き出す。

作った段位は NeoTJAEditor の「段位」フォルダに TNDE の形で置く。1つ上のフォルダが
段位パック(名前は box.def)。元の譜面や、ほかの所にある段位は書き換えない。
書き出しの形は友達の段位道場(第33版)を参考にした(利用者の許可 2027-01-01)。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass, field, replace

from neotja.player import dan as D
from neotja.player.dan import RANKS, Dan, DanError, DanSong, Exam, _plain

#: 条件を並べる順(選ぶときに回る順)。
KIND_ORDER = ("Good", "Miss", "Great", "Roll", "HitCount", "MaxCombo", "Score")
#: 新しく足した条件の (赤, 金)。
FIRST = {"Good": (50, 30), "Miss": (10, 5), "Great": (500, 600), "Roll": (50, 70),
         "HitCount": (600, 700), "MaxCombo": (300, 500), "Score": (800000, 900000)}
SONGS, EXAMS = 3, 3
TOP = 9999999
_CODES = {v: k for k, v in D._TNDE_KINDS.items()}
_NUMBER = {"Easy": 0, "Normal": 1, "Hard": 2, "Oni": 3, "Edit": 4}
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM\d|LPT\d)\s*(?:\.|$)", re.I)
GAIDEN = "外伝"


@dataclass
class Draft:
    """作っている途中の段位。曲はまだ選んでいなければ None。"""
    rank: str = "十段"
    caption: str = ""
    songs: list = field(default_factory=lambda: [None] * SONGS)
    gauge: tuple = (100, 100)
    exams: list = field(default_factory=list)
    #: パネルの画像(無ければ "")。
    plate: str = ""
    #: 直している段位のファイル。新しく作るなら ""。
    path: str = ""

    # --- 条件を直す ------------------------------------------------------
    def free_kinds(self, keep=""):
        used = {e.kind for e in self.exams}
        return [k for k in KIND_ORDER if k not in used or k == keep]

    def add_exam(self):
        if len(self.exams) >= EXAMS:
            return False
        kind = self.free_kinds()[0]
        self.exams.append(Exam(kind, (FIRST[kind],)))
        return True

    def turn_kind(self, i, way):
        """条件の種類を送る。数は、その種類の最初の数に戻す。"""
        e = self.exams[i]
        kinds = self.free_kinds(e.kind)
        kind = kinds[(kinds.index(e.kind) + way) % len(kinds)]
        self.exams[i] = Exam(kind, (FIRST[kind],) * len(e.limits))

    def turn_per_song(self, i):
        e = self.exams[i]
        self.exams[i] = Exam(e.kind, e.limits[:1] if e.per_song else e.limits * SONGS)

    def set_limit(self, i, song, which, value):
        """条件の数を入れる。i = -1 は魂ゲージ、which は 0 = 合格・1 = 金合格。

        金が合格より緩くならないように、もう片方も一緒に動かす。"""
        if i < 0:
            pair, less, low, high = list(self.gauge), False, 0, 100
        else:
            e = self.exams[i]
            pair, less = list(e.limits[song]), e.less
            low, high = int(less), TOP
        pair[which] = max(low, min(high, int(value)))
        if (pair[1] > pair[0]) if less else (pair[1] < pair[0]):
            pair[1 - which] = pair[which]
        if i < 0:
            self.gauge = tuple(pair)
        else:
            rows = list(e.limits)
            rows[song] = tuple(pair)
            self.exams[i] = Exam(e.kind, tuple(rows))

    def dan(self):
        """いまの中身を、遊ぶときの形にする(まだ保存していなくてもよい)。"""
        here = self.path or next((s.wave for s in self.songs if s), "")
        return Dan(here, self.rank, [replace(s) for s in self.songs if s], self.caption,
                   self.gauge, list(self.exams))


def draft_of(dan):
    """できている段位から下書きを作る。"""
    rank = next((r for r in RANKS if r in dan.title), GAIDEN)
    caption = dan.caption or (dan.title if rank != dan.title and dan.title not in RANKS else "")
    songs = [replace(s) for s in dan.songs[:SONGS]]
    if len(dan.songs) != SONGS:
        raise DanError("3曲の段位だけ直せます")
    return Draft(rank, caption, songs, tuple(dan.gauge), list(dan.exams), dan.plate, dan.path)


def song_from(path, course):
    """ふつうの譜面から、段位の1曲。"""
    from neotja.player.core import read_text
    text = D._one_course(read_text(path), course)
    if not text:
        raise DanError("その難易度がありません")
    h = _headers(text)
    wave = h.get("WAVE", "")
    song = DanSong(title=h.get("TITLE") or os.path.splitext(os.path.basename(path))[0],
                   subtitle=D._header_name(h.get("SUBTITLE", "")), genre=_genre(path, h),
                   wave=os.path.join(os.path.dirname(path), wave) if wave else "",
                   course=course, level=D._level(h.get("LEVEL")), text=text)
    body(song)                          # 書き出せない譜面は、選んだときに分かる
    return song


def _genre(path, h):
    if h.get("GENRE"):
        return h["GENRE"]
    from neotja.player import song_lists
    d = os.path.dirname(os.path.abspath(path))
    for _ in range(4):                  # 近い box.def のジャンル
        box = song_lists.parse_box_def(d)
        if box is not None:
            return box.get("genre") or box.get("title") or ""
        d = os.path.dirname(d)
    return ""


def _headers(text):
    h = {}
    for raw in text.splitlines():
        line = _plain(raw)
        if line.startswith("#"):
            break
        k, colon, v = line.partition(":")
        if colon:
            h[k.strip().upper()] = v.strip()
    return h


def _code(line):
    """行の命令の名前(#SCROLL など)。命令でなければ ""。"""
    line = _plain(line)
    return line.split()[0].upper() if line.startswith("#") else ""


def body(song):
    """(#START と #END の間の行, 風船の打数)。段位に入れられない譜面は DanError。"""
    lines, on = [], False
    for raw in song.text.splitlines():
        code = _code(raw)
        if code == "#START":
            if on:
                break
            on = True
        elif code == "#END" and on:
            break
        elif on:
            lines.append(raw)
    if not any(_plain(x) and not _code(x) for x in lines):
        raise DanError("「%s」の譜面を読めません" % song.title)
    h = _headers(song.text)
    if any(h.get(k) for k in ("BALLOONNOR", "BALLOONEXP", "BALLOONMAS")):
        raise DanError("「%s」は分岐ごとの風船があるので、段位に入れられません" % song.title)
    count = sum(x.count("7") + x.count("9") for x in map(_plain, lines) if not x.startswith("#"))
    hits = [x.strip() for x in h.get("BALLOON", "").split(",") if x.strip()]
    # 1本の BALLOON を3曲で分け合うので、数がずれると次の曲の風船が狂う。
    return lines, (hits + ["5"] * count)[:count]


def _lead(lines):
    """最初の音符より前の命令 {名前: 行の番号}。"""
    out = {}
    for i, raw in enumerate(lines):
        code = _code(raw)
        if code:
            out.setdefault(code, i)
        elif _plain(raw):
            break
    return out


def _seconds(text, what):
    try:
        return float(text)
    except ValueError:
        raise DanError("%s の数字を読めません" % what)


def _num(v):
    return ("%.6f" % v).rstrip("0").rstrip(".") if v else "0"


def check(draft):
    """保存できなければ DanError。"""
    for i, s in enumerate(draft.songs):
        if s is None:
            raise DanError("%d曲目を選んでください" % (i + 1))
        if not os.path.isfile(s.wave):
            raise DanError("%d曲目の音源が見つかりません" % (i + 1))
        body(s)


def safe_name(text, default="段位"):
    """ファイルの名前に使える字だけにする。"""
    name = _BAD.sub("_", text).strip().rstrip(". ")[:80].rstrip(". ")
    return "_" + name if _DEVICE.match(name) else name or default


def _file_names(songs):
    """曲ごとのファイルの名前(拡張子なし)。同じ題が並んだら番号を足す。"""
    out = []
    for s in songs:
        base = name = safe_name(s.title, "曲")
        n = 2
        while name.casefold() in [x.casefold() for x in out]:
            name, n = "%s (%d)" % (base, n), n + 1
        out.append(name)
    return out


def _line(text):
    """題など、1行に書く字。「//」から後ろは注釈になるので、全角にする。"""
    return re.sub(r"[\x00-\x1f]+", " ", text).replace("//", "／／").strip()


def _encode(text):
    """TNDE の段位と同じ CP932。入らない字があるときだけ UTF-8(BOM 付き)。"""
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    try:
        return text.encode("cp932")
    except UnicodeEncodeError:
        return text.encode("utf-8-sig")


def tnde_text(draft):
    """TNDE の段位の TJA。"""
    songs, names = draft.songs, _file_names(draft.songs)
    parts = [body(s) for s in songs]
    heads = [_headers(s.text) for s in songs]
    title = _line(draft.caption) if draft.rank == GAIDEN and draft.caption else draft.rank
    out = ["TITLE:" + title, "SUBTITLE:--", "COURSE:6", "SCOREMODE:2", "LEVEL:10",
           "BPM:" + (heads[0].get("BPM") or "120"), "WAVE:" + names[0] + ".ogg",
           "BALLOON:" + ",".join(x for _b, hits in parts for x in hits),
           "EXAM1:g,%d,%d,m" % draft.gauge]

    def exams(song=None):
        for k, e in enumerate(draft.exams, 2):
            if e.per_song == (song is not None):
                red, gold = e.limits[song or 0]
                yield "EXAM%d:%s,%d,%d,%s" % (k, _CODES[e.kind], red, gold, "l" if e.less else "m")

    out += list(exams()) + ["#START"]
    for i, (s, name, (lines, _hits), h) in enumerate(zip(songs, names, parts, heads)):
        cells = [_line(s.title), _line(s.subtitle), _line(s.genre), name + ".ogg", "0", "0",
                 str(_NUMBER.get(s.course, 3)), str(s.level or 10)]
        cells += ["true"] if s.hidden else []
        out.append("#NEXTSONG " + ",".join(c.replace(",", "\\,") for c in cells))
        out += exams(i)
        # 前の曲の続きにならないように、書いていないものだけ元へ戻す。
        lead, off = _lead(lines), _seconds(h.get("OFFSET") or "0", "OFFSET")
        if off:
            out.append("#DELAY " + _num(-off))
        for code, value in (("#BPMCHANGE", h.get("BPM") or "120"), ("#MEASURE", "4/4"),
                            ("#SCROLL", "1")):
            if code not in lead:
                out.append(code + " " + value)
        if i and not {"#BARLINEON", "#BARLINEOFF"} & set(lead):
            out.append("#BARLINEON")
        if i and not {"#GOGOSTART", "#GOGOEND"} & set(lead):
            out.append("#GOGOEND")
        out += lines
    return "\n".join(out + ["#END", ""])


def single_text(song, name):
    """1曲だけの TJA(Anasoko の fumen)。頭の #DELAY は OFFSET に戻す。"""
    lines, hits = body(song)
    h = _headers(song.text)
    off = _seconds(h.get("OFFSET") or "0", "OFFSET")
    at = _lead(lines).get("#DELAY")
    if at is not None:
        off -= _seconds((_plain(lines[at]).split() + ["0"])[1], "#DELAY")
        lines = lines[:at] + lines[at + 1:]
    head = ["TITLE:" + _line(song.title), "SUBTITLE:--" + _line(song.subtitle),
            "BPM:" + (h.get("BPM") or "120"), "WAVE:" + name + ".ogg", "OFFSET:" + _num(off),
            "DEMOSTART:" + (h.get("DEMOSTART") or "0"), "GENRE:" + _line(song.genre), "",
            "COURSE:" + song.course, "LEVEL:%s" % (song.level or 10),
            "BALLOON:" + ",".join(hits)]
    head += [k + ":" + h[k] for k in ("SCOREMODE", "SCOREINIT", "SCOREDIFF") if h.get(k)]
    return "\n".join(head + ["", "#START"] + lines + ["#END", ""])


def _copy_audio(src, dst):
    """音源を ogg で置く。ogg はそのまま、ほかの形は直す。"""
    with open(src, "rb") as f:
        ogg = f.read(4) == b"OggS"
    if ogg:
        shutil.copyfile(src, dst)
        return
    from neotja.recorder import _ffmpeg_exe
    got = subprocess.run([_ffmpeg_exe(), "-v", "error", "-y", "-i", src, "-vn", "-c:a",
                          "libvorbis", "-q:a", "6", dst], stdin=subprocess.DEVNULL,
                         capture_output=True, timeout=180,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if got.returncode or not os.path.isfile(dst):
        raise DanError("音源を直せませんでした: %s" % os.path.basename(src))


def _write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def write_tnde(draft, folder):
    """folder(作ってある)へ TNDE の形で書く。TJA の道を返す。"""
    check(draft)
    path = os.path.join(folder, safe_name(draft.rank) + ".tja")
    _write(path, _encode(tnde_text(draft)))
    for s, name in zip(draft.songs, _file_names(draft.songs)):
        _copy_audio(s.wave, os.path.join(folder, name + ".ogg"))
    _copy_plate(draft, folder)
    return path


def _copy_plate(draft, folder):
    """利用者が選んだパネルの画像を、TNDE と同じ名前で置く。"""
    if draft.plate and os.path.isfile(draft.plate):
        from PySide6.QtGui import QImage
        im = QImage(draft.plate)
        if not im.isNull():
            im.save(os.path.join(folder, "Dan_Plate.png"), "PNG")


def write_anasoko(draft, folder):
    """folder(作ってある)へ Anasoko の形で書く。"""
    check(draft)
    fumen = os.path.join(folder, "fumen")
    os.makedirs(fumen)
    names = _file_names(draft.songs)
    for s, name in zip(draft.songs, names):
        _write(os.path.join(fumen, name + ".tja"), _encode(single_text(s, name)))
        _copy_audio(s.wave, os.path.join(fumen, name + ".ogg"))
    data = {
        "title": draft.caption,
        "tja_Path": ["fumen\\%s.tja" % n for n in names],
        "tja_Diff": [_NUMBER.get(s.course, 3) for s in draft.songs],
        "tja_Genre": [s.genre for s in draft.songs],
        "tja_Hidden": [bool(s.hidden) for s in draft.songs],
        "theme_Genre": [e.kind for e in draft.exams],
        "theme_Continuous": [not e.per_song for e in draft.exams],
        "theme_Gauge": {"red": float(draft.gauge[0]), "gold": float(draft.gauge[1])},
        "theme_Borders": [{"values": [{"red": r, "gold": g} for r, g in e.limits]}
                          for e in draft.exams]}
    _write(os.path.join(folder, "dani.json"),
           json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8-sig"))


# --- 段位パック ------------------------------------------------------------
def home(create=True):
    """作った段位を置くフォルダ。"""
    from neotja import user_dirs
    path = user_dirs.user_dir("dans", create)
    if not create and not path.is_dir() and user_dirs.base_override is None:
        other = user_dirs._fallback_root() / path.name      # exe の横に書けないとき
        path = other if other.is_dir() else path
    return str(path)


def is_own(path):
    """NeoTJAEditor で作った段位・パックか。"""
    a, b = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(home(False)))
    return a.startswith(b + os.sep)


def _free(folder, name):
    """folder の中で、まだ無い名前の道。"""
    path, n = os.path.join(folder, name), 2
    while os.path.exists(path):
        path, n = os.path.join(folder, "%s (%d)" % (name, n)), n + 1
    return path


def create_pack(name):
    """新しいパックのフォルダ。"""
    path = _free(home(), safe_name(name, "段位パック"))
    os.makedirs(path)
    rename_pack(path, name)
    return path


def pack_set(path):
    """自分のパックを読む(まだ段位が無くてもよい)。"""
    got = next((s for s in D.find_sets(path)
                if os.path.normcase(s.path) == os.path.normcase(path)), None)
    return got or D.DanSet(D._def_title(path) or os.path.basename(path), path)


def packs():
    """自分のパックのフォルダ。"""
    h = home(False)
    if not os.path.isdir(h):
        return []
    return [e.path for e in sorted(os.scandir(h), key=lambda e: e.name)
            if e.is_dir() and not e.name.startswith(".")]


def rename_pack(path, name):
    """パックの名前を替える(フォルダの名前はそのまま)。"""
    if not is_own(path):
        raise DanError("ほかの所にある段位は変えられません")
    _write(os.path.join(path, "box.def"),
           _encode("#TITLE:%s\n#GENRE:段位道場\n" % (_line(name) or "段位パック")))


def trash(path):
    """自分の段位・パックをごみ箱へ移す。できたら True。"""
    from PySide6.QtCore import QFile
    if not is_own(path) or not os.path.isdir(path):
        return False
    got = QFile.moveToTrash(path)
    return bool(got[0] if isinstance(got, tuple) else got)


def _move(src, dst):
    """フォルダを移す。演奏した直後は音源をまだ読んでいることがあるので、少し待つ。"""
    for left in range(15, -1, -1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not left:
                raise DanError("音源を使っているので保存できません。少し待ってからもう一度保存してください")
            time.sleep(.1)


def save(draft, pack):
    """パックへ保存する。できた TJA の道を返す。

    別の所に全部書いてから入れ替えるので、途中で失敗しても前の段位は残る。"""
    if not is_own(pack):
        raise DanError("ほかの所にある段位は変えられません")
    check(draft)
    new = "%02d %s" % (RANKS.index(draft.rank) + 1, draft.rank)
    old = os.path.dirname(draft.path) if draft.path and is_own(draft.path) else ""
    if old and os.path.normcase(os.path.dirname(old)) != os.path.normcase(pack):
        old = ""
    tmp = tempfile.mkdtemp(prefix=".作成中", dir=home())
    try:
        made = write_tnde(draft, tmp)
        keep = old and re.sub(r" \(\d+\)$", "", os.path.basename(old)) == new
        target = old if keep else _free(pack, new)
        if old:
            aside = tempfile.mkdtemp(prefix=".前の段位", dir=home())
            os.rmdir(aside)
            _move(old, aside)
            try:
                os.replace(tmp, target)
            except OSError:
                os.replace(aside, old)
                raise
            shutil.rmtree(aside, ignore_errors=True)
        else:
            os.replace(tmp, target)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return os.path.join(target, os.path.basename(made))


def export(dans, name, out, form):
    """段位(いくつでも)を ZIP にする。form は "tnde" / "anasoko"。"""
    root = safe_name(name, "段位パック")
    used, extra = [], len(RANKS) - 1
    with tempfile.TemporaryDirectory(prefix="neotja_dan_") as tmp:
        base = os.path.join(tmp, root)
        os.makedirs(base)
        for d in dans:
            draft = draft_of(d)
            i = RANKS.index(draft.rank)
            if form == "anasoko":
                if draft.rank == GAIDEN or i in used:       # 番号は重ねられない
                    i, extra = extra, extra + 1
                used.append(i)
                folder = os.path.join(base, "%d,%s" % (i, draft.rank))
            else:
                folder = _free(base, "%02d %s" % (i + 1, draft.rank))
            os.makedirs(folder)
            (write_anasoko if form == "anasoko" else write_tnde)(draft, folder)
        if form == "anasoko":
            _write(os.path.join(base, "dani.def"), _encode("TITLE:%s\nINDEX:0" % _line(name)))
        else:
            _write(os.path.join(base, "box.def"),
                   _encode("#TITLE:%s\n#GENRE:段位道場\n" % _line(name)))
        part = out + ".part"
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                for folder, _dirs, files in os.walk(base):
                    for f in sorted(files):
                        p = os.path.join(folder, f)
                        # 音源はもう縮んでいるので、そのまま入れる。
                        z.write(p, os.path.relpath(p, tmp), zipfile.ZIP_STORED
                                if f.lower().endswith((".ogg", ".png")) else zipfile.ZIP_DEFLATED)
            os.replace(part, out)
        finally:
            if os.path.exists(part):
                os.remove(part)
