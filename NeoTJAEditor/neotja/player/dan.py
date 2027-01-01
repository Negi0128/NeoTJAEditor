"""段位道場の読み込み。

2つの形を読む。どちらも読むだけで、書き換えない。

* TNDE の段位の TJA(``COURSE:Dan`` / ``6``)。``#NEXTSONG`` で曲が並び、条件は
  ``EXAM1:g,100,100,m`` の形。``#NEXTSONG`` の後ろに書いた条件はその曲だけのもの。
* Anasoko の ``dani.json``。曲は別々の TJA。

読み方は友達の段位道場(第33版)のコードを参考にした(利用者の許可 2027-01-01)。
"""
import json
import os
import re
from dataclasses import dataclass, field

#: 条件の種類: 名前(画面に出す字)。
KINDS = {"Gauge": "魂ゲージ", "Great": "良の数", "Good": "可の数", "Miss": "不可の数",
         "Score": "スコア", "Roll": "連打数", "HitCount": "叩けた数", "MaxCombo": "コンボ数"}
#: 「未満」で見る条件(ほかは「以上」)。
LESS = ("Good", "Miss")
_TNDE_KINDS = {"g": "Gauge", "jp": "Great", "jg": "Good", "jb": "Miss", "s": "Score",
               "r": "Roll", "h": "HitCount", "c": "MaxCombo"}
RANKS = ("五級", "四級", "三級", "二級", "一級", "初段", "二段", "三段", "四段", "五段", "六段",
         "七段", "八段", "九段", "十段", "玄人", "名人", "超人", "達人", "外伝")
_COURSES = {"0": "Easy", "1": "Normal", "2": "Hard", "3": "Oni", "4": "Edit", "easy": "Easy",
            "normal": "Normal", "hard": "Hard", "oni": "Oni", "edit": "Edit", "ura": "Edit"}
#: 決まった名前が無い段位の札の名前(題は caption に出す)。
GAIDEN = "外伝"


def rank_of(name):
    """題やフォルダの名前に書かれた段位。無ければ ""。

    名前の頭か終わりにあるものだけ(「夏の段位 十段」「十段 2026」)。「挑戦！CBK段位十段
    Part2」のように、ほかの題の一部になっているものは外伝(利用者の指定 2027-01-02)。"""
    name = name.strip()
    if "挑戦" in name:
        return ""
    return next((r for r in RANKS if name.endswith(r)
                 or re.match(re.escape(r) + r"(?=[\s\d(（【\[「]|$)", name)), "")


#: 赤合格・金合格の点(grade)。
FAIL, RED, GOLD = 0, 1, 2


class DanError(ValueError):
    """段位として読めない(わけを利用者に見せる)。"""


@dataclass(frozen=True)
class Exam:
    kind: str
    #: (赤, 金)。通しの条件なら1つ、曲ごとなら曲の数だけ。
    limits: tuple

    @property
    def less(self):
        return self.kind in LESS

    @property
    def per_song(self):
        return len(self.limits) > 1

    @property
    def name(self):
        return KINDS[self.kind]

    def limit(self, song=0):
        return self.limits[song if self.per_song else 0]

    def grade(self, value, song=0):
        red, gold = self.limit(song)
        if self.less:
            return GOLD if value < gold else RED if value < red else FAIL
        return GOLD if value >= gold else RED if value >= red else FAIL


@dataclass
class DanSong:
    title: str
    subtitle: str = ""
    genre: str = ""
    wave: str = ""
    course: str = "Oni"
    level: object = None
    hidden: bool = False
    #: この曲だけの TJA の本文(1コース)。
    text: str = ""


@dataclass
class Dan:
    path: str
    title: str
    songs: list = field(default_factory=list)
    #: 段位の名前とは別に書いてある題(外伝など)。無ければ ""。
    caption: str = ""
    #: 魂ゲージの (赤, 金)。
    gauge: tuple = (100, 100)
    exams: list = field(default_factory=list)
    #: フォルダの名前に付いている並び順(無ければ None)。
    number: object = None

    @property
    def plate(self):
        """段位のフォルダにある札の絵(TNDE と同じ Dan_Plate.png)。無ければ ""。"""
        path = os.path.join(os.path.dirname(self.path), "Dan_Plate.png")
        return path if os.path.isfile(path) else ""

    def order(self):
        """段位の低い順。番号があればその順、決まった名前でなければ後ろ。"""
        if self.number is not None:
            return self.number
        return RANKS.index(self.title) if self.title in RANKS else len(RANKS)


