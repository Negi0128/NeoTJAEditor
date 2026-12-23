"""exe に畳んだ道具の出し入れ(neotja/tool_store.py)。"""
import json
import os
import tempfile
import unittest
from unittest import mock

from neotja import tool_store as T


class ToolStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.local = os.path.join(self.tmp.name, "local")
        env = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.local})
        env.start()
        self.addCleanup(env.stop)

    def _use(self, body):
        """body を道具 demo.exe として畳み、exe に入っていることにする。"""
        src = os.path.join(self.tmp.name, "demo.exe")
        with open(src, "wb") as f:
            f.write(body)
        res = {}
        for spec in T.pack({"demo.exe": src}, os.path.join(self.tmp.name, "xz")):
            path, _t, name, _l = spec.rsplit(",", 3)
            with open(path, "rb") as f:
                res[name] = f.read()
        self.res = res
        for p in (mock.patch.object(T, "_read_resource", res.get),
                  mock.patch.object(T, "_manifest", None),
                  mock.patch.object(T, "_ready", {})):
            p.start()
            self.addCleanup(p.stop)

    def _read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_extracts_once_and_reuses(self):
        self._use(b"one" * 1000)
        p = T.find("demo.exe")
        self.assertTrue(p.startswith(self.local))
        self.assertEqual(self._read(p), b"one" * 1000)
        T._ready.clear()
        with mock.patch.object(T.lzma, "decompress", side_effect=AssertionError):
            self.assertEqual(T.find("demo.exe"), p)

    def test_broken_file_is_replaced(self):
        self._use(b"one" * 1000)
        p = T.find("demo.exe")
        with open(p, "wb") as f:
            f.write(b"two" * 1000)              # 大きさは同じで中身だけ違う
        T._ready.clear()
        self.assertEqual(self._read(T.find("demo.exe")), b"one" * 1000)

    def test_new_version_removes_the_old(self):
        self._use(b"old" * 1000)
        old = T.find("demo.exe")
        self._use(b"new" * 1000)
        new = T.find("demo.exe")
        self.assertNotEqual(old, new)
        self.assertEqual(os.listdir(os.path.dirname(new)),
                         [os.path.basename(new)])

    def test_falls_back_when_the_folder_is_not_writable(self):
        self._use(b"one" * 1000)
        with open(self.local, "wb"):            # フォルダを作れなくする
            pass
        other = os.path.join(self.tmp.name, "temp")
        with mock.patch.object(T.tempfile, "gettempdir", return_value=other):
            self.assertTrue(T.find("demo.exe").startswith(other))

    def test_damaged_resource_gives_none(self):
        self._use(b"one" * 1000)
        info = json.loads(self.res[T.MANIFEST])["demo.exe"]
        self.res[info["id"]] = b"broken"
        self.assertIsNone(T.find("demo.exe"))

    def test_nothing_packed(self):
        self.assertIsNone(T._read_resource(T.MANIFEST))
        self.assertTrue(os.path.basename(T.ffmpeg_exe()).startswith("ffmpeg"))


if __name__ == "__main__":
    unittest.main()
