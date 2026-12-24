#!/usr/bin/env python3
"""Private, local process interface used by the native Mac control app."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from urllib.request import urlopen

from access import AccessStore, RemoteSettings
from remote_access import public_status
import service
from system_status import tunnel_snapshot
from power import read_power_state,read_guard,should_keep_awake
from computer_use import computer_use_snapshot, update_locked_use


ROOT = Path(__file__).resolve().parent


def local_json(path):
    try:
        with urlopen("http://127.0.0.1:8765"+path,timeout=2) as response:
            return json.load(response)
    except (OSError,ValueError):
        return None


def component(identifier,title,state,detail,icon,action=None,action_title=None):
    return {"id":identifier,"title":title,"state":state,"detail":detail,"icon":icon,"action":action,"action_title":action_title}


def gateway_health(port):
    if type(port) is not int or not 1<=port<=65535:return False
    try:
        with urlopen(f'http://127.0.0.1:{port}/healthz',timeout=1) as response:value=json.load(response)
        return value.get('authentication_required') is True and value.get('gateway_version')==1
    except (OSError,ValueError):return False


def history_readable():
    from contextlib import closing
    home=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex'))
    try:
        for filename,table in [('state_5.sqlite','threads'),('thread_history_1.sqlite','thread_items')]:
            with closing(sqlite3.connect((home/filename).resolve().as_uri()+'?mode=ro',uri=True)) as db:db.execute('SELECT 1 FROM '+table+' LIMIT 0')
        return True
    except (OSError,sqlite3.Error):return False


def history_detail(ready, server, root):
    if not ready:
        return 'Open ChatGPT and check that local history is available.'
    parts=['Local chat and message stores are readable.']
    reads=(server or {}).get('inbox_reads')
    if isinstance(reads,dict) and all(type(reads.get(key)) is int for key in ('last_ms','max_ms','count','failed')):
        parts.append(f"Mac inbox reads · last {reads['last_ms']} ms · slowest {reads['max_ms']} ms · {reads['failed']} of {reads['count']} failed.")
    try:
        parts.append(f'{shutil.disk_usage(root).free/2**30:.1f} GiB free on the Companion volume.')
    except OSError:
        pass
    return ' '.join(parts)


def desktop_component(running, server):
    listener = (server or {}).get('desktop_listener')
    if not running:
        state,detail = 'stopped','Open ChatGPT to process chat instructions.'
    elif listener in ('native','shared'):
        state,detail = 'ready','ChatGPT accepted a live connection. Each conversation checks its own controls.'
    elif listener == 'unavailable':
        state,detail = 'warning','ChatGPT is running but live controls are unavailable. Check the queue for follow-ups. Use the Mac for immediate actions.'
    else:
        state,detail = 'unknown','The app is running. Its live connection has not been checked.'
    return component('desktop','ChatGPT & live controls',state,detail,'bubble.left.and.bubble.right','open_desktop','Open app')


def inbox_component(server, reachable):
    checks = {
        'ready': ('ready', 'A paired browser displayed the live inbox within the last minute.'),
        'opening': ('opening', 'A paired browser opened Companion. Waiting for the live inbox to appear.'),
        'idle': ('idle', 'No recent inbox confirmation. Open Companion on your phone to check.'),
        'failed': ('warning', 'A paired browser could not refresh the chat list. Check the phone connection and tap Try again.'),
        'outdated': ('warning', 'A paired browser requested an older app version. Reload the page if it does not update automatically.'),
        'stalled': ('warning', 'A paired browser started loading over 20 seconds ago without confirming the inbox. Check the connection and tap Reload page.'),
    }
    state,detail = checks.get((server or {}).get('phone_inbox'), ('unknown', 'Inbox confirmation is unavailable.'))
    if not reachable:
        state,detail = 'unknown','Restore public phone access before checking the inbox.'
    return component('inbox','Paired inbox',state,detail,'tray.full','open_phone','Manage access')


def read_snapshot(root=ROOT):
    loaded = service.launchctl("print",service.TARGET,check=False)
    running = bool(loaded.returncode == 0 and re.search(r"^\s*state = running\s*$",loaded.stdout,re.M))
    # Readiness must not enumerate active chats or wait for their owner IPC.
    server = local_json("/api/ready")
    gateway = local_json("/api/remote/status")
    origin = RemoteSettings(root/".state"/"remote.json").origin()
    tunnel=tunnel_snapshot(root/'.state',configured=service.CONFIG.remote_enabled)
    phone_ready = False
    if tunnel.get('phase')!='unknown':phone_ready=tunnel['public_ready']
    elif gateway and origin:
        try:
            phone_ready = public_status(origin) == 401
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            pass
    desktop = service.desktop_app_running()
    power = read_power_state()
    plugged_in = power["source"] == "adapter"
    server_ready = bool(server and server.get("phone_setup_available") and server.get("mode") == "local_preview")
    queue_ready = bool(server_ready and server.get("control",{}).get("available"))
    gateway_ready=bool(gateway and gateway_health(gateway.get('gateway_port')))
    network=service.network_state()
    history_ready=history_readable()
    supervisor = re.search(r"^\s*pid = (\d+)\s*$",loaded.stdout,re.M)
    guard = read_guard(supervisor[1]) if running and supervisor else {"running":False,"battery_covered":False}
    awake = guard["battery_covered"]
    power["idle_guard_active"]=awake
    mode = power.get("idle_policy", "cutoff")
    desired = should_keep_awake(power)
    awake_ready = running and (awake if desired else not guard["running"])
    if not awake_ready:
        awake_detail = "Waiting for the background service to apply the idle sleep preference."
    elif mode == "off":
        awake_detail = "Keep awake is off. Normal idle sleep is allowed."
    elif mode == "always":
        awake_detail = "Idle sleep is blocked on battery and charger power, including below 20%."
    elif desired:
        awake_detail = "Idle sleep is blocked until the battery drops below 20% while unplugged."
    else:
        awake_detail = "Idle sleep is allowed while the battery is below 20% or power cannot be read."
    cutoff = power.get("low_battery_cutoff_percent")
    if mode == "off" and cutoff is None and power["closed_lid_enabled"] is False:
        lid_state, lid_detail = "disabled", "Normal lid-close sleep is enabled."
    elif cutoff == {"always": 0, "cutoff": 20}.get(mode, -1) and power["closed_lid_enabled"] is desired:
        lid_state = "ready"
        lid_detail = ("Closed-lid mode stays on below 20%." if mode == "always" else
                      "Closed-lid mode pauses below 20% on battery or when power cannot be read.")
    else:
        lid_state, lid_detail = "warning", "Closed-lid mode is off or differs from the idle policy. Check Unattended mode."
    background_action = "restart" if loaded.returncode == 0 else "start"
    components = [
        component("background","Automatic recovery","ready" if running else "stopped","Starts at login and repairs stopped services." if running else "Start the system to enable recovery.","arrow.triangle.2.circlepath",background_action,"Restart" if running else "Start"),
        component("server","Desktop service","ready" if server_ready else "stopped","Your conversation dashboard is available." if server_ready else "The dashboard is not responding.","desktopcomputer","restart_web" if running else "start","Restart service" if running else "Start system"),
        component("phone","Public phone access","ready" if phone_ready else "warning" if running else "stopped","Protected HTTPS is reachable. Check Paired inbox for actual page loads." if phone_ready else tunnel['detail'],"iphone.radiowaves.left.and.right","restart_tunnel","Reconnect tunnel"),
        desktop_component(desktop,server),
        component("queue","Instruction delivery","ready" if queue_ready else "warning","Ready to queue follow-ups for existing chats." if queue_ready else "Start the desktop service and check ChatGPT.","text.bubble","open_dashboard","Open conversations"),
        component("awake","Keep Mac awake","ready" if awake_ready else "warning" if running else "stopped",awake_detail,"battery.100","restart","Restart guard"),
        component("lid","Closed-lid mode",lid_state,lid_detail,"laptopcomputer","open_power","Manage power"),
        component('gateway','Protected phone gateway','ready' if gateway_ready else 'stopped','Authentication gateway is responding on this Mac.' if gateway_ready else 'The separate authentication gateway is not responding.','lock.shield','restart_web' if running else 'start','Restart service' if running else 'Start system'),
        component('tunnel','Cloudflare tunnel',tunnel['state'],tunnel['detail']+((' '+str(tunnel['connections'])+' edge connections.') if tunnel.get('connections') else ''),'network','restart_tunnel','Reconnect tunnel'),
        component('cloudflare','Cloudflare edge','ready' if not tunnel['stale'] and tunnel.get('public_http_status',0)>=100 else 'warning','Cloudflare is answering HTTPS. The connection back to this Mac is checked separately.' if not tunnel['stale'] and tunnel.get('public_http_status',0)>=100 else 'No fresh HTTPS response from Cloudflare. Check the Mac’s network connection.','cloud'),
        component('network','Mac network','ready' if network and network[0] else 'warning','A network interface is available. Cloudflare reachability is checked separately.' if network and network[0] else 'Waiting for macOS to join a saved network. Reconnection runs automatically.','wifi','open_network','Wi-Fi settings'),
        component('history','Conversation history','ready' if history_ready else 'warning',history_detail(history_ready,server,root),'clock.arrow.circlepath','open_desktop','Open app'),
    ]
    access_error = None
    try:
        store = AccessStore(root/".state"/"access.sqlite")
        devices,history,policy = store.devices(include_history=True),store.pairing_history(),store.policy()
    except (sqlite3.Error,OSError):
        devices,history,policy = [],[],None
        access_error = "Access records could not be read. Restart the system and try again."
    components.append(component('access','Pairing & browser access','warning' if access_error else 'ready',access_error or 'Private pairing and browser-access records are available.','key','open_phone','Manage access'))
    inbox=inbox_component(server,phone_ready and server_ready)
    components.append(inbox)
    issues=[item for item in components if item['state'] in ('warning','stopped','unknown')]
    if issues:
        summary={'state':'warning','title':'1 component needs attention' if len(issues)==1 else str(len(issues))+' components need attention',
                 'detail':inbox['detail'] if inbox in issues else 'Open a component for recovery. Phone access and inbox loads are checked separately.'}
    elif inbox['state']!='ready':
        summary={'state':inbox['state'],'title':'Checking the paired inbox' if inbox['state']=='opening' else 'Paired inbox unconfirmed','detail':inbox['detail']}
    else:
        summary={'state':'ready','title':'Configured components are ready','detail':inbox['detail']}
    return {"components":components,"devices":devices,"pairing_history":history,"access_error":access_error,"access_policy":policy,
            'summary':summary,'tunnel':tunnel,
            "phone_url":origin or ('https://'+service.HOSTNAME if service.HOSTNAME else ''),"dashboard_url":"http://127.0.0.1:8765",
            "can_pair":phone_ready and server_ready and not access_error,"running":running,"plugged_in":plugged_in,"power":power,"computer_use":computer_use_snapshot(root/'.state'/'computer-use-check.json'),"checked_at":time.time()}


def perform(action,identifier=None,root=ROOT,days=None):
    if action == "status":
        return {"ok":True,"snapshot":read_snapshot(root)}
    if action == 'update_locked_use':
        return update_locked_use()
    if action=='restart_tunnel':
        if not service.CONFIG.remote_enabled:raise RuntimeError('Phone access has not been configured on this Mac.')
        if service.launchctl('print',service.TARGET,check=False).returncode:raise RuntimeError('Start the background service first.')
        service.request_tunnel_restart()
        return {'ok':True,'message':'Reconnecting the phone tunnel. Chats and the local dashboard keep running.'}
    if action=='restart_web':
        if service.launchctl('print',service.TARGET,check=False).returncode:raise RuntimeError('Start the background service first.')
        service.request_web_restart()
        return {'ok':True,'message':'Restarting the dashboard and gateway. The tunnel, desktop app, and awake guard keep running.'}
    if action in ("start","restart"):
        loaded = service.launchctl("print",service.TARGET,check=False)
        if loaded.returncode != 0:
            if service.PLIST.exists():
                service.launchctl("enable",service.TARGET)
                service.launchctl("bootstrap",f"gui/{os.getuid()}",str(service.PLIST))
            else:
                return {"ok":False,"message":"Background service is not installed. Review SETUP.md and explicitly enable approved login startup; this button does not install it."}
        else:
            service.launchctl("kickstart","-k",service.TARGET)
        return {"ok":True,"message":"Starting your system. The connection will recover automatically."}
    if action == "stop":
        if service.launchctl("print",service.TARGET,check=False).returncode == 0:
            service.launchctl("bootout",service.TARGET)
        return {"ok":True,"message":"System stopped. It will start again at your next login."}
    store = AccessStore(root/".state"/"access.sqlite")
    if action == "set_session_default":
        store.set_default_days(days)
        return {"ok":True,"message":"Default browser duration saved. Existing browser expiry dates are unchanged."}
    if action == "pair":
        server = local_json("/api/remote/status")
        origin = RemoteSettings(root/".state"/"remote.json").origin()
        if not server or not origin or public_status(origin) != 401:
            raise RuntimeError("Start the system and wait for Phone connection to become ready, then create a code.")
        return {"ok":True,"pairing":store.create_pairing(),"message":"Enter this code on your phone. It works once and expires in five minutes."}
    if not identifier or not re.fullmatch(r"[a-f0-9]{24}",identifier):
        raise ValueError("Select a valid access record.")
    if action == "set_session_expiry":
        store.set_device_expiry(identifier,days)
        return {"ok":True,"message":"Browser expiry updated. Refresh that browser before its previous expiry to receive an extension."}
    if action == "revoke":
        store.revoke(identifier)
        return {"ok":True,"message":"Browser access revoked. Pair again to reconnect it."}
    if action == "cancel_code":
        store.cancel_pairing(identifier)
        return {"ok":True,"message":"Pairing code cancelled."}
    raise ValueError("Unknown control action.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["status","start","restart","restart_web","restart_tunnel","stop","pair","revoke","cancel_code","update_locked_use","set_session_default","set_session_expiry"])
    parser.add_argument("--id")
    parser.add_argument("--days",type=int,help="Browser duration in days; 0 means Never expires.")
    args = parser.parse_args()
    try:
        value = perform(args.action,args.id,days=args.days)
    except ValueError as error:
        value = {"ok":False,"message":str(error) if args.action in ('set_session_default','set_session_expiry') else "The action could not complete. Check the component status and try again."}
    except RuntimeError as error:
        # This action raises only our fixed, user-facing installer diagnostics.
        value = {"ok":False,"message":str(error) if args.action == 'update_locked_use' else "The action could not complete. Check the component status and try again."}
    except (OSError,sqlite3.Error,subprocess.SubprocessError):
        value = {"ok":False,"message":"The action could not complete. Check the component status and try again."}
    print(json.dumps(value))


if __name__ == "__main__":
    main()
