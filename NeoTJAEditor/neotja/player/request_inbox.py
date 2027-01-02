"""配信リクエストの受け取り口と、届いた譜面の置き場。

ゆぅさんの「配信リクエスト」プラグインの受け取りの部分を元にしている。
外から届く口は「受付ページを出す」「ZIP を1つ受け取る」の2つだけで、届いた物や
待ちの一覧を外から読む口は無い。ZIP の検査は request_unpack.py。
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .request_unpack import unpack, MAX_ZIP

# Bounds apply even when multiple viewers share the same public link.
CAPACITY = 5 * 1024**3
MAX_WAITING = 300
MAX_ACTIVE = 5
MAX_FILES_PER_SESSION = 100
PAGE = Path(__file__).resolve().parent.parent / 'assets' / 'request.html'
ID = re.compile(r'[a-f0-9]{32}')
NAME = re.compile(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]')


class Rejected(Exception):
    pass


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / '受付.sqlite3'
        self.folders = self.root / '譜面'
        self.folders.mkdir(exist_ok=True)
        self.gate = threading.Lock()
        with self.conn() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS submissions(
                  id TEXT PRIMARY KEY, bytes INTEGER, stamp INTEGER, first_no INTEGER, total INTEGER);
                CREATE TABLE IF NOT EXISTS queue(
                  no INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, folder TEXT,
                  file TEXT, title TEXT, sender TEXT, played INTEGER DEFAULT 0,
                  priority INTEGER DEFAULT 0);
                CREATE INDEX IF NOT EXISTS by_status ON queue(played,priority,no);
                CREATE INDEX IF NOT EXISTS by_folder ON queue(folder);
            """)
            # 'no' is the stable key for ordering, restoring and starting a
            # song. A ticket is public and only unique within one link.
            db.execute('BEGIN IMMEDIATE')
            if 'ticket' not in {row['name'] for row in db.execute('PRAGMA table_info(queue)')}:
                db.execute('ALTER TABLE queue ADD COLUMN ticket INTEGER')
            if 'comment' not in {row['name'] for row in db.execute('PRAGMA table_info(queue)')}:
                db.execute("ALTER TABLE queue ADD COLUMN comment TEXT DEFAULT ''")
            if 'ran' not in {row['name'] for row in db.execute('PRAGMA table_info(queue)')}:
                # 1 = 演奏した。played だけなら見送った曲。
                db.execute('ALTER TABLE queue ADD COLUMN ran INTEGER DEFAULT 0')
            if 'saved' not in {row['name'] for row in db.execute('PRAGMA table_info(queue)')}:
                # 手元に残した写しの場所。
                db.execute("ALTER TABLE queue ADD COLUMN saved TEXT DEFAULT ''")
            db.execute('CREATE INDEX IF NOT EXISTS by_ticket ON queue(session,ticket)')

    @contextlib.contextmanager
    def conn(self):
        with contextlib.closing(sqlite3.connect(str(self.db), timeout=5)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def rows(self, history=False, keep=()):
        """待っている曲(history なら履歴)。keep の番号の曲は、演奏していても一緒に返す。"""
        keep = [int(n) for n in keep]
        order = 'played DESC, no DESC' if history else 'priority, no'
        cond = 'played > 0' if history else (
            'played = 0 OR no IN (%s)' % ','.join(map(str, keep)))
        with self.conn() as db:
            return [dict(r) for r in db.execute(
                "SELECT queue.*, strftime('%Y/%m/%d %H:%M', stamp,'unixepoch','localtime') received "
                "FROM queue LEFT JOIN submissions ON submissions.id=queue.folder WHERE "
                + cond + ' ORDER BY ' + order + ' LIMIT %d' % (300 + len(keep)))]

    def path(self, row):
        if not ID.fullmatch(row['folder']):
            raise ValueError('保存先を確認できません。')
        base = self.folders / row['folder']
        target = (base / row['file']).resolve()
        if (base.resolve() != base or base not in target.parents or
                target.suffix.lower() != '.tja' or not target.is_file()):
            raise ValueError('譜面を開けません。保存先を確認してください。')
        return target

    def save(self, row, where):
        """譜面と音源を where/曲名/ へ写し、TJA の場所を返す。受け取った物はそのまま。

        名前は曲名にそろえる。同じ名前のフォルダがあれば _2 を付ける。"""
        from neotja import chart_pack
        src = self.path(row)
        lines = src.read_text('utf-8-sig').split('\n')
        audio = src.parent / lines[0][5:].strip()       # 1行目は必ず WAVE(request_unpack)
        if not lines[0].startswith('WAVE:') or audio.parent != src.parent:
            raise ValueError('譜面を開けません。')
        name = chart_pack.safe_name(row['title'])
        work = Path(tempfile.mkdtemp(dir=str(where), prefix='.neotja_'))
        try:
            lines[0] = 'WAVE:' + name + audio.suffix
            shutil.copyfile(audio, work / (name + audio.suffix))
            chart_pack._write_tja(work / (name + '.tja'), '\r\n'.join(lines))
            for n in range(1, 1000):
                dest = Path(where) / (name + ('' if n == 1 else '_%d' % n))
                if not os.path.lexists(dest):
                    work.rename(dest)
                    break
            else:
                raise OSError(name)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise
        out = dest / (name + '.tja')
        with self.conn() as db:
            db.execute('UPDATE queue SET saved=? WHERE no=?', (str(out), row['no']))
        return out

    def change(self, no, action):
        with self.conn() as db:
            if action == 'done':
                db.execute('UPDATE queue SET played=? WHERE no=? AND played=0',
                           (int(time.time()*1000), no))
            elif action == 'ran':
                db.execute('UPDATE queue SET played=?,ran=1 WHERE no=? AND played=0',
                           (int(time.time()*1000), no))
            elif action == 'undo':
                db.execute('UPDATE queue SET played=0,ran=0 WHERE no=?', (no,))
            elif action == 'restore':
                db.execute('UPDATE queue SET played=0,priority=0,ran=0 WHERE no=?', (no,))
            elif action == 'later':
                db.execute('UPDATE queue SET priority=(SELECT COALESCE(MAX(priority),0)+1 FROM queue) WHERE no=?', (no,))
            else:
                raise ValueError(action)

    def receive(self, archive, uid, name, cancel, session=None, comment=''):
        if not ID.fullmatch(uid):
            raise Rejected('送信番号が無効です。')
        dest = self.folders / uid
        with self.gate:
            with self.conn() as db:
                existing = db.execute('SELECT first_no,total FROM submissions WHERE id=?',(uid,)).fetchone()
                if existing:
                    return tuple(existing)
                if db.execute('SELECT count(*) FROM queue WHERE played=0').fetchone()[0] >= MAX_WAITING:
                    raise Rejected('受付が満員です。時間をおいてお試しください。')
            if cancel.is_set():
                raise Rejected('受付が終了しました。')
            if shutil.disk_usage(str(self.root)).free < 512 * 1024**2:
                raise Rejected('保存先の空き容量が不足しています。配信者にお知らせください。')
            with tempfile.TemporaryDirectory(dir=self.root, prefix='.check-') as scratch:
                work = Path(scratch) / 'files'
                try:
                    songs = unpack(Path(archive), work)
                except ValueError as err:
                    raise Rejected(str(err)) from None
                if not songs:
                    raise Rejected('譜面が見つかりません。')
                size = sum(p.stat().st_size for p in work.rglob('*') if p.is_file())
                moved = False
                try:
                    with self.conn() as db:
                        db.execute('BEGIN IMMEDIATE')
                        existing = db.execute('SELECT first_no,total FROM submissions WHERE id=?',(uid,)).fetchone()
                        if existing:
                            return tuple(existing)
                        if db.execute('SELECT COALESCE(SUM(bytes),0) FROM submissions').fetchone()[0] + size > CAPACITY:
                            raise Rejected('受付の保存容量がいっぱいです。配信者にお知らせください。')
                        if db.execute('SELECT count(*) FROM queue WHERE played=0').fetchone()[0] + len(songs) > MAX_WAITING:
                            raise Rejected('受付が満員です。')
                        if cancel.is_set():
                            raise Rejected('受付が終了しました。')
                        if dest.exists():
                            raise Rejected('もう一度ファイルを選び直してください。')
                        work.rename(dest)
                        moved = True
                        now = int(time.time())
                        if session is None:
                            session = 'local'
                        first = db.execute('SELECT COALESCE(MAX(ticket),0)+1 FROM queue WHERE session=?',
                                           (session,)).fetchone()[0]
                        for i, song in enumerate(songs):
                            title = NAME.sub('', song['title'])[:200].strip() or '無題'
                            db.execute('INSERT INTO queue(session,folder,file,title,sender,ticket,comment) VALUES (?,?,?,?,?,?,?)',
                                       (session,uid,song['path'],title,name,first+i,comment))
                        db.execute('INSERT INTO submissions VALUES (?,?,?,?,?)',(uid,size,now,first,len(songs)))
                        if cancel.is_set():
                            raise Rejected('受付が終了しました。')
                except Exception:
                    if moved:
                        shutil.rmtree(dest,ignore_errors=True)
                    raise
                return first,len(songs)

    def cleanable(self, protected=()):
        """片付けると消える (曲の数, 容量)。同じ ZIP に待っている曲があれば残す。"""
        with self.conn() as db:
            got = [tuple(r) for r in db.execute(
                'SELECT folder, count(*), (SELECT bytes FROM submissions WHERE id=folder) '
                'FROM queue GROUP BY folder HAVING MIN(played)>0')]
        got = [g for g in got if g[0] not in protected]
        return sum(g[1] for g in got), sum(g[2] or 0 for g in got)

    def clean(self, protected=()):
        """Only remove completed request folders with no waiting/active chart."""
        with self.gate, self.conn() as db:
            db.execute('BEGIN IMMEDIATE')
            uids = [r[0] for r in db.execute('SELECT folder FROM queue GROUP BY folder HAVING MIN(played)>0')]
            removed = 0
            for uid in uids:
                if uid in protected or not ID.fullmatch(uid):
                    continue
                path = self.folders / uid
                if path.exists():
                    if path.resolve()!=path or self.root not in path.resolve().parents:
                        continue
                    # Never recurse into arbitrary directories, junctions or new user files.
                    names = list(path.iterdir())
                    if not all(f.is_file() and f.resolve()==f and
                               re.fullmatch(r'(?:chart|audio)[0-9]+\.[a-z0-9]{2,5}',f.name) for f in names):
                        continue
                    # 使っているファイルがあれば改名で失敗する。途中まで消さない。
                    gone = self.root / ('.clean-' + uid)
                    try:
                        path.rename(gone)
                    except OSError:
                        continue
                    shutil.rmtree(gone, ignore_errors=True)
                db.execute('DELETE FROM submissions WHERE id=?',(uid,))
                removed += db.execute('DELETE FROM queue WHERE folder=?',(uid,)).rowcount
            return removed


class Http(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=False
    request_queue_size=10

    def __init__(self,*args,**kwargs):
        self.stopping=threading.Event()
        self.idle=threading.Condition()
        self.active=set()
        super().__init__(*args,**kwargs)

    def process_request(self, request, addr):
        with self.idle:
            reject = self.stopping.is_set() or len(self.active) >= MAX_ACTIVE
            if not reject:
                self.active.add(request)
        if reject:
            self.shutdown_request(request)
            return
        try:
            request.settimeout(18)
            super().process_request(request,addr)
        except Exception:
            self.release_client(request)
            raise

    def release_client(self,request):
        with self.idle:
            self.active.discard(request)
            self.idle.notify_all()

    def process_request_thread(self, request, addr):
        try:super().process_request_thread(request,addr)
        finally:self.release_client(request)

    def cancel_clients(self):
        # Closing the listener alone leaves upload threads blocked in read().
        # Socket lifetime is still owned by the corresponding HTTP handler.
        with self.idle:
            self.stopping.set()
            pending=tuple(self.active)
        with self.order:
            self.order.notify_all()
        for request in pending:
            with contextlib.suppress(OSError):
                request.shutdown(socket.SHUT_RDWR)

    def handle_error(self, request, client_address):
        pass


class _Inbound(io.RawIOBase):
    """Wake even on Windows, where shutdown(SHUT_RDWR) may not wake recv."""
    def __init__(self, connection, stopping):
        super().__init__()
        self.connection=connection
        self.stopping=stopping
        self.deadline=time.monotonic()+18

    def readable(self):
        return True

    def readinto(self, view):
        deadline=min(self.deadline,time.monotonic()+18)
        while not self.stopping.is_set():
            if time.monotonic()>=deadline:
                raise socket.timeout('request timeout')
            try:
                return self.connection.recv_into(view)
            except socket.timeout:
                continue
        return 0


class Handler(BaseHTTPRequestHandler):
    server_version='NeoTJA'
    sys_version=''

    def setup(self):
        super().setup()
        self.rfile.close()
        self.connection.settimeout(.04)
        self.reader=_Inbound(self.connection,self.server.stopping)
        self.rfile=io.BufferedReader(self.reader)

    def log_message(self,*args):
        pass

    def respond(self, code, value):
        if self.server.stopping.is_set():
            self.close_connection=True
            return
        self.connection.settimeout(18)
        raw = isinstance(value,bytes)
        body = value if raw else json.dumps(value,ensure_ascii=False).encode('utf8')
        self.send_response(code)
        self.send_header('Content-Type',('text/html' if raw else 'application/json')+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Connection','close')
        self.end_headers()
        if self.command!='HEAD': self.wfile.write(body)
        self.close_connection=True

    def allowed(self, suffix):
        box = self.server
        return (not box.stopping.is_set() and self.path == box.route + suffix
                and self.headers.get('Host','').lower() in box.hosts)

    def do_GET(self):
        if self.allowed(''):self.respond(200,PAGE.read_bytes())
        else:self.respond(404,{'error':'受付リンクを確認してください。'})
    do_HEAD=do_GET

    def do_POST(self):
        from urllib.parse import unquote
        s = self.server
        if not self.allowed('submit'):
            return self.respond(404,{'error':'受付が終了したか、リンクが違います。'})
        host=self.headers.get('Host','').lower()
        origin=self.headers.get('Origin','')
        if origin and origin!=('http://' if host==s.local else 'https://')+host:
            return self.respond(403,{'error':'受付ページから送信してください。'})
        if (self.headers.get_content_type()!='application/zip' or
                len(self.headers.get_all('Content-Length',[])) != 1 or
                self.headers.get('Transfer-Encoding')):
            return self.respond(400,{'error':'ZIPを選んで再送してください。'})
        length=self.headers.get('Content-Length','')
        if not re.fullmatch('[0-9]{1,9}',length) or not 0<int(length)<=MAX_ZIP:
            return self.respond(413,{'error':'50 MB以内のZIPを選んでください。'})
        uid=self.headers.get('X-Request-ID','')
        if not ID.fullmatch(uid):
            return self.respond(400,{'error':'ページを開き直してください。'})
        sender=NAME.sub('',unquote(self.headers.get('X-Display-Name','')[:512])).strip()[:32] or '匿名'
        comment=' '.join(NAME.sub(' ',unquote(self.headers.get('X-Comment','')[:1024])).split())[:60]
        now=time.monotonic()
        self.reader.deadline=now+150
        with s.limits:
            s.attempts=[t for t in s.attempts if now-t<60]
            limited=len(s.attempts)>=35
            full=s.accepted>=MAX_FILES_PER_SESSION and uid not in s.seen
            if not limited and not full:
                s.attempts.append(now)
        if limited:
            return self.respond(429,{'error':'送信が集中しています。1分ほど待ってお試しください。'})
        if full:
            return self.respond(429,{'error':'今回の受付は上限に達しました。'})
        try:
            with tempfile.NamedTemporaryFile(suffix='.zip',dir=s.store.root,delete=False) as tmp:
                tmpname=Path(tmp.name)
                try:
                    left=int(length)
                    while left:
                        if s.stopping.is_set() or time.monotonic()>=self.reader.deadline:
                            raise Rejected('送信時間を超えたか、受付が終了しました。')
                        part=self.rfile.read1(min(left,65536))
                        if not part: raise Rejected('送信が途中で止まりました。')
                        left-=len(part)
                        tmp.write(part)
                    tmp.close()
                    # Reserve a place immediately on receipt, not after a possibly slow unzip.
                    with s.order:
                        ticket=s.issued
                        s.issued+=1
                        s.order.wait_for(lambda: ticket==s.turn or s.stopping.is_set())
                        if s.stopping.is_set():
                            return
                    try:
                        # A parallel upload may have taken the last available
                        # place since the preliminary check. Retries keep their ID.
                        with s.limits:
                            full=s.accepted>=MAX_FILES_PER_SESSION and uid not in s.seen
                        if not full:
                            first,total=s.store.receive(tmpname,uid,sender,s.stopping,s.session,comment)
                            with s.limits:
                                if uid not in s.seen:
                                    s.seen.add(uid)
                                    s.accepted+=1
                    finally:
                        with s.order:
                            s.turn+=1
                            s.order.notify_all()
                finally:
                    try:tmp.close()
                    finally:tmpname.unlink(missing_ok=True)
            if full:
                return self.respond(429,{'error':'今回の受付は上限に達しました。'})
            if not s.stopping.is_set():
                try:s.notify()
                except Exception:pass
            self.respond(200,{'first':first,'total':total})
        except Rejected as err:
            self.respond(422,{'error':str(err)})
        except (OSError,sqlite3.Error):
            self.respond(503,{'error':'処理できませんでした。少し待って再送してください。'})
        except Exception:
            self.respond(400,{'error':'ZIPの内容を読み取れませんでした。'})


class Receiver:
    def __init__(self,store,notify):
        http = self.http = Http(('127.0.0.1',0),Handler)
        self.port = http.server_port
        self.session = http.session = secrets.token_hex(16)
        self.route = http.route = '/r/'+secrets.token_urlsafe(24)+'/'
        http.local='127.0.0.1:%d'%self.port
        http.hosts={http.local}
        http.store, http.notify=store, notify
        http.order=threading.Condition()
        http.issued=http.turn=http.accepted=0
        http.limits=threading.Lock()
        http.attempts=[]
        http.seen=set()
        self.thread=threading.Thread(target=self._run,daemon=True)
        self.thread.start()

    def expose(self, origin):
        if not re.fullmatch(r'https://[a-z0-9-]{1,90}\.trycloudflare\.com',origin):
            raise ValueError('受付URLを確認できませんでした。')
        self.http.hosts.add(origin[8:])
        return origin+self.route

    def _run(self):
        try:self.http.serve_forever(poll_interval=.04)
        finally:self.http.server_close()

    def stop(self):
        if not self.http.stopping.is_set():
            self.http.cancel_clients()
            self.http.shutdown()
            self.thread.join(.05)
            # Let the interrupted handlers unlink partial ZIPs, without
            # making the UI wait for disk I/O if an import was underway.
            with self.http.idle:
                self.http.idle.wait_for(lambda: not self.http.active, timeout=.12)
