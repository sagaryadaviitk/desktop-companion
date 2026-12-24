"""Read a small, non-secret power snapshot using macOS system utilities."""

from pathlib import Path
import plistlib
import re
import subprocess
import time
from xml.parsers.expat import ExpatError

from read_cache import ReadCache


IDLE_POLICY = Path.home() / "Library/Application Support/Desktop Companion/idle-sleep-policy"
AWAKE_COMMAND = ["/usr/bin/caffeinate", "-is"]
_power_cache = ReadCache(capacity=2)


def read_idle_policy():
    """The native app saves this preference only after Apply succeeds."""
    try:
        mode = IDLE_POLICY.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return "cutoff"
    return mode if mode in ("off", "always") else "cutoff"


def should_keep_awake(state):
    mode = state.get("idle_policy")
    if mode in ("off", "always"):
        return mode == "always"
    percent = state.get("battery_percent")
    return state.get("source") == "adapter" or (
        state.get("source") == "battery" and type(percent) is int and 20 <= percent <= 100)


def managed_cutoff(path=None, now=None):
    """20 for the original cutoff, 0 for verified always-on, None if unverified."""
    path = path or Path("/var/run/me.sagaryadav.desktop-companion.power.status")
    try:
        metadata = path.lstat()
        if not path.is_file() or path.is_symlink() or metadata.st_uid != 0 or metadata.st_mode & 0o022:
            return None
        stamp, target, *flags = path.read_text().split()
        age = (time.time() if now is None else now) - int(stamp)
        if target in ("0", "1") and 0 <= age <= 45:
            if not flags:
                return 20
            if flags == ["always"] and target == "1":
                return 0
    except (OSError, ValueError):
        pass
    return None


def read_battery_state(runner=None, *, for_guard=False):
    runner = runner or subprocess.run
    state = {"idle_policy": read_idle_policy(), "source": "unknown", "battery_percent": None, "charging": None}
    # Always re-read the saved preference. Only the cutoff needs telemetry.
    if for_guard and state["idle_policy"] in ("off", "always"):
        return state
    try:
        result = runner(["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True, timeout=3)
        if result.returncode == 0 and isinstance(result.stdout, str):
            header = result.stdout.splitlines()[0] if result.stdout else ""
            if header == "Now drawing from 'AC Power'": state["source"] = "adapter"
            elif header == "Now drawing from 'Battery Power'": state["source"] = "battery"
            percent = re.search(r"\b([0-9]{1,3})%;", result.stdout)
            if percent and 0 <= int(percent[1]) <= 100: state["battery_percent"] = int(percent[1])
            charge = re.search(r"\b[0-9]{1,3}%;\s*([^;\r\n]+)", result.stdout)
            if charge:
                status = charge[1].strip().lower()
                if status in ('charging', 'finishing charge'): state['charging'] = True
                elif status in ('discharging', 'charged', 'not charging', 'ac attached'): state['charging'] = False
    except (OSError, subprocess.SubprocessError):
        pass
    return state


def read_power_state(runner=None, *, summary=False):
    runner = runner or subprocess.run
    state = {"source":"unknown","battery_percent":None,"charging":None,"lid_closed":None,
             "closed_lid_enabled":None,"checked_at":time.time()}
    state.update(read_battery_state(runner))
    state["low_battery_cutoff_percent"] = managed_cutoff()
    try:
        result=runner(["/usr/sbin/ioreg","-a","-r","-c","IOPMrootDomain","-d","1"],capture_output=True,timeout=3)
        if result.returncode == 0:
            rows=plistlib.loads(result.stdout)
            if isinstance(rows,list) and rows and isinstance(rows[0],dict):
                for source,target in [("AppleClamshellState","lid_closed"),("SleepDisabled","closed_lid_enabled")]:
                    value=rows[0].get(source)
                    if type(value) is bool:state[target]=value
    except (OSError,ValueError,TypeError,ExpatError,subprocess.SubprocessError):
        pass
    if summary:
        return state
    state.update(lock_immediate=None,display_sleep_battery_minutes=None,display_sleep_adapter_minutes=None)
    try:
        result=runner(["/usr/sbin/sysadminctl","-screenLock","status"],capture_output=True,text=True,timeout=3)
        output=(result.stdout or "")+"\n"+(result.stderr or "")
        if result.returncode == 0:
            match=re.search(r"screenLock delay is ([^\r\n]+)",output)
            if match:state["lock_immediate"]=match[1].strip()=="immediate"
    except (OSError,subprocess.SubprocessError):
        pass
    try:
        result=runner(["/usr/bin/pmset","-g","custom"],capture_output=True,text=True,timeout=3)
        if result.returncode == 0:
            section=None
            for line in (result.stdout or "").splitlines():
                if line.strip()=="Battery Power:":section="display_sleep_battery_minutes"
                elif line.strip()=="AC Power:":section="display_sleep_adapter_minutes"
                elif line.strip().endswith(":"):section=None
                match=re.fullmatch(r"\s*displaysleep\s+([0-9]+)\s*",line)
                if section and match:state[section]=int(match[1])
    except (OSError,subprocess.SubprocessError):
        pass
    return state


def cached_power_state(*, summary=False):
    # Desktop preferences are read separately and never inferred from mobile data.
    return _power_cache.get(summary, lambda: read_power_state(summary=summary), ttl=5)


def read_guard(supervisor,runner=None):
    runner=runner or subprocess.run
    value={"running":False,"battery_covered":False}
    try:
        child=runner(["/usr/bin/pgrep","-P",str(supervisor),"-x","caffeinate"],capture_output=True,text=True,timeout=3)
        if child.returncode != 0:return value
        for pid in (child.stdout or "").split():
            if not pid.isdigit():continue
            result=runner(["/bin/ps","-p",pid,"-o","args="],capture_output=True,text=True,timeout=3)
            if result.returncode != 0:continue
            args=(result.stdout or "").split()
            if args and args[0]=="/usr/bin/caffeinate":
                value["running"]=True
                if args==AWAKE_COMMAND:value["battery_covered"]=True
    except (OSError,subprocess.SubprocessError):
        pass
    return value
