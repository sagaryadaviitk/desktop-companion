"""Read-only hints from local history. Never a source of approval decisions."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

from read_cache import ReadCache

# Codex also wraps exec_command in a custom exec tool. Only recognize a
# literal final escalation and reason, never evaluate the script or expose it.
ESCALATION = re.compile(r'''(?:,|\{)\s*["']?sandbox_permissions["']?\s*:\s*["']require_escalated["']\s*,\s*["']?justification["']?\s*:\s*("(?:[^"\\]|\\.){1,600}"|'[^'\\]{1,600}')\s*(?:,\s*["']?prefix_rule["']?\s*:\s*\[[^\]]{0,512}\])?\s*,?\s*\}\s*\)\s*\)?\s*;?\s*$''')


# Some exec calls define and invoke a saved helper in one record. Require
# both the escalation option and an invocation of that same helper. Never
# evaluate JS, resolve stored code or display the command argument.
HELPER = re.compile(r"""store\(\s*["']([\w.-]{1,64})["']\s*,\s*\x60async\s*\(\s*\w+\s*,\s*(\w+)(?:\s*,\s*\w+)*\s*\)\s*=>[^\x60]{1,512}?\bsandbox_permissions\s*:\s*["']require_escalated["']\s*,\s*justification\s*:\s*\2\b[^\x60]{0,512}\x60\s*\)""")
INVOKE = re.compile(r"""^\s*;?\s*await\s+eval\(\s*load\(\s*["']([\w.-]{1,64})["']\s*\)\s*\)\s*\(\s*(?:\x60[^\x60]*\x60|"(?:[^"\\]|\\.)*"|'[^'\\]*')\s*,\s*("(?:[^"\\]|\\.){1,600}"|'[^'\\]{1,600}')\s*(?:,\s*\d+)*\s*\)\s*;?\s*$""")


def helper_reason(script):
    definition = HELPER.search(script)
    if definition:
        call = INVOKE.fullmatch(script[definition.end():])
        if call and call[1] == definition[1]:
            return json.loads(call[2]) if call[2].startswith('"') else call[2][1:-1]


def reason_for(call):
    if call.get('type') == 'function_call' and call.get('name') == 'exec_command':
        args = json.loads(call.get('arguments', ''))
        if isinstance(args, dict) and args.get('sandbox_permissions') == 'require_escalated':
            return args.get('justification') or 'A terminal command requested additional access.'
    if call.get('type') == 'custom_tool_call' and call.get('name') == 'exec':
        script = call.get('input')
        if not isinstance(script, str) or 'require_escalated' not in script:
            return
        if 'tools.exec_command(' in script:
            match = ESCALATION.search(script[-2048:])
            if match:
                value = match[1]
                return json.loads(value) if value.startswith('"') else value[1:-1]
        return helper_reason(script)


class HistoryNotices:
    def __init__(self, home):
        self.root = home.resolve() / 'sessions'
        self.cache = ReadCache(capacity=24)

    def view(self, location, thread, turn, offset, redact):
        try:
            path = Path(location).resolve()
            if not path.is_relative_to(self.root) or path.suffix != '.jsonl' or type(offset) is not int or offset < 0:
                return
            info = path.stat()
            key = (path, thread, turn, offset, info.st_ino, info.st_mtime_ns, info.st_size)
            found = self.cache.get(key, lambda: self.read(path, thread, turn, offset, redact), ttl=60)
            if found and 10 <= time.time() - found[0] <= 86400:
                return found[1]
        except (OSError, ValueError, TypeError, OverflowError, AttributeError, RuntimeError):
            return

    @staticmethod
    def read(path, thread, turn, offset, redact):
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or offset >= info.st_size:
                return
            header = json.loads(stream.readline(512*1024))
            if header.get('type') != 'session_meta' or header.get('payload', {}).get('id') != thread:
                return
            # Most polls never need to decode the turn context.
            start = max(offset, info.st_size - 128*1024)
            stream.seek(start)
            data = stream.read(128*1024)
            if not data.endswith(b'\n') or b'require_escalated' not in data:
                return
            for line in reversed(data.splitlines()):
                event = json.loads(line)
                if event.get('type') == 'token_usage_record':
                    continue
                call = event.get('payload')
                if event.get('type') == 'event_msg' and call.get('type') == 'token_count':
                    continue
                if event.get('type') != 'response_item' or not call.get('call_id'):
                    return
                reason = reason_for(call)
                if not isinstance(reason, str):
                    return
                stamp = datetime.fromisoformat(event.get('timestamp')).timestamp()
                break
            else:
                return
            stream.seek(offset)
            context = stream.read(512*1024).split(b'\n')[:-1]
            first = json.loads(context[0]) if context else {}
            if first.get('type') != 'event_msg' or first.get('payload', {}).get('type') != 'task_started' or first['payload'].get('turn_id') != turn:
                return
            for line in context:
                if b'"turn_context"' not in line:
                    continue
                entry = json.loads(line)
                if entry.get('type') == 'turn_context':
                    policy = entry.get('payload')
                    if (policy.get('turn_id') != turn or policy.get('approval_policy') != 'on-request'
                            or policy.get('approvals_reviewer', 'user') != 'user'):
                        return
                    break
            else:
                return
            if start > offset:
                # A newer turn may have started before the history index caught up.
                if b'"task_started"' in data or b'"turn_context"' in data:
                    return
            elif data.count(b'"task_started"') != 1:
                return
            if os.fstat(stream.fileno()).st_size != info.st_size:
                return
        identity = hashlib.sha256(json.dumps([thread,turn,call['call_id']]).encode()).hexdigest()
        return stamp, dict(id='notice-'+identity, revision=identity, kind='notice', source='history',
                           title='Terminal may need approval', message=' '.join(redact(reason).split())[:500],
                           note='The Mac recorded an access request without a result. Check this chat on your Mac. The command may already be running.',
                           desktop_only=True, choices=[], fields=[], details=[])


def with_waiting_flag(execution, status):
    """A live flag may arrive without the actual request or any safe choices."""
    flags = status.get('activeFlags')
    if status.get('type') != 'active' or not isinstance(flags, list) or execution.get('approvals'):
        return execution
    if 'waitingOnApproval' in flags:
        title = 'Approval needed on Mac'
    elif 'waitingOnUserInput' in flags and not execution.get('question_count'):
        title = 'Input needed on Mac'
    else:
        return execution
    notice = dict(id='notice-live', revision=title, kind='notice', source='flag', title=title,
                  message='Codex is waiting for you. Open this chat on your Mac to respond.',
                  note='The live status does not include the full request.',
                  desktop_only=True, choices=[], fields=[], details=[])
    return {**execution, 'approval_count':1, 'approvals':[notice]}