def _int(text, what):
    try:
        return int(str(text).strip())
    except ValueError:
        raise DanError("%s の数字を読めません" % what)


def _exam(line):
    key, _, value = line.partition(":")
    v = [x.strip().lower() for x in value.split(",")]
    kind = _TNDE_KINDS.get(v[0]) if v else None
    if kind is None or len(v) < 3:
        raise DanError("%s の条件を読めません" % key)
    return key.strip().upper(), kind, (_int(v[1], key), _int(v[2], key))


def _plain(line):
    return line.partition("//")[0].strip()


def _header_name(subtitle):
    return subtitle[2:].strip() if subtitle[:2] in ("--", "++") else subtitle.strip()


def _level(text):
    m = re.match(r"\d+", str(text or "").strip())
    return int(m.group()) if m else None


def load_tja(path, text=None):
    """TNDE の段位の TJA。段位でなければ None。"""
    from neotja.player.core import read_text
    text = read_text(path) if text is None else text
    if "#NEXTSONG" not in text.upper():
        return None
    folder = os.path.dirname(path)
    head, songs, common, per_song = {}, [], {}, []
    started = False
    for raw in text.splitlines():
        line = _plain(raw)
        up = line.upper()
        if up.startswith("#START"):
            started = True
        elif up.startswith("#END") and started:
            break
        elif up.startswith("#NEXTSONG"):
            f = [x.strip().replace("\\,", ",")
                 for x in re.split(r"(?<!\\),", line[len("#NEXTSONG"):].strip())]
            if len(f) < 4:
                raise DanError("%d曲目の #NEXTSONG を読めません" % (len(songs) + 1))
            hidden = f[-1].lower() == "true"
            if f[-1].lower() in ("true", "false"):
                f.pop()
            extra = f[6:] if f[6:] != ["10", "10"] else []
            songs.append(DanSong(
                title=f[0], subtitle=_header_name(f[1]), genre=f[2],
                wave=os.path.join(folder, f[3]), hidden=hidden,
                course=_COURSES.get(extra[0].lower(), "Oni") if extra else "Oni",
                level=_level(extra[1]) if len(extra) > 1 else 10))
            songs[-1].text = []
            per_song.append({})
        elif re.match(r"EXAM\d+\s*:", up):
            key, kind, lim = _exam(line)
            (per_song[-1] if songs else common)[key] = (kind, lim)
        elif songs:
            songs[-1].text.append(raw)
        elif ":" in line and not line.startswith("#"):
            k, _, v = line.partition(":")
            head[k.strip().upper()] = v.strip()
    if not songs:
        return None
    balloons = [x.strip() for x in head.get("BALLOON", "").split(",") if x.strip()]
    bpm = head.get("BPM") or "120"
    for s in songs:
        # 曲の頭の #BPMCHANGE をその曲の BPM: にする(無ければ前の曲から続く)。
        codes = [_plain(x) for x in s.text]
        first = next((x for x in codes if x.upper().startswith("#BPMCHANGE")), "")
        begin = next((i for i, x in enumerate(codes) if x and not x.startswith("#")), len(codes))
        if first and codes.index(first) < begin:
            bpm = first.split(None, 1)[1].strip()
        n = sum(x.count("7") + x.count("9") for x in codes if x and not x.startswith("#"))
        s.text = "\n".join([
            "TITLE:" + s.title, "SUBTITLE:--" + s.subtitle, "BPM:" + bpm, "OFFSET:0",
            "WAVE:" + os.path.basename(s.wave), "COURSE:" + s.course, "LEVEL:%s" % (s.level or 10),
            "BALLOON:" + ",".join(balloons[:n]), "#START"] + s.text + ["#END", ""])
        del balloons[:n]
        last = [x for x in codes if x.upper().startswith("#BPMCHANGE")]
        if last:
            bpm = last[-1].split(None, 1)[1].strip()
    gauge, exams = (100, 100), []
    for key in sorted(set(common) | {k for d in per_song for k in d},
                      key=lambda k: int(k[4:])):
        rows = [d[key] for d in per_song if key in d]
        if key in common:
            kind, lim = common[key]
            if kind == "Gauge":
                gauge = lim
                continue
            exams.append(Exam(kind, (lim,)))
        elif len(rows) != len(songs) or len({r[0] for r in rows}) != 1:
            raise DanError("%s は全部の曲に同じ種類で書いてください" % key)
        else:
            exams.append(Exam(rows[0][0], tuple(r[1] for r in rows)))
    title, caption = head.get("TITLE") or os.path.splitext(os.path.basename(path))[0], ""
    if title not in RANKS:
        # 段位の名前ではない題(外伝など)。札の名前は、題かフォルダの名前から拾う。
        caption = title
        # 「15 十段」のように番号と段位だけのフォルダなら、題に別の段位の字があってもそちら。
        names = title, os.path.basename(folder)
        m = re.fullmatch(r"\d+[\s_.-]+(\S+?)(?: \(\d+\))?", names[1])
        title = (m.group(1) if m and m.group(1) in RANKS
                 else next((r for r in map(rank_of, names) if r), GAIDEN))
    return Dan(path, title, songs, caption, gauge, exams)


