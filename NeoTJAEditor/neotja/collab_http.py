# -*- coding: utf-8 -*-
"""合作の待ち受け口。WebSocket の握手だけを合作へ渡し、ほかは短い断りを返す。

以前はスマホ用のページもここから配っていた(招待コードは Neo から入る形に
なったので外した)。web 版(assets/mobile.html)は GitHub Pages が配る。

QWebSocketServer は自分で listen しなくても、`handleConnection(QTcpSocket)` で
「もう繋がっている相手」を受け取れる。そこでこちらが QTcpServer として待ち受け、
最初の数百バイトを**覗いて**(読まずに peek して)から振り分ける。覗くだけなので、
渡した先の QWebSocketServer が握手をやり直せる。
"""
from PySide6.QtCore import QByteArray, QTimer
from PySide6.QtNetwork import QTcpServer, QTcpSocket

#: 覗く長さ。要求の1行目と見出しが収まればよい。
PEEK_MAX = 4096
#: 要求が来ないまま放っておく相手を切るまで(ms)。トンネルの様子見の接続が
#: 残り続けないように。
IDLE_MS = 15000


def _response(status: str, body: bytes, ctype: str) -> bytes:
    """返事を1つ組み立てる。短いので使い回しはしない。"""
    head = (
        "HTTP/1.1 %s\r\n"
        "Content-Type: %s\r\n"
        "Content-Length: %d\r\n"
        "Cache-Control: no-store\r\n"
        "Connection: close\r\n"
        "\r\n" % (status, ctype, len(body))
    )
    return head.encode("ascii") + body


class FrontDoor(QTcpServer):
    """合作の口。WebSocket は中の QWebSocketServer へ渡す。

    `ws_server` は **listen させていない** QWebSocketServer を渡すこと。
    こちらが受けた相手を handleConnection で渡すと、握手が済んだところで
    あちらの newConnection が出る — つまり合作側の作りは1行も変わらない。
    """

    def __init__(self, ws_server, parent=None):
        super().__init__(parent)
        self._ws = ws_server
        #: WebSocket として渡した相手。渡したあとも消えないよう掴んでおく。
        self._handed = set()

    # QTcpServer の受け口。**ここで socket を作って紐づける。**
    def incomingConnection(self, handle):
        sock = QTcpSocket(self)
        if not sock.setSocketDescriptor(handle):
            sock.deleteLater()
            return
        # 要求が来るまで待つ。来ないまま居座る相手は切る。
        timer = QTimer(sock)
        timer.setSingleShot(True)
        timer.timeout.connect(sock.abort)
        timer.start(IDLE_MS)
        sock.readyRead.connect(lambda s=sock, t=timer: self._on_ready(s, t))
        sock.disconnected.connect(sock.deleteLater)

    def _on_ready(self, sock, timer):
        # **読まずに覗く。** 読んでしまうと QWebSocketServer が握手の文面を
        # 見られなくなる(そのまま渡しても相手にされない)。
        head = bytes(sock.peek(PEEK_MAX))
        if b"\r\n\r\n" not in head and len(head) < PEEK_MAX:
            return                      # まだ見出しが揃っていない
        timer.stop()
        try:
            sock.readyRead.disconnect()
        except (RuntimeError, TypeError):
            pass
        if self._is_websocket(head):
            # 以降の面倒は QWebSocketServer が見る。こちらの後始末
            # (切れたら消す)は外しておく。
            try:
                sock.disconnected.disconnect()
            except (RuntimeError, TypeError):
                pass
            # **親は外さない。** 外すと持ち主が Python 側だけになり、この
            # 関数を抜けた拍子に実体ごと消える(実測: 渡した直後に握手が
            # 途切れてゲストが入れなかった)。渡した先が面倒を見るまでの
            # あいだ、こちらでも掴んでおく。
            self._handed.add(sock)
            sock.destroyed.connect(lambda *_a, s=sock: self._handed.discard(s))
            self._ws.handleConnection(sock)
            return
        self._serve(sock, head)

    @staticmethod
    def _is_websocket(head: bytes) -> bool:
        """WebSocket の握手かどうか。見出しの名前は大小を区別しない。"""
        low = head.lower()
        return b"upgrade:" in low and b"websocket" in low

    def _serve(self, sock, head: bytes):
        """WebSocket でない相手(ブラウザで開いた人など)への返事。"""
        text = "NeoTJAEditor の合作の入口です。アプリの「ルームに入室」から入ってください。"
        body = _response("200 OK", text.encode("utf-8"),
                         "text/plain; charset=utf-8")
        if head.startswith(b"HEAD "):
            body = body.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
        sock.write(QByteArray(body))
        sock.flush()
        sock.disconnectFromHost()
