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
SAMPLE = Path(__file__).resolve().parent.parent / "plugin_samples" / "detarame"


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

    def test_sample_loads_and_unloads(self):
        with tempfile.TemporaryDirectory() as d:
            import shutil
            shutil.copytree(SAMPLE, Path(d) / "detarame")
            win, _cfg, mgr, menu = _manager(d)
            _enable(mgr, "detarame")
            info = mgr.load_all()[0]
            self.assertTrue(info.loaded, info.error)
            self.assertEqual([a.text() for a in menu.actions()], ["でたらめ"])
            mgr.unload_all()
            self.assertEqual(menu.actions(), [])
            self.assertFalse(menu.menuAction().isVisible())

    def test_set_text_is_one_undo_step(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "t", pid="t", code=(
                "def setup(neo):\n"
                "    neo.add_command('x', lambda: neo.set_text(neo.get_text().upper()))\n"))
            win, _cfg, mgr, menu = _manager(d)
            _enable(mgr, "t")
            mgr.load_all()
            win.editor.setPlainText("abc\ndef")
            menu.actions()[0].trigger()
            self.assertEqual(win.editor.toPlainText(), "ABC\nDEF")
            win.editor.undo()
            self.assertEqual(win.editor.toPlainText(), "abc\ndef")

    def test_plugin_settings_are_per_plugin(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "s", pid="s",
                   code="def setup(neo):\n    neo.settings['n'] = neo.settings.get('n', 0) + 1\n")
            _win, cfg, mgr, _m = _manager(d)
            _enable(mgr, "s")
            mgr.load_all()
            mgr.load_all()
            self.assertEqual(cfg[P.CFG_KEY]["data"]["s"]["n"], 2)


class EventsPanelTest(unittest.TestCase):
    CODE = (
        "from PySide6.QtWidgets import QLabel\n"
        "seen = []\n"
        "def setup(neo):\n"
        "    neo.on('after_save', lambda path: seen.append(path))\n"
        "    neo.on('before_save', lambda path: not path.endswith('.lock'))\n"
        "    neo.add_panel('ぱねる', QLabel('x'))\n"
        "    neo.set_settings_page(lambda parent: QLabel('s', parent))\n")

    def test_events_reach_plugin_and_false_cancels(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "e", pid="e", code=self.CODE)
            _win, _cfg, mgr, menu = _manager(d)
            _enable(mgr, "e")
            info = mgr.load_all()[0]
            self.assertTrue(info.loaded, info.error)
            self.assertTrue(mgr.emit("after_save", path="a.tja"))
            self.assertEqual(info.module.seen, ["a.tja"])
            self.assertTrue(mgr.emit("before_save", path="a.tja"))
            self.assertFalse(mgr.emit("before_save", path="a.lock"))
            self.assertTrue(mgr.emit("file_opened", path="x"))      # 待っていない出来事

    def test_handler_error_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "e", pid="e",
                   code="def setup(neo):\n    neo.on('chart_updated', lambda data: 1/0)\n")
            _win, _cfg, mgr, _m = _manager(d)
            _enable(mgr, "e")
            info = mgr.load_all()[0]
            self.assertTrue(mgr.emit("chart_updated", data={}))
            self.assertIn("ZeroDivisionError", info.error)

    def test_unknown_event_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "e", pid="e", code="def setup(neo):\n    neo.on('nope', print)\n")
            _win, _cfg, mgr, _m = _manager(d)
            _enable(mgr, "e")
            self.assertIn("対応していないイベント", mgr.load_all()[0].error)

    def test_panel_toggles_and_goes_away_on_unload(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "e", pid="e", code=self.CODE)
            _win, _cfg, mgr, menu = _manager(d)
            _enable(mgr, "e")
            info = mgr.load_all()[0]
            act = menu.actions()[0]
            self.assertEqual(act.text(), "ぱねる")
            win, _a = info.api._panels[0]
            act.setChecked(True)
            self.assertTrue(win.isVisible())
            win.close()
            self.assertFalse(act.isChecked())                       # ×で閉じたら印も外れる
            self.assertIsNotNone(info.api._settings_factory)
            mgr.unload_all()
            self.assertEqual(menu.actions(), [])


