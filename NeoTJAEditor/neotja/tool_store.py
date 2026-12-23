"""exe に畳んで入れた道具(ffmpeg・yt-dlp・Deno・cloudflared)の出し入れ。

**なぜ要るのか**

onefile の exe は、起動のたびに中身を全部 %TEMP% へ展開する。道具だけで
約 280MB あり、窓が出るまでの時間の大半がその書き出しだった(閉じるたびに
消すので、次もまた同じだけ待つ)。

そこで道具は LZMA で縮めて exe のリソース(RCDATA)に置き、要るときに1回だけ

    %LOCALAPPDATA%\\NeoTJAEditor\\tools\\<名前>-<中身の指紋の頭>.exe

へ書き出す。リソースは展開の対象にならないので、起動では触られない。
exe が1つなのは今までどおり。

- 中身は使う前に(1回の起動につき1度)指紋で確かめ、違っていれば出し直す。
- 新しい版で中身が変わると名前も変わる。古いものはそのとき消す。
- 書けなかったら %TEMP% 側へ。それも駄目なら None(呼ぶ側は「無い」扱い)。

リソースが無いとき(ソースから動かしているとき)は何もしない。
目録とデータを作るのは NeoTJAEditor.spec(pack)。
"""
import hashlib
import json
import lzma
import os
import sys
import tempfile
import threading

#: リソースの名前。目録と、道具ごとのデータ(PREFIX + 番号)。
MANIFEST = "NEOTJA_TOOLS"
PREFIX = "NEOTJA_TOOL_"
RT_RCDATA = 10

FFMPEG = "ffmpeg.exe"

_lock = threading.Lock()
_manifest = None
#: この起動で中身を確かめ終えたもの {名前: 道筋}。
_ready = {}


# ---- 組み立てる側 ----
def pack(tools, out_dir):
    """tools({名前: 元のファイル})を縮めて out_dir へ置き、EXE の resources に
    渡す並びを返す。前に縮めたものと中身が同じなら使い回す。"""
    os.makedirs(out_dir, exist_ok=True)
    listed, res = {}, []
    for i, (name, src) in enumerate(sorted(tools.items())):
        with open(src, "rb") as f:
            data = f.read()
        digest = hashlib.sha256(data).hexdigest()
        dst = os.path.join(out_dir, "%s.xz" % digest[:16])
        if not os.path.exists(dst):
            with open(dst + ".part", "wb") as f:
                f.write(lzma.compress(data, preset=6))
            os.replace(dst + ".part", dst)
        listed[name] = {"id": PREFIX + str(i), "size": len(data),
                        "sha256": digest}
        res.append("%s,%d,%s,0" % (dst, RT_RCDATA, PREFIX + str(i)))
    path = os.path.join(out_dir, "manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(listed, f)
    res.append("%s,%d,%s,0" % (path, RT_RCDATA, MANIFEST))
    return res


# ---- 使う側 ----
def _read_resource(name):
    """自分の exe のリソースを読む。無ければ None。"""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FindResourceW.argtypes = (w.HMODULE, w.LPCWSTR, ctypes.c_void_p)
    k.FindResourceW.restype = ctypes.c_void_p
    k.SizeofResource.argtypes = (w.HMODULE, ctypes.c_void_p)
    k.SizeofResource.restype = w.DWORD
    k.LoadResource.argtypes = (w.HMODULE, ctypes.c_void_p)
    k.LoadResource.restype = ctypes.c_void_p
    k.LockResource.argtypes = (ctypes.c_void_p,)
    k.LockResource.restype = ctypes.c_void_p
    h = k.FindResourceW(None, name, RT_RCDATA)
    if not h:
        return None
    size = k.SizeofResource(None, h)
    p = k.LockResource(k.LoadResource(None, h))
    return ctypes.string_at(p, size) if p and size else None


def _tools():
    """目録。exe に入っていなければ空。"""
    global _manifest
    if _manifest is None:
        try:
            raw = _read_resource(MANIFEST)
            got = json.loads(raw.decode("utf-8")) if raw else {}
        except (OSError, ValueError):
            got = {}
        _manifest = got
    return _manifest


def _dirs():
    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield os.path.join(local, "NeoTJAEditor", "tools")
    yield os.path.join(tempfile.gettempdir(), "NeoTJAEditor_tools")


def _digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _good(path, info):
    try:
        return (os.path.getsize(path) == info["size"]
                and _digest(path) == info["sha256"])
    except OSError:
        return False


def _drop_old(folder, stem, keep):
    """同じ道具の古い版を消す。使っている最中のものは消せないので残る。"""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for n in names:
        if n != keep and n.startswith(stem + "-") and n.endswith(".exe"):
            try:
                os.remove(os.path.join(folder, n))
            except OSError:
                pass


def _put(name, info):
    stem = os.path.splitext(name)[0]
    fname = "%s-%s.exe" % (stem, info["sha256"][:12])
    for folder in _dirs():
        path = os.path.join(folder, fname)
        if _good(path, info):
            return path
    data = None
    for folder in _dirs():
        path = os.path.join(folder, fname)
        # 名前をプロセスごとに分ける。2つ同時に起動しても混ざらない。
        part = "%s.%d.part" % (path, os.getpid())
        try:
            if data is None:
                data = lzma.decompress(_read_resource(info["id"]) or b"")
                if hashlib.sha256(data).hexdigest() != info["sha256"]:
                    return None
            os.makedirs(folder, exist_ok=True)
            with open(part, "wb") as f:
                f.write(data)
            os.replace(part, path)
        except lzma.LZMAError:
            return None
        except OSError:
            try:
                os.remove(part)
            except OSError:
                pass
            # もう1つの窓が先に置いて、使い始めているのかもしれない。
            if _good(path, info):
                return path
            continue
        _drop_old(folder, stem, fname)
        return path
    return None


def find(name):
    """exe に畳んである道具を使える形にして、その道筋を返す。

    入っていない・書き出せないときは None。どのスレッドから呼んでもよい。"""
    path = _ready.get(name)
    if path and os.path.isfile(path):   # 裏で別の道具を出している間も待たない
        return path
    with _lock:
        path = _ready.get(name)
        if path and os.path.isfile(path):
            return path
        info = _tools().get(name)
        if not info:
            return None
        path = _put(name, info)
        if path:
            _ready[name] = path
        return path


def ffmpeg_exe():
    """ffmpeg の道筋。畳んだものが無ければ imageio-ffmpeg に聞く。"""
    path = find(FFMPEG)
    if path:
        return path
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def warm_up():
    """窓が出たあと、裏で全部そろえておく(初回だけ数秒。2回目からは確かめるだけ
    なので、よく使う ffmpeg 以外は無いときだけ出す)。"""
    if not _tools():
        return

    def run():
        try:
            find(FFMPEG)
            for name, info in _tools().items():
                fname = "%s-%s.exe" % (os.path.splitext(name)[0],
                                       info["sha256"][:12])
                if not any(os.path.exists(os.path.join(d, fname))
                           for d in _dirs()):
                    find(name)
        except Exception:  # noqa: BLE001
            pass                        # 要るときにもう一度試す
    threading.Thread(target=run, name="tool-store", daemon=True).start()
