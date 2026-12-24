from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
import subprocess
from urllib.error import URLError
from unittest.mock import patch

from access import AccessStore, COOKIE_NAME, DAY_SECONDS, MAX_SESSION_DAYS, PairingError, RemoteSettings
from companion import Bridge, CommandJournal, CompanionServer, web_build
from read_cache import ReadCache
from remote_access import named_configuration, preflight, public_status
from tests.test_companion import CHAT, make_history


class AccessStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = [1000.0]
        self.store = AccessStore(Path(self.temp.name) / "access.sqlite", clock=lambda:self.now[0])

    def tearDown(self):
        self.temp.cleanup()

    def test_pairing_is_one_use_and_tokens_are_not_stored_in_plaintext(self):
        pairing = self.store.create_pairing()
        token, session = self.store.exchange(pairing["code"], "Test phone")
        self.assertEqual(self.store.authenticate(token)["id"], session["id"])
        with self.assertRaises(PairingError): self.store.exchange(pairing["code"], "Replayed")
        raw = self.store.path.read_bytes()
        self.assertNotIn(token.encode(), raw)
        self.assertNotIn(pairing["code"].replace("-", "").encode(), raw)

    def test_default_duration_persists_and_only_changes_future_pairings(self):
        _, original = self.store.exchange(self.store.create_pairing()['code'], 'Existing')
        self.assertEqual(original['expires'], 1000 + 7 * DAY_SECONDS)
        self.store.set_default_days(30)
        reopened = AccessStore(self.store.path, clock=lambda:self.now[0])
        self.assertEqual(reopened.policy(), {'default_days':30, 'max_days':365})
        _, added = reopened.exchange(reopened.create_pairing()['code'], 'New')
        self.assertEqual(added['expires'], 1000 + 30 * DAY_SECONDS)
        self.assertEqual(next(d for d in reopened.devices() if d['id'] == original['id'])['expires'], original['expires'])

    def test_duration_boundaries_and_invalid_values_leave_policy_unchanged(self):
        token, browser = self.store.exchange(self.store.create_pairing()['code'], 'Phone')
        for value in [1, MAX_SESSION_DAYS, 0]:
            self.store.set_default_days(value)
            self.assertEqual(self.store.policy()['default_days'], value)
            self.assertEqual(self.store.set_device_expiry(browser['id'], value), 1000 + value * DAY_SECONDS if value else 0)
        for value in [None, True, False, -1, 366, 1.5, '30', [], {}]:
            with self.subTest(value=value):
                with self.assertRaises(ValueError): self.store.set_default_days(value)
                with self.assertRaises(ValueError): self.store.set_device_expiry(browser['id'], value)
                self.assertEqual(self.store.policy()['default_days'], 0)
                self.assertEqual(self.store.authenticate(token)['expires'], 0)

    def test_revoke_stays_available_after_more_than_a_hundred_newer_sessions(self):
        token, active = self.store.exchange(self.store.create_pairing()['code'], 'Phone')
        with self.store.db() as db:
            db.executemany("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)", [
                (str(i),str(i),'unused','Old',1001+i,999,1001+i,None) for i in range(105)])
        devices = self.store.devices(include_history=True)
        self.assertEqual(len(devices),101)
        self.assertEqual([d['id'] for d in devices if d['status']=='active'],[active['id']])
        self.store.revoke(active['id'])
        self.assertIsNone(self.store.authenticate(token))

    def test_never_expiring_browser_survives_time_passage_but_can_be_revoked(self):
        self.store.set_default_days(0)
        token, browser = self.store.exchange(self.store.create_pairing()['code'], 'Phone')
        self.assertEqual(browser['expires'], 0)
        self.now[0] += 10 * 365 * DAY_SECONDS
        self.assertIsNotNone(self.store.authenticate(token))
        self.assertEqual(self.store.devices(include_history=True)[0]['status'], 'active')
        self.assertEqual(len(self.store.devices()), 1)
        self.store.revoke(browser['id'])
        self.assertIsNone(self.store.authenticate(token))
        self.assertEqual(self.store.devices(include_history=True)[0]['status'], 'revoked')

    def test_existing_expiry_can_be_shortened_extended_and_set_to_never(self):
        token, browser = self.store.exchange(self.store.create_pairing()['code'], 'Phone')
        self.now[0] += DAY_SECONDS
        for days in [30, 1, 0, 2]:
            expected = self.now[0] + days * DAY_SECONDS if days else 0
            self.assertEqual(self.store.set_device_expiry(browser['id'], days), expected)
            self.assertEqual(self.store.authenticate(token)['expires'], expected)
        self.now[0] = expected
        self.assertIsNone(self.store.authenticate(token))

    def test_expiry_editor_cannot_restore_expired_revoked_or_unknown_sessions(self):
        _, expired = self.store.exchange(self.store.create_pairing()['code'], 'Expired')
        self.now[0] = expired['expires']
        _, revoked = self.store.exchange(self.store.create_pairing()['code'], 'Revoked')
        self.store.revoke(revoked['id'])
        for identifier in [expired['id'], revoked['id'], 'a'*24]:
            with self.assertRaises(ValueError): self.store.set_device_expiry(identifier, 0)
        self.assertEqual({d['status'] for d in self.store.devices(include_history=True)}, {'expired','revoked'})

    def test_new_code_replaces_old_code_and_expired_code_fails(self):
        old = self.store.create_pairing()
        current = self.store.create_pairing()
        with self.assertRaises(PairingError): self.store.exchange(old["code"], "Old")
        self.now[0] += 301
        with self.assertRaises(PairingError): self.store.exchange(current["code"], "Expired")

    def test_revocation_and_session_expiry_take_effect(self):
        token, session = self.store.exchange(self.store.create_pairing()["code"], "Phone")
        self.store.revoke(session["id"])
        self.assertIsNone(self.store.authenticate(token))
        token, session = self.store.exchange(self.store.create_pairing()["code"], "Phone")
        self.now[0] = session["expires"] + 1
        self.assertIsNone(self.store.authenticate(token))

    def test_invalid_attempts_are_limited(self):
        for _ in range(15):
            with self.assertRaises(PairingError) as raised:self.store.exchange("WRONG", "Phone")
            self.assertFalse(raised.exception.limited)
        with self.assertRaises(PairingError) as raised:self.store.exchange("WRONG", "Phone")
        self.assertTrue(raised.exception.limited)
        self.now[0] += 301
        with self.assertRaises(PairingError) as raised:self.store.exchange("WRONG", "Phone")
        self.assertFalse(raised.exception.limited)

    def test_concurrent_exchange_only_creates_one_session(self):
        code = self.store.create_pairing()["code"]
        results = []
        def exchange():
            try:self.store.exchange(code, "Phone");results.append("ok")
            except PairingError:results.append("rejected")
        workers = [threading.Thread(target=exchange) for _ in range(2)]
        for worker in workers:worker.start()
        for worker in workers:worker.join()
        self.assertEqual(sorted(results), ["ok", "rejected"])
        self.assertEqual(len(self.store.devices()), 1)

    def test_gateway_origin_rejects_paths_credentials_and_plain_http(self):
        settings=RemoteSettings(Path(self.temp.name)/"remote.json")
        for value in ["http://phone.example","https://user:pass@phone.example","https://phone.example/path","https://phone.example:443","https://*.example"]:
            with self.assertRaises(ValueError):settings.set_origin(value)
        settings.set_origin("https://sample.trycloudflare.com")
        self.assertEqual(settings.origin(),"https://sample.trycloudflare.com")


