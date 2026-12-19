"""Read-only progress for local Blender frame sequences. Never run project code."""
import json
import os
from pathlib import Path
import re
import shlex
import stat
import time

from read_cache import ReadCache


def render_folder(root, commands):
    """Recognize an active turn monitoring a render under its own workspace."""
    if not root.is_absolute() or root == Path('/') or '..' in root.parts:
        return
    for command in commands:
        if not isinstance(command, str) or 'work/logs/' not in command:
            continue
        try:
            parts = shlex.split(command)
            if len(parts) == 3 and parts[1] in ('-lc', '-c'):
                command = parts[2]
            target = re.match(r'^cd\s+([^;&\n]+?)\s*(?:&&|;)\s*([^\n]+)', command)
            if not target or not re.search(r'\btail\b[^;\n]*work/logs/(?:mechanics|start|\{master,mobile\})(?=\s|;|$)',target[2]):
                continue
            args = shlex.split(target[1])
            if len(args) == 1 and re.fullmatch(r'[\w ./-]+', args[0]):
                folder = root / args[0]
                if folder.is_relative_to(root) and '..' not in folder.parts:
                    return folder
        except ValueError:
            continue


def bounded(path, size, tail=False):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError()
        if tail:
            f.seek(max(0, info.st_size-size))
        return f.read(size).decode('utf-8', 'replace'), info.st_mtime


def sample(folder, started, now):
    # Only known relative files. Reject redirects to another project's logs.
    if folder.resolve() != folder:
        return
    for subdir in ('source','work','work/logs','work/render'):
        if (folder/subdir).resolve() != folder/subdir:
            return
    source, _ = bounded(folder/'source/render.py', 8192)
    limit = re.search(r'(?m)^\s*assert\s+0\s*<=\s*\w+\s*<\s*(\d+)\s*$',source)
    if not limit or not 1 <= (total := int(limit[1])) <= 100000:
        return
    logs = []
    for name in ('start','mechanics'):
        try:
            text, stamp = bounded(folder/'work/logs'/name, 16384, True)
        except FileNotFoundError:
            continue
        if started <= stamp <= now+3 and now-stamp < 86400:
            logs.append((stamp,text))
    if not logs:
        return
    stamp, text = max(logs)
    frames = re.findall(r'(?m)^Frame (\d+) mean [\d.]+$',text)
    failed = re.search(r'Traceback \(most recent call last\)|Low disk headroom|Error: Python:', text)
    if (not frames and not failed) or (frames and int(frames[-1]) >= total):
        return
    count = 0
    with os.scandir(folder/'work/render') as files:
        for i, entry in enumerate(files):
            if i > total+512:
                return
            if (re.fullmatch(r'\d{4,5}\.jpg',entry.name) and int(entry.name[:-4]) < total
                    and entry.name == f'{int(entry.name[:-4]):04d}.jpg' and entry.is_file(follow_symlinks=False)):
                count += 1
    if not count:
        return
    state = ('framesReady' if count == total else 'failed' if failed
             else 'quiet' if now-stamp > 90 or 'Blender quit' in text else 'rendering')
    result = dict(state=state, done=count, total=total, updated=int(stamp*1000))
    times = [int(m)*60+float(s) for m,s in re.findall(r'(?m)^(\d+):(\d+\.\d+)\s+render\s+\| Saved:',text)][-60:]
    if state=='rendering' and len(times)>=12 and times[-1]>times[0]:
        result['seconds'] = round((total-count)*(times[-1]-times[0])/(len(times)-1))
    return result


class RenderTracker:
    def __init__(self):
        self.cache = ReadCache(capacity=24)

    def snapshots(self, state, history, candidates):
        paths = {}
        for key in candidates:
            turn = history.execute('SELECT turn_id,status,started_at,rollout_ordinal FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1',(key,)).fetchone()
            if not turn or turn[1]!='inProgress' or not turn[2]:
                continue
            row = state.execute('SELECT cwd FROM threads WHERE id=? AND archived=0 AND (agent_path IS NULL OR agent_path="/root")',(key,)).fetchone()
            if not row or not isinstance(row[0],str) or not row[0]:
                continue

            def find():
                rows = history.execute("""SELECT substr(item_json,1,4096) FROM
                    (SELECT item_json,item_type FROM thread_items WHERE thread_id=? AND rollout_ordinal>=?
                     ORDER BY rollout_ordinal DESC LIMIT 100) WHERE item_type='commandExecution' """,(key,turn[3]))
                commands = []
                for (raw,) in rows:
                    if not raw or 'work/logs/' not in raw:
                        continue
                    try:
                        item = json.loads(raw)
                        if isinstance(item,dict) and item.get('cwd')==row[0]:
                            commands.append(item.get('command'))
                    except ValueError:
                        continue
                return render_folder(Path(row[0]),commands)

            folder = self.cache.get(('folder',key,turn[0]),find,ttl=15)
            if folder:
                paths.setdefault(folder,[]).append((key,turn[0],turn[2]))
        result = {}
        for folder, matches in paths.items():
            if len(matches)!=1:
                continue
            key, turn_id, started = matches[0]
            try:
                progress = self.cache.get(('frames',folder,turn_id),lambda:sample(folder,started,time.time()),ttl=3)
                if progress:
                    result[key] = dict(progress,turn_id=turn_id)
            except (OSError,RuntimeError,ValueError,TypeError,OverflowError):
                continue
        return result