class OverlayExportTest(unittest.TestCase):
    def test_overlay_registers_and_broken_one_is_removed(self):
        from neotja.game_screen import _GameScreenBase
        from PySide6.QtGui import QImage, QPainter
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "o", pid="o", code=(
                "calls = []\n"
                "def setup(neo):\n"
                "    neo.add_overlay(lambda p, t: calls.append(t))\n"
                "    neo.add_overlay(lambda p, t: 1/0)\n"))
            _win, _cfg, mgr, _m = _manager(d)
            _enable(mgr, "o")
            info = mgr.load_all()[0]
            self.assertEqual(len(_GameScreenBase.plugin_overlays), 2)

            class _Fake:
                class chart_preview:
                    @staticmethod
                    def game_state():
                        return (1.5, 0, None)
            img = QImage(10, 10, QImage.Format_ARGB32)
            p = QPainter(img)
            _GameScreenBase._draw_plugin_overlays(_Fake(), p)
            p.end()
            self.assertEqual(info.module.calls, [1.5])
            self.assertEqual(len(_GameScreenBase.plugin_overlays), 1)   # 壊れた方は外れた
            self.assertIn("ZeroDivisionError", info.error)
            mgr.unload_all()
            self.assertEqual(_GameScreenBase.plugin_overlays, [])

    def test_exporter_menu_appears_and_goes(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "x", pid="x", code=(
                "def setup(neo):\n"
                "    neo.add_exporter('メモ', 'txt', lambda text: text.upper())\n"))
            win, _cfg, mgr, _m = _manager(d)
            em = QMenu("書き出す", win)
            mgr.attach_export_menu(em)
            self.assertFalse(em.menuAction().isVisible())
            _enable(mgr, "x")
            mgr.load_all()
            self.assertEqual([a.text() for a in em.actions()], ["メモ (*.txt)"])
            self.assertTrue(em.menuAction().isVisible())
            mgr.unload_all()
            self.assertEqual(em.actions(), [])
            self.assertFalse(em.menuAction().isVisible())


def _sample_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("detarame_sample", str(SAMPLE / "main.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DetarameTest(unittest.TestCase):
    CHART = "\n".join([
        "TITLE:t", "COURSE:Oni", "#START",
        "1000100010001000,",                 # 1
        "2020202020202020, // こめ",          # 2
        "#MEASURE 3/4",
        "100100100100,",                     # 3 (3/4)
        "#MEASURE 4/4",
        "5000000000000008,",                 # 4 (連打)
        "#BRANCHSTART p,1,2",
        "#N", "1111,",                       # 5
        "#E", "2222,",                       # 5
        "#M", "3333,",                       # 5
        "#BRANCHEND",
        "1010,1010,",                        # 6, 7 (同じ行に2小節)
        "#END"])

    def test_numbers_match_neo_and_branch_counts_once(self):
        m = _sample_module()
        lines = self.CHART.split("\n")
        ms = m.parse_measures(lines, *m.find_course(lines, 0))
        self.assertEqual([x.number for x in ms], [1, 2, 3, 4, 5, 5, 5, 6, 7])

    def test_rewrites_only_safe_4_4_measures(self):
        import random
        m = _sample_module()
        new, done, skipped, _n = m.rewrite(self.CHART, 0, 1, 7, m.DEFAULT_WEIGHTS,
                                           random.Random(3))
        out = new.split("\n")
        self.assertEqual(done, 4)                       # 1, 2, 6, 7
        for ln in (3, 4):
            body = out[ln].split(",")[0]
            self.assertEqual(len(body), 16)
            self.assertTrue(set(body) <= set("120"))
        self.assertTrue(out[4].endswith(", // こめ"))  # コメントは残る
        six, seven = out[17].split(",")[:2]
        self.assertEqual((len(six), len(seven)), (16, 16))
        self.assertEqual(out[6], "100100100100,")      # 3/4 は残す
        self.assertEqual(out[8], "5000000000000008,")  # 連打は残す
        self.assertEqual(out[11], "1111,")             # 分岐の中は残す
        reasons = dict(skipped)
        self.assertIn("4/4", reasons[3])
        self.assertIn("連打", reasons[4])
        self.assertIn("分岐", reasons[5])


if __name__ == "__main__":
    unittest.main()
