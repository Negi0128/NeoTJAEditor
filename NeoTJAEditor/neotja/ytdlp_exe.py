"""公式の yt-dlp.exe(と Deno)を別プロセスで動かす(2026-12-12)。

**なぜ別プロセスか**

アプリは Python 3.9 で動いているが、yt-dlp は 2025.10.14 を最後に 3.9 を
切った(今の版は 3.11 以上)。YouTube は 2025 年末から仕組みを変えていて、
古い yt-dlp では形式の一覧が取れず「Requested format is not available」に
なる(利用者の報告 2026-12-12。ogg も mp4 も)。新しい yt-dlp は YouTube を
読み解くのに JavaScript を動かす部品(Deno)も使う。

そこで公式の yt-dlp.exe(自前の Python を抱えた1本の exe)と deno.exe を
tools/ に置き、exe へ同梱して呼ぶ(cloudflared と同じ置き方。tools/ は
リポジトリに入れない)。YouTube がまた変わっても、yt-dlp.exe を差し替える
だけで直る。exe が見つからないときは、呼ぶ側が今までどおり中の yt_dlp
モジュールで落とす。
"""
import json
import os
import shutil
import subprocess
import sys
import threading

TOOLS_DIR = "tools"
YTDLP_EXE = "yt-dlp.exe"
DENO_EXE = "deno.exe"

#: 進み具合の行の頭(yt-dlp の --progress-template で付ける)。
PROGRESS_TAG = "NTJ_PROGRESS"
#: 後処理(OGG への変換・mp4 へのまとめ)の行の頭。
POSTPROC_TAG = "NTJ_PP"
#: 落とし終えたときの情報(JSON)の行の頭。
DONE_TAG = "NTJ_DONE"


def _candidates(name):
    out = []
    mei = getattr(sys, "_MEIPASS", None)
    if mei:                                   # 凍結した exe の中(同梱)
        out.append(os.path.join(mei, TOOLS_DIR, name))
    here = os.path.dirname(os.path.abspath(__file__))
    out.append(os.path.join(os.path.dirname(here), TOOLS_DIR, name))
    out.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                            TOOLS_DIR, name))
    return out


def find_tool(name):
    """exe に畳んだもの → アプリの隣 → PATH の順に探す。無ければ None。"""
    from neotja import tool_store
    p = tool_store.find(name)
    if p:
        return p
    for p in _candidates(name):
        if os.path.isfile(p):
            return p
    return shutil.which(name)


def find_ytdlp():
    return find_tool(YTDLP_EXE)


def find_deno():
    return find_tool(DENO_EXE)


def build_args(ytdlp, url, out_dir, ffmpeg_path, want="audio",
               player_client=None, deno=None, max_height=1080):
    """yt-dlp.exe に渡す引数の並び。"""
    from neotja.ytdlp_worker import video_file_name, video_format_options
    args = [
        ytdlp, "--ignore-config", "--no-update", "--no-playlist",
        "--newline", "--windows-filenames", "--socket-timeout", "30",
        "--encoding", "utf-8",
        "-o", os.path.join(out_dir, video_file_name(max_height)
                           if want == "video" else "%(title)s.%(ext)s"),
        # --print は静かに(-q)なるので、進み具合だけは出させる。
        "--progress", "--no-simulate",
        "--progress-template",
        "download:%s %%(progress.downloaded_bytes)s %%(progress.total_bytes)s "
        "%%(progress.total_bytes_estimate)s" % PROGRESS_TAG,
        "--progress-template",
        "postprocess:%s %%(progress.status)s" % POSTPROC_TAG,
        "--print",
        "after_move:%s %%(.{filepath,title,uploader,channel,thumbnail,height})j" % DONE_TAG,
    ]
    if ffmpeg_path:
        args += ["--ffmpeg-location", ffmpeg_path]
    if deno:
        args += ["--js-runtimes", "deno:%s" % deno]
    if player_client:
        args += ["--extractor-args", "youtube:player_client=%s" % player_client]
    if want == "video":
        # 中の yt_dlp で落としていたときと同じ選び方(video_format_options)。
        o = video_format_options(max_height)
        args += ["-f", o["format"], "-S", ",".join(o["format_sort"]),
                 "--merge-output-format", o["merge_output_format"]]
    else:
        args += ["-f", "bestaudio/best", "-x", "--audio-format", "vorbis",
                 "--audio-quality", "5"]
    args += ["--", url]
    return args


def parse_progress(line):
    """進み具合の行 → 0-100 の数、または分からなければ -1.0。
    進み具合の行でなければ None。"""
    if not line.startswith(PROGRESS_TAG + " "):
        return None
    parts = line.split()[1:]

    def num(s):
        try:
            return float(s)
        except (TypeError, ValueError):
            return 0.0
    done = num(parts[0]) if parts else 0.0
    total = num(parts[1]) if len(parts) > 1 else 0.0
    if total <= 0 and len(parts) > 2:
        total = num(parts[2])
    if total <= 0:
        return -1.0
    return max(0.0, min(100.0, done * 100.0 / total))


def parse_done(line):
    """落とし終えた行 → 情報の dict。その行でなければ None。"""
    if not line.startswith(DONE_TAG + " "):
        return None
    try:
        d = json.loads(line[len(DONE_TAG) + 1:])
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def run(args, on_progress=None, on_postprocess=None, cancelled=None, env=None):
    """yt-dlp.exe を動かして、落とし終えた情報(dict)を返す。

    失敗したら yt-dlp の ERROR 行を RuntimeError で投げる。cancelled() が
    True を返したら止めて DownloadCancelled 相当(呼ぶ側が渡す)を待たずに
    InterruptedError を投げる。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, creationflags=flags, env=env)
    done = None
    errors = []
    stop = threading.Event()
    killed = []

    def watch():
        # 変換中など、何も出力しない間も取り消しがすぐ効くように。
        while not stop.wait(0.2):
            if cancelled is not None and cancelled():
                killed.append(True)
                try:
                    proc.kill()
                except OSError:
                    pass
                return
    threading.Thread(target=watch, daemon=True).start()
    try:
        for raw in iter(proc.stdout.readline, b""):
            if killed or (cancelled is not None and cancelled()):
                raise InterruptedError("cancelled")
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            pct = parse_progress(line)
            if pct is not None:
                if on_progress is not None:
                    on_progress(pct)
                continue
            if line.startswith(POSTPROC_TAG + " "):
                if on_postprocess is not None:
                    on_postprocess()
                continue
            got = parse_done(line)
            if got is not None:
                done = got
                continue
            if line.startswith("ERROR:"):
                errors.append(line)
        proc.wait()
        if killed:
            raise InterruptedError("cancelled")
    finally:
        stop.set()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if done is None:
        raise RuntimeError("\n".join(errors) or
                           "yt-dlp が終了しました (コード %s)" % proc.returncode)
    return done
