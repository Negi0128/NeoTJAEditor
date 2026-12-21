"""プラグイン(AviUtl のように、利用者が作って配る追加機能)。

1つのプラグインは「ユーザーデータ/プラグイン/<フォルダ>」1つ。中身は

    plugin.json   名前・作者・版などの説明(下の MANIFEST_KEYS)
    main.py       入口。setup(neo) を書く。teardown(neo) は任意。
    (ほかのファイルは自由。main.py と同じフォルダから相対 import できる)

**プラグインはアプリと同じ権限で動く普通の Python。** 中身を縛る仕組みは
無いので、初めて有効にするとき(と、中身が変わったあと)に必ず利用者へ
確かめる。確かめた中身の指紋(SHA-256)を設定に覚え、指紋が変わったら
もう一度聞く。

プラグインが例外を出してもアプリは落とさない。読み込みで失敗したものは
そのプラグインだけ止めて、プラグイン設定の画面に理由を出す。

API の形(neo)は PluginAPI を参照。API_VERSION は互換が崩れる変更をした
ときだけ上げる。
"""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import traceback
import zipfile
from pathlib import Path

from neotja import user_dirs
from neotja.constants import VERSION

#: プラグインに見せる API の版。plugin.json の "api" がこれより大きいものは読まない。
API_VERSION = 1
MANIFEST = "plugin.json"
ENTRY = "main.py"
MANIFEST_KEYS = ("id", "name", "version", "author", "description", "api")
#: id に使える文字(フォルダ名・設定のキー・モジュール名にそのまま使う)。
_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
#: 設定(config_data)の置き場所。
CFG_KEY = "plugins"


def plugins_dir(create=True):
    return user_dirs.user_dir("plugins", create=create)


class PluginInfo:
    """1つのプラグインの説明と状態。"""

    def __init__(self, path, manifest=None, error=None):
        self.path = Path(path)
        self.manifest = manifest or {}
        self.error = error            # 読み込み・実行で起きたこと(文字)
        self.module = None
        self.api = None

    @property
    def id(self):
        return self.manifest.get("id") or self.path.name

    @property
    def name(self):
        return self.manifest.get("name") or self.id

    @property
    def version(self):
        return str(self.manifest.get("version") or "")

    @property
    def author(self):
        return str(self.manifest.get("author") or "")

    @property
    def description(self):
        return str(self.manifest.get("description") or "")

    @property
    def loaded(self):
        return self.module is not None