def _one_course(text, course):
    """TJA の本文から、全体のヘッダとそのコースだけを残す。"""
    head, block, keep, seen = [], [], None, False
    for raw in text.splitlines():
        up = _plain(raw).upper()
        if up.startswith("COURSE:"):
            keep = _COURSES.get(up[7:].strip().lower()) == course
            seen = True
        if not seen:
            head.append(raw)
        elif keep:
            block.append(raw)
    return "\n".join(head + block) + "\n" if block or not seen else ""


def load_json(path):
    """Anasoko の dani.json。"""
    from neotja.player.core import read_text
    try:
        d = json.loads(read_text(path))
        names, diffs = d["tja_Path"], d["tja_Diff"]
        kinds, borders = d["theme_Genre"], d["theme_Borders"]
        g = d.get("theme_Gauge") or {}
        gauge = (int(g.get("red", 100)), int(g.get("gold", 100)))
        exams = [Exam(k, tuple((int(v["red"]), int(v["gold"])) for v in b["values"]))
                 for k, b in zip(kinds, borders)]
    except json.JSONDecodeError as exc:
        raise DanError("dani.json の %d行目の書き方が違います" % exc.lineno) from exc
    except KeyError as exc:
        raise DanError("dani.json に「%s」がありません" % exc.args[0]) from exc
    except (TypeError, ValueError, AttributeError) as exc:
        raise DanError("dani.json の書き方が違います") from exc
    folder = os.path.dirname(path)
    genres = d.get("tja_Genre") or []
    hidden = d.get("tja_Hidden") or []
    songs, lack = [], []
    for i, rel in enumerate(names):
        p = os.path.normpath(os.path.join(folder, str(rel).replace("\\", "/")))
        # 段位のフォルダの外は読まない(もらった段位のこともあるため)。
        if not os.path.abspath(p).startswith(os.path.abspath(folder) + os.sep):
            raise DanError("%d曲目の場所が段位のフォルダの外です" % (i + 1))
        if not os.path.isfile(p):
            lack.append("%d曲目の譜面が見つかりません: %s" % (i + 1, os.path.relpath(p, folder)))
            continue
        course = _COURSES.get(str(diffs[i]) if i < len(diffs) else "3", "Oni")
        text = _one_course(read_text(p), course)
        if not text:
            lack.append("%d曲目の譜面に %s がありません: %s"
                        % (i + 1, course, os.path.relpath(p, folder)))
            continue
        h = {}
        for raw in text.splitlines():
            line = _plain(raw)
            if line.startswith("#"):
                break
            k, colon, v = line.partition(":")
            if colon:
                h[k.strip().upper()] = v.strip()
        songs.append(DanSong(
            title=h.get("TITLE") or os.path.splitext(os.path.basename(p))[0],
            subtitle=_header_name(h.get("SUBTITLE", "")),
            genre=(genres[i] if i < len(genres) else "") or h.get("GENRE", ""),
            wave=os.path.join(os.path.dirname(p), h.get("WAVE", "")),
            course=course, level=_level(h.get("LEVEL")),
            hidden=bool(hidden[i]) if i < len(hidden) else False, text=text))
    if lack:
        raise DanError("\n".join(lack))        # 足りない曲は全部まとめて知らせる
    for e in exams:
        if e.kind not in KINDS:
            raise DanError("条件「%s」は知らない種類です" % e.kind)
        if e.per_song and len(e.limits) != len(songs):
            raise DanError("条件「%s」の数が曲の数と合いません" % e.name)
    # フォルダの名前は「14,十段」。数字は並び順で、後ろが段位の名前。
    m = re.match(r"\s*(\d+)\s*,(.*)", os.path.basename(folder))
    name = m.group(2).strip() if m else os.path.basename(folder)
    title = str(d.get("title") or "").strip()
    if not (m and name):
        title, name = "", title or name
    if not rank_of(name):
        title, name = title or name, GAIDEN
    dan = Dan(path, name, songs, title if title != name else "", gauge, exams)
    dan.number = int(m.group(1)) if m else None
    return dan


