from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from tests.test_companion import CHAT, make_history


def write_session(history, policy='on-request', reviewer='user', age=30, wrapped=True):
    folder = history.home / 'sessions'
    folder.mkdir(exist_ok=True)
    path = folder / 'test.jsonl'
    header = json.dumps(dict(type='session_meta',payload=dict(id=CHAT)))+'\n'
    args = dict(cmd='private command',sandbox_permissions='require_escalated',justification='Read the project folder?')
    call = dict(type='function_call',name='exec_command',arguments=json.dumps(args),call_id='call_test')
    if wrapped:
        call = dict(type='custom_tool_call',name='exec',input='text(await tools.exec_command('+json.dumps(args)+'))',call_id='call_test')
    events = [
        ('event_msg', dict(type='task_started',turn_id='turn-1')),
        ('turn_context', dict(turn_id='turn-1',approval_policy=policy,approvals_reviewer=reviewer)),
        ('response_item', call),
        ('token_usage_record', {})]
    stamp = datetime.fromtimestamp(time.time()-age, timezone.utc).isoformat()
    path.write_text(header+''.join(json.dumps(dict(type=k,payload=v,timestamp=stamp))+'\n' for k,v in events))
    with closing(sqlite3.connect(history.state)) as db, db:
        db.execute('ALTER TABLE threads ADD COLUMN rollout_path TEXT')
        db.execute('UPDATE threads SET rollout_path=?',(str(path),))
    with closing(sqlite3.connect(history.history)) as db, db:
        db.execute('ALTER TABLE thread_turns ADD COLUMN rollout_byte_offset INTEGER')
        db.execute("UPDATE thread_turns SET rollout_byte_offset=?,status='inProgress'",(len(header),))
    return path


class HistoryNoticeTests(unittest.TestCase):
    def test_only_unresolved_and_never_actionable(self):
        for wrapped in [True, False]:
            with tempfile.TemporaryDirectory() as root:
                h = make_history(Path(root))
                path = write_session(h, wrapped=wrapped)
                notice = h.approval_notices([CHAT])[CHAT]
                self.assertEqual(notice['message'], 'Read the project folder?')
                self.assertFalse(notice['choices'])
                self.assertNotIn('private command',str(notice))
                with path.open('a') as f:
                    f.write(json.dumps(dict(type='response_item',payload=dict(type='function_call_output',call_id='call_test')))+'\n')
                self.assertFalse(h.approval_notices([CHAT]))

    def test_skip_unrelated_or_automatic_work(self):
        for options in [dict(age=0),dict(age=86410),dict(policy='never'),dict(reviewer='guardian')]:
            with tempfile.TemporaryDirectory() as root:
                h = make_history(Path(root))
                write_session(h,**options)
                self.assertFalse(h.approval_notices([CHAT]))

    def test_identity_and_completion(self):
        with tempfile.TemporaryDirectory() as root:
            h = make_history(Path(root))
            path = write_session(h)
            with closing(sqlite3.connect(h.history)) as db, db:
                db.execute("UPDATE thread_turns SET turn_id='other'")
            self.assertFalse(h.approval_notices([CHAT]))
            with closing(sqlite3.connect(h.history)) as db, db:
                db.execute("UPDATE thread_turns SET turn_id='turn-1',status='completed'")
            self.assertFalse(h.approval_notices([CHAT]))

    def test_status_flag_is_read_only_and_does_not_duplicate_requests(self):
        from approval_notice import with_waiting_flag
        from runtime import SharedRuntime
        from unittest.mock import Mock
        status = dict(type='active',activeFlags=['waitingOnApproval'])
        client = Mock()
        client.call.return_value = {'data':[dict(id='turn-1',status='inProgress')]}
        value = SharedRuntime.execution(client,dict(id=CHAT,status=status))
        self.assertEqual(value['approval_count'], 1)
        self.assertFalse(value['approvals'][0]['choices'])
        real = {'approvals':[{'kind':'command'}]}
        self.assertIs(with_waiting_flag(real,status),real)
        self.assertFalse(with_waiting_flag({},dict(status,type='idle')))
        status['activeFlags']=['waitingOnUserInput']
        self.assertIn('Input', with_waiting_flag({},status)['approvals'][0]['title'])
