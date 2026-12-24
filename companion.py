#!/usr/bin/env python3
"""Desktop chat bridge with read-only native history."""

import argparse
from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache
import gzip
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import random
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, quote, urlsplit

from access import AccessStore, COOKIE_NAME, DAY_SECONDS, MAX_SESSION_DAYS, PairingError, RemoteSettings
from power import cached_power_state
from inbox import Inbox
from runtime import RpcClient, AccountMonitor, SharedRuntime, RuntimeUnavailable, RpcRejected
from questions import AnswerReceiver, pending_questions, answer_envelope, answer_identity, queued_question_answers, replies as question_replies
from desktop_runtime import DesktopRuntime,DesktopSnapshotTooLarge,EarlierWorkPending,SendNotDispatched,submit_queue,queue_photo_message,photo_queue_supported,QueueNotClaimed,change_queued_message
import permission_bridge
from approval_notice import HistoryNotices
from render_progress import RenderTracker
from approvals import ApprovalChanged, digest as approval_digest
from computer_use import computer_use_snapshot
from read_cache import ReadCache
from response_assets import ResponseAssets, attached_raster_path
from transcript import SessionTail, merge_tail, owner_tail, public_item
from promotions import QueuePromotions
from photos import PhotoStore, PhotoError
from new_chat import CHAT_ID,NewChat,PERSONAL_WORKSPACE,prompt_title
from configuration import load as load_configuration
from system_status import read_record
from media import MediaStore, byte_range


ROOT = Path(__file__).resolve().parent
STATIC_FILES={'/':('index.html','text/html'),'/style.css':('style.css','text/css'),'/theme.css':('theme.css','text/css'),
              **{f'/{name}.js':(f'{name}.js','text/javascript') for name in ('app','markdown','refresh','attachments','updates','new_chat','appearance','startup','status','queue','conversation','shell','approvals')}}
LEGACY_MEDIA_PATHS = ('/media', '/media/')
REPORT_POLICY="sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' data:; style-src 'unsafe-inline' data:; img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
WEB_NAMES=sorted({name for name,_ in STATIC_FILES.values()})


@lru_cache(maxsize=1)
def _web_digest(files):
    digest=hashlib.sha256()
    for path, _, _ in files:
        digest.update(path.name.encode()+path.read_bytes())
    return digest.hexdigest()[:16]


def web_build():
    files=[]
    for name in WEB_NAMES:
        path=ROOT/'web'/name
        info=path.stat()
        files.append((path,info.st_mtime_ns,info.st_size))
    return _web_digest(tuple(files))


THREAD_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----", re.S), "[private key hidden]"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|xox[baprs]-[A-Za-z0-9-]{8,}|xapp-[A-Za-z0-9-]{8,}|gh[pousr]_[A-Za-z0-9]{15,}|github_pat_[A-Za-z0-9_]{15,})\b"), "[credential hidden]"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*[\"']?bearer\s+)[^\s\"'<>]+"), r"\1[hidden]"),
    (re.compile(r"(?i)([\"']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|client[_-]?secret|signing[_-]?secret)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}<>]{8,}"), r"\1[hidden]"),
]


def redact(text):
    text = str(text or "")
    text = re.sub(r"<oai-mem-citation>.*?</oai-mem-citation>", "", text, flags=re.S)
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def visible_user_text(text):
    stripped = text.strip()
    prefix = '<in-app-browser-context source="ambient-ui-state">'
    if stripped.startswith(prefix):
        _, separator, remainder = stripped.partition("</in-app-browser-context>")
        if separator and remainder.lstrip().startswith("## My request:"):
            return remainder.lstrip().removeprefix("## My request:").lstrip()
    if stripped.startswith("<send_user_message_question_reply>") and stripped.endswith("</send_user_message_question_reply>"):
        try:
            value = json.loads(stripped.removeprefix("<send_user_message_question_reply>").removesuffix("</send_user_message_question_reply>"))
            if isinstance(value,list) and all(isinstance(item,dict) and "question" in item and "answer" in item for item in value):
                return "\n\n".join(str(item["question"])+"\n\n"+str(item["answer"]) for item in value)
        except (ValueError,TypeError):
            pass
    if stripped.startswith("<environment_context>") and stripped.endswith("</environment_context>"):
        return ""
    return text


def is_scheduled_input(value):
    """Hide scheduler triggers, preserving human examples and assistant results.

    Rollout messages carry user.heartbeat provenance. Current history projections
    omit it, so legacy rows need the exact envelope and no human client receipt.
    """
    metadata=value.get('internal_chat_message_metadata_passthrough')
    kinds=metadata.get('content_item_kinds') if isinstance(metadata,dict) else None
    if isinstance(kinds,list) and kinds:
        return 'user.heartbeat' in kinds
    if value.get('clientId'):
        return False
    content=value.get('content',[])
    if not isinstance(content,list) or not content or any(not isinstance(part,dict) or part.get('type')!='text' or not isinstance(part.get('text'),str) for part in content):
        return False
    text='\n'.join(part['text'] for part in content).strip()
    return bool(re.fullmatch(
        r'<heartbeat>\s*<automation_id>[A-Za-z0-9][A-Za-z0-9_-]*</automation_id>\s*'
        r'<current_time_iso>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})</current_time_iso>\s*'
        r'<instructions>\s*\S[\s\S]*</instructions>\s*</heartbeat>', text))


def initialize_remote_origin(settings,state,config,now=None):
    """A web-only restart must not revoke a still-running approved tunnel.

    A cold start, changed configuration, stale record, or absent controller still
    clears the origin and requires the tunnel's normal authentication preflight.
    """
    retained=None;now=time.time() if now is None else now
    try:
        runtime_path=Path(state)/'service-runtime.json'
        if runtime_path.is_symlink() or runtime_path.stat().st_size>4096:raise ValueError('Invalid runtime record')
        runtime=json.loads(runtime_path.read_text());record=read_record(state);pid=record.get('controller_pid')
        if config.remote_enabled and settings.origin()=='https://'+config.hostname and type(pid) is int and pid>1 and runtime.get('children',{}).get('tunnel')==pid and 0<=now-record.get('checked_at',0)<=90 and record.get('connections',0)>0:
            os.kill(pid,0)
            retained=settings.origin()
    except (OSError,ValueError,TypeError,AttributeError):pass
    settings.set_origin(retained)
    return retained is not None


