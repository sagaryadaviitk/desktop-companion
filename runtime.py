"""Bounded local app-server queries. No token files or inference requests."""

import copy
import json
import os
from pathlib import Path
import selectors
import shutil
import re
import subprocess
import threading
import time


from shared_control import SharedClient, RuntimeUnavailable, private_endpoint


class RpcClient:
    def __init__(self, command, timeout=15):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)
        self.timeout = timeout
        self.buffer = bytearray()
        self.serial = 0
        try:
            os.set_blocking(self.process.stdin.fileno(), False)
            self.call("initialize", {"clientInfo": {"name": "desktop-companion", "version": "1.1"},
                                      "capabilities": {"experimentalApi": True}})
            self.notify("initialized", {})
        except Exception:
            self.close()
            raise

    def notify(self, method, params):
        self._write({"method": method, "params": params}, time.monotonic() + self.timeout)

    def _read_chunk(self):
        try:
            chunk = os.read(self.process.stdout.fileno(), 65536)
        except (OSError, ValueError) as error:
            raise RuntimeUnavailable("The local runtime disconnected.") from error
        if not chunk:
            raise RuntimeUnavailable("The local runtime is unavailable.")
        self.buffer.extend(chunk)
        if len(self.buffer) > 8 * 1024 * 1024:
            raise RuntimeUnavailable("The local runtime response exceeded the safe limit.")

    def _write(self, value, deadline):
        data = memoryview((json.dumps(value) + "\n").encode())
        try:
            self.selector.register(self.process.stdin, selectors.EVENT_WRITE)
            try:
                while data:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeUnavailable("The local runtime timed out. Check the chat before retrying.")
                    events = self.selector.select(remaining)
                    if not events:
                        raise RuntimeUnavailable("The local runtime timed out. Check the chat before retrying.")
                    for key, _ in events:
                        if key.fileobj is self.process.stdout:
                            self._read_chunk()
                        else:
                            try: written = os.write(self.process.stdin.fileno(), data[:65536])
                            except BlockingIOError: continue
                            if written <= 0:
                                raise RuntimeUnavailable("The local runtime disconnected.")
                            data = data[written:]
            finally:
                self.selector.unregister(self.process.stdin)
        except (OSError, ValueError) as error:
            raise RuntimeUnavailable("The local runtime disconnected.") from error

    def call(self, method, params):
        self.serial += 1
        identity = self.serial
        request = {"id": identity, "method": method, "params": params}
        deadline = time.monotonic() + self.timeout
        self._write(request, deadline)
        search_from = 0
        while time.monotonic() < deadline:
            newline = self.buffer.find(b"\n", search_from)
            if newline >= 0:
                line = self.buffer[:newline]
                del self.buffer[:newline + 1]
                search_from = 0
                try:
                    response = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(response, dict):
                    raise RuntimeUnavailable("The local runtime protocol changed. Refresh before retrying.")
                if response.get("id") != identity:
                    continue
                if "error" in response:
                    # Raw runtime errors can contain paths or request details.
                    raise RuntimeUnavailable("The desktop runtime did not accept this operation. Refresh and try again.")
                return response.get("result", {})
            # The bytes before this point were already checked for a line ending.
            search_from = len(self.buffer)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self.selector.select(remaining):
                break
            self._read_chunk()
        raise RuntimeUnavailable("The local runtime timed out. Refresh before retrying.")

    def close(self):
        self.selector.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                stream.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def usage_snapshot(response, checked_at):
    """Select actual week-long windows; never assume primary means weekly."""
    buckets = response.get("rateLimitsByLimitId")
    if not isinstance(buckets, dict) or not buckets:
        legacy = response.get("rateLimits")
        buckets = {legacy.get("limitId") or "codex": legacy} if isinstance(legacy, dict) else {}
    weekly = []
    for key, bucket in buckets.items():
        if not isinstance(bucket, dict):
            continue
        for slot in ("primary", "secondary"):
            window = bucket.get(slot)
            if not isinstance(window, dict) or window.get("windowDurationMins") != 10080:
                continue
            used = window.get("usedPercent")
            if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 100:
                continue
            reset = window.get("resetsAt")
            if isinstance(reset, bool) or not isinstance(reset, (int, float)):
                reset = None
            weekly.append({"id": str(key)[:100], "label": str(bucket.get("limitName") or key)[:100],
                           "used_percent": used, "remaining_percent": round(100 - used, 1),
                           "resets_at": reset})
    return {"available": bool(weekly), "weekly": weekly, "checked_at": checked_at, "stale": False, "loading": False,
            "reason": "" if weekly else "This account did not report a weekly allowance."}


