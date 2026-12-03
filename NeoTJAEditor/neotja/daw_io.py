"""DAW の保存: 切り貼りした PCM を ogg(Vorbis)で書き出す。

書き出しはアプリに同梱している ffmpeg(imageio_ffmpeg)で行う。録画と同じもの。
上書きの前に元の音源をユーザーデータの「音源の控え」へ写しておく。
"""
import os
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

#: Vorbis の品質(-q:a)。6 でおよそ 190kbps。
OGG_QUALITY = 6


def encode_ogg(pcm, sr, dest):
    """pcm((frames, ch) float32)を dest へ ogg で書く。いったん隣の一時
    ファイルへ書いてから置き換えるので、途中で失敗しても元は残る。"""
    import imageio_ffmpeg
    pcm = np.ascontiguousarray(pcm, dtype=np.float32)
    if pcm.ndim == 1:
        pcm = pcm.reshape(-1, 1)
    ch = int(pcm.shape[1])
    dest = Path(dest)
    tmp = dest.with_name(dest.stem + ".daw-tmp.ogg")
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
           "-y", "-f", "f32le", "-ar", str(int(sr)), "-ac", str(ch), "-i", "pipe:0",
           "-c:a", "libvorbis", "-q:a", str(OGG_QUALITY), str(tmp)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(cmd, input=pcm.tobytes(), capture_output=True,
                          creationflags=flags)
    if proc.returncode != 0 or not tmp.exists():
        try:
            tmp.unlink()
        except OSError:
            pass
        raise RuntimeError((proc.stderr or b"").decode("utf-8", "replace").strip()
                           or "ffmpeg が失敗しました")
    os.replace(tmp, dest)
    return dest


def backup_original(path):
    """元の音源をユーザーデータの「音源の控え」へ写す。写した先を返す。"""
    from neotja.user_dirs import user_dir
    src = Path(path)
    folder = Path(user_dir("audio_backups"))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = folder / ("%s_%s" % (stamp, src.name))
    shutil.copy2(src, dest)
    return dest


def ogg_target(path):
    """上書き先。ogg ならそのまま、ほかの形式なら同じ名前の .ogg
    (その名前のファイルがもう別にあるときは 名前_daw.ogg)。"""
    p = Path(path)
    if p.suffix.lower() == ".ogg":
        return p
    cand = p.with_suffix(".ogg")
    if cand.exists():
        cand = p.with_name(p.stem + "_daw.ogg")
    return cand
