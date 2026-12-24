from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from companion import Bridge, CommandJournal, CompanionServer, ControlError, History, redact, visible_user_text, is_scheduled_input, initialize_remote_origin
from access import RemoteSettings
from desktop_runtime import EarlierWorkPending, SendNotDispatched
from runtime import RpcRejected, RuntimeUnavailable


CHAT = "test-chat-1234567890"
HEARTBEAT='<heartbeat>\n<automation_id>test-monitor</automation_id>\n<current_time_iso>2026-10-20T18:17:41.696Z</current_time_iso>\n<instructions>INTERNAL_SCHEDULE_TRIGGER</instructions>\n</heartbeat>'


def make_history(root):
    state = sqlite3.connect(root / "state_5.sqlite")
    state.execute("CREATE TABLE threads(id TEXT,name TEXT,title TEXT,cwd TEXT,updated_at INTEGER,updated_at_ms INTEGER,is_pinned INTEGER,archived INTEGER,agent_path TEXT,recency_at_ms INTEGER,project_id TEXT,model TEXT,git_branch TEXT)")
    state.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (CHAT,"My existing chat","Original title","/repo/project",1,1000,0,0,"/root",1000,"project-1","test-model","main"))
    state.execute("CREATE TABLE projects(id TEXT,name TEXT,position INTEGER,created_at_ms INTEGER)")
    state.execute("CREATE TABLE project_roots(project_id TEXT,path TEXT,position INTEGER)")
    state.execute("INSERT INTO projects VALUES ('project-1','My project',0,1000)")
    state.execute("INSERT INTO projects VALUES ('empty-project','Empty project',1,1000)")
    state.commit(); state.close()
    history = sqlite3.connect(root / "thread_history_1.sqlite")
    history.execute("CREATE TABLE thread_turns(thread_id TEXT,turn_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER,rollout_ordinal INTEGER)")
    history.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)", (CHAT,"turn-1","completed",1,2,1))
    history.execute("CREATE TABLE thread_items(thread_id TEXT,item_id TEXT,item_type TEXT,item_json TEXT,created_at_ms INTEGER,started_at_ms INTEGER,completed_at_ms INTEGER,rollout_ordinal INTEGER)")
    for ordinal, kind, payload in [
        (1,"userMessage",{"content":[{"type":"text","text":"Review my code"}]}),
        (2,"reasoning",{"text":"PRIVATE_INTERNAL_REASONING"}),
        (3,"commandExecution",{"text":"PRIVATE_TOOL_OUTPUT"}),
        (4,"agentMessage",{"text":"<script>alert('x')</script> done","phase":"final"}),
    ]:
        history.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)",(CHAT,str(ordinal),kind,json.dumps(payload),1000+ordinal,None,None,ordinal))
    history.commit(); history.close()
    return History(root)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.history=make_history(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_only_visible_messages_and_original_names(self):
        thread=self.history.read_thread(CHAT)
        self.assertEqual(thread["title"],"My existing chat")
        self.assertEqual(len(thread["messages"]),2)
        serialized=json.dumps(thread)
        self.assertNotIn("PRIVATE_INTERNAL_REASONING",serialized)
        self.assertNotIn("PRIVATE_TOOL_OUTPUT",serialized)
        self.assertEqual(thread["last_recorded_turn"]["status"],"completed")

    def test_public_user_identity_reconciles_delivery_without_exposing_other_metadata(self):
        identity='00000000-0000-4000-8000-000000000001'
        with closing(sqlite3.connect(self.root/'thread_history_1.sqlite')) as db, db:
            db.execute('UPDATE thread_items SET item_json=? WHERE item_id=?',(json.dumps({'content':[{'type':'text','text':'Hello'}],'clientId':identity,'private_context':'NEVER_EXPOSE'}),'1'))
        thread=self.history.read_thread(CHAT)
        self.assertEqual(thread['messages'][0]['client_id'],identity)
        self.assertIsNone(thread['messages'][1]['client_id'])
        self.assertNotIn('NEVER_EXPOSE',json.dumps(thread))

    def test_live_action_metadata_does_not_read_transcripts_or_skip_opaque_queue_items(self):
        with patch.object(self.history,'read_thread',side_effect=AssertionError('unexpected transcript read')):
            self.assertEqual(self.history.action_context(CHAT),{'archived':False,'details':{'folder':'/repo/project'},'pending_instructions':False})
            with self.assertRaises(KeyError):self.history.action_context('unknown')
            with closing(sqlite3.connect(self.root/'queue_1.sqlite')) as db,db:
                db.execute('CREATE TABLE queued_items(thread_id TEXT)')
                db.execute('INSERT INTO queued_items VALUES (?)',(CHAT,))
            self.assertTrue(self.history.action_context(CHAT)['pending_instructions'])
            with closing(sqlite3.connect(self.root/'state_5.sqlite')) as db,db:
                db.execute('UPDATE threads SET archived=1 WHERE id=?',(CHAT,))
            self.assertTrue(self.history.action_context(CHAT)['archived'])

    def test_recent_uses_latest_recorded_action_including_tools_and_queued_input(self):
        with closing(sqlite3.connect(self.root/'state_5.sqlite')) as db, db:
            for identity in ('tool-chat','queued-chat','pinned-chat'):
                db.execute('INSERT INTO threads SELECT ?,name,title,cwd,updated_at,updated_at_ms,1,archived,agent_path,9000,project_id,model,git_branch FROM threads WHERE id=?',(identity,CHAT))
        with closing(sqlite3.connect(self.root/'thread_history_1.sqlite')) as db, db:
            db.execute('INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)',('tool-chat','tool','mcpToolCall','{}',10000,11000,13000,1))
        with closing(sqlite3.connect(self.root/'queue_1.sqlite')) as db, db:
            db.execute('CREATE TABLE queued_items(id TEXT,thread_id TEXT,payload_json TEXT,created_at_ms INTEGER,updated_at_ms INTEGER,queue_order INTEGER)')
            db.execute("INSERT INTO queued_items VALUES ('queued','queued-chat','{}',12000,14000,1)")
        chats=self.history.list_threads()
        self.assertEqual([c['id'] for c in chats],['queued-chat','tool-chat','pinned-chat',CHAT])
        self.assertEqual(chats[0]['last_activity_at'],14000)
        self.assertEqual(chats[1]['last_activity_at'],13000)

    def test_page_is_prefix_of_final_order_even_when_queue_or_tools_overtake_desktop_recency(self):
        with closing(sqlite3.connect(self.history.state)) as db,db:
            for tag in ('tool','queued','newer','newest'):
                db.execute("INSERT INTO threads SELECT ?,name,title,cwd,updated_at,updated_at_ms,is_pinned,archived,agent_path,?,project_id,model,git_branch FROM threads WHERE id=?",
                           (tag,10000 if tag.startswith('new') else 100,CHAT))
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute("INSERT INTO thread_items VALUES ('tool','tool','commandExecution','{}',1000,2000,15000,1)")
        with closing(sqlite3.connect(self.root/'queue_1.sqlite')) as db,db:
            db.execute('CREATE TABLE queued_items(thread_id TEXT, created_at_ms INTEGER)')
            db.execute("INSERT INTO queued_items VALUES ('queued',16000)")
        with patch.object(self.history,'message_summaries',wraps=self.history.message_summaries) as preview:
            page=self.history.list_threads(limit=2)
            self.assertEqual([r['id'] for r in page],['queued','tool'])
            self.assertEqual(preview.call_count,2)
        self.assertEqual(page,self.history.list_threads()[:2])

    def test_indexed_recency_tracks_completed_old_tools_while_preserving_latest_chat(self):
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.executescript("""
                ALTER TABLE thread_items ADD COLUMN updated_at_ordinal INTEGER DEFAULT 0;
                CREATE INDEX idx_thread_items_updated_page ON thread_items(thread_id,updated_at_ordinal);
                CREATE UNIQUE INDEX idx_thread_items_page ON thread_items(thread_id,rollout_ordinal);
                UPDATE thread_items SET updated_at_ordinal=rollout_ordinal;
                UPDATE thread_items SET created_at_ms=9000 WHERE item_id='4';
            """)
            db.executemany('INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?,?)',
                [(CHAT,str(i),'reasoning','{}',99999,None,None,i,i) for i in range(5,24)])
        first=self.history.list_threads(limit=1)[0]
        self.assertEqual(first['last_activity_at'],9000)
        self.assertNotIn('rollout_ordinal',first['last_recorded_turn'])
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute("UPDATE thread_items SET completed_at_ms=12000,updated_at_ordinal=24 WHERE item_id='3'")
            db.execute("UPDATE thread_items SET item_json=?,updated_at_ordinal=25 WHERE item_id='4'",(json.dumps({'text':'Revised'}),))
        latest=self.history.list_threads()[0]
        self.assertEqual(latest['last_activity_at'],12000)
        self.assertEqual(latest['preview'],'Revised')
        self.assertNotEqual(first['message_revision'],latest['message_revision'])
        self.assertEqual(self.history.current_message_revision(CHAT),latest['message_revision'])
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute('UPDATE thread_items SET updated_at_ordinal=0')
            db.execute("UPDATE thread_items SET completed_at_ms=16000 WHERE item_id='3'")
        self.assertEqual(self.history.list_threads()[0]['last_activity_at'],16000)
        for identifier in ['missing','../../unsafe',None]:
            with self.assertRaises(KeyError):self.history.current_message_revision(identifier)

    def indexed_projection(self):
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.executescript("""
                ALTER TABLE thread_items ADD COLUMN updated_at_ordinal INTEGER DEFAULT 0;
                CREATE INDEX idx_thread_items_updated_page ON thread_items(thread_id,updated_at_ordinal);
                CREATE UNIQUE INDEX idx_thread_items_page ON thread_items(thread_id,rollout_ordinal);
                UPDATE thread_items SET updated_at_ordinal=rollout_ordinal;
                CREATE TABLE thread_history_projection_state(
                    thread_id TEXT PRIMARY KEY, items_revision TEXT,
                    items_revision_byte_offset INTEGER, next_rollout_byte_offset INTEGER);
            """)
            db.execute("INSERT INTO thread_history_projection_state VALUES (?, 'first', 101, 101)",(CHAT,))

    def test_opening_excerpt_uses_only_the_latest_redacted_message(self):
        with closing(sqlite3.connect(self.history.history)) as db,db:
            text='a'*240+' password=nevervisible123 '+('z'*1200)
            db.execute("UPDATE thread_items SET item_json=? WHERE item_id='4'",(json.dumps({'text':text}),))
        with patch.object(self.history,'read_thread',side_effect=AssertionError('full chat read')):
            item=self.history.list_threads()[0]
        self.assertEqual(item['preview'],'a'*220)
        self.assertEqual(len(item['preview_more']),981)
        self.assertTrue(item['preview_more'].endswith('…'))
        self.assertIn('[hidden]',item['preview_more'])
        self.assertNotIn('nevervisible',str(item))
        self.assertNotIn('PRIVATE_TOOL_OUTPUT',str(item))
        self.assertNotIn('preview_more',self.history.read_thread(CHAT))

    def test_page_reuse_requires_complete_revision_and_rechecks_turn(self):
        from unittest.mock import patch
        self.indexed_projection()
        journal=CommandJournal(Path(self.temp.name)/'page.sqlite')
        def read():
            return self.history.read_thread(CHAT,journal=journal)
        with patch.object(self.history,'_message_page',wraps=self.history._message_page) as page:
            read()['messages'][0]['text']='mutated'
            with closing(sqlite3.connect(self.history.history)) as db,db:
                db.execute("UPDATE thread_turns SET status='interrupted'")
            fresh=read()
            self.assertEqual(fresh['last_recorded_turn']['status'],'interrupted')
            self.assertEqual(fresh['messages'][0]['text'],'Review my code')
            self.assertEqual(page.call_count,1)
            with closing(sqlite3.connect(self.history.history)) as db,db:
                db.execute("UPDATE thread_items SET item_json=? WHERE item_id='4'",(json.dumps({'text':'Updated'}),))
                db.execute("UPDATE thread_history_projection_state SET items_revision='new'")
            self.assertEqual(read()['messages'][-1]['text'],'Updated')
            self.history.read_thread(CHAT)
            self.assertEqual(page.call_count,3)
            with closing(sqlite3.connect(self.history.history)) as db,db:
                db.execute("UPDATE thread_history_projection_state SET next_rollout_byte_offset=102")
            read()
            read()
            self.assertEqual(page.call_count,5)

    def test_same_ordinal_correction_invalidates_activity_and_preview_in_one_snapshot(self):
        self.indexed_projection()
        initial=self.history.list_threads()[0]
        # A turn can change independently of item text. Unchanged items
        # must not cause a new preview scan, even across page sizes.
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute("UPDATE thread_turns SET status='interrupted'")
        with patch.object(self.history,'message_summaries',side_effect=AssertionError('duplicate preview')):
            repeated=self.history.list_threads(limit=40)[0]
        self.assertEqual(repeated['last_recorded_turn']['status'],'interrupted')
        self.assertEqual(repeated['preview'],initial['preview'])
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute("UPDATE thread_items SET item_json=?,completed_at_ms=13000 WHERE item_id='4'",
                       (json.dumps({'text':'Changed','questions':[{'title':'Choose'}],'delivery':'async'}),))
            db.execute("UPDATE thread_history_projection_state SET items_revision='second'")
            db.execute("UPDATE thread_turns SET status='inProgress'")
        changed=self.history.list_threads()[0]
        self.assertEqual((changed['preview'],changed['last_activity_at'],changed['question_count']),('Changed',13000,1))
        self.assertNotEqual(changed['message_revision'],initial['message_revision'])
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute("UPDATE thread_turns SET status='completed'")
        self.assertEqual(self.history.list_threads()[0]['question_count'],0)

    def test_incomplete_projection_never_reuses_old_previews_or_timestamps(self):
        self.indexed_projection()
        self.history.list_threads()
        for index,statement in enumerate((
                "UPDATE thread_history_projection_state SET next_rollout_byte_offset=104",
                "UPDATE thread_history_projection_state SET items_revision=NULL,items_revision_byte_offset=104",
                "DELETE FROM thread_history_projection_state")):
            with closing(sqlite3.connect(self.history.history)) as db,db:
                db.execute(statement)
                db.execute("UPDATE thread_items SET item_json=?,created_at_ms=? WHERE item_id='4'",
                           (json.dumps({'text':str(index)}),16000+index))
            row=self.history.list_threads()[0]
            self.assertEqual((row['preview'],row['last_activity_at']),(str(index),16000+index))

    def test_large_patches_keep_the_chat_and_smaller_previews_available(self):
        # One generated file must not block the transcript or consume space
        # for a smaller file. Never expose a prefix before redacting a diff.
        huge = 'x' * 23996 + ' sk-' + 'y' * 2500000
        changes = [{'path':'large.txt','diff':huge},
                   {'path':'small.txt','diff':'+ ok'},
                   {'path':'large.txt','diff':'older version'}]
        with closing(sqlite3.connect(self.history.history)) as db, db:
            db.execute("UPDATE thread_items SET item_type='fileChange',item_json=? WHERE item_id='3'",
                       (json.dumps({'status':'completed','changes':changes}),))
        with patch('companion.redact', wraps=redact) as clean:
            data = self.history.read_thread(CHAT)
        self.assertEqual(len(data['messages']), 2)
        self.assertEqual([item['path'] for item in data['changes']], ['large.txt','small.txt'])
        large, small = data['changes']
        self.assertTrue(large['truncated'])
        self.assertEqual(large['status'], 'completed')
        self.assertEqual(len(large['diff']), 0)
        self.assertEqual(small['diff'], '+ ok')
        self.assertFalse(small['truncated'])
        self.assertFalse(any(call.args[0] == huge for call in clean.call_args_list))

    def test_preview_limits_bound_redaction_and_keep_the_latest_file_status(self):
        # The credential crosses the display cutoff. It must be masked before
        # the preview is shortened even if there is only room for a few bytes.
        secret = 'sk-' + 'z' * 32
        records = [{'path':str(i),'diff':('+' * 23990) + ' ' + secret} for i in range(13)]
        records += [{'path':'over','diff':'not displayed'}, {'path':'empty','diff':None}]
        rows = [{'item_type':'fileChange','item_json':json.dumps({'changes':records})}]
        with patch('companion.redact', wraps=redact) as clean:
            _, _, changes = self.history.public_activity(rows)
        self.assertEqual(sum(len(c['diff']) for c in changes), 300000)
        self.assertNotIn('sk-zz', str(changes))
        self.assertTrue(all(c['truncated'] for c in changes[:-1]))
        self.assertFalse(changes[-1]['truncated'])
        self.assertFalse(any(call.args[0] == 'not displayed' for call in clean.call_args_list))

    def test_patch_scan_budget_is_shared_across_edits_and_leaves_room_for_small_files(self):
        def record(path, diff):
            value = {'changes':[{'path':path,'diff':diff}]}
            return {'item_type':'fileChange','item_json':json.dumps(value)}
        # Model a small window without allocating hundreds of megabytes.
        with patch.object(History, 'PATCH_WINDOW', 2), patch.object(History, 'PATCH_PREVIEW', 10):
            rows = [record('a','+'*15),record('a','stale'),record('b','+'*6),record('c','+'*5)]
            _, _, changes = History.public_activity(rows)
        self.assertEqual([(c['path'],c['diff'],c['truncated']) for c in changes],
                         [('a','+'*10,True),('b','',True),('c','+'*5,False)])

    def test_open_chat_reuses_only_redacted_changes_and_checks_active_turn_every_time(self):
        self.indexed_projection()
        secret='github_pat_'+'x'*30
        def update(phase, revision):
            with closing(sqlite3.connect(self.history.history)) as db,db:
                db.execute("UPDATE thread_items SET item_type='fileChange',item_json=? WHERE item_id='3'",
                           (json.dumps({'changes':[{'path':'test.py','diff':phase+' '+secret}]}),))
                db.execute("UPDATE thread_history_projection_state SET items_revision=?",(revision,))
        update('one','first')
        with patch.object(self.history,'public_activity',wraps=self.history.public_activity) as parse:
            one=self.history.read_thread(CHAT)
            self.assertNotIn(secret,str(self.history.changes_cache.values))
            one['changes'][0]['diff']='mutated'
            with closing(sqlite3.connect(self.history.history)) as db,db:
                db.execute("UPDATE thread_turns SET status='inProgress'")
            two=self.history.read_thread(CHAT)
            self.assertTrue(two['changes'][0]['diff'].startswith('one '))
            self.assertEqual(two['last_recorded_turn']['status'],'inProgress')
            self.assertEqual(self.history.read_thread(CHAT,before=3)['changes'],[])
            self.assertEqual(parse.call_count,1)
            update('two','new')
            self.assertTrue(self.history.read_thread(CHAT)['changes'][0]['diff'].startswith('two '))
            update('three',None)
            self.assertTrue(self.history.read_thread(CHAT)['changes'][0]['diff'].startswith('three '))
            self.assertEqual(parse.call_count,3)

    def test_workspace_lookup_shared_only_inside_a_single_list(self):
        with closing(sqlite3.connect(self.history.state)) as db,db:
            db.execute('UPDATE threads SET project_id=NULL')
            db.execute("INSERT INTO project_roots VALUES ('first','/repo',0)")
            db.execute("INSERT INTO threads SELECT 'another',name,title,cwd,updated_at,updated_at_ms,is_pinned,archived,agent_path,recency_at_ms,project_id,model,git_branch FROM threads WHERE id=?",(CHAT,))
        with patch.object(self.history,'_workspace',wraps=self.history._workspace) as lookup:
            rows=self.history.list_threads()
            self.assertEqual(lookup.call_count,1)
            self.assertEqual([row['project_key'] for row in rows],['project:first']*2)
            with closing(sqlite3.connect(self.history.state)) as db,db:
                db.execute("UPDATE project_roots SET project_id='second'")
            fresh=self.history.list_threads()
            self.assertEqual(lookup.call_count,2)
            self.assertEqual([row['project_key'] for row in fresh],['project:second']*2)
            self.assertIsNot(fresh[0]['project_keys'],fresh[1]['project_keys'])

    def test_preview_and_receipt_keep_different_user_and_assistant_revisions(self):
        prior=self.history.current_message_revision(CHAT)
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute('INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)',
                (CHAT,'5','userMessage',json.dumps({'content':[{'type':'text','text':'Next'}]}),13999,None,None,5))
        latest=self.history.list_threads()[0]
        self.assertEqual(latest['preview'],'Next')
        self.assertEqual(latest['preview_role'],'user')
        self.assertEqual(latest['message_revision'],prior)
        self.assertEqual(self.history.current_message_revision(CHAT),prior)

    def test_reading_does_not_change_source_databases(self):
        paths=[self.root/"state_5.sqlite",self.root/"thread_history_1.sqlite"]
        before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
        self.history.list_threads();self.history.read_thread(CHAT)
        self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths])

    def test_missing_database_is_not_created(self):
        missing=self.root/"missing";missing.mkdir()
        with self.assertRaises(sqlite3.Error):History(missing).list_threads()
        self.assertEqual(list(missing.iterdir()),[])

    def test_arbitrary_paths_and_injection_rejected(self):
        for bad in ["../../auth.json","x' OR 1=1 --","",CHAT+"/"]:
            with self.assertRaises(KeyError):self.history.read_thread(bad)

    def test_common_credentials_are_redacted(self):
        for value in ["sk-"+"a"*30,"xoxb-"+"1"*30,"github_pat_"+"x"*30]:
            self.assertNotIn(value,redact("test "+value))
        self.assertNotIn("secretvalue123",redact('Authorization: Bearer secretvalue123'))
        self.assertNotIn("secretvalue123",redact('{"password":"secretvalue123"}'))
        self.assertNotIn("AAAABBBB",redact("-----BEGIN RSA PRIVATE KEY-----\nAAAABBBB\n-----END RSA PRIVATE KEY-----"))

    def test_pending_instructions_are_labelled_separately_from_history(self):
        connection=sqlite3.connect(self.root/"queue_1.sqlite")
        connection.execute("CREATE TABLE queued_items(id TEXT,thread_id TEXT,payload_json TEXT,created_at_ms INTEGER,queue_order INTEGER)")
        payload={"UserInput":{"content":[{"type":"text","text":"Do the next check"}]}}
        connection.execute("INSERT INTO queued_items VALUES (?,?,?,?,?)",("queue-1",CHAT,json.dumps(payload),2000,1))
        connection.commit();connection.close()
        thread=self.history.read_thread(CHAT)
        self.assertEqual(thread["pending_instructions"][0]["text"],"Do the next check")
        self.assertEqual(len(thread["messages"]),2)

    def test_history_pages_preserve_order_without_skips_or_overlap(self):
        connection=sqlite3.connect(self.root/"thread_history_1.sqlite")
        for ordinal in range(5,260):
            connection.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)",(CHAT,str(ordinal),"agentMessage",json.dumps({"text":f"Message {ordinal}"}),1000+ordinal,None,None,ordinal))
        connection.commit();connection.close()
        pages=[];cursor=None
        while True:
            page=self.history.read_thread(CHAT,before=cursor)
            ordinals=[item["ordinal"] for item in page["messages"]]
            self.assertEqual(ordinals,sorted(ordinals))
            pages.insert(0,ordinals)
            cursor=page["next_before"]
            if cursor is None:break
        combined=[ordinal for page in pages for ordinal in page]
        self.assertEqual(combined,[1,4]+list(range(5,260)))
        self.assertEqual(len(combined),len(set(combined)))

    def test_long_reply_is_not_silently_truncated(self):
        text="Complete response "*2000+"END_OF_RESPONSE"
        connection=sqlite3.connect(self.root/"thread_history_1.sqlite")
        connection.execute("UPDATE thread_items SET item_json=? WHERE item_id='4'",(json.dumps({"text":text}),))
        connection.commit();connection.close()
        self.assertEqual(self.history.read_thread(CHAT)["messages"][-1]["text"],text)

    def test_machine_envelopes_are_cleaned_without_changing_user_examples(self):
        envelope='<in-app-browser-context source="ambient-ui-state">\nAmbient content\n</in-app-browser-context>\n\n## My request:\nShow my chats'
        self.assertEqual(visible_user_text(envelope),"Show my chats")
        example="Here is an example: "+envelope
        self.assertEqual(visible_user_text(example),example)
        self.assertEqual(visible_user_text("<environment_context>metadata</environment_context>"),"")
        reply='<send_user_message_question_reply>'+json.dumps([{"question":"Where?","answer":"Anywhere"}])+'</send_user_message_question_reply>'
        self.assertEqual(visible_user_text(reply),"Where?\n\nAnywhere")
        self.assertEqual(visible_user_text("<send_user_message_question_reply>invalid</send_user_message_question_reply>"),"<send_user_message_question_reply>invalid</send_user_message_question_reply>")

    def test_invalid_history_cursor_rejected(self):
        for cursor in [0,-1,True,"4",2**63]:
            with self.assertRaises(ValueError):self.history.read_thread(CHAT,before=cursor)

    def test_scheduler_provenance_and_exact_legacy_envelopes_are_hidden(self):
        envelope={'content':[{'type':'text','text':HEARTBEAT}]}
        self.assertTrue(is_scheduled_input(envelope))
        self.assertTrue(is_scheduled_input({'internal_chat_message_metadata_passthrough':{'content_item_kinds':['user.heartbeat']},'content':[{'type':'text','text':'Internal trigger without XML'}]}))
        for text in ['My heartbeat is normal','Explain this example:\n'+HEARTBEAT,'```xml\n'+HEARTBEAT+'\n```','> '+HEARTBEAT,HEARTBEAT.replace('<automation_id>test-monitor</automation_id>','')]:
            self.assertFalse(is_scheduled_input({'content':[{'type':'text','text':text}]}))
        self.assertFalse(is_scheduled_input({**envelope,'clientId':'human-receipt'}))
        self.assertFalse(is_scheduled_input({**envelope,'internal_chat_message_metadata_passthrough':{'content_item_kinds':['user.text']}}))
        self.assertFalse(is_scheduled_input({'content':envelope['content']+[{'type':'localImage','path':'example.jpg'}]}))

    def test_hidden_scheduler_input_never_leaks_into_messages_or_latest_preview(self):
        revision=self.history.read_thread(CHAT)['message_revision']
        with closing(sqlite3.connect(self.history.history)) as db, db:
            for ordinal in (5,6):db.execute('INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)',(CHAT,str(ordinal),'userMessage',json.dumps({'clientId':None,'content':[{'type':'text','text':HEARTBEAT}]}),1000+ordinal,None,None,ordinal))
        page=self.history.read_thread(CHAT);chat=self.history.list_threads()[0]
        self.assertEqual(len(page['messages']),2);self.assertNotIn('INTERNAL_SCHEDULE_TRIGGER',json.dumps(page));self.assertEqual(chat['preview_role'],'assistant');self.assertIn('done',chat['preview']);self.assertEqual(chat['last_message_at'],1004);self.assertEqual(chat['message_revision'],revision)

    def test_scheduler_filter_applies_to_older_pages_and_keeps_assistant_results(self):
        with closing(sqlite3.connect(self.history.history)) as db, db:
            for ordinal in range(5,260):
                kind='agentMessage' if ordinal%30==0 else 'userMessage'
                value={'text':f'Monitor result {ordinal}'} if kind=='agentMessage' else {'content':[{'type':'text','text':HEARTBEAT}]}
                db.execute('INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)',(CHAT,str(ordinal),kind,json.dumps(value),1000+ordinal,None,None,ordinal))
        cursor=None;messages=[]
        while True:
            page=self.history.read_thread(CHAT,before=cursor);messages=page['messages']+messages;cursor=page['next_before']
            if cursor is None:break
        self.assertEqual([item['ordinal'] for item in messages],[1,4]+list(range(30,260,30)))
        self.assertNotIn('INTERNAL_SCHEDULE_TRIGGER',json.dumps(messages))

    def test_catalog_has_no_hundred_chat_cap_and_preserves_archive_and_child_scope(self):
        connection=sqlite3.connect(self.root/"state_5.sqlite")
        for index in range(130):
            connection.execute("INSERT INTO threads SELECT ?,name,title,cwd,updated_at,updated_at_ms,is_pinned,?,?,recency_at_ms,project_id,model,git_branch FROM threads WHERE id=?",(f"other-chat-{index}",int(index==129),"/root/child" if index==128 else "/root",CHAT))
        connection.commit();connection.close()
        self.assertEqual(len(self.history.list_threads()),129)
        all_chats=self.history.list_threads(include_archived=True,include_children=True)
        self.assertEqual(len(all_chats),131)
        projects=self.history.list_projects(all_chats)
        self.assertEqual(projects[0]["chat_count"],131)
        self.assertEqual(projects[0]["archived_count"],1)
        self.assertEqual(projects[1]["name"],"Empty project")
        self.assertEqual(projects[1]["chat_count"],0)
        self.assertTrue(self.history.read_thread("other-chat-129")["archived"])
        self.assertTrue(self.history.read_thread("other-chat-128")["subagent"])

    def test_legacy_chats_match_the_most_specific_project_root(self):
        connection=sqlite3.connect(self.root/"state_5.sqlite")
        connection.execute("UPDATE threads SET project_id=NULL,cwd='/repo/project/nested'")
        connection.execute("INSERT INTO project_roots VALUES ('empty-project','/repo',0)")
        connection.execute("INSERT INTO project_roots VALUES ('project-1','/repo/project',0)")
        connection.commit();connection.close()
        self.assertEqual(self.history.list_threads()[0]["project_key"],"project:project-1")
        self.assertEqual(self.history.read_thread(CHAT)["project_key"],"project:project-1")

    def test_ambiguous_project_root_groups_the_chat_under_its_actual_folder(self):
        connection=sqlite3.connect(self.root/"state_5.sqlite")
        connection.execute("UPDATE threads SET project_id=NULL")
        connection.execute("INSERT INTO project_roots VALUES ('empty-project','/repo/project',0)")
        connection.execute("INSERT INTO project_roots VALUES ('project-1','/repo/project',0)")
        connection.commit();connection.close()
        chats=self.history.list_threads()
        self.assertTrue(chats[0]["project_key"].startswith("folder:"))
        self.assertEqual(chats[0]["project_keys"],[chats[0]["project_key"]])
        self.assertEqual([p["chat_count"] for p in self.history.list_projects(chats)],[0,0,1])

    def test_activity_allowlist_omits_private_payloads_and_redacts_recorded_patches(self):
        connection=sqlite3.connect(self.root/"thread_history_1.sqlite")
        payloads=[("mcpToolCall",{"status":"failed","arguments":{"secret":"PRIVATE_ARGUMENT"},"result":"PRIVATE_RESULT","tool":"PRIVATE_TOOL_NAME"}),
                  ("commandExecution",{"status":"completed","command":"PRIVATE_COMMAND","aggregatedOutput":"PRIVATE_LOG"}),
                  ("fileChange",{"status":"completed","changes":[{"path":"source.py","diff":"+ api_key = 'github_pat_"+"x"*30+"'"}]}),
                  ("plan",{"text":"1. Verify\n2. Deliver"})]
        for ordinal,(kind,payload) in enumerate(payloads,5):
            connection.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)",(CHAT,str(ordinal),kind,json.dumps(payload),1000+ordinal,None,None,ordinal))
        connection.commit();connection.close()
        thread=self.history.read_thread(CHAT)
        serialized=json.dumps(thread)
        for private in ["PRIVATE_ARGUMENT","PRIVATE_RESULT","PRIVATE_TOOL_NAME","PRIVATE_COMMAND","PRIVATE_LOG","github_pat_"+"x"*30]:self.assertNotIn(private,serialized)
        self.assertEqual(thread["changes"][0]["path"],"source.py")
        self.assertIn("hidden",thread["changes"][0]["diff"])
        self.assertEqual(thread["plans"][0]["text"],"1. Verify\n2. Deliver")


