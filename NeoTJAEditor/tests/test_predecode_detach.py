# 先読みの結果を使うとき、まだ走っている先読みスレッドの参照を落とさない
# (落とすと "QThread: Destroyed while thread is still running" でプロセスが
# 落ちる。Player の曲名表示→演奏で 2026-12-03 に再現)。
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from neotja import worker_util
from neotja.preview_dock import PreviewDock


class _Running:
    def __init__(self):
        self.cancelled = False
        class _Sig:
            def connect(self, fn): pass
        self.finished = _Sig()
    def isRunning(self): return True
    def cancel(self): self.cancelled = True
    def setParent(self, p): pass


class PredecodeDetachTests(unittest.TestCase):
    def test_running_predecode_worker_is_kept_alive(self):
        w = _Running()
        fake = type("D", (), {})()
        fake._pre = None
        fake._pre_worker = w
        PreviewDock._use_predecoded(fake)
        self.assertIsNone(fake._pre_worker)
        self.assertIn(w, worker_util.LINGERING_WORKERS)
        worker_util.LINGERING_WORKERS.remove(w)


if __name__ == "__main__":
    unittest.main()
