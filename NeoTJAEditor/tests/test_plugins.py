"""プラグイン(neotja/plugins.py): 見つけ方・zip から入れる・確かめ・読み込み・API。"""
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QPlainTextEdit

from neotja import plugins as P

app = QApplication.instance() or QApplication([])
SAMPLE = Path(__file__).resolve().parent.parent / "plugin_samples" / "don_ka_swap"


def _write(folder, pid="demo", code="def setup(neo):\n    pass\n", **extra):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"id": pid, "name": pid, "version": "1", "author": "t", "api": 1}
    manifest.update(extra)
    (folder / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "main.py").write_text(code, encoding="utf-8")
    return folder


class _Editor(QPlainTextEdit):
    def mark_edited(self, start, end=None):
        self.edited = (start, end)


class _Win(QMainWindow):
    def __init__(self):
        super().__init__()
        self.editor = _Editor()
        self.updated = 0

    def _force_update(self):
        self.updated += 1


def _manager(base):
    win = _Win()
    cfg = {}
    mgr = P.PluginManager(win, cfg, base=base)
    menu = QMenu("プラグイン", win)
    mgr.attach_menu(menu)
    return win, cfg, mgr, menu


def _enable(mgr, pid):
    info = next(p for p in P.scan(mgr.base()) if p.id == pid)
    mgr.set_enabled(info, True, P.fingerprint(info.path))


class ManifestTest(unittest.TestCase):
    def test_bad_manifests_are_reported(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(P.read_manifest(d)[0])
            _write(Path(d) / "a", pid="bad id!")
            self.assertIn("id", P.read_manifest(Path(d) / "a")[1])
            _write(Path(d) / "b", pid="b", api=P.API_VERSION + 1)
            self.assertIn("新しい", P.read_manifest(Path(d) / "b")[1])
            _write(Path(d) / "c", pid="c")
            self.assertIsNone(P.read_manifest(Path(d) / "c")[1])

    def test_fingerprint_changes_with_content(self):
        with tempfile.TemporaryDirectory() as d:
            f = _write(Path(d) / "x", pid="x")
            a = P.fingerprint(f)
            (f / "main.py").write_text("def setup(neo):\n    1\n", encoding="utf-8")
            self.assertNotEqual(a, P.fingerprint(f))


class InstallTest(unittest.TestCase):
    def _zip(self, d, entries):
        z = Path(d) / "p.zip"
        with zipfile.ZipFile(z, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        return z

    def test_install_from_nested_folder_and_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "plugins"
            base.mkdir()
            man = json.dumps({"id": "nest", "name": "n", "api": 1})
            z = self._zip(d, {"nest-1.0/plugin.json": man,
                              "nest-1.0/main.py": "def setup(neo): pass\n"})
            dest = P.install_zip(z, base)
            self.assertEqual(dest, base / "nest")
            self.assertTrue((dest / "main.py").is_file())
            P.install_zip(z, base)                      # 2回目は上書き
            self.assertEqual([p.name for p in base.iterdir()], ["nest"])

    def test_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "plugins"
            base.mkdir()
            man = json.dumps({"id": "evil", "api": 1})
            z = self._zip(d, {"plugin.json": man, "main.py": "",
                              "../outside.txt": "x"})
            with self.assertRaises(ValueError):
                P.install_zip(z, base)
            self.assertFalse((Path(d) / "outside.txt").exists())


class ManagerTest(unittest.TestCase):
    def test_disabled_or_untrusted_plugins_do_not_run(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "p", pid="p",
                   code="import os\nos.environ['NEO_PLUGIN_RAN'] = '1'\ndef setup(neo): pass\n")
            os.environ.pop("NEO_PLUGIN_RAN", None)
            _win, cfg, mgr, _m = _manager(d)
            mgr.load_all()
            self.assertNotIn("NEO_PLUGIN_RAN", os.environ)   # 無効のまま
            cfg[P.CFG_KEY] = {"enabled": {"p": True}, "trusted": {"p": "old"}}
            infos = mgr.load_all()
            self.assertNotIn("NEO_PLUGIN_RAN", os.environ)   # 中身が確かめた時と違う
            self.assertIn("中身が変わった", infos[0].error)

    def test_error_in_setup_is_kept_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "boom", pid="boom", code="def setup(neo):\n    1/0\n")
            _win, _cfg, mgr, menu = _manager(d)
            _enable(mgr, "boom")
            info = mgr.load_all()[0]
            self.assertFalse(info.loaded)
            self.assertIn("ZeroDivisionError", info.error)
            self.assertFalse(menu.menuAction().isVisible())

    def test_sample_swaps_selection_and_unloads(self):
        with tempfile.TemporaryDirectory() as d:
            import shutil
            shutil.copytree(SAMPLE, Path(d) / "don_ka_swap")
            win, _cfg, mgr, menu = _manager(d)
            _enable(mgr, "don_ka_swap")
            info = mgr.load_all()[0]
            self.assertTrue(info.loaded, info.error)
            self.assertTrue(menu.menuAction().isVisible())
            ed = win.editor
            ed.setPlainText("#START\n1234,\nBPM:120\n#END")
            cur = ed.textCursor()
            cur.movePosition(QTextCursor.Start)
            cur.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
            ed.setTextCursor(cur)
            menu.actions()[0].trigger()
            self.assertEqual(ed.toPlainText(), "#START\n2143,\nBPM:120\n#END")
            ed.undo()                                   # 1回で戻る
            self.assertEqual(ed.toPlainText(), "#START\n1234,\nBPM:120\n#END")
            mgr.unload_all()
            self.assertEqual(menu.actions(), [])
            self.assertFalse(menu.menuAction().isVisible())

    def test_plugin_settings_are_per_plugin(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "s", pid="s",
                   code="def setup(neo):\n    neo.settings['n'] = neo.settings.get('n', 0) + 1\n")
            _win, cfg, mgr, _m = _manager(d)
            _enable(mgr, "s")
            mgr.load_all()
            mgr.load_all()
            self.assertEqual(cfg[P.CFG_KEY]["data"]["s"]["n"], 2)


if __name__ == "__main__":
    unittest.main()
