import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import Mock,patch
from urllib.error import URLError

import service
from remote_access import monitor_tunnel


class HealthMonitorTests(unittest.TestCase):
    def test_first_missed_public_check_rechecks_early_then_returns_to_normal_interval(self):
        process=Mock();process.poll.side_effect=[None]*8+[0]
        reporter=Mock();reporter.value={'connections':2}
        waits=[]
        with patch('remote_access.public_status',side_effect=[URLError('dns'),502,401,401]):
            monitor_tunnel(process,'https://phone.example',wait=waits.append,reporter=reporter)
        self.assertEqual(waits,[20,3,20,20])
        self.assertEqual([call.args[0] for call in reporter.checked.call_args_list],[None,502,401,401])
        process.terminate.assert_not_called()

    def test_stuck_tunnel_without_edges_recovers_only_after_failure_grace(self):
        process = Mock()
        process.poll.return_value = None
        clock=[0]
        def wait(_):clock[0]+=20
        with patch("remote_access.public_status",return_value=530) as probe:
            with self.assertRaisesRegex(RuntimeError,"No registered tunnel connections"):
                monitor_tunnel(process,"https://phone.example",wait=wait,now=lambda:clock[0])
        self.assertEqual(probe.call_count,16)

    def test_network_failures_trigger_recovery_without_disabling_verification(self):
        process = Mock()
        process.poll.return_value = None
        clock=[0]
        def wait(_):clock[0]+=100
        with patch("remote_access.public_status",side_effect=URLError("TLS verification failed")):
            with self.assertRaisesRegex(RuntimeError,"No registered tunnel connections"):
                monitor_tunnel(process,"https://phone.example",wait=wait,now=lambda:clock[0])

    def test_refused_named_origin_recovers_even_with_connected_edges(self):
        process = Mock()
        process.poll.side_effect = [None, None, 0]
        reporter = Mock()
        reporter.value = {'connections': 4}
        settings = Mock()
        settings.origin.return_value = None
        with patch('remote_access.public_status', return_value=403):
            with self.assertRaisesRegex(RuntimeError, 'gateway cleared'):
                monitor_tunnel(process, 'https://phone.example', reporter=reporter,
                               settings=settings, wait=lambda _: None)
        settings.set_origin.assert_not_called()

    def test_external_refusal_keeps_the_tunnel_if_gateway_origin_is_present(self):
        process = Mock()
        process.poll.side_effect = [None, None, 0]
        reporter = Mock()
        reporter.value = {'connections': 4}
        settings = Mock()
        settings.origin.return_value = 'https://phone.example'
        with patch('remote_access.public_status', return_value=403):
            monitor_tunnel(process, settings.origin(), reporter=reporter,
                           settings=settings, wait=lambda _: None)
        reporter.checked.assert_called_once_with(403)

    def test_failed_public_probe_never_discards_registered_edges(self):
        process=Mock();process.poll.side_effect=[None]*40+[0]
        reporter=Mock();reporter.value={'connections':2}
        clock=[0]
        def wait(_):clock[0]+=20
        with patch('remote_access.public_status',return_value=530) as probe:
            monitor_tunnel(process,'https://phone.example',wait=wait,now=lambda:clock[0],reporter=reporter)
        self.assertEqual(probe.call_count,20)
        process.terminate.assert_not_called()

    def test_short_probe_outage_with_no_edges_is_given_time_to_recover(self):
        process=Mock();process.poll.side_effect=[None]*10+[0]
        clock=[0]
        def wait(_):clock[0]+=20
        with patch('remote_access.public_status',return_value=530) as probe:
            monitor_tunnel(process,'https://phone.example',wait=wait,now=lambda:clock[0])
        self.assertEqual(probe.call_count,5)

    def test_a_successful_check_resets_the_failure_counter(self):
        process = Mock()
        process.poll.side_effect = [None]*10+[0]
        with patch("remote_access.public_status",side_effect=[530,530,401,530,530]) as probe:
            monitor_tunnel(process,"https://phone.example",wait=lambda _:None)
        self.assertEqual(probe.call_count,5)

    def test_authentication_bypass_stops_immediately(self):
        process = Mock()
        process.poll.return_value = None
        with patch("remote_access.public_status",return_value=200) as probe:
            with self.assertRaisesRegex(RuntimeError,"bypassed authentication"):
                monitor_tunnel(process,"https://phone.example",wait=lambda _:None)
        self.assertEqual(probe.call_count,1)