def read_manifest(folder):
    """plugin.json を読む。(manifest, エラー文字 or None)。"""
    folder = Path(folder)
    mf = folder / MANIFEST
    if not mf.is_file():
        return None, f"{MANIFEST} がありません"
    try:
        data = json.loads(mf.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        return None, f"{MANIFEST} が読めません: {e}"
    if not isinstance(data, dict):
        return None, f"{MANIFEST} の中身が正しくありません"
    pid = str(data.get("id") or "")
    if not _ID_RE.match(pid):
        return data, "id が正しくありません(英数字と _ - だけ、64文字まで)"
    try:
        api = int(data.get("api", 1))
    except (TypeError, ValueError):
        return data, "api が数字ではありません"
    if api > API_VERSION:
        return data, f"このプラグインは新しい Neo 向けです(api {api} / この Neo は {API_VERSION})"
    if not (folder / ENTRY).is_file():
        return data, f"{ENTRY} がありません"
    return data, None


def fingerprint(folder):
    """フォルダの中身の指紋。ファイル名と中身を全部まとめた SHA-256。"""
    h = hashlib.sha256()
    folder = Path(folder)
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        h.update(p.relative_to(folder).as_posix().encode("utf-8"))
        h.update(b"\0")
        try:
            h.update(p.read_bytes())
        except OSError:
            pass
        h.update(b"\0")
    return h.hexdigest()


def scan(base=None):
    """置き場の中のプラグインを全部見つける(読み込みはしない)。"""
    base = Path(base) if base is not None else plugins_dir()
    out = []
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if not d.is_dir() or d.name.startswith((".", "_")):
            continue
        manifest, err = read_manifest(d)
        out.append(PluginInfo(d, manifest, err))
    return out


def install_zip(zip_path, base=None):
    """zip から入れる。入れたフォルダの Path を返す。失敗は ValueError。

    zip の中は「plugin.json が一番上にある」か「1つのフォルダの中にある」の
    どちらでもよい。外へ書き出すような名前(../ や絶対パス)は拒む。同じ id が
    もう入っていれば置き換える(上書き更新)。"""
    base = Path(base) if base is not None else plugins_dir()
    try:
        zf = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError(f"zip が開けません: {e}")
    with zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        for n in names:
            parts = n.replace("\\", "/").split("/")
            if n.startswith(("/", "\\")) or ".." in parts or ":" in parts[0]:
                raise ValueError(f"zip に危ない名前があります: {n}")
        tops = {n.replace("\\", "/").split("/")[0] for n in names}
        prefix = ""
        if MANIFEST not in names:
            if len(tops) == 1 and f"{next(iter(tops))}/{MANIFEST}" in {
                    n.replace("\\", "/") for n in names}:
                prefix = next(iter(tops)) + "/"
            else:
                raise ValueError(f"zip の中に {MANIFEST} がありません")
        try:
            manifest = json.loads(zf.read(prefix + MANIFEST).decode("utf-8-sig"))
        except (KeyError, ValueError) as e:
            raise ValueError(f"{MANIFEST} が読めません: {e}")
        pid = str((manifest or {}).get("id") or "")
        if not _ID_RE.match(pid):
            raise ValueError("id が正しくありません(英数字と _ - だけ、64文字まで)")
        dest = base / pid
        tmp = base / f".{pid}.installing"
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            for n in names:
                rel = n.replace("\\", "/")
                if not rel.startswith(prefix):
                    continue
                rel = rel[len(prefix):]
                if not rel:
                    continue
                out = tmp / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(n) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            _m, err = read_manifest(tmp)
            if err:
                raise ValueError(err)
            if dest.exists():
                shutil.rmtree(dest)
            tmp.rename(dest)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
    return dest


class PluginAPI:
    """プラグインが受け取る neo。1つのプラグインにつき1つ。

    ここに無いことをしたいとき(大きな改造)は neo.main_window から
    アプリの中身へ直接触ってよい。ただしそちらは版が変わると壊れうる。"""

    def __init__(self, manager, info):
        self._manager = manager
        self._info = info
        self._commands = []          # (QAction)
        self.app_version = VERSION
        self.api_version = API_VERSION
        self.plugin_dir = str(info.path)

    # --- 窓 -------------------------------------------------------------
    @property
    def main_window(self):
        """アプリのメイン窓(大きな改造用。版が変わると中身は変わりうる)。"""
        return self._manager.main_window

    def add_command(self, label, func, shortcut=None):
        """メニュー「プラグイン」に項目を足す。func() は引数なし。"""
        return self._manager._add_command(self, label, func, shortcut)

    def message(self, text, title=None):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(self.main_window, title or self._info.name, str(text))

    def ask(self, text, title=None):
        """はい/いいえ を聞く。はいなら True。"""
        from PySide6.QtWidgets import QMessageBox
        r = QMessageBox.question(self.main_window, title or self._info.name, str(text))
        return r == QMessageBox.Yes

    # --- 譜面の文字 -------------------------------------------------------
    def _editor(self):
        return self.main_window.editor

    def get_text(self):
        """開いている譜面の文字全部。"""
        return self._editor().toPlainText()

    def set_text(self, text):
        """譜面の文字を全部置き換える(「元に戻す」1回で戻る)。"""
        from PySide6.QtGui import QTextCursor
        ed = self._editor()
        cur = ed.textCursor()
        cur.beginEditBlock()
        cur.select(QTextCursor.Document)
        cur.insertText(str(text))
        cur.endEditBlock()
        self._edited(0, len(str(text)))

    def get_selection(self):
        """選んでいる文字。選んでいなければ None。改行は \\n。"""
        cur = self._editor().textCursor()
        if not cur.hasSelection():
            return None
        return cur.selectedText().replace("\u2029", "\n")

    def cursor_line(self):
        """カーソルのある行(0 始まり)。"""
        return self._editor().textCursor().blockNumber()

    def selection_lines(self):
        """選んでいる範囲の (最初の行, 最後の行)(0 始まり)。選んでいなければ None。"""
        cur = self._editor().textCursor()
        if not cur.hasSelection():
            return None
        doc = self._editor().document()
        a = doc.findBlock(cur.selectionStart()).blockNumber()
        b = doc.findBlock(cur.selectionEnd()).blockNumber()
        return min(a, b), max(a, b)

    def replace_selection(self, text):
        """選んでいる所を置き換える(「元に戻す」1回で戻る)。選んでいなければ
        カーソルの位置へ入れる。"""
        ed = self._editor()
        cur = ed.textCursor()
        start = cur.selectionStart()
        cur.beginEditBlock()
        cur.insertText(str(text))
        cur.endEditBlock()
        ed.setTextCursor(cur)
        self._edited(start, cur.position())

    def _edited(self, start, end):
        mw = self.main_window
        try:
            mw.editor.mark_edited(start, end)
        except Exception:  # noqa: BLE001
            pass
        mw.setWindowModified(True)
        force = getattr(mw, "_force_update", None)
        if force is not None:
            force()

    # --- プラグインごとの設定 ----------------------------------------------
    @property
    def settings(self):
        """このプラグイン専用の dict。neo.save_settings() で保存される。"""
        cfg = self._manager.config_data.setdefault(CFG_KEY, {})
        return cfg.setdefault("data", {}).setdefault(self._info.id, {})

    def save_settings(self):
        self._manager.save()


class PluginManager:
    """プラグインを見つけて、確かめて、読み込む。メイン窓が1つ持つ。"""

    def __init__(self, main_window, config_data, save_cb=None, base=None):
        self.main_window = main_window
        self.config_data = config_data
        self._save_cb = save_cb
        self._base = base
        self.plugins = []
        self._menu = None

    # --- 設定 -----------------------------------------------------------
    def _cfg(self):
        return self.config_data.setdefault(CFG_KEY, {})

    def save(self):
        if self._save_cb is not None:
            try:
                self._save_cb()
            except Exception:  # noqa: BLE001
                pass

    def is_enabled(self, info):
        return bool(self._cfg().get("enabled", {}).get(info.id))

    def trusted_hash(self, info):
        return self._cfg().get("trusted", {}).get(info.id)

    def set_enabled(self, info, on, trust_hash=None):
        cfg = self._cfg()
        cfg.setdefault("enabled", {})[info.id] = bool(on)
        if trust_hash:
            cfg.setdefault("trusted", {})[info.id] = trust_hash
        self.save()

    def needs_consent(self, info):
        """有効にする前に利用者へ確かめる必要があるか(初めて、または中身が変わった)。"""
        return self.trusted_hash(info) != fingerprint(info.path)

    # --- 読み込み -------------------------------------------------------
    def base(self):
        return Path(self._base) if self._base is not None else plugins_dir()

    def load_all(self):
        """全部を読み直す。有効で、確かめ済みの中身と同じものだけ動かす。"""
        self.unload_all()
        self.plugins = scan(self.base())
        for info in self.plugins:
            if info.error or not self.is_enabled(info):
                continue
            if self.needs_consent(info):
                info.error = "中身が変わったので止めています。プラグイン設定で有効にし直してください"
                continue
            self._load(info)
        self._sync_menu()
        return self.plugins

    def _load(self, info):
        name = f"neotja_plugin_{info.id.replace('-', '_')}"
        try:
            spec = importlib.util.spec_from_file_location(
                name, str(info.path / ENTRY),
                submodule_search_locations=[str(info.path)])
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
            info.api = PluginAPI(self, info)
            setup = getattr(mod, "setup", None)
            if setup is None:
                raise RuntimeError(f"{ENTRY} に setup(neo) がありません")
            info.module = mod
            setup(info.api)
            info.error = None
        except Exception:  # noqa: BLE001
            info.error = _short_tb()
            self._unload(info)
            sys.modules.pop(name, None)

    def _unload(self, info):
        mod, api = info.module, info.api
        if mod is not None and api is not None:
            td = getattr(mod, "teardown", None)
            if td is not None:
                try:
                    td(api)
                except Exception:  # noqa: BLE001
                    info.error = _short_tb()
        if api is not None:
            for act in api._commands:
                try:
                    if self._menu is not None:
                        self._menu.removeAction(act)
                    act.deleteLater()
                except Exception:  # noqa: BLE001
                    pass
            api._commands = []
        if mod is not None:
            for key in [k for k in sys.modules
                        if k == mod.__name__ or k.startswith(mod.__name__ + ".")]:
                sys.modules.pop(key, None)
        info.module = None
        info.api = None

    def unload_all(self):
        for info in self.plugins:
            self._unload(info)
        self._sync_menu()

    # --- メニュー -------------------------------------------------------
    def attach_menu(self, menu):
        """プラグインのコマンドを並べるメニュー(メニューバーの「プラグイン」)。"""
        self._menu = menu
        self._sync_menu()

    def _sync_menu(self):
        if self._menu is not None:
            has = any(info.api is not None and info.api._commands for info in self.plugins)
            self._menu.menuAction().setVisible(has)

    def _add_command(self, api, label, func, shortcut=None):
        from PySide6.QtGui import QAction, QKeySequence
        info = api._info
        act = QAction(str(label), self.main_window)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
            self.main_window.addAction(act)

        def run():
            try:
                func()
            except Exception:  # noqa: BLE001
                from PySide6.QtWidgets import QMessageBox
                msg = _short_tb()
                info.error = msg
                QMessageBox.warning(self.main_window, f"プラグイン: {info.name}",
                                    f"「{label}」でエラーが起きました。\n\n{msg}")

        act.triggered.connect(run)
        api._commands.append(act)
        if self._menu is not None:
            self._menu.addAction(act)
        self._sync_menu()
        return act


def _short_tb(limit=6):
    """例外の最後の数行(利用者に見せる・作者に送ってもらう用)。"""
    lines = traceback.format_exc().strip().splitlines()
    return "\n".join(lines[-limit:])


def open_folder(path):
    """フォルダをエクスプローラーで開く。"""
    try:
        os.startfile(str(path))  # noqa: S606 (Windows)
    except (AttributeError, OSError):
        pass
