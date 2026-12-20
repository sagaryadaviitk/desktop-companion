"""Chat-scoped response images, desktop preview attachments and portable report snapshots."""
import base64
import binascii
from contextlib import closing, contextmanager, ExitStack
import hashlib
import json
import os
import stat
import tempfile
import threading
from pathlib import Path
import re
import sqlite3

from report_assets import pack_report
from read_cache import ReadCache
from urllib.parse import urlsplit, unquote

ID = re.compile(r'[a-zA-Z0-9_-]{1,100}')
MAX_BYTES = 32 * 1024 * 1024
MIME = {'.html':'text/html', '.pdf':'application/pdf', '.svg':'image/svg+xml', '.png':'image/png', '.jpg':'image/jpeg',
        '.jpeg':'image/jpeg', '.gif':'image/gif', '.webp':'image/webp', '.txt':'text/plain',
        '.mp4':'video/mp4', '.webm':'video/webm', '.mp3':'audio/mpeg', '.wav':'audio/wav',
        '.csv':'text/csv', '.md':'text/plain', '.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        '.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        '.pptx':'application/vnd.openxmlformats-officedocument.presentationml.presentation', '.zip':'application/zip'}


def media_kind(mime):
    major=mime.split('/')[0]
    return major if major in ('image','audio','video') else 'file'


def photo(data):
    if not isinstance(data,str) or len(data)>MAX_BYTES*4//3+100:
        raise KeyError('Image unavailable')
    if data.startswith('data:'):
        header, _, data=data.partition(',')
        if header not in ('data:image/png;base64','data:image/jpeg;base64','data:image/webp;base64','data:image/gif;base64'):
            raise KeyError('Unsupported image')
    try:
        raw=base64.b64decode(data,validate=True)
    except (ValueError,binascii.Error) as error:
        raise KeyError('Image unavailable') from error
    return raster(raw)


def raster(raw):
    for prefix,mime in [(b'\x89PNG\r\n\x1a\n','image/png'),(b'\xff\xd8\xff','image/jpeg'),(b'GIF87a','image/gif'),(b'GIF89a','image/gif')]:
        if raw.startswith(prefix):return raw,mime
    if raw[:4]==b'RIFF' and raw[8:12]==b'WEBP':return raw,'image/webp'
    raise KeyError('Unsupported image')


def attached_raster_path(value):
    """Paths come from an indexed user attachment, never from the requested URL."""
    if not isinstance(value,str):return None
    path=Path(value)
    if not path.is_absolute() or '..' in path.parts or path.suffix.lower() not in ('.png','.jpg','.jpeg','.webp','.gif'):return None
    temporary=Path(tempfile.gettempdir())
    for root in (Path.home(),temporary,temporary.resolve()):
        if path.is_relative_to(root):
            parts=path.relative_to(root).parts
            if parts and not any(part.startswith('.') for part in parts):return root,parts
    return None


