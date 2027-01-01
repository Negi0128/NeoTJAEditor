"""合作モード: 同じ譜面を複数の端末で一緒に書く(利用者の案 2026-10-16)。

**ペンは1本しか回らない。** 同時に書けるのは常に1人で、ほかの人は同じ譜面を
見ている。「これどう?」「いやこっちかも」と相談しながら交代する、という
使い方を狙っているため(利用者の指定)。こうすると衝突が原理的に起きないので、
OT も CRDT も要らない — 本文の同期は「○文字目から○文字を、この文字列へ
差し替える」を順に流すだけで足りる。

    ホスト(待ち受ける側)            ゲスト(繋ぐ側)
      本文の持ち主                    繋いだ時に本文を丸ごと貰う
      ペンの行き先を決める            「ちょうだい」と言える
      みんなへ配り直す                ペンを持っている間だけ書ける

運び方は **WebSocket 1本**。同じ家なら相手の IP へ直接、離れていれば
トンネル(後の段で同梱する)の入口へ。どちらも繋ぎ先の文字列が変わるだけで、
ここから下は1行も変わらない。

ずれの検出: 本文を変えるたびに通し番号(rev)を1つ増やし、ときどき本文の
ハッシュを添えて配る。食い違ったゲストには本文を丸ごと送り直す。ペンが
1本である以上ずれないはずだが、**ずれていないことを確かめずに使わせない**
ための保険。
"""

import hashlib
import json
import os
import re
import secrets
import sys
import time

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import (QAbstractSocket, QHostAddress,
                               QNetworkInterface)
from PySide6.QtWebSockets import (QWebSocket, QWebSocketProtocol,
                                  QWebSocketServer)

from .collab_http import FrontDoor

#: 既定の待ち受け口。
DEFAULT_PORT = 7391
#: 本文のハッシュを添えて配る間合い(秒)。
SUM_EVERY_SEC = 5.0
#: カーソル位置を送る間合い(ms)。打つたびに送ると数が多すぎる。
CURSOR_MS = 80
#: 音源を切って送るときの1回ぶん(バイト)。大きすぎると画面が止まる。
SONG_CHUNK = 256 * 1024

#: 繋ぎそこねたときに試し直す回数と間合い(秒)。
#:
#: トンネルの名前は出来てすぐは引けない(実測 60 秒前後)。合言葉を
#: 貰った相手がせっかちに貼ることはあるので、1回で諦めない。
JOIN_TRIES = 6
JOIN_RETRY_SEC = 5.0
#: トンネルの名前が載った直後は、引けたり引けなかったりする(実測 2026-12-23:
#: 40 秒ほど)。3分ぶん試す。
JOIN_TRIES_TUNNEL = 36
#: 載った直後の最初の数回は間を詰める(秒)。すぐ入れることが多いため。
JOIN_RETRY_FAST = (1.0, 2.0, 3.0)
#: ルームの準備(トンネルの名前)をどれだけ待つか。
JOIN_WAIT_SEC = 1800.0

#: 途中で切れたとき、同じ部屋へ入り直すのを試す長さと間合い、1回の見切り(秒)。
AWAY_SEC = 60.0
AWAY_RETRY_SEC = 2.0
AWAY_DIAL_SEC = 8.0
#: 黙っていると途中の装置に切られるので、入っている側が合図を送る間合い(秒)。
PING_SEC = 30.0

#: 部屋に入れる人数(ホストを含む)。
MAX_PEOPLE = 10
#: チャット1通の長さの上限(文字)と、覚えておく数。
CHAT_MAX = 200
CHAT_KEEP = 200
#: 同時に書くとき、書いた小節を守る長さ(秒)。最後の入力から数える。
LOCK_SEC = 3.0

#: 合言葉(ホストが出す文字列)の頭。種類を取り違えないように付ける。
CODE_PREFIX = "neotja1:"


#: 合作で作る譜面を置くフォルダの名前(アプリの隣)。
COLLAB_DIR_NAME = "合作"