class OriginContinuityTests(unittest.TestCase):
    def test_web_only_start_preserves_only_a_fresh_matching_live_controller(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);settings=RemoteSettings(root/'remote.json');config=SimpleNamespace(remote_enabled=True,hostname='phone.example')
            (root/'service-runtime.json').write_text(json.dumps({'children':{'tunnel':1234}}))
            good={'phase':'ready','connections':4,'controller_pid':1234,'checked_at':1000}
            for change,enabled,alive,expected in [({},True,True,True),({'checked_at':900},True,True,False),({'controller_pid':4321},True,True,False),({'connections':0},True,True,False),({},False,True,False),({},True,False,False)]:
                with self.subTest(change=change,enabled=enabled,alive=alive):
                    settings.set_origin('https://phone.example');config.remote_enabled=enabled;(root/'tunnel-status.json').write_text(json.dumps({**good,**change}))
                    with patch('companion.os.kill',side_effect=None if alive else ProcessLookupError):
                        self.assertEqual(initialize_remote_origin(settings,root,config,now=1010),expected)
                    self.assertEqual(settings.origin(),'https://phone.example' if expected else None)
            settings.set_origin('https://old.example');config.remote_enabled=True
            with patch('companion.os.kill') as probe:self.assertFalse(initialize_remote_origin(settings,root,config,now=1010));probe.assert_not_called()