class LaunchAgentTests(unittest.TestCase):
    def setUp(self):
        events=patch('service.record_event');self.events=events.start();self.addCleanup(events.stop)
        jitter=patch('service.random.random',return_value=1);jitter.start();self.addCleanup(jitter.stop)

    def test_web_deploy_restarts_only_server_and_preserves_tunnel_and_guard(self):
        server=Mock();server.poll.return_value=None
        tunnel=Mock();awake=Mock();replacement=Mock()
        children={'server':server,'tunnel':tunnel,'awake':awake}
        with patch('service.stop_children') as stop,patch('service.start_server',return_value=replacement),patch('service.write_runtime'):
            service.recover_server(children,0,100,restart=True)
        stop.assert_called_once_with({'server':server})
        self.assertIs(children['server'],replacement)
        self.assertIs(children['tunnel'],tunnel);self.assertIs(children['awake'],awake)
        tunnel.send_signal.assert_not_called();awake.send_signal.assert_not_called()

    def test_crashed_server_recovers_after_backoff_without_restarting_tunnel(self):
        failed=Mock();failed.poll.return_value=1;tunnel=Mock()
        children={'server':failed,'tunnel':tunnel}
        with patch('service.start_server') as start,patch('service.write_runtime'),patch('service.stop_children') as stop:
            retry=service.recover_server(children,0,100)
            self.assertEqual(retry,103);start.assert_not_called()
            service.recover_server(children,retry,102);start.assert_not_called()
            service.recover_server(children,retry,103);start.assert_called_once()
            stop.assert_not_called();self.assertIs(children['tunnel'],tunnel)

    def test_web_restart_request_is_private_and_consumed_once(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(service,'STATE',Path(directory)):
            service.request_web_restart();path=Path(directory)/'restart-web.request'
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            self.assertTrue(service.consume_web_restart());self.assertFalse(service.consume_web_restart())
            target=Path(directory)/'other';target.write_text('Preserve');path.symlink_to(target)
            with self.assertRaises(RuntimeError):service.request_web_restart()
            self.assertFalse(service.consume_web_restart());self.assertEqual(target.read_text(),'Preserve')

    def test_tunnel_failure_keeps_web_and_awake_running_and_retries_after_backoff(self):
        server=Mock();awake=Mock();failed=Mock();failed.poll.return_value=1
        children={'server':server,'awake':awake,'tunnel':failed}
        with patch('service.write_runtime'),patch('service.publish'),patch('service.read_record',return_value={}),patch('service.start_tunnel') as start:
            retry=service.recover_tunnel(children,0,100)
            self.assertEqual(retry,130);self.assertNotIn('tunnel',children)
            service.recover_tunnel(children,retry,129);start.assert_not_called()
            service.recover_tunnel(children,retry,130);start.assert_called_once()
        server.send_signal.assert_not_called();awake.send_signal.assert_not_called()

    def test_controller_exit_records_only_the_current_failure_and_ignores_old_status(self):
        for pid,expected in [(1,'edge_dns_failed'),(2,None)]:
            failed=Mock(pid=1);failed.poll.return_value=1
            with patch('service.write_runtime'),patch('service.publish'),patch('service.read_record',return_value={'controller_pid':pid,'reason':'edge_dns_failed'}):
                service.recover_tunnel({'tunnel':failed},0,100)
            self.assertEqual(self.events.call_args.kwargs['reason'],expected)

    def test_network_recovery_is_debounced_and_does_not_restart_while_offline(self):
        recovery=service.NetworkRecovery()
        self.assertFalse(recovery.observe((True,'office'),0))
        self.assertFalse(recovery.observe((False,'offline'),5))
        self.assertFalse(recovery.observe((False,'offline'),50))
        self.assertFalse(recovery.observe((True,'home'),60))
        self.assertFalse(recovery.observe((True,'home'),62))
        self.assertTrue(recovery.observe((True,'home'),63))
        self.assertFalse(recovery.observe((True,'home'),100))

    def test_rapid_network_changes_have_a_reconnect_cooldown(self):
        recovery=service.NetworkRecovery();recovery.observe((True,'one'),0)
        recovery.observe((True,'two'),1);self.assertTrue(recovery.observe((True,'two'),4))
        recovery.observe((True,'three'),5);self.assertFalse(recovery.observe((True,'three'),8))
        self.assertTrue(recovery.observe((True,'three'),34))

    def test_reconnect_only_restarts_tunnel_and_preserves_server_and_guard(self):
        server=Mock();awake=Mock();tunnel=Mock();tunnel.poll.return_value=None
        children={'server':server,'awake':awake,'tunnel':tunnel}
        with patch('service.stop_children') as stop,patch('service.write_runtime'),patch('service.publish'),patch('service.read_record',return_value={}),patch('service.start_tunnel') as start:
            retry=service.recover_tunnel(children,130,100,reconnect=True,reason='manual_restart')
            stop.assert_called_once_with({'tunnel':tunnel});self.assertEqual(retry,103)
            self.assertIs(children['server'],server);self.assertIs(children['awake'],awake)
            service.recover_tunnel(children,retry,103);start.assert_called_once()
        server.send_signal.assert_not_called();awake.send_signal.assert_not_called()

    def test_network_metadata_change_preserves_live_tunnel_instead_of_forcing_a_handshake(self):
        tunnel=Mock(pid=45);tunnel.poll.return_value=None
        children={'tunnel':tunnel,'server':Mock(),'awake':Mock()}
        with patch('service.stop_children') as stop,patch('service.start_tunnel') as start:
            retry=service.recover_tunnel(children,130,100,reconnect=True)
        stop.assert_not_called();start.assert_not_called();self.assertIs(children['tunnel'],tunnel)
        self.assertEqual(retry,130);self.assertEqual(self.events.call_args.args[1],'network_change_preserved')

    def test_dns_recovery_does_not_carry_hours_of_failures_into_first_handshake(self):
        budget=service.RecoveryBudget(initial_delay=30,max_delay=300,max_failures=None)
        for i in range(10):budget.failed(i)
        children={};controller=Mock(pid=123);controller.poll.return_value=1
        with patch('service.write_runtime'),patch('service.publish'),patch('service.read_record',return_value={}),patch('service.start_tunnel',return_value=controller):
            retry=service.recover_tunnel(children,400,100,True,'edge_dns_recovered',budget)
            self.assertEqual(retry,103)
            service.recover_tunnel(children,retry,103,budget=budget)
            self.assertEqual(service.recover_tunnel(children,retry,105,budget=budget),135)

    def test_offline_deadlines_wait_for_network_without_launching_a_connector(self):
        budget=service.RecoveryBudget(initial_delay=30,max_delay=300,max_failures=None)
        children={'server':Mock()};retry=100
        with patch('service.write_runtime'),patch('service.publish') as publish,patch('service.read_record',return_value={}),patch('service.start_tunnel') as start:
            for now in range(100,7300,5):
                retry=service.recover_tunnel(children,retry,now,budget=budget,offline=True)
            start.assert_not_called()
            self.assertEqual(budget.failures,0)
            self.assertEqual(publish.call_args.kwargs['reason'],'network_offline')
            self.assertFalse(publish.call_args.kwargs['edge_dns_ready'])
            publish.side_effect=OSError('diagnostics unavailable')
            retry=service.recover_tunnel(children,retry,retry,budget=budget,offline=True)
            start.assert_not_called()
            service.recover_tunnel(children,retry,retry,budget=budget,offline=False)
            start.assert_called_once()

    def test_reconnect_racing_permanent_exit_preserves_repair_pause(self):
        budget=service.RecoveryBudget(max_failures=None)
        controller=Mock(pid=123);controller.poll.return_value=78
        with patch('service.write_runtime'),patch('service.publish'),patch('service.read_record',return_value={}):
            retry=service.recover_tunnel({'tunnel':controller},0,100,True,'network_changed',budget)
        self.assertTrue(budget.blocked)
        self.assertEqual(retry,float('inf'))

    def test_supervisor_waits_offline_then_recovers_after_dns_and_one_reset(self):
        import contextlib
        import io
        from system_status import read_record
        with tempfile.TemporaryDirectory() as folder,contextlib.ExitStack() as stack:
            root=Path(folder)
            stop=Mock();stop.is_set.return_value=False
            now=[0];launches=[];observed=[]
            ticks=iter([1,6,35,66,300,305,308,309,310,340])
            def tick(_):
                observed.append(read_record(root))
                now[0]=next(ticks,None)
                return now[0] is None
            stop.wait.side_effect=tick
            def launch():
                launches.append(now[0])
                process=Mock(pid=100+len(launches))
                process.poll.return_value=1 if len(launches)<3 else None
                return process
            web=Mock(pid=22);web.poll.return_value=None
            response=Mock()
            response.__enter__=Mock(return_value=io.StringIO(json.dumps({'gateway_port':8766,'authentication_required':True})))
            response.__exit__=Mock(return_value=False)
            fixtures={'STATE':root,'CONFIG':Mock(remote_enabled=True),'threading.Event':Mock(return_value=stop),
                      'signal.signal':Mock(),'os.umask':Mock(),'start_server':Mock(return_value=web),
                      'urlopen':Mock(return_value=response),'time.monotonic':lambda:now[0],
                      'read_battery_state':Mock(return_value={'source':'battery','battery_percent':10}),
                      'server_healthy':Mock(return_value=True),'write_runtime':Mock(),'consume_web_restart':Mock(return_value=False),
                      'network_state':lambda:(now[0]>=305,'fixture'),'edge_dns_available':lambda:now[0]>=305,
                      'start_tunnel':launch,'stop_children':Mock()}
            for name,value in fixtures.items():stack.enter_context(patch('service.'+name,value))
            service.supervise()
            self.assertEqual(launches,[0,308,340])
            self.assertTrue(any(row.get('reason')=='network_offline' for row in observed))
            self.assertTrue(any(row.get('reason')=='edge_dns_recovered' for row in observed))
            fixtures['stop_children'].assert_called_once()
            web.send_signal.assert_not_called()

    def test_dns_and_long_backoff_visible_separately_from_public_readiness(self):
        import system_status
        with tempfile.TemporaryDirectory() as folder,patch('system_status.time.time',return_value=1000):
            system_status.publish(folder,'retrying',retry_at=1300,edge_dns_ready=False,connections=0)
            data=system_status.tunnel_snapshot(folder,now=1000)
            self.assertFalse(data['public_ready'])
            self.assertFalse(data['edge_dns_ready'])
            self.assertEqual(data['retry_in_seconds'],300)
            self.assertIn('Waiting for edge DNS',data['detail'])

    def test_edge_discovery_requires_a_srv_answer(self):
        for output,expected in [('1 2 7844 region.example.\n',True),('',False),('no answer',False)]:
            runner=Mock(return_value=subprocess.CompletedProcess([],0,output))
            self.assertIs(service.edge_dns_available(runner),expected)
        self.assertFalse(service.edge_dns_available(Mock(side_effect=subprocess.TimeoutExpired('dig',2))))

    def test_network_detector_returns_no_network_details(self):
        self.assertIsNone(service.network_state(Mock(return_value=subprocess.CompletedProcess([],0,''))))
        raw='IPv4 network interface information\n en0: flags : Reachable\n address: PRIVATE_IP\nNetwork interfaces: en0\n'
        value=service.network_state(Mock(return_value=subprocess.CompletedProcess([],0,raw)))
        self.assertTrue(value[0]);self.assertEqual(len(value[1]),64);self.assertNotIn('PRIVATE_IP',str(value))
        self.assertIsNone(service.network_state(Mock(side_effect=subprocess.TimeoutExpired('scutil',2))))

    def test_restart_request_is_private_consumed_once_and_does_not_accept_symlinks(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(service,'STATE',Path(directory)):
            service.request_tunnel_restart();path=Path(directory)/'restart-tunnel.request'
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            self.assertTrue(service.consume_tunnel_restart());self.assertFalse(service.consume_tunnel_restart())
            target=Path(directory)/'other';target.write_text('Preserve');path.symlink_to(target)
            with self.assertRaises(RuntimeError):service.request_tunnel_restart()
            self.assertFalse(service.consume_tunnel_restart());self.assertEqual(target.read_text(),'Preserve')

    def test_child_process_cleanup_and_environment_do_not_leak_session_credentials(self):
        with patch.dict("os.environ",{"CF_API_TOKEN":"private-fixture","COMPANION_TOKEN":"private-fixture"}):
            value = service.definition(Path('/test/app'),'/python',Path('/test/user'),'/test/bin/codex')
        self.assertTrue(value['KeepAlive'])
        self.assertFalse(value['AbandonProcessGroup'])
        self.assertEqual(set(value['EnvironmentVariables']),{'HOME','PATH','PYTHONUNBUFFERED'})
        self.assertNotIn('private-fixture',json.dumps(value))
        self.assertEqual(value['Umask'],0o077)

    def test_install_refuses_to_replace_an_unrelated_launchagent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            plist = root / 'existing.plist'
            original=plistlib.dumps({'ProgramArguments':['/unrelated/program']})
            plist.write_bytes(original)
            with patch.object(service,'STATE',root/'state'),patch.object(service,'PLIST',plist),patch.object(service,'launchctl') as launchctl:
                with self.assertRaisesRegex(RuntimeError,'unrelated LaunchAgent'):
                    service.install(background_install_approved=True)
            self.assertEqual(plist.read_bytes(),original)
            launchctl.assert_not_called()


if __name__ == '__main__':
    unittest.main()
