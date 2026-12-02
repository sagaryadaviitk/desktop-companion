"""Client for the desktop's managed Unix WebSocket. Never starts a server."""

from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time


WHEEL = 'websockets-17.4-py3-none-any.whl'
DIGEST = 'c6bd2c9781915592b209160d0f017d4c7c82ad53075e6b0c24d2a89299e7f9e9'


class RuntimeUnavailable(Exception):
    pass


def private_endpoint(path):
    """Accept a direct socket or the daemon's canonical Unix path-length alias."""
    uid = os.getuid()
    try:
        parent = path.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != uid or parent.st_mode & 0o022:
            return None
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            directory = Path('/tmp').resolve() / f'codex-daemon-{uid}'
            expected = directory / hashlib.sha256(os.fsencode(path)).hexdigest()
            if info.st_uid != uid or path.readlink() != expected:
                return None
            private = directory.lstat()
            if not stat.S_ISDIR(private.st_mode) or private.st_uid != uid or private.st_mode & 0o077:
                return None
            path = expected
            info = path.lstat()
        if stat.S_ISSOCK(info.st_mode) and info.st_uid == uid and not info.st_mode & 0o077:
            return path
    except OSError:
        pass
    return None


@lru_cache(maxsize=1)
def websocket_library():
    wheel = Path(__file__).resolve().parent / '.state' / 'shared-client' / WHEEL
    try:
        if wheel.is_symlink() or wheel.stat().st_size > 1024 * 1024 or hashlib.sha256(wheel.read_bytes()).hexdigest() != DIGEST:
            raise RuntimeUnavailable('The shared desktop client failed its integrity check.')
        if str(wheel) not in sys.path:
            sys.path.insert(0, str(wheel))
        from websockets.sync.client import unix_connect
        from websockets.exceptions import WebSocketException
        return unix_connect, WebSocketException
    except (OSError, ImportError) as error:
        raise RuntimeUnavailable('Prepare the optional shared desktop client on this Mac.') from error


class SharedClient:
    def __init__(self, path, timeout=3):
        connect, self.protocol_error = websocket_library()
        self.timeout = timeout
        self.serial = 0
        try:
            self.socket = connect(str(path), uri='ws://localhost/rpc', open_timeout=timeout,
                                  close_timeout=.3, compression=None, max_size=8 * 1024 * 1024,
                                  ping_interval=None)
        except (OSError, self.protocol_error) as error:
            raise RuntimeUnavailable('The shared desktop server is unavailable.') from error
        try:
            self.call('initialize', {'clientInfo': {'name': 'desktop-companion', 'version': '1.1'},
                                     'capabilities': {'experimentalApi': True}})
            self.socket.send(json.dumps({'method': 'initialized', 'params': {}}))
        except (OSError, self.protocol_error) as error:
            self.socket.close()
            raise RuntimeUnavailable('The shared desktop handshake did not complete.') from error
        except Exception:
            self.socket.close()
            raise

    def call(self, method, params):
        self.serial += 1
        deadline = time.monotonic() + self.timeout
        try:
            self.socket.send(json.dumps({'id': self.serial, 'method': method, 'params': params}))
            while (remaining := deadline - time.monotonic()) > 0:
                message = json.loads(self.socket.recv(timeout=remaining))
                if not isinstance(message, dict):
                    break
                if 'method' in message or message.get('id') != self.serial:
                    continue
                if not isinstance(message.get('result'), dict) or 'error' in message:
                    raise RuntimeUnavailable('The shared desktop server did not acknowledge the operation.')
                return message['result']
        except (OSError, ValueError, self.protocol_error) as error:
            raise RuntimeUnavailable('Desktop acknowledgement is unavailable. Check the chat before retrying.') from error
        raise RuntimeUnavailable('Desktop acknowledgement timed out. Check the chat before retrying.')

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.socket.close()
