import json
import io
from contextlib import closing, redirect_stdout
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from access import AccessStore,RemoteSettings
from configuration import Configuration
import control


class AccessHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.now = [1000.0]
        self.store = AccessStore(self.root/'access.sqlite',clock=lambda:self.now[0])

    def tearDown(self):
        self.temp.cleanup()

    def test_revoked_and_expired_access_is_retained_without_recoverable_secrets(self):
        code=self.store.create_pairing()['code']
        token,session=self.store.exchange(code,'Test phone')
        self.store.revoke(session['id'])
        self.assertIsNone(self.store.authenticate(token))
        self.assertEqual(self.store.devices(),[])
        history=self.store.devices(include_history=True)
        self.assertEqual(history[0]['status'],'revoked')
        output=json.dumps(history)
        for secret in [token,code,session['csrf'],'token_hash']:
            self.assertNotIn(secret,output)
        second,session2=self.store.exchange(self.store.create_pairing()['code'],'Other phone')
        self.now[0]=session2['expires']+1
        self.assertIsNone(self.store.authenticate(second))
        self.assertEqual({item['status'] for item in self.store.devices(include_history=True)},{'revoked','expired'})

    def test_code_history_records_outcomes_without_code_values(self):
        first=self.store.create_pairing()
        second=self.store.create_pairing()
        self.store.cancel_pairing(first['id'])
        token,_=self.store.exchange(second['code'],'Phone')
        third=self.store.create_pairing()
        self.now[0]+=301
        self.store.cancel_pairing()
        history=self.store.pairing_history()
        self.assertEqual([row['status'] for row in history],['expired','used','replaced'])
        for secret in [first['code'],second['code'],third['code'],token,'code_hash']:
            self.assertNotIn(secret,json.dumps(history))

    def test_last_seen_is_updated_after_a_successful_authentication(self):
        token,_=self.store.exchange(self.store.create_pairing()['code'],'Phone')
        self.now[0]+=65
        self.store.authenticate(token)
        self.assertEqual(self.store.devices()[0]['last_seen'],self.now[0])

    def test_legacy_database_migration_preserves_existing_paired_browser(self):
        path=self.root/'legacy.sqlite'
        token='A'*43
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE sessions (id TEXT PRIMARY KEY,token_hash TEXT UNIQUE NOT NULL,csrf TEXT NOT NULL,name TEXT NOT NULL,created REAL NOT NULL,expires REAL NOT NULL)')
            db.execute('CREATE TABLE pairing (code_hash TEXT PRIMARY KEY,expires REAL NOT NULL)')
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?)',('a'*24,AccessStore.digest(token),'fixture-csrf','Existing phone',900,2000))
        store=AccessStore(path,clock=lambda:1000)
        self.assertIsNotNone(store.authenticate(token))
        self.assertEqual(store.policy()['default_days'],7)
        self.assertEqual(store.authenticate(token)['expires'],2000)
        self.assertEqual(store.devices()[0]['name'],'Existing phone')
        store.revoke('a'*24)
        self.assertIsNone(store.authenticate(token))


