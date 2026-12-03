"""Chat-scoped response images, desktop preview attachments and portable report snapshots."""
import base64
import binascii
from contextlib import closing
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
import re
import sqlite3

from report_assets import pack_report
from urllib.parse import urlsplit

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


class ResponseAssets:
    def __init__(self, store, history):
        self.store=Path(store)
        self.history=history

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
                    # A recorded screenshot alone is browser activity, not a response asset.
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
                        if part.get('type')=='localImage':return (*read_attached_raster(part.get('path')), Path(part['path']).name)
                        if part.get('type')=='image':return (*photo(part.get('image_url') or part.get('url')), None)
        raise KeyError('Response unavailable')
