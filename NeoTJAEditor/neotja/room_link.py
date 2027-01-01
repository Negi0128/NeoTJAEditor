"""合作の招待リンクを開くと、このアプリの入室画面が出るようにする。

リンクは公開ページ(リポジトリ直下の room/index.html)へ行き、そこが
neotja-room://join/部屋の名前/鍵 を開く。Windows がこの exe を起こすので、
もう動いていればそちらへ渡して自分は終わる。動いていなければそのまま
起動して、窓が出たあとに入室画面を開く。

**リンクだけでは入室しない。** どこのページからでも開けるので、必ず
入室画面で本人に「入室する」を押してもらう。"""

import hashlib
import os
import re
import sys

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from neotja.collab import web_code

SCHEME = "neotja-room"
_LINK_RE = re.compile(
    SCHEME + r"://join/([a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?(?:/[0-9a-f]{12})?)/?",
    re.I | re.ASCII)
_KEY = r"Software\Classes" + "\\" + SCHEME
#: 受け取る1通の長さの上限(バイト)。
MAX_BYTES = 256
#: ほかの窓を開いている間、招待を取っておく長さ(ミリ秒)。
KEEP_MS = 60000


def code_of(link):
    """neotja-room:// のリンクを招待コードにする。違うものは空。"""
    m = _LINK_RE.fullmatch(str(link or ""))
    return web_code(m[1].lower()) if m else ""


def link_in(argv):
    """起動の引数にある招待のリンク。無ければ空。"""
    return next((a for a in argv[1:] if code_of(a)), "")


def pipe_name():
    who = "%s|%s" % (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", ""))
    return "NeoTJAEditor-room-" + hashlib.sha1(who.encode("utf-8")).hexdigest()[:16]


def register():
    """neotja-room:// をこの exe に結び付ける(いまの Windows の利用者だけ)。

    exe を動かしても次の起動で直るように、毎回今の場所と比べる。
    ソースから動かしたときは何もしない。書いたら True。"""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    import winreg
    want = '"%s" "%%1"' % os.path.abspath(sys.executable)
    cmd = _KEY + r"\shell\open\command"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cmd) as k:
            if winreg.QueryValueEx(k, "")[0] == want:
                return False
    except OSError:
        pass
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _KEY) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:NeoTJAEditor")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, cmd) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, want)
    except OSError:
        return False
    return True


def send(link, name=None):
    """もう動いているアプリへ渡す。相手が居なければ False。"""
    sock = QLocalSocket()
    sock.connectToServer(name or pipe_name())
    if not sock.waitForConnected(1000):
        return False
    if os.name == "nt":
        try:                    # 相手の窓が前に出られるように、前面の権利を渡す
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        except Exception:  # noqa: BLE001
            pass
    sock.write(link.encode("ascii") + b"\n")
    sock.waitForBytesWritten(2000)
    # 読み終わる前に切ると届かないことがあるので、受け取りの返事を待つ。
    # 返事が無くても相手は居るので、2つ目は立ち上げない。
    sock.waitForReadyRead(5000)
    return True


class Receiver(QObject):
    """開かれたリンクを受け取り、出せるようになったら show(code) を呼ぶ。

    show は、まだ出せないとき(別の窓を開いている等)に False を返す。"""

    def __init__(self, show, parent=None, name=None):
        super().__init__(parent)
        self._show = show
        self._code = ""
        self._left = 0
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._try)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        self._server.newConnection.connect(self._on_new)
        self._server.listen(name or pipe_name())

    def close(self):
        self._timer.stop()
        self._server.close()

    def take(self, link):
        """リンクを1つ受け取る。形が違えば捨てる。"""
        code = code_of(link)
        if not code:
            return False
        self._code = code
        self._left = KEEP_MS
        self._timer.start()
        return True

    def _try(self):
        self._left -= self._timer.interval()
        code = self._code
        if not code or self._left < 0:
            self._timer.stop()
            return
        self._timer.stop()          # 入室画面を開いている間に重ねて呼ばない
        self._code = ""
        if self._show(code) is False and not self._code:
            self._code = code
        if self._code:
            self._timer.start()

    def _on_new(self):
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            sock.setReadBufferSize(MAX_BYTES)
            sock.disconnected.connect(sock.deleteLater)
            sock.readyRead.connect(lambda s=sock: self._read(s))
            QTimer.singleShot(3000, sock, sock.abort)
            self._read(sock)

    def _read(self, sock):
        if sock.canReadLine():
            line = bytes(sock.readLine()).strip()
            if line.isascii() and self.take(line.decode("ascii")):
                sock.write(b"ok\n")
                sock.flush()
            sock.disconnectFromServer()
        elif sock.bytesAvailable() >= MAX_BYTES:
            sock.abort()