@contextmanager
def readonly_db(path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    try:
        yield connection
    finally:
        connection.close()


def needs_history_notice(execution):
    return (execution.get('status') != 'idle' and not execution.get('approval_count')
            and not execution.get('question_count')
            and (execution.get('status') != 'working' or 'approval_count' not in execution))


class History:
    """Version-specific read-only adapter; internal schema changes fail visibly."""

    PATCH_WINDOW = 100
    PATCH_PREVIEW = 24_000

    def __init__(self, home, photos=None,personal_workspaces=None):
        self.home = Path(home).resolve()
        self.state = self.home / "state_5.sqlite"
        self.history = self.home / "thread_history_1.sqlite"
        self.photos = photos
        self.session_tail = SessionTail(self.home)
        self.notices = HistoryNotices(self.home)
        self.renders = RenderTracker()
        self.summary_cache=ReadCache(capacity=1200)
        self.activity_cache=ReadCache(capacity=1200)
        self.changes_cache=ReadCache(capacity=2)
        self.message_pages=ReadCache(capacity=6)
        self.personal_workspaces=[Path(p).resolve() for p in (personal_workspaces if personal_workspaces is not None else [PERSONAL_WORKSPACE,ROOT/'.state/chat-workspace'])]

    def catalog_revision(self,inbox,journal=None):
        # SQLite commits touch either the DB or its WAL/journal. Include receipts
        # so another paired browser's Seen action invalidates the catalog too.
        values=[]
        paths = [self.state, self.history, self.home/'queue_1.sqlite', inbox.path]
        if journal is not None:
            paths.append(journal.path)
        for path in paths:
            for candidate in (path,Path(str(path)+'-wal'),Path(str(path)+'-journal')):
                try:
                    info=candidate.stat();values.append((info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns))
                except FileNotFoundError:values.append(None)
        return hashlib.sha256(json.dumps(values).encode()).hexdigest()

    def render_progress(self, candidates):
        if not candidates:
            return {}
        try:
            with readonly_db(self.state) as state, readonly_db(self.history) as history:
                return self.renders.snapshots(state, history, candidates)
        except (sqlite3.Error, OSError, ValueError, TypeError):
            return {}

    def active_candidates(self):
        with readonly_db(self.state) as connection:
            metadata=self._thread_metadata_columns(connection)
            visible={row['id'] for row in connection.execute('SELECT id,agent_path,'+metadata+' FROM threads WHERE archived=0') if self._thread_kind(row)!='internal'}
        with readonly_db(self.history) as connection:
            with closing(connection.execute("SELECT t.thread_id FROM thread_turns t JOIN (SELECT thread_id,MAX(rollout_ordinal) latest FROM thread_turns GROUP BY thread_id) l ON l.thread_id=t.thread_id AND l.latest=t.rollout_ordinal WHERE t.status='inProgress' ORDER BY t.started_at DESC")) as cursor:
                candidates=[]
                for row in cursor:
                    if row[0] in visible:candidates.append(row[0])
                    if len(candidates)==12:break
                return candidates

    @staticmethod
    def _thread_metadata_columns(connection):
        # Older desktop schemas do not have both source fields.
        columns={column['name'] for column in connection.execute('PRAGMA table_info(threads)')}
        return ','.join(name if name in columns else 'NULL AS '+name for name in ('source','thread_source'))

    @staticmethod
    def _thread_kind(row):
        source=row['source']
        if isinstance(source,str):
            try:source=json.loads(source)
            except (ValueError,TypeError):source=None
        subagent=source.get('subagent') if isinstance(source,dict) else None
        # Internal utility reviews are not conversations, even when they lack a path
        # or were recorded by older builds as generic subagents.
        if row['thread_source']=='guardian_review' or (isinstance(subagent,dict) and subagent.get('other')=='guardian'):
            return 'internal'
        if (row['thread_source']=='subagent'
                or (isinstance(source,dict) and 'subagent' in source)
                or (row['agent_path'] and row['agent_path']!='/root')):
            return 'subagent'
        return 'main'

    @staticmethod
    def _project_roots(connection):
        return sorted([(row["project_id"],Path(row["path"]).expanduser()) for row in connection.execute("SELECT project_id,path FROM project_roots")],key=lambda item:len(item[1].parts),reverse=True)

    def _personal_folder(self, folder):
        path=Path(folder).resolve()
        return any(path.is_relative_to(root) for root in self.personal_workspaces)

    def _workspace(self, folder, project_id, roots):
        if project_id:
            key = 'project:' + project_id
        elif folder and self._personal_folder(folder):
            return 'personal', 'Personal'
        else:
            key = None
            if folder:
                cwd = Path(folder).expanduser()
                # Longest roots come first. Keep a folder independent if
                # more than one saved project shares the same deepest root.
                matches = set()
                depth = 0
                for identifier, path in roots:
                    if depth and len(path.parts) < depth:
                        break
                    if cwd.is_relative_to(path):
                        depth = len(path.parts)
                        matches.add(identifier)
                if len(matches) == 1:
                    key = 'project:' + matches.pop()
            if key is None:
                key = 'folder:' + hashlib.sha256((folder or '').encode()).hexdigest()[:24]
        return key, Path(folder).name if folder else ''

    def _public_thread(self, row, roots=(), workspace=None):
        key, name = (workspace or self._workspace)(row["cwd"], row["project_id"], roots)
        return {
            "id": row["id"],
            "title": redact(row["name"] or row["title"] or "Untitled chat")[:300],
            "workspace": name,
            "updated_at": row["updated_at_ms"] or row["updated_at"] * 1000,
            "pinned": bool(row["is_pinned"]),
            "archived": bool(row["archived"]),
            "subagent": self._thread_kind(row)!='main',
            "project_key": key, "project_keys": [key],
        }

    @staticmethod
    def _item_versions(connection, identifiers):
        """Read small change markers in the same transaction as the page."""
        indexes = {row['name'] for row in connection.execute('PRAGMA index_list(thread_items)')}
        if not {'idx_thread_items_updated_page', 'idx_thread_items_page'} <= indexes:
            return {}
        # Rebuilding the history projection can reuse an ordinal. A complete
        # revision also covers corrections in place. Skip partial projections.
        columns = {r['name'] for r in connection.execute('PRAGMA table_info(thread_history_projection_state)')}
        if {'thread_id', 'items_revision', 'items_revision_byte_offset', 'next_rollout_byte_offset'} <= columns:
            sql = ("SELECT thread_id,items_revision FROM thread_history_projection_state "
                   "WHERE items_revision_byte_offset=next_rollout_byte_offset "
                   "AND typeof(items_revision)='text' AND length(items_revision) BETWEEN 1 AND 128")
            if len(identifiers) == 1:
                return dict(connection.execute(sql + ' AND thread_id=?', identifiers))
            revisions = dict(connection.execute(sql))
            return {key: revisions[key] for key in identifiers if key in revisions}
        return {key: connection.execute(
            'SELECT MAX(updated_at_ordinal) FROM thread_items WHERE thread_id=?', (key,)).fetchone()[0]
            for key in identifiers}

    @staticmethod
    def _item_read(cache, identifier, version, read):
        if not version:
            return read()
        # Legacy schemas only track the update ordinal, a weaker validator.
        return cache.get((identifier, version), read, ttl=600 if isinstance(version, str) else 60)

    def _activity_times(self, connection, identifiers, indexed):
        # A page of chats must not walk the whole history. The desktop's
        # update ordinal includes completions and edits to earlier items. Also
        # consider the last appended item when a prior item is edited in place.
        stamp="MAX(COALESCE(created_at_ms,0),COALESCE(started_at_ms,0),COALESCE(completed_at_ms,0))"
        eligible="item_type IN ('userMessage','agentMessage','steeringUserMessage','commandExecution','mcpToolCall','fileChange','webSearch','plan','collabAgentToolCall','subAgentActivity')"
        result={}
        query=f"SELECT {stamp} FROM thread_items WHERE thread_id=? AND {eligible}"
        def latest_time(identifier):
            recent=connection.execute(query+' ORDER BY updated_at_ordinal DESC LIMIT 8',(identifier,))
            latest=connection.execute(query+' ORDER BY rollout_ordinal DESC LIMIT 1',(identifier,)).fetchone()
            return max(max((row[0] for row in recent),default=0),latest[0] if latest else 0)
        for identifier,version in indexed.items():
            if version:
                result[identifier]=self._item_read(self.activity_cache,identifier,version,
                    lambda key=identifier:latest_time(key))
        # Older and partially migrated histories lack reliable update ordinals.
        missing=[key for key in identifiers if key not in result]
        for at in range(0,len(missing),500):
            page=missing[at:at+500]
            marks=','.join('?' for _ in page)
            result.update(connection.execute(
                f"SELECT thread_id,MAX({stamp}) FROM thread_items WHERE {eligible} AND thread_id IN ({marks}) GROUP BY thread_id",page))
        return result

    def list_threads(self, include_archived=False, include_children=False, journal=None, limit=None):
        with readonly_db(self.state) as connection:
            roots=self._project_roots(connection)
            metadata=self._thread_metadata_columns(connection)
            rows = connection.execute(
                "SELECT id,name,title,cwd,updated_at,updated_at_ms,recency_at_ms,is_pinned,archived,agent_path,project_id,model,"+metadata+" "
                "FROM threads WHERE 1=1 "
                + ("AND archived=0 " if not include_archived else "")
            ).fetchall()
            rows=[row for row in rows if (kind:=self._thread_kind(row))!='internal' and (include_children or kind=='main')]
            receipts={}
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='thread_read_receipts'").fetchone():
                published='last_published_turn' if any(column['name']=='last_published_turn' for column in connection.execute('PRAGMA table_info(thread_read_receipts)')) else 'NULL AS last_published_turn'
                receipts={row['thread_id']:(row['first_unread_turn'] is not None,row['last_published_turn']) for row in connection.execute('SELECT thread_id,first_unread_turn,'+published+' FROM thread_read_receipts')}
        queued={}
        if (self.home/'queue_1.sqlite').exists():
            with readonly_db(self.home/'queue_1.sqlite') as connection:
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='queued_items'").fetchone():
                    updated='updated_at_ms' if any(c['name']=='updated_at_ms' for c in connection.execute('PRAGMA table_info(queued_items)')) else 'created_at_ms'
                    queued={r['thread_id']:r['latest'] for r in connection.execute('SELECT thread_id,MAX(MAX(COALESCE(created_at_ms,0),COALESCE('+updated+',0))) AS latest FROM queued_items GROUP BY thread_id')}
        with readonly_db(self.history) as connection:
            connection.execute('BEGIN')
            identifiers=[row['id'] for row in rows]
            statuses={}
            for ident in identifiers:
                turn=connection.execute(
                    'SELECT turn_id,status,started_at,completed_at,rollout_ordinal FROM thread_turns '
                    'WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1',(ident,)).fetchone()
                if turn:
                    statuses[ident]=dict(turn)
            versions=self._item_versions(connection,identifiers)
            # A chat can move up on a new queue item or a tool completing,
            # even when the desktop's recency column has not caught up yet.
            activity=self._activity_times(connection,identifiers,versions)
            def recency(row):
                key=row['id']
                turn=statuses.get(key) or {}
                return max(row['recency_at_ms'] or 0,row['updated_at_ms'] or row['updated_at']*1000,
                           activity.get(key) or 0,queued.get(key) or 0,
                           (turn.get('started_at') or 0)*1000,(turn.get('completed_at') or 0)*1000)
            rows=sorted(rows,key=lambda row:(recency(row),row['id']),reverse=True)[:limit]
            identifiers=[row['id'] for row in rows]
            questions=self.questions_by_thread(connection,[row['id'] for row in rows if not row['archived']],statuses)
            for turn in statuses.values():
                turn.pop('rollout_ordinal')
            summaries={}
            for ident in identifiers:
                version=versions.get(ident)
                def read_summary(ident=ident):
                    return self.message_summaries(connection,[ident])[ident]
                summaries[ident]=self._item_read(self.summary_cache,ident,version,read_summary)
        result=[]
        workspace=lru_cache(maxsize=128)(self._workspace)
        roots=tuple(roots)
        for row in rows:
            value=self._public_thread(row,roots,workspace)
            value["last_recorded_turn"]=statuses.get(row["id"])
            value['has_queued_messages']=row['id'] in queued
            value.update(summaries[row['id']]);receipt=receipts.get(row['id'])
            # A desktop read receipt for an older published turn cannot clear a new reply.
            value['desktop_unread']=True if receipt and receipt[0] else False if receipt and receipt[1] and receipt[1]==(value['last_recorded_turn'] or {}).get('turn_id') else None
            value['model']=redact(row['model'] or '')
            pending = questions.get(row['id'],[])
            if journal is not None and pending:
                pending = journal.question_status(row['id'], pending)
            unanswered = [q['id'] for q in pending if q['delivery'] == 'unanswered']
            if unanswered and row['id'] in queued:
                desktop_queue = queued_question_answers(self.pending_instructions(row['id']))
                unanswered = [qid for qid in unanswered if qid not in desktop_queue]
            value['unanswered_question_ids'] = unanswered
            value['question_count'] = len(value['unanswered_question_ids'])
            value['last_activity_at']=recency(row)
            result.append(value)
        return result

    @staticmethod
    def public_text(kind, value):
        if not isinstance(value,dict):return ''
        if kind=='steeringUserMessage':
            if value.get('status') != 'accepted':return ''
            kind='userMessage';value={**value,'content':value.get('input') or []}
        if kind=='userMessage':
            if not isinstance(value.get('content'),list) or is_scheduled_input(value):return ''
            text='\n'.join(part.get('text','') for part in value.get('content',[]) if isinstance(part,dict) and part.get('type')=='text' and isinstance(part.get('text'),str))
            text=visible_user_text(text)
        else:
            text=value.get('text','')
            if isinstance(text,str) and value.get('phase')=='commentary' and re.fullmatch(
                    r'\s*::browser-complete\{title="(?:[^"\\]|\\.)*"\}\s*',text):
                return ''
        if not isinstance(text,str) or text.strip().startswith(('<external_codex_apps_open_page>','# AGENTS.md instructions')):return ''
        return redact(text)

    def message_summaries(self, connection, identifiers):
        result={}
        for identifier in identifiers:
            summary={'preview':'','preview_role':None,'message_revision':None,'last_message_at':None}
            # Match the existing paginated reader's indexed thread/ordinal access path.
            for kind,where in [('latest',"item_type IN ('agentMessage','userMessage','steeringUserMessage')"),('assistant',"item_type='agentMessage'")]:
                # Skip hidden triggers rather than blanking the last real preview.
                with closing(connection.execute('SELECT item_id,item_type,item_json,rollout_ordinal,created_at_ms FROM thread_items WHERE thread_id=? AND '+where+' ORDER BY rollout_ordinal DESC',(identifier,))) as cursor:
                    for row in cursor:
                        try:text=self.public_text(row['item_type'],json.loads(row['item_json']))
                        except (ValueError,TypeError):continue
                        if not text.strip():continue
                        if kind=='latest':
                            preview=re.sub(r'(?m)^\s{0,3}(?:#{1,6}|>|[-*+])\s+','',text)
                            preview=re.sub(r'!?\[([^\]]+)\]\([^\n)]*\)',r'\1',preview)
                            preview=re.sub(r'[`*_~]','',preview)
                            # The list has already paid for decoding and redaction. Keep a
                            # bounded continuation for opening the chat without another scan.
                            preview=re.sub(r'\s+',' ',preview).strip()
                            if len(preview)>220:
                                summary['preview_more']=preview[220:1200]+('…' if len(preview)>1200 else '')
                            summary.update(preview=preview[:220],preview_role='assistant' if row['item_type']=='agentMessage' else 'user',last_message_at=row['created_at_ms'])
                        if row['item_type']=='agentMessage':
                            summary['message_revision']=hashlib.sha256(json.dumps([row['item_id'],row['rollout_ordinal'],text]).encode()).hexdigest()
                        break
                if summary['message_revision']:
                    break
            result[identifier]=summary
        return result

    def current_message_revision(self, thread_id):
        # Called under the receipt lock. Re-read the exact public summary,
        # without loading attachments, patches, queue or the transcript.
        if not isinstance(thread_id,str) or not THREAD_ID.fullmatch(thread_id):
            raise KeyError(thread_id)
        self.is_archived(thread_id)  # Also rejects missing chats.
        with readonly_db(self.history) as connection:
            connection.execute('BEGIN')
            return self.message_summaries(connection,[thread_id])[thread_id]['message_revision']

    def list_projects(self, chats):
        projects={}
        with readonly_db(self.state) as connection:
            for row in connection.execute("SELECT id,name FROM projects ORDER BY position,created_at_ms"):
                key="project:"+row["id"]
                projects[key]={"id":key,"name":redact(row["name"] or "Untitled project"),"kind":"project","chat_count":0,"active_count":0,"archived_count":0}
        for chat in chats:
            for key in chat["project_keys"]:
                if key not in projects:
                    projects[key]={"id":key,"name":chat["workspace"] or "Without a project","kind":"folder","chat_count":0,"active_count":0,"archived_count":0}
                project=projects[key]
                project["chat_count"]+=1
                project["archived_count" if chat["archived"] else "active_count"]+=1
        return list(projects.values())

    @staticmethod
    def questions_by_thread(connection, identifiers, turns=None):
        result={}
        for identifier in identifiers:
            turn=turns.get(identifier) if turns is not None else connection.execute('SELECT status,rollout_ordinal FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1',(identifier,)).fetchone()
            if not turn or turn['status']!='inProgress':result[identifier]=[];continue
            rows=connection.execute("SELECT item_id,item_type,item_json,created_at_ms FROM thread_items "
                                    "WHERE thread_id=? AND rollout_ordinal>=? AND (item_type='agentMessage' AND item_json LIKE '%\"async\"%' "
                                    "OR item_type IN ('userMessage','steeringUserMessage')) "
                                    "ORDER BY rollout_ordinal",(identifier,turn['rollout_ordinal']))
            result[identifier]=pending_questions(rows,redact)
        return result

    def approval_notices(self, candidates):
        if not candidates:
            return {}
        try:
            with readonly_db(self.history) as db:
                turns = {key: db.execute(
                    'SELECT turn_id, status, rollout_byte_offset FROM thread_turns WHERE thread_id=? '
                    'ORDER BY rollout_ordinal DESC LIMIT 1', (key,)).fetchone() for key in candidates}
            with readonly_db(self.state) as db:
                columns = self._thread_metadata_columns(db)
                locations = {key: db.execute(
                    'SELECT agent_path,rollout_path,' + columns + ' FROM threads WHERE id=? AND archived=0',
                    (key,)).fetchone() for key, turn in turns.items() if turn and turn['status']=='inProgress'}
        except sqlite3.Error:
            # Older desktop indexes have no byte offsets.
            return {}
        result = {}
        for key, row in locations.items():
            if row and self._thread_kind(row) == 'main':
                turn = turns[key]
                notice = self.notices.view(row['rollout_path'], key, turn['turn_id'], turn['rollout_byte_offset'], redact)
                if notice:
                    result[key] = notice
        return result

    def permission_current(self, thread_id, turn_id):
        """Reject stale, archived and delegated hook events before display and response."""
        with readonly_db(self.state) as db:
            row = db.execute('SELECT archived,agent_path,' + self._thread_metadata_columns(db)
                             + ' FROM threads WHERE id=?', (thread_id,)).fetchone()
            if not row or row['archived'] or self._thread_kind(row) != 'main':
                return False
        with readonly_db(self.history) as db:
            turn = db.execute('SELECT turn_id,status FROM thread_turns WHERE thread_id=? '
                              'ORDER BY rollout_ordinal DESC LIMIT 1', (thread_id,)).fetchone()
            return bool(turn and turn['turn_id'] == turn_id and turn['status'] == 'inProgress')

    def is_archived(self, thread_id):
        with readonly_db(self.state) as db:
            row = db.execute("SELECT archived FROM threads WHERE id=?", (thread_id,)).fetchone()
        if row is None:
            raise KeyError(thread_id)
        return bool(row["archived"])

    def wait_for_archive(self, thread_id, timeout=2):
        deadline = time.monotonic() + timeout
        while not self.is_archived(thread_id):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.1, remaining))
        return True

    def recorded_work_pending(self, thread_id):
        with readonly_db(self.history) as db:
            turn = db.execute(
                'SELECT status FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1',
                (thread_id,),
            ).fetchone()
        return bool(turn and turn['status']=='inProgress') or self.has_queued_input(thread_id)

    def action_context(self, thread_id):
        # Live controls need only these fields. Never parse a whole transcript
        # or skip opaque queued items while deciding whether to start a turn.
        with readonly_db(self.state) as db:
            row = db.execute('SELECT archived,cwd FROM threads WHERE id=?', (thread_id,)).fetchone()
        if row is None:
            raise KeyError(thread_id)
        return {'archived': bool(row['archived']), 'details': {'folder': redact(row['cwd'] or '')},
                'pending_instructions': self.has_queued_input(thread_id)}

    def has_queued_input(self, thread_id):
        path = self.home / 'queue_1.sqlite'
        if not path.exists():
            return False
        with readonly_db(path) as db:
            return db.execute('SELECT 1 FROM queued_items WHERE thread_id=? LIMIT 1', (thread_id,)).fetchone() is not None

    def _message_page(self, connection, thread_id, before, with_questions):
        # Only public conversation messages. Never expose reasoning, tools or raw logs.
        rows = connection.execute(
            "SELECT item_id,item_type,CASE WHEN item_type='imageGeneration' THEN '{}' ELSE item_json END AS item_json,created_at_ms,started_at_ms,completed_at_ms,rollout_ordinal "
            "FROM thread_items WHERE thread_id=? AND (item_type IN ('userMessage','agentMessage') OR (item_type='imageGeneration' AND json_valid(item_json) AND json_extract(item_json,'$.status')='completed') "
            "OR (item_type='steeringUserMessage' AND CASE WHEN json_valid(item_json) THEN json_extract(item_json,'$.status') END='accepted')) "
            + ("AND rollout_ordinal<? " if before is not None else "") +
            "ORDER BY rollout_ordinal DESC LIMIT 121", (thread_id,before) if before is not None else (thread_id,)
        ).fetchall()
        has_older = len(rows) > 120
        rows = rows[:120]
        messages = []
        question_rows = []
        for item in reversed(rows):
            try:
                value = json.loads(item["item_json"])
            except (ValueError, TypeError):
                continue
            if not isinstance(value,dict):continue
            kind=item['item_type']
            stamp=item['created_at_ms'] or item['started_at_ms'] or item['completed_at_ms']
            message=public_item({**value,'type':kind,'id':item['item_id']},stamp,self.public_text)
            if kind=='imageGeneration' and THREAD_ID.fullmatch(item['item_id']):
                target='/api/response/'+thread_id+'/generated/'+item['item_id']
                message={'id':item['item_id'],'role':'assistant','phase':'','timestamp':stamp,'client_id':None,
                         'text':'![Generated image]('+target+')'}
            photos=[]
            content=value.get('content')
            if kind=='userMessage' and isinstance(content,list) and not is_scheduled_input(value):
                # A hidden context record must not reappear as a photo-only chat message.
                if message is None and any(isinstance(part,dict) and part.get('type')=='text' and str(part.get('text') or '').strip()
                                           for part in content):
                    continue
                for index,part in enumerate(content):
                    if not isinstance(part,dict):continue
                    photo=self.photos.for_input(part,thread_id) if self.photos else None
                    if not photo and part.get('type')=='image' and index<128 and THREAD_ID.fullmatch(item['item_id']):
                        data=part.get('image_url') or part.get('url')
                        if isinstance(data,str) and data.startswith('data:image/'):
                            photo={'name':'Attached image','url':f"/api/response/{thread_id}/input/{item['item_id']}/{index}"}
                    if not photo and part.get('type')=='localImage' and index<128 and THREAD_ID.fullmatch(item['item_id']) and attached_raster_path(part.get('path')):
                        photo={'name':'Attached image','url':f"/api/response/{thread_id}/input/{item['item_id']}/{index}"}
                    if photo:photos.append(photo)
            if message is None:
                if not photos:continue
                message={'id':item['item_id'],'role':'user','phase':'','text':'','timestamp':stamp,
                         'client_id':value.get('clientId'),'photos':[]}
            message.update(photos=photos,ordinal=item['rollout_ordinal'])
            messages.append(message)
            if with_questions and kind=='agentMessage' and value.get('delivery')=='async' and value.get('questions'):
                question_rows.append(item)
                if isinstance(value['questions'],list):message['question_total']=len(value['questions'])
        questions = pending_questions(question_rows, redact) if question_rows else []
        return messages, questions, rows[-1]["rollout_ordinal"] if has_older else None

    def chat_watch(self, thread_id, previous):
        if not THREAD_ID.fullmatch(thread_id):
            return None
        with readonly_db(self.state) as db:
            if not any(c['name']=='rollout_path' for c in db.execute('PRAGMA table_info(threads)')):
                return None
            row = db.execute('SELECT rollout_path FROM threads WHERE id=? AND archived=0', (thread_id,)).fetchone()
        # Do not hold a database transaction during the bounded wait.
        return self.session_tail.wait_for_write(row[0], thread_id, previous) if row else None

    def read_thread(self, thread_id, before=None, *, journal=None):
        if not THREAD_ID.fullmatch(thread_id):
            raise KeyError(thread_id)
        if before is not None and (type(before) is not int or not 1 <= before <= 9223372036854775807):
            raise ValueError("Invalid history cursor.")
        with readonly_db(self.state) as connection:
            roots=self._project_roots(connection)
            metadata=self._thread_metadata_columns(connection)
            columns={column['name'] for column in connection.execute('PRAGMA table_info(threads)')}
            effort='reasoning_effort' if 'reasoning_effort' in columns else 'NULL AS reasoning_effort'
            rollout='rollout_path' if 'rollout_path' in columns else 'NULL AS rollout_path'
            row = connection.execute(
                "SELECT id,name,title,cwd,updated_at,updated_at_ms,is_pinned,archived,agent_path,project_id,model,git_branch,"+effort+","+rollout+","+metadata+" FROM threads "
                "WHERE id=?", (thread_id,)
            ).fetchone()
        if row is None:
            raise KeyError(thread_id)
        thread = self._public_thread(row,roots)
        with readonly_db(self.history) as connection:
            connection.execute('BEGIN')  # The displayed messages and read revision share one snapshot.
            turn = connection.execute(
                "SELECT turn_id,status,started_at,completed_at FROM thread_turns "
                "WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1", (thread_id,)
            ).fetchone()
            # Reuse only the public page at a complete projection revision.
            # Tail, turn state, journal receipts and controls remain live.
            def read_page():
                return self._message_page(connection, thread_id, before, journal is not None)

            revision = (self._item_versions(connection, [thread_id]).get(thread_id)
                        if journal is not None and before is None else None)
            if isinstance(revision, str):
                messages, page_questions, next_before = self.message_pages.get(
                    (thread_id, revision), read_page, ttl=30)
            else:
                messages, page_questions, next_before = read_page()
            activity = self._changes(connection, thread_id) if before is None else ([], [], [])
            summary=self.message_summaries(connection,[thread_id])[thread_id]
            questions=[] if thread['archived'] else self.questions_by_thread(connection,[thread_id])[thread_id]
        if page_questions:
            # History keeps the original text after the question closes. Mark
            # confirmed answers by original index without storing answer text.
            unconfirmed={q['id'] for q in journal.question_status(thread_id,page_questions)}
            answered={}
            for question in page_questions:
                if question['id'] not in unconfirmed:
                    answered.setdefault(question['message_id'],[]).append(question['index']+1)
            for message in messages:
                if message['id'] in answered:message['answered_questions']=answered[message['id']]
        messages=sorted({m['id']:m for m in messages}.values(),key=lambda m:m['ordinal'])
        if before is None:
            merge_tail(messages,self.session_tail.messages(row['rollout_path'],thread_id,self.public_text))
        thread["messages"] = messages
        summary.pop("preview_more", None)
        thread.update(summary)
        thread["next_before"] = next_before
        thread["last_recorded_turn"] = dict(turn) if turn else None
        thread["pending_instructions"] = self.pending_instructions(thread_id)
        queued=queued_question_answers(thread['pending_instructions'])
        for question in questions:
            if question['id'] in queued:
                question['delivery']='queued';question['queued_answer']=queued[question['id']]
                item=next(item for item in thread['pending_instructions'] if question['id'] in queued_question_answers([item]))
                question['queued_message']={key:item[key] for key in ('id','revision','can_steer')}
        thread['questions']=questions
        thread["snapshot_at"] = int(time.time() * 1000)
        thread["details"]={"model":redact(row["model"] or "Unknown"),"reasoning_effort":redact(row['reasoning_effort'] or ''),"branch":redact(row["git_branch"] or ""),"folder":redact(row["cwd"] or ""),"history_source":"Local desktop history"}
        thread["activity"],thread["plans"],thread["changes"]=activity
        return thread

    def _changes(self, connection, thread_id):
        def rows():
            # Stream the independent windows. Generated patches can be several
            # megabytes each, even when none of their text will be displayed.
            for kind, window in (('fileChange', self.PATCH_WINDOW), ('plan', 1)):
                yield from connection.execute(
                    'SELECT item_type,item_json,created_at_ms FROM thread_items WHERE thread_id=? AND item_type=? '
                    'ORDER BY rollout_ordinal DESC LIMIT ?', (thread_id, kind, window))

        def read():
            return self.public_activity(rows())

        revision = self._item_versions(connection, [thread_id]).get(thread_id)
        if not isinstance(revision, str):
            return read()
        return self.changes_cache.get((thread_id, revision), read, ttl=15)

    @classmethod
    def public_activity(cls, rows):
        """Allowlist recorded activity metadata; never return commands, arguments, logs or reasoning."""
        plans=[];changes=[];seen_paths=set();patch_budget=300_000
        # Bound the input to redaction separately from the displayed text.
        # Never slice a raw diff through a credential or private key.
        scan_budget=cls.PATCH_WINDOW * cls.PATCH_PREVIEW
        for row in rows:
            try:value=json.loads(row["item_json"])
            except (ValueError,TypeError):continue
            if not isinstance(value,dict):continue
            kind=row["item_type"]
            status=value.get("status","")
            if status not in ("completed","failed","inProgress","declined","interrupted","pending"):status="recorded"
            if kind=="plan" and isinstance(value.get("text"),str):
                plans.append({"text":redact(value["text"]),"timestamp":row["created_at_ms"]})
            if kind=="fileChange" and isinstance(value.get("changes"),list):
                for change in value["changes"]:
                    if not isinstance(change,dict) or not isinstance(change.get("path"),str):continue
                    path=change["path"]
                    if path in seen_paths:continue
                    seen_paths.add(path)
                    raw=change.get("diff") if isinstance(change.get("diff"),str) else ""
                    limit=min(cls.PATCH_PREVIEW,patch_budget)
                    if limit and len(raw)<=scan_budget:
                        scan_budget-=len(raw)
                        diff=redact(raw)
                        preview,shortened=diff[:limit],len(diff)>limit
                        patch_budget-=len(preview)
                    else:
                        preview,shortened="",bool(raw)
                    changes.append({"path":redact(path),"diff":preview,"truncated":shortened,"status":status})
        return [],plans,changes  # Retain the activity field for older clients.

    def queue_contains(self, thread_id, queue_id):
        path=self.home/'queue_1.sqlite'
        if not path.exists():return None
        with readonly_db(path) as db:
            return db.execute('SELECT 1 FROM queued_items WHERE thread_id=? AND id=?',(thread_id,queue_id)).fetchone() is not None

    def pending_instructions(self, thread_id):
        path = self.home / "queue_1.sqlite"
        if not path.exists():
            return []
        with readonly_db(path) as connection:
            rows = connection.execute(
                "SELECT id,payload_json,created_at_ms FROM queued_items "
                "WHERE thread_id=? ORDER BY queue_order LIMIT 20", (thread_id,)
            ).fetchall()
        pending = []
        for row in rows:
            try:
                queued_input=json.loads(row["payload_json"])["UserInput"]
                content = queued_input["content"]
                text = "\n".join(item.get("text", "") for item in content if item.get("type") == "text")
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            client=queued_input.get('client_id')
            text,photos,supported=self.queued_content(content,thread_id)
            plain=isinstance(client,str) and bool(THREAD_ID.fullmatch(client)) and supported and bool(text.strip() or photos) and len(text)<=8000
            answers=question_replies(text)
            # Preview unsupported queue photos independently of mutation eligibility.
            if not supported and isinstance(row['id'],str) and THREAD_ID.fullmatch(row['id']):
                for index,part in enumerate(content[:128]):
                    if not isinstance(part,dict) or (self.photos and self.photos.for_input(part,thread_id)):
                        continue
                    src=part.get('image_url') or part.get('url')
                    if ((part.get('type')=='image' and isinstance(src,str) and src.startswith('data:image/')) or
                            (part.get('type')=='localImage' and attached_raster_path(part.get('path')))):
                        photos.append({'name':'Queued photo','url':f"/api/response/{thread_id}/queued/{row['id']}/{index}"})
            pending.append({"id": row["id"], "client_id": client if isinstance(client,str) and THREAD_ID.fullmatch(client) else None, "text": redact(text)[:8000], "timestamp": row["created_at_ms"],
                            'photos':photos,'attachment_count':sum(1 for part in content if isinstance(part,dict) and part.get('type') in ('image','localImage')),'revision':hashlib.sha256(row['payload_json'].encode()).hexdigest(),'can_steer':plain,
                            'can_edit':plain and len(answers)<=1 and redact(text)==text,'can_delete':plain,'controls_reason':'' if plain else 'This message includes content that needs the Mac app.',
                            'editable_text':redact(answers[0]['answer'] if len(answers)==1 else text)[:8000],
                            'answer':bool(answers)})
        return pending

    def queued_content(self,content,thread):
        text=[];photos=[];supported=True
        if not isinstance(content,list):return '',[],False
        for part in content:
            if isinstance(part,dict) and part.get('type')=='text' and isinstance(part.get('text'),str):
                text.append(part['text']);supported=supported and not part.get('text_elements');continue
            photo=self.photos.for_input(part,thread) if self.photos and isinstance(part,dict) else None
            if photo:photos.append(photo)
            else:supported=False
        return '\n'.join(text),photos,supported

    def queue_item(self,thread_id,identity):
        with readonly_db(self.home/'queue_1.sqlite') as connection:
            row=connection.execute('SELECT id,payload_json FROM queued_items WHERE thread_id=? AND id=?',(thread_id,identity)).fetchone()
        if row is None:raise KeyError(identity)
        value=json.loads(row['payload_json'])['UserInput'];content=value['content']
        text,photo_refs,supported=self.queued_content(content,thread_id)
        if not content or not supported:
            raise ValueError('This queued message includes attachments that need the desktop.')
        client=value.get('client_id');photos=[str(self.photos.root/(photo['id']+'.jpg')) for photo in photo_refs]
        if len(photos)>PhotoStore.MAX_PHOTOS:raise ValueError('Too many photos.')
        if not isinstance(client,str) or not THREAD_ID.fullmatch(client) or len(text.strip())>8000 or not (text.strip() or photos):raise ValueError('Unsupported queued message.')
        return {'id':row['id'],'text':text,'photos':photos,'image_urls':[part['image_url'] for part in content if part.get('type')=='image'],'source_photos':[(part['type'],part.get('path') if part['type']=='localImage' else part.get('image_url')) for part in content if part['type'] in ('localImage','image')],'client_id':client,'revision':hashlib.sha256(row['payload_json'].encode()).hexdigest()}

    def has_client_receipt(self,thread_id,client_id):
        with readonly_db(self.history) as connection:
            rows=connection.execute("SELECT item_type,item_json FROM thread_items WHERE thread_id=? AND item_type IN ('userMessage','steeringUserMessage') AND item_json LIKE ?",(thread_id,'%'+client_id+'%')).fetchall()
        for kind,raw in rows:
            value=json.loads(raw)
            if kind=='userMessage' and value.get('clientId')==client_id or kind=='steeringUserMessage' and value.get('clientUserMessageId')==client_id and value.get('status')=='accepted':return True
        return False


