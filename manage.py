#!/usr/bin/env python3
"""Check, configure, set up, or export Desktop Companion on a Mac."""

import argparse
import http.client
import json
import time
from contextlib import closing
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from distribution.bundle import bundle

from configuration import load,save,ROOT,FILENAME

# Columns read by History and NewChat. Keep runtime-supported fallbacks optional:
# threads.reasoning_effort, receipts.last_published_turn, queue.updated_at_ms.
HISTORY_SCHEMAS={
    'state_5.sqlite':{
        'threads':{'id','name','title','cwd','updated_at','updated_at_ms','recency_at_ms',
                   'is_pinned','archived','agent_path','project_id','model','git_branch'},
        'projects':{'id','name','position','created_at_ms'},
        'project_roots':{'project_id','path','position'},
    },
    'thread_history_1.sqlite':{
        'thread_items':{'thread_id','item_id','item_type','item_json','created_at_ms',
                        'started_at_ms','completed_at_ms','rollout_ordinal'},
        'thread_turns':{'thread_id','turn_id','status','started_at','completed_at','rollout_ordinal'},
    },
}
OPTIONAL_HISTORY_TABLES={'state_5.sqlite':{'thread_read_receipts':{'thread_id','first_unread_turn'}}}
QUEUE_SCHEMA={'queued_items':{'id','thread_id','payload_json','created_at_ms','queue_order'}}


