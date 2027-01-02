"""配信リクエストの ZIP の検査と取り出し(ゆぅさんのプラグインが元)。

Import one viewer ZIP into a *new*, private queue directory.

No member names become filesystem paths. Resolve each chart's audio in a
virtual ZIP directory, then write flat generated names and a local WAVE line.
The archive and target parent belong to the caller.
"""
import os
from pathlib import Path
import re
import stat
import struct
import tempfile
import time
import unicodedata
import zipfile
import zlib

from neotja import malody


MAX_ZIP = 50 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
MAX_TJA = 2 * 1024 * 1024
MAX_FILES = 256
MAX_CHARTS = 32
AUDIO = ('.ogg',)
# Common non-playing material is never written out.
_SKIPPED = ('.txt', '.md', '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif',
            '.ini', '.def', '.bak', '.db', '.ds_store', '.lrc', '.json',
            '.wav', '.mp3', '.m4a', '.flac', '.aac', '.opus')
_DEVICE = re.compile(r'^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)$', re.I)
_UNSAFE = re.compile(r'[<>:"|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
_WAVE = re.compile(r'^#?WAVE\s*:(.*)$', re.I)
_OPTIONAL_MEDIA = re.compile(
    r'^#?(?:BGMOVIE|BGPREVIEW|BGIMAGE|BGVIDEO|PREIMAGE|PREMOVIE|PREVIEW|'
    r'JACKET|LYRICFILE|BACKGROUND|STAGEFILE|BANNER|SONGIMAGE|BGFILENAME)', re.I)
_UNSUPPORTED = re.compile(r'^#?(?:INCLUDE|NEXTSONG|LOADSONG|SCRIPT|EXEC|LUA)', re.I)
_TITLE = re.compile(r'^TITLE\s*:(.*)$', re.I)
_EOCD = struct.Struct('<4s4H2IH')


def _preflight(f):
    # Bound central-directory allocation *before* ZipFile constructs ZipInfos.
    size = f.seek(0, os.SEEK_END)
    if size > MAX_ZIP:
        raise ValueError('ZIPの上限は50MBです。')
    f.seek(max(0, size - _EOCD.size - 65535))
    tail = f.read()
    i = tail.rfind(b'PK\x05\x06')
    if i < 0 or len(tail) - i < _EOCD.size:
        raise ValueError('ZIPを読み取れません。')
    _, disk, start, count, total, length, offset, comment = _EOCD.unpack_from(tail, i)
    if (disk or start or count != total or not 0 < count <= MAX_FILES or
            length > 512 * 1024 or offset + length != size - len(tail) + i or
            len(tail) - i != _EOCD.size + comment):
        raise ValueError('通常のZIP形式で、フォルダーを含め256件以内にしてください。')
    f.seek(0)
    return total


def _zip_name(info):
    name = info.orig_filename
    if not info.flag_bits & 0x800:
        raw = name.encode('cp437')
        try:
            name = raw.decode('utf-8')
        except UnicodeDecodeError:
            name = raw.decode('cp932')
    return name.replace('\\', '/')


def _parts(name):
    parts = name.replace('\\', '/').split('/')
    result = []
    for part in parts:
        if part == '.':
            continue
        if (not part or part.endswith(('.', ' ')) or len(part) > 255 or
                _UNSAFE.search(part) or _DEVICE.fullmatch(part.split('.', 1)[0].rstrip())):
            raise ValueError('ZIP内の名前や音源の指定に、使用できないパスがあります。')
        result.append(unicodedata.normalize('NFC', part).casefold())
    if not result or len(result) > 32:
        raise ValueError('ZIP内のフォルダー構成を確認してください。')
    return tuple(result)


def _members(z, expected):
    if len(z.filelist) != expected:
        raise ValueError('ZIPの件数を確認できません。')
    total = 0
    seen, files, parents = set(), set(), set()
    audio, charts = {}, []
    for info in z.infolist():
        if info.flag_bits & 0x41 or info.compress_type not in (
                zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError('暗号化なしの通常のZIPで送ってください。')
        name = _zip_name(info)
        directory = name.endswith('/')
        key = _parts(name[:-1] if directory else name)
        mode = stat.S_IFMT(info.external_attr >> 16)
        expected_type = stat.S_IFDIR if directory else stat.S_IFREG
        if (mode not in (0, expected_type) or info.external_attr & 0x400 or
                (directory and info.file_size)):
            raise ValueError('リンクや特殊ファイルを含むZIPは受け付けられません。')
        total += info.file_size
        if total > MAX_TOTAL:
            raise ValueError('展開後の合計が128MBを超えています。')
        dirs = {key[:n] for n in range(1, len(key))}
        if key in seen or files.intersection(dirs) or (not directory and key in parents):
            raise ValueError('ZIP内でファイル名が重複しています。')
        seen.add(key)
        parents.update(dirs)
        if directory:
            continue
        files.add(key)
        ext = key[-1][key[-1].rfind('.'):] if '.' in key[-1] else ''
        if ext not in AUDIO + ('.tja', '.mc') + _SKIPPED:
            raise ValueError('ZIPには .tja と .ogg だけを入れてください。実行ファイルや入れ子のZIPは使えません。')
        if key[0] == '__macosx' or key[-1].startswith('._'):
            continue
        if ext in ('.tja', '.mc'):
            if not 0 < info.file_size <= MAX_TJA or len(charts) >= MAX_CHARTS:
                raise ValueError('譜面は1件2MB以内で、1つのZIPに32譜面までです。')
            charts.append((key, info, name.split('/')[-1][:-len(ext)]))
        elif ext in AUDIO:
            audio[key] = info, ext
    if not charts:
        raise ValueError('ZIPに .tja が入っていません。')
    if not audio:
        raise ValueError('ZIPに .ogg が入っていません。')
    return charts, audio


def _resolve(key, wave, audio):
    folder = key[:-1]
    if wave:
        name = wave.strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1]
        full = folder + _parts(name)
        if full in audio:
            return full
        stem = full[-1].rsplit('.', 1)[0]
        for ext in AUDIO:
            candidate = full[:-1] + (stem + ext,)
            if candidate in audio:
                return candidate
    else:
        local = [p for p in audio if p[:-1] == folder]
        if len(local) == 1:
            return local[0]
        matching = [p for p in local if p[-1].rsplit('.', 1)[0] == key[-1][:-4]]
        if len(matching) == 1:
            return matching[0]
    raise ValueError('TJAのWAVEと音源のファイル名やフォルダーが一致しません。')


def _malody(z, charts, audio):
    """Malody の .mc を TJA にする。[(本文の行, 音源, 曲名)]。

    同じ曲の難易度ちがいは1つの TJA にまとめる。"""
    made, found = [], False
    for key, info, _ in charts:
        text = z.read(info).decode('utf-8-sig')
        # 桁の多すぎる数は、計算が終わらなくなるので読まない
        if re.search(r'\d{25}|[eE]\+?\d{3}', text):
            raise ValueError('.mcz の譜面を読み取れません。')
        mc = malody.peek(text)
        found = True
        if mc is None:
            continue
        if max(len(mc.data['note']), 4 * len(mc.data['time']),
               4 * len(mc.data.get('effect') or ())) > 20000:
            raise ValueError('.mcz の譜面が大きすぎます。')
        local = [p for p in audio if p[:-1] == key[:-1]]
        want = mc.sound.replace('\\', '/').rpartition('/')[2]
        want = unicodedata.normalize('NFC', want).casefold()
        song = next((p for p in local if p[-1] == want),
                    local[0] if len(local) == 1 else None)
        if song is None:
            raise ValueError('.mcz に音源(.ogg)が入っていません。')
        try:
            body = [s for s in malody.convert(mc, '').split('\n')
                    if not s.startswith('WAVE:')]
        except (ValueError, TypeError, AttributeError, ArithmeticError):
            raise ValueError('.mcz の譜面を変換できませんでした。') from None
        at = next(i for i, s in enumerate(body) if s.startswith('COURSE:'))
        head, course = body[:at], body[at]
        for one in made:
            if one[:2] == [song, head] and course not in one[2]:
                one[2].extend(body[at:])
                break
        else:
            same = any(one[0] == song and one[3] == mc.title for one in made)
            made.append([song, head, body[at:], mc.title, mc.version if same else ''])
    if found and not made:
        raise ValueError('.mcz に太鼓の譜面が入っていません。')
    out = []
    for song, head, body, title, version in made:
        if version:             # 1つにまとめられない同じ曲は、名前で分かるように
            title += ' ' + version
            head = ['TITLE:' + title] + head[1:]
        title = ''.join(c for c in title if c.isprintable()).strip()
        out.append((head + body, song, title[:160] or '無題'))
    return out


def _chart(raw, default):
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp932')
    if '\0' in text or text.startswith(('PK\x03\x04', 'MZ\x90')):
        raise ValueError('TJAはUTF-8またはShift JISのテキストにしてください。')
    body = []
    title, wave = '', None
    active, complete = False, False
    until = time.perf_counter() + .002
    for line in text.splitlines():
        if time.perf_counter() > until:     # 演奏中でも画面を止めないよう、ときどき譲る
            time.sleep(.001)
            until = time.perf_counter() + .002
        command = line.lstrip('\ufeff \t\u3000').strip()
        if not command or command[0] in '0123456789,':      # 音符の行
            body.append(line)
            continue
        if _UNSUPPORTED.match(command):
            raise ValueError('外部ファイルの読込命令や段位を含む譜面は使えません。')
        if _OPTIONAL_MEDIA.match(command):
            continue
        m = _WAVE.match(command)
        if m:
            name = m[1].strip()
            marker = name.find('//')
            if marker > 0 and name[marker - 1].isspace():
                name = name[:marker].rstrip()
            if wave is not None and wave != name:
                raise ValueError('1つのTJAに複数のWAVEが指定されています。')
            wave = name
            continue
        m = _TITLE.match(command)
        if m and not title:
            title = m[1].strip()
        bare = command.partition('//')[0].strip()
        if re.fullmatch(r'#START(?:\s+P[12])?', bare, re.I):
            if active:
                raise ValueError('TJAの #START が重複しています。')
            active = True
        elif bare.upper() == '#END':
            if not active:
                raise ValueError('TJAの #START と #END を確認してください。')
            complete, active = True, False
        body.append(line)
    if not complete or active:
        raise ValueError('TJAの #START と #END を確認してください。')
    display = ''.join(c for c in (title or default) if c.isprintable()).strip()
    return body, wave, display[:160] or '無題'


def _audio_header(buf, ext):
    return buf.startswith(b'OggS\x00')


def _copy_audio(z, info, ext, dest):
    with z.open(info) as src, dest.open('xb') as out:
        size = 0
        while True:
            chunk = src.read(128 * 1024)
            if not chunk:
                break
            if size == 0 and not _audio_header(chunk, ext):
                raise ValueError('音源の拡張子とファイル形式が一致しません。')
            size += len(chunk)
            if size > info.file_size:
                raise ValueError('音源サイズがZIPの記録と一致しません。')
            out.write(chunk)
        if size != info.file_size or size < 16:
            raise ValueError('音源が空か、破損しています。')


def _import(z, stage, expected):
    charts, audio = _members(z, expected)
    queue, tracks = [], {}
    ready = []
    for key, info, stem in charts:
        if key[-1].endswith('.tja'):
            body, wave, title = _chart(z.read(info), stem)
            ready.append((body, _resolve(key, wave, audio), title))
    ready += _malody(z, [c for c in charts if c[0][-1].endswith('.mc')], audio)
    for body, song, title in ready:
        if song not in tracks:
            entry, ext = audio[song]
            name = 'audio%02d%s' % (len(tracks) + 1, ext)
            _copy_audio(z, entry, ext, stage / name)
            tracks[song] = name
        path = 'chart%02d.tja' % (len(queue) + 1)
        content = 'WAVE:' + tracks[song] + '\n' + '\n'.join(body) + '\n'
        (stage / path).write_bytes(content.encode('utf-8-sig'))
        queue.append({'path': path, 'title': title})
    return queue


def unpack(archive: Path, target: Path) -> list:
    """Return charts in central-directory order. All files appear atomically."""
    target = Path(target)
    if os.path.lexists(target):
        raise ValueError('この保存先はすでに使用されています。')
    try:
        with Path(archive).open('rb') as f:
            expected = _preflight(f)
            with zipfile.ZipFile(f) as z, tempfile.TemporaryDirectory(
                    dir=str(target.parent), prefix='.incoming-') as tmp:
                stage = Path(tmp) / 'charts'
                stage.mkdir()
                queue = _import(z, stage, expected)
                if os.path.lexists(target):
                    raise ValueError('この保存先はすでに使用されています。')
                stage.rename(target)
                return queue
    except UnicodeError as exc:
        raise ValueError('文字コードを読み取れません。UTF-8かShift JISで保存してください。') from exc
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError,
            RuntimeError, EOFError, struct.error, zlib.error, OverflowError) as exc:
        raise ValueError('ZIPを読み取れません。再圧縮してから送ってください。') from exc
