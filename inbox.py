"""Companion-owned read receipts; the desktop databases remain read-only."""

from pathlib import Path
from collections import deque
from contextlib import closing, contextmanager
import secrets
import sqlite3
import threading
import time


class PhonePages:
    """Recent paired inbox renders, shared by both listeners, never persisted."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pages = {}

    def _record(self, device, page, phase, since, now):
        self.pages.pop(device, None)
        self.pages[device] = (page, phase, since, now)
        if len(self.pages) > 64:
            self.pages.pop(next(iter(self.pages)))

    def start(self, device, phase='opening'):
        page = secrets.token_hex(8)
        with self.lock:
            now = time.monotonic()
            previous = self.pages.get(device)
            # A retry must not keep a stalled page indefinitely "opening".
            since = previous[2] if previous and previous[1] == 'opening' and now-previous[3] < 60 else now
            self._record(device, page, phase, since, now)
        return page

    def rendered(self, device, page, *, failed=False):
        with self.lock:
            now = time.monotonic()
            previous = self.pages.get(device)
            # In-flight callbacks from an older page cannot hide a new failure.
            # After a service restart a still-open page can report again.
            if previous and previous[0] != page and now-previous[3] < (60 if previous[1]=='ready' else 300):
                return
            self._record(device, page, 'failed' if failed else 'ready', now, now)

    def status(self, active):
        with self.lock:
            now = time.monotonic()
            states = set()
            for device, (_, phase, since, last) in self.pages.items():
                if device not in active or now-last >= (60 if phase == 'ready' else 300):
                    continue
                states.add('stalled' if phase == 'opening' and now-since >= 20 else phase)
        return next((state for state in ('failed','stalled','outdated','opening','ready') if state in states), 'idle')


class Inbox:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.RLock()
        # Both listeners share this object. Keep timings separate from the
        # receipt lock so a slow catalog never stalls the health check.
        self._timing_lock = threading.Lock()
        self._timings = deque(maxlen=20)
        self.phone_pages = PhonePages()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY,seen TEXT,forced INTEGER NOT NULL DEFAULT 0)")
            db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY,value TEXT)")
        self.path.chmod(0o600)

    @contextmanager
    def measure_read(self):
        start=time.monotonic()
        ok=False
        try:
            yield
            ok=True
        finally:
            end=time.monotonic()
            with self._timing_lock:
                self._timings.append((end,round((end-start)*1000),ok))

    def recent_reads(self):
        cutoff=time.monotonic()-600
        with self._timing_lock:
            samples=[row for row in self._timings if row[0]>=cutoff]
        if not samples:
            return {}
        return {'count':len(samples),'last_ms':samples[-1][1],'max_ms':max(row[1] for row in samples),
                'failed':sum(not row[2] for row in samples)}

    def decorate(self, chats):
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            first = db.execute("SELECT value FROM metadata WHERE key='initialized'").fetchone() is None
            if first:
                db.execute("INSERT OR IGNORE INTO metadata VALUES ('first_catalog_ms',?)",(str(int(time.time()*1000)),))
            baseline=db.execute("SELECT value FROM metadata WHERE key='first_catalog_ms'").fetchone()
            for chat in chats:
                revision = chat.get("message_revision")
                native = chat.get("desktop_unread")
                row = db.execute("SELECT seen,forced FROM receipts WHERE id=?", (chat["id"],)).fetchone()
                if row is None:
                    previously_present=baseline and chat.get('last_message_at') and chat['last_message_at']<=int(baseline[0])
                    seen = revision if (first or previously_present) and native is not True else None
                    db.execute("INSERT INTO receipts VALUES (?,?,0)", (chat["id"], seen))
                    row = (seen, 0)
                if native is False and not row[1] and row[0]!=revision:
                    db.execute("UPDATE receipts SET seen=? WHERE id=?", (revision, chat["id"]))
                    row = (revision, 0)
                chat["unread"] = bool(row[1] or revision and revision != row[0])
            if first:
                db.execute("INSERT OR IGNORE INTO metadata VALUES ('initialized','1')")
        return chats

    def mark(self, thread_id, revision, unread=False):
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO receipts VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen,forced=excluded.forced WHERE receipts.seen IS NOT excluded.seen OR receipts.forced<>excluded.forced",
                       (thread_id, revision, int(unread)))

    def mark_current(self, thread_id, revision, read_revision, unread=False):
        # Serialize validation + persistence across paired browsers. A slower
        # older read must not overwrite a newer receipt after validating early.
        with self.lock:
            if read_revision()!=revision:return False
            self.mark(thread_id,revision,unread)
            return True