def collab_dir():
    """合作で使う譜面と音源の置き場(アプリの隣の「合作」フォルダ)。

    **合作中はここの中しか触らない**(利用者の指定 2026-10-16)。こうして
    おくと、

      ・相手から貰った譜面が、自分の譜面置き場に紛れ込まない
      ・うっかり別の曲を開いたまま打って、相手の譜面を壊す事故が起きない
      ・音源も同じ所へ置けるので、2人の持ち物がそろう

    無ければ作る。作れなければ None を返す(その場合は合作を始めない)。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, COLLAB_DIR_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return None
    return path


def in_collab_dir(path):
    """その道筋が合作フォルダの中か。"""
    root = collab_dir()
    if not root or not path:
        return False
    try:
        return os.path.commonpath([os.path.abspath(path), root]) == root
    except ValueError:          # ドライブが違うと比べられない
        return False


def collab_file_name(base, fallback="合作"):
    """合作で作るファイルの名前。

    **元の名前を残して、いつのものか分かるようにする**
    (利用者の指定 2026-10-17: 「ファイル名_合作_YYYYMMDD_HHMM.tja」)。
    曲名だけだと、同じ曲で何度も合作したときに見分けが付かない。"""
    import datetime
    stem = safe_file_name(base, fallback)
    return "%s_合作_%s" % (stem,
                           datetime.datetime.now().strftime("%Y%m%d_%H%M"))


def safe_file_name(title, fallback="合作"):
    """曲名からファイル名を作る。Windows で使えない字は落とす。"""
    name = "".join(c for c in str(title or "").strip()
                   if c not in '\\/:*?"<>|' and ord(c) >= 32)
    name = name.strip(" .")
    return name[:60] or fallback


def text_hash(text: str) -> str:
    """本文の指紋。短くてよい(ずれたことが分かればいい)。"""
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12]


def encode(msg: dict) -> str:
    return json.dumps(msg, ensure_ascii=False, separators=(",", ":"))


def decode(raw: str):
    """届いた1通を dict にする。読めなければ None。

    **相手から来たものは信じない。** 種類(t)の無いもの、dict でないものは
    捨てる。ここを通ったあとの受け手は t で振り分けるだけにする。"""
    try:
        msg = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(msg, dict) or not isinstance(msg.get("t"), str):
        return None
    return msg


def local_addresses():
    """この PC の、相手に教えられるアドレス一覧。

    127.0.0.1 と、繋がっていない口は外す。Tailscale を入れていれば
    100.x.x.x もここに出てくるので、遠くの相手にはそれを渡せばよい。"""
    out = []
    for ifc in QNetworkInterface.allInterfaces():
        flags = ifc.flags()
        if not (flags & QNetworkInterface.IsUp):
            continue
        if flags & QNetworkInterface.IsLoopBack:
            continue
        for ent in ifc.addressEntries():
            ip = ent.ip()
            if ip.protocol() != QHostAddress.IPv4Protocol:
                continue
            s = ip.toString()
            if s.startswith("169.254."):      # 相手に届かない自動割り当て
                continue
            out.append(s)
    return out


def make_code(host: str, port: int) -> str:
    """合言葉を作る。いまは「どこへ繋ぐか」をそのまま包んだだけ。

    トンネルを足す段で中身が URL に変わるが、**貼る側の手順は変えない**
    ようにここで包んでおく。"""
    return "%s%s:%d" % (CODE_PREFIX, host, int(port))


def parse_code(code: str):
    """合言葉を (繋ぎ先の URL, 表示用の名前) にする。読めなければ None。

    頭が無いもの、ただの IP、ws:// や https:// の URL も受ける — 貼り間違い
    より「そのまま貼った」ほうが多いため。"""
    s = (code or "").strip()
    if not s:
        return None
    if s.startswith(CODE_PREFIX):
        s = s[len(CODE_PREFIX):]
    if s.startswith("ws://") or s.startswith("wss://"):
        return s, s
    if s.startswith("https://"):
        return "wss://" + s[len("https://"):].rstrip("/"), s
    if s.startswith("http://"):
        return "ws://" + s[len("http://"):].rstrip("/"), s
    if ":" not in s:
        s = "%s:%d" % (s, DEFAULT_PORT)
    return "ws://" + s, s


#: 文章の中の招待。インターネット用は頭(neotja1:)が無くてもよい。LAN 用は
#: ただの番号と見分けが付かないので、頭のあるものだけ。
#: 招待リンクの行き先(リポジトリ直下の room/index.html)。開くと PC では
#: アプリ、スマホではモバイル版の入室画面が出る。トンネルの名前そのものは
#: 開通まで数分「見つかりません」になるので、いつでも開けるこちらを渡す。
ROOM_PAGE = "https://negi0128.github.io/NeoTJAEditor/room/#"
_INVITE_RE = re.compile(
    re.escape(ROOM_PAGE) + r"(?P<page>[a-z0-9][a-z0-9\-]*(?:/[0-9a-f]{12})?)"
    r"(?![/\-]?[0-9a-z])|"
    r"(?:neotja1:)?(?:https|wss)://"
    r"(?P<web>[a-z0-9][a-z0-9\-]*\.trycloudflare\.com(?:/[0-9a-f]{12})?)"
    r"(?!/?[0-9a-z.\-]*[0-9a-z])"
    r"|neotja1:(?P<lan>[0-9]{1,3}(?:\.[0-9]{1,3}){3}:[0-9]{1,5}(?:/[0-9a-f]{12})?)"
    r"(?![0-9a-z])", re.I)


def invites_in(text):
    """文章の中の招待コードを、重なりを除いて並べる。

    チャットの案内文ごとコピーして貼れるようにするため。"""
    out = []
    for m in _INVITE_RE.finditer(str(text or "")[:32768]):
        code = (web_code(m["page"].lower()) if m["page"] else
                CODE_PREFIX + ("https://" + m["web"] if m["web"] else m["lan"]).lower())
        if code not in out:
            out.append(code)
    return out


_TUNNEL_TAIL = ".trycloudflare.com"


def web_code(room):
    """「部屋の名前/鍵」を招待コードにする。"""
    name, slash, key = room.partition("/")
    return "%shttps://%s%s%s%s" % (CODE_PREFIX, name, _TUNNEL_TAIL, slash, key)


def invite_link(code):
    """インターネット用のコードを、開けば入室画面が出るリンクにする。
    LAN 用は空(家の中の番号は、公開ページから渡しても意味が無い)。"""
    got = parse_code(code)
    if got is None or not tunnel_host(got[0]):
        return ""
    return ROOM_PAGE + got[0][len("wss://"):].replace(_TUNNEL_TAIL, "", 1)


def tunnel_host(url):
    """インターネット用のコードなら、開くのを待つ相手の名前。ほかは空。"""
    from .tunnel import host_of
    return host_of(url)


#: presenceReceived で「譜面時刻なし」を表す値。OFFSET が正の譜面では頭が
#: 0 秒より前になるので、-1 は使えない。
NO_TIME = -1.0e9


class CollabSession(QObject):
    """合作の1回ぶん。ホストでもゲストでも、これ1つを使う。

    **本文そのものはここが持たない。** 持っているのは「誰が居るか」
    「誰がペンを持っているか」「いま何番目の変更か」だけ。本文の出し入れは
    繋いだ側(CollabBridge)が受け持つ — こちらを画面から切り離しておけば、
    窓を出さずに試せる。
    """

    #: 入室待ち: ルームの入口がまだ開いていない。(待っている秒数)
    joinWaiting = Signal(float)
    #: 部屋の鍵。同じ入口で次の部屋へ移ったときだけ付く。
    room_key = ""
    #: 開くのを待っている係(neotja/tunnel.py の NameWatch)。
    _join_watch = None
    #: 繋がった/切れた/人が増えた。画面の表示を直す合図。
    stateChanged = Signal()
    #: 本文を丸ごと受け取った(入った直後・ずれを直すとき)。(本文, rev)
    fullTextReceived = Signal(str, int)
    #: 相手の居場所が動いた。(名前, 文字の位置, 譜面時刻)
    #: 譜面時刻は作譜ペインを見ていないとき -1。
    presenceReceived = Signal(str, int, float)
    #: 画面の隅に出す知らせ。
    notice = Signal(str)
    #: 音源の受け渡しの進み具合。(済んだバイト, 全部, 送る側か)
    songProgress = Signal(int, int, bool)
    #: 音源を受け取り終えた。(保存した道筋)
    songReceived = Signal(str)
    #: 同時に書く: 他人の書き換えが届いた。手元に当てる操作の並び。
    opsReceived = Signal(list)
    #: 同時に書く: 小節の保護が変わった。
    locksChanged = Signal()
    #: 誰かが再生/一時停止した。(名前, 譜面時刻, 再生中か)。合わせるかは各自。
    playReceived = Signal(str, float, bool)
    #: 再生中の人の、いまの位置(数秒ごと)。(名前, 譜面時刻)
    playPosReceived = Signal(str, float)
    #: チャットが1通増えた(自分のぶんも)。(名前, 本文)
    chatReceived = Signal(str, str)
    #: 待合室: 使う TJA の知らせ(room_info)が変わった。
    roomChanged = Signal()
    #: ゲスト: 途中で切れて入り直している最中か、が変わった。
    awayChanged = Signal(bool)
    #: 自分から出たのではなく、部屋が終わった。理由は
    #: "kicked" / "full" / "old"(前の部屋のコード) / "lost"(切れた) / "fail"(繋がらなかった)。
    ended = Signal(str)

    def __init__(self, name="", parent=None):
        super().__init__(parent)
        #: 自分の名前(画面に出すだけ。取り違え防止)。
        self.name = name or "だれか"
        #: "off" / "host" / "guest"
        self.role = "off"
        #: ゲスト: 切れて入り直している最中か。始めた時刻と、最後に繋ぎに行った時刻。
        self._away = False
        self._away_at = self._dial_at = 0.0
        #: 繋がっている間に線の不具合が知らされたか(相手が閉じたのと見分ける)。
        self._broke = False
        #: 入り直した直後に、もう持っているチャットが届き直すぶん。
        self._replay = []
        #: 自分で決めた名前(ホストが付け直す前)。入り直すときに名乗る。
        self._own_name = ""
        self._away_timer = QTimer(self)
        self._away_timer.setInterval(500)
        self._away_timer.timeout.connect(self._away_step)
        self._ping_timer = QTimer(self)
        self._ping_timer.setInterval(int(PING_SEC * 1000))
        self._ping_timer.timeout.connect(self._ping)
        #: ホスト: 繋がっているゲスト {QWebSocket: 名前}
        self._peers = {}
        #: ゲスト: ホストへの1本。
        self._sock = None
        self._server = None
        #: ゲスト: ホストから届いた名簿(部屋に居る人ぜんぶ)。
        self._roster = []
        #: 待ち受けている入口(collab_http.FrontDoor)。
        self._door = None
        self._port = 0
        #: 本文の通し番号。本文を変えた人が1つ増やす。
        self.rev = 0
        #: ずれを見張る札。
        self._sum_timer = QTimer(self)
        self._sum_timer.setInterval(int(SUM_EVERY_SEC * 1000))
        self._sum_timer.timeout.connect(self._send_sum)
        #: 本文を外から読むための呼び出し(CollabBridge が差す)。
        self.read_text = None
        #: いま見ているコースの名前("Oni" など)を答える先。スマホの画面は
        #: 譜面を1コースだけ映すので、**ホストに合わせる**ための手がかりに
        #: する(利用者の指定 2026-10-22)。繋いでいなければ何も乗せない。
        self.read_course = None
        #: 曲の見分け(名前と大きさ)。違う音源なら知らせるために持つ。
        self.song = ""
        #: 相手の居場所 {名前: (文字の位置, 譜面時刻 or None, 届いた時刻)}。
        self._here = {}
        #: 繋ぎ直しの残り回数と繋ぎ先。
        self._join_left = 0
        self._join_url = ""
        #: ホスト: 送れる音源の道筋 / 送っている途中の仕事。
        self._song_path = ""
        self._send_jobs = {}
        #: ゲスト: 受け取っている途中 [開いたファイル, 済, 全部, 名前]。
        self._recv = None
        #: ゲスト: 譜面が欲しがっている音源の名前。
        self._want_song = ""
        #: 書き方。みんな同時に書く(利用者の指定 2026-12-22: 1人ずつ交代は
        #: 無くした)。スマホのページへ知らせるために名前だけ残す。
        self.mode = "free"
        #: 同時に書くときの順番係(ホスト)/ 返事待ちの管理(ゲスト)。
        self._ot_server = None
        self._ot_client = None
        #: 小節の保護 {(コース, 小節): (名前, 切れる時刻)}。
        self._locks = {}
        #: 自分が最後に保護を配った時刻 {住所: 時刻}(配りすぎ防止)。
        self._lock_sent = {}
        #: 自分の書き換えだけを積む履歴(元に戻す用)。
        from . import collab_ot as _O
        self.history = _O.UndoHistory()
        #: 合作が始まっているか。待合室に居る間は False で、本文は流さない。
        self.started = False
        #: 待合室で見せる、使う TJA {"title","subtitle","courses"}。未定なら空。
        self.room_info = {}
        #: チャット [(名前, 本文)]。
        self.chat_log = []
        #: 人ごとの色の番号 {名前: 番号}。ホストが決めて名簿と一緒に配る。
        self.colors = {}
        #: みんなの最後の再生/停止 {名前: (譜面時刻, 再生中か, 届いた時刻)}。
        self.plays = {}
        self.play_rates = {}
        #: なんでも書いてよいとホストが許可した人(名前)。ホストは含めない。
        self.allowed = set()
        #: このアプリの見分け(適当な文字列)。キックした人の入り直しを断る用。
        self.client_id = ""
        #: ホスト: 繋がったがまだ名乗っていない相手 / 名乗った相手の見分け。
        self._pending = set()
        self._ids = {}
        #: ホスト: キックした人の見分けと名前。
        self._banned_ids, self._banned_names = set(), set()
        #: ゲスト: ホストに言われた終わりの理由。
        self._end_reason = ""
        self._joined = False

    # ------------------------------------------------------------------
    # 出入り
    # ------------------------------------------------------------------
    def is_on(self) -> bool:
        return self.role != "off"

    def is_free(self) -> bool:
        """同時に書く合作の最中か(合作は今これだけ)。"""
        return self.is_on()

    def peer_names(self):
        if self.role == "host":
            return list(self._peers.values())
        if self._sock is None:
            return []
        # ホストが配る名簿があれば、**ほかのゲストも見える**。無ければ
        # 相手はホスト1人だけ、という今までの見え方に戻す。
        if self._roster:
            return [n for n in self._roster if n != self.name]
        return ["ホスト"]

    def _unique_name(self, want):
        """部屋で重ならない名前にする。かぶったら末尾に数を足す。"""
        taken = set(self._peers.values()) | {self.name}
        if want not in taken:
            return want
        for n in range(2, 100):
            cand = "%s%d" % (want, n)
            if cand not in taken:
                return cand
        return "%s%d" % (want, int(time.monotonic()) % 1000)

    def _broadcast_who(self):
        """いま部屋に居る人を配る(ホストだけ)。

        これが無いと、ゲストからは**ほかのゲストが見えない**。スマホから
        「編集権を渡す」を出すのに要る(利用者の指定 2026-10-22)。PC の
        ゲストでも、今までホストにしか渡せなかったのが誰にでも渡せる。"""
        if self.role != "host":
            return
        names = self.everyone()
        self._pick_colors(names)
        self._send({"t": "who", "list": names, "colors": self.colors,
                    "allowed": sorted(self.allowed)})

    def can_edit_all(self):
        """BPM・拍子・小節の増減・文字エディタなど、なんでも書けるか。
        許可の無い人は音符・HS・ゴーゴー・小節線の表示だけ。"""
        return self.role != "guest" or self.name in self.allowed

    def set_allowed(self, name, on):
        """ホスト: この人を許可する / 許可を取り消す。"""
        if self.role != "host" or name not in self._peers.values():
            return
        (self.allowed.add if on else self.allowed.discard)(name)
        self._broadcast_who()
        self.stateChanged.emit()

    def _pick_colors(self, names):
        """人ごとに重ならない色の番号を決める。居る間は変えない。"""
        used = {self.colors[n] for n in names if n in self.colors}
        for n in names:
            if n not in self.colors:
                i = 0
                while i in used:
                    i += 1
                self.colors[n] = i
                used.add(i)

    def host_name(self):
        """ホストの名前(名簿の先頭)。まだ分からなければ空。"""
        if self.role == "host":
            return self.name
        return self._roster[0] if self._roster else ""

    def people(self):
        """部屋に居る人の名前。ホストが先頭で、全員の画面で同じ並び。"""
        if self.role == "guest" and self._roster:
            return list(self._roster)
        return self.everyone() if self.role == "host" else [self.name]

    # ------------------------------------------------------------------
    # 待合室・チャット・キック(利用者の指定 2026-12-23)
    # ------------------------------------------------------------------
    def set_room_info(self, title, subtitle="", courses=()):
        """ホスト: 使う TJA が決まった。待っている人へ知らせる。"""
        self.room_info = {"title": str(title or ""), "subtitle": str(subtitle or ""),
                          "courses": [str(c) for c in courses or ()]}
        if self.role == "host":
            self._send(dict(self.room_info, t="room"))
        self.roomChanged.emit()

    def begin(self):
        """ホスト: 合作を始める。ここで初めて本文を配る。"""
        if self.role != "host" or self.started:
            return
        self.started = True
        self._ot_server = None
        if self.read_text is not None:
            self.send_full(self.read_text())
        self.stateChanged.emit()

    def send_chat(self, text):
        text = " ".join(str(text or "").split())[:CHAT_MAX]
        if not text or not self.is_on():
            return
        self._send({"t": "chat", "who": self.name, "text": text})
        self._take_chat(self.name, text)

    def _take_chat(self, who, text):
        self.chat_log.append((who, text))
        del self.chat_log[:-CHAT_KEEP]
        self.chatReceived.emit(who, text)

    def kick(self, name):
        """ホスト: この人を外す。同じアプリ・同じ名前では入り直せない。"""
        if self.role != "host":
            return
        for sock, who in list(self._peers.items()):
            if who == name:
                self._banned_names.add(name)
                if self._ids.get(sock):
                    self._banned_ids.add(self._ids[sock])
                sock.sendTextMessage(encode({"t": "kicked"}))
                sock.close()
                return

    def start_host(self, port=DEFAULT_PORT, waiting=False, renew=False):
        """待ち受ける。開けたら合言葉を返す。駄目なら None。

        waiting=True なら待合室から始める(begin() まで本文を配らない)。
        renew=True は同じ入口での次の部屋。コードに部屋の鍵を付け、前の部屋の
        コードでは入れないようにする。"""
        self.stop()
        self.room_key = secrets.token_hex(6) if renew else ""
        # **口は1つ。** 待ち受けるのは下の FrontDoor で、WebSocket の握手が
        # 来たぶんだけこちらの QWebSocketServer へ渡ってくる(こちらは listen
        # しない)。それ以外には短い断りだけ返す。握手が済めば今までと
        # 同じく newConnection が出るので、合作側の作りは変わらない。
        srv = QWebSocketServer("NeoTJAEditor", QWebSocketServer.NonSecureMode,
                               self)
        door = FrontDoor(srv, self)
        if not door.listen(QHostAddress.Any, int(port)):
            self.notice.emit("合作: ルームを開けませんでした(ポート %d: %s)"
                             % (port, door.errorString()))
            door.deleteLater()
            srv.deleteLater()
            return None
        srv.newConnection.connect(self._on_new_peer)
        self._server = srv
        self._door = door
        self._port = door.serverPort()
        self.role = "host"
        self.started = not waiting
        self._pick_colors([self.name])
        self._sum_timer.start()
        self.stateChanged.emit()
        return self.code()

    def port(self):
        """待ち受けている口。トンネルを立てる側が要る。"""
        return self._port

    def code(self):
        """ゲストに渡す合言葉。いちばん外に出せそうなアドレスで作る。"""
        if self.role != "host":
            return None
        addrs = local_addresses()
        return self.with_key(
            make_code(addrs[0] if addrs else "127.0.0.1", self._port))

    def with_key(self, code):
        """部屋の鍵があれば、コードの末尾に付ける。"""
        return "%s/%s" % (code, self.room_key) if self.room_key else code

    def join(self, code):
        """ホストへ繋ぎに行く。"""
        got = parse_code(code)
        if got is None:
            self.notice.emit("合作: 招待コードが正しくありません")
            return False
        url, shown = got
        self.stop()
        sock = QWebSocket()
        sock.connected.connect(self._on_connected)
        sock.disconnected.connect(lambda s=sock: self._on_guest_closed(s))
        sock.textMessageReceived.connect(
            lambda raw, s=sock: self._on_message(s, raw))
        sock.binaryMessageReceived.connect(self._on_binary)
        sock.errorOccurred.connect(
            lambda _e, s=sock: self._on_join_error(s))
        self._sock = sock
        self._own_name = self.name
        self._join_url = url
        self._join_left = JOIN_TRIES
        self.role = "guest"
        host = tunnel_host(url)
        if host:
            # コードは開通の前に渡せる。通れるようになるまで待ってから行く。
            from .tunnel import NameWatch
            self._join_left = JOIN_TRIES_TUNNEL
            watch = self._join_watch = NameWatch(self)
            watch.ready.connect(self._join_named)
            watch.waiting.connect(self._join_waited)
            watch.start(host)
        else:
            self.notice.emit("合作: %s へ繋いでいます…" % shown)
            sock.open(QUrl(url))
        self.stateChanged.emit()
        return True

    def _drop_watch(self):
        watch, self._join_watch = self._join_watch, None
        if watch is not None:
            watch.stop()
            watch.deleteLater()

    def _join_named(self):
        """ルームの入口が開いた。繋ぎに行く。"""
        self._drop_watch()
        self.stateChanged.emit()
        self._retry_join()

    def _join_waited(self, secs):
        if self._join_watch is None:
            return
        if secs >= JOIN_WAIT_SEC:
            sock = self._sock
            self._drop_watch()
            self._give_up(sock)
            return
        self.joinWaiting.emit(secs)

    def _on_join_error(self, sock):
        """繋がらなかった。トンネルが広まる前かもしれないので試し直す。"""
        if sock is self._sock and self._joined:
            self._broke = True
        if (sock is not self._sock or self.role != "guest" or self._joined
                or self._away):         # 入り直しは _away_step が受け持つ
            return
        self._join_left -= 1
        if self._join_left <= 0:
            self.notice.emit("合作: 繋がりません(%s)"
                             % sock.errorString())
            # いまはこの線の知らせの最中なので、片付けはひと呼吸おいてから。
            QTimer.singleShot(0, lambda: self._give_up(sock))
            return
        wait = JOIN_RETRY_SEC
        if tunnel_host(self._join_url):
            done = JOIN_TRIES_TUNNEL - self._join_left      # 何回試したか
            if done <= len(JOIN_RETRY_FAST):
                wait = JOIN_RETRY_FAST[done - 1]
        self.notice.emit(
            "合作: まだ繋がりません。%g 秒後にもう一度試します"
            "(あと %d 回)" % (wait, self._join_left))
        QTimer.singleShot(int(wait * 1000), self._retry_join)

    def _give_up(self, sock):
        if sock is self._sock and not self._joined:
            self.stop()
            self.ended.emit("fail")

    def _retry_join(self):
        sock = self._sock
        if sock is None or self.role != "guest" or not self._join_url:
            return
        if self._join_watch is not None:
            return                    # 入り直した。入口が開くまで行かない
        if sock.state() != QAbstractSocket.UnconnectedState:
            return                    # もう繋がっている/繋ぎ中
        sock.open(QUrl(self._join_url))

    def stop(self):
        """やめる。繋がっているものは全部閉じる。"""
        self._drop_watch()
        self._away_timer.stop()
        self._ping_timer.stop()
        self._set_away(False)
        self._broke = False
        self._replay = []
        self._sum_timer.stop()
        # 待ち受けを先に閉じる(新しい相手が入ってこないように)。
        if self._door is not None:
            self._door.close()
            self._door.deleteLater()
            self._door = None
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        for sock in list(self._peers) + list(self._pending):
            sock.close()
        self._peers.clear()
        self._pending.clear()
        self._ids.clear()
        self._banned_ids.clear()
        self._banned_names.clear()
        self.started = self._joined = False
        self._end_reason = ""
        self.room_info = {}
        self.chat_log = []
        self.colors = {}
        self.allowed = set()
        self.plays = {}
        self.play_rates = {}
        # 先に手放してから閉じる(自分で出たのを「切れた」と数えないため)。
        old, self._sock = self._sock, None
        if old is not None:
            old.close()
            old.deleteLater()
        self._here.clear()
        self._roster = []
        self._abort_recv()
        for job in list(self._send_jobs.values()):
            try:
                job[0].close()
            except OSError:
                pass
        self._send_jobs.clear()
        self._join_left = 0
        self._join_url = ""
        # **送れる音源の覚え(_song_path)はここで消す。** 部屋ごとの持ち物
        # なので、出たら忘れるのが正しい。ただし start_host() は中で stop()
        # を呼ぶので、**登録は start_host() のあと**でないと消される
        # (2026-10-17: 先に登録していたため、ゲストが「ください」と言っても
        #  ホストに送るものが無かった)。
        self._song_path = ""
        self._ot_server = self._ot_client = None
        self._locks.clear()
        self._lock_sent.clear()
        self.history.clear()
        was = self.role
        self.role = "off"

        if was != "off":
            self.stateChanged.emit()

    # ------------------------------------------------------------------
    # 送る
    # ------------------------------------------------------------------
    def _send(self, msg, skip=None):
        """全員へ1通。skip に渡した相手だけ飛ばす(言ってきた本人など)。"""
        raw = encode(msg)
        if self.role == "host":
            for sock in list(self._peers):
                if sock is not skip:
                    sock.sendTextMessage(raw)
        elif self._sock is not None and self._sock.isValid():
            self._sock.sendTextMessage(raw)

    def send_patch(self, pos, removed, inserted):
        """自分が本文を変えた。みんなへ配る。

        順番はホストが決める(_free_local)。"""
        if not self.is_on() or not self.started:
            return
        self._free_local(int(pos), int(removed), inserted)

    # ------------------------------------------------------------------
    # 同時に書く(mode == "free")。順番はホストが決める(collab_ot)。
    # ------------------------------------------------------------------
    def agreed_text(self):
        """手元の順番係が持っている本文(まだ配っていない書き換えの前)。"""
        side = self._ot_server if self.role == "host" else self._ot_client
        return side.text if side is not None else None

    def _ot_text(self):
        return self.read_text() if self.read_text is not None else ""

    def _free_local(self, pos, removed, inserted):
        """自分が書いた(手元はもう変わっている)。pos / removed は Qt の数え方
        (UTF-16)なので、変える前の本文で Python の文字数へ直す。"""
        from . import collab_ot as O
        from .text_pos import from_qt
        now_text = self._ot_text()
        if self.role == "host":
            srv = self._ot_server
            if srv is None:
                self._ot_reset_host()
                return
            before = srv.text
        else:
            cl = self._ot_client
            if cl is None:
                return
            before = cl.text
        p = from_qt(before, pos)
        rm = from_qt(before, pos + removed) - p
        op = O.from_edit(len(before), p, rm, inserted)
        try:
            ok = O.apply(before, op) == now_text
        except ValueError:
            ok = False
        if not ok:
            # 数え違い・取りこぼし。画面を正にして合わせ直す。
            if self.role == "host":
                self._ot_reset_host()
            else:
                self._send({"t": "resync"})
            return
        self.history.record(op, before, time.monotonic())
        if self.role == "host":
            srv.text = now_text
            self.rev = srv.local([op], self.name)
            self._broadcast_ops([op], self.rev, self.name)
        else:
            out = cl.local(op)
            if out is not None:
                self._send({"t": "ops", "ops": out[0], "base": out[1]})

    def _ot_reset_host(self):
        from . import collab_ot as O
        self._ot_server = O.Server(self._ot_text())
        self._ot_server.rev = self.rev
        if self.started and self._peers and self.read_text is not None:
            self.send_full(self.read_text())

    def _broadcast_ops(self, ops, rev, who, skip=None):
        """順番の付いた書き換えを配る。"""
        msg = {"t": "ops", "ops": ops, "rev": rev, "who": who}
        self._send(msg, skip=skip)

    # ---- 小節の保護 ----
    def lock_measures(self, keys):
        """自分が書いた小節を守る(最後の入力から LOCK_SEC 秒)。"""
        if not self.is_free() or not keys:
            return
        now = time.monotonic()
        until = now + LOCK_SEC
        fresh = []
        for k in keys:
            k = (str(k[0]), int(k[1]))
            self._locks[k] = (self.name, until)
            if now - self._lock_sent.get(k, -9.0) > 0.5:
                self._lock_sent[k] = now
                fresh.append(list(k))
        if fresh:
            self._send({"t": "lock", "who": self.name, "keys": fresh})

    def locked_by_other(self, keys):
        """keys のうち、ほかの人が書いている最中の小節があれば、その説明
        (「Aさんが書いている最中」)。無ければ ""。"""
        if not self.is_free():
            return ""
        now = time.monotonic()
        for k in keys:
            m = int(k[1])
            got = self._locks.get((str(k[0]), m))
            if got and got[0] != self.name and got[1] > now:
                return "%sが書いている最中" % got[0]
        return ""

    def send_play(self, seconds, playing, rate=None):
        """自分が再生/一時停止した・再生したまま飛んだ。合わせるかどうかは
        受けた側が決める。rate は再生速度(倍率)。"""
        if self.is_on():
            msg = {"t": "play", "who": self.name, "at": float(seconds),
                   "on": bool(playing)}
            if rate is not None:
                msg["rate"] = float(rate)
            self._send(msg)

    def send_play_pos(self, seconds, rate):
        """再生中の、いまの位置(数秒ごと)。play とは別の名前にしてある —
        古い版は play を受けるたびに飛び直すので、音が途切れてしまう。"""
        if self.is_on():
            self._send({"t": "playpos", "who": self.name,
                        "at": float(seconds), "rate": float(rate)})

    def _take_lock(self, msg):
        who = str(msg.get("who") or "")
        until = time.monotonic() + LOCK_SEC
        for k in msg.get("keys") or ():
            try:
                self._locks[(str(k[0]), int(k[1]))] = (who, until)
            except (TypeError, ValueError, IndexError):
                continue
        self.locksChanged.emit()
        QTimer.singleShot(int(LOCK_SEC * 1000) + 50, self.locksChanged.emit)

    def send_here(self, pos, chart_t=None):
        """「いま自分はここに居る」。文字の位置と譜面の時刻を一緒に流す。

        **譜面には一切効かない飾り。** 落ちても困らないので、数が多すぎる
        ときは黙って間引く(呼ぶ側が間合いを決める)。"""
        if not self.is_on() or not self.started:
            return
        msg = {"t": "here", "who": self.name, "pos": int(pos)}
        if chart_t is not None:
            msg["ct"] = float(chart_t)
        # いま見ているコースも一緒に。スマホの画面はこれに合わせる。
        course = self._course_now()
        if course:
            msg["course"] = course
        self._send(msg)

    def peers_here(self):
        """相手の居場所 {名前: (文字の位置, 譜面時刻 or None, 届いた時刻)}。"""
        return dict(self._here)

    def everyone(self):
        """いま部屋に居る人の名前(自分を含む)。"""
        return [self.name] + self.peer_names()

    # ------------------------------------------------------------------
    # 音源の受け渡し
    #
    # 譜面だけ合っても、相手が同じ曲を持っていなければ何も聞こえない。
    # ホストが持っているものを、合作フォルダへそのまま送る(利用者の指定
    # 2026-10-16「ogg をそこにダウンロードしたらいい」)。
    #
    # **切って送る。** 10MB を1回で渡すと、その間ずっと画面が止まる。
    # 少しずつ送って、合間に画面を返す。
    # ------------------------------------------------------------------
    def song_offer(self, path):
        """ホスト: 送れる音源を覚えておく(入ってきた人に知らせる)。"""
        self._song_path = path or ""
        if path and os.path.exists(path):
            self.song = "%s/%d" % (os.path.basename(path),
                                   os.path.getsize(path))
        else:
            self.song = ""

    def _song_info(self, path=None):
        p = path or self._song_path
        if not p or not os.path.exists(p):
            return None
        return {"name": os.path.basename(p), "size": os.path.getsize(p)}

    def request_song(self, want_name=""):
        """ゲスト: 音源をくださいと言う。

        want_name は譜面の WAVE: が指している名前。**その名前で置く。**
        送り主の手元の名前で置くと、譜面が指す先と食い違って鳴らない
        (2026-10-17 の実測で実際に食い違った)。"""
        if self.role == "guest" and self._sock is not None:
            self._want_song = str(want_name or "")
            self._send({"t": "song_req"})

    def _start_song_send(self, sock):
        """ホスト: 音源を切りながら送り始める(元のファイルをそのまま)。"""
        path = self._song_path
        info = self._song_info(path)
        if info is None or sock is None:
            return
        job = self._send_jobs.pop(sock, None)
        if job is not None:
            if job[0].name == path:     # 同じものを送っている最中
                self._send_jobs[sock] = job
                return
            job[0].close()              # 音源が替わった。前のはやめる
        try:
            fh = open(path, "rb")
        except OSError:
            return
        begin = {"t": "song_begin", "name": info["name"],
                 "size": info["size"]}
        sock.sendTextMessage(encode(begin))
        self._send_jobs[sock] = [fh, 0, info["size"]]
        job = self._send_jobs[sock]
        QTimer.singleShot(0, lambda s=sock, j=job: (
            self._send_jobs.get(s) is j and self._pump_song(s)))

    def _pump_song(self, sock):
        job = self._send_jobs.get(sock)
        if job is None:
            return
        fh, done, total = job
        if sock not in self._peers or not sock.isValid():
            fh.close()
            self._send_jobs.pop(sock, None)
            return
        if sock.bytesToWrite() >= SONG_CHUNK:
            # 受け取りの遅い相手。溜め込むと音源が丸ごとメモリに載り、
            # その人への書き込みやチャットも音源の後ろで待たされる。
            QTimer.singleShot(20, lambda s=sock, j=job: (
                self._send_jobs.get(s) is j and self._pump_song(s)))
            return
        chunk = fh.read(SONG_CHUNK)
        if not chunk:
            fh.close()
            self._send_jobs.pop(sock, None)
            sock.sendTextMessage(encode({"t": "song_end"}))
            self.notice.emit("合作: 音源を送り終えました")
            return
        sock.sendBinaryMessage(chunk)
        job[1] = done + len(chunk)
        self.songProgress.emit(job[1], total, True)
        QTimer.singleShot(0, lambda s=sock, j=job: (
            self._send_jobs.get(s) is j and self._pump_song(s)))

    def _song_dest(self, name):
        root = collab_dir()
        return os.path.join(root, safe_file_name(name, "song")) if root else ""

    def _send_sum(self):
        """本文の指紋を配る(ホストだけ)。ずれていたら相手が言ってくる。"""
        if self.role != "host" or not self._peers or not self.started:
            return
        if self.read_text is None:
            return
        try:
            text = self.read_text()
        except Exception:  # noqa: BLE001
            return
        srv = self._ot_server
        if srv is not None and srv.text != text:
            # 順番係の本文と画面がずれた。画面を正として配り直す。
            self.notice.emit("合作: ずれを見つけたので全員へ配り直します")
            self.send_full(text)
            return
        self._send({"t": "sum", "rev": self.rev, "hash": text_hash(text)})

    def _course_now(self):
        """いま見ているコース。分からなければ空。"""
        if self.read_course is None:
            return ""
        try:
            return str(self.read_course() or "")
        except Exception:  # noqa: BLE001
            return ""

    def send_full(self, text, to=None):
        """本文を丸ごと送る(入った直後・ずれを直すとき)。"""
        if self.role == "host":
            from . import collab_ot as O
            if self._ot_server is None or self._ot_server.text != text:
                # 渡す本文から数え直す(古い番号のぶんは合わせられない)。
                self._ot_server = O.Server(text)
                self._ot_server.rev = self.rev
        msg = {"t": "full", "text": text, "rev": self.rev,
               "song": self.song, "course": self._course_now(),
               "mode": self.mode}
        if to is not None:
            to.sendTextMessage(encode(msg))
        else:
            self._send(msg)

    # ------------------------------------------------------------------
    # 受ける
    # ------------------------------------------------------------------
    def _on_binary(self, data):
        """音源の中身が届いた。受け取っている最中でなければ捨てる。"""
        rec = self._recv
        if rec is None:
            return
        fh, done, total, name = rec
        try:
            fh.write(bytes(data))
        except OSError:
            self._abort_recv("書き込めませんでした")
            return
        rec[1] = done + len(data)
        self.songProgress.emit(rec[1], total, False)

    def _abort_recv(self, why=""):
        rec, self._recv = self._recv, None
        if rec is not None:
            try:
                rec[0].close()
            except OSError:
                pass
        if why:
            self.notice.emit("合作: 音源を受け取れませんでした(%s)" % why)

    def _on_new_peer(self):
        while self._server is not None:
            sock = self._server.nextPendingConnection()
            if sock is None:
                break
            sock.textMessageReceived.connect(
                lambda raw, s=sock: self._on_message(s, raw))
            sock.disconnected.connect(lambda s=sock: self._on_peer_closed(s))
            # 名乗る(hello)までは部屋の人に数えない。
            self._pending.add(sock)

    def _on_connected(self):
        self._joined = True
        self._broke = False
        self._ping_timer.start()
        if self._away:
            self.name = self._own_name or self.name
            self._replay = list(self.chat_log)
        else:
            self.notice.emit("合作: 繋がりました")
        self._send({"t": "hello", "who": self.name, "song": self.song,
                    "id": self.client_id})
        self.stateChanged.emit()

    def _on_peer_closed(self, sock):
        self._pending.discard(sock)
        self._ids.pop(sock, None)
        name = self._peers.pop(sock, None)
        self._here.pop(name, None)
        sock.deleteLater()
        if name is None:
            return
        self.allowed.discard(name)
        self.notice.emit("合作: %s が抜けました" % name)
        self._broadcast_who()
        self.stateChanged.emit()

    def _on_guest_closed(self, sock):
        if sock is not self._sock or not self._joined:
            return              # 自分で出た / まだ繋がっていない(試し直す)
        reason = self._end_reason
        if self._away and reason == "full":
            reason = self._end_reason = ""      # 切れた自分がまだ数えられている
        if not reason and (self._away or self._broke
                           or sock.closeCode() != QWebSocketProtocol.CloseCodeNormal):
            self._go_away()
            return
        reason = reason or "lost"
        self.notice.emit("合作: ホストとの繋がりが切れました")
        QTimer.singleShot(0, lambda: self._finish(sock, reason))

    def _set_away(self, on):
        if self._away != on:
            self._away = on
            self.awayChanged.emit(on)

    def is_away(self):
        return self._away

    def _go_away(self):
        """途中で切れた。手元はそのままで、同じ部屋へ入り直す。

        ホストが部屋を閉じたとき(きちんと閉じる合図が来る)は、ここへ来ない。
        入り直すと譜面が丸ごと届く。手元と違っていれば、受け取る側が手元の
        ぶんを別の名前で残してから合わせる(_collab_take_full)。"""
        self._joined = self._broke = False
        self._ping_timer.stop()
        if self._recv is not None:
            self._song_cut = True
        self._abort_recv()
        now = time.monotonic()
        if not self._away:
            self._away_at = now
            self.notice.emit("合作: 接続が切れました。入り直しています…")
        self._dial_at = now
        self._set_away(True)
        self._away_timer.start()

    #: 音源を受け取っている途中で切れたか。
    _song_cut = False

    def _away_step(self):
        sock = self._sock
        if not self._away or sock is None or self.role != "guest":
            self._away_timer.stop()
            return
        now = time.monotonic()
        if self._joined:
            if now - self._dial_at > AWAY_DIAL_SEC:
                sock.abort()            # 繋がったが、部屋の中身が届かない
            return
        if now - self._away_at > AWAY_SEC:
            self._away_timer.stop()
            self._finish(sock, "lost")
            return
        if sock.state() == QAbstractSocket.UnconnectedState:
            if now - self._dial_at >= AWAY_RETRY_SEC:
                self._dial_at = now
                sock.open(QUrl(self._join_url))
        elif now - self._dial_at > AWAY_DIAL_SEC:
            self._dial_at = now
            sock.abort()

    def _back(self):
        """入り直せた(譜面か、開始前なら名簿が届いた)。"""
        if not self._away:
            return
        self._away_timer.stop()
        self._set_away(False)
        self.notice.emit("合作: 入り直しました")
        if self._song_cut:
            self._song_cut = False
            self.request_song(self._want_song)

    def _ping(self):
        if self.role == "guest" and self._joined and self._sock is not None:
            self._sock.ping()

    def _finish(self, sock, reason):
        if sock is self._sock:
            self.stop()
            self.ended.emit(reason)

    def _on_ops(self, sock, msg):
        ops = msg.get("ops")
        if not isinstance(ops, list):
            return
        if self.role == "host":
            if not self.started:
                return
            srv = self._ot_server
            who = self._peers.get(sock, "")
            got = None
            if srv is not None:
                was = (srv.text, srv.rev)
                try:
                    got = srv.receive(ops, int(msg.get("base") or 0), who)
                except (ValueError, TypeError):
                    got = None
            if got is None:
                if self.read_text is not None:
                    self.send_full(self.read_text(), to=sock)
                return
            ops2, rev = got
            if who not in self.allowed:
                from .collab_ot import needs_permission
                if needs_permission(was[0], srv.text):
                    # 許可の無い書き換え。当てずに、正しい本文を渡し直す
                    # (相手の画面でも止めているので、ふつうは来ない)。
                    srv.text, srv.rev = was[:2]
                    srv.log.pop()
                    self.send_full(srv.text, to=sock)
                    return
            self.rev = rev
            for o in ops2:
                self.history.remote(o)
            self.opsReceived.emit(ops2)
            sock.sendTextMessage(encode({"t": "ack", "rev": rev}))
            self._broadcast_ops(ops2, rev, who, skip=sock)
            return
        cl = self._ot_client
        if cl is None:
            return
        try:
            mine = cl.remote(ops, int(msg.get("rev") or 0))
        except (ValueError, TypeError):
            self._send({"t": "resync"})
            return
        self.rev = cl.rev
        for o in mine:
            self.history.remote(o)
        self.opsReceived.emit(mine)

    def _on_message(self, sock, raw):
        msg = decode(raw)
        if msg is None:
            return
        t = msg.get("t")
        if self.role == "host" and t != "hello" and sock not in self._peers:
            return                      # 名乗っていない相手の言うことは聞かない
        if t == "hello" and self.role == "host":
            if sock in self._peers:
                return
            if (self.room_key
                    and sock.requestUrl().path().strip("/") != self.room_key):
                sock.sendTextMessage(encode({"t": "old_code"}))
                sock.close()
                return
            # **同じ名前は居させない。** 見分けは名前1本なので、かぶると
            # 「2人とも自分が編集者」になり、相手の居場所も1人ぶんに潰れる
            # (実測 2026-10-23: 同じ名前で2台つなぐと両方 holds_pen=True)。
            # スマホの既定が「スマホ」なので、2人目は必ずぶつかる。
            want = str(msg.get("who") or "だれか")
            cid = str(msg.get("id") or "")
            if (cid and cid in self._banned_ids) or want in self._banned_names:
                sock.sendTextMessage(encode({"t": "kicked"}))
                sock.close()
                return
            if len(self._peers) + 1 >= MAX_PEOPLE:
                sock.sendTextMessage(encode({"t": "full_room"}))
                sock.close()
                return
            who = self._unique_name(want)
            self._pending.discard(sock)
            self._peers[sock] = who
            self._ids[sock] = cid
            # 付け直したことは本人に教える(本人の名前が鍵になるので)。
            sock.sendTextMessage(encode({"t": "you", "who": who}))
            self.notice.emit("合作: %s が入りました" % self._peers[sock])
            if self.room_info:
                sock.sendTextMessage(encode(dict(self.room_info, t="room")))
            # 名簿(色つき)を先に。チャットや譜面の名札の色に要る。
            self._broadcast_who()
            for cw, ct in self.chat_log:
                sock.sendTextMessage(encode({"t": "chat", "who": cw, "text": ct}))
            if self.started and self.read_text is not None:
                self.send_full(self.read_text(), to=sock)
            # もう分かっている人の居場所も渡す。これが無いと、**後から
            # 入った人からは誰も見えない**(居場所はカーソルが動いた人しか
            # 流さないので、全員がじっとしていると永久に届かない)。
            for name, (pos, ct, _when) in self._here.items():
                if name == who:
                    continue
                m = {"t": "here", "who": name, "pos": int(pos)}
                if ct is not None:
                    m["ct"] = float(ct)
                sock.sendTextMessage(encode(m))
            self.stateChanged.emit()
            return
        if t == "chat":
            # 名前はホストが付け直す(ほかの人になりすませないように)。
            who = (self._peers[sock] if self.role == "host"
                   else str(msg.get("who") or ""))
            text = " ".join(str(msg.get("text") or "").split())[:CHAT_MAX]
            if (who, text) in self._replay:     # 入り直して、同じものが届き直した
                self._replay.remove((who, text))
                return
            if who and text:
                if self.role == "host":
                    self._send({"t": "chat", "who": who, "text": text}, skip=sock)
                self._take_chat(who, text)
            return
        if t == "room" and self.role == "guest":
            got = msg.get("courses")
            self.set_room_info(msg.get("title"), msg.get("subtitle"),
                               got if isinstance(got, list) else ())
            return
        if t == "old_code" and self.role == "guest":
            self._end_reason = "old"
            return
        if t == "kicked" and self.role == "guest":
            self._end_reason = "kicked"
            return
        if t == "who":
            self._roster = [str(x) for x in (msg.get("list") or [])]
            got = msg.get("colors")
            if isinstance(got, dict):
                self.colors = {str(k): v for k, v in got.items()
                               if isinstance(v, int)}
            self.allowed = {str(x) for x in (msg.get("allowed") or [])}
            # 居なくなった人の居場所は捨てる。**時間では消さない** —
            # じっとしている人は here を出さないので、古いからといって
            # 居ないとは限らない(名簿が唯一の手がかり)。
            keep = set(self._roster) - {self.name}
            for who in [k for k in self._here if k not in keep]:
                self._here.pop(who, None)
            if not self.started:
                self._back()
            self.stateChanged.emit()
            return
        if t == "you":
            # ホストが名前を付け直した(かぶっていた)。以降こちらもその名前。
            new = str(msg.get("who") or "")
            if new and new != self.name:
                self.notice.emit("合作: 同じ名前の人が居たので「%s」になりました"
                                 % new)
                self.name = new
                self.stateChanged.emit()
            return
        if t == "full_room":
            self.notice.emit("合作: ルームは満員です(%d人まで)" % MAX_PEOPLE)
            self._end_reason = "full"
            return
        if t == "full" and self.role == "guest":
            self.rev = int(msg.get("rev") or 0)
            from . import collab_ot as O
            self._ot_client = O.Client(str(msg.get("text") or ""), self.rev)
            self.history.clear()        # 本文が丸ごと替わったので、積んだものは使えない
            first, self.started = not self.started, True
            self.fullTextReceived.emit(str(msg.get("text") or ""), self.rev)
            self._replay = []
            self._back()
            if first:
                self.stateChanged.emit()
            return
        if t == "ops":
            self._on_ops(sock, msg)
            return
        if t == "ack" and self.role == "guest" and self._ot_client is not None:
            out = self._ot_client.ack(int(msg.get("rev") or 0))
            self.rev = self._ot_client.rev
            if out is not None:
                self._send({"t": "ops", "ops": out[0], "base": out[1]})
            return
        if t in ("play", "playpos"):
            who = str(msg.get("who") or "")
            if who and who != self.name:
                try:
                    at = float(msg.get("at") or 0.0)
                    on = t == "playpos" or bool(msg.get("on"))
                    rate = msg.get("rate")
                    rate = None if rate is None else float(rate)
                except (TypeError, ValueError):
                    return
                self.plays[who] = (at, on, time.monotonic())
                if rate is not None:
                    self.play_rates[who] = rate
                if t == "play":
                    self.playReceived.emit(who, at, on)
                else:
                    self.playPosReceived.emit(who, at)
            if self.role == "host":
                self._send(msg, skip=sock)
            return
        if t == "lock":
            self._take_lock(msg)
            if self.role == "host":
                self._send(msg, skip=sock)
            return
        if t == "patch":
            return                      # 古い版のホストが配る。ops を使うので読まない
        if t == "here":
            who = str(msg.get("who") or "")
            if who and who != self.name:
                ct = msg.get("ct")
                self._here[who] = (int(msg.get("pos") or 0),
                                   None if ct is None else float(ct),
                                   time.monotonic())
                self.presenceReceived.emit(
                    who, int(msg.get("pos") or 0),
                    NO_TIME if ct is None else float(ct))
            if self.role == "host":
                self._send(msg, skip=sock)   # ほかのゲストへも配る
            return
        if t == "song_begin" and self.role == "guest":
            self._abort_recv()
            # 置く名前は**譜面が指している名前**を優先する。
            name = self._want_song or str(msg.get("name") or "song")
            dst = self._song_dest(name)
            if not dst:
                return
            try:
                fh = open(dst + ".part", "wb")
            except OSError:
                self.notice.emit("合作: 音源を置く場所がありません")
                return
            self._recv = [fh, 0, int(msg.get("size") or 0), name]
            self.notice.emit("合作: 音源を受け取っています…")
            return
        if t == "song_end" and self.role == "guest":
            rec, self._recv = self._recv, None
            if rec is None:
                return
            fh, done, total, name = rec
            fh.close()
            if done < total:
                self.notice.emit("合作: 音源が途中までしか届きませんでした")
                return
            dst = self._song_dest(name)
            try:
                if os.path.exists(dst):
                    os.remove(dst)
                os.replace(dst + ".part", dst)
            except OSError as e:
                self.notice.emit("合作: 音源を置けませんでした(%s)" % e)
                return
            self.songReceived.emit(dst)
            return
        if t == "song_req" and self.role == "host":
            self._start_song_send(sock)
            return
        if t == "sum" and self.role == "guest":
            if self.read_text is None:
                return
            want = str(msg.get("hash") or "")
            cl = self._ot_client
            if cl is not None and (
                    cl.outstanding or cl.buffer
                    or int(msg.get("rev") or -1) != cl.rev):
                return                  # まだ届いていないぶんがある(比べられない)
            if want and text_hash(self.read_text()) != want:
                self.notice.emit("合作: ずれを見つけたので、譜面を受け取り直します")
                self._send({"t": "resync"})
            return
        if t == "resync" and self.role == "host":
            if self.started and self.read_text is not None:
                self.send_full(self.read_text(), to=sock)
            return
