"""合作モード: 離れた相手と繋ぐための入口(トンネル)。

**相手に何かを入れてもらわない**ための仕掛け(利用者の指定 2026-10-16
「別のアプリダウンロードするの手間じゃないかな」)。ホストのアプリが
cloudflared を起こし、手元の待ち受け口への入口を外に1つ作る。相手は
出てきた URL を合言葉として貼るだけでよく、ルーターも触らない
(どちらも外へ繋ぎに行くだけなので、穴を開ける側が誰も居ない)。

    [ホストのアプリ] ←ws← [cloudflared] ←https← Cloudflare ←── [ゲスト]
         127.0.0.1:7391

cloudflared は同梱する(tools/cloudflared.exe)。無ければ同じ家の中だけの
合作になる — 入口が作れないだけで、ほかは何も変わらない。

**ここは譜面に触らない。** 入口の URL を1つ返すだけの係で、合作の中身
(本文・編集モード・相手のカーソル)は collab.py が持っている。
"""

import os
import re
import shutil
import sys
import time

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from PySide6.QtNetwork import QDnsLookup, QHostAddress

from . import child_job

#: 同梱する実行ファイルの置き場(リポジトリでも exe の中でも同じ並び)。
TOOLS_DIR = "tools"
EXE_NAME = "cloudflared.exe" if os.name == "nt" else "cloudflared"
#: 出てくる URL。cloudflared が標準エラーへ枠付きで出す。
def _now():
    return time.monotonic()


URL_RE = re.compile(r"https://[a-z0-9][a-z0-9\-]*\.trycloudflare\.com")
#: 入口ができるまで待つ時間(秒)。これを過ぎたら諦めて家の中だけにする。
#:
#: **URL が出た≠まだ使えない。** cloudflared は URL を数秒で出すが、その
#: 名前が世界の DNS に載るのはもっと後(実測 2026-10-16: URL が出てから
#: 60.4 秒後にようやく引けた。引けた瞬間 443 は即繋がった)。出た瞬間の
#: URL を相手に渡すと「繋がりません」になるので、**引けるまで待ってから**
#: 「入れます」と言う。コードそのものは先に渡してよい(NameWatch)。
#: 2026-12-23 に測り直すと 3〜9 分かかった。大元の名前サーバーにも
#: 載っておらず、Cloudflare の口へ直接繋いでも 530 が返るので、こちらの
#: 工夫では縮まらない。3分で諦めていたため、届く前に自分で閉じていた。
#: 待つのは無料なので長めに取る(退室すればいつでも止まる)。
READY_TIMEOUT_SEC = 1800.0
#: 名前が引けたかを聞く相手。同時に聞き、先に引けたほうで進む。
#:
#: この PC の設定(ルーター)には聞かない。まだ無いうちに聞くと「無い」と
#: いう答えが手前にしばらく残り、載ったあとも気づくのが遅れうる。
DNS_SERVERS = ("8.8.8.8", "1.1.1.1")
#: 名前が引けるか試す間合い(秒)。
DNS_RETRY_SEC = 3.0


def _candidates():
    """cloudflared を探す場所を、優先する順に並べる。"""
    out = []
    mei = getattr(sys, "_MEIPASS", None)
    if mei:                                   # 凍結した exe の中(同梱)
        out.append(os.path.join(mei, TOOLS_DIR, EXE_NAME))
    here = os.path.dirname(os.path.abspath(__file__))
    out.append(os.path.join(os.path.dirname(here), TOOLS_DIR, EXE_NAME))
    out.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                            TOOLS_DIR, EXE_NAME))
    return out


def find_cloudflared():
    """exe に畳んだもの → アプリの隣 → PATH の順に探す。無ければ None。"""
    from neotja import tool_store
    p = tool_store.find(EXE_NAME)
    if p:
        return p
    for p in _candidates():
        if os.path.isfile(p):
            return p
    return shutil.which("cloudflared")


def parse_url(text):
    """cloudflared の吐き出しから入口の URL を拾う。無ければ None。"""
    m = URL_RE.search(text or "")
    return m.group(0) if m else None