def read_attached_raster(value):
    location=attached_raster_path(value)
    if not location:raise KeyError('Image unavailable')
    root,parts=location
    fd=os.open(root.resolve(),os.O_RDONLY|os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
        with os.fdopen(os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb') as stream:
            info=os.fstat(stream.fileno())
            if info.st_uid!=os.getuid() or not stat.S_ISREG(info.st_mode) or info.st_size>MAX_BYTES:raise KeyError('Image unavailable')
            data=stream.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:raise KeyError('Image too large')
            return raster(data)
    finally:os.close(fd)


# A local opt-in lists output folders. Never take a filesystem path from HTTP.
PROJECT_TYPES = {**MIME, '.m4a':'audio/mp4', '.mov':'video/quicktime',
                 '.aac':'audio/aac', '.ogg':'audio/ogg', '.flac':'audio/flac',
                 '.avif':'image/avif', '.vtt':'text/vtt', '.srt':'text/plain',
                 '.json':'text/plain', '.jsonl':'text/plain', '.py':'text/plain',
                 '.blend':'application/octet-stream'}
LINK = re.compile(r'(?<!\\)!?\[[^\[\]\n]*\]\((<[^<>\n]+>|(?:[^()\n]|\([^()\n]*\))+)\)|:codex-file-citation\{[^}\n]*?path="([^"\n]+)"')
PRIVATE_NAME = re.compile(r'(?i)(?:^|[-_. ])(?:secrets?|credentials?|passwords?|token[s]?|auth|api[-_]?keys?|cookies?|config\.local|private[-_]?keys?)(?:$|[-_. ])')


def project_targets(text):
    fence = None
    for line in text.splitlines():
        delimiter = re.match(r'^ {0,3}(`{3,}|~{3,})',line)
        if delimiter:
            marker = delimiter[1]
            if not fence:
                fence = marker
            elif marker.startswith(fence) and not line[delimiter.end():].strip():
                fence = None
            continue
        if fence or ('](' not in line and ':codex-file-citation' not in line):
            continue
        for match in LINK.finditer(re.sub(r'`[^`]*`', ' ',line)):
            target = (match[1] or match[2]).strip().removeprefix('<').removesuffix('>').strip()
            if len(target)>4096 or target.startswith(('/api/', '//')):
                continue
            try:
                url = urlsplit(target)
                if url.scheme not in ('','file') or url.netloc not in ('','localhost') or url.query:
                    continue
                path = Path(re.sub(r':\d+(?::\d+)?$', '', unquote(url.path, errors='strict')))
            except ValueError:
                continue
            if path.suffix.lower() in PROJECT_TYPES and '..' not in path.parts and '\x00' not in str(path):
                yield target, path


def check_project_path(root, path):
    parts = path.relative_to(root).parts
    if not parts or any(p.startswith('.') or PRIVATE_NAME.search(p) for p in parts):
        raise KeyError('Private path')


def check_output(info):
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise KeyError('Not an output file')
    return info


def project_metadata(root, path, directories):
    # Listing a conversation must never open cloud files or request directory
    # contents. These checks are hints only. The stream independently verifies
    # the entire path and compares the opened descriptor to this version.
    check_project_path(root, path)
    for directory in reversed(path.parents):
        if directory not in directories:
            directories[directory] = stat.S_ISDIR(directory.lstat().st_mode)
        if not directories[directory]:
            raise KeyError('Invalid directory')
    return check_output(path.lstat())


@contextmanager
def project_stream(root, path):
    """Open below an approved root without following links, even during a rename."""
    check_project_path(root, path)
    flags = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY
    if hasattr(os, 'O_NOFOLLOW_ANY'):
        # macOS can check every component without opening parent directories.
        with os.fdopen(os.open(path, os.O_NONBLOCK | os.O_RDONLY | os.O_NOFOLLOW_ANY),'rb') as stream:
            yield stream, check_output(os.fstat(stream.fileno()))
        return
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in path.parts[1:-1]:
            child = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(os.open(path.name, flags, dir_fd=fd),'rb') as stream:
            yield stream, check_output(os.fstat(stream.fileno()))
    finally:
        os.close(fd)


def cloud_only(info):
    return bool(getattr(info,'st_flags',0) & getattr(stat,'SF_DATALESS',0))


def project_version(thread, path, info):
    key = (thread,str(path),info.st_dev,info.st_ino,info.st_mtime_ns,info.st_size)
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


CLIPBOARD_NAME = re.compile(r'codex-clipboard-[0-9a-f-]{36}\.png')
CLIPBOARD_RECORD_LIMIT = 8 * 1024 * 1024


def clipboard_offsets(stream, size, archived):
    """Keep only offsets of potential attachments. Never cache image bytes or message text."""
    offsets = []
    # Older archives may have no other surviving copy. Bound both scanning and peak memory.
    head = min(size, (224 if archived else 40) * 1024 * 1024)
    tail = max(head, size - 40 * 1024 * 1024)
    for start, end in ((0, head), (tail, size)):
        if start == end:
            continue
        stream.seek(max(0, start - 1))
        complete = not start or stream.read(1) == b'\n'
        while stream.tell() < end:
            offset = stream.tell()
            line = stream.readline(min(end-offset, CLIPBOARD_RECORD_LIMIT))
            if not line:
                break
            if complete and line.endswith(b'\n') and b'codex-clipboard-' in line and b'"input_image"' in line:
                offsets.append((offset, len(line)))
            complete = line.endswith(b'\n')
    return offsets[-512:]


def clipboard_image(line, turn, path):
    record = json.loads(line)
    if not isinstance(record,dict) or record.get('type')!='response_item':
        return None
    msg = record.get('payload')
    if not isinstance(msg,dict) or msg.get('type')!='message' or msg.get('role')!='user':
        return None
    meta = msg.get('internal_chat_message_metadata_passthrough')
    if not isinstance(meta,dict) or meta.get('turn_id')!=turn:
        return None
    parts = msg.get('content')
    if not isinstance(parts,list) or not all(isinstance(part,dict) for part in parts):
        return None
    marker = re.compile(r'<image name=\[Image #\d+\] path="'+re.escape(path)+r'">')
    for before, image, after in zip(parts, parts[1:], parts[2:]):
        if (before.get('type')=='input_text' and marker.fullmatch(str(before.get('text')))
                and image.get('type')=='input_image' and after.get('type')=='input_text'
                and after.get('text')=='</image>'):
            return photo(image.get('image_url'))
    return None


class ResponseAssets:
    def __init__(self, store, history):
        self.store=Path(store)
        self.history=history
        self.cloud_reads = threading.BoundedSemaphore(2)
        self.clipboard_index = ReadCache(capacity=8)
        self.clipboard_reads = threading.BoundedSemaphore(2)

    def archived_input(self, thread, ident, value, path):
        """Recover an expired clipboard attachment only from its own native user turn."""
        if not CLIPBOARD_NAME.fullmatch(Path(path).name):
            raise KeyError('Photo unavailable')
        if not self.history.public_text('userMessage',value) and any(
                isinstance(p,dict) and p.get('type')=='text' and str(p.get('text') or '').strip()
                for p in value.get('content',[])):
            raise KeyError('Photo unavailable')
        with closing(sqlite3.connect(self.history.history.as_uri()+'?mode=ro',uri=True)) as db:
            row = db.execute("SELECT turn_id FROM thread_items WHERE thread_id=? AND item_id=? AND item_type='userMessage'",(thread,ident)).fetchone()
        if not row or not row[0]:
            raise KeyError('Photo unavailable')
        turn = row[0]
        with closing(sqlite3.connect(self.history.state.as_uri()+'?mode=ro',uri=True)) as db:
            row = db.execute('SELECT rollout_path FROM threads WHERE id=?',(thread,)).fetchone()
        location = Path(row[0]) if row and isinstance(row[0],str) else Path()
        home = self.history.home
        archived = location.is_relative_to(home/'archived_sessions')
        if (not archived and not location.is_relative_to(home/'sessions')) or not location.name.endswith('-'+thread+'.jsonl'):
            raise KeyError('Photo unavailable')
        with self.clipboard_reads, project_stream(home,location) as (stream,info):
            if cloud_only(info):
                raise KeyError('Photo unavailable')
            header = json.loads(stream.readline(512*1024))
            if (not isinstance(header,dict) or header.get('type')!='session_meta'
                    or not isinstance(header.get('payload'),dict) or header['payload'].get('id')!=thread):
                raise KeyError('Photo unavailable')
            key = (thread,info.st_ino,info.st_size,info.st_mtime_ns)
            offsets = self.clipboard_index.get(key,lambda:clipboard_offsets(stream,info.st_size,archived),ttl=300)
            for offset,length in reversed(offsets):
                stream.seek(offset)
                line = stream.read(length)
                if path.encode() in line and line.endswith(b'\n'):
                    result = clipboard_image(line,turn,path)
                    if result:
                        return result
        raise KeyError('Photo unavailable')

    def output_settings(self):
        settings = self.store.with_name('chat-outputs.json')
        try:
            info = settings.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_size>16384 or info.st_mode & 0o022:
                return {}
            data = json.loads(settings.read_text())
            return data if isinstance(data,dict) else {}
        except (ValueError,OSError):
            return {}

    def output_folders(self):
        try:
            roots = self.output_settings().get('folders')
            if not isinstance(roots, list):
                return ()
            return tuple(p for item in roots if isinstance(item,str) and item
                         for p in [Path(item)] if p.is_absolute() and len(p.parts)>3
                         and '..' not in p.parts and p != Path.home() and '\x00' not in item)
        except (TypeError,ValueError,OSError,RuntimeError):
            return ()

    def project_links(self,thread,messages,cwd,existing):
        roots = self.output_folders()
        if not roots or not ID.fullmatch(thread):
            return []
        aliases = {a for card in existing for a in card.get('aliases',())}
        cards = {}
        directories = {}
        budget=512
        for message in reversed(messages):
            item = message.get('ordinal')
            if message.get('role')!='assistant' or message.get('unindexed') or type(item) is not int or item<0:
                continue
            for target,path in project_targets(message['text']):
                budget-=1
                if budget<0 or len(cards)>=256:
                    return list(cards.values())
                if not path.is_absolute():
                    path = Path(cwd)/path
                if target in aliases or str(path) in aliases:
                    continue
                root = next((r for r in roots if path.is_relative_to(r)),None)
                if not root:
                    continue
                if path in cards:
                    if target not in cards[path]['aliases']:
                        cards[path]['aliases'].append(target)
                    continue
                try:
                    info = project_metadata(root,path,directories)
                    version = project_version(thread,path,info)
                except (KeyError,ValueError,OSError):
                    continue
                cards[path] = dict(name=path.name,kind=media_kind(PROJECT_TYPES[path.suffix.lower()]),
                                   cloud=cloud_only(info),aliases=[target],url=f'/api/response/{thread}/project/{item}_{version}')
        return list(cards.values())

    @contextmanager
    def open_project(self,thread,token):
        item,_,version = token.rpartition('_')
        if not ID.fullmatch(thread) or not re.fullmatch('[0-9]{1,19}',item) or int(item)>2**63-1 or not re.fullmatch('[a-f0-9]{64}',version):
            raise KeyError('Invalid output')
        roots = self.output_folders()
        if not roots:
            raise KeyError('Disabled')
        # Re-establish the exact assistant link from saved history on each GET,
        # including a seek. No client path or user-supplied message is authority.
        with closing(sqlite3.connect(self.history.history.as_uri()+'?mode=ro',uri=True)) as db:
            row = db.execute("SELECT item_json FROM thread_items WHERE thread_id=? AND rollout_ordinal=? AND item_type='agentMessage' AND length(item_json)<?",(thread,int(item),MAX_BYTES)).fetchone()
        if not row:
            raise KeyError('Missing response')
        text = self.history.public_text('agentMessage', json.loads(row[0]))
        with closing(sqlite3.connect(self.history.state.as_uri()+'?mode=ro',uri=True)) as db:
            workspace = db.execute('SELECT cwd FROM threads WHERE id=?',(thread,)).fetchone()
        if not workspace:
            raise KeyError('Missing conversation')
        directories = {}
        for index,(_,path) in enumerate(project_targets(text)):
            if index >= 512:
                break
            if not path.is_absolute():
                path = Path(workspace[0] or '')/path
            root = next((r for r in roots if path.is_relative_to(r)),None)
            if not root:
                continue
            try:
                info = project_metadata(root,path,directories)
                if project_version(thread,path,info)!=version:
                    continue
                with ExitStack() as stack:
                    if cloud_only(info):
                        if not self.cloud_reads.acquire(blocking=False):
                            raise BlockingIOError('Waiting for cloud download')
                        stack.callback(self.cloud_reads.release)
                    stream,info = stack.enter_context(project_stream(root,path))
                    if project_version(thread,path,info)!=version:
                        continue
                    handle = stack.pop_all()
            except BlockingIOError:
                raise
            except (ValueError,OSError,KeyError):
                continue
            with handle:
                yield stream,dict(name=path.name,mime=PROJECT_TYPES[path.suffix.lower()]),info
            return
        raise KeyError('Output changed or removed')

    def publish(self, thread, file, alias=None, *, resources=()):
        if not ID.fullmatch(thread):raise ValueError('Invalid chat.')
        path=Path(file).expanduser().resolve(strict=True)
        mime=MIME.get(path.suffix.lower())
        if not mime or not path.is_file() or path.stat().st_size>MAX_BYTES:
            raise ValueError('Choose a supported response file up to 32 MiB.')
        if alias:
            url=urlsplit(alias)
            if url.scheme not in ('http','https') or url.hostname not in ('localhost','127.0.0.1','::1') or url.username or url.password:
                raise ValueError('The preview alias must be a loopback URL.')
        with path.open('rb') as f: raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError('The response file exceeds 32 MiB.')
        if resources:
            if mime != 'text/html':
                raise ValueError('Only an HTML report can include extra resources.')
            raw = pack_report(raw, path, resources, MAX_BYTES)
        identity=hashlib.sha256((thread+'\0'+str(path)).encode()).hexdigest()
        self.store.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.store)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS responses(thread TEXT,id TEXT,name TEXT,path TEXT,alias TEXT,mime TEXT,body BLOB,PRIMARY KEY(thread,id))')
            db.execute('INSERT OR REPLACE INTO responses VALUES(?,?,?,?,?,?,?)',(thread,identity,path.name,str(path),alias,mime,raw))
        self.store.chmod(0o600)
        return '/api/response/'+thread+'/shared/'+identity

    def output_parts(self, thread, path):
        """Only the desktop's per-chat generated output directories are browsable."""
        parts=path.parts
        if not ID.fullmatch(thread) or not parts or any(p in ('.','..') or p.startswith('.') for p in parts):
            raise KeyError('Invalid output')
        if parts[:2]==('generated_images',thread) and len(parts)>2:return parts
        if (len(parts)>=6 and parts[0]=='visualizations' and parts[4]==thread
                and re.fullmatch(r'[0-9]{4}/[0-9]{2}/[0-9]{2}','/'.join(parts[1:4]))):return parts
        raise KeyError('Output belongs to a different workspace')

    def output_links(self,thread,messages):
        cards={}
        home=self.history.home
        for message in messages:
            if message.get('role')!='assistant':continue
            for match in re.finditer(r'\]\(<([^<>\n]+)>\)|\]\((/[^)\n]+)\)|:codex-file-citation\{[^}]*?path="([^"\n]+)"',message['text']):
                path=Path(next(value for value in match.groups() if value))
                if not path.is_relative_to(home) or path.suffix.lower() not in MIME:continue
                rel=path.relative_to(home)
                try:self.output_parts(thread,rel)
                except KeyError:continue
                token=base64.urlsafe_b64encode(bytes(rel)).decode().rstrip('=')
                if len(token)>1000:continue
                cards[str(path)]=dict(name=path.name,kind=media_kind(MIME[path.suffix.lower()]),
                                      aliases=[str(path)],url='/api/response/'+thread+'/output/'+token)
        return list(cards.values())

    def read_output(self,thread,token):
        try:
            rel=Path(base64.urlsafe_b64decode(token+'='*(-len(token)%4)).decode())
            parts=self.output_parts(thread,rel)
            mime=MIME[rel.suffix.lower()]
        except (ValueError,UnicodeError,KeyError) as error:raise KeyError('Unknown output') from error
        fd=os.open(self.history.home,os.O_RDONLY|os.O_DIRECTORY)
        try:
            for part in parts[:-1]:
                child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                os.close(fd);fd=child
            with os.fdopen(os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb') as stream:
                info=os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_BYTES:raise KeyError('Unsupported output')
                raw=stream.read(MAX_BYTES+1)
                if len(raw)>MAX_BYTES:raise KeyError('Output too large')
                return raw,mime,parts[-1]
        finally:os.close(fd)

    def recorded_previews(self,thread):
        if self.output_settings().get('browser_snapshots') is not True:
            return []
        with closing(sqlite3.connect(self.history.state.as_uri()+'?mode=ro',uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='thread_attachments'").fetchone():
                return []
            rows=db.execute("""SELECT id FROM thread_attachments WHERE thread_id=? AND attachment_type='browser_preview'
                AND json_valid(payload) AND json_extract(payload,'$.screenshotUrl') LIKE 'data:image/%;base64,%'
                ORDER BY created_at DESC LIMIT 40""",(thread,))
            return [dict(name=f'Browser snapshot {index}',kind='snapshot',url=f'/api/response/{thread}/snapshot/{identity}')
                    for index,(identity,) in enumerate(rows,1) if isinstance(identity,str) and ID.fullmatch(identity)]

    def listing(self,thread):
        cards=[]
        if self.store.is_file():
            with closing(sqlite3.connect(self.store.as_uri()+'?mode=ro',uri=True)) as db:
                for identity,name,path,alias,mime in db.execute('SELECT id,name,path,alias,mime FROM responses WHERE thread=? ORDER BY rowid',(thread,)):
                    cards.append(dict(name=name,url='/api/response/'+thread+'/shared/'+identity,kind=media_kind(mime),aliases=[a for a in (path,alias) if a]))
        with closing(sqlite3.connect(self.history.state.as_uri()+'?mode=ro',uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='thread_attachments'").fetchone():return cards
            for kind,link in db.execute("""SELECT attachment_type,json_extract(payload,'$.url') FROM thread_attachments
                    WHERE thread_id=? AND attachment_type IN ('pull_request','browser_preview') AND json_valid(payload)
                    AND json_type(payload,'$.url')='text' ORDER BY created_at DESC LIMIT 80""",(thread,)):
                if not isinstance(link,str) or len(link)>4096:continue
                if kind=='pull_request' and re.fullmatch(r'https://github\.com/[\w.-]+/[\w.-]+/pull/[0-9]+',link):
                    cards.append(dict(name=link.split('github.com/')[1],kind='link',url=link))
                elif kind=='browser_preview':
                    # Recorded images have a separate opt-in and endpoint.
                    try:url=urlsplit(link)
                    except ValueError:continue
                    if any(link in card.get('aliases',[]) or link==card['url'] for card in cards):continue
                    if url.scheme=='https' and url.hostname and not url.username and not url.password and url.hostname not in ('localhost','127.0.0.1','::1'):
                        cards.append(dict(name=url.hostname,kind='link',url=link))
        return cards

    def read(self, thread, kind, ident, index=0):
        return self.response(thread, kind, ident, index)[:2]

    def response(self, thread, kind, ident, index=0):
        if kind=='output' and re.fullmatch(r'[a-zA-Z0-9_-]{1,1000}',ident):
            return self.read_output(thread,ident)
        if not ID.fullmatch(thread) or not ID.fullmatch(ident):raise KeyError('Invalid response')
        if kind=='snapshot' and self.output_settings().get('browser_snapshots') is True:
            with closing(sqlite3.connect(self.history.state.as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute("""SELECT json_extract(payload,'$.screenshotUrl') FROM thread_attachments
                    WHERE thread_id=? AND id=? AND attachment_type='browser_preview' AND json_valid(payload)
                    AND length(payload)<?""",(thread,ident,MAX_BYTES*2)).fetchone()
            if row and isinstance(row[0],str) and row[0].startswith('data:image/'):
                return (*photo(row[0]),None)
        if kind=='queued' and 0<=index<128:
            with closing(sqlite3.connect((self.history.home/'queue_1.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute('SELECT payload_json FROM queued_items WHERE thread_id=? AND id=? AND length(payload_json)<?',
                               (thread,ident,MAX_BYTES*2)).fetchone()
            if row:
                parts=json.loads(row[0])['UserInput']['content']
                if isinstance(parts,list) and index<len(parts) and isinstance(parts[index],dict):
                    part=parts[index]
                    if part.get('type')=='image':
                        return (*photo(part.get('image_url') or part.get('url')),None)
                    if part.get('type')=='localImage':
                        return (*read_attached_raster(part.get('path')),None)
        if kind=='shared' and self.store.is_file():
            with closing(sqlite3.connect(self.store.as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute('SELECT body,mime,name FROM responses WHERE thread=? AND id=?',(thread,ident)).fetchone()
                if row:return row
        elif kind in ('generated','input') and 0<=index<128:
            with closing(sqlite3.connect(self.history.history.as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute('SELECT item_json FROM thread_items WHERE thread_id=? AND item_id=? AND item_type=? AND length(item_json)<?',(thread,ident,'imageGeneration' if kind=='generated' else 'userMessage',MAX_BYTES*2)).fetchone()
                if row:
                    value=json.loads(row[0])
                    if kind=='generated' and value.get('status')=='completed':return (*photo(value.get('result')), None)
                    parts=value.get('content') or []
                    if kind=='input' and 0<=index<len(parts) and isinstance(parts[index],dict):
                        part=parts[index]
                        if part.get('type')=='localImage':
                            path = part.get('path')
                            try:
                                image = read_attached_raster(path)
                            except FileNotFoundError:
                                try:
                                    image = self.archived_input(thread,ident,value,path)
                                except (OSError,sqlite3.Error,ValueError) as error:
                                    raise KeyError('Photo unavailable') from error
                            return (*image,Path(path).name)
                        if part.get('type')=='image':return (*photo(part.get('image_url') or part.get('url')), None)
        raise KeyError('Response unavailable')