class JournalTests(unittest.TestCase):
    def test_a_slow_chat_does_not_block_another_chat_or_its_receipt(self):
        with tempfile.TemporaryDirectory() as temp, ThreadPoolExecutor(3) as workers:
            journal = CommandJournal(Path(temp) / 'journal.sqlite')
            started, release = threading.Event(), threading.Event()
            def slow():
                started.set()
                release.wait(5)
                return {'state': 'sent'}
            first = workers.submit(journal.execute, 'first', {'thread_id': 'A'}, slow)
            try:
                self.assertTrue(started.wait(2))
                other = workers.submit(journal.execute, 'other', {'thread_id': 'B'}, lambda: {'state': 'sent'})
                self.assertEqual(other.result(timeout=1), {'state': 'sent'})
                self.assertEqual(journal.lookup('other'), {'state': 'sent'})
            finally:
                release.set()
            self.assertEqual(first.result(timeout=1), {'state': 'sent'})

    def test_replay_does_not_send_again_and_conflicts_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            journal=CommandJournal(Path(temp)/"journal.sqlite");calls=[]
            def send():calls.append(1);return {"state":"accepted"}
            payload={"thread_id":CHAT,"message":"private instruction"}
            self.assertEqual(journal.execute("command-1",payload,send)["state"],"accepted")
            self.assertEqual(journal.execute("command-1",payload,send)["state"],"accepted")
            self.assertEqual(len(calls),1)
            with self.assertRaises(ValueError):journal.execute("command-1",{"message":"different"},send)
            self.assertNotIn(b"private instruction",(Path(temp)/"journal.sqlite").read_bytes())

    def test_unknown_delivery_is_never_automatically_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            journal=CommandJournal(Path(temp)/"journal.sqlite");calls=[]
            def send():calls.append(1);raise ControlError("No acknowledgement",uncertain=True)
            self.assertEqual(journal.execute("command-2",{},send)["state"],"unknown")
            self.assertEqual(journal.execute("command-2",{},send)["state"],"unknown")
            self.assertEqual(len(calls),1)

    def test_only_known_pre_submission_rejection_can_be_retried_explicitly(self):
        with tempfile.TemporaryDirectory() as temp:
            journal=CommandJournal(Path(temp)/'journal.sqlite');calls=[]
            def not_claimed():calls.append(1);raise ControlError('Original is still queued',retryable=True)
            self.assertTrue(journal.execute('safe-retry',{},not_claimed)['retryable'])
            self.assertEqual(len(calls),1)
            def accepted():calls.append(1);return {'state':'steered'}
            self.assertEqual(journal.execute('safe-retry',{},accepted)['state'],'steered')
            journal.execute('safe-retry',{},accepted);self.assertEqual(len(calls),2)