def model_catalog(response):
    models = []
    for entry in response.get("data", []):
        if not isinstance(entry, dict) or entry.get("hidden"):
            continue
        slug = entry.get("model") or entry.get("id")
        if not isinstance(slug, str) or not slug or len(slug) > 100:
            continue
        efforts = [value["reasoningEffort"] for value in entry.get("supportedReasoningEfforts", [])
                   if isinstance(value, dict) and isinstance(value.get("reasoningEffort"), str)]
        models.append({"id": slug, "name": str(entry.get("displayName") or slug)[:100],
                       "efforts": efforts, "default_effort": entry.get("defaultReasoningEffort")})
    return models


class AccountMonitor:
    """Refresh once a minute off the HTTP path; retain an explicitly stale snapshot."""
    def __init__(self, executable=None, clock=time.time, client_factory=RpcClient):
        self.executable = executable or shutil.which("codex")
        self.clock = clock
        self.client_factory = client_factory
        self.lock = threading.Lock()
        self.running = False
        self.next_refresh = 0
        self.usage = {"available": False, "weekly": [], "checked_at": None, "stale": False, "loading": True,
                      "reason": "Checking the local account…"}
        self.models = []

    def snapshot(self):
        with self.lock:
            if self.clock() >= self.next_refresh and not self.running:
                self.running = True
                self.next_refresh = self.clock() + 60
                threading.Thread(target=self._refresh, daemon=True, name="companion-account").start()
            usage = copy.deepcopy(self.usage)
            if usage["checked_at"] and self.clock() - usage["checked_at"] > 120:
                usage["stale"] = True
            return {"usage": usage, "models": copy.deepcopy(self.models)}

    def _refresh(self):
        try:
            if not self.executable:
                raise RuntimeUnavailable("The Codex CLI is unavailable.")
            # This independent process only reads account/catalog data. It never loads a chat.
            with self.client_factory([self.executable, "app-server", "--stdio"]) as client:
                usage = usage_snapshot(client.call("account/rateLimits/read", {}), int(self.clock()))
                with self.lock:
                    self.usage = usage
                models = model_catalog(client.call("model/list", {"limit": 100, "includeHidden": False}))
                with self.lock:
                    self.models = models
        except (OSError, RuntimeUnavailable, ValueError, TypeError):
            with self.lock:
                if self.usage["checked_at"]:
                    self.usage["stale"] = True
                else:
                    self.usage["loading"] = False
                    self.usage["reason"] = "Weekly usage is temporarily unavailable. It will retry automatically."
        finally:
            with self.lock:
                self.running = False


