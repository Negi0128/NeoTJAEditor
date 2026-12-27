"""zip / mcz / mc から譜面と音源を取り出す。画面は持たない。

取り出し先は元のファイルの隣に作る新しいフォルダ。元のファイルにも、前から
あるフォルダにも触らない(同じ名前があれば _2 を付ける)。
"""
import os
import re
import shutil
import tempfile
import zipfile
import zlib

from neotja import malody

EXTS = (".zip", ".mcz", ".mc")
_SOUND = (".ogg", ".mp3", ".wav", ".flac", ".m4a", ".aac", ".opus")
#: zip から取り出してよいもの。実行できるものは出さない。
_KEEP = _SOUND + (".tja", ".json", ".def", ".lrc", ".png", ".jpg", ".jpeg",
                  ".bmp", ".webp", ".gif")
_TEXT_MAX = 20 * 1024 * 1024
_TOTAL_MAX = 1024 * 1024 * 1024


class PackError(ValueError):
    """開けなかった理由。そのまま画面に出す。"""


class Choice:
    """中にあった譜面1つ。"""

    def __init__(self, label, folder, make):
        self.label = label
        self.folder = folder            # 作るフォルダの名前
        self.make = make                # make(作業フォルダ) → TJA の名前


def is_pack(path):
    return str(path).lower().endswith(EXTS)


def safe_name(s, fallback="譜面"):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", s).strip().rstrip(". ")[:80]
    s = s.rstrip(". ")
    if re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", s, re.I):
        s = "_" + s
    return s or fallback


def _decode(raw):
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def _write_tja(path, text):
    """普段と同じ cp932。表せない字があるときだけ BOM つきの UTF-8。"""
    try:
        raw = text.encode("cp932")
    except UnicodeEncodeError:
        raw = text.encode("utf-8-sig")
    with open(path, "wb") as f:
        f.write(raw)


def _name(info):
    """zip の中の名前。UTF-8 の印が無いものは日本語 Windows の字とみなす。"""
    n = info.filename
    if not info.flag_bits & 0x800:
        try:
            n = n.encode("cp437").decode("cp932")
        except UnicodeError:
            pass
    return n.replace("\\", "/")


def _ext(name):
    return os.path.splitext(name)[1].lower()


def _split(name):
    d, _, b = name.rpartition("/")
    return d, b


def _mc_choice(mc, near, copy):
    """near: 同じ場所の音源の名前。copy(名前, 書き先)で取り出す。"""
    base = safe_name(mc.title)
    want = mc.sound.replace("\\", "/").rpartition("/")[2].lower()
    src = next((n for n in near if _split(n)[1].lower() == want), None)
    if src is None and len(near) == 1:
        src = near[0]

    def make(work):
        # 音源は数字の名前なので、曲名にそろえる
        wave = base + (_ext(src or want) or ".ogg")
        try:
            text = malody.convert(mc, wave)
        except (malody.MalodyError, ArithmeticError) as e:
            raise PackError("この譜面は変換できませんでした。\n%s" % e)
        if src is not None:
            copy(src, os.path.join(work, wave))
        _write_tja(os.path.join(work, base + ".tja"), text)
        return base + ".tja"
    label = mc.title + (" / " + mc.version if mc.version else "")
    return Choice(label, base, make)


class Pack:
    """with で使う。choices が開ける譜面の一覧。"""

    def __init__(self, path):
        self.path = path
        self._zip = None
        self.choices = []
        try:
            if _ext(path) == ".mc":
                self._read_mc()
            else:
                self._read_zip()
        except (OSError, zipfile.BadZipFile, zlib.error,
                NotImplementedError, RuntimeError, EOFError) as e:
            self.close()
            raise PackError("ファイルを開けませんでした。\n%s" % e)
        except PackError:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    def _read_mc(self):
        if os.path.getsize(self.path) > _TEXT_MAX:
            raise PackError("譜面が大きすぎます。")
        with open(self.path, "rb") as f:
            mc = malody.peek(_decode(f.read()))
        if mc is None:
            raise PackError("太鼓の譜面ではありません。")
        d = os.path.dirname(os.path.abspath(self.path))
        near = [n for n in os.listdir(d) if _ext(n) in _SOUND]
        # 隣に音源がたくさんある場所では、名前が合うものだけを使う
        want = mc.sound.lower()
        near = [n for n in near if n.lower() == want]
        self.choices = [_mc_choice(
            mc, near, lambda n, dst: shutil.copyfile(os.path.join(d, n), dst))]

    def _read_zip(self):
        self._zip = zipfile.ZipFile(self.path)
        files = {}
        for i in self._zip.infolist():
            n = _name(i)
            if not n.endswith("/") and not n.startswith("__MACOSX/"):
                files[n] = i
        if sum(i.file_size for i in files.values()) > _TOTAL_MAX:
            raise PackError("中身が大きすぎます。")

        def copy(name, dst):
            with self._zip.open(files[name]) as r, open(dst, "wb") as w:
                shutil.copyfileobj(r, w)

        def text(name):
            if files[name].file_size > _TEXT_MAX:
                raise PackError("譜面が大きすぎます。")
            return _decode(self._zip.read(files[name]))
        stem = safe_name(os.path.splitext(os.path.basename(self.path))[0])
        for n in files:
            if _ext(n) == ".tja":
                self.choices.append(self._tja_choice(n, files, copy, stem))
        found = False
        for n in files:
            if _ext(n) == ".mc":
                found = True
                mc = malody.peek(text(n))
                if mc is not None:
                    near = [s for s in files if _ext(s) in _SOUND
                            and _split(s)[0] == _split(n)[0]]
                    self.choices.append(_mc_choice(mc, near, copy))
        if not self.choices:
            raise PackError("太鼓の譜面がありません。" if found
                            else "中に譜面がありません。")

    @staticmethod
    def _tja_choice(name, files, copy, stem):
        folder = _split(name)[0]
        prefix = folder + "/" if folder else ""

        def make(work):
            # 譜面のあるフォルダを、並びのまま取り出す
            for n in files:
                if not n.startswith(prefix) or _ext(n) not in _KEEP:
                    continue
                parts = [p for p in n[len(prefix):].split("/")
                         if p not in ("", ".", "..")]
                if not parts:
                    continue
                dst = os.path.join(work, *[safe_name(p, "_") for p in parts])
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                copy(n, dst)
            return safe_name(_split(name)[1], "_")
        return Choice(name[:-4], safe_name(folder.rpartition("/")[2], stem)
                      if folder else stem, make)

    def extract(self, choice):
        """元のファイルの隣へ取り出し、TJA の道筋を返す。途中で失敗したら
        何も残さない。"""
        root = os.path.dirname(os.path.abspath(self.path))
        work = None
        try:
            work = tempfile.mkdtemp(prefix=".neotja_", dir=root)
            tja = choice.make(work)
            for n in range(1, 1000):
                dst = os.path.join(root, choice.folder
                                   + ("" if n == 1 else "_%d" % n))
                if not os.path.lexists(dst):
                    os.rename(work, dst)
                    work = None
                    return os.path.join(dst, tja)
            raise PackError("取り出し先を作れませんでした。")
        except (OSError, zipfile.BadZipFile, zlib.error,
                NotImplementedError, RuntimeError, EOFError, ValueError) as e:
            if isinstance(e, PackError):
                raise
            raise PackError("取り出せませんでした。\n%s" % e)
        finally:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
