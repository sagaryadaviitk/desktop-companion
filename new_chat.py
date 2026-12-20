"""Manage saved chats through the bundled Codex CLI.

Creation targets come from saved local projects, never a caller-supplied path.
No existing chat is resumed and no inference turn is started by this adapter.
"""

import hashlib
import re
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

from runtime import RpcClient, RuntimeUnavailable
from configuration import load


CHAT_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
PERSONAL_WORKSPACE=Path.home()/'Library/Application Support/Desktop Companion/Chats'


def prompt_title(message,has_photos=False):
    if not isinstance(message,str):raise ValueError('Write a question to start this chat.')
    title=re.sub(r'\s+',' ',re.sub(r'^[#>*\-\s]+','',message)).strip()
    if not title:return 'Photo question' if has_photos else 'New chat'
    if len(title)>72:title=title[:73].rsplit(' ',1)[0] or title[:72]
    return title[:72].rstrip(' .,;:!?') or 'New chat'


class NewChat:
    def __init__(self, home, workspace, client_factory=RpcClient, executable=None, opener=None):
        self.home = Path(home).resolve()
        self.workspace = Path(workspace).resolve()
        self.client_factory = client_factory
        self.executable = executable or shutil.which('codex')
        self.opener = opener or self.open_desktop

    def _targets(self):
        with closing(sqlite3.connect((self.home/'state_5.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
            rows = db.execute('SELECT p.id,p.name,r.path FROM projects p JOIN project_roots r ON p.id=r.project_id ORDER BY p.position,r.position').fetchall()
        result = [{'id':'personal', 'name':'Personal chat', 'project_key':'personal', 'folder':'Desktop Companion',
                   'path':self.workspace, 'project_id':None, 'available':True}]
        for project_id, name, source in rows:
            path = Path(source).expanduser().resolve()
            key = hashlib.sha256((project_id+'\0'+str(path)).encode()).hexdigest()[:32]
            result.append({'id':key, 'name':name or 'Untitled project', 'project_key':'project:'+project_id,
                           'folder':path.name, 'path':path, 'project_id':project_id, 'available':path.is_dir()})
        return result

    def targets(self):
        return [{key:value for key,value in target.items() if key not in ('path','project_id')} for target in self._targets()]

    def open_desktop(self, thread_id):
        command = ['/usr/bin/open', '-a', str(load().app_path()), 'codex://threads/'+thread_id]
        subprocess.run(command, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)

    def metadata(self,thread_id):
        with closing(sqlite3.connect((self.home/'state_5.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
            row=db.execute("SELECT project_id,COALESCE(NULLIF(name,''),title),cwd,model FROM threads WHERE id=?",(thread_id,)).fetchone()
        if row is None:raise RuntimeUnavailable('The created chat has not appeared in desktop history. Check Recent before retrying.')
        return {'project_id':row[0],'name':row[1],'cwd':row[2],'model':row[3]}

    def verify_target(self,thread_id,target_id):
        target=next((target for target in self._targets() if target['id']==target_id),None)
        if target is None:return False
        metadata=self.metadata(thread_id)
        return metadata['project_id']==target['project_id'] and Path(metadata['cwd']).resolve()==target['path']

    def rename(self,thread_id,title):
        if not isinstance(title,str) or not title.strip() or len(title.strip())>120 or any(ord(c)<32 for c in title):raise ValueError('Use a chat name of 1–120 characters on one line.')
        title=title.strip()
        if not self.executable:raise RuntimeUnavailable('The local naming service is unavailable.')
        self.metadata(thread_id)
        with self.client_factory([self.executable,'app-server','--stdio'],timeout=10) as client:
            client.call('thread/name/set',{'threadId':thread_id,'name':title})
            # The CLI can acknowledge before its asynchronous index write.
            # Keep it alive and poll the index without repeating the write.
            deadline=time.monotonic()+2
            while self.metadata(thread_id)['name']!=title:
                if time.monotonic()>=deadline:
                    raise RuntimeUnavailable('The rename could not be verified. Refresh the chat before trying again.')
                time.sleep(.05)
        return {'state':'updated','title':title,'message':'Chat renamed.'}

    def archive(self, thread_id):
        if not CHAT_ID.fullmatch(thread_id):
            raise ValueError('Invalid chat ID.')
        if not self.executable:
            raise RuntimeUnavailable('The Mac archive service is unavailable.')
        with self.client_factory([self.executable, 'app-server', '--stdio'], timeout=3) as client:
            client.call('thread/archive', {'threadId': thread_id})

    def copy_with_model(self, source, turn_id, model, effort, title):
        """Create a distinct saved continuation. Never resume or send to either chat."""
        if not self.executable or not CHAT_ID.fullmatch(source):
            raise RuntimeUnavailable('This chat cannot be copied by the local Codex client.')
        original = self.metadata(source)
        params = {'threadId':source, 'lastTurnId':turn_id, 'model':model,
                  'config':{'model_reasoning_effort':effort}, 'ephemeral':False,
                  'excludeTurns':True, 'deferGoalContinuation':True}
        with self.client_factory([self.executable,'app-server','--stdio'],timeout=10) as client:
            fork = client.call('thread/fork',params).get('thread',{})
            identity = fork.get('id')
            if (not isinstance(identity,str) or not CHAT_ID.fullmatch(identity) or identity == source
                    or fork.get('forkedFromId') != source or fork.get('ephemeral') is not False
                    or fork.get('status',{}).get('type') != 'idle' or fork.get('cwd') != original['cwd']):
                raise RuntimeUnavailable('Could not verify the new conversation. Check Recent before trying again.')
            name = prompt_title('Copy · '+title)
            client.call('thread/name/set',{'threadId':identity,'name':name})
            if fork.get('projectId') != original['project_id']:
                client.call('thread/metadata/update',{'threadId':identity,'projectId':original['project_id'] or ''})
            actual = client.call('thread/read',{'threadId':identity,'includeTurns':False}).get('thread',{})
            stored = self.metadata(identity)
            if (actual.get('id') != identity or actual.get('forkedFromId') != source
                    or actual.get('model') != model or actual.get('reasoningEffort') != effort
                    or stored['project_id'] != original['project_id'] or stored['cwd'] != original['cwd']):
                raise RuntimeUnavailable('Check the new conversation on your Mac. Its settings could not be verified.')
        return {'state':'created','thread_id':identity,'model':model,'effort':effort,
                'message':'Copy created. Your original chat is unchanged.'}

    def create(self, target_id, title='', *, model=None):
        target = next((target for target in self._targets() if target['id']==target_id), None)
        if target is None or not target['available']:
            raise ValueError('Choose an available project or Personal chat.')
        if not isinstance(title,str) or len(title)>120 or any(ord(c)<32 for c in title):
            raise ValueError('Use a title of up to 120 characters.')
        if not self.executable:
            raise RuntimeUnavailable('The local chat creation service is unavailable.')
        if target_id=='personal':
            self.workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
        params = {'cwd':str(target['path']), 'projectId':target['project_id'], 'historyMode':'paginated', 'ephemeral':False}
        if model:
            params['model'] = model
        named = not title.strip()
        with self.client_factory([self.executable,'app-server','--stdio'], timeout=10) as client:
            thread = client.call('thread/start', params).get('thread',{})
            thread_id = thread.get('id')
            if not isinstance(thread_id,str) or not CHAT_ID.fullmatch(thread_id):
                raise RuntimeUnavailable('Chat creation could not be confirmed. Check Recent before creating another.')
            if title.strip():
                try:
                    client.call('thread/name/set', {'threadId':thread_id,'name':title.strip()})
                    named = True
                except (OSError,RuntimeUnavailable):pass  # Creation already succeeded; never create a duplicate.
            # thread/start chooses a session model. Persist it before the desktop
            # can open the thread, then verify through the read-only saved index.
            if model:
                try:
                    client.call('thread/settings/update', {'threadId':thread_id, 'model':model})
                except (OSError,RuntimeUnavailable):
                    # Even a lost response can have committed. Only trust the index.
                    pass
            # Naming may be the first durable write. Wait briefly for the index before verifying the binding.
            verified = False
            deadline = time.monotonic() + 2
            metadata = None
            while True:
                try:
                    metadata = self.metadata(thread_id)
                    if not model or metadata['model'] == model:
                        break
                except (RuntimeUnavailable, sqlite3.Error):
                    metadata = None
                if time.monotonic() >= deadline:
                    break
                time.sleep(.08)
            if metadata:
                try:
                    if metadata['project_id'] != target['project_id']:
                        client.call('thread/metadata/update', {'threadId':thread_id,'projectId':target['project_id'] or ''})
                        metadata = self.metadata(thread_id)
                    verified = metadata['project_id']==target['project_id'] and Path(metadata['cwd']).resolve()==target['path']
                except (OSError,ValueError,TypeError,sqlite3.Error,RuntimeUnavailable):pass
        opened = False
        try:
            if verified and (not model or metadata['model']==model):
                self.opener(thread_id)
                opened = True
        except (OSError,subprocess.SubprocessError):pass
        return {'state':'created', 'thread_id':thread_id, 'desktop_opened':opened, 'named':named,'project_verified':verified,'project_id':target['project_id'],'target_name':target['name'],
                'message':'Chat created. Write your first message below.' if opened else
                'Chat created. Desktop loading is pending; open this chat on your Mac to connect live controls.'}