class SharedRuntime:
    """Only the existing shared daemon may control desktop work. Never start/resume a chat."""
    REASON = "The desktop shared-control connection is unavailable. Queue follow-ups still work."

    def __init__(self, home, executable=None, client_factory=SharedClient):
        self.socket = Path(home).resolve() / "app-server-control" / "app-server-control.sock"
        self.client_factory = client_factory

    def present(self):
        return private_endpoint(self.socket) is not None

    def client(self):
        endpoint = private_endpoint(self.socket)
        if endpoint is None:
            raise RuntimeUnavailable(self.REASON)
        return self.client_factory(endpoint)

    @staticmethod
    def loaded(client, thread_id):
        # An unloaded stored chat also has metadata. Only a loaded, writable chat qualifies.
        thread = client.call('thread/read', {'threadId': thread_id, 'includeTurns': False}).get('thread', {})
        if (thread.get('id') != thread_id or thread.get('canAcceptDirectInput') is not True or
                thread.get('status', {}).get('type') not in ('idle', 'active')):
            raise RuntimeUnavailable('Open this chat on the Mac to connect its live controls.')
        return thread

    @staticmethod
    def execution(client, thread):
        state, turn_id = 'idle', None
        if thread['status']['type'] == 'active':
            page = client.call('thread/turns/list', {'threadId': thread['id'], 'limit': 1,
                                                     'sortDirection': 'desc', 'itemsView': 'notLoaded'})
            turns = page.get('data')
            latest = turns[0] if isinstance(turns, list) and turns and isinstance(turns[0], dict) else {}
            if latest.get('status') == 'inProgress' and isinstance(latest.get('id'), str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', latest['id']):
                state, turn_id = 'working', latest['id']
            else:
                state = 'unknown'
        return {'status': state, 'turn_id': turn_id, 'checked_at': int(time.time() * 1000)}

    def describe(self, client, thread):
        execution = self.execution(client, thread)
        return {'connected': True, 'stage': 'ready', 'transport': 'shared', 'execution': execution,
                'steer': execution['status'] == 'working', 'send_now': execution['status'] == 'idle',
                'model_selection': True, 'model': thread.get('model'), 'effort': thread.get('reasoningEffort'),
                'reason': 'Connected to the shared desktop chat.'}

    def capabilities(self, thread_id):
        try:
            with self.client() as client:
                return self.describe(client, self.loaded(client, thread_id))
        except (OSError, RuntimeUnavailable, TypeError, ValueError, AttributeError):
            return {'connected': False, 'steer': False, 'model_selection': False, 'reason': self.REASON}

    def submit(self, client, thread_id, message, photos, client_id, expected_turn_id=None):
        thread = self.loaded(client, thread_id)
        if expected_turn_id is None and thread['status']['type'] != 'idle':
            raise RuntimeUnavailable('This chat is working. Refresh before sending.')
        if expected_turn_id is not None and thread['status']['type'] != 'active':
            raise RuntimeUnavailable('The active turn changed. Refresh before steering.')
        params = {'threadId': thread_id, 'input': [{'type': 'text', 'text': message}] +
                  [{'type': 'localImage', 'path': path} for path in photos or []]}
        if client_id:
            params['clientUserMessageId'] = client_id
        if expected_turn_id is None:
            result = client.call('turn/start', params).get('turn', {})
            turn_id = result.get('id')
            if not isinstance(turn_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', turn_id) or result.get('status') != 'inProgress':
                raise RuntimeUnavailable('Desktop start acknowledgement could not be verified. Check this chat before retrying.')
            return {'state': 'sent', 'turn_id': turn_id, 'client_id': client_id, 'message': 'Sent to the desktop chat.'}
        params['expectedTurnId'] = expected_turn_id
        result = client.call('turn/steer', params)
        if result.get('turnId') != expected_turn_id:
            raise RuntimeUnavailable('Steering acknowledgement could not be verified. Check this chat before retrying.')
        return {'state': 'steered', 'turn_id': expected_turn_id, 'client_id': client_id, 'message': 'Sent to the active desktop turn.'}

    def stop_turn(self, thread_id, turn_id):
        if not isinstance(turn_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', turn_id):
            raise ValueError('Choose a specific reply to stop.')
        dispatched = False
        try:
            with self.client() as client:
                thread = self.loaded(client, thread_id)
                active = self.execution(client, thread)
                if active['status'] == 'unknown':
                    return {'state': 'rejected', 'retryable': True,
                            'message': 'The Mac could not identify the active reply. Refresh and try again.'}
                if active['turn_id'] != turn_id:
                    return {'state': 'changed', 'message': 'That reply is no longer running.'}
                dispatched = True
                client.call('turn/interrupt', {'threadId': thread_id, 'turnId': turn_id})
                # The owner may acknowledge a natural completion racing with Stop.
                page = client.call('thread/turns/list', {'threadId': thread_id, 'limit': 5,
                                                         'sortDirection': 'desc', 'itemsView': 'notLoaded'})
                target = next((turn for turn in page.get('data') or []
                               if isinstance(turn, dict) and turn.get('id') == turn_id), {})
                if target.get('status') == 'interrupted':
                    return {'state': 'stopped', 'message': 'Reply stopped.'}
                if target.get('status') in ('completed', 'failed'):
                    return {'state': 'changed', 'message': 'That reply finished before Stop took effect.'}
                return {'state': 'requested', 'message': 'Stop requested. Waiting for the Mac to confirm.'}
        except (OSError, RuntimeUnavailable, TypeError, AttributeError, ValueError):
            if dispatched:
                return {'state': 'unknown', 'message': 'Stop is unconfirmed. Check this reply on your Mac.'}
            return {'state': 'rejected', 'retryable': True,
                    'message': 'Mobile could not reach the running reply. Use Stop in this chat on your Mac.'}

    def steer(self, thread_id, message, expected_turn_id, photos=None, client_id=None):
        with self.client() as client:
            return self.submit(client, thread_id, message, photos, client_id, expected_turn_id)

    def set_model(self, thread_id, model, effort=None):
        with self.client() as client:
            self.loaded(client, thread_id)
            params = {"threadId": thread_id, "model": model}
            if effort:
                params["effort"] = effort
            client.call("thread/settings/update", params)
            thread = client.call("thread/read", {"threadId": thread_id, "includeTurns": False}).get("thread", {})
            if thread.get("model") != model or effort and thread.get("reasoningEffort") != effort:
                raise RuntimeUnavailable("The model change could not be verified. Refresh before trying again.")
            return {"state": "updated", "model": model, "effort": thread.get("reasoningEffort"),
                    "message": "Model saved for subsequent turns in this chat."}