def host_of(url):
    """トンネルの URL(https / wss)なら、その名前。ほかは空。"""
    m = re.match(r"(?:https|wss)://([a-z0-9\-]+\.trycloudflare\.com)(?:/|$)",
                 url or "")
    return m.group(1) if m else ""


class NameWatch(QObject):
    """トンネルの名前が世界に載るのを待つ係。ホストと入る側の両方が使う。

    URL が出ても、その名前が引けるまでは誰も辿り着けない(3〜9 分)。
    入る側も**引けるまで繋ぎに行かない** — 早く行くと「無い」という答えが
    その PC に覚えられ、載ったあともしばらく入れなくなる。"""

    #: 引けた。
    ready = Signal()
    #: まだ。(待っている秒数。1秒ごと)
    waiting = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._host = ""
        #: 聞いている最中のもの。{聞く相手: QDnsLookup}。"" はこの PC の設定。
        self._asking = {}
        #: 続けて聞けなかった回数。{聞く相手: 回数}
        self._fails = {}
        self._blocked = False
        self._t0 = self._next = 0.0
        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._on_tick)

    def start(self, host):
        self.stop()
        self._host = host
        self._fails = {}
        self._blocked = False
        self._t0 = self._next = _now()
        self._tick.start()
        self._ask()

    def stop(self):
        self._tick.stop()
        self._host = ""
        asking, self._asking = self._asking, {}
        for lk in asking.values():
            try:
                lk.finished.disconnect()
            except (RuntimeError, TypeError):
                pass
            lk.abort()
            lk.deleteLater()

    def _on_tick(self):
        self.waiting.emit(_now() - self._t0)
        if self._host and _now() >= self._next:
            self._ask()

    def _ask(self):
        """全員へ同時に聞く。前の答えがまだの相手には重ねない。

        順ぐりに聞いていた頃は、片方が黙ると答えを待つ間もう片方へも
        聞けなかった。"""
        self._next = _now() + DNS_RETRY_SEC
        for server in (("",) if self._blocked else DNS_SERVERS):
            if server in self._asking:
                continue
            lk = self._lookup(server)
            lk.finished.connect(
                lambda s=server, l=lk: self._on_answer(s, l))
            self._asking[server] = lk
            lk.lookup()

    def _lookup(self, server):
        lk = QDnsLookup(QDnsLookup.A, self._host, self)
        if server:
            lk.setNameserver(QHostAddress(server))
        return lk

    def _on_answer(self, server, lk):
        err = lk.error()
        found = err == QDnsLookup.NoError and bool(lk.hostAddressRecords())
        lk.deleteLater()
        if self._asking.get(server) is not lk:
            return                        # やめた後に届いた答え
        del self._asking[server]
        if found:
            self.stop()
            self.ready.emit()
        elif err in (QDnsLookup.NoError, QDnsLookup.NotFoundError):
            self._fails[server] = 0
        else:
            # 外の名前サーバーへ聞けない回線(学校・会社など)。全員が続けて
            # 駄目なら、この PC の設定で聞く。
            self._fails[server] = self._fails.get(server, 0) + 1
            if all(self._fails.get(s, 0) >= 2 for s in DNS_SERVERS):
                self._blocked = True