class NamedTunnelTests(unittest.TestCase):
    def test_verification_rejects_private_addresses_without_network_requests(self):
        with patch("remote_access.subprocess.run") as run:
            for address in ["127.0.0.1","10.1.2.3","169.254.169.254","::1"]:
                with self.assertRaises(ValueError):public_status("https://agents.example.com",address)
        run.assert_not_called()

    def test_failed_tls_verification_cannot_be_reported_as_authenticated_gate(self):
        failure=subprocess.CompletedProcess([],60,"000","SSL certificate verification failed")
        with patch("remote_access.subprocess.run",return_value=failure) as run:
            with self.assertRaises(URLError):public_status("https://agents.example.com","1.1.1.1")
        command=run.call_args.args[0]
        self.assertNotIn("--insecure",command)
        self.assertNotIn("-k",command)
        self.assertIn("agents.example.com:443:1.1.1.1",command)
        self.assertEqual(command[-1],"https://agents.example.com/api/chats")

    def test_named_ingress_exposes_only_requested_host_and_keeps_credentials_external(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tunnel_id = "11111111-2222-3333-4444-555555555555"
            credentials = root / (tunnel_id + ".json")
            credentials.write_text('test credential fixture')
            original = credentials.read_bytes()
            config = named_configuration(root, "agents.example.com", tunnel_id, 8766, root)
            value = json.loads(config.read_text())
            self.assertEqual(value["ingress"], [{"hostname":"agents.example.com","service":"http://127.0.0.1:8766"},{"service":"http_status:404"}])
            self.assertEqual(value["credentials-file"],str(credentials))
            self.assertEqual(credentials.read_bytes(),original)
            self.assertNotIn(original,config.read_bytes())
            self.assertEqual(config.stat().st_mode & 0o777,0o600)

    def test_invalid_named_tunnel_targets_do_not_write_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tunnel_id = "11111111-2222-3333-4444-555555555555"
            for hostname,identifier in [("agents.example.com/path",tunnel_id),("*.example.com",tunnel_id),("agents.example.com","../../other")]:
                with self.assertRaises(ValueError):named_configuration(root,hostname,identifier,8766,root)
            with self.assertRaises(ValueError):named_configuration(root,"agents.example.com",tunnel_id,8766,root)
            self.assertFalse((root/"cloudflared-named.yml").exists())


class GatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        cls.history = make_history(root)
        cls.access = AccessStore(root / "access.sqlite")
        cls.settings = RemoteSettings(root / "remote.json")
        cls.settings.set_origin("https://phone.example")
        bridge = Bridge(root, enabled=False)
        journal = CommandJournal(root / "commands.sqlite")
        reads=ReadCache()
        cls.remote = CompanionServer(("127.0.0.1",0), cls.history, bridge, journal, access=cls.access, remote=True, settings=cls.settings,read_cache=reads)
        cls.local = CompanionServer(("127.0.0.1",0), cls.history, bridge, journal, access=cls.access, settings=cls.settings, gateway_port=cls.remote.server_port,read_cache=reads)
        cls.workers = [threading.Thread(target=server.serve_forever, daemon=True) for server in [cls.local,cls.remote]]
        for worker in cls.workers:worker.start()

    @classmethod
    def tearDownClass(cls):
        for server in [cls.local,cls.remote]:server.shutdown();server.server_close()
        for worker in cls.workers:worker.join()
        cls.temp.cleanup()

    def request(self, path, method="GET", payload=None, cookie=None, headers=None, local=False):
        server = self.local if local else self.remote
        values = {} if local else {"Host":"phone.example", "X-Forwarded-Proto":"https", "Origin":"https://phone.example"}
        values.update(headers or {})
        if cookie: values["Cookie"] = cookie
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)
        connection.request(method,path,body=json.dumps(payload) if payload is not None else None,headers=values)
        response = connection.getresponse()
        result = (response.status,dict(response.getheaders()),response.read())
        connection.close()
        return result

    def pair(self):
        code = self.access.create_pairing()["code"]
        response = self.request("/api/auth/login", "POST", {"code":code,"name":"Test browser"})
        self.assertEqual(response[0],200)
        cookie = response[1]["Set-Cookie"].split(";",1)[0]
        return cookie,response[1]["Set-Cookie"]

    def test_anonymous_reads_and_commands_never_reach_history_or_bridge(self):
        with patch.object(self.history,"list_threads") as read, patch.object(self.remote.bridge,"send") as send, patch("companion.cached_power_state") as power_read:
            for path in ["/api/chats","/api/chat?id="+CHAT,"/api/status","/api/ready","/api/control/status","/api/components","/api/devices","/api/photos/"+'a'*32,'/api/chat/connection?id='+CHAT,'/api/response/'+CHAT+'/shared/fixture']:
                self.assertEqual(self.request(path)[0],401)
            for path in ['/api/command','/api/read-state','/api/model','/api/questions/answer','/api/queue/steer','/api/queue/recovery/dismiss','/api/photos','/api/photos/remove','/api/command/receipt','/api/queue/send']:
                self.assertEqual(self.request(path,"POST",{"thread_id":CHAT,"message":"hello"})[0],401)
        read.assert_not_called();send.assert_not_called();power_read.assert_not_called()

    def test_project_video_ranges_are_private_and_bound_to_the_recorded_answer(self):
        import sqlite3
        from contextlib import closing
        cookie,_=self.pair()
        folder=self.history.home/'review'
        folder.mkdir()
        settings=self.remote.responses.store.with_name('chat-outputs.json')
        settings.write_text(json.dumps({'folders':[str(folder)]}))
        self.addCleanup(settings.unlink)
        file=folder/'test.mp4'
        with file.open('wb') as stream:
            stream.seek(34*1024*1024)
            stream.write(b'last')
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?)',(CHAT,'review','agentMessage',json.dumps({'text':f'[Watch]({file})'}),102,None,None,55))
        def cleanup():
            with closing(sqlite3.connect(self.history.history)) as db,db:
                db.execute("DELETE FROM thread_items WHERE item_id='review'")
        self.addCleanup(cleanup)
        data=json.loads(self.request('/api/chat?id='+CHAT,cookie=cookie)[2])
        route=next(x['url'] for x in data['responses'] if x['name']==file.name)
        self.assertEqual(self.request(route)[0],401)
        self.assertEqual(self.request(route,headers={'Origin':'https://other.example'},cookie=cookie)[0],403)
        status,headers,body=self.request(route,headers={'Range':'bytes=-4'},cookie=cookie)
        self.assertEqual((status,body),(206,b'last'))
        self.assertEqual(headers['Content-Type'],'video/mp4')
        self.assertIn('no-store',headers['Cache-Control'])
        self.assertEqual(self.request(route,method='HEAD',cookie=cookie)[0],200)
        self.assertEqual(self.request(route,headers={'Range':'bytes=99-10'},cookie=cookie)[0],416)
        file.unlink()
        self.assertEqual(self.request(route,cookie=cookie)[0],404)

    def test_paired_response_media_supports_browser_byte_ranges(self):
        cookie,_=self.pair()
        file=self.history.home/'example.mp4'
        file.write_bytes(b'0123456789')
        route=self.remote.responses.publish(CHAT,file)
        code,headers,body=self.request(route,headers={'Range':'bytes=0-1'},cookie=cookie)
        self.assertEqual((code,body),(206,b'01'))
        self.assertEqual(headers['Content-Range'],'bytes 0-1/10')
        self.assertEqual(self.request(route,headers={'Range':'bytes=11-'},cookie=cookie)[0],416)

    def test_native_snapshot_stays_local_and_invalidates_after_authenticated_posts(self):
        self.local.reads.clear();self.addCleanup(self.local.reads.clear)
        cookie,_=self.pair()
        csrf=json.loads(self.request("/api/status",cookie=cookie)[2])["csrf"]
        self.assertEqual(self.request('/api/control/status',cookie=cookie)[0],404)
        with patch('control.read_snapshot',return_value={'checked_at':123,'devices':[]} ) as read:
            first=self.request('/api/control/status',local=True)
            self.assertEqual(first[0],200)
            self.assertEqual(json.loads(first[2])['snapshot']['checked_at'],123)
            self.request('/api/control/status',local=True);self.assertEqual(read.call_count,1)
            self.request('/api/queue/recovery/dismiss','POST',{},headers={'X-Companion-CSRF':self.local.csrf},local=True)
            self.request('/api/control/status',local=True);self.assertEqual(read.call_count,2)
            self.request('/api/queue/recovery/dismiss','POST',{},cookie=cookie,headers={'X-Companion-CSRF':csrf})
            self.request('/api/control/status',local=True);self.assertEqual(read.call_count,3)

    def test_new_tab_preview_requires_auth_and_never_reads_history(self):
        cookie,_=self.pair()
        self.request('/api/chats?limit=40',cookie=cookie)
        def check(token):
            return json.loads(self.request('/api/auth/status',cookie=token,
                headers={'X-Companion-Inbox':'preview'})[2])
        with patch.object(self.history,'list_threads',side_effect=AssertionError('extra scan')):
            self.assertNotIn('opening_rows',check(None))
            self.assertNotIn('opening_rows',json.loads(self.request('/api/auth/status',cookie=cookie)[2]))
            first=check(cookie)['opening_rows'][0]
            self.assertEqual(first['id'],CHAT)
            self.assertNotIn('message_revision',first)
            self.assertNotIn('unread',first)
            self.assertNotIn('last_recorded_turn',first)
            with patch.object(self.remote,'inbox_preview',(0,[first])):
                with patch('companion.time.monotonic',return_value=61):
                    self.assertEqual(self.remote.opening_rows(),[])

    def test_two_paired_browsers_have_consistent_receipts_and_cached_pages_require_session(self):
        one,_=self.pair()
        two,_=self.pair()
        path='/api/chats?limit=40'
        a=json.loads(self.request(path,cookie=one)[2])['chats'][0]
        before=self.request(path,cookie=two)
        self.assertEqual(before[0],200)
        def mark(cookie,operation,revision):
            csrf=json.loads(self.request('/api/auth/status',cookie=cookie)[2])['csrf']
            return self.request('/api/read-state','POST',{'operation':operation,'thread_id':CHAT,'revision':revision},
                                cookie=cookie,headers={'X-Companion-CSRF':csrf})[0]
        try:
            self.assertEqual(mark(one,'unread',a['message_revision']),200)
            status,headers,response=self.request(path,cookie=two)
            self.assertEqual(status,200)
            self.assertTrue(json.loads(response)['chats'][0]['unread'])
            self.assertEqual(mark(two,'read','outdated'),409)
            self.assertEqual(mark(two,'read',a['message_revision']),200)
            conditional={'If-None-Match':headers['ETag']}
            self.assertEqual(self.request(path,headers=conditional)[0],401)
            status,headers,response=self.request(path,cookie=one,headers=conditional)
            self.assertEqual(status,200)
            self.assertFalse(json.loads(response)['chats'][0]['unread'])
            self.assertEqual(headers['Cache-Control'],'no-store')
            metrics=json.loads(self.request('/api/ready',cookie=one)[2])['inbox_reads']
            self.assertEqual(set(metrics),{'count','last_ms','max_ms','failed'})
            self.assertGreaterEqual(metrics['count'],4)
        finally:
            self.remote.inbox.mark(CHAT,a['message_revision'],a['unread'])

    def test_readiness_does_not_wait_for_catalog_or_execution(self):
        with patch.object(self.history,'active_candidates',side_effect=AssertionError('expensive read')):
            self.assertEqual(self.request('/api/ready',local=True)[0],200)

    def test_readiness_handles_invalid_or_unavailable_access_without_affecting_static_content(self):
        import sqlite3
        self.assertEqual(self.request('/',cookie='other=nothing')[0],200)
        with patch.object(self.access,'authenticate',side_effect=sqlite3.OperationalError('unavailable')):
            code,headers,document=self.request('/',cookie='other=nothing')
            self.assertEqual(code,200)
            self.assertNotIn('Set-Cookie',headers)
            self.assertIn(b'Reload page',document)
        with patch.object(self.access,'devices',side_effect=sqlite3.OperationalError('unavailable')):
            self.assertEqual(json.loads(self.request('/api/ready',local=True)[2])['phone_inbox'],'unknown')
        with patch.object(self.local,'access',None):
            self.assertNotIn('phone_inbox',json.loads(self.request('/api/ready',local=True)[2]))

    def test_readiness_shares_listener_checks_but_keeps_the_result_local(self):
        from desktop_runtime import DesktopRuntime
        runtime=DesktopRuntime(self.history.home,lambda *_:self.fail('read a chat during readiness'))
        cookie,_=self.pair()
        with (patch.object(self.local,'runtime',runtime),patch.object(self.remote,'runtime',runtime),
              patch.object(self.local,'reads',ReadCache()),patch.object(runtime,'listener',return_value='unavailable') as probe):
            for _ in range(2):
                self.assertEqual(json.loads(self.request('/api/ready',local=True)[2])['desktop_listener'],'unavailable')
            self.assertNotIn('desktop_listener',json.loads(self.request('/api/ready',cookie=cookie)[2]))
            probe.assert_called_once_with()

    def test_only_fresh_paired_render_can_confirm_inbox_and_revocation_clears_it(self):
        from inbox import Inbox
        inbox=Inbox(self.history.home/'health.sqlite')
        def state():
            return json.loads(self.request('/api/ready',local=True)[2])['phone_inbox']
        with patch.object(self.local,'inbox',inbox),patch.object(self.remote,'inbox',inbox):
            self.assertEqual(self.request('/api/chats')[0],401)
            self.assertNotIn('inbox_page',json.loads(self.request('/api/auth/status')[2]))
            self.assertEqual(state(),'idle')
            cookie,_=self.pair()
            self.request('/',cookie=cookie)
            self.assertEqual(state(),'opening')
            auth=json.loads(self.request('/api/auth/status',cookie=cookie)[2])
            self.request('/api/chats',cookie=cookie)
            self.assertEqual(state(),'opening')
            headers={'X-Companion-UI':web_build(),'X-Companion-Rendered':auth['inbox_page']}
            self.request('/api/ready',headers=headers,local=True)
            self.assertEqual(state(),'opening')
            self.assertEqual(self.request('/api/ready',headers=headers)[0],401)
            self.assertNotIn('phone_inbox',json.loads(self.request('/api/ready',headers=headers,cookie=cookie)[2]))
            self.assertEqual(state(),'ready')
            failure={'X-Companion-UI':web_build(),'X-Companion-Inbox-Failed':auth['inbox_page']}
            self.request('/api/ready',headers={**failure,'X-Companion-UI':'old'},cookie=cookie)
            self.assertEqual(state(),'ready')
            self.request('/api/ready',headers=failure,cookie=cookie)
            self.assertEqual(state(),'failed')
            self.request('/api/ready',headers=headers,cookie=cookie)
            self.assertEqual(state(),'ready')
            self.request('/app.js?v=ef84cfa3beea98f5',cookie=cookie)
            self.assertEqual(state(),'outdated')
            fresh=json.loads(self.request('/api/auth/status',cookie=cookie)[2])
            self.request('/api/ready',headers=headers,cookie=cookie)
            self.assertEqual(state(),'opening')  # A previous tab cannot vouch for this one.
            headers['X-Companion-Rendered']=fresh['inbox_page']
            self.request('/api/ready',headers=headers,cookie=cookie)
            self.assertEqual(state(),'ready')
            self.access.revoke(auth['draft_scope'])
            self.assertEqual(state(),'idle')

    def test_login_shell_has_no_conversation_text(self):
        response = self.request("/")
        self.assertEqual(response[0],200)
        self.assertIn(b"Pair this browser",response[2])
        self.assertNotIn(b"My existing chat",response[2])

    def test_valid_cookie_allows_history_and_has_secure_flags(self):
        cookie,header = self.pair()
        self.assertTrue(cookie.startswith(COOKIE_NAME+"="))
        for flag in ["Secure","HttpOnly","SameSite=Strict","Path=/"]:self.assertIn(flag,header)
        response = self.request("/api/chats",cookie=cookie)
        self.assertEqual(response[0],200)
        self.assertEqual(json.loads(response[2])["chats"][0]["id"],CHAT)

    def test_cookie_tracks_configured_and_edited_absolute_expiry_without_sliding(self):
        self.addCleanup(self.access.set_default_days, 7)
        self.access.set_default_days(30)
        with patch.object(self.access, 'clock', return_value=1000) as clock:
            cookie, header = self.pair()
            self.assertIn(f'Max-Age={30 * DAY_SECONDS}', header)
            token = cookie.split('=',1)[1]
            session = self.access.authenticate(token)
            clock.return_value = 1100
            response = self.request('/api/auth/status', cookie=cookie)
            self.assertIn(f'Max-Age={30 * DAY_SECONDS - 100}', response[1]['Set-Cookie'])
            self.assertEqual(self.access.authenticate(token)['expires'], session['expires'])
            deadline = self.access.set_device_expiry(session['id'], 90)
            refreshed = self.request('/api/status', cookie=cookie)[1]['Set-Cookie']
            self.assertIn(f'Max-Age={90 * DAY_SECONDS}', refreshed)
            self.assertIn('Expires=', refreshed)
            self.access.set_device_expiry(session['id'], 1)
            clock.return_value = 1100 + DAY_SECONDS
            response = self.request('/api/auth/status', cookie=cookie)
            self.assertFalse(json.loads(response[2])['authenticated'])
            self.assertNotIn('Set-Cookie', response[1])
            edited = next(d for d in self.access.devices(include_history=True) if d['id'] == session['id'])
            self.assertLess(edited['expires'], deadline)

    def test_never_expiring_cookie_is_renewed_and_can_be_changed_to_finite(self):
        self.addCleanup(self.access.set_default_days, 7)
        self.access.set_default_days(0)
        with patch.object(self.access, 'clock', return_value=1000) as clock:
            cookie, header = self.pair()
            self.assertIn(f'Max-Age={365 * DAY_SECONDS}', header)
            token = cookie.split('=',1)[1]
            self.assertEqual(self.access.authenticate(token)['expires'], 0)
            clock.return_value += 400 * DAY_SECONDS
            response = self.request('/api/auth/status', cookie=cookie)
            self.assertTrue(json.loads(response[2])['authenticated'])
            self.assertIn(f'Max-Age={365 * DAY_SECONDS}', response[1]['Set-Cookie'])
            self.assertNotEqual(header, response[1]['Set-Cookie'])
            session = self.access.authenticate(token)
            self.access.set_device_expiry(session['id'], 2)
            self.assertIn(f'Max-Age={2 * DAY_SECONDS}', self.request('/api/auth/status', cookie=cookie)[1]['Set-Cookie'])

    def test_browser_cannot_change_expiry_policy_or_its_own_deadline(self):
        cookie,_ = self.pair()
        status = json.loads(self.request('/api/status',cookie=cookie)[2])
        headers = {'X-Companion-CSRF':status['csrf']}
        before = self.access.policy()
        for path in ['/api/access/policy','/api/devices/expiry','/api/control/set_session_default','/api/control/set_session_expiry']:
            self.assertEqual(self.request(path,'POST',{'days':0},cookie=cookie,headers=headers)[0],404)
        self.assertEqual(self.access.policy(),before)

    def test_remote_pairing_authority_is_unavailable_even_when_authenticated(self):
        cookie,_ = self.pair()
        status = json.loads(self.request("/api/status",cookie=cookie)[2])
        self.assertFalse(status["phone_setup_available"])
        headers = {"X-Companion-CSRF":status["csrf"]}
        self.assertEqual(self.request("/api/pairing","POST",cookie=cookie,headers=headers)[0],404)
        self.assertEqual(self.request("/api/devices",cookie=cookie)[0],404)
        self.assertEqual(self.request("/api/pairing","POST",cookie=cookie,headers={**headers,"Host":f"127.0.0.1:{self.remote.server_port}"})[0],403)

    def test_revocation_during_chat_wait_blocks_even_unchanged_transcript(self):
        cookie,_=self.pair()
        session=self.access.authenticate(cookie.split('=',1)[1])
        path='/api/chat?id='+CHAT
        _,headers,_=self.request(path,cookie=cookie)
        def revoke(thread,marker):
            self.assertEqual(thread,CHAT)
            self.access.revoke(session['id'])
            return marker
        with patch.object(self.history,'chat_watch',side_effect=revoke):
            code,_,body=self.request(path,cookie=cookie,headers={
                'If-None-Match':headers['ETag'],'X-Companion-Watch':'a'*24})
            self.assertEqual(code,401)
            self.assertTrue(json.loads(body)['auth_required'])

    def test_revoke_from_mac_invalidates_browser(self):
        cookie,_ = self.pair()
        token = cookie.split("=",1)[1]
        session = self.access.authenticate(token)
        headers = {"X-Companion-CSRF":self.local.csrf}
        result = self.request("/api/devices/revoke","POST",{"device_id":session["id"]},headers=headers,local=True)
        self.assertEqual(result[0],200)
        self.assertEqual(self.request("/api/chats",cookie=cookie)[0],401)

    def test_authenticated_command_requires_session_csrf(self):
        cookie,_ = self.pair()
        payload = {"thread_id":CHAT,"message":"Do the next check","command_id":"remote-command-1234567890"}
        self.assertEqual(self.request("/api/command","POST",payload,cookie=cookie)[0],403)
        status = json.loads(self.request("/api/status",cookie=cookie)[2])
        with patch.object(self.remote.bridge,"send",return_value={"state":"queued"}) as send:
            response = self.request("/api/command","POST",payload,cookie=cookie,headers={"X-Companion-CSRF":status["csrf"]})
        self.assertEqual(response[0],200);send.assert_called_once_with(CHAT,"Do the next check")

    def test_resource_samples_are_paired_private_and_shared_only_after_auth(self):
        cookie,_=self.pair()
        reads=self.remote.reads
        reads.clear()
        self.addCleanup(reads.clear)
        sample={'cpu_percent':17.5,'memory':{'used':11,'total':18},'disk':{'used':170,'total':460},'checked_at':100}
        with patch('mac_resources.snapshot',return_value=sample) as read:
            self.assertEqual(self.request('/api/resources')[0],401)
            self.assertEqual(self.request('/api/resources',cookie=cookie,headers={'Origin':'https://other.example'})[0],403)
            self.assertEqual(self.request('/api/resources',method='HEAD',cookie=cookie)[0],405)
            self.assertEqual(self.request('/api/ready',cookie=cookie)[0],200)
            read.assert_not_called()
            status,headers,body=self.request('/api/resources',cookie=cookie)
            self.assertEqual((status,json.loads(body)),(200,sample))
            self.assertEqual(headers['Cache-Control'],'no-store')
            self.assertEqual(json.loads(self.request('/api/resources',local=True)[2]),sample)
            self.assertEqual(self.request('/api/resources')[0],401)
            self.assertEqual(read.call_count,1)

    def test_slow_resource_sample_shares_work_without_delaying_inbox_or_bypassing_revocation(self):
        cookie,_=self.pair()
        session=self.access.authenticate(cookie.split('=',1)[1])
        reads=self.remote.reads
        reads.clear()
        self.addCleanup(reads.clear)
        started,release=threading.Event(),threading.Event()

        def slow_sample(root):
            started.set()
            if not release.wait(3):
                raise RuntimeError("Independent read blocked")
            return {'cpu_percent':43.5}

        with patch('mac_resources.snapshot',side_effect=slow_sample) as read, ThreadPoolExecutor(2) as pool:
            pending=pool.submit(self.request,'/api/resources',cookie=cookie)
            try:
                self.assertTrue(started.wait(2))
                local=pool.submit(self.request,'/api/resources',local=True)
                self.assertEqual(self.request('/api/chats?limit=40',cookie=cookie)[0],200)
                self.assertFalse(pending.done())
                self.access.revoke(session['id'])
            finally:
                release.set()
            status,headers,body=pending.result()
            self.assertEqual(status,401)
            self.assertNotIn('Set-Cookie',headers)
            self.assertNotIn('cpu_percent',json.loads(body))
            self.assertTrue(json.loads(body)['auth_required'])
            self.assertEqual(json.loads(local.result()[2]),{'cpu_percent':43.5})
            self.assertEqual(self.request('/api/resources',cookie=cookie)[0],401)
            self.assertEqual(read.call_count,1)

    def test_expired_resource_read_failure_never_revives_an_old_measurement(self):
        reads=self.remote.reads
        reads.clear()
        self.addCleanup(reads.clear)
        with patch.object(reads,'clock',return_value=10) as clock, patch('mac_resources.snapshot',side_effect=[
                {'checked_at':101},OSError('private OS error'),{'checked_at':106}]) as read:
            self.assertEqual(json.loads(self.request('/api/resources',local=True)[2]),{'checked_at':101})
            clock.return_value=14.99
            self.assertEqual(json.loads(self.request('/api/resources',local=True)[2]),{'checked_at':101})
            clock.return_value=15
            status,_,body=self.request('/api/resources',local=True)
            self.assertEqual(status,503)
            self.assertNotIn(b'101',body)
            self.assertNotIn(b'private',body)
            self.assertIn(b'resource',body.lower())
            self.assertEqual(json.loads(self.request('/api/resources',local=True)[2]),{'checked_at':106})
            self.assertEqual(read.call_count,3)

    def test_lightweight_power_is_opt_in_and_does_not_sample_resources(self):
        cookie,_=self.pair()
        with patch('mac_resources.snapshot') as sample, patch('companion.cached_power_state',return_value={}) as power_read:
            for headers,summary in [({},False),({'X-Companion-Power':'unexpected'},False),({'X-Companion-Power':'summary'},True)]:
                status,_,body=self.request('/api/status',cookie=cookie,headers=headers)
                self.assertEqual(status,200)
                self.assertNotIn('resources',json.loads(body))
                power_read.assert_called_with(summary=summary)
            sample.assert_not_called()

    def test_component_status_requires_pairing_and_omits_access_records(self):
        cookie,_=self.pair()
        snapshot={'components':[],'summary':{'state':'warning'},'tunnel':{'public_ready':False},'checked_at':100,'devices':['PRIVATE_DEVICE'],'pairing_history':['PRIVATE_CODE_HISTORY']}
        with patch('control.read_snapshot',return_value=snapshot):
            status,_,body=self.request('/api/components',cookie=cookie)
        self.assertEqual(status,200);value=json.loads(body)
        self.assertEqual(set(value),{'components','summary','tunnel','checked_at'})
        self.assertNotIn('PRIVATE',body.decode())

    def test_logout_invalidates_existing_cookie(self):
        cookie,_ = self.pair()
        status = json.loads(self.request("/api/status",cookie=cookie)[2])
        result = self.request("/api/auth/logout","POST",cookie=cookie,headers={"X-Companion-CSRF":status["csrf"]})
        self.assertEqual(result[0],200);self.assertIn("Max-Age=0",result[1]["Set-Cookie"])
        self.assertEqual(self.request("/api/chats",cookie=cookie)[0],401)

    def test_forged_origin_and_non_https_forwarding_are_rejected(self):
        cookie,_ = self.pair()
        for headers in [{"Origin":"https://evil.example"},{"X-Forwarded-Proto":"http"},{"Sec-Fetch-Site":"cross-site"},{"Host":"evil.example"}]:
            self.assertEqual(self.request("/api/chats",cookie=cookie,headers=headers)[0],403)

    def test_pairing_code_cannot_be_replayed(self):
        code = self.access.create_pairing()["code"]
        self.assertEqual(self.request("/api/auth/login","POST",{"code":code})[0],200)
        self.assertEqual(self.request("/api/auth/login","POST",{"code":code})[0],401)

    def test_locked_gateway_preflight_uses_no_external_connection(self):
        with patch.object(self.settings, "set_origin", wraps=self.settings.set_origin) as write:
            self.assertEqual(preflight(self.local.server_port,self.settings),self.remote.server_port)
        write.assert_not_called()
        self.assertEqual(self.settings.origin(),"https://phone.example")

    def test_first_preflight_clears_the_temporary_origin(self):
        self.addCleanup(self.settings.set_origin, self.settings.origin())
        self.settings.set_origin(None)
        self.assertEqual(preflight(self.local.server_port, self.settings), self.remote.server_port)
        self.assertIsNone(self.settings.origin())

    def test_failed_first_preflight_closes_response_and_restores_origin(self):
        from io import BytesIO
        from urllib.error import HTTPError
        self.addCleanup(self.settings.set_origin, self.settings.origin())
        self.settings.set_origin(None)
        body = BytesIO(b'fixture')
        denied = HTTPError('http://localhost', 403, 'Forbidden', {}, body)
        with patch('remote_access.get_json', side_effect=[
            {'gateway_port': self.remote.server_port, 'gateway_version': 1},
            {'authentication_required': True, 'gateway_version': 1},
        ]), patch('remote_access.urlopen', side_effect=denied):
            with self.assertRaisesRegex(RuntimeError, 'Authentication preflight failed'):
                preflight(self.local.server_port, self.settings)
        self.assertTrue(body.closed)
        self.assertIsNone(self.settings.origin())

    def test_first_preflight_preserves_a_hostname_set_during_the_check(self):
        self.addCleanup(self.settings.set_origin, self.settings.origin())
        self.settings.set_origin(None)

        def interrupt(request, timeout):
            self.settings.set_origin("https://new.example")
            raise OSError("interrupted probe")

        with patch('remote_access.get_json', side_effect=[
            {'gateway_port': self.remote.server_port, 'gateway_version': 1},
            {'authentication_required': True, 'gateway_version': 1},
        ]), patch('remote_access.urlopen', side_effect=interrupt):
            with self.assertRaises(OSError):
                preflight(self.local.server_port, self.settings)
        self.assertEqual(self.settings.origin(), "https://new.example")

    def test_unconfigured_gateway_is_closed(self):
        self.settings.set_origin(None)
        try:self.assertEqual(self.request("/api/chats")[0],403)
        finally:self.settings.set_origin("https://phone.example")


if __name__ == "__main__":unittest.main()