class ControlError(Exception):
    def __init__(self, message, uncertain=False,retryable=False):
        super().__init__(message)
        self.uncertain = uncertain
        self.retryable=retryable


class Bridge:
    """Use the installed CLI's supported persistent input queue, without resuming."""

    def __init__(self, home, enabled=True, runner=subprocess.run):
        self.home = Path(home).resolve()
        self.active_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
        self.enabled = enabled
        self.executable = shutil.which("codex")
        self.runner = runner
        self.queue_supported = False
        self.photos_supported = None
        self.prepare_lock = threading.Lock()
        self.standby = None
        self.next_prepare = 0
        self.preparing = False
        if self.executable:
            try:
                result = runner([self.executable, "queue", "--help"], capture_output=True, text=True, timeout=3)
                self.queue_supported = result.returncode == 0 and "--thread" in result.stdout and "--message" in result.stdout
            except (OSError, subprocess.TimeoutExpired):
                pass

    def availability(self):
        if not self.enabled:
            return {"available": False, "reason": "Instructions are disabled in read-only mode."}
        if self.home != self.active_home:
            return {"available": False, "reason": "Instructions are disabled when viewing an alternate history directory."}
        if not self.executable or not self.queue_supported:
            return {"available": False, "reason": "This Codex CLI does not expose the supported message queue."}
        return {"available": True, "mode": "queue", "reason": "Instructions enter the existing chat's queue. They do not interrupt its current turn."}

    def describe(self, thread_id):
        return self.availability()

    def prepare_queue(self):
        """Start at most one empty, single-use CLI client. Never load or resume a chat."""
        if not self.availability()['available']:
            return False
        with self.prepare_lock:
            if self.preparing or self.standby or time.monotonic() < self.next_prepare:
                return False
            self.preparing = True
        try:
            return self._prepare_client()
        finally:
            with self.prepare_lock:
                self.preparing = False
                self.next_prepare = time.monotonic() + 10

    def _prepare_client(self):
        # Keep slow schema and process startup outside the send path and lock.
        try:
            if self.photos_supported is None:
                self.photos_supported = photo_queue_supported(self.executable, self.runner)
            if not self.photos_supported:
                return False
            client = RpcClient([self.executable, 'app-server', '--stdio'], timeout=5)
        except (OSError, RuntimeUnavailable):
            return False

        def expire():
            with self.prepare_lock:
                if not self.standby or self.standby[0] is not client:
                    return
                self.standby = None
            client.close()

        timer = threading.Timer(60, expire)
        timer.daemon = True
        with self.prepare_lock:
            self.standby = (client, timer)
            timer.start()
        return True

    def take_prepared(self):
        with self.prepare_lock:
            if not self.standby:
                return None
            client, timer = self.standby
            self.standby = None
            timer.cancel()
        if client.process.poll() is not None:
            client.close()
            return None
        return client

    def send(self, thread_id, message, photos=None):
        availability = self.availability()
        if not availability["available"]:
            raise ControlError(availability["reason"])
        client = self.take_prepared()
        if client is not None:
            # Prepared clients only exist after the queue input schema check.
            # Never fall back to another write after dispatch.
            try:
                return submit_queue(client, thread_id, message, photos or [])
            except RuntimeUnavailable as error:
                raise ControlError(str(error), uncertain=True) from error
            finally:
                client.close()
        if photos:
            if not self.photos_supported:
                self.photos_supported = photo_queue_supported(self.executable,self.runner)
            if not self.photos_supported:raise ControlError('The installed app-server does not advertise photo queue support. Text queueing remains available.')
            try:return queue_photo_message(thread_id,message,photos,self.executable)
            except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
        command=[self.executable,"queue","--thread",thread_id,"--message",message]
        try:
            result = self.runner(
                command,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
            )
        except subprocess.TimeoutExpired as error:
            raise ControlError("Queue acknowledgement timed out. Check pending instructions before resending.", uncertain=True) from error
        except OSError as error:
            raise ControlError("The queue command could not be started.") from error
        match = re.search(r"Queued message ([A-Za-z0-9_-]+) for thread ([A-Za-z0-9_-]+)\.", result.stdout)
        if result.returncode != 0 or not match or match[2] != thread_id:
            raise ControlError("Queue acknowledgement could not be verified. Check the desktop before resending.", uncertain=True)
        return {"state": "queued", "queue_item_id": match[1], "message": "Queued for the existing desktop chat. Execution has not been confirmed."}