class NativeControlTests(unittest.TestCase):
    def test_desktop_status_uses_main_executable_and_ignores_helpers(self):
        app=control.service.CONFIG.app_path()
        with patch('service.subprocess.run',return_value=subprocess.CompletedProcess([],0,str(app/'Contents/Frameworks/Helper')+'\n')):
            self.assertFalse(control.service.desktop_app_running())
        with patch('service.subprocess.run',return_value=subprocess.CompletedProcess([],0,str(app/'Contents/MacOS/ChatGPT')+'\n')):
            self.assertTrue(control.service.desktop_app_running())

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        # Never inherit remote enablement or the desktop app from the host Mac.
        configuration=Configuration(hostname='phone.example',tunnel_id='12345678-1234-1234-1234-123456789abc',desktop_app=str(self.root/'ChatGPT.app'))
        configured=patch.object(control.service,'CONFIG',configuration)
        configured.start();self.addCleanup(configured.stop)

    def tearDown(self):
        self.temp.cleanup()

    def test_history_detail_does_not_copy_paths_or_session_fields(self):
        server={'csrf':'private','inbox_reads':{'count':3,'max_ms':423,'last_ms':13,'failed':1,'extra':'unrelated'}}
        with patch('control.shutil.disk_usage') as usage:
            usage.return_value.free=9*2**30
            detail=control.history_detail(True,server,self.root)
            for part in ['9.0 GiB free','13 ms','423 ms','1 of 3 failed']:
                self.assertIn(part,detail)
            for part in ['private','unrelated',str(self.root)]:
                self.assertNotIn(part,detail)
            self.assertNotIn('13 ms',control.history_detail(False,server,self.root))
            usage.side_effect=OSError('no disk')
            self.assertNotIn('GiB',control.history_detail(True,None,self.root))

    def test_status_is_available_when_the_server_is_down(self):
        failure=subprocess.CompletedProcess([],1,'','')
        with patch('control.service.launchctl',return_value=failure),patch('control.local_json',return_value=None),patch('control.subprocess.run',return_value=failure),patch('control.public_status') as public:
            value=control.read_snapshot(self.root)
        self.assertFalse(value['can_pair'])
        self.assertFalse(value['running'])
        self.assertEqual(value['access_policy'],{'default_days':7,'max_days':365})
        self.assertEqual(value['components'][1]['state'],'stopped')
        public.assert_not_called()

    def test_unreadable_access_store_disables_duration_controls(self):
        failure=subprocess.CompletedProcess([],1,'','')
        with patch('control.service.launchctl',return_value=failure),patch('control.local_json',return_value=None),patch('control.subprocess.run',return_value=failure),patch('control.AccessStore',side_effect=sqlite3.OperationalError('fixture unavailable')):
            value=control.read_snapshot(self.root)
        self.assertIsNone(value['access_policy'])
        self.assertEqual(value['devices'],[])
        self.assertIsNotNone(value['access_error'])
        self.assertFalse(value['can_pair'])

    def test_managed_lid_readiness_requires_both_fresh_cutoff_and_actual_sleep_setting(self):
        failure=subprocess.CompletedProcess([],1,'','')
        for percent,disabled,cutoff,expected in [(80,True,20,'ready'),(19,False,20,'ready'),(80,False,20,'warning'),(19,True,20,'warning'),(80,True,None,'warning')]:
            with self.subTest(percent=percent,disabled=disabled,cutoff=cutoff):
                state={'source':'battery','battery_percent':percent,'closed_lid_enabled':disabled,'low_battery_cutoff_percent':cutoff}
                with patch('control.service.launchctl',return_value=failure),patch('control.local_json',return_value=None),patch('control.subprocess.run',return_value=failure),patch('control.read_power_state',return_value=state):
                    value=control.read_snapshot(self.root)
                self.assertEqual(next(item for item in value['components'] if item['id']=='lid')['state'],expected)

    def test_sleep_policy_distinguishes_requested_mode_from_actual_guard_and_lid(self):
        running=subprocess.CompletedProcess([],0,'state = running\npid = 42\n','')
        for mode,guard,lid,cutoff,expected,detail,lid_state in [
            ('always',True,True,0,'ready','including below 20%','ready'),
            ('always',True,True,20,'ready','including below 20%','warning'),
            ('always',False,False,0,'warning','Waiting','warning'),
            ('off',False,False,None,'ready','off','disabled'),
            ('off',True,True,0,'warning','Waiting','warning'),
            ('cutoff',False,False,20,'ready','allowed','ready'),
            ('cutoff',True,True,20,'ready','blocked until','ready'),
        ]:
            state={'source':'battery','battery_percent':20 if mode=='cutoff' and guard else 5,'idle_policy':mode,'closed_lid_enabled':lid,'low_battery_cutoff_percent':cutoff}
            with (self.subTest(mode=mode,guard=guard,lid=lid,cutoff=cutoff),
                  patch('control.service.launchctl',return_value=running),patch('control.local_json',return_value=None),
                  patch('control.read_guard',return_value={'running':guard,'battery_covered':guard}),
                  patch('control.subprocess.run',return_value=subprocess.CompletedProcess([],1,'','')),
                  patch('control.read_power_state',return_value=state)):
                result=control.read_snapshot(self.root)
                components={item['id']:item for item in result['components']}
                self.assertEqual(components['awake']['state'],expected)
                self.assertIn(detail,components['awake']['detail'])
                self.assertEqual(components['lid']['state'],lid_state)
                self.assertIs(result['power']['idle_guard_active'],guard)

    def test_running_process_and_queue_support_do_not_imply_live_controls(self):
        for transport,expected in [(None,'unknown'),('unavailable','warning'),('native','ready'),('shared','ready')]:
            with self.subTest(transport=transport):
                item=control.desktop_component(True,{'desktop_listener':transport})
                self.assertEqual(item['state'],expected)
        self.assertEqual(control.desktop_component(False,{'desktop_listener':'native'})['state'],'stopped')

    def test_public_connectivity_is_separate_from_paired_inbox_health(self):
        for sample,expected in [(None,'unknown'),('idle','idle'),('opening','opening'),
                                ('stalled','warning'),('failed','warning'),('outdated','warning'),('ready','ready')]:
            with self.subTest(sample=sample):
                item=control.inbox_component({'phone_inbox':sample}, True)
                self.assertEqual(item['state'],expected)
                self.assertNotEqual(item['action'],'restart_tunnel')
        self.assertNotEqual(control.inbox_component({'phone_inbox':'ready'},False)['state'],'ready')

    def test_green_infrastructure_needs_a_recent_paired_render_and_a_live_transport(self):
        server={'mode':'local_preview','phone_setup_available':True,'control':{'available':True},'desktop_listener':'native'}
        power={'source':'adapter','battery_percent':100,'closed_lid_enabled':True,'low_battery_cutoff_percent':20}
        tunnel={'state':'ready','detail':'Connected','phase':'running','public_ready':True,'stale':False,'public_http_status':401}
        running=subprocess.CompletedProcess([],0,'state = running\npid = 42\n','')
        with (patch('control.service.launchctl',return_value=running),patch('control.service.desktop_app_running',return_value=True),
              patch('control.local_json',side_effect=lambda path: server if path=='/api/ready' else {'gateway_port':1}),
              patch('control.tunnel_snapshot',return_value=tunnel),patch('control.gateway_health',return_value=True),
              patch('control.history_readable',return_value=True),patch('control.read_power_state',return_value=power),
              patch('control.service.network_state',return_value=(True,)),patch('control.read_guard',return_value={'running':True,'battery_covered':True})):
            for phase,expected in [('idle','idle'),('opening','opening'),('failed','warning'),('stalled','warning'),
                                   ('outdated','warning'),('ready','ready')]:
                with self.subTest(phase=phase):
                    server['phone_inbox']=phase
                    value=control.read_snapshot(self.root)
                    self.assertEqual(value['summary']['state'],expected)
                    self.assertTrue(value['can_pair'])
                    self.assertEqual(len(value['components']),14)
            server.pop('desktop_listener')
            self.assertEqual(control.read_snapshot(self.root)['summary']['state'],'warning')

    def test_snapshot_omits_session_tokens_and_local_csrf(self):
        store=AccessStore(self.root/'.state'/'access.sqlite')
        token,session=store.exchange(store.create_pairing()['code'],'Fixture phone')
        RemoteSettings(self.root/'.state'/'remote.json').set_origin('https://phone.example')
        running=subprocess.CompletedProcess([],0,'state = running\npid = 42\n','')
        server={'csrf':'private-local-csrf','mode':'local_preview','phone_setup_available':True,'control':{'available':True}}
        with patch('control.service.launchctl',return_value=running),patch('control.local_json',side_effect=[server,{'authentication_required':True}]),patch('control.public_status',return_value=401),patch('control.subprocess.run',return_value=subprocess.CompletedProcess([],0,'AC Power','')):
            value=control.read_snapshot(self.root)
        output=json.dumps(value)
        self.assertTrue(value['can_pair'])
        self.assertEqual(next(item['state'] for item in value['components'] if item['id']=='inbox'),'unknown')
        for secret in [token,session['csrf'],'private-local-csrf','token_hash']:
            self.assertNotIn(secret,output)

    def test_revoke_works_without_the_http_server(self):
        store=AccessStore(self.root/'.state'/'access.sqlite')
        token,session=store.exchange(store.create_pairing()['code'],'Fixture phone')
        with patch('control.local_json') as local:
            self.assertTrue(control.perform('revoke',session['id'],self.root)['ok'])
        self.assertIsNone(store.authenticate(token))
        local.assert_not_called()

    def test_expiry_controls_persist_without_the_http_server(self):
        store=AccessStore(self.root/'.state'/'access.sqlite')
        token,session=store.exchange(store.create_pairing()['code'],'Fixture phone')
        previous=store.authenticate(token)['expires']
        with patch('control.local_json') as local:
            self.assertTrue(control.perform('set_session_default',root=self.root,days=0)['ok'])
            self.assertEqual(store.policy()['default_days'],0)
            self.assertEqual(store.authenticate(token)['expires'],previous)
            self.assertTrue(control.perform('set_session_expiry',session['id'],self.root,days=0)['ok'])
            self.assertEqual(store.authenticate(token)['expires'],0)
            with self.assertRaises(ValueError): control.perform('set_session_expiry','invalid',self.root,days=7)
            with self.assertRaises(ValueError): control.perform('set_session_default',root=self.root,days=366)
            store.revoke(session['id'])
            with self.assertRaises(ValueError): control.perform('set_session_expiry',session['id'],self.root,days=7)
        local.assert_not_called()

    def test_native_cli_accepts_duration_arguments_and_reports_validation_errors(self):
        original=control.perform
        def isolated(action,identifier=None,days=None):
            return original(action,identifier,self.root,days=days)
        store=AccessStore(self.root/'.state'/'access.sqlite')
        _,session=store.exchange(store.create_pairing()['code'],'Fixture phone')
        for arguments,ok,message in [
            (['set_session_default','--days','30'],True,'Default browser duration saved'),
            (['set_session_expiry','--id',session['id'],'--days','0'],True,'Browser expiry updated'),
            (['set_session_default','--days','-1'],False,'Choose 1–365 days'),
            (['set_session_expiry','--id','invalid','--days','7'],False,'Select a valid access record'),
            (['set_session_default'],False,'Choose 1–365 days'),
        ]:
            output=io.StringIO()
            with self.subTest(arguments=arguments),patch('sys.argv',['control.py',*arguments]),patch('control.perform',side_effect=isolated),redirect_stdout(output):
                control.main()
            value=json.loads(output.getvalue())
            self.assertEqual(value['ok'],ok)
            self.assertIn(message,value['message'])
        output=io.StringIO()
        with patch('sys.argv',['control.py','set_session_default','--days','30']),patch('control.perform',side_effect=OSError('private fixture path')),redirect_stdout(output):
            control.main()
        value=json.loads(output.getvalue())
        self.assertFalse(value['ok'])
        self.assertNotIn('private fixture path',value['message'])

    def test_local_only_snapshot_cannot_pair_through_a_saved_remote_origin(self):
        RemoteSettings(self.root/'.state'/'remote.json').set_origin('https://phone.example')
        running=subprocess.CompletedProcess([],0,'state = running\npid = 42\n','')
        server={'mode':'local_preview','phone_setup_available':True,'control':{'available':True}}
        local_only=Configuration(desktop_app=str(self.root/'ChatGPT.app'))
        with patch.object(control.service,'CONFIG',local_only),patch('control.service.launchctl',return_value=running),patch('control.local_json',side_effect=[server,{'authentication_required':True}]),patch('control.public_status') as public,patch('control.subprocess.run',return_value=subprocess.CompletedProcess([],0,'AC Power','')):
            value=control.read_snapshot(self.root)
        self.assertFalse(value['can_pair']);self.assertEqual(value['tunnel']['state'],'disabled')
        public.assert_not_called()

    def test_component_web_restart_does_not_kickstart_the_supervisor(self):
        with patch('control.service.launchctl',return_value=subprocess.CompletedProcess([],0,'')) as launch,patch('control.service.request_web_restart') as restart:
            self.assertTrue(control.perform('restart_web',root=self.root)['ok'])
        restart.assert_called_once();self.assertEqual(launch.call_count,1)
        self.assertEqual(launch.call_args.args[0],'print')


if __name__=='__main__':unittest.main()
