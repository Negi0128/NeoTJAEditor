# -*- mode: python ; coding: utf-8 -*-

import os
import sys

sys.path.insert(0, os.path.abspath(SPECPATH))
from build_version import write_update_token, write_version_file  # noqa: E402
from neotja.constants import VERSION          # noqa: E402

import imageio_ffmpeg
from PyInstaller.utils.hooks import collect_submodules

# プラグイン(neotja/plugins.py)が使えるよう、アプリ本体が使っていなくても
# 入れておく標準の部品(利用者の指定 2026-12-22)。プラグインは exe の外の
# .py なので、PyInstaller はここに書かないと拾わない。
_plugin_stdlib = [
    'csv', 'random', 'statistics', 'fractions', 'decimal', 'math', 'cmath',
    'bisect', 'heapq', 'itertools', 'functools', 'operator', 'collections',
    'collections.abc', 'dataclasses', 'enum', 'typing', 'copy', 'string',
    'textwrap', 'difflib', 'unicodedata', 'datetime', 'calendar', 'time',
    'json', 'pathlib', 'glob', 'fnmatch', 'shutil', 'tempfile', 'zipfile',
    'io', 'struct', 'array', 'wave', 'base64', 'hashlib', 'uuid', 'pprint',
    'html', 'html.parser', 'xml.etree.ElementTree', 'configparser',
    'urllib.parse', 'webbrowser', 'colorsys', 'contextlib', 'traceback',
    'logging', 'gzip', 'bz2', 'lzma', 'sqlite3', 'secrets', 'locale',
]

# ---------------------------------------------------------------------------
# exe 縮小用の除外リスト。
#
# PyInstaller の PySide6 hook は「Qt 一式」を丸ごと持ってくるので、実際には
# import していない Qt モジュールと、その依存 DLL・プラグインが大量に入る。
# 実測(build/*/Analysis-00.toc)したところ 300MB 近い中身のうち 40MB 以上が
# 一度も触らないものだったので、名前で落とす。
#
# 「使っているものは絶対に外さない」ため、下の判断はソースの grep 結果に
# 基づく:
#   - PySide6 は QtCore / QtGui / QtWidgets / QtMultimedia のみ import
#   - QOpenGL* / QQuick / QtQml / QtPdf の使用箇所はゼロ
#   - QMediaPlayer / QSoundEffect は使うので Qt の av*.dll と
#     plugins/multimedia は残す(ここを外すと音が出なくなる)
#   - ffmpeg(imageio_ffmpeg)は録画に必須なので当然残す
# ---------------------------------------------------------------------------

# 丸ごと要らない Qt の DLL。QML/Quick 系は宣言的 UI 用で、この app は
# QtWidgets のみ。Pdf は PDF 表示、VirtualKeyboard はタッチ端末用ソフト
# キーボードで、どちらも呼び出していない。
_DROP_EXACT = {
    # Qt の Windows ICU は OS 標準を使う。PATH 上の Poppler/Conda の
    # 同名 DLL は ucnv_open 等の関数名が異なり、QtGui の起動を壊す。
    'icuuc.dll',
    'icuin.dll',
    # OpenGL のソフトウェア実装(約 20MB)。描画は QPainter のラスタ経路なので
    # 使われない。GPU ドライバが無い環境向けの保険だが、費用対効果が悪すぎる。
    'PySide6/opengl32sw.dll',
    'PySide6/Qt6Quick.dll',
    'PySide6/Qt6Qml.dll',
    'PySide6/Qt6QmlModels.dll',
    'PySide6/Qt6QmlMeta.dll',
    'PySide6/Qt6QmlWorkerScript.dll',
    'PySide6/Qt6Pdf.dll',
    'PySide6/Qt6VirtualKeyboard.dll',
    'PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll',
    'PySide6/plugins/generic/qtuiotouchplugin.dll',  # TUIO マルチタッチ卓用
    # 読み書きしない画像形式のプラグイン。素材は PNG、ユーザー動画/画像で
    # 想定されるのは JPEG/GIF/WebP/ICO なので、そちらは残してある。
    'PySide6/plugins/imageformats/qicns.dll',   # macOS アイコン
    'PySide6/plugins/imageformats/qtga.dll',
    'PySide6/plugins/imageformats/qwbmp.dll',
    'PySide6/plugins/imageformats/qtiff.dll',
    'PySide6/plugins/imageformats/qpdf.dll',
    # Qt の TLS は Windows 標準の schannel backend で足りる。openssl backend を
    # 残すと下の libcrypto-3 まで引きずられる。
    'PySide6/plugins/tls/qopensslbackend.dll',
    # PyInstaller が PATH 上の Git for Windows(mingw64/bin)から拾ってしまう
    # OpenSSL 3。Python の _ssl は libcrypto-1_1 の方を使うので、これは
    # ただの混入。updater の https は 1_1 側で動く。
    'libcrypto-3-x64.dll',
    'libssl-3-x64.dll',
    # Pillow の AVIF デコーダ(約 7.5MB)。AVIF を読む箇所は無い。
    'PIL/_avif.cp39-win_amd64.pyd',
}

# Qt の翻訳(約 6.7MB / 124 ファイル)。UI は自前の日本語文言で、Qt 標準
# ダイアログのボタン程度しか影響しない。
_DROP_PREFIX = ('PySide6/translations/', 'icudt')


def _slim(entries):
    """TOC から上の除外リストに載っているものを取り除く。"""
    kept = []
    for entry in entries:
        dest = entry[0].replace('\\', '/')
        if dest in _DROP_EXACT or dest.startswith(_DROP_PREFIX):
            continue
        kept.append(entry)
    return kept

