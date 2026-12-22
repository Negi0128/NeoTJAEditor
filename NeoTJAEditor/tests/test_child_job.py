"""アプリが異常終了したら、起こした入口のプログラムも消える(2026-12-23)。"""
import os
import subprocess
import sys
import unittest

APP = r"""
import os, sys, time
from unittest import mock
from PySide6.QtCore import QCoreApplication, QTimer
from neotja import tunnel
app = QCoreApplication([])
tunnel.NameWatch._ask = lambda s: None
t = tunnel.Tunnel(cmd=[sys.executable, "-c",
    "import os,time;print('https://a-b.trycloudflare.com',flush=True);time.sleep(60)"])
def up(*_):
    print(int(t._proc.processId()), flush=True)
    os.abort() if sys.argv[1] == "crash" else os._exit(0)
t.waiting.connect(up)
t.start(1)
QTimer.singleShot(15000, app.quit)
app.exec()
"""


def _alive(pid):
    out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                         capture_output=True, text=True, errors="replace").stdout
    return str(pid) in out


@unittest.skipUnless(sys.platform == "win32", "Windows だけ")
class ChildJobTest(unittest.TestCase):
    def test_child_dies_with_the_app(self):
        import time
        for how in ("crash", "exit"):
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", APP, how],
                               capture_output=True, text=True, timeout=40,
                               cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            pid = int(r.stdout.split()[0])
            end = time.monotonic() + 5
            while _alive(pid) and time.monotonic() < end:
                time.sleep(0.1)
            self.assertFalse(_alive(pid), how)


if __name__ == "__main__":
    unittest.main()
