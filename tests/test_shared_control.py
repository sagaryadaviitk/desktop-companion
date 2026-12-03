import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

from desktop_runtime import DesktopRuntime
from runtime import SharedRuntime
from shared_control import SharedClient, RuntimeUnavailable, private_endpoint


class SharedDesktopTests(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.status = 'idle'
        self.writable = True
        self.identifier = 'chat'
        self.fail_ack = False
        self.after_interrupt = 'interrupted'
        self.latest = {'id': 'turn', 'status': 'inProgress'}
        outer = self

        class Server:
            def __enter__(self):return self
            def __exit__(self, *_):pass
            def call(self, method, params):
                outer.log.append((method, params))
                if method == 'thread/read':
                    return {'thread': {'id': outer.identifier, 'status': {'type': outer.status}, 'canAcceptDirectInput': outer.writable}}
                if method == 'thread/turns/list':return {'data': [outer.latest]}
                if outer.fail_ack:raise RuntimeUnavailable('Connection closed after write')
                if method == 'turn/interrupt':
                    outer.latest = dict(outer.latest, status=outer.after_interrupt)
                    return {}
                if method == 'turn/start':return {'turn': outer.latest}
                if method == 'turn/steer':return {'turnId': 'turn'}
                raise AssertionError(method)

        self.shared = SharedRuntime('/unused')
        self.shared.client = Server
        self.thread = {'id': 'chat', 'archived': False}
        self.runtime = DesktopRuntime('/unused', lambda _: self.thread, shared=self.shared)
        self.runtime.client = Mock(side_effect=ConnectionRefusedError())

    def test_refused_listener_uses_existing_shared_chat_for_send_and_steer(self):
        self.assertTrue(self.runtime.connection('chat')['connected'])
        live = self.runtime.capabilities('chat')
        self.assertTrue(live['send_now']);self.assertFalse(live['steer'])
        sent = self.runtime.send_now('chat', 'hello')
        self.status = 'active'
        self.assertEqual(self.runtime.execution_state('chat')['turn_id'], sent['turn_id'])
        self.assertTrue(self.runtime.capabilities('chat')['steer'])
        steered = self.runtime.steer('chat', 'update', 'turn')
        writes = [(m,p) for m,p in self.log if m.startswith('turn/')]
        self.assertEqual([m for m,p in writes], ['turn/start', 'turn/steer'])
        self.assertEqual(writes[1][1]['expectedTurnId'], 'turn')
        self.assertEqual([p['clientUserMessageId'] for m,p in writes], [sent['client_id'], steered['client_id']])
        self.assertNotEqual(sent['client_id'], steered['client_id'])
        self.assertTrue(all(p.get('includeTurns') is False for m,p in self.log if m=='thread/read'))
        self.assertTrue(all(p['itemsView']=='notLoaded' and p['limit']==1 for m,p in self.log if m=='thread/turns/list'))

    def test_uncertain_ack_is_never_dispatched_twice(self):
        self.fail_ack = True
        with self.assertRaises(RuntimeUnavailable):self.runtime.send_now('chat','once')
        self.assertEqual(sum(m=='turn/start' for m,_ in self.log),1)
        self.assertEqual(self.runtime.client.call_count,1)

    def test_stored_read_only_wrong_and_archived_chats_cannot_send(self):
        for state,write,identity,archived in [('notLoaded', True,'chat',False),('idle',False,'chat',False),('idle',True,'wrong',False),('idle',True,'chat',True)]:
            self.status,self.writable,self.identifier,self.thread['archived']=state,write,identity,archived
            with self.subTest(state=state,write=write,id=identity,archived=archived),self.assertRaises((OSError,RuntimeUnavailable)):
                self.runtime.send_now('chat','unsent')
        self.assertFalse(any(m.startswith('turn/') for m,_ in self.log))

    def test_unknown_and_changed_turn_cannot_steer(self):
        self.status = 'active'
        self.latest = {'id':'turn','status':'completed'}
        self.assertFalse(self.runtime.capabilities('chat')['steer'])
        with self.assertRaises(RuntimeUnavailable):self.runtime.steer('chat','unsent','turn')
        self.latest['status']='inProgress'
        with self.assertRaises(RuntimeUnavailable):self.runtime.steer('chat','unsent','earlier')
        self.assertFalse(any(m.startswith('turn/') for m,_ in self.log))

    def test_stop_checks_owner_and_turn_and_confirms_interruption(self):
        self.status = 'active'
        for final, expected in [('interrupted', 'stopped'), ('completed', 'changed'), ('inProgress', 'requested')]:
            with self.subTest(final=final):
                self.log.clear()
                self.latest['status'] = 'inProgress'
                self.after_interrupt = final
                self.assertEqual(self.runtime.stop_turn('chat', 'turn')['state'], expected)
                writes = [(m,p) for m,p in self.log if m.startswith('turn/')]
                self.assertEqual(writes, [('turn/interrupt', {'threadId':'chat','turnId':'turn'})])
                self.assertEqual(self.log[-1][0], 'thread/turns/list')

    def test_stop_never_targets_a_newer_reply_or_an_unknown_owner(self):
        self.status = 'active'
        self.assertEqual(self.runtime.stop_turn('chat', 'previous')['state'], 'changed')
        self.writable = False
        self.assertTrue(self.runtime.stop_turn('chat', 'turn')['retryable'])
        with self.assertRaises(ValueError):
            self.runtime.stop_turn('chat', '')
        self.assertFalse(any(m.startswith('turn/') for m,_ in self.log))

    def test_stop_lost_ack_is_uncertain(self):
        self.status = 'active'
        self.fail_ack = True
        result = self.runtime.stop_turn('chat', 'turn')
        self.assertEqual(result['state'], 'unknown')
        self.assertNotIn('retryable', result)
        self.assertEqual(sum(m=='turn/interrupt' for m,_ in self.log), 1)

    def test_response_matching_ignores_notifications_and_unrelated_ids(self):
        ws = Mock();ws.recv.side_effect = [json.dumps(x) for x in [{'method':'notice','id':1},{'id':7,'result':{}},{'id':1,'result':{'ok':True}}]]
        obj = SharedClient.__new__(SharedClient);obj.socket=ws;obj.serial=0;obj.timeout=1;obj.protocol_error=ConnectionError
        self.assertEqual(obj.call('thread/read',{}),{'ok':True})
        ws.send.assert_called_once()
        ws.recv.side_effect=TimeoutError()
        with self.assertRaises(RuntimeUnavailable):obj.call('turn/start',{})
        self.assertEqual(ws.send.call_count,2)

    def test_managed_alias_requires_private_canonical_target(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as temp:
            base=Path(temp).resolve();logical=base/'control'/'endpoint';logical.parent.mkdir(mode=0o700)
            directory=base/f'codex-daemon-{os.getuid()}';directory.mkdir(mode=0o700)
            real=directory/hashlib.sha256(os.fsencode(logical)).hexdigest()
            # Use a short Unix path for the fixture on macOS.
            with socket.socket(socket.AF_UNIX) as endpoint:
                bound=base/'s';endpoint.bind(str(bound));bound.rename(real);real.chmod(0o600);logical.symlink_to(real)
                with patch('shared_control.Path.resolve',return_value=base):
                    self.assertEqual(private_endpoint(logical),real)
                    directory.chmod(0o755);self.assertIsNone(private_endpoint(logical));directory.chmod(0o700)
                    real.chmod(0o660);self.assertIsNone(private_endpoint(logical))