def load(path):
    """段位を1つ読む。段位でなければ None、壊れていれば DanError。"""
    if os.path.basename(path).lower() == "dani.json":
        return load_json(path)
    return load_tja(path) if path.lower().endswith(".tja") else None


@dataclass(frozen=True)
class Failed:
    """読めなかった段位。why は利用者に見せるわけ(1行に1つ)。"""
    path: str
    why: str

    @property
    def title(self):
        """「14,十段」なら 十段、「21,」なら 21。"""
        name = (os.path.basename(os.path.dirname(self.path))
                if os.path.basename(self.path).lower() == "dani.json"
                else os.path.splitext(os.path.basename(self.path))[0])
        number, _, rest = name.partition(",")
        return rest.strip() or number.strip() or name

    @property
    def place(self):
        """まとまりのフォルダから見た場所。"""
        return os.path.join(os.path.basename(os.path.dirname(self.path)),
                            os.path.basename(self.path))


@dataclass
class DanSet:
    """段位のまとまり(1つのフォルダ)。"""
    name: str
    path: str
    dans: list = field(default_factory=list)
    #: 読めなかった段位(Failed)。
    failed: list = field(default_factory=list)


def _def_title(folder):
    from neotja.player.core import read_text
    for name in ("box.def",):
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            for line in read_text(p).splitlines():
                m = re.match(r"#?TITLE\s*:\s*(.+)", line.strip(), re.I)
                if m:
                    return m.group(1).strip()
    return ""


def _may_be_dan(path):
    """ふつうの TJA を、中身を読み解かずに外す(曲のフォルダには何千もある)。"""
    if not path.lower().endswith(".tja"):
        return True
    with open(path, "rb") as f:
        raw = f.read()
    return b"#NEXTSONG" in raw or b"#nextsong" in raw.lower()


def find_sets(root, stop=lambda: False):
    """root の下から段位を探して、1つ上のフォルダごとにまとめる。"""
    sets = {}
    for folder, dirs, files in os.walk(root):
        if stop():
            break
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))      # 作っている途中のもの
        names = [n for n in files if n.lower() == "dani.json"] or sorted(
            n for n in files if n.lower().endswith(".tja"))
        if "dani.json" in [n.lower() for n in names]:
            dirs[:] = []                     # fumen の中は段位ではない
        for n in names:
            p = os.path.join(folder, n)
            home = os.path.dirname(folder) if folder != root else folder
            try:
                if not _may_be_dan(p):
                    continue
                d = load(p)
            except (OSError, TypeError, ValueError, LookupError, AttributeError) as exc:
                # 1つの壊れたファイルで、ほかの段位まで出なくならないように。
                why = (str(exc) if isinstance(exc, DanError) else
                       "%s を開けません" % n if isinstance(exc, OSError) else
                       "%s の書き方が違います" % n)
                sets.setdefault(home, DanSet("", home)).failed.append(Failed(p, why))
                continue
            if d is not None:
                sets.setdefault(home, DanSet("", home)).dans.append(d)
    for s in sets.values():
        # dani.def の題は同じものが並びやすいので、フォルダの名前を使う
        # (並べるための頭の番号は出さない)。TNDE は box.def の題。
        base = os.path.basename(s.path.rstrip("\\/"))
        s.name = _def_title(s.path) or re.sub(r"^\d+[\s_.,-]+(?=\S)", "", base) or base
        s.dans.sort(key=lambda d: (d.order(), d.path))
    return sorted(sets.values(), key=lambda s: s.path)


def own_folders(cfg):
    """段位道場に足したフォルダ。"""
    raw = cfg.get("player_dan_folders")
    return [p for p in raw if isinstance(p, str) and p] if isinstance(raw, list) else []


def roots(cfg):
    """段位を探すフォルダ。登録したフォルダと、System の隣の Songs。"""
    from neotja import skin_cache
    from neotja.player import song_lists
    from neotja.player import dan_make
    out = [f["path"] for f in song_lists.folders(cfg)] + own_folders(cfg) + [dan_make.home(False)]
    system = skin_cache.find_system_dir(cfg)[0]
    if system is not None:
        out.append(os.path.join(str(system.parent), "Songs"))
    keep = []
    for p in sorted((os.path.normpath(p) for p in out if os.path.isdir(p)), key=len):
        k = song_lists.path_key(p)
        # 中に入っているフォルダは、外のフォルダと一緒に見つかる。
        if not any(k == q or k.startswith(q.rstrip("\\/") + os.sep) for q, _p in keep):
            keep.append((k, p))
    return [p for _k, p in keep]