class BridgeTests(unittest.TestCase):
    def bridge(self,mode="ok"):
        calls=[]
        def run(args,**kwargs):
            calls.append((args,kwargs))
            if args[-1]=="--help":return SimpleNamespace(returncode=0,stdout="--thread --message")
            if mode=="timeout":raise subprocess.TimeoutExpired(args,10)
            if mode=="mismatch":return SimpleNamespace(returncode=0,stdout="Queued message queue-123 for thread wrong-thread.")
            return SimpleNamespace(returncode=0,stdout=f"Queued message queue-123 for thread {CHAT}.\n")
        with patch("companion.shutil.which",return_value="/fake/codex"):
            bridge=Bridge(Path(os.environ.get("CODEX_HOME",Path.home()/".codex")),runner=run)
        return bridge,calls

    def prepare(self,bridge,client):
        client.process.poll.return_value=None
        with patch('companion.photo_queue_supported',return_value=True),patch('companion.RpcClient',return_value=client) as start:
            self.assertTrue(bridge.prepare_queue())
            self.assertFalse(bridge.prepare_queue())
            start.assert_called_once_with(['/fake/codex','app-server','--stdio'],timeout=5)
        client.call.assert_not_called()

    def test_prepared_queue_is_empty_single_use_and_checks_content_and_identity(self):
        bridge,calls=self.bridge()
        client=Mock()
        self.prepare(bridge,client)
        client.call.side_effect=lambda method,p:{'queuedSubmission':{'id':'warm-item','input':p['input'],'clientUserMessageId':p['clientUserMessageId']}}
        result=bridge.send(CHAT,'Follow up')
        self.assertEqual((result['state'],result['queue_item_id']),('queued','warm-item'))
        method,p=client.call.call_args.args
        self.assertEqual((method,p['threadId'],p['input'][0]['text']),('thread/queue/add',CHAT,'Follow up'))
        self.assertNotIn('photos',result['message'])
        client.close.assert_called_once()
        self.assertEqual(len(calls),1)
        self.assertEqual(bridge.send(CHAT,'Next')['queue_item_id'],'queue-123')
        client.call.assert_called_once()

    def test_photo_send_uses_one_prepared_client_without_another_start(self):
        bridge,calls=self.bridge()
        client=Mock()
        self.prepare(bridge,client)
        client.call.side_effect=lambda method,p:{'queuedSubmission':{'id':'warm-item','input':p['input'],'clientUserMessageId':p['clientUserMessageId']}}
        with patch('companion.queue_photo_message',side_effect=AssertionError('extra client')):
            result=bridge.send(CHAT,'Caption',photos=['/fixture/image.jpg'])
        self.assertEqual(result['queue_item_id'],'warm-item')
        self.assertEqual(client.call.call_args.args[1]['input'][-1],{'type':'localImage','path':'/fixture/image.jpg'})
        client.close.assert_called_once()
        self.assertEqual(len(calls),1)

    def test_concurrent_sends_claim_each_prepared_client_only_once(self):
        bridge,calls=self.bridge()
        bridge.photos_supported=True
        client=Mock()
        client.call.side_effect=lambda method,p:{'queuedSubmission':{'id':'warm-item','input':p['input'],'clientUserMessageId':p['clientUserMessageId']}}
        self.prepare(bridge,client)
        start=threading.Barrier(2)
        def send(text):
            start.wait(timeout=2)
            return bridge.send(CHAT,text)['queue_item_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(send,['first','second']),['queue-123','warm-item'])
        self.assertEqual(len(calls),2)
        self.assertNotEqual(calls[-1][0][-1],client.call.call_args.args[1]['input'][0]['text'])
        client.call.assert_called_once()
        client.close.assert_called_once()

    def test_uncertain_prepared_queue_never_retries_via_cli(self):
        for result in [RuntimeUnavailable('lost response'),{}, {'queuedSubmission':{'id':'one','clientUserMessageId':'wrong'}}]:
            bridge,calls=self.bridge()
            client=Mock()
            client.call.side_effect=[result]
            self.prepare(bridge,client)
            with self.assertRaises(ControlError) as error:bridge.send(CHAT,'Only once')
            self.assertTrue(error.exception.uncertain)
            self.assertEqual(len(calls),1)
            client.close.assert_called_once()

    def test_expired_or_dead_preparation_does_not_delay_or_lose_a_send(self):
        bridge,calls=self.bridge()
        client=Mock()
        with patch('companion.threading.Timer') as timer:
            self.prepare(bridge,client)
            seconds,expire=timer.call_args.args
            self.assertLessEqual(seconds,60)
            expire()
            expire()  # A racing timeout must never close a claimed client twice.
            client.close.assert_called_once()
            self.assertEqual(bridge.send(CHAT,'Cold')['queue_item_id'],'queue-123')
        bridge,calls=self.bridge()
        client=Mock()
        self.prepare(bridge,client)
        client.process.poll.return_value=1
        self.assertEqual(bridge.send(CHAT,'Stopped')['queue_item_id'],'queue-123')
        client.call.assert_not_called()
        client.close.assert_called_once()

    def test_preparation_is_optional_bounded_and_never_blocks_a_command(self):
        for supported,enabled in [(False,True),(True,False),(True,True)]:
            bridge,calls=self.bridge()
            bridge.enabled=enabled
            def startup(*args,**kwargs):
                self.assertFalse(bridge.prepare_queue())
                self.assertEqual(bridge.send(CHAT,'While starting')['queue_item_id'],'queue-123')
                raise OSError('startup failed')
            with patch('companion.photo_queue_supported',return_value=supported),patch('companion.RpcClient',side_effect=startup) as start:
                self.assertFalse(bridge.prepare_queue())
                self.assertFalse(bridge.prepare_queue())
                self.assertEqual(start.call_count,int(supported and enabled))
                self.assertEqual(len(calls),1+int(supported and enabled))

    def test_queue_targets_existing_id_without_resuming_or_overrides(self):
        bridge,calls=self.bridge();result=bridge.send(CHAT,"hello; $(do-not-execute)")
        self.assertEqual(result["state"],"queued")
        self.assertEqual(calls[-1][0],["/fake/codex","queue","--thread",CHAT,"--message","hello; $(do-not-execute)"])
        self.assertNotIn("shell",calls[-1][1])

    def test_timeout_is_unknown_instead_of_reported_as_queued(self):
        bridge,_=self.bridge("timeout")
        with self.assertRaises(ControlError) as raised:bridge.send(CHAT,"hello")
        self.assertTrue(raised.exception.uncertain)

    def test_acknowledgement_must_match_target_chat(self):
        bridge,_=self.bridge("mismatch")
        with self.assertRaises(ControlError) as raised:bridge.send(CHAT,"hello")
        self.assertTrue(raised.exception.uncertain)

    def test_alternate_history_cannot_queue_into_real_user_home(self):
        bridge,_=self.bridge();bridge.home=Path("/different/history")
        self.assertFalse(bridge.availability()["available"])

    def test_read_only_mode_blocks_commands(self):
        bridge,calls=self.bridge();bridge.enabled=False
        with self.assertRaises(ControlError):bridge.send(CHAT,"hello")
        self.assertEqual(len(calls),1)  # Only the read-only help probe ran.


class ServiceWiringTests(unittest.TestCase):
    def test_both_listeners_share_the_same_queue_and_lightweight_control_reader(self):
        import companion
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            make_history(root)
            with (patch.object(companion,'ROOT',root),patch('sys.argv',['companion','--codex-home',temp]),
                  patch('companion.load_configuration'),patch('companion.initialize_remote_origin'),
                  patch('companion.AccountMonitor'),patch('companion.shutil.which',return_value=None),
                  patch('companion.CompanionServer',side_effect=[Mock(),Mock()]) as listeners,
                  patch('companion.History.read_thread',side_effect=AssertionError('unexpected transcript read')),
                  patch('builtins.print')):
                companion.main()
                gateway,local=listeners.call_args_list
                self.assertIs(gateway.args[2],local.args[2])
                self.assertIs(gateway.kwargs['runtime'],local.kwargs['runtime'])
                self.assertEqual(local.kwargs['runtime'].thread_reader(CHAT)['details']['folder'],'/repo/project')


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();root=Path(cls.temp.name)
        cls.server=CompanionServer(("127.0.0.1",0),make_history(root),Bridge(root,enabled=False),CommandJournal(root/"journal.sqlite"))
        cls.worker=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.worker.join();cls.temp.cleanup()

    def request(self,path="/api/chats",method="GET",headers=None,body=None):
        connection=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=3)
        connection.request(method,path,body=body,headers=headers or {})
        response=connection.getresponse();result=(response.status,dict(response.getheaders()),response.read())
        connection.close();return result

    def test_compressed_chat_reads_keep_validators_and_respect_opt_out(self):
        import gzip
        path='/api/chat?id='+CHAT
        code,headers,body=self.request(path,headers={'Accept-Encoding':'br, gzip'})
        self.assertEqual(code,200)
        self.assertEqual(headers['Content-Encoding'],'gzip')
        self.assertEqual(headers['Vary'],'Accept-Encoding')
        self.assertEqual(json.loads(gzip.decompress(body))['id'],CHAT)
        code,_,body=self.request(path,headers={'If-None-Match':headers['ETag']})
        self.assertEqual((code,body),(304,b''))
        for path in (path,'/api/chats','/api/status'):
            code,headers,body=self.request(path,headers={'Accept-Encoding':'gzip;q=0, br'})
            self.assertEqual(code,200)
            self.assertNotIn('Content-Encoding',headers)
            self.assertIsInstance(json.loads(body),dict)

    def test_local_api_and_content_security_headers(self):
        code,headers,body=self.request()
        self.assertEqual(code,200);self.assertEqual(json.loads(body)["chats"][0]["id"],CHAT)
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin",headers)

    def test_dns_rebinding_and_cross_origin_are_rejected(self):
        for headers in [{"Host":"attacker.example"},{"Origin":"https://attacker.example"},{"Sec-Fetch-Site":"cross-site"}]:
            self.assertEqual(self.request(headers=headers)[0],403)

    def test_command_requires_csrf_and_cannot_fake_delivery(self):
        payload=json.dumps({"thread_id":CHAT,"message":"hello","command_id":"1234567890123456"})
        self.assertEqual(self.request("/api/command","POST",body=payload)[0],403)
        code,_,body=self.request("/api/command","POST",headers={"X-Companion-CSRF":self.server.csrf},body=payload)
        self.assertEqual(code,409);self.assertEqual(json.loads(body)["state"],"rejected")

    def test_receipt_read_is_scoped_to_exact_payload_and_does_not_send(self):
        payload={'command_id':'fixture-receipt-12345','thread_id':CHAT,'message':'hello'}
        def check(value):
            status,_,body=self.request('/api/command/receipt','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps(value))
            return status,json.loads(body)
        self.assertEqual(check(payload)[1]['state'],'missing')
        self.assertIsNone(self.server.journal.lookup(payload['command_id']))
        self.server.journal.execute(payload['command_id'],payload,lambda:{'state':'sent','client_id':'fixture'})
        self.assertEqual(check(payload),(200,{'state':'sent','client_id':'fixture'}))
        self.assertEqual(check({**payload,'thread_id':'different'})[0],400)

    def test_legacy_stop_request_cannot_interrupt_a_chat(self):
        payload = json.dumps({'thread_id': CHAT, 'turn_id': 'original'})
        headers = {'X-Companion-CSRF': self.server.csrf}
        with patch.object(self.server, 'runtime') as runtime:
            status, _, body = self.request('/api/chat/stop', 'POST', headers, payload)
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(body), {'error': 'Not found.'})
            runtime.stop_turn.assert_not_called()
        self.assertNotIn(b'id="stop-reply"', self.request('/')[2])

    def test_private_files_and_path_traversal_not_served(self):
        for path in ["/slack-app.json","/../companion.py","/.state/commands.sqlite"]:
            self.assertEqual(self.request(path)[0],404)

    def test_http_command_replay_only_invokes_cli_once(self):
        payload=json.dumps({"thread_id":CHAT,"message":"hello","command_id":"http-command-1234567890"})
        headers={"X-Companion-CSRF":self.server.csrf}
        with patch.object(self.server.bridge,"send",return_value={"state":"queued","queue_item_id":"queued-1"}) as send:
            first=self.request("/api/command","POST",headers=headers,body=payload)
            second=self.request("/api/command","POST",headers=headers,body=payload)
        self.assertEqual(first[0],200);self.assertEqual(second[0],200)
        self.assertEqual(json.loads(first[2])["state"],"queued")
        self.assertEqual(send.call_count,1)

    def test_approval_response_requires_csrf_and_enabled_controls_and_never_falls_back_to_queue(self):
        runtime=SimpleNamespace(respond_approval=lambda *_:{'state':'answered','message':'Accepted'})
        payload={'thread_id':CHAT,'approval_id':'a'*64,'revision':'b'*64,'choice':'allow','answers':{}}
        headers={'X-Companion-CSRF':self.server.csrf}
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'send') as queue:
            self.assertEqual(self.request('/api/approvals/respond','POST',body=json.dumps(payload))[0],403)
            self.assertEqual(self.request('/api/approvals/respond','POST',headers,body=json.dumps(payload))[0],409)
            queue.assert_not_called()

    def test_approval_journal_deduplicates_devices_and_conflicting_choices(self):
        from unittest.mock import Mock
        response=Mock(return_value={'state':'answered','message':'Accepted'})
        runtime=SimpleNamespace(respond_approval=response)
        payload={'thread_id':CHAT,'approval_id':'c'*64,'revision':'d'*64,'choice':'allow','answers':{}}
        headers={'X-Companion-CSRF':self.server.csrf}
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(self.server.bridge,'send') as queue:
            for _ in range(2):self.assertEqual(self.request('/api/approvals/respond','POST',headers,json.dumps(payload))[0],200)
            self.assertEqual(self.request('/api/approvals/respond','POST',headers,json.dumps({**payload,'choice':'decline'}))[0],409)
            response.assert_called_once_with(CHAT,'c'*64,'d'*64,'allow',{});queue.assert_not_called()

    def test_uncertain_approval_is_not_replayed_and_get_exposes_locked_response_status(self):
        from unittest.mock import Mock
        response=Mock(side_effect=RuntimeUnavailable('Synthetic lost acknowledgement'))
        approval={'id':'e'*64,'revision':'f'*64,'choices':[]}
        runtime=SimpleNamespace(respond_approval=response,capabilities=lambda _:{'connected':True,'execution':{'approvals':[dict(approval)],'approval_count':1}})
        payload={'thread_id':CHAT,'approval_id':approval['id'],'revision':approval['revision'],'choice':'decline','answers':{}}
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(self.server.bridge,'describe',return_value={'available':True}):
            for _ in range(2):
                code,_,body=self.request('/api/approvals/respond','POST',{'X-Companion-CSRF':self.server.csrf},json.dumps(payload))
                self.assertEqual(code,409);self.assertEqual(json.loads(body)['state'],'unknown')
            response.assert_called_once()
            code,_,body=self.request('/api/chat?id='+CHAT);self.assertEqual(code,200)
            self.assertEqual(json.loads(body)['control']['live']['execution']['approvals'][0]['response_state'],'unknown')

    def test_send_order_survives_slow_preflight_and_a_repeated_request(self):
        entered, release = threading.Event(), threading.Event()
        received = []
        def archived(thread):
            if thread == CHAT and not entered.is_set():
                entered.set()
                release.wait(4)
            return False
        def send(thread, message):
            received.append((thread, message))
            return {'state': 'queued', 'queue_item_id': message}
        def post(thread, message):
            payload = {'command_id': 'ordering-command-' + message, 'thread_id': thread, 'message': message}
            status, _, body = self.request('/api/command', 'POST', {'X-Companion-CSRF': self.server.csrf}, json.dumps(payload))
            self.assertEqual(status, 200)
            return json.loads(body)
        with patch.object(self.server.history, 'is_archived', side_effect=archived), patch.object(self.server.bridge, 'send', side_effect=send), ThreadPoolExecutor(4) as workers:
            first = workers.submit(post, CHAT, 'first')
            try:
                self.assertTrue(entered.wait(1))
                second = workers.submit(post, CHAT, 'second')
                retry = workers.submit(post, CHAT, 'first')
                self.assertEqual(workers.submit(post, 'other-chat', 'independent').result(timeout=1)['state'], 'queued')
                self.assertEqual(received, [('other-chat', 'independent')])
            finally:
                release.set()
            self.assertEqual(first.result(), retry.result())
            self.assertEqual(second.result()['queue_item_id'], 'second')
            self.assertEqual(received, [('other-chat', 'independent'), (CHAT, 'first'), (CHAT, 'second')])

    def test_confirmed_retry_recovers_receipt_even_after_turn_or_archive_state_changes(self):
        payload={'thread_id':CHAT,'message':'Accepted earlier','mode':'send','command_id':'recover-confirmed-12345'}
        receipt={'state':'sent','client_id':'original-client','turn_id':'original-turn'}
        self.server.journal.execute(payload['command_id'],payload,lambda:receipt)
        with patch.object(self.server.history,'read_thread',side_effect=AssertionError('Do not recheck mutable history')),patch.object(self.server.bridge,'send') as send:
            code,_,body=self.request('/api/command','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps(payload))
            self.assertEqual(code,200);self.assertEqual(json.loads(body),receipt);send.assert_not_called()
            changed={**payload,'message':'Different request'}
            self.assertEqual(self.request('/api/command','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps(changed))[0],400)

    def test_malformed_command_is_rejected_without_process_call(self):
        with patch.object(self.server.bridge,"send") as send:
            result=self.request("/api/command","POST",headers={"X-Companion-CSRF":self.server.csrf},body='["invalid"]')
        self.assertEqual(result[0],400);send.assert_not_called()

    def test_page_and_scripts_are_served_without_inline_execution(self):
        self.assertEqual(self.request("/")[0],200)
        self.assertEqual(self.request("/app.js")[0],200)
        self.assertEqual(self.request("/markdown.js")[0],200)
        self.assertEqual(self.request("/refresh.js")[0],200)
        self.assertNotIn("innerHTML",(Path(__file__).resolve().parents[1]/"web/app.js").read_text())

    def test_history_cursor_is_validated_at_http_boundary(self):
        for cursor in ["-1","0","nope","9223372036854775808","1%20OR%201=1"]:
            self.assertEqual(self.request(f"/api/chat?id={CHAT}&before={cursor}")[0],400)
        self.assertEqual(self.request(f"/api/chat?id={CHAT}&before=4")[0],200)

    def test_chat_conditional_reads_skip_body_but_revalidate_changed_controls(self):
        path='/api/chat?id='+CHAT
        code,headers,body=self.request(path);self.assertEqual(code,200);self.assertIn('messages',json.loads(body))
        code,_,body=self.request(path,headers={'If-None-Match':headers['ETag']})
        self.assertEqual(code,304);self.assertEqual(body,b'')
        with patch.object(self.server.bridge,'describe',return_value={'available':False,'reason':'Changed desktop connection'}):
            self.assertEqual(self.request(path,headers={'If-None-Match':headers['ETag']})[0],200)

    def test_conditional_chat_read_returns_fresh_execution_witness_without_retransmitting_history(self):
        execution={'status':'working','turn_id':'active-turn','checked_at':1000}
        runtime=SimpleNamespace(capabilities=lambda _:{'connected':True,'execution':dict(execution)})
        path='/api/chat?id='+CHAT
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'describe',return_value={'available':True}):
            code,headers,_=self.request(path);self.assertEqual(code,200)
            execution['checked_at']=2000
            code,fresh,body=self.request(path,headers={'If-None-Match':headers['ETag']})
            self.assertEqual(code,304);self.assertEqual(body,b'');self.assertEqual(fresh['X-Companion-Execution-Checked-At'],'2000')
            execution['status']='idle';execution['turn_id']=None
            self.assertEqual(self.request(path,headers={'If-None-Match':headers['ETag']})[0],200)

    def test_selected_owner_updates_latest_page_and_etag_without_persisting_the_turn(self):
        from contextlib import nullcontext
        from desktop_runtime import DesktopClient, DesktopRuntime
        from unittest.mock import Mock
        runtime=DesktopRuntime(self.server.history.home,self.server.history.read_thread)
        client=Mock(spec=DesktopClient)
        client.execution_state=lambda *args,**kwargs: DesktopClient.execution_state(client,*args,**kwargs)
        client.call.side_effect=lambda method,*a,**kw: (
            {'handledByClientId':'fixture-owner'} if method=='thread-owner-discovery'
            else {'result':{'settings':{'resumeState':'resumed'}}})
        items=[]
        client.conversation_state.return_value={'id':CHAT,'threadRuntimeStatus':{'type':'active'},
            'turnHistory':{'kind':'canonical','history':{'entitiesByKey':{'new':{
                'turnId':'new','turnStartedAtMs':5000,'status':'inProgress','items':items}}}}}
        url='/api/chat?id='+CHAT
        with patch.object(self.server,'runtime',runtime),patch.object(runtime,'client',return_value=nullcontext(client)),patch.object(self.server.bridge,'describe',side_effect=lambda _: {'available':True}):
            _,headers,_=self.request(url)
            items.extend([{'id':'secret','type':'reasoning','text':'PRIVATE-TRACE'},
                          {'id':'newest','type':'agentMessage','text':'New live reply'}])
            status,updated,body=self.request(url,headers={'If-None-Match':headers['ETag']})
            self.assertEqual(status,200)
            self.assertNotIn(b'PRIVATE-TRACE',body)
            msg=json.loads(body)['messages'][-1]
            self.assertEqual((msg['id'],msg['text'],msg['unindexed']),('newest','New live reply',True))
            self.assertEqual(self.request(url,headers={'If-None-Match':updated['ETag']})[0],304)
            self.assertNotIn(b'New live reply',self.request(url+'&before=4')[2])
            self.assertNotIn('newest',[m['id'] for m in self.server.history.read_thread(CHAT)['messages']])

    def test_loaded_owner_replaces_disconnected_etag_even_when_activity_is_unavailable(self):
        live={'connected':False,'model_selection':False}
        runtime=SimpleNamespace(capabilities=lambda _:dict(live))
        path='/api/chat?id='+CHAT
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'describe',return_value={'available':True}):
            code,headers,_=self.request(path);self.assertEqual(code,200)
            live.update(connected=True,model_selection=True,execution={'status':'unknown','turn_id':None,'checked_at':1000})
            code,fresh,body=self.request(path,headers={'If-None-Match':headers['ETag']})
            self.assertEqual(code,200);self.assertNotEqual(fresh['ETag'],headers['ETag'])
            self.assertTrue(json.loads(body)['control']['live']['connected'])

    def test_catalog_contains_empty_saved_projects(self):
        code,_,body=self.request()
        self.assertEqual(code,200)
        self.assertIn("Empty project",[p["name"] for p in json.loads(body)["projects"]])

    def test_archived_history_is_readable_but_cannot_queue_input(self):
        payload=json.dumps({"thread_id":CHAT,"message":"hello","command_id":"archived-command-1234"})
        def set_archived(value):
            with closing(sqlite3.connect(self.server.history.state)) as db, db:
                db.execute("UPDATE threads SET archived=? WHERE id=?", (value, CHAT))
        set_archived(1)
        self.addCleanup(set_archived, 0)
        with patch.object(self.server.bridge,"send") as send:
            self.assertEqual(self.request(f"/api/chat?id={CHAT}")[0],200)
            self.assertEqual(self.request("/api/command","POST",headers={"X-Companion-CSRF":self.server.csrf},body=payload)[0],409)
        send.assert_not_called()

    def test_read_receipt_requires_csrf_and_exact_displayed_revision(self):
        thread=self.server.history.read_thread(CHAT)
        payload={'thread_id':CHAT,'revision':thread['message_revision'],'operation':'read'}
        self.assertEqual(self.request('/api/read-state','POST',body=json.dumps(payload))[0],403)
        headers={'X-Companion-CSRF':self.server.csrf}
        with patch.object(self.server.inbox,'mark') as mark,patch.object(self.server.history,'read_thread',side_effect=AssertionError('read receipt must not load transcripts')):
            stale={**payload,'revision':'older-revision'}
            self.assertEqual(self.request('/api/read-state','POST',headers=headers,body=json.dumps(stale))[0],409)
            mark.assert_not_called()
            self.assertEqual(self.request('/api/read-state','POST',headers=headers,body=json.dumps(payload))[0],200)
            mark.assert_called_once_with(CHAT,thread['message_revision'],False)

    def test_conditional_catalog_skips_history_and_read_changes_invalidate(self):
        status,_,body=self.request('/api/chats');revision=json.loads(body)['revision']
        if not revision:revision=json.loads(self.request('/api/chats')[2])['revision']
        self.assertTrue(revision)
        with patch.object(self.server.history,'list_threads') as scan:
            status,headers,body=self.request('/api/chats',headers={'If-None-Match':'"'+revision+'"'})
            self.assertEqual(status,304);self.assertEqual(body,b'');scan.assert_not_called()
        self.server.inbox.mark(CHAT,'new-revision')
        self.assertEqual(self.request('/api/chats',headers={'If-None-Match':'"'+revision+'"'})[0],200)

    def test_phone_page_revalidates_receipts_and_all_sources_without_reloading_history(self):
        path='/api/chats?limit=40'
        self.server.inbox.mark(CHAT,self.server.history.current_message_revision(CHAT))
        self.request(path)
        _,headers,_=self.request(path)
        validator={'If-None-Match':headers['ETag']}
        with patch.object(self.server.history,'list_threads',side_effect=AssertionError('repeated scan')):
            status,_,body=self.request(path,headers=validator)
            self.assertEqual((status,body),(304,b''))
        self.server.inbox.mark(CHAT,'different',True)
        try:
            status,_,body=self.request(path,headers=validator)
            self.assertEqual(status,200)
            self.assertTrue(json.loads(body)['chats'][0]['unread'])
            with closing(sqlite3.connect(self.server.history.state)) as db,db:
                db.execute("UPDATE threads SET name='Renamed' WHERE id=?",(CHAT,))
            self.assertEqual(json.loads(self.request(path)[2])['chats'][0]['title'],'Renamed')
        finally:
            self.server.inbox.mark(CHAT,self.server.history.current_message_revision(CHAT))
            with closing(sqlite3.connect(self.server.history.state)) as db,db:
                db.execute("UPDATE threads SET name='My existing chat' WHERE id=?",(CHAT,))

    def test_slow_status_observations_are_shared_and_do_not_block_other_chats(self):
        release=threading.Event()
        def observe(ident):
            if ident=='slow':
                release.wait(4)
            if ident=='missing':
                raise OSError('owner gone')
            return {'status':'working','checked_at':42}
        runtime=SimpleNamespace(execution_state=Mock(side_effect=observe))
        self.server.reads.clear()
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.history,'active_candidates',return_value=['slow','fast','missing']):
            try:
                snapshot=self.server.execution_snapshot(timeout=.25)
                self.assertEqual(snapshot,{'fast':{'status':'working','checked_at':42}})
                self.assertEqual(self.server.execution_snapshot(timeout=.03),snapshot)
                self.assertEqual([call.args for call in runtime.execution_state.call_args_list].count(('slow',)),1)
                self.assertEqual(self.request('/api/chats?limit=40')[0],200)
                release.set()
                self.assertIn('slow',self.server.execution_snapshot())
            finally:
                release.set()
                self.server.reads.clear()

    def test_late_owner_can_report_attention_without_authorizing_stale_actions(self):
        now=[0]
        from read_cache import ReadCache
        cache=ReadCache(clock=lambda:now[0])
        release=threading.Event()
        previous={'status':'working','turn_id':'old','checked_at':42,'approval_count':1,
                  'approvals':[{'id':'expired'}],'async_question_ids':[]}
        def observe(_):
            release.wait(3)
            return {'status':'idle','checked_at':50}
        with patch.object(self.server,'runtime',SimpleNamespace(execution_state=observe)), \
             patch.object(self.server,'reads',cache), \
             patch.object(self.server.history,'active_candidates',return_value=['slow']):
            try:
                cache.get(('execution','slow'),lambda:previous,.75)
                now[0]=5
                self.assertEqual(self.server.execution_snapshot(timeout=.01),
                    {'slow':{'status':'unknown','turn_id':None,'checked_at':42,'approval_count':1}})
                now[0]=21
                self.assertEqual(self.server.execution_snapshot(timeout=.01),{})
                cache.clear()
                self.assertIsNone(cache.last_completed(('execution','slow'),max_age=60))
                release.set()
                self.assertEqual(self.server.execution_snapshot(),{'slow':{'status':'idle','checked_at':50}})
            finally:
                release.set()

    def test_html_and_status_have_consistent_build_and_versioned_assets(self):
        from companion import web_build
        build=web_build();html=self.request('/')[2].decode()
        self.assertNotIn('__BUILD__',html);self.assertIn('/app.js?v='+build,html)
        self.assertLess(html.index('/startup.js?v='+build),html.index('/appearance.js'))
        self.assertEqual(json.loads(self.request('/api/auth/status')[2])['build'],build)
        for path in re.findall(r'(?:src|href)="(/[^"?]+)\?v='+build+'"',html):
            status,headers,body=self.request(path+'?v='+build)
            self.assertEqual(status,200,path);self.assertTrue(body,path);self.assertEqual(headers['Cache-Control'],'private, max-age=86400, immutable')
            self.assertIn('text/css' if path.endswith('.css') else 'text/javascript',headers['Content-Type'])
        self.assertEqual(json.loads(self.request('/api/status')[2])['build'],build)
        for path in ['/','/media','/app.js','/app.js?v=old','/style.css?v='+build+'&probe=1','/api/chats?v='+build,'/api/status','/api/auth/status']:
            self.assertEqual(self.request(path)[1]['Cache-Control'],'no-store',path)

    def test_old_html_cannot_receive_new_dependencies_under_its_old_build(self):
        from companion import web_build
        build=web_build()
        recovery=self.request('/startup.js?v='+build)[2]
        self.assertIn(build.encode(),recovery)
        self.assertNotIn(b'__BUILD__',recovery)
        for name in ('appearance','startup','conversation','app'):
            code,headers,script=self.request('/'+name+'.js?v=ef84cfa3beea98f5')
            self.assertEqual(code,200)
            self.assertEqual(headers['Cache-Control'],'no-store')
            self.assertEqual(script,recovery)
        code,headers,css=self.request('/theme.css?v=ef84cfa3beea98f5')
        self.assertEqual(headers['Cache-Control'],'no-store')
        self.assertEqual(css,b'')

    def test_connect_chat_opens_only_an_existing_chat_with_csrf_and_no_inference(self):
        opener=SimpleNamespace(opener=lambda _:None)
        with patch.object(self.server,'new_chat',opener),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(opener,'opener') as open_chat:
            self.assertEqual(self.request('/api/chat/connect','POST',body=json.dumps({'thread_id':CHAT}))[0],403)
            open_chat.assert_not_called()
            self.assertEqual(self.request('/api/chat/connect','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps({'thread_id':'missing-chat'}))[0],400)
            open_chat.assert_not_called()
            self.assertEqual(self.request('/api/chat/connect','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps({'thread_id':CHAT}))[0],200)
            open_chat.assert_called_once_with(CHAT)

    def test_obsolete_ui_cannot_submit_or_fall_back_to_queue(self):
        payload={'thread_id':CHAT,'message':'Not sent','command_id':'obsolete-ui-test-1234','mode':'queue'}
        with patch.object(self.server.bridge,'send') as send:
            status,_,body=self.request('/api/command','POST',headers={'X-Companion-CSRF':self.server.csrf,'X-Companion-UI':'old-version'},body=json.dumps(payload))
            self.assertEqual(status,409);self.assertTrue(json.loads(body)['update_required']);send.assert_not_called()

    def test_prepare_requires_csrf_writable_bridge_and_empty_payload(self):
        path='/api/command/prepare'
        headers={'X-Companion-CSRF':self.server.csrf}
        with patch.object(self.server.bridge,'prepare_queue',return_value=True) as prepare:
            self.assertEqual(self.request(path,'POST',body='{}')[0],403)
            self.assertEqual(self.request(path,'POST',headers=headers,body='{}')[0],409)
            with patch.object(self.server.bridge,'availability',return_value={'available':True}):
                self.assertEqual(self.request(path,'POST',headers=headers,body='{"message":"private"}')[0],400)
                prepare.assert_not_called()
                self.assertEqual(self.request(path,'POST',headers=headers,body='{}')[0],200)
                prepare.assert_called_once_with()

    def test_steer_uses_live_turn_even_when_saved_history_is_completed(self):
        payload={'thread_id':CHAT,'message':'correction','command_id':'live-new-turn-12345678','mode':'steer','expected_turn_id':'live-turn'}
        runtime=SimpleNamespace(execution_state=lambda _: {'status':'working','turn_id':'live-turn'},steer=lambda *_:{'state':'steered'})
        with (patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'availability',return_value={'available':True}),
              patch.object(self.server.history,'read_thread',side_effect=AssertionError('live preflight needs no transcript')),
              patch.object(runtime,'steer',wraps=runtime.steer) as steer):
            self.assertEqual(self.request('/api/command','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps(payload))[0],200)
            steer.assert_called_once_with(CHAT,'correction','live-turn')

    def test_unavailable_steer_never_falls_back_to_queue(self):
        payload={'thread_id':CHAT,'message':'correction','command_id':'no-steer-request-123456','mode':'steer','expected_turn_id':'turn-1'}
        with patch.object(self.server.bridge,'send') as send:
            self.assertEqual(self.request('/api/command','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps(payload))[0],409)
        send.assert_not_called()

    def test_known_steer_preflight_rejection_is_retryable_but_not_an_unknown_delivery(self):
        from desktop_runtime import QueueNotClaimed
        payload={'thread_id':CHAT,'message':'correction','command_id':'preflight-retry-123456','mode':'steer','expected_turn_id':'live-turn'}
        runtime=SimpleNamespace(execution_state=lambda _: {'status':'working','turn_id':'live-turn'},steer=lambda *_:None)
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(runtime,'steer',side_effect=[QueueNotClaimed('No message submitted'),{'state':'steered'}]) as steer:
            headers={'X-Companion-CSRF':self.server.csrf}
            status,_,body=self.request('/api/command','POST',headers=headers,body=json.dumps(payload))
            self.assertEqual(status,409);result=json.loads(body)
            self.assertEqual(result['state'],'rejected');self.assertTrue(result['retryable'])
            self.assertEqual(self.request('/api/command','POST',headers=headers,body=json.dumps(payload))[0],200)
            self.assertEqual(steer.call_count,2)

    def test_queue_send_checks_exact_target_without_loading_chat_contents(self):
        headers = {'X-Companion-CSRF': self.server.csrf}
        opener = Mock()
        receipt = {'state': 'queued', 'queue_item_id': 'one'}
        with (patch.object(self.server.history, 'read_thread', side_effect=AssertionError('loaded transcript')),
              patch.object(self.server, 'new_chat', SimpleNamespace(opener=opener)),
              patch.object(self.server.bridge, 'send', return_value=receipt) as queue):
            for mode in ('queue', 'queue_and_open'):
                for thread_id, expected in ((CHAT, 200), ('missing-chat-12345', 400)):
                    with self.subTest(mode=mode, thread_id=thread_id):
                        payload = {'mode': mode, 'thread_id': thread_id, 'message': 'Hello',
                                   'command_id': f'fast-queue-{mode}-{thread_id}'}
                        code, _, _ = self.request('/api/command', 'POST', headers=headers, body=json.dumps(payload))
                        self.assertEqual(code, expected)
            self.assertEqual(queue.call_count, 2)
            opener.assert_called_once_with(CHAT)

    def test_queue_and_open_replay_never_requeues_even_when_mac_navigation_fails(self):
        payload={'thread_id':CHAT,'message':'Next task','command_id':'queue-open-request-1234','mode':'queue_and_open'}
        with patch.object(self.server,'new_chat',SimpleNamespace(opener=Mock(side_effect=OSError()))),patch.object(self.server.bridge,'send',return_value={'state':'queued','queue_item_id':'one'}) as queue:
            for _ in range(2):
                code,_,body=self.request('/api/command','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps(payload))
                self.assertEqual(code,200);self.assertIn('Open this chat',json.loads(body)['message']);self.assertFalse(json.loads(body)['desktop_opened'])
            queue.assert_called_once_with(CHAT,'Next task');self.server.new_chat.opener.assert_called_once_with(CHAT)

    def test_idle_send_is_direct_deduplicated_and_never_queued(self):
        payload={'thread_id':CHAT,'message':'Next task','command_id':'direct-send-request-1234','mode':'send'}
        runtime=SimpleNamespace(send_now=lambda *_:None)
        headers={'X-Companion-CSRF':self.server.csrf}
        with patch.object(self.server.bridge,'send') as queue:
            self.assertEqual(self.request('/api/command','POST',headers=headers,body=json.dumps(payload))[0],409)
            with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(runtime,'send_now',return_value={'state':'sent','turn_id':'new-turn'}) as send:
                self.assertEqual(self.request('/api/command','POST',headers=headers,body=json.dumps(payload))[0],200)
                self.assertEqual(self.request('/api/command','POST',headers=headers,body=json.dumps(payload))[0],200)
                send.assert_called_once_with(CHAT,'Next task')
            queue.assert_not_called()

    def test_auto_send_routes_by_mac_state_and_reuses_the_receipt(self):
        cases = [
            ('idle',False,None,'sent',False),
            ('recorded-busy',True,None,'queued',False),
            ('live-busy',False,EarlierWorkPending('busy'),'queued',False),
            ('disconnected',False,SendNotDispatched('refused'),'queued',True),
            ('ambiguous',False,RuntimeUnavailable('lost ack'),'unknown',False),
        ]
        for case, recorded, error, state, opens in cases:
            with self.subTest(case=case):
                payload={'thread_id':CHAT,'message':'Delivery check','command_id':'automatic-send-'+case,'mode':'auto'}
                runtime=SimpleNamespace(send_now=Mock(side_effect=error,return_value={'state':'sent','turn_id':'new-turn'}))
                new_chat=SimpleNamespace(opener=Mock())
                headers={'X-Companion-CSRF':self.server.csrf}
                with (patch.object(self.server,'runtime',runtime), patch.object(self.server,'new_chat',new_chat),
                      patch.object(self.server.bridge,'availability',return_value={'available':True}),
                      patch.object(self.server.history,'recorded_work_pending',return_value=recorded),
                      patch.object(self.server.bridge,'send',return_value={'state':'queued','queue_item_id':'one'}) as queue):
                    for path in ('/api/command','/api/command/receipt','/api/command'):
                        _,_,body=self.request(path,'POST',headers=headers,body=json.dumps(payload))
                        self.assertEqual(json.loads(body)['state'],state)
                    self.assertEqual(runtime.send_now.call_count,int(not recorded))
                    self.assertEqual(queue.call_count,int(state=='queued'))
                    self.assertEqual(new_chat.opener.call_count,int(opens))

    def test_archive_checks_locked_chat_state_and_is_idempotent(self):
        headers={'X-Companion-CSRF':self.server.csrf}
        payload={'thread_id':CHAT,'command_id':'archive-http-test-0001'}
        archived=False
        def archive(thread_id):
            nonlocal archived
            self.assertEqual(thread_id,CHAT)
            archived=True
        new_chat=SimpleNamespace(archive=Mock(side_effect=archive))
        runtime=SimpleNamespace(execution_state=Mock(return_value={'status':'working'}))
        with (patch.object(self.server,'runtime',runtime), patch.object(self.server,'new_chat',new_chat),
              patch.object(self.server.bridge,'availability',return_value={'available':True}),
              patch.object(self.server.history,'recorded_work_pending',return_value=False) as pending,
              patch.object(self.server.history,'is_archived',side_effect=lambda _:archived)):
            endpoint='/api/chat/archive'
            self.assertEqual(self.request(endpoint,'POST',body=json.dumps(payload))[0],403)
            self.assertEqual(self.request(endpoint,'POST',headers=headers,body=json.dumps(payload))[0],409)
            runtime.execution_state.return_value={'status':'idle'}
            pending.return_value=True
            payload['command_id']='archive-http-test-0002'
            self.assertEqual(self.request(endpoint,'POST',headers=headers,body=json.dumps(payload))[0],409)
            new_chat.archive.assert_not_called()
            pending.return_value=False
            payload['command_id']='archive-http-test-0003'
            for _ in range(2):
                status,_,body=self.request(endpoint,'POST',headers=headers,body=json.dumps(payload))
                self.assertEqual((status,json.loads(body)['state']),(200,'archived'))
            new_chat.archive.assert_called_once_with(CHAT)

    def test_archive_waits_for_saved_state_before_confirming_success(self):
        headers={'X-Companion-CSRF':self.server.csrf}
        payload={'thread_id':CHAT,'command_id':'archive-delayed-test-0001'}
        new_chat=SimpleNamespace(archive=Mock())
        with (patch.object(self.server,'new_chat',new_chat),
              patch.object(self.server.bridge,'availability',return_value={'available':True}),
              patch.object(self.server.history,'is_archived',side_effect=[False, True]) as archived):
            status,_,body=self.request('/api/chat/archive','POST',headers=headers,body=json.dumps(payload))
            self.assertEqual((status,json.loads(body)['state']),(200,'archived'))
            self.assertEqual(archived.call_count,2)
            new_chat.archive.assert_called_once_with(CHAT)

    def test_archive_reports_active_writer_without_waiting_or_replaying(self):
        headers={'X-Companion-CSRF':self.server.csrf}
        payload={'thread_id':CHAT,'command_id':'archive-writer-test-0001'}
        new_chat=SimpleNamespace(archive=Mock(side_effect=RpcRejected(active_writer=True)))
        with (patch.object(self.server,'new_chat',new_chat),
              patch.object(self.server.bridge,'availability',return_value={'available':True}),
              patch.object(self.server.history,'wait_for_archive') as wait):
            for check_only, status_expected in [(False,409),(True,200)]:
                status,_,body=self.request('/api/chat/archive','POST',headers=headers,body=json.dumps({**payload,'check_only':check_only}))
                self.assertEqual(status,status_expected)
                self.assertEqual(json.loads(body)['state'],'rejected')
                self.assertIn('Codex still has this chat open',json.loads(body)['message'])
            wait.assert_not_called()
            new_chat.archive.assert_called_once_with(CHAT)

    def test_archive_status_recovers_delayed_commit_without_second_mutation(self):
        headers={'X-Companion-CSRF':self.server.csrf}
        payload={'thread_id':CHAT,'command_id':'archive-uncertain-test-1'}
        new_chat=SimpleNamespace(archive=Mock(side_effect=RuntimeUnavailable('Lost acknowledgement')))
        with (patch.object(self.server,'new_chat',new_chat),
              patch.object(self.server.bridge,'availability',return_value={'available':True}),
              patch.object(self.server.history,'wait_for_archive',return_value=False),
              patch.object(self.server.history,'is_archived',return_value=False) as archived):
            for check_only,expected in [(True,'missing'),(False,'unknown'),(True,'unknown')]:
                _,_,body=self.request('/api/chat/archive','POST',headers=headers,body=json.dumps({**payload,'check_only':check_only}))
                self.assertEqual(json.loads(body)['state'],expected)
            archived.return_value=True
            for check_only in (True, False):
                status,_,body=self.request('/api/chat/archive','POST',headers=headers,body=json.dumps({**payload,'check_only':check_only}))
                self.assertEqual((status,json.loads(body)['state']),(200,'archived'))
            new_chat.archive.assert_called_once_with(CHAT)

    def test_send_joins_earlier_work_in_the_same_chat(self):
        runtime = SimpleNamespace(send_now=Mock())
        for status, pending in [('inProgress', []), ('completed', [{'id': 'older'}])]:
            with self.subTest(status=status):
                thread = self.server.history.read_thread(CHAT)
                thread.update(last_recorded_turn={'turn_id': 'turn-1', 'status': status}, pending_instructions=pending)
                payload = {'thread_id': CHAT, 'message': 'Next task', 'command_id': 'racing-send-request-' + status, 'mode': 'send'}
                with patch.object(self.server, 'runtime', runtime), patch.object(self.server.bridge, 'availability', return_value={'available': True}), patch.object(self.server.history, 'read_thread', return_value=thread), patch.object(self.server.bridge, 'send', return_value={'state': 'queued'}) as queue:
                    for _ in range(2):
                        code, _, body = self.request('/api/command', 'POST', {'X-Companion-CSRF': self.server.csrf}, json.dumps(payload))
                        self.assertEqual((code, json.loads(body)['state']), (200, 'queued'))
                    queue.assert_called_once_with(CHAT, 'Next task')
                    runtime.send_now.assert_not_called()

    def test_only_a_confirmed_pre_dispatch_race_can_fall_back_to_queue(self):
        for error, state in [(EarlierWorkPending('working'), 'queued'), (RuntimeUnavailable('lost ack'), 'unknown')]:
            with self.subTest(state=state):
                runtime = SimpleNamespace(send_now=Mock(side_effect=error))
                payload = {'thread_id': CHAT, 'message': 'Next', 'command_id': 'late-start-race-' + state, 'mode': 'send'}
                with patch.object(self.server, 'runtime', runtime), patch.object(self.server.bridge, 'availability', return_value={'available': True}), patch.object(self.server.bridge, 'send', return_value={'state': 'queued'}) as queue:
                    for _ in range(2):
                        code, _, body = self.request('/api/command', 'POST', {'X-Companion-CSRF': self.server.csrf}, json.dumps(payload))
                        self.assertEqual(json.loads(body)['state'], state)
                    runtime.send_now.assert_called_once_with(CHAT, 'Next')
                    self.assertEqual(queue.call_count, int(state == 'queued'))

    def test_queued_steer_requires_csrf_exact_revision_and_deduplicates(self):
        payload={'thread_id':CHAT,'queue_id':'queue-message-1','revision':'a'*64,'expected_turn_id':'turn-1'}
        thread=self.server.history.read_thread(CHAT);thread['last_recorded_turn']={'turn_id':'turn-1','status':'inProgress'}
        item={'id':'queue-message-1','revision':'a'*64,'client_id':'client-1','text':'Original queued instruction'}
        runtime=SimpleNamespace(promote_queued=lambda *_:None)
        headers={'X-Companion-CSRF':self.server.csrf}
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(self.server.history,'read_thread',return_value=thread),patch.object(self.server.history,'queue_item',return_value=item),patch.object(runtime,'promote_queued',return_value={'state':'steered','turn_id':'turn-1'}) as promote:
            self.assertEqual(self.request('/api/queue/steer','POST',body=json.dumps(payload))[0],403)
            self.assertEqual(self.request('/api/queue/steer','POST',headers=headers,body=json.dumps({**payload,'revision':'b'*64}))[0],409)
            promote.assert_not_called()
            self.assertEqual(self.request('/api/queue/steer','POST',headers=headers,body=json.dumps(payload))[0],200)
            self.assertEqual(self.request('/api/queue/steer','POST',headers=headers,body=json.dumps(payload))[0],200)
            promote.assert_called_once_with(CHAT,item,'turn-1')

    def test_steer_checks_active_turn_and_deduplicates(self):
        runtime=SimpleNamespace(steer=lambda *_:None)
        payload={'thread_id':CHAT,'message':'correction','command_id':'steer-request-123456789','mode':'steer','expected_turn_id':'other-turn'}
        thread=self.server.history.read_thread(CHAT);thread['last_recorded_turn']={'turn_id':'turn-1','status':'inProgress'}
        with patch.object(self.server,'runtime',runtime),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(self.server.history,'read_thread',return_value=thread),patch.object(runtime,'steer',return_value={'state':'steered'}) as steer:
            headers={'X-Companion-CSRF':self.server.csrf}
            self.assertEqual(self.request('/api/command','POST',headers=headers,body=json.dumps(payload))[0],409)
            steer.assert_not_called();payload['expected_turn_id']='turn-1'
            self.assertEqual(self.request('/api/command','POST',headers=headers,body=json.dumps(payload))[0],200)
            self.assertEqual(self.request('/api/command','POST',headers=headers,body=json.dumps(payload))[0],200)
            steer.assert_called_once_with(CHAT,'correction','turn-1')

    def test_confirmed_model_copy_is_bound_to_the_completed_turn_and_journaled(self):
        account=SimpleNamespace(snapshot=lambda:{'models':[{'id':'model-a','efforts':['max']}]})
        create=Mock(return_value={'state':'created','thread_id':'new-chat','model':'model-a','effort':'max'})
        service=SimpleNamespace(copy_with_model=create)
        payload={'thread_id':CHAT,'command_id':'copy-model-test-123456','model':'model-a','effort':'max',
                 'confirmed':True,'turn_id':'turn-1'}
        def post(data):
            return self.request('/api/model/copy','POST',headers={'X-Companion-CSRF':self.server.csrf},body=json.dumps(data))[0]
        with patch.object(self.server,'account',account),patch.object(self.server,'new_chat',service):
            self.assertEqual(post(payload),409)
            with patch.object(self.server.bridge,'availability',return_value={'available':True}):
                for change in ({'confirmed':1},{'effort':'invalid'},{'model':'unknown'},{'cwd':'/other'},{'confirmed':False}):
                    self.assertEqual(post({**payload,**change}),400)
                self.assertEqual(post({**payload,'turn_id':'old','command_id':'stale-model-test-1234'}),409)
                with patch.object(self.server.history,'recorded_work_pending',return_value=True):
                    self.assertEqual(post({**payload,'command_id':'busy-model-test-12345'}),409)
                create.assert_not_called()
                self.assertEqual(post(payload),200)
                self.assertEqual(post(payload),200)
                create.assert_called_once_with(CHAT,'turn-1','model-a','max','My existing chat')
                create.side_effect=RuntimeUnavailable('Lost acknowledgement')
                unknown={**payload,'command_id':'unknown-model-test-12345'}
                self.assertEqual(post(unknown),409)
                self.assertEqual(post(unknown),409)
                self.assertEqual(create.call_count,2)

    def test_model_requires_live_connection_catalog_and_supported_effort(self):
        account=SimpleNamespace(snapshot=lambda:{'models':[{'id':'model-a','efforts':['high']}]})
        runtime=SimpleNamespace(set_model=lambda *_:None)
        payload={'thread_id':CHAT,'command_id':'model-request-123456789','model':'model-a','effort':'high'}
        headers={'X-Companion-CSRF':self.server.csrf}
        self.assertEqual(self.request('/api/model','POST',headers=headers,body=json.dumps(payload))[0],409)
        with patch.object(self.server,'runtime',runtime),patch.object(self.server,'account',account),patch.object(self.server.bridge,'availability',return_value={'available':True}),patch.object(runtime,'set_model',return_value={'state':'updated','model':'model-a'}) as update:
            invalid={**payload,'effort':'invented'}
            self.assertEqual(self.request('/api/model','POST',headers=headers,body=json.dumps(invalid))[0],400);update.assert_not_called()
            self.assertEqual(self.request('/api/model','POST',headers=headers,body=json.dumps(payload))[0],200)
            self.assertEqual(self.request('/api/model','POST',headers=headers,body=json.dumps(payload))[0],200)
            update.assert_called_once_with(CHAT,'model-a','high')




class PickupTests(unittest.TestCase):
    def setUp(self):
        import companion
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.history=make_history(self.root)
        self.thread='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        self.queue=self.root/'queue_1.sqlite'
        for path,statement in [(self.history.state,'UPDATE threads SET id=?'),
                               (self.history.history,'UPDATE thread_turns SET thread_id=?')]:
            with closing(sqlite3.connect(path)) as db,db:
                db.execute(statement,(self.thread,))
        with closing(sqlite3.connect(self.queue)) as db,db:
            db.execute('CREATE TABLE queued_items(thread_id TEXT,id TEXT,queue_order INTEGER,created_at_ms INTEGER DEFAULT 1,updated_at_ms INTEGER DEFAULT 1)')
        self.bridge=Mock()
        self.bridge.availability.return_value={'available':True}
        self.shared=Mock()
        self.shared.present.return_value=False
        self.open=Mock()
        def restart():
            self.journal=CommandJournal(self.root/'journal.sqlite')
            self.worker=companion.Pickup(self.journal,self.history,self.bridge,self.shared,self.open,lambda:123)
        self.restart=restart
        restart()

    def add(self,item,command='original',**values):
        payload={'thread_id':self.thread,'message':'unchanged','photos':['test-photo']}
        def action():
            with closing(sqlite3.connect(self.queue)) as db,db:
                db.execute('INSERT INTO queued_items(thread_id,id,queue_order) VALUES (?,?,1)',(self.thread,item))
            return dict(state='queued',queue_item_id=item,_wake_target=self.thread)|values
        return self.journal.execute(command,payload,action)

    def test_repeat_idle_restart_and_lost_http_ack(self):
        result=self.add('one')
        self.assertNotIn('_wake_target',result)
        self.restart()
        self.assertEqual(self.add('duplicate'),result)
        self.worker.check(self.thread)
        self.open.assert_called_once_with(self.thread)
        with closing(sqlite3.connect(self.queue)) as db,db:
            db.execute('DELETE FROM queued_items')
        self.assertIsNone(self.worker.check(self.thread))
        self.add('two','second')
        self.worker.check(self.thread)
        self.assertEqual(self.open.call_count,2)
        self.bridge.send.assert_not_called()

    def test_active_then_idle_and_unrelated_older_item(self):
        self.add('mine')
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute("UPDATE thread_turns SET status='inProgress'")
        self.worker.check(self.thread)
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute("UPDATE thread_turns SET status='completed'")
        with closing(sqlite3.connect(self.queue)) as db,db:
            db.execute("INSERT INTO queued_items(thread_id,id,queue_order) VALUES (?,'older',0)",(self.thread,))
        self.worker.check(self.thread)
        self.open.assert_not_called()
        with closing(sqlite3.connect(self.queue)) as db,db:
            db.execute("DELETE FROM queued_items WHERE id='older'")
        self.worker.check(self.thread)
        self.open.assert_called_once_with(self.thread)

    def test_unknown_and_wrong_target_are_never_woken(self):
        self.add('unknown',state='unknown')
        self.add('other','second',_wake_target='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb')
        self.assertIsNone(self.worker.check(self.thread))
        self.open.assert_not_called()

    def test_resume_is_scoped_to_existing_server_and_never_sends_input(self):
        self.add('mine')
        self.shared.present.return_value=True
        client=Mock()
        from contextlib import nullcontext
        self.shared.client.return_value=nullcontext(client)
        for target,status in [('wrong','idle'),(self.thread,'active'),(self.thread,'notLoaded')]:
            client.call.return_value={'thread':{'id':target,'status':{'type':status}}}
            self.worker.check(self.thread)
        self.assertEqual([call.args[0] for call in client.call.call_args_list],
                         ['thread/read']*3+['thread/resume'])
        client.call.assert_called_with('thread/resume',{'threadId':self.thread,'excludeTurns':True})
        self.open.assert_not_called()

    def test_retry_budget_survives_restart_and_resets_for_new_desktop(self):
        self.add('one')
        self.open.side_effect=subprocess.TimeoutExpired('open',5)
        for _ in range(6):self.worker.check(self.thread)
        self.restart()
        self.worker.check(self.thread)
        self.assertEqual(self.open.call_count,5)
        self.worker.generation=lambda:456
        self.worker.check(self.thread)
        self.assertEqual(self.open.call_count,6)

    def test_http_photo_send_and_restart_only_wakes_original(self):
        from photos import PhotoStore
        from tests.test_photos import photo_data
        store=PhotoStore(self.root/'photos')
        self.bridge.send.return_value={'state':'queued','queue_item_id':'image-id'}
        server=CompanionServer(('127.0.0.1',0),self.history,self.bridge,self.journal,photos=store)
        runner=threading.Thread(target=server.serve_forever,daemon=True)
        runner.start()
        self.addCleanup(runner.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def post(path,payload):
            with closing(http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)) as conn:
                conn.request('POST',path,body=json.dumps(payload),headers={'Content-Type':'application/json','X-Companion-CSRF':server.csrf})
                response=conn.getresponse()
                self.assertEqual(response.status,200)
                return json.loads(response.read())
        photo=store.upload(self.thread,'local',photo_data(),'Test.png')
        payload=dict(command_id='photo-request-123456',thread_id=self.thread,mode='auto',message='Test',photos=[photo['id']])
        first=post('/api/command',payload)
        self.assertEqual(first['state'],'queued')
        self.restart()
        server.journal=self.journal
        self.assertEqual(first,post('/api/command',payload))
        self.bridge.send.assert_called_once_with(self.thread,'Test',photos=store.resolve(payload['photos'],self.thread,'local'))
        with closing(sqlite3.connect(self.queue)) as db,db:
            db.execute("INSERT INTO queued_items(thread_id,id,queue_order) VALUES (?,'image-id',0)",(self.thread,))
        self.worker.check(self.thread)
        self.open.assert_called_once_with(self.thread)


if __name__=="__main__":unittest.main()
