# -*- coding: utf-8 -*-
"""NeoTJAEditorSetup.exe(小さなインストーラー)を作る。

    .venv\\Scripts\\python.exe installer\\build_installer.py

本体の exe は入れない。実行中に最新リリースから落とす(NeoTJAEditor.iss)。
なので本体を新しくしても作り直さなくてよい。作り直すのは、この画面を
変えたときと、更新用の鍵を替えたとき。

鍵は build_version と同じ所(update_token.txt)から読み、build/installer/ に
一時的に書いて、組み立てたら消す。**表示しない。**
--test で、名前と登録先を分けた試験用を build/installer/test に作る
(鍵だけで落とせることも確かめるため、鍵なしのやり直しは切る)。
"""
import os
import secrets
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
from build_version import _read_token  # noqa: E402

ISCC = os.path.join(APP, "tools", "innosetup", "ISCC.exe")


def main():
    test = "--test" in sys.argv
    work = os.path.join(APP, "build", "installer")
    out = os.path.join(work, "test") if test else os.path.join(APP, "dist")
    os.makedirs(work, exist_ok=True)

    from PIL import Image
    small = os.path.join(work, "small.png")
    large = os.path.join(work, "large.png")
    with Image.open(os.path.join(APP, "app_icon.ico")) as im:
        icon = im.convert("RGBA")
    for path, size, side in ((small, (174, 174), 128), (large, (492, 942), 300)):
        canvas = Image.new("RGBA", size, (255, 255, 255, 0))
        canvas.paste(icon.resize((side, side), Image.LANCZOS),
                     ((size[0] - side) // 2, (size[1] - side) // 2))
        canvas.save(path)

    token = _read_token(APP)
    if not token:
        print("更新用の鍵が無いので、鍵なしで作ります")
    key = secrets.token_hex(16)
    data = "".join("%02x" % (b ^ ord(key[i % len(key)]))
                   for i, b in enumerate(token.encode("ascii")))
    inc = os.path.join(work, "token.inc")
    try:
        with open(inc, "w", encoding="utf-8") as f:
            f.write('#define TokenKey "%s"\n#define TokenData "%s"\n' % (key, data))
        args = [ISCC, "/Q", "/O" + out, "/DTokenInc=" + inc, "/DSmallImage=" + small,
                "/DLargeImage=" + large]
        if test:
            args += ["/DTESTMODE", "/DTOKENONLY"]
        rc = subprocess.run(args + [os.path.join(HERE, "NeoTJAEditor.iss")]).returncode
    finally:
        if os.path.exists(inc):
            os.remove(inc)
    if rc == 0:
        exe = os.path.join(out, "NeoTJAEditorSetup.exe")
        print("%s  %.1f MB" % (exe, os.path.getsize(exe) / 1e6))
    return rc


if __name__ == "__main__":
    sys.exit(main())