class CommandJournal:
    def __init__(self, path, clock=time.monotonic):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.clock = clock
        self.pickup = None
        self.answers = AnswerReceiver()
        self.tails = {}
        self.active = {}
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS pickups(
                command TEXT PRIMARY KEY, thread TEXT NOT NULL, item TEXT NOT NULL,
                expires INTEGER NOT NULL, owner_pid INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
                UNIQUE(thread,item))""")
            connection.execute("CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL)")
        self.path.chmod(0o600)

    def healthy(self):
        with self.lock:
            now = self.clock()
            return all(0 <= now - start < 120 for start in self.active.values())

    @contextmanager
    def in_order(self, scope):
        # Each arrival waits for only its predecessor. The shared lock never
        # spans a desktop call, a SQLite transaction, or another chat's wait.
        done = threading.Event()
        with self.lock:
            previous = self.tails.get(scope)
            self.tails[scope] = done
        if previous is not None:
            previous.wait()
        with self.lock:
            self.active[scope] = self.clock()
        try:
            yield
        finally:
            with self.lock:
                del self.active[scope]
                if self.tails[scope] is done:
                    del self.tails[scope]
                done.set()

    def lookup(self, identity, payload=None):
        with closing(sqlite3.connect(self.path)) as connection:
            row=connection.execute('SELECT fingerprint,result FROM commands WHERE id=?',(identity,)).fetchone()
            if row and payload is not None and row[0]!=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest():
                raise ValueError('This command ID was already used for a different instruction.')
            return json.loads(row[1]) if row else None

    def question_status(self, thread_id, questions, queue_contains=None):
        """Project exact, durable answer receipts onto the current desktop questions."""
        if not questions:
            return []
        visible = []
        # One read snapshot per chat. The committed unknown receipt remains visible
        # while desktop delivery is in flight, without waiting on the writer lock.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN')
            for question in questions:
                key = answer_identity(thread_id, question)
                row = db.execute('SELECT result FROM commands WHERE id=?', (key,)).fetchone()
                result = json.loads(row[0]) if row else {}
                state = result.get('state')
                if state in ('sent', 'steered', 'received'):
                    continue
                if state=='rejected' and result.get('retryable'):
                    state=None
                delivery = question['delivery']
                if state=='queued' and delivery!='queued' and queue_contains and result.get('queue_item_id'):
                    if queue_contains(thread_id,result['queue_item_id']) is False:
                        state='unknown'
                if state and delivery != 'queued':
                    delivery = state
                visible.append({**question, 'delivery': delivery})
        return visible

    @staticmethod
    def reconcile_queue_answer(connection, queue_id, result):
        state = result.get('state')
        if state not in ('deleted', 'steered','sent'):
            return
        match = """id LIKE 'answer-%' AND json_extract(result, '$.state')='queued'
                   AND json_extract(result, '$.queue_item_id')=?"""
        if state == 'deleted':
            connection.execute('DELETE FROM commands WHERE ' + match, (queue_id,))
        else:
            connection.execute('UPDATE commands SET result=? WHERE ' + match,
                               (json.dumps(result), queue_id))

    def execute(self, command_id, payload, action, *, reconcile_queue_id=None):
        scope = ('chat', payload['thread_id']) if 'thread_id' in payload else ('command', command_id)
        with self.in_order(scope):
            return self.record(command_id, payload, action, reconcile_queue_id=reconcile_queue_id)

    def record(self, command_id, payload, action, *, reconcile_queue_id=None):
        """Claim the ID durably before dispatch. Caller already holds its chat's turn."""
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT fingerprint,result FROM commands WHERE id=?", (command_id,)).fetchone()
            if row:
                previous=json.loads(row[1])
                editable = (command_id.startswith('answer-') and 'question_id' in payload
                            and previous.get('state')=='rejected' and previous.get('retryable') is True)
                if row[0] != fingerprint and not editable:
                    raise ValueError("This command ID was already used for a different instruction.")
                if not (previous.get('state')=='rejected' and previous.get('retryable') is True):return previous
            # Persist intent before sending. A crash or lost acknowledgement must never auto-resend.
            pending = {"state": "unknown", "message": "Delivery is unconfirmed. Check the desktop before resending."}
            connection.execute("INSERT OR REPLACE INTO commands VALUES (?,?,?)", (command_id, fingerprint, json.dumps(pending)))
            connection.commit()
            try:
                result = action()
            except ControlError as error:
                result = {"state": "unknown" if error.uncertain else "rejected", "message": str(error)}
                if error.retryable and not error.uncertain:result['retryable']=True
            if reconcile_queue_id is not None:
                self.reconcile_queue_answer(connection, reconcile_queue_id, result)
            # Only this dispatch may opt in. Never infer wake targets from old receipts.
            wake = result.pop('_wake_target', None)
            if (self.pickup and wake and result.get('state')=='queued'
                    and wake==payload.get('thread_id') and CHAT_ID.fullmatch(wake)
                    and THREAD_ID.fullmatch(result.get('queue_item_id') or '')):
                connection.execute("INSERT OR IGNORE INTO pickups(command,thread,item,expires) VALUES (?,?,?,?)",
                                   (command_id,wake,result['queue_item_id'],int(time.time())+86400))
            connection.execute("UPDATE commands SET result=? WHERE id=?", (json.dumps(result), command_id))
            connection.commit()
            if wake and self.pickup:self.pickup.signal.set()
            return result


def desktop_app_pid():
    # The app can change its short process name to Codex; its executable path is stable.
    result = subprocess.run(["/bin/ps","-axo","pid=,comm="],capture_output=True,text=True,timeout=3)
    app=load_configuration().app_path()
    try:executable=plistlib.loads((app/'Contents/Info.plist').read_bytes()).get('CFBundleExecutable',app.stem)
    except (OSError,ValueError):executable=app.stem
    if result.returncode:return None
    for line in result.stdout.splitlines():
        fields=line.split(None,1)
        if len(fields)==2 and fields[0].isdigit() and fields[1]==str(app/'Contents/MacOS'/executable):
            return int(fields[0])
    return None


class Pickup:
    """One event-driven worker for recently acknowledged ordinary sends only."""
    def __init__(self,journal,history,bridge,shared,opener,generation):
        self.journal,self.history,self.bridge=journal,history,bridge
        self.shared,self.opener=shared,opener
        self.generation=generation
        self.signal=threading.Event()
        journal.pickup=self

    def eligible(self,thread,items):
        if self.history.is_archived(thread):return 'drop'
        with readonly_db(self.history.home/'queue_1.sqlite') as db:
            rows=db.execute('SELECT id,created_at_ms,updated_at_ms FROM queued_items WHERE thread_id=? ORDER BY queue_order LIMIT 101',(thread,)).fetchall()
        pending=[row[0] for row in rows]
        if not pending:return 'drop'
        if len(pending)<=100 and set(pending).isdisjoint(items):return 'drop'
        if len(pending)>100 or not set(pending)<=items:return 'wait'
        if any(row[2] is not None and row[2]!=row[1] for row in rows):return 'wait'
        with readonly_db(self.history.history) as db:
            turn=db.execute('SELECT status FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1',(thread,)).fetchone()
        if turn and turn[0] not in ('completed','failed','interrupted'):return 'wait'
        return pending[0]

    def check(self,thread):
        with self.journal.in_order(('chat',thread)), closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute('DELETE FROM pickups WHERE thread=? AND expires<=?',(thread,int(time.time())))
            db.commit()
            items={item:(attempts,pid) for item,attempts,pid in db.execute(
                'SELECT item,attempts,owner_pid FROM pickups WHERE thread=?',(thread,))}
            if not CHAT_ID.fullmatch(thread) or not items or not self.bridge.availability()['available']:return None
            head=self.eligible(thread,items.keys())
            if head=='drop':
                db.execute('DELETE FROM pickups WHERE thread=?',(thread,))
                return None
            if head=='wait':return 5
            count,pid=items[head]
            # A relaunched app can receive a fresh wake even if the old one
            # exhausted its budget. Never launch an app during background recovery.
            generation=self.generation()
            if not generation:return 20
            if pid!=generation:
                db.execute('UPDATE pickups SET attempts=0,owner_pid=? WHERE thread=? AND item=?',(generation,thread,head))
                count=0
            if count>=5:return 60
            def claim():
                if self.eligible(thread,items.keys())!=head:return False
                changed=db.execute('UPDATE pickups SET attempts=attempts+1 WHERE thread=? AND item=? AND attempts=?',
                                   (thread,head,count)).rowcount
                db.commit()
                return bool(changed)
            db.commit()
            # Resume only on the existing desktop server. A private stdio
            # process would own the turn and lose the desktop approval channel.
            if self.shared.present():
                with self.shared.client() as client:
                    current=client.call('thread/read',{'threadId':thread,'includeTurns':False})['thread']
                    if current.get('id')!=thread or current.get('status',{}).get('type') not in ('idle','notLoaded'):return 8
                    if claim():
                        client.call('thread/resume',{'threadId':thread,'excludeTurns':True})
            elif claim():
                try:
                    self.opener(thread)
                except (OSError,subprocess.SubprocessError):
                    pass  # Navigation can time out after delivery. Recheck the item.

            return min(60,4*2**count)

    def run(self):
        due={}
        while True:
            self.signal.clear()
            try:
                with closing(sqlite3.connect(self.journal.path)) as db:
                    targets=dict(db.execute('SELECT thread,MAX(rowid) FROM pickups GROUP BY thread'))
                due={t:d for t,d in due.items() if targets.get(t)==d[0]}
                for thread in targets:
                    if thread in due and due[thread][1]>time.monotonic():continue
                    try:delay=self.check(thread)
                    except (OSError,sqlite3.Error,RuntimeUnavailable,subprocess.SubprocessError,ValueError,KeyError,TypeError,AttributeError):
                        delay=12
                    if delay is None:due.pop(thread,None)
                    else:due[thread]=(targets[thread],time.monotonic()+delay*random.uniform(.85,1.15))
                self.signal.wait(max(0,min(d[1] for d in due.values())-time.monotonic()) if due else None)
            except sqlite3.Error:
                self.signal.wait(10)


class CompanionServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def server_bind(self):
        # A numeric loopback address needs no name lookup. HTTPServer's default
        # getfqdn call can otherwise stall startup on a managed DNS resolver.
        try:
            loopback = ipaddress.ip_address(self.server_address[0]).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            return super().server_bind()
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def __init__(self, address, history, bridge, journal, access=None, remote=False, settings=None, gateway_port=None, inbox=None, account=None, runtime=None,photos=None,new_chat=None,media=None,read_cache=None):
        if remote and (access is None or settings is None):
            raise ValueError("The remote gateway requires authentication and explicit origin settings.")
        self.history = history
        self.bridge = bridge
        self.journal = journal
        self.csrf = secrets.token_urlsafe(32)
        self.access = access
        self.remote = remote
        self.settings = settings
        self.gateway_port = gateway_port
        self.inbox = inbox or Inbox(journal.path.with_name('inbox.sqlite'))
        self.account = account
        self.runtime = runtime
        self.reads = read_cache if read_cache is not None else ReadCache()
        self.catalog_pages = ReadCache(capacity=2)
        # One short-lived, display-only first screen for new tabs. Populate
        # from ordinary reads. Never run a history query on the auth path.
        self.inbox_preview = None
        self.permissions = None
        self.read_executor = ThreadPoolExecutor(max_workers=4,thread_name_prefix='companion-read')
        self.photos=photos
        self.new_chat=new_chat
        self.responses=ResponseAssets(journal.path.resolve().with_name('response-assets.sqlite'),history)
        self.media=media or MediaStore(journal.path.parent/'media')
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(address, Handler)

    def execution_snapshot(self, timeout=.55, candidates=None):
        if candidates is None:
            candidates = self.history.active_candidates()
        result = self._owner_snapshot(timeout, candidates)
        if self.permissions:
            for key, count in self.permissions.counts().items():
                item = dict(result.get(key) or {'status':'unknown','turn_id':None})
                if any(view.get('kind')=='notice' for view in item.get('approvals', [])):
                    item.pop('approvals')
                    item['approval_count'] = 0
                item['approval_count'] = item.get('approval_count', 0) + count
                item['hook_count'] = count
                result[key] = item
        missing = [key for key in candidates if needs_history_notice(result.get(key) or {})]
        for key, notice in self.history.approval_notices(missing).items():
            result[key] = {**(result.get(key) or {'status':'unknown','turn_id':None}),
                           'approval_count':1, 'approvals':[{'kind':'notice'}]}
        return result

    def _owner_snapshot(self, timeout, candidates):
        """Return completed observations only. Slow owners finish in the background."""
        if not self.runtime or not hasattr(self.runtime,'execution_state'):
            return {}
        pending={}
        for identifier in candidates:
            future=self.reads.submit(self.read_executor,('execution',identifier),
                lambda key=identifier:self.runtime.execution_state(key),ttl=.75)
            if future is not None:
                pending[future]=identifier
        done,slow=wait(pending,timeout=timeout)
        result={pending[future]:future.result() for future in done
                if not future.cancelled() and not future.exception()}
        # A slow owner may *always* finish after this deadline but before the
        # next poll. Keep only its recent attention count while rechecking.
        # No stale turn, capabilities or actions are offered to the phone.
        for future in slow:
            key=pending[future]
            previous=self.reads.last_completed(('execution',key),max_age=20)
            if previous and previous.get('approval_count'):
                result[key]={'status':'unknown','turn_id':None,'checked_at':previous.get('checked_at'),
                             'approval_count':previous['approval_count']}
        return result

    def catalog_page(self, limit):
        options={'include_archived':limit is None,'include_children':limit is None,'journal':self.journal}
        if limit is not None:
            options['limit']=limit+1
        chats=self.history.list_threads(**options)
        more=limit is not None and len(chats)>limit
        chats=self.inbox.decorate(chats[:limit])
        # Bound search and large catalogs as well as the first phone page.
        budget = 40 * 1024
        for chat in chats:
            more_text = chat.pop('preview_more', '')
            if more_text and budget:
                chat['preview_more'] = more_text[:budget]
                budget -= len(chat['preview_more'])
        projects=self.history.list_projects(chats)
        return chats,projects,more

    def opening_rows(self):
        snapshot = self.inbox_preview
        if snapshot and time.monotonic() - snapshot[0] < 60:
            return snapshot[1]
        return []

    def catalog(self,limit,tag):
        before=self.history.catalog_revision(self.inbox,self.journal)
        if limit is None and tag=='"'+before+'"':
            return None,before
        # A small cache for overlapping phone reads. The key includes all
        # source files and receipts. No auth state or control decisions.
        if limit is not None and limit<=40:
            chats,projects,more=self.catalog_pages.get((limit,before),lambda:self.catalog_page(limit),ttl=3)
        else:
            chats,projects,more=self.catalog_page(limit)
        if limit is None:
            after=self.history.catalog_revision(self.inbox,self.journal)
            revision=after if before==after else None
        else:
            # Fingerprint the visible page so unrelated writes do not force a download.
            revision=hashlib.sha256(json.dumps([limit,chats,projects,more],sort_keys=True).encode()).hexdigest()
            if limit == 40:
                fields = ('id','title','workspace','project_key','preview','preview_role','last_activity_at','pinned')
                self.inbox_preview = (time.monotonic(), [
                    {key:chat.get(key) for key in fields} for chat in chats[:10]
                ])
            if tag=='"'+revision+'"':
                return None,revision
        return {'chats':chats,'projects':projects,'revision':revision,'has_more':more,
                'scope':'Local desktop history; cloud-only chats and other hosts are not included.'},revision

    def server_close(self):
        super().server_close()
        self.read_executor.shutdown(wait=False,cancel_futures=True)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def finish_creation(self,result,payload,owner):
        """Creation is checkpointed separately from first delivery; never create twice."""
        if result.get('state')!='created' or 'message' not in payload:return result
        result=dict(result);thread_id=result['thread_id'];photos=payload.get('photos',[])
        prior=self.server.journal.lookup('initial-'+payload['command_id'])
        if prior and not (prior.get('state') == 'rejected' and prior.get('retryable') is True):
            if prior.get('state') in ('sent','queued'):
                result['project_verified']=True
                if not result.get('desktop_opened'):
                    opened=self.server.journal.lookup('open-created-'+payload['command_id'])
                    if opened:result['desktop_opened']=opened['state']=='opened'
            return {**result,'delivery':prior}
        try:verified=self.server.new_chat.verify_target(thread_id,payload['target_id'])
        except (OSError,sqlite3.Error,RuntimeUnavailable):
            return {**result,'delivery':{'state':'pending','message':'Chat created. Waiting to verify its saved project; your question has not been sent.'}}
        if not verified:
            return {**result,'delivery':{'state':'blocked','message':'The selected project could not be verified. Open this chat and check its project before sending.'}}
        if payload.get('model'):
            try:
                saved = self.server.new_chat.metadata(thread_id)['model']
            except (OSError,sqlite3.Error,RuntimeUnavailable):
                saved = None
            if saved != payload['model']:
                return {**result,'delivery':{'state':'blocked','message':'The selected model was not confirmed. Your first message was not sent.'}}
        if (result.get('project_verified') is False or payload.get('model')) and not result.get('desktop_opened'):
            def open_verified():
                try:self.server.new_chat.opener(thread_id)
                except (OSError,subprocess.SubprocessError) as error:
                    raise ControlError('Open this chat on your Mac to start its queued question.',uncertain=True) from error
                return {'state':'opened'}
            opened=self.server.journal.execute('open-created-'+payload['command_id'],{'thread_id':thread_id},open_verified)
            result['desktop_opened']=opened['state']=='opened'
        result['project_verified']=True
        try:paths=self.server.photos.bind_draft(photos,'draft:'+payload['draft_id'],thread_id,owner) if photos else []
        except (PhotoError,OSError,sqlite3.Error):
            return {**result,'delivery':{'state':'blocked','message':'Chat created, but a draft photo is no longer available. Open this chat and attach the photo again; your question has not been sent.'}}
        live=self.server.runtime.capabilities(thread_id) if self.server.runtime else {}
        direct=bool(live.get('send_now'))
        if not direct and not payload.get('queue_if_offline'):
            return {**result,'delivery':{'state':'pending','message':'Chat created. Waiting for its desktop connection; your question and photos are kept.'}}
        message=payload['message'].strip() or 'Photo attached.'
        canonical={'thread_id':thread_id,'message':message,'photos':photos}
        def start():
            try:
                if photos:self.server.photos.submit(photos)
                if direct:
                    try:
                        return self.server.runtime.send_now(thread_id,message,photos=paths) if paths else self.server.runtime.send_now(thread_id,message)
                    except EarlierWorkPending as error:
                        if not payload.get('queue_if_offline'):
                            raise ControlError(str(error), retryable=True) from error
                receipt=self.server.bridge.send(thread_id,message,photos=paths) if paths else self.server.bridge.send(thread_id,message)
                if self.server.journal.pickup:
                    return {**receipt,'_wake_target':thread_id,'message':'First message queued on Mac. Waiting for pickup.'}
                receipt['message']='First message queued on your Mac.' if result.get('desktop_opened') else 'First message queued. Open this chat on your Mac to start it.'
                return receipt
            except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
        delivery=self.server.journal.execute('initial-'+payload['command_id'],canonical,start)
        return {**result,'delivery':delivery}

    def execution_state(self,thread):
        runtime=self.server.runtime
        if runtime and hasattr(runtime,'execution_state'):return runtime.execution_state(thread['id'])
        turn=thread.get('last_recorded_turn') or {}
        return {'status':'working' if turn.get('status')=='inProgress' else 'idle','turn_id':turn.get('turn_id')}

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *_):
        pass  # Conversation IDs, prompts and browser secrets never enter request logs.

    def invalidate_reads(self):
        if getattr(self,"_invalidate_reads",False):
            self.server.reads.clear()
            self._invalidate_reads=False

    def reply(self, code, value, mime="application/json", extra_headers=None, *, cache_control="no-store"):
        # Fence observational reads before the caller can consume a write reply.
        self.invalidate_reads()
        # Only vary transcript and inbox reads. Session and write replies stay uncompressed.
        if mime == "application/json" and code == 200 and self.path.partition('?')[0] in ('/api/chat','/api/chats'):
            data = json.dumps(value, separators=(',', ':')).encode()
            encodings = {token.strip().lower() for token in self.headers.get('Accept-Encoding','').split(',')}
            if len(data) >= 1024 and 'gzip' in encodings:
                data = gzip.compress(data, compresslevel=1, mtime=0)
                extra_headers = [*(extra_headers or []), ('Content-Encoding','gzip')]
        else:
            data = json.dumps(value).encode() if mime == "application/json" else value
        self.send_response(code)
        self.send_header("Content-Type", mime + ("; charset=utf-8" if mime.startswith('text/') or mime=='application/json' else ''))
        if code != 304: self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if not any(key.lower()=="content-security-policy" for key,_ in extra_headers or []):self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: https:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if self.server.remote:
            self.send_header("Strict-Transport-Security", "max-age=86400")
        if not any(key.lower() == 'set-cookie' for key, _ in extra_headers or []):
            self.send_session_cookie()
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            try:
                self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError,TimeoutError):
                # Navigation or a lost mobile connection can end a response.
                # The headers are already on the wire. Never send a second reply.
                self.close_connection=True

    def stream_media(self, identifier, role, version=None, *, thread=None):
        try:
            source = (self.server.responses.open_project(thread,identifier) if thread
                      else self.server.media.open_asset(identifier,role,version))
            with source as (stream, asset, info):
                size = info.st_size
                etag = '"' + (identifier if thread else asset['name'].split('.')[0]) + '"'
                modified = formatdate(info.st_mtime, usegmt=True)
                headers = [('Accept-Ranges', 'bytes'), ('ETag', etag), ('Last-Modified', modified)]
                if self.headers.get('If-None-Match') in (etag, '*'):
                    return self.reply(304, b'', asset['mime'], headers)
                first, last, code = 0, size - 1, 200
                requested = self.headers.get('Range') if self.command == 'GET' else None
                if requested and self.headers.get('If-Range', etag) in (etag, modified):
                    try: first, last = byte_range(requested, size)
                    except ValueError:
                        return self.reply(416, b'', asset['mime'], headers + [('Content-Range', f'bytes */{size}')])
                    code = 206
                    headers.append(('Content-Range', f'bytes {first}-{last}/{size}'))
                self.send_response(code)
                mime=asset['mime']
                self.send_header('Content-Type', mime + ('; charset=utf-8' if thread and mime.startswith('text/') else ''))
                self.send_header('Content-Length', str(max(0, last - first + 1)))
                self.send_header('Cache-Control', 'private, no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('X-Frame-Options', 'DENY')
                self.send_header('Referrer-Policy', 'no-referrer')
                policy="default-src 'none'; frame-ancestors 'none'; sandbox"
                if thread:
                    if mime=='text/html':
                        policy=REPORT_POLICY
                    elif mime=='image/svg+xml':
                        policy+="; style-src 'unsafe-inline'"
                    download = mime in ('application/zip','application/octet-stream','text/csv') or mime.startswith('application/vnd.')
                    disposition='attachment' if download else 'inline'
                    self.send_header('Content-Disposition',disposition+"; filename*=UTF-8''"+quote(asset['name'],safe=''))
                self.send_header('Content-Security-Policy',policy)
                if self.server.remote: self.send_header('Strict-Transport-Security', 'max-age=86400')
                self.send_session_cookie()
                if role == 'download':
                    self.send_header('Content-Disposition', f'attachment; filename="{identifier}{Path(asset["name"]).suffix}"')
                for name, value in headers: self.send_header(name, value)
                self.end_headers()
                if self.command == 'HEAD': return
                stream.seek(first)
                remaining = last - first + 1
                while remaining > 0:
                    chunk = stream.read(min(256 * 1024, remaining))
                    if not chunk: break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except BlockingIOError:
            return self.reply(503, {'error':'Two cloud files are loading. Try again shortly.'},extra_headers=[('Retry-After','5')])
        except (FileNotFoundError, ValueError, KeyError, sqlite3.Error):
            return self.reply(404, {'error': 'This media is unavailable. Reopen the chat and try again.'})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass  # A seek or closed player can cancel its previous stream.

    def do_HEAD(self):
        path = urlsplit(self.path).path
        if path in LEGACY_MEDIA_PATHS or path == '/api/media' or path.startswith(('/api/media/','/api/response/')):
            return self.do_GET()
        return self.reply(405, {'error': 'HEAD is available for media only.'})

    def valid_origin(self):
        host = self.headers.get("Host", "")
        origin = self.server.settings.origin() if self.server.settings else None
        expected = urlsplit(origin).netloc if self.server.remote and origin else f"127.0.0.1:{self.server.server_port}"
        if self.server.remote and (not origin or self.headers.get("X-Forwarded-Proto") != "https"):
            return False
        if host != expected:
            return False
        expected_origin = origin if self.server.remote else "http://" + expected
        request_origin = self.headers.get("Origin")
        if request_origin and request_origin != expected_origin:
            return False
        if self.server.remote and self.command == "POST" and request_origin != expected_origin:
            return False
        # An old clip bookmark is a document redirect without any media.
        # External links can navigate here just as they can to the homepage.
        path = urlsplit(self.path).path
        if self.command in ("GET", "HEAD") and (path in STATIC_FILES or path in LEGACY_MEDIA_PATHS):
            if self.headers.get("Sec-Fetch-Mode") == "navigate" and self.headers.get("Sec-Fetch-Dest") == "document":
                return True
        return self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none")

    def session(self):
        self._browser_cookie = None
        if not self.server.remote:
            return None
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            token = cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else None
            session = self.server.access.authenticate(token)
            if session:
                self._browser_cookie = (token, session['expires'])
            return session
        except (CookieError, ValueError):
            return None

    def browser_cookie(self, token, expires):
        now = self.server.access.clock()
        # Browsers limit persistent-cookie retention. Keep a never-expiring
        # token's cookie for a year, renewing it on authenticated requests.
        deadline = expires or now + MAX_SESSION_DAYS * DAY_SECONDS
        return f"{COOKIE_NAME}={token}; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age={max(0, int(deadline-now))}; Expires={formatdate(deadline, usegmt=True)}"

    def send_session_cookie(self):
        if self.server.remote and getattr(self, '_browser_cookie', None):
            self.send_header('Set-Cookie', self.browser_cookie(*self._browser_cookie))

    def read_payload(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= (PhotoStore.MAX_BYTES*4//3+1000 if self.path=='/api/photos' else 40000):
            raise ValueError("Invalid request size.")
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise ValueError("Expected an object.")
        return value

    def do_GET(self):
        self._browser_cookie = None
        if self.path == "/healthz" and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
            healthy = self.server.journal.healthy()
            return self.reply(200 if healthy else 503, {"ok": healthy, "authentication_required": self.server.remote, "gateway_version": 1, "server_pid": os.getpid()})
        if not self.valid_origin():
            return self.reply(403, {"error": "This origin is not enabled."})
        parsed = urlsplit(self.path)
        try:
            if parsed.path in LEGACY_MEDIA_PATHS:
                # Old shared links now open one item inside the regular chat viewer.
                # Never reflect arbitrary URL parameters in the redirect.
                match=re.fullmatch(r'item=([a-z0-9][a-z0-9-]{0,79})',parsed.query)
                location='/?media='+match[1] if match else '/'
                return self.reply(302,b'','text/plain',[('Location',location)])
            static = STATIC_FILES
            if parsed.path in static:
                filename, mime = static[parsed.path]
                build=web_build()
                versions=parse_qs(parsed.query,keep_blank_values=True).get('v')
                obsolete=filename!='index.html' and versions is not None and versions!=[build]
                if self.server.remote and self.command=='GET' and (filename=='index.html' or obsolete and filename=='app.js'):
                    # Capture a paired navigation even when no app code runs.
                    # Static files stay public and never carry Set-Cookie.
                    if self.headers.get('Cookie'):
                        try:
                            paired=self.session()
                            if paired:
                                self.server.inbox.phone_pages.start(paired['id'],'outdated' if obsolete else 'opening')
                        except sqlite3.Error:
                            pass
                        self._browser_cookie=None
                if obsolete:
                    # An old Home Screen document may still be running. Never
                    # execute a different bundle against its DOM or cache this
                    # recovery under the old immutable URL.
                    if filename.endswith('.css'):
                        return self.reply(200,b'',mime)
                    filename='startup.js'
                data=(ROOT/'web'/filename).read_bytes()
                if filename in ('index.html','startup.js'):
                    data=data.replace(b'__BUILD__',build.encode())
                if filename!='index.html' and parsed.query=='v='+build:
                    # Only public code addressed by this exact build is reusable.
                    return self.reply(200,data,mime,cache_control='private, max-age=86400, immutable')
                return self.reply(200,data,mime)
            session = self.session()
            if parsed.path == "/api/auth/status":
                ready=bool(session) if self.server.remote else True
                auth={'remote':self.server.remote,'authenticated':ready,'build':web_build()}
                if ready:
                    auth.update(csrf=session['csrf'] if session else self.server.csrf,draft_scope=session['id'] if session else 'mac')
                    if session:
                        outdated=self.headers.get('X-Companion-UI',auth['build'])!=auth['build']
                        auth['inbox_page']=self.server.inbox.phone_pages.start(session['id'],'outdated' if outdated else 'opening')
                    if self.headers.get('X-Companion-Inbox') == 'preview':
                        auth['opening_rows'] = self.server.opening_rows()
                return self.reply(200,auth)
            if self.server.remote and not session:
                return self.reply(401, {"error": "Pair this browser before viewing conversations.", "auth_required": True})
            if parsed.path.startswith('/api/response/'):
                project=re.fullmatch(r'/api/response/([A-Za-z0-9_-]{1,100})/project/([0-9]{1,19}_[0-9a-f]{64})',parsed.path)
                if project:
                    return self.stream_media(project[2],'project',thread=project[1])
                match=re.fullmatch(r'/api/response/([A-Za-z0-9_-]{1,100})/(shared|input|generated|output|snapshot|queued)/([A-Za-z0-9_-]{1,1000})(?:/([0-9]{1,3}))?',parsed.path)
                if not match:return self.reply(404,{'error':'Response unavailable.'})
                try:body,mime,filename=self.server.responses.response(*match.groups()[:3],int(match[4] or 0))
                except (KeyError,ValueError,OSError,sqlite3.Error):return self.reply(404,{'error':'Response unavailable.'})
                headers=[]
                if filename:
                    disposition='attachment' if mime in ('application/zip', 'text/csv') or mime.startswith('application/vnd.') else 'inline'
                    headers.append(('Content-Disposition', disposition + "; filename*=UTF-8''" + quote(filename,safe='')))
                if mime=='image/svg+xml':
                    headers.append(('Content-Security-Policy',"sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"))
                if mime=='text/html':
                    headers.append(('Content-Security-Policy',REPORT_POLICY))
                if mime.startswith(('audio/','video/')):
                    headers.append(('Accept-Ranges','bytes'))
                    requested=self.headers.get('Range')
                    if requested:
                        try:first,last=byte_range(requested,len(body))
                        except ValueError:return self.reply(416,b'',mime,extra_headers=[('Content-Range',f'bytes */{len(body)}')])
                        headers.append(('Content-Range',f'bytes {first}-{last}/{len(body)}'))
                        return self.reply(206,body[first:last+1],mime,extra_headers=headers)
                return self.reply(200,body,mime,extra_headers=headers)
            if parsed.path.startswith('/api/media/'):
                info=re.fullmatch(r'/api/media/([a-z0-9][a-z0-9-]{0,79})/info',parsed.path)
                if info:
                    try:
                        return self.reply(200,self.server.media.describe(info[1]))
                    except (FileNotFoundError,ValueError,KeyError):
                        return self.reply(404,{'error':'This video is unavailable.'})
                match = re.fullmatch(r'/api/media/([a-z0-9][a-z0-9-]{0,79})/(video|poster|captions|download)', parsed.path)
                if not match: return self.reply(404, {'error': 'Media unavailable.'})
                versions = parse_qs(parsed.query).get('v', [])
                if len(versions) > 1: return self.reply(404, {'error': 'Media unavailable.'})
                return self.stream_media(*match.groups(), versions[0] if versions else None)
            if parsed.path=='/api/photos/storage' and self.server.photos:
                return self.reply(200,self.server.photos.storage(session['id'] if session else 'local'))
            if parsed.path.startswith('/api/photos/') and self.server.photos:
                try:return self.reply(200,self.server.photos.read(parsed.path.removeprefix('/api/photos/'),session['id'] if session else 'local'),'image/jpeg')
                except (KeyError,FileNotFoundError):return self.reply(404,{'error':'Photo unavailable.'})
            if parsed.path == '/api/ready':
                result={'mode':'remote' if self.server.remote else 'local_preview',
                        'phone_setup_available':bool(self.server.access) and not self.server.remote,
                        'control':self.server.bridge.availability(),
                        'inbox_reads':self.server.inbox.recent_reads()}
                if session:
                    failed=self.headers.get('X-Companion-Inbox-Failed')
                    page=failed or self.headers.get('X-Companion-Rendered','')
                    if re.fullmatch('[a-f0-9]{16}',page) and self.headers.get('X-Companion-UI')==web_build():
                        self.server.inbox.phone_pages.rendered(session['id'],page,failed=bool(failed))
                elif self.server.access:
                    try:
                        active={device['id'] for device in self.server.access.devices()}
                        result['phone_inbox']=self.server.inbox.phone_pages.status(active)
                    except sqlite3.Error:
                        result['phone_inbox']='unknown'
                if not self.server.remote and isinstance(self.server.runtime,DesktopRuntime):
                    result['desktop_listener']=self.server.reads.get('desktop-listener',self.server.runtime.listener,ttl=10)
                return self.reply(200,result)
            if parsed.path == '/api/control/status' and not self.server.remote:
                from control import read_snapshot
                snapshot=self.server.reads.get('control',lambda:read_snapshot(ROOT),ttl=1)
                return self.reply(200, {'ok':True,'snapshot':snapshot})
            if parsed.path == "/api/status":
                origin = self.server.settings.origin() if self.server.settings else None
                account=self.server.account.snapshot() if self.server.account else {'usage':{'available':False,'weekly':[],'checked_at':None,'stale':False,'reason':'Account usage is unavailable in this viewer.'},'models':[]}
                candidates=self.server.history.active_candidates()
                execution=self.server.execution_snapshot(candidates=candidates)
                renders=self.server.history.render_progress(candidates)
                power=cached_power_state(summary=self.headers.get('X-Companion-Power')=='summary')
                return self.reply(200, {"build":web_build(),"renders":renders,"execution":execution,"mode": "remote" if self.server.remote else "local_preview", "remote_access": self.server.remote, "public_origin": origin, "phone_setup_available": bool(self.server.access) and not self.server.remote, "control": self.server.bridge.availability(), "draft_scope": session["id"] if session else "mac", "csrf": session["csrf"] if session else self.server.csrf, "power":power, "computer_use":computer_use_snapshot(ROOT/'.state'/'computer-use-check.json'), **account, "snapshot_at": int(time.time() * 1000)})
            if parsed.path == "/api/resources":
                try:
                    from mac_resources import snapshot as resource_snapshot
                    sample = self.server.reads.get("resources", lambda: resource_snapshot(ROOT), ttl=5)
                except (ImportError, OSError):
                    return self.reply(503, {"error": "Mac resources are unavailable."})
                # A paired browser can be revoked while waiting for CPU ticks.
                if self.server.remote and not self.session():
                    return self.reply(401, {"error": "Pair this browser again.", "auth_required": True})
                return self.reply(200, sample)
            if parsed.path=='/api/components':
                from control import read_snapshot
                snapshot=self.server.reads.get('control',lambda:read_snapshot(ROOT),ttl=1)
                return self.reply(200,{key:snapshot[key] for key in ('components','summary','tunnel','checked_at')})
            if parsed.path == "/api/devices" and not self.server.remote and self.server.access:
                return self.reply(200, {"devices": self.server.access.devices()})
            if parsed.path == "/api/remote/status" and not self.server.remote:
                return self.reply(200, {"gateway_port": self.server.gateway_port, "gateway_version": 1, "authentication_required": True, "public_origin": self.server.settings.origin() if self.server.settings else None})
            if parsed.path == "/api/chats":
                limit_arg=parse_qs(parsed.query).get('limit')
                limit=None
                if limit_arg:
                    if len(limit_arg)!=1 or not re.fullmatch(r'[1-9][0-9]{0,2}',limit_arg[0]):raise ValueError('Invalid catalog limit.')
                    limit=int(limit_arg[0])
                with self.server.inbox.measure_read():
                    tag=self.headers.get('If-None-Match','').removeprefix('W/')
                    value,revision=self.server.catalog(limit,tag)
                headers=[('Vary','Accept-Encoding')]
                if revision:headers.append(('ETag','W/"'+revision+'"'))
                if value is None:
                    return self.reply(304,b'',"text/plain",extra_headers=headers)
                return self.reply(200,value,extra_headers=headers)
            if parsed.path == '/api/chat-targets':
                available=bool(self.server.new_chat and self.server.bridge.availability()['available'])
                targets=self.server.new_chat.targets() if available else []
                for target in targets:target['name']=redact(target['name'])
                return self.reply(200,{'available':available,'targets':targets})
            if parsed.path=='/api/chats/creation':
                identity=parse_qs(parsed.query).get('id',[''])[0]
                if not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',identity):raise ValueError('Invalid creation request.')
                result=self.server.journal.lookup(identity)
                if not result or result.get('state')!='created':return self.reply(200,{'state':'unknown','message':'Check Recent for the previous chat before starting another.'})
                return self.reply(200,{**result,'delivery':self.server.journal.lookup('initial-'+identity)})
            if parsed.path == '/api/chat/connection':
                identifier = parse_qs(parsed.query).get('id', [''])[0]
                if not THREAD_ID.fullmatch(identifier):
                    raise ValueError('Invalid chat ID.')
                runtime = self.server.runtime
                if not runtime or not self.server.bridge.availability()['available']:
                    return self.reply(200, {'connected': False, 'stage': 'unavailable'})
                return self.reply(200, runtime.connection(identifier))
            if parsed.path == "/api/chat":
                query = parse_qs(parsed.query)
                thread_id = query.get("id", [""])[0]
                cursor = query.get("before",[None])[0]
                if cursor is not None and not re.fullmatch(r"[1-9][0-9]{0,18}",cursor):
                    raise ValueError("Invalid history cursor.")
                marker = None
                hint = self.headers.get('X-Companion-Watch', '')
                if cursor is None and self.headers.get('If-None-Match') and re.fullmatch(r'now|[0-9a-f]{24}', hint):
                    marker = self.server.history.chat_watch(thread_id, hint)
                    # A browser can be revoked while the request is waiting.
                    if hint != 'now' and self.server.remote and not self.session():
                        return self.reply(401, {"error":"Pair this browser again.", "auth_required":True})
                value = self.server.history.read_thread(thread_id,before=int(cursor) if cursor is not None else None,journal=self.server.journal)
                value['responses']=self.server.responses.listing(thread_id) if cursor is None else []
                value['queue_recovery']=self.server.runtime.queue_recovery(thread_id,redact) if self.server.runtime and hasattr(self.server.runtime,'queue_recovery') else []
                value['questions'] = self.server.journal.question_status(thread_id, value['questions'], self.server.history.queue_contains)
                value["control"] = self.server.bridge.describe(thread_id)
                for question in value['questions']:
                    if self.server.journal.answers.ready(answer_identity(thread_id,question)):
                        question['receiver_ready']=True
                value['control']['model_copy']=bool(self.server.new_chat and value['control']['available'] and not value['subagent'])
                value['control']['queue_and_open']=bool(self.server.new_chat and value['control']['available'])
                runtime=self.server.runtime
                if runtime and value['control']['available'] and not value['archived']:
                    if cursor is None and isinstance(runtime, DesktopRuntime):
                        def read_messages(turns):
                            merge_tail(value['messages'],owner_tail(turns,self.server.history.public_text))
                        live=runtime.capabilities(thread_id,on_transcript=read_messages)
                    else:
                        live=runtime.capabilities(thread_id)
                else:
                    live={'steer':False,'model_selection':False,'reason':SharedRuntime.REASON}
                if self.server.permissions and value['control']['available'] and not value['archived']:
                    waiting = self.server.permissions.views(thread_id)
                    live = {**live, 'permission_channel':True}
                    if waiting:
                        execution = dict(live.get('execution') or {'status':'unknown','turn_id':None})
                        execution['approvals'] = waiting + [v for v in execution.get('approvals', []) if v.get('kind') != 'notice']
                        execution['approval_count'] = len(execution['approvals'])
                        execution['hook_count'] = len(waiting)
                        live = {**live, 'execution':execution}
                execution = live.get('execution') or {}
                if not value['archived'] and needs_history_notice(execution):
                    notice = self.server.history.approval_notices([thread_id]).get(thread_id)
                    if notice:
                        live = {**live, 'execution':{**execution, 'approval_count':1, 'approvals':[notice]}}
                value['control']['live']=live
                active_questions=execution.get('async_question_ids')
                if execution.get('turn_id') and execution['turn_id']!=(value.get('last_recorded_turn') or {}).get('turn_id'):
                    value['questions']=[]
                elif isinstance(active_questions,list):
                    value['questions']=[q for q in value['questions'] if q['id'] in active_questions]
                for approval in value['control']['live'].get('execution',{}).get('approvals',[]):
                    if approval.get('kind') == 'notice':continue
                    attempt=self.server.journal.lookup('approval-'+approval_digest([thread_id,approval['id'],approval['revision']]))
                    if attempt:approval['response_state']=attempt['state'];approval['response_message']=attempt['message']
                if value["archived"]:
                    value["control"]={"available":False,"reason":"Archived conversation. Restore it in the desktop app before queueing a follow-up."}
                value['responses']+=self.server.responses.output_links(thread_id,value['messages'])
                value['responses']+=self.server.responses.project_links(thread_id,value['messages'],value['details']['folder'],value['responses'])
                if cursor is None:
                    value['responses']+=self.server.responses.recorded_previews(thread_id)
                # Revalidate live controls on every read, but avoid re-sending an unchanged transcript.
                witness={**value};witness.pop('snapshot_at',None)
                control={**value['control']};live={**control.get('live',{})};execution={**live.get('execution',{})}
                checked=execution.pop('checked_at',0);live['execution']=execution;control['live']=live;witness['control']=control
                revision='W/"'+hashlib.sha256(json.dumps(witness,sort_keys=True).encode()).hexdigest()+'"'
                headers=[('Vary','Accept-Encoding'),('ETag',revision),('X-Companion-Execution-Checked-At',str(checked))]
                if marker:headers.append(('X-Companion-Watch',marker))
                if self.headers.get('If-None-Match')==revision:return self.reply(304,b'',"text/plain",extra_headers=headers)
                return self.reply(200, value,extra_headers=headers)
            return self.reply(404, {"error": "Not found."})
        except KeyError:
            return self.reply(404, {"error": "Chat not found."})
        except (ValueError,TypeError):
            return self.reply(400, {"error": "Invalid conversation history request."})
        except (BrokenPipeError,ConnectionResetError):
            # A phone navigation can cancel a read in the middle of the body.
            self.close_connection=True
        except (sqlite3.Error, OSError):
            return self.reply(503, {"error": "Local history is unavailable or its schema has changed. No data was modified."})

    def do_POST(self):
        self._browser_cookie = None
        if not self.valid_origin():
            return self.reply(403, {"error": "This origin is not enabled."})
        self._invalidate_reads=False
        try:
            if self.path == "/api/auth/login" and self.server.remote:
                payload = self.read_payload()
                try:
                    token, session = self.server.access.exchange(payload.get("code"), payload.get("name"))
                except PairingError as error:
                    return self.reply(429 if error.limited else 401, {"error": str(error)}, extra_headers=[("Retry-After", "300")] if error.limited else [])
                cookie = self.browser_cookie(token, session['expires'])
                return self.reply(200, {"authenticated": True}, extra_headers=[("Set-Cookie", cookie)])
            session = self.session()
            if self.server.remote and not session:
                return self.reply(401, {"error": "Pair this browser before sending instructions.", "auth_required": True})
            csrf = session["csrf"] if session else self.server.csrf
            if not secrets.compare_digest(self.headers.get("X-Companion-CSRF", ""), csrf):
                return self.reply(403, {"error": "Refresh this page before making changes."})
            self._invalidate_reads=True
            client_build=self.headers.get('X-Companion-UI')
            if client_build and client_build!=web_build():
                return self.reply(409,{'error':'Companion was updated. Reload this tab before sending. Your instruction has not been submitted.','update_required':True})
            if self.path == '/api/command/prepare':
                self._invalidate_reads = False
                if self.read_payload() != {}:
                    raise ValueError('Preparation takes no message or chat data.')
                if not self.server.bridge.availability()['available']:
                    return self.reply(409, {'error':'Queueing is unavailable.'})
                return self.reply(200, {'prepared': self.server.bridge.prepare_queue()})
            if self.path=='/api/chat/connect':
                payload=self.read_payload();thread=self.server.history.read_thread(payload['thread_id'])
                if thread['archived'] or not self.server.new_chat or not self.server.bridge.availability()['available']:
                    return self.reply(409,{'error':'Restore this chat or reconnect the desktop service first.'})
                try:self.server.new_chat.opener(thread['id'])
                except (OSError,subprocess.SubprocessError):return self.reply(503,{'error':'The desktop app could not open this chat. Your messages have not been sent.'})
                return self.reply(200,{'state':'opening','message':'Opening this chat in the desktop app. Live controls will reconnect as it loads.'})
            if self.path=='/api/photos/drafts/remove':
                if not self.server.photos or not self.server.bridge.availability()['available']:raise PhotoError('Photo changes are unavailable in this viewer.')
                payload=self.read_payload()
                self.server.photos.remove_draft(payload.get('photo_id'),session['id'] if session else 'local')
                return self.reply(200,{'removed':True})
            if self.path == '/api/chats/create':
                if not self.server.new_chat or not self.server.bridge.availability()['available']:
                    return self.reply(409,{'error':'New chat is unavailable in this viewer.'})
                payload=self.read_payload()
                if set(payload)-{'command_id','target_id','title','message','photos','draft_id','queue_if_offline','model'}:raise ValueError('Unexpected creation fields.')
                model=payload.get('model')
                if 'model' in payload and ('message' not in payload or not isinstance(model,str) or not 1<=len(model)<=100):
                    raise ValueError('Invalid model for this chat.')
                if 'queue_if_offline' in payload and ('message' not in payload or not isinstance(payload['queue_if_offline'],bool)):raise ValueError('Invalid first message delivery option.')
                identity=payload.get('command_id');target_id=payload.get('target_id');title=payload.get('title','')
                if not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',identity) or not isinstance(target_id,str):
                    raise ValueError('Invalid creation request.')
                owner=session['id'] if session else 'local'
                canonical={'operation':'create_chat','target_id':target_id,'title':title}
                if 'message' in payload:
                    message=payload['message'];photos=payload.get('photos',[]);draft_id=payload.get('draft_id')
                    if not isinstance(message,str) or len(message)>8000 or not message.strip() and not photos or title or not isinstance(draft_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',draft_id):raise ValueError('Write a question or attach a photo to start this chat.')
                    if not isinstance(photos,list) or len(photos)>PhotoStore.MAX_PHOTOS or any(not isinstance(i,str) or not re.fullmatch(r'[a-f0-9]{32}',i) for i in photos):raise ValueError('Invalid draft photos.')
                    if photos:
                        if not self.server.photos:raise ValueError('Photos are unavailable.')
                        previous=self.server.journal.lookup(identity)
                        if previous is None:self.server.photos.resolve(photos,'draft:'+draft_id,owner)
                    title=prompt_title(redact(message),bool(photos))
                    canonical.update(title=title,message=message,photos=photos,draft_id=draft_id,owner=owner)
                    if payload.get('queue_if_offline'):canonical['queue_if_offline']=True
                if model:canonical['model']=model
                def create_chat():
                    # Validate only new requests. A lost acknowledgement must still
                    # resolve to the original receipt if the catalog later changes.
                    if model:
                        models=self.server.account.snapshot()['models'] if self.server.account else []
                        if not any(item['id']==model for item in models):
                            raise ControlError('That model is unavailable. Choose a different model or Mac default.')
                    try:
                        if model:return self.server.new_chat.create(target_id,title,model=model)
                        return self.server.new_chat.create(target_id,title)
                    except ValueError as error:raise ControlError(str(error)) from error
                    except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
                result=self.server.journal.execute(identity,canonical,create_chat)
                result=self.finish_creation(result,payload,owner)
                return self.reply(200 if result['state']=='created' else 409,result)
            if self.path=='/api/chat/rename':
                payload=self.read_payload();thread=self.server.history.read_thread(payload['thread_id'])
                if set(payload)-{'command_id','thread_id','title'}:raise ValueError('Unexpected rename fields.')
                identity=payload.get('command_id')
                if not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',identity):raise ValueError('Invalid request ID.')
                if not self.server.new_chat or not self.server.bridge.availability()['available']:return self.reply(409,{'error':'Renaming is unavailable in this viewer.'})
                def rename():
                    try:return self.server.new_chat.rename(thread['id'],payload.get('title'))
                    except ValueError as error:raise ControlError(str(error)) from error
                    except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
                result=self.server.journal.execute(identity,{'operation':'rename',**payload},rename)
                return self.reply(200 if result['state']=='updated' else 409,result)
            if self.path=='/api/chat/archive':
                return self.archive_chat(self.read_payload())
            if self.path in ('/api/photos','/api/photos/remove'):
                if not self.server.photos or not self.server.bridge.availability()['available']:return self.reply(409,{'error':'Photo attachments are unavailable in this viewer.'})
                payload=self.read_payload();owner=session['id'] if session else 'local'
                if 'draft_id' in payload:
                    identity=payload['draft_id']
                    if not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',identity) or 'thread_id' in payload:raise ValueError('Invalid photo draft.')
                    scope='draft:'+identity
                else:
                    thread=self.server.history.read_thread(payload['thread_id']);scope=thread['id']
                    if thread['archived']:return self.reply(409,{'error':'Restore this chat before adding a photo.'})
                if self.path.endswith('/remove'):
                    self.server.photos.remove(payload.get('photo_id'),scope,owner)
                    return self.reply(200,{'removed':True})
                return self.reply(200,self.server.photos.upload(scope,owner,payload.get('data_url'),payload.get('name')))
            if self.path == "/api/auth/logout" and self.server.remote:
                self.server.access.revoke(session["id"])
                return self.reply(200, {"authenticated": False}, extra_headers=[("Set-Cookie", f"{COOKIE_NAME}=; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")])
            if self.path == "/api/pairing" and not self.server.remote and self.server.access:
                return self.reply(200, self.server.access.create_pairing())
            if self.path == "/api/pairing/cancel" and not self.server.remote and self.server.access:
                self.server.access.cancel_pairing()
                return self.reply(200, {"cancelled": True})
            if self.path == "/api/devices/revoke" and not self.server.remote and self.server.access:
                payload = self.read_payload()
                device_id = payload.get("device_id")
                if not isinstance(device_id, str) or not re.fullmatch(r"[a-f0-9]{24}", device_id):
                    raise ValueError("Invalid device.")
                self.server.access.revoke(device_id)
                return self.reply(200, {"revoked": True})
            if self.path == '/api/read-state':
                payload=self.read_payload()
                revision=payload.get('revision')
                if payload.get('operation') not in ('read','unread'):raise ValueError('Invalid read operation.')
                accepted=self.server.inbox.mark_current(payload['thread_id'],revision,lambda:self.server.history.current_message_revision(payload['thread_id']),payload['operation']=='unread')
                if not accepted:
                    return self.reply(409,{'error':'This conversation has newer messages. Refresh before marking it read.'})
                return self.reply(200,{'updated':True})
            if self.path == '/api/approvals/respond':
                payload=self.read_payload()
                thread_id=payload.get('thread_id');identity=payload.get('approval_id');revision=payload.get('revision');choice=payload.get('choice');answers=payload.get('answers',{})
                if not isinstance(thread_id,str) or not THREAD_ID.fullmatch(thread_id) or any(not isinstance(v,str) or not re.fullmatch(r'[a-f0-9]{64}',v) for v in (identity,revision)) or choice not in ('allow','session','decline','cancel','reply') or not isinstance(answers,dict):raise ValueError('Invalid approval response.')
                if set(payload)-{'thread_id','approval_id','revision','choice','answers'}:raise ValueError('Unexpected approval fields.')
                if not self.server.bridge.availability()['available']:return self.reply(409,{'error':'Approval responses are disabled in this viewer.'})
                hook = self.server.permissions if identity.startswith(permission_bridge.PREFIX) else None
                if not hook and (not self.server.runtime or not hasattr(self.server.runtime,'respond_approval')):return self.reply(409,{'error':'Live approvals are disconnected. Open this chat on your Mac.'})
                # Reject forged choices before claiming the one decision slot.
                if hook:
                    view = next((v for v in hook.views(thread_id) if v['id']==identity and v['revision']==revision),None)
                    if view and (answers or not any(c['id']==choice for c in view['choices'])):
                        return self.reply(409,{'error':'That response is unavailable for this request.'})
                canonical={'thread_id':thread_id,'approval_id':identity,'revision':revision,'choice':choice,'answers':answers}
                def respond():
                    try:
                        if hook:
                            return hook.respond(thread_id,identity,revision,choice,answers)
                        return self.server.runtime.respond_approval(thread_id,identity,revision,choice,answers)
                    except ApprovalChanged as error:raise ControlError(str(error)) from error
                    except (RuntimeUnavailable,OSError,ValueError,KeyError) as error:raise ControlError('Approval delivery is unconfirmed. Check the prompt on your Mac; this response will not be resent automatically.',uncertain=True) from error
                try:result=self.server.journal.execute('approval-'+approval_digest([thread_id,identity,revision]),canonical,respond)
                except ValueError:return self.reply(409,{'error':'A response was already submitted for this request. Refresh and check its status.'})
                return self.reply(200 if result['state']=='answered' else 409,result)
            if self.path in ('/api/questions/wait','/api/questions/received'):
                # Local command-line reader only. A paired browser can submit
                # an answer but can never subscribe to or acknowledge it.
                self._invalidate_reads=False
                if self.server.remote or self.headers.get('Origin') or self.headers.get('Sec-Fetch-Site'):
                    return self.reply(403,{'error':'Local reader only.'})
                payload=self.read_payload()
                journal=self.server.journal
                if self.path.endswith('/received'):
                    return self.reply(200,{'received':journal.answers.acknowledge(payload['receipt'])})
                thread_id=payload['thread_id']
                if not isinstance(thread_id,str) or not THREAD_ID.fullmatch(thread_id):raise ValueError()
                thread=self.server.history.read_thread(thread_id)
                turn=(thread.get('last_recorded_turn') or {}).get('turn_id')
                if not turn or thread['archived'] or thread['subagent'] or payload.get('turn_id',turn)!=turn:
                    return self.reply(200,{'done':True})
                questions=journal.question_status(thread_id,thread['questions'])
                ids=[answer_identity(thread_id,q) for q in questions if q['delivery']=='unanswered']
                if not ids:
                    if thread['last_recorded_turn'].get('status')=='inProgress':
                        return self.reply(200,{'done':True,'turn_id':turn,'indexing':True})
                    return self.reply(200,{'done':True})
                seconds=payload.get('seconds',8)
                if not isinstance(seconds,(float,int)) or not 0<seconds<=8:raise ValueError()
                return self.reply(200,{'turn_id':turn,'remaining':len(ids),**journal.answers.wait(ids,seconds)})
            if self.path == '/api/questions/answer':
                payload=self.read_payload()
                thread_id=payload.get('thread_id');question_id=payload.get('question_id');revision=payload.get('revision');answer=payload.get('answer')
                if not isinstance(thread_id,str) or not THREAD_ID.fullmatch(thread_id) or not isinstance(question_id,str) or len(question_id)>500 or not isinstance(revision,str) or not re.fullmatch(r'[a-f0-9]{64}',revision):
                    raise ValueError('Invalid question.')
                if not isinstance(answer,str) or not 1<=len(answer.strip())<=4000:raise ValueError('Invalid answer.')
                canonical={'thread_id':thread_id,'question_id':question_id,'revision':revision,'answer':answer.strip()}
                identity=answer_identity(thread_id,{'id':question_id,'revision':revision})
                # The question identity deduplicates replies across devices and service restarts.
                if not self.server.bridge.availability()['available']:
                    return self.reply(409,{'error':self.server.bridge.availability()['reason']})
                def send_answer():
                    thread=self.server.history.read_thread(thread_id)
                    question=next((q for q in thread['questions'] if q['id']==question_id and q['revision']==revision),None)
                    if thread['archived'] or question is None:
                        raise ControlError('This question was answered, changed, or archived. Refresh before replying.')
                    if question['delivery']=='queued':
                        raise ControlError('A reply to this question is already in the desktop queue. Check the chat before replying again.')
                    envelope=answer_envelope(question,canonical['answer'])
                    live=self.server.runtime.capabilities(thread_id) if self.server.runtime else {}
                    turn=thread['last_recorded_turn']['turn_id']
                    receiver=self.server.journal.answers
                    if not (live.get('steer') or live.get('send_now') or receiver.ready(identity)) and self.server.new_chat:
                        # Try loading the exact chat before dispatch. Never put a
                        # blocking answer behind the turn that needs it.
                        try:self.server.new_chat.opener(thread_id)
                        except (OSError,subprocess.SubprocessError):pass
                        else:
                            deadline=time.monotonic()+.8
                            while time.monotonic()<deadline:
                                if receiver.ready(identity) or not self.server.runtime:break
                                time.sleep(.15)
                                live=self.server.runtime.capabilities(thread_id)
                                if live.get('steer') or live.get('send_now') or live.get('connected'):break
                    execution=live.get('execution') or {}
                    active_questions=execution.get('async_question_ids')
                    # Connection checks may take seconds. A normal laptop reply,
                    # queued answer, archive or turn change can arrive meanwhile.
                    latest=self.server.history.read_thread(thread_id)
                    if (isinstance(active_questions,list) and question_id not in active_questions
                            or execution.get('turn_id') and execution['turn_id']!=turn
                            or latest['archived'] or (latest.get('last_recorded_turn') or {}).get('turn_id')!=turn
                            or not any(q['id']==question_id and q['revision']==revision and q['delivery']=='unanswered'
                                       for q in latest['questions'])):
                        raise ControlError('This question is no longer open on your Mac. Refresh before replying.')
                    try:
                        if live.get('steer'):
                            result=self.server.runtime.steer(thread_id,envelope,turn)
                            if result.get('turn_id')!=turn or result.get('state')!='steered':
                                raise ControlError('The active turn changed. Check your Mac before trying again.',uncertain=True)
                            result['message']='Your answer was accepted by the active desktop turn.'
                        elif live.get('send_now'):
                            result=self.server.runtime.send_now(thread_id,envelope)
                            result['message']='Your answer was sent and the next desktop turn started.'
                        elif receiver.deliver(identity,question_replies(envelope)[0]):
                            result={'state':'received','message':'The waiting agent received your reply on the Mac.'}
                        else:
                            raise ControlError('Not sent. No reader is listening. Answer on the Mac or retry when connected. For future chats, run python3 manage.py enable-mobile-answers in the Companion folder on the Mac.',retryable=True)
                    except TimeoutError as error:
                        raise ControlError('Receipt unconfirmed. Check your Mac before trying again.',uncertain=True) from error
                    except QueueNotClaimed as error:raise ControlError(str(error),retryable=True) from error
                    except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
                    return result
                try:result=self.server.journal.execute(identity,canonical,send_answer)
                except ValueError:return self.reply(409,{'error':'A different reply was already submitted for this question. Check the chat before sending again.'})
                return self.reply(200 if result['state'] in ('received','steered','sent') else 409,result)
            if self.path in ('/api/queue/edit','/api/queue/delete'):
                payload=self.read_payload();thread=self.server.history.read_thread(payload['thread_id']);identity=payload.get('queue_id');revision=payload.get('revision');request_id=payload.get('command_id')
                if not isinstance(identity,str) or not THREAD_ID.fullmatch(identity) or not isinstance(revision,str) or not re.fullmatch(r'[a-f0-9]{64}',revision) or not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',request_id):raise ValueError('Invalid queue request.')
                if thread['archived'] or not self.server.bridge.availability()['available']:return self.reply(409,{'error':'Queue changes are unavailable for this chat.'})
                editing=self.path.endswith('/edit');message=payload.get('message')
                if editing and (not isinstance(message,str) or len(message.strip())>8000):raise ValueError('Keep the message under 8,000 characters.')
                def change_queue():
                    try:
                        item=self.server.history.queue_item(thread['id'],identity)
                        if item['revision']!=revision:raise ControlError('This queued message changed. Refresh before editing or deleting it.',retryable=True)
                        updated=message.strip() if editing else None
                        if editing:
                            if not updated and not item.get('photos'):raise ControlError('Add a message before saving.')
                            answers=question_replies(item['text'])
                            if len(answers)>1:raise ControlError('Edit this multi-question reply on your Mac.')
                            if answers:
                                if len(updated)>4000:raise ControlError('Keep your answer under 4,000 characters.')
                                updated=answer_envelope({'id':answers[0]['questionItemId'],'title':answers[0]['question']},updated)
                        return change_queued_message(thread['id'],item,updated,executable=self.server.bridge.executable,recovery=getattr(self.server.runtime,'promotions',None))
                    except KeyError:raise ControlError('This message is no longer queued. Refresh the chat.')
                    except QueueNotClaimed as error:raise ControlError(str(error),retryable=True) from error
                    except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
                result=self.server.journal.execute(request_id,{'operation':self.path,**payload},change_queue,reconcile_queue_id=identity)
                return self.reply(200 if result['state'] in ('updated','deleted') else 409,result)
            if self.path in ('/api/queue/steer','/api/queue/send'):
                payload=self.read_payload();thread=self.server.history.read_thread(payload['thread_id']);identity=payload.get('queue_id');revision=payload.get('revision');expected=payload.get('expected_turn_id')
                if not isinstance(identity,str) or not THREAD_ID.fullmatch(identity) or not isinstance(revision,str) or not re.fullmatch(r'[a-f0-9]{64}',revision):raise ValueError('Invalid queued message.')
                if not self.server.runtime or not hasattr(self.server.runtime,'promote_queued') or thread['archived'] or not self.server.bridge.availability()['available']:
                    return self.reply(409,{'error':'Live queue promotion is unavailable for this chat.'})
                turn=thread.get('last_recorded_turn') or {}
                if self.path.endswith('/send'):
                    expected=None
                elif not isinstance(expected,str) or not THREAD_ID.fullmatch(expected):
                    raise ValueError('Refresh to obtain the live active turn.')
                request_id='promote-'+hashlib.sha256((thread['id']+identity+revision).encode()).hexdigest()
                canonical={'thread_id':thread['id'],'queue_id':identity,'revision':revision}
                def promote():
                    try:
                        item=self.server.history.queue_item(thread['id'],identity)
                        if item['revision']!=revision:raise ControlError('This queued message was edited. Refresh before steering it.')
                        return self.server.runtime.promote_queued(thread['id'],item,expected)
                    except KeyError:raise ControlError('This message is no longer queued. Check the conversation.')
                    except QueueNotClaimed as error:raise ControlError(str(error),retryable=True) from error
                    except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
                result=self.server.journal.execute(request_id,canonical,promote,reconcile_queue_id=identity)
                return self.reply(200 if result['state'] in ('sent','steered') else 409,result)
            if self.path == '/api/queue/recovery/dismiss':
                payload=self.read_payload();thread=self.server.history.read_thread(payload['thread_id']);identity=payload.get('queue_id')
                if not isinstance(identity,str) or not THREAD_ID.fullmatch(identity):raise ValueError('Invalid recovery item.')
                if not self.server.runtime or not getattr(self.server.runtime,'promotions',None):return self.reply(409,{'error':'Recovery controls are unavailable.'})
                self.server.runtime.promotions.dismiss(thread['id'],identity)
                return self.reply(200,{'dismissed':True})
            if self.path in ('/api/model','/api/model/copy'):
                return self.change_chat_model(self.read_payload(),copying=self.path.endswith('/copy'))
            if self.path not in ("/api/command", "/api/command/receipt"):
                return self.reply(404, {"error": "Not found."})
            payload = self.read_payload()
            thread_id = payload["thread_id"]
            if not isinstance(thread_id, str) or not THREAD_ID.fullmatch(thread_id):
                raise ValueError("Invalid chat ID.")
            with self.server.journal.in_order(('chat', thread_id)):
                return self.submit_instruction(thread_id, payload, session)
        except PhotoError as error:
            return self.reply(400,{'error':str(error)})
        except KeyError:
            return self.reply(400, {"error": "Missing fields or unknown chat."})
        except (ValueError, TypeError, AttributeError):
            return self.reply(400, {"error": "Invalid command request."})
        except (sqlite3.Error, OSError):
            return self.reply(503, {"error": "The local command service is unavailable. Check the desktop before resending."})
        finally:
            self.invalidate_reads()


    def change_chat_model(self, payload, *, copying):
        fields = {'thread_id','command_id','model','effort'}
        if copying:
            fields.update(('turn_id','confirmed'))
            turn_id = payload.get('turn_id')
            if payload.get('confirmed') is not True or not isinstance(turn_id,str) or not THREAD_ID.fullmatch(turn_id):
                raise ValueError('Confirm the conversation to copy.')
        identity, thread_id = payload.get('command_id'), payload.get('thread_id')
        if (set(payload)-fields or not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',identity)
                or not isinstance(thread_id,str) or not THREAD_ID.fullmatch(thread_id)):
            raise ValueError('Invalid model request.')
        if not self.server.bridge.availability()['available'] or not (self.server.new_chat if copying else self.server.runtime):
            return self.reply(409,{'error':'Model changes are unavailable in this viewer.'})
        models = self.server.account.snapshot()['models'] if self.server.account else []
        model, effort = payload.get('model'), payload.get('effort')
        choice = next((item for item in models if item['id']==model),None)
        if not choice or (copying or effort is not None) and effort not in choice['efforts']:
            raise ValueError('Unknown model or reasoning effort.')

        def change():
            history = self.server.history
            thread = history.read_thread(thread_id)
            if thread['archived'] or thread['subagent']:
                raise ControlError('Choose an active main chat to change the model.')
            if copying:
                turn = thread.get('last_recorded_turn') or {}
                if (turn.get('turn_id') != turn_id or turn.get('status') != 'completed'
                        or history.recorded_work_pending(thread_id)):
                    raise ControlError('The chat changed or has pending work. Refresh before copying.')
                try:
                    return self.server.new_chat.copy_with_model(thread_id,turn_id,model,effort,thread['title'])
                except (RuntimeUnavailable,OSError,sqlite3.Error,ValueError,KeyError,TypeError,AttributeError) as error:
                    raise ControlError('Copy unconfirmed. Check Recent on your Mac before trying again.',uncertain=True) from error
            try:
                return self.server.runtime.set_model(thread_id,model,effort)
            except (RuntimeUnavailable,OSError,ValueError,TypeError,AttributeError) as error:
                raise ControlError('Could not verify this change. Check the model on your Mac.',uncertain=True) from error

        canonical = {'operation':'model_copy',**payload} if copying else payload
        result = self.server.journal.execute(identity,canonical,change)
        expected = 'created' if copying else 'updated'
        return self.reply(200 if result['state']==expected else 409,result)

    def archive_chat(self, payload):
        identity, thread_id = payload.get('command_id'), payload.get('thread_id')
        check_only = payload.get('check_only', False)
        if not isinstance(check_only, bool):
            raise ValueError('Invalid archive request.')
        if not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',identity):
            raise ValueError('Invalid request ID.')
        if not isinstance(thread_id,str) or not THREAD_ID.fullmatch(thread_id):
            raise ValueError('Invalid chat ID.')
        if not self.server.new_chat or not self.server.bridge.availability()['available']:
            return self.reply(409, {'state':'rejected','message':'Archiving is unavailable in this viewer.'})
        history, journal = self.server.history, self.server.journal
        canonical = {'operation':'archive','thread_id':thread_id}
        archived = {'state':'archived','message':'Chat archived.'}
        unconfirmed = 'The Mac hasn’t confirmed the archive yet. Check status to see whether it finished.'

        def archive():
            thread = history.read_thread(thread_id)
            if thread['subagent']:
                raise ControlError('Only main chats can be archived from Companion.')
            if thread['archived']:
                return archived
            if history.recorded_work_pending(thread_id) or self.execution_state(thread)['status']=='working':
                raise ControlError('Wait for this chat and its queue to finish before archiving.')
            try:
                self.server.new_chat.archive(thread_id)
            except RpcRejected as error:
                if history.is_archived(thread_id):
                    return archived
                if error.active_writer:
                    raise ControlError('Codex still has this chat open on your Mac. Archive it in the Mac app.') from error
                raise ControlError('The Mac declined the archive. Try again or archive the chat in the Mac app.') from error
            except (RuntimeUnavailable, OSError):
                # The request may have reached Codex. Check saved state before reporting uncertainty.
                pass
            if history.wait_for_archive(thread_id):
                return archived
            raise ControlError(unconfirmed, uncertain=True)

        with journal.in_order(('chat', thread_id)):
            previous = journal.lookup(identity, canonical)
            if check_only or (previous and previous['state']=='unknown'):
                self._invalidate_reads = False
                if history.is_archived(thread_id):
                    return self.reply(200, archived)
                if previous is None:
                    return self.reply(200, {'state':'missing','message':'Your Mac did not receive the archive request. Try again.'})
                if previous['state']=='archived':
                    return self.reply(200, {'state':'rejected','message':'This chat is active again on your Mac.'})
                if previous['state']=='unknown':
                    return self.reply(200, {'state':'unknown','message':unconfirmed})
                return self.reply(200, previous)
            result = journal.record(identity, canonical, archive)
        return self.reply(200 if result['state']=='archived' else 409, result)

    def submit_instruction(self, thread_id, payload, session):
        message = payload["message"]
        command_id = payload["command_id"]
        if not isinstance(command_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,100}", command_id):
            raise ValueError("Invalid command ID.")
        photo_ids=payload.get('photos',[])
        if not isinstance(message, str) or len(message.strip())>8000 or not message.strip() and not photo_ids:
            raise ValueError("Add a message or a photo before sending.")
        if photo_ids and not self.server.photos:raise ValueError('Photo attachments are unavailable.')
        # Recover an exact durable acknowledgement before checking mutable turn/photo state.
        # A lost HTTP response must not turn a previously accepted send into a fresh send.
        previous=self.server.journal.lookup(command_id,payload)
        if self.path == '/api/command/receipt':
            self._invalidate_reads = False
            return self.reply(200, previous or {'state': 'missing', 'message': 'No receipt yet. Send again to submit the same request.'})
        if previous and not (previous.get('state')=='rejected' and previous.get('retryable') is True):
            return self.reply(200 if previous['state'] in ('queued','steered','sent') else 409,previous)
        photo_paths=self.server.photos.resolve(photo_ids,thread_id,session['id'] if session else 'local') if photo_ids else []
        message=message.strip() or 'Photo attached.'
        mode=payload.get('mode','queue')
        if mode not in ('auto','queue','steer','send','queue_and_open'):raise ValueError('Invalid instruction mode.')
        if mode in ('auto','queue','queue_and_open') or (mode=='steer' and hasattr(self.server.runtime,'execution_state')):
            thread={'id':thread_id}
            archived=self.server.history.is_archived(thread_id)
        else:
            thread=self.server.history.read_thread(thread_id)
            archived=thread['archived']
        if archived:
            return self.reply(409,{"state":"rejected","message":"Restore this archived chat in the desktop app before queueing instructions."})
        def enqueue(open_desktop=False):
            receipt = self.server.bridge.send(thread_id,message,photos=photo_paths) if photo_paths else self.server.bridge.send(thread_id,message)
            if self.server.journal.pickup and mode in ('auto','send','queue_and_open'):
                return {**receipt,'_wake_target':thread_id,'message':'Queued on Mac. Waiting for pickup.'}
            if open_desktop:
                receipt['desktop_opened'] = False
                try:
                    self.server.new_chat.opener(thread_id)
                except (OSError,subprocess.SubprocessError):
                    receipt['message'] = 'Queued on your Mac. Open this chat there to start the message.'
                else:
                    receipt.update(desktop_opened=True,message='Queued on your Mac. This chat will pick it up when ready.')
            return receipt
        if mode=='auto':
            if not self.server.bridge.availability()['available']:
                return self.reply(409,{'state':'rejected','message':'Sending is unavailable in this viewer.'})
            def action():
                if self.server.history.recorded_work_pending(thread_id):
                    return enqueue()
                if self.server.runtime:
                    try:
                        if photo_paths:return self.server.runtime.send_now(thread_id,message,photos=photo_paths)
                        return self.server.runtime.send_now(thread_id,message)
                    except EarlierWorkPending:
                        return enqueue()
                    except (SendNotDispatched, DesktopSnapshotTooLarge):
                        pass  # The start RPC was never sent. It is safe to enter the queue.
                    except RuntimeUnavailable as error:
                        raise ControlError(str(error),uncertain=True) from error
                return enqueue(open_desktop=bool(self.server.new_chat))
        elif mode=='steer':
            if not self.server.runtime or not self.server.bridge.availability()['available']:
                return self.reply(409,{'error':SharedRuntime.REASON})
            expected=payload.get('expected_turn_id')
            if not isinstance(expected,str) or not THREAD_ID.fullmatch(expected):
                return self.reply(409,{'error':'The active turn changed. Refresh before steering.'})
            execution=self.execution_state(thread)
            if execution['status']!='working' or execution['turn_id']!=expected:
                return self.reply(409,{'error':'The desktop turn changed or ended. Refresh to use its current controls. Your draft has not been sent.'})
            def action():
                try:return self.server.runtime.steer(thread_id,message,expected,photos=photo_paths) if photo_paths else self.server.runtime.steer(thread_id,message,expected)
                except QueueNotClaimed as error:raise ControlError(str(error),retryable=True) from error
                except RuntimeUnavailable as error:raise ControlError(str(error),uncertain=True) from error
        elif mode=='send':
            if not self.server.runtime or not self.server.bridge.availability()['available']:
                return self.reply(409,{'error':DesktopRuntime.REASON})
            execution = self.execution_state(thread)
            if execution['status'] not in ('working', 'idle'):
                return self.reply(409, {'error': 'Refresh this chat to check its desktop connection before sending.'})
            use_queue = execution['status'] == 'working' or bool(thread['pending_instructions'])
            def action():
                if not use_queue:
                    try:
                        return self.server.runtime.send_now(thread_id,message,photos=photo_paths) if photo_paths else self.server.runtime.send_now(thread_id,message)
                    except EarlierWorkPending:
                        pass  # The owner confirmed that no start request was sent.
                    except RuntimeUnavailable as error:
                        raise ControlError(str(error), uncertain=True) from error
                return enqueue()
        else:
            if mode=='queue_and_open' and not self.server.new_chat:
                return self.reply(409,{'error':'Opening this chat on your Mac is unavailable.'})
            def action():
                return enqueue(open_desktop=mode=='queue_and_open')
        if photo_ids:
            original_action=action
            def action():
                # Retain images even after an ambiguous submission; deleting them could break an accepted turn.
                self.server.photos.submit(photo_ids)
                return original_action()
        result = self.server.journal.record(command_id, payload, action)
        return self.reply(200 if result["state"] in ("queued","steered","sent") else 409, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--codex-home", type=Path, default=Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")))
    parser.add_argument("--read-only", action="store_true", help="Disable queueing instructions")
    parser.add_argument("--remote-port", type=int, default=8766, help="Separate authenticated gateway, still bound to loopback")
    args = parser.parse_args()
    photos=PhotoStore(ROOT/'.state'/'photos')
    history = History(args.codex_home,photos)
    bridge = Bridge(args.codex_home, not args.read_only)
    journal = CommandJournal(ROOT / ".state" / "commands.sqlite")
    access = AccessStore(ROOT / ".state" / "access.sqlite")
    access.cancel_pairing()
    settings = RemoteSettings(ROOT / ".state" / "remote.json")
    initialize_remote_origin(settings,ROOT/'.state',load_configuration())
    inbox=Inbox(ROOT/'.state'/'inbox.sqlite')
    account=AccountMonitor()
    runtime=DesktopRuntime(args.codex_home,history.action_context,queue_reader=history.queue_item,receipt_reader=history.has_client_receipt,promotions=QueuePromotions(ROOT/'.state'/'promotions.sqlite'),approval_redactor=redact)
    new_chat=NewChat(args.codex_home,PERSONAL_WORKSPACE)
    account.snapshot()
    reads = ReadCache()
    gateway = CompanionServer(("127.0.0.1", args.remote_port), history, bridge, journal, access=access, remote=True, settings=settings, inbox=inbox, account=account, runtime=runtime,photos=photos,new_chat=new_chat,read_cache=reads)
    server = CompanionServer(("127.0.0.1", args.port), history, bridge, journal, access=access, settings=settings, gateway_port=gateway.server_port, inbox=inbox, account=account, runtime=runtime,photos=photos,new_chat=new_chat,read_cache=reads)
    listener = None
    if bridge.availability()['available']:
        pickup=Pickup(journal,history,bridge,runtime.shared,new_chat.opener,desktop_app_pid)
        threading.Thread(target=pickup.run,name='queue-pickup',daemon=True).start()
        permissions = permission_bridge.PermissionBridge(history.permission_current, redact)
        try:
            listener = permission_bridge.listen(ROOT / '.state' / 'permissions.sock', permissions)
        except OSError as error:
            print('Mobile permission hook unavailable:', error, file=sys.stderr)
        else:
            gateway.permissions = server.permissions = permissions
    worker = threading.Thread(target=gateway.serve_forever, daemon=True)
    worker.start()
    print(f"Desktop Companion: http://127.0.0.1:{server.server_port}", flush=True)
    print("Phone gateway is locked on loopback. No tunnel or agent process is started.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        gateway.shutdown()
        gateway.server_close()
        if listener:
            listener.shutdown()
            listener.server_close()


if __name__ == "__main__":
    main()