# imageio-ffmpeg resolves its bundled binary via importlib.resources relative
# to the imageio_ffmpeg.binaries package at runtime, so the whole binaries/
# folder (containing the platform ffmpeg exe it already picked) needs to be
# copied into the frozen bundle at that same package-relative path.
_ffmpeg_bin_dir = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe())

# sounddevice loads the PortAudio DLL at import time via a path relative to the
# _sounddevice_data package. PyInstaller ships no hook for it, so the data dir
# has to be copied in explicitly or the mixer backend silently falls back to Qt.
import _sounddevice_data
_portaudio_dir = os.path.join(os.path.dirname(_sounddevice_data.__file__),
                              'portaudio-binaries')

# 合作モードで離れた相手と繋ぐための入口(cloudflared)。**あれば同梱する。**
# 無くても組み立ては通る — その exe では「同じ家の中だけの合作」になる
# (neotja/tunnel.py の find_cloudflared を参照)。
_tunnel_exe = os.path.join(SPECPATH, 'tools', 'cloudflared.exe')
_tunnel_datas = [(_tunnel_exe, 'tools')] if os.path.exists(_tunnel_exe) else []
if not _tunnel_datas:
    print('[spec] tools/cloudflared.exe が無いので、合作はLANのみになります')

# YouTube などから落とすための公式の yt-dlp.exe と、YouTube を読み解くのに
# 使う deno.exe。**あれば同梱する**(neotja/ytdlp_exe.py を参照)。無ければ
# 中の yt_dlp モジュール(Python 3.9 で入る古い版)で落とす。
for _name in ('yt-dlp.exe', 'deno.exe'):
    _p = os.path.join(SPECPATH, 'tools', _name)
    if os.path.exists(_p):
        _tunnel_datas.append((_p, 'tools'))
    else:
        print('[spec] tools/%s が無いので同梱しません' % _name)

# 非公開リポジトリから更新を取るための鍵。update_token.txt(または環境変数
# NEOTJA_UPDATE_TOKEN)があれば neotja/_update_token.py を作って積む。無くても
# 組み立ては通り、鍵なしの exe になる(build_version.py の説明を参照)。
_token_imports = ['neotja._update_token'] if write_update_token(SPECPATH) else []

a = Analysis(
    ['neotja/__main__.py'],
    pathex=[],
    binaries=[],
    datas=_tunnel_datas + [
        (_ffmpeg_bin_dir, 'imageio_ffmpeg/binaries'),
        (_portaudio_dir, '_sounddevice_data/portaudio-binaries'),
        # 素材は TNDE の System フォルダから読むので同梱しないが、この2つは
        # 作者の自作物(デモ用の譜面と無音WAV)なので入れる。skin_cache が
        # キャッシュへ展開するときの取り出し元になる。
        ('neotja/assets', 'neotja/assets'),
        # 窓のアイコン。exe に焼いたものは Windows のシェルが使うだけで、
        # Qt の setWindowIcon には別途ファイルが要る(settings.icon_path)。
        ('app_icon.ico', '.'),
        # ランチャーの Player 側のアイコン(start_screen)。
        ('app_icon_player.ico', '.'),
    ],
    hiddenimports=[
        'PySide6.QtCore',
        'PySide6.QtGui',
        'PySide6.QtWidgets',
        'PySide6.QtMultimedia',
        'imageio_ffmpeg',
    ] + _token_imports + collect_submodules('yt_dlp') + _plugin_stdlib,
    hookspath=[],
    hooksconfig={},
    # **PySide6 より先に**記録の仕掛けを掛ける。ここに書いたものは
    # PyInstaller 自身のフック(pyi_rth_pyside6 など)より前に走る。
    # shiboken の読み込みで落ちる件が crash.log に一行も残らなかったのは、
    # 仕掛けが掛かるのが本体の import 時=PySide6 のあとだったため。
    runtime_hooks=['rthook_crashlog.py'],
    # 純 Python 側の除外。QML/Quick/Pdf のバインディング(.pyd)と、
    # 対話 help 用の pydoc_data(約 0.7MB)は使わない。
    excludes=[
        'PySide6.QtQml',
        'PySide6.QtQuick',
        'PySide6.QtQuickWidgets',
        'PySide6.QtQuickControls2',
        'PySide6.QtPdf',
        'PySide6.QtPdfWidgets',
        'PySide6.Qt3DCore',
        'PySide6.QtCharts',
        'PySide6.QtDataVisualization',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtBluetooth',
        'PySide6.QtNfc',
        'PySide6.QtSerialPort',
        'PySide6.QtDesigner',
        'PySide6.QtHelp',
        'PySide6.QtTest',
        'PIL.AvifImagePlugin',
        'tkinter',
        'pydoc_data',
    ],
    noarchive=False,
    optimize=0,
)

# hook が集めた後の TOC から、上の名前リストぶんを落とす。
a.binaries = _slim(a.binaries)
a.datas = _slim(a.datas)

pyz = PYZ(a.pure)

# 起動の札。onefile は展開に数秒かかり、そのあいだ何も出なかった。
# 札はブートローダーが Python より先に出す(閉じるのは neotja/__main__ で窓を出したとき)。
# 絵は make_splash.py で作る。
splash = Splash(
    os.path.join(SPECPATH, 'splash.png'),
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
)

exe = EXE(
    pyz,
    a.scripts,
    splash,
    splash.binaries,
    a.binaries,
    a.datas,
    [],
    name='NeoTJAEditor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=write_version_file(
        'NeoTJAEditor', 'NeoTJAEditor - TJA譜面エディタ', VERSION, os.path.join(SPECPATH, 'build')),
    icon='app_icon.ico',
)