class Tunnel(QObject):
    """cloudflared を1つ飼う。

    使い方は start(port) → ready(URL) か failed(理由)。stop() で必ず止める
    (止め忘れると、アプリを閉じても入口が開いたままになる)。
    """

    #: 入口ができて、**外から本当に引ける**ようになった。(URL)
    ready = Signal(str)
    #: 作れなかった / 途中で落ちた。(理由)
    failed = Signal(str)
    #: URL は出たが、まだ名前が引けない。(URL, 待っている秒数)
    #: **この URL はもう相手に渡してよい。** 入る側も名前が引けるまで待つ。
    waiting = Signal(str, float)

    def __init__(self, parent=None, cmd=None):
        """cmd を渡すとそれを起こす(試験で偽物を使うため)。"""
        super().__init__(parent)
        self._cmd = cmd
        self._proc = None
        self._url = None
        self._buf = ""
        #: 名前が引けたか(引けて初めて相手に渡せる)。
        self._ok = False
        self._watch = NameWatch(self)
        self._watch.ready.connect(self._on_named)
        self._watch.waiting.connect(
            lambda secs: self._url and self.waiting.emit(self._url, secs))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(int(READY_TIMEOUT_SEC * 1000))
        self._timer.timeout.connect(self._on_timeout)

    def url(self):
        return self._url

    def is_running(self):
        return (self._proc is not None
                and self._proc.state() != QProcess.NotRunning)

    def start(self, port):
        """手元の port への入口を作る。起こせたら True。"""
        self.stop()
        cmd = self._cmd
        if cmd is None:
            exe = find_cloudflared()
            if not exe:
                self.failed.emit(
                    "招待コードの準備に使うファイル(%s)が見つかりません。"
                    "いまは同じネットワークの人だけが参加できます。" % EXE_NAME)
                return False
            cmd = [exe, "tunnel", "--no-autoupdate",
                   "--url", "http://127.0.0.1:%d" % int(port)]
        self._buf = ""
        self._url = None
        self._ok = False
        proc = QProcess(self)
        # cloudflared は URL を標準エラーへ出す。分けずにまとめて読む。
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(self._on_output)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        # アプリが異常終了しても入口を残さない。
        proc.started.connect(lambda: child_job.tie(proc.processId()))
        self._proc = proc
        proc.start(cmd[0], cmd[1:])
        self._timer.start()
        return True

    def stop(self):
        self._timer.stop()
        proc, self._proc = self._proc, None
        self._url = None
        self._ok = False
        self._watch.stop()
        if proc is None:
            return
        try:
            proc.readyReadStandardOutput.disconnect()
            proc.finished.disconnect()
            proc.errorOccurred.disconnect()
        except (RuntimeError, TypeError):
            pass
        if proc.state() != QProcess.NotRunning:
            proc.kill()
            proc.waitForFinished(2000)
        proc.deleteLater()

    # ------------------------------------------------------------------
    def _on_output(self):
        proc = self._proc
        if proc is None:
            return
        try:
            chunk = bytes(proc.readAllStandardOutput()).decode(
                "utf-8", "replace")
        except Exception:  # noqa: BLE001
            return
        # **URL が行をまたぐことがある**(枠線付きで出すため)。繋げて見る。
        self._buf = (self._buf + chunk)[-8000:]
        if self._url is not None:
            return
        url = parse_url(self._buf)
        if url:
            self._url = url
            # コードはもう渡せる(相手も名前が引けるまで自分で待つ)。
            self.waiting.emit(url, 0.0)
            self._watch.start(host_of(url))

    def url(self):
        """いまの入口。無ければ空。"""
        return self._url or ""

    def is_open(self):
        """もう外から入れるか。"""
        return bool(self._url and self._ok)

    def _on_named(self):
        """名前が引けた。もう誰でも入れる。"""
        if self._url is None or self._ok:
            return
        self._ok = True
        self._timer.stop()
        self.ready.emit(self._url)

    def _on_timeout(self):
        if self._ok:
            return
        url, self._url = self._url, None
        self.stop()
        if url:
            self.failed.emit(
                "招待コードの準備が %g 秒で終わりませんでした。"
                "いまは同じネットワークの人だけが参加できます。" % READY_TIMEOUT_SEC)
        else:
            self.failed.emit(
                "招待コードを %g 秒で作れませんでした。"
                "いまは同じネットワークの人だけが参加できます。" % READY_TIMEOUT_SEC)

    def _on_finished(self, _code, _status):
        # 開通前でもコードは渡してあるので、落ちたらすぐ知らせる。
        self._timer.stop()
        self._watch.stop()
        had, self._url, self._ok = self._url, None, False
        self.failed.emit("外部との接続が切れました。招待コードは使えません。" if had
                         else "招待コードを作れませんでした。")

    def _on_error(self, _err):
        proc = self._proc
        self._timer.stop()
        self.failed.emit("トンネルを起こせませんでした(%s)"
                         % (proc.errorString() if proc else "不明"))
