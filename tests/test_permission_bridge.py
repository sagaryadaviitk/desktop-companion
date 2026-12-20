import io
import json
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from companion import redact
from permission_bridge import listen, parse_event, PermissionBridge, run_hook
from tests import test_access
from tests.test_companion import CHAT, make_history


def event(tool='Bash'):
    return dict(hook_event_name='PermissionRequest', session_id=CHAT, turn_id='turn-1',
                cwd='/repo/project', tool_name=tool,
                tool_input={'command':'pwd' if tool=='Bash' else '*** Begin Patch\n*** Add File: test.txt\n+test\n*** End Patch',
                            'description':'Test request'})


class HookTests(unittest.TestCase):
    def test_never_broaden_partial_or_unsupported_prompts(self):
        for extra in [dict(tool_input={'command':'echo sk-'+'X'*24}),dict(tool_input={'command':'x'*32001}),
                      dict(tool_input={'command':'pwd','other':True}),dict(tool_input={'command':'hi\u202e'})]:
            _,_,v=parse_event({**event(),**extra},redact)
            self.assertTrue(v['desktop_only'])
            self.assertEqual([c['id'] for c in v['choices']],['decline'])
            self.assertEqual((v['message'],v['details']),('',[]))
        for extra in [dict(agent_id='child'), dict(tool_name='mcp__secure'),
                      dict(turn_id=None),dict(hook_event_name='PreToolUse')]:
            self.assertIsNone(parse_event({**event(),**extra},redact))

    def test_expiry_or_closed_reader_does_not_decide(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'p.sock'
            bridge=PermissionBridge(lambda *_:True,redact,timeout=.1)
            listener=listen(path,bridge)
            try:
                out=io.StringIO()
                run_hook(path,json.dumps(event()).encode(),out)
                self.assertEqual(out.getvalue(),'')
                self.assertFalse(bridge.counts())
                with socket.socket(socket.AF_UNIX) as s:
                    s.connect(str(path))
                    s.sendall(json.dumps(event()).encode()+b'\n')
                    for _ in range(40):
                        if bridge.counts():break
                        time.sleep(.001)
                    v,=bridge.views(CHAT)
                self.assertEqual(bridge.respond(CHAT,v['id'],v['revision'],'allow',{})['state'],'rejected')
            finally:
                listener.shutdown()
                listener.server_close()

    def test_turn_identity_and_archive(self):
        with tempfile.TemporaryDirectory() as d:
            h=make_history(Path(d))
            self.assertFalse(h.permission_current(CHAT,'turn-1'))
            with closing(sqlite3.connect(h.history)) as c, c:c.execute("UPDATE thread_turns SET status='inProgress'")
            self.assertTrue(h.permission_current(CHAT,'turn-1'))
            self.assertFalse(h.permission_current(CHAT,'turn-2'))
            with closing(sqlite3.connect(h.state)) as c, c:c.execute("UPDATE threads SET archived=1")
            self.assertFalse(h.permission_current(CHAT,'turn-1'))


class PairedPermissions(unittest.TestCase):
    setUpClass=classmethod(test_access.GatewayTests.setUpClass.__func__)
    tearDownClass=classmethod(test_access.GatewayTests.tearDownClass.__func__)
    pair=test_access.GatewayTests.pair
    request=test_access.GatewayTests.request

    def test_paired_commands_and_patches_without_owner(self):
        bridge=PermissionBridge(self.history.permission_current,redact,timeout=10)
        path=self.history.home/'p.sock'
        listener=listen(path,bridge)
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        with closing(sqlite3.connect(self.history.history)) as db, db:db.execute("UPDATE thread_turns SET status='inProgress'")
        cookie,_=self.pair()
        csrf=json.loads(self.request('/api/auth/status',cookie=cookie)[2])['csrf']
        with patch.object(self.remote,'permissions',bridge),patch.object(self.remote.bridge,'availability',return_value={'available':True}),patch.object(self.remote.bridge,'send') as send:
            for tool,choice,behavior in [('Bash','allow','allow'),('apply_patch','decline','deny'),('hidden','decline','deny')]:
                prompt=event(tool) if tool!='hidden' else event()
                if tool=='hidden':prompt['tool_input']['command']='echo sk-'+'X'*32
                out=io.StringIO()
                client=threading.Thread(target=run_hook,args=(path,json.dumps(prompt).encode(),out),daemon=True)
                client.start()
                for _ in range(50):
                    if bridge.counts():break
                    time.sleep(.01)
                status=json.loads(self.request('/api/status',cookie=cookie)[2])
                self.assertEqual(status['execution'][CHAT]['approval_count'],1)
                chat='/api/chat?id='+CHAT
                code,headers,data=self.request(chat,cookie=cookie)
                self.assertEqual(code,200)
                view,=json.loads(data)['control']['live']['execution']['approvals']
                if tool=='hidden':
                    self.assertEqual(view['details'],[])
                    self.assertNotIn('X'*32,str(view))
                    self.assertEqual([c['id'] for c in view['choices']],['decline'])
                else:
                    self.assertEqual(view['details'][0]['text'],event(tool)['tool_input']['command'])
                    self.assertEqual([c['id'] for c in view['choices']],['allow','decline'])
                payload=dict(thread_id=CHAT,approval_id=view['id'],revision=view['revision'],choice=choice,answers={})
                url='/api/approvals/respond'
                def submit(data):
                    return self.request(url,'POST',data,cookie,{'X-Companion-CSRF':csrf})[0]
                self.assertEqual(self.request(url,'POST',payload)[0],401)
                self.assertEqual(self.request(url,'POST',payload,cookie)[0],403)
                self.assertEqual(submit({**payload,'thread_id':'wrong'}),409)
                self.assertEqual(submit({**payload,'revision':'0'*64}),409)
                if tool=='hidden':
                    self.assertEqual(submit({**payload,'choice':'allow'}),409)
                    self.assertEqual(bridge.respond(CHAT,view['id'],view['revision'],'allow',{})['state'],'rejected')
                self.assertTrue(client.is_alive())
                self.assertEqual(submit(payload),200)
                client.join(2)
                self.assertEqual(json.loads(out.getvalue())['hookSpecificOutput']['decision'],{'behavior':behavior})
                self.assertFalse(bridge.counts())
                self.assertEqual(submit(payload),200)
                self.assertEqual(submit({**payload,'choice':'session'}),409)
                self.assertEqual(self.request(chat,cookie=cookie,headers={'If-None-Match':headers['ETag']})[0],200)
            send.assert_not_called()