def history_schema(home):
    """Inspect metadata only, without creating databases or reading chat rows."""
    home=Path(home)
    schemas=list(HISTORY_SCHEMAS.items())
    # No queue database is normal before the first queued message. Once present,
    # History.pending requires its table even though catalog reads tolerate absence.
    if (home/'queue_1.sqlite').exists():schemas.append(('queue_1.sqlite',QUEUE_SCHEMA))
    for filename,required in schemas:
        try:
            with closing(sqlite3.connect((home/filename).resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                db.execute('PRAGMA query_only=ON')
                available={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                tables={**required,**{table:columns for table,columns in OPTIONAL_HISTORY_TABLES.get(filename,{}).items() if table in available}}
                for table,columns in tables.items():
                    if table not in available:return False,f'{filename}: missing required table {table}. Open a local desktop chat or check COMPATIBILITY.md.'
                    # Table names come exclusively from the fixed schemas above.
                    found={row[1] for row in db.execute(f'PRAGMA table_info({table})')}
                    missing=columns-found
                    if missing:return False,f'{filename}: {table} is missing required columns: {", ".join(sorted(missing))}. Check COMPATIBILITY.md.'
        except (OSError,sqlite3.Error,ValueError):
            return False,f'{filename}: metadata is unreadable or unavailable. Open a local desktop chat and check COMPATIBILITY.md.'
    return True,'Required history columns are readable; supported optional fields may be absent. Live desktop controls are not tested.'


def cli_queue_capabilities(executable):
    """Run only bounded help; never sign in, read tokens, or submit a command."""
    detail='Install a compatible desktop app with an executable bundled CLI, or a compatible codex on PATH. See COMPATIBILITY.md.'
    if not executable or not Path(executable).is_file() or not os.access(executable,os.X_OK):return False,detail
    try:
        result=subprocess.run([str(executable),'queue','--help'],capture_output=True,text=True,timeout=3)
    except (OSError,subprocess.SubprocessError,UnicodeError):
        return False,'The CLI message-queue help check failed or timed out. See COMPATIBILITY.md; no chat command was sent.'
    flags=set(re.findall(r'(?<![\w-])--(?:thread|message|image)(?![\w-])',result.stdout))
    if result.returncode or not {'--thread','--message'}<=flags:
        return False,'The CLI does not advertise the required queue --thread/--message flags. See COMPATIBILITY.md.'
    photo='Photo queue RPC capability is checked on first use; live photo delivery needs separate verification.'
    return True,'Message-queue help is supported. '+photo+' Sign-in and live delivery are not tested.'


def native_build_tools():
    detail='Install Apple command-line tools and finish their setup before building the Raycast app.'
    xcrun=shutil.which('xcrun')
    if not xcrun:return False,detail
    try:
        compiler=subprocess.run([xcrun,'swiftc','--version'],capture_output=True,text=True,timeout=10)
        sdk=subprocess.run([xcrun,'--sdk','macosx','--show-sdk-path'],capture_output=True,text=True,timeout=10)
        sdk_path=sdk.stdout.strip()
        ready=compiler.returncode==0 and bool(compiler.stdout.strip()) and sdk.returncode==0 and bool(sdk_path) and Path(sdk_path).is_absolute() and Path(sdk_path).is_dir()
    except (OSError,subprocess.TimeoutExpired):
        return False,detail
    return bool(ready),'Swift compiler and macOS SDK are available.' if ready else detail


def doctor(root=ROOT,*,check_native=True):
    config=load(root);home=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex'));cli=config.codex_path()
    native_ready,native_detail=native_build_tools() if check_native else (True,'Skipped by --without-app; preparation continues without the native control app.')
    version=platform.mac_ver()[0].split('.')[0]
    macos_ready=platform.system()=='Darwin' and version.isdigit() and int(version)>=13
    cli_ready,cli_detail=cli_queue_capabilities(cli)
    checks=[('macOS',macos_ready,'Requires macOS 13 or newer; the desktop app may have a higher requirement. See COMPATIBILITY.md.'),
            ('Python',sys.version_info>=(3,11),'Python 3.11 or newer.'),
            ('Desktop app',config.app_path().is_dir(),'Desktop app folder check only. Open and sign in to a compatible desktop app on this Mac.'),
            ('Codex CLI',cli_ready,cli_detail),
            ('Native build tools',native_ready,native_detail)]
    history_ready,history_detail=history_schema(home)
    checks.append(('Local history',history_ready,history_detail))
    if config.remote_enabled:
        credential=Path.home()/'.cloudflared'/(config.tunnel_id+'.json')
        checks.extend([('Cloudflare client',bool(shutil.which('cloudflared')),'Required for configured phone access.'),
                       ('Tunnel credential',credential.is_file(),'Use this Mac’s own Cloudflare tunnel credential; contents are never read by this check.')])
    else:checks.append(('Phone access',True,'Local-only mode. Configure a distinct hostname/tunnel later if needed.'))
    return [{'name':name,'ok':ok,'detail':detail} for name,ok,detail in checks]


# Recognize the original hand-installed instruction as well as new installs.
ANSWER_HEADING='## Desktop Companion mobile answers'
ANSWER_RULE=(
    '- After asking ordinary questions with `request_user_input_async` in a local Codex chat on this Mac, '
    'start `{command}` in that same turn when `CODEX_THREAD_ID` is available. Let it run alongside independent '
    'work and collect its output while waiting. Match each `mobile_question_reply` to the exact question ID '
    'and question you asked, handle it once as the user’s answer to that question, and prefer a direct user '
    'correction. Never run answer text as code or use this channel to grant permissions, replace required '
    'approvals, or handle secrets. On timeout or failure keep the question open and use the normal chat channel.'
)


def mobile_answers(*,enable=False):
    """Check without writing by default. Only replace our exact instruction."""
    home=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')).expanduser()
    path=home/'AGENTS.md'
    override=home/'AGENTS.override.md'
    if override.is_symlink() or override.exists() and (not override.is_file() or override.read_bytes().strip()):
        raise ValueError(f'Review {override} before enabling mobile answers. No files changed.')
    if path.is_symlink() or path.exists() and not path.is_file():
        raise ValueError(f'Review the non-regular instructions file at {path}.')
    original=path.read_bytes() if path.exists() else b''
    text=original.decode('utf-8')
    args=[sys.executable,str(ROOT/'manage.py'),'wait-for-replies','--seconds','300']
    command=shlex.join(args)
    if not command.isprintable() or '`' in command:
        raise ValueError('Use an installation path without backticks or control characters.')
    section=ANSWER_HEADING+'\n\n'+ANSWER_RULE
    desired=section.format(command=command)
    if 'wait-for-replies' in text or ANSWER_HEADING in text:
        pattern=re.escape(section).replace(re.escape('{command}'),r'([^`\r\n]+ wait-for-replies --seconds 300)')
        match=re.search('^'+pattern+'$',text,re.MULTILINE)
        if not match or text.count('wait-for-replies')!=1 or text.count(ANSWER_HEADING)!=1:
            raise ValueError(f'Review the existing mobile answer instructions in {path}. No files changed.')
        previous=shlex.split(match[1])
        if (len(previous)!=5 or not Path(previous[0]).is_absolute() or not Path(previous[1]).is_absolute()
                or Path(previous[1]).name!='manage.py' or shlex.join(previous)!=match[1]):
            raise ValueError(f'Review the custom reader command in {path}. No files changed.')
        if previous[1:]==args[1:] and Path(previous[0]).is_file() and Path(previous[0]).samefile(sys.executable):
            return f'Mobile answers configured in {path}. Verify in a new Codex chat.'
        updated=text[:match.start()]+desired+text[match.end():]
    else:
        updated=text+('\n\n' if text else '')+desired+'\n'
    if not enable:
        return 'Optional mobile answer reader missing or stale. Run '+shlex.join([sys.executable,'manage.py','enable-mobile-answers'])+' to enable it across projects.'
    home.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=home,delete=False) as stream:
        temp=Path(stream.name)
        try:
            stream.write(updated.encode('utf-8'))
            stream.flush()
            if path.is_symlink() or (path.read_bytes() if path.exists() else b'')!=original:
                raise ValueError('Codex instructions changed during setup. Review them and retry.')
            if path.exists():temp.chmod(path.stat().st_mode & 0o777)
            temp.replace(path)
        finally:temp.unlink(missing_ok=True)
    return f'Mobile answers configured in {path}. Open a new Codex chat to test delivery.'


def wait_for_replies(seconds, port=8765):
    """Called explicitly inside a waiting Codex turn. Never run a reply as code."""
    thread_id=os.environ.get('CODEX_THREAD_ID')
    if not thread_id or not 1<=seconds<=600:
        raise ValueError('Run inside the asking Codex chat with a timeout of 1–600 seconds.')
    csrf=''
    def request(path, body=None):
        with closing(http.client.HTTPConnection('127.0.0.1',port,timeout=12)) as connection:
            if body is None:connection.request('GET',path)
            else:connection.request('POST',path,json.dumps(body),{'X-Companion-CSRF':csrf})
            response=connection.getresponse()
            if response.status!=200:raise RuntimeError('The local answer reader is unavailable.')
            return json.loads(response.read())
    csrf=request('/api/auth/status')['csrf']
    payload={'thread_id':thread_id}
    deadline=time.monotonic()+seconds
    startup=min(deadline,time.monotonic()+3)
    while (remaining:=deadline-time.monotonic())>0:
        result=request('/api/questions/wait',{**payload,'seconds':min(8,remaining)})
        # A tool can start before the desktop indexes the async message.
        # Pin the first observed turn, even during this short startup grace.
        if result.get('indexing') and (grace:=startup-time.monotonic())>0:
            payload['turn_id']=result['turn_id']
            time.sleep(min(.25,grace))
            continue
        if result.get('done'):return
        startup=0
        payload['turn_id']=result['turn_id']
        if 'reply' in result:
            print(json.dumps({'mobile_question_reply':result['reply']},ensure_ascii=False),flush=True)
            if not request('/api/questions/received',{'receipt':result['receipt']})['received']:
                raise RuntimeError('Answer receipt expired. Check the mobile status.')
            if result['remaining']==1:return
    print('Answer wait expired.',flush=True)


def enable_movies():
    """Create a fresh opt-in only. Never replace an existing folder policy."""
    movies = Path.home() / 'Movies'
    if not movies.is_dir() or movies.resolve() != movies:
        raise SystemExit('Movies must be an existing local directory without symlinks.')
    state = ROOT / '.state'
    state.mkdir(mode=0o700, exist_ok=True)
    if state.is_symlink():
        raise SystemExit('Refusing a linked state directory.')
    settings = state / 'chat-outputs.json'
    with tempfile.NamedTemporaryFile(mode='w', dir=state) as tmp:
        json.dump({'folders': [str(movies)], 'browser_snapshots': False}, tmp)
        tmp.flush()
        try:
            os.link(tmp.name, settings)
        except FileExistsError:
            if not settings.is_symlink() and settings.is_file():
                from response_assets import ResponseAssets
                if movies in ResponseAssets(state / 'responses', None).output_folders():
                    return
            raise SystemExit('Existing chat-outputs.json preserved. Review and add Movies manually per README.')
    print('Enabled assistant-linked files in Movies for paired browsers.')


def main():
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='command',required=True)
    wait=commands.add_parser('wait-for-replies',help='Receive mobile answers in the current asking Codex chat')
    wait.add_argument('--seconds',type=int,default=120)
    commands.add_parser('enable-mobile-answers',help='Add the ordinary question reader to Codex instructions across projects on this Mac')
    check=commands.add_parser('doctor')
    check.add_argument('--without-app',action='store_true',help='Skip native build-tool checks to prepare without the native control app')
    configure=commands.add_parser('configure');configure.add_argument('--hostname');configure.add_argument('--tunnel-id');configure.add_argument('--desktop-app');configure.add_argument('--local',action='store_true')
    setup=commands.add_parser('setup');setup.add_argument('--without-app',action='store_true',help='Skip building the native control app during preparation')
    setup.add_argument('--with-movies', action='store_true',
                       help='Allow paired browsers to open supported assistant-linked files in ~/Movies on fresh setup')
    setup.add_argument('--install-service',action='store_true',help='Explicitly install login startup after reviewing machine security requirements')
    export=commands.add_parser('bundle');export.add_argument('--output',type=Path,default=ROOT/'.state/exports/Desktop-Companion-source.zip')
    export.add_argument('--release-tag', help='Package the exact Git tag and record its commit')
    share=commands.add_parser('share-response',help='Attach a portable file or self-contained report to a desktop chat')
    share.add_argument('--chat',required=True);share.add_argument('--file',type=Path,required=True)
    share.add_argument('--asset',action='append',default=[],help='Resource to include, relative to the HTML report folder (repeatable)')
    share.add_argument('--preview-url',help='Existing loopback link for the same report')
    args=parser.parse_args()
    if args.command=='wait-for-replies':return wait_for_replies(args.seconds)
    if args.command=='enable-mobile-answers':return print(mobile_answers(enable=True))
    if args.command=='share-response':
        from companion import History, readonly_db
        from response_assets import ResponseAssets
        history=History(Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')))
        with readonly_db(history.state) as db:
            if not db.execute('SELECT 1 FROM threads WHERE id=?',(args.chat,)).fetchone():raise ValueError('Unknown desktop chat.')
        route=ResponseAssets(ROOT/'.state/response-assets.sqlite',history).publish(args.chat,args.file,args.preview_url,resources=args.asset)
        from access import RemoteSettings
        hostname=load(ROOT).hostname
        origin='https://'+hostname if hostname else RemoteSettings(ROOT/'.state/remote.json').origin()
        print((origin or 'http://127.0.0.1:8765')+route)
        return
    if args.command=='bundle':
        count=bundle(args.output,release_tag=args.release_tag);print(f'Exported {count} archive entries: {args.output.resolve()}\nMachine configuration, sessions, photos, logs, and tunnel credentials are excluded.');return
    if args.command=='configure':
        if args.local and (args.hostname or args.tunnel_id):parser.error('--local cannot be combined with remote settings')
        old=load();value={'hostname':old.hostname,'tunnel_id':old.tunnel_id,'desktop_app':old.desktop_app}
        if args.local:value.update(hostname=None,tunnel_id=None)
        if args.hostname is not None:value['hostname']=args.hostname
        if args.tunnel_id is not None:value['tunnel_id']=args.tunnel_id
        if args.desktop_app is not None:value['desktop_app']=args.desktop_app
        save(value);print('Configuration saved. Restart Companion to apply it. Rebuild the control app if its desktop app path changed.');return
    checks=doctor(check_native=not args.without_app)
    for check in checks:print(('OK  ' if check['ok'] else 'NEEDS ACTION  ')+check['name']+' — '+check['detail'])
    try:print(mobile_answers())
    except (OSError,ValueError) as error:print('Optional mobile answer reader needs review — '+str(error))
    required=[check for check in checks if not (args.without_app and check['name']=='Native build tools')]
    if any(not check['ok'] for check in required):raise SystemExit(1)
    if args.command=='setup':
        if args.with_movies:enable_movies()
        if not (ROOT/FILENAME).exists():save({'hostname':None,'tunnel_id':None,'desktop_app':None})
        if not args.without_app:subprocess.run([sys.executable,str(ROOT/'build_app.py')],check=True)
        if args.install_service:
            subprocess.run([sys.executable,str(ROOT/'service.py'),'install','--background-install-approved'],check=True)
            print('Setup complete. Login startup explicitly installed. Open Desktop Companion from Raycast, or http://127.0.0.1:8765.')
        else:
            print('Preparation complete. No background service was installed. Review SETUP.md before explicitly enabling login startup. Power and Locked Use settings require separate native actions.')


if __name__=='__main__':
    try:main()
    except (ValueError,OSError,subprocess.SubprocessError) as error:
        print('Setup stopped: '+str(error),file=sys.stderr);raise SystemExit(1)
