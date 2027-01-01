"""裏の処理(QThread)が走ったまま閉じても、異常終了しない。"""
import os
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(sec, leave):
    """sec 秒かかるワーカーを残して終わる。(終了コード, かかった秒)。"""
    code = textwrap.dedent('''
        import sys, time
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication, QWidget
        app = QApplication([])
        from neotja import worker_util
        class W(QThread):
            def run(self):
                time.sleep(%r)
        worker_util.FINISH_SEC = 1.5
        def main():
            win = QWidget()
            win.w = W(win)
            win.w.start()
            time.sleep(.05)
            %s
        main()
    ''') % (sec, leave)
    env = dict(os.environ, PYTHONPATH=str(ROOT), QT_QPA_PLATFORM='offscreen')
    t = time.monotonic()
    r = subprocess.run([sys.executable, '-c', code], env=env, timeout=30,
                       stdin=subprocess.DEVNULL, capture_output=True)
    return r.returncode, time.monotonic() - t


class ExitTest(unittest.TestCase):
    def test_waits_for_running_worker(self):
        self.assertEqual(_run(0.6, 'worker_util.exit_app(3)')[0], 3)

    def test_gives_up_on_endless_worker(self):
        code, sec = _run(20, 'worker_util.exit_app(3)')
        self.assertEqual(code, 3)
        self.assertLess(sec, 12)

    def test_detached_worker_is_joined_at_exit(self):
        self.assertEqual(_run(0.6, 'w = win.w; win.w = None; worker_util.detach_worker(w)')[0], 0)


if __name__ == '__main__':
    unittest.main()
