"""One pending Codex PermissionRequest per private, short-lived local connection.

The client is run by Codex after hook review. No decision, closed socket or
expired turn means normal desktop handling. No commands are executed here.
"""
import json
import os
from pathlib import Path
import sqlite3
import re
import secrets
import select
import socket
import socketserver
import stat
import sys
import threading
import time

MAX_BYTES = 65536
WAIT = 120
PREFIX = 'dc012a'
TOOLS = {'Bash': ('command', 'Terminal', 'Command'), 'apply_patch': ('files', 'File changes', 'Patch')}


def checked_directory(path):
    info = path.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


def parse_event(event, redact):
    if not isinstance(event, dict) or event.get('hook_event_name') != 'PermissionRequest':
        return
    if event.get('agent_id') or event.get('agent_type') or event.get('permission_mode') == 'bypassPermissions':
        return
    thread, turn = event.get('session_id'), event.get('turn_id')
    if not all(isinstance(s, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', s) for s in (thread, turn)):
        return
    tool, args = event.get('tool_name'), event.get('tool_input')
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict):
        return
    # Never hide additional tool arguments behind an Allow button.
    hidden = bool(args.keys() - {'command', 'description'})
    folder, command = event.get('cwd'), args.get('command')
    reason = args.get('description') or ''
    if not all(isinstance(x, str) and x.strip() for x in (folder, command)) or not isinstance(reason, str):
        return
    for value in (folder, command, reason):
        if (len(value) > 32000 or redact(value) != value or
                re.search(r'[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]', value)):
            hidden = True
    if not os.path.isabs(folder):
        return
    kind, title, label = TOOLS[tool]
    if hidden:
        return thread, turn, dict(kind=kind, title=title, message='', details=[], fields=[],
            desktop_only=True, source='permission_hook',
            note='Details are hidden. Decline this request here, or wait for Codex to prompt on your Mac.',
            choices=[dict(id='decline', label='Decline')])
    return thread, turn, dict(kind=kind, title=title, message=reason,
        details=[dict(label=label, text=command), dict(label='Session folder', text=folder)],
        fields=[], desktop_only=False, source='permission_hook',
        note='Only this request. If you do not respond within two minutes, Codex uses its normal approval flow.',
        choices=[dict(id='allow', label='Allow once'), dict(id='decline', label='Deny')])


class PermissionBridge:
    def __init__(self, current, redact, timeout=WAIT):
        self.current = current
        self.redact = redact
        self.timeout = timeout
        self.pending = {}
        self.lock = threading.Lock()

    def counts(self):
        with self.lock:
            threads = [thread for thread, _, _, _, _ in self.pending.values()]
        return {thread: threads.count(thread) for thread in set(threads)}

    def views(self, thread):
        with self.lock:
            return [dict(view) for key, _, view, _, _ in self.pending.values() if key == thread]

    def handle(self, conn):
        conn.settimeout(2)
        with conn.makefile('rb') as stream:
            line = stream.readline(MAX_BYTES + 1)
        if len(line) > MAX_BYTES or not line.endswith(b'\n'):
            return
        parsed = parse_event(json.loads(line), self.redact)
        if not parsed:
            return
        thread, turn, view = parsed
        if not self.current(thread, turn):
            return
        identity = PREFIX + secrets.token_hex(29)
        view.update(id=identity, revision=secrets.token_hex(32))
        deadline = time.monotonic() + self.timeout
        with self.lock:
            if len(self.pending) >= 16:
                return
            self.pending[identity] = thread, turn, view, conn, deadline
        try:
            select.select([conn], [], [], self.timeout)
        finally:
            with self.lock:
                self.pending.pop(identity, None)

    def respond(self, thread, identity, revision, choice, answers):
        expired = {'state':'rejected','message':'This request changed or expired. Refresh the chat.'}
        with self.lock:
            entry = self.pending.get(identity)
        if not entry:
            return expired
        key, turn, view, conn, deadline = entry
        if (key != thread or revision != view['revision'] or choice not in ('allow', 'decline')
                or not any(c['id']==choice for c in view['choices'])
                or answers or not self.current(key, turn)):
            return expired
        with self.lock:
            if self.pending.get(identity) is not entry or time.monotonic() >= deadline:
                return expired
            del self.pending[identity]
            if select.select([conn], [], [], 0)[0]:
                return expired
            conn.sendall(b'allow\n' if choice == 'allow' else b'deny\n')
            # The waiting client returns a receipt only after flushing its output.
            if conn.recv(1) != b'1':
                raise ConnectionError('No hook receipt')
        if choice == 'decline':
            return {'state':'answered','message':'Decline sent to Codex for this request.'}
        return {'state':'answered','message':'Decision returned to Codex. Check the chat for the outcome.'}


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            self.server.bridge.handle(self.request)
        except (OSError, ValueError, RecursionError, sqlite3.Error):
            pass  # No output leaves the decision to Codex.


class Listener(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def server_close(self):
        super().server_close()
        if hasattr(self, 'inode'):
            path = Path(self.server_address)
            if path.exists() and path.lstat().st_ino == self.inode:
                path.unlink()


def listen(path, bridge):
    if not checked_directory(path.parent):
        raise PermissionError('Private Companion state directory required')
    if path.exists():
        info = path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise PermissionError('Invalid listener path')
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(.25)
            try:
                probe.connect(str(path))
            except ConnectionRefusedError:
                if path.lstat().st_ino == info.st_ino:
                    path.unlink()
            else:
                raise OSError('Listener already in use')
    listener = Listener(str(path), Handler)
    listener.inode = path.stat().st_ino
    path.chmod(0o600)
    listener.bridge = bridge
    threading.Thread(target=listener.serve_forever, daemon=True).start()
    return listener


def run_hook(path, raw, output):
    if len(raw) >= MAX_BYTES or not checked_directory(path.parent):
        return
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        return
    event = json.loads(raw)
    wire = json.dumps(event, separators=(',', ':'), ensure_ascii=False).encode() + b'\n'
    if len(wire) > MAX_BYTES:
        return
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(1)
        conn.connect(str(path))
        conn.sendall(wire)
        conn.settimeout(WAIT + 4)
        with conn.makefile('rb') as reader:
            reply = reader.readline(8)
        if reply not in (b'allow\n', b'deny\n'):
            return
        decision = {'behavior': reply.strip().decode()}
        print(json.dumps({'hookSpecificOutput': {'hookEventName':'PermissionRequest',
                                                'decision':decision}}), file=output, flush=True)
        conn.sendall(b'1')


if __name__ == '__main__':
    try:
        run_hook(Path(__file__).resolve().parent / '.state' / 'permissions.sock',
                 sys.stdin.buffer.read(MAX_BYTES), sys.stdout)
    except (OSError, ValueError, RecursionError):
        pass
