import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing

from tests.test_companion import CHAT, make_history
from render_progress import sample, render_folder


def fixture(root):
    h=make_history(root)
    folder=root/'Video'
    for name in ('source','work/logs','work/render'):
        (folder/name).mkdir(parents=True)
    (folder/'source/render.py').write_text('    assert 0<=f<100\n')
    log=folder/'work/logs/mechanics'
    log.write_text(''.join(f'00:{x:02d}.000  render | Saved: file\nFrame {x} mean 1\n' for x in range(24)))
    for i in range(24):
        (folder/'work/render'/f'{i:04d}.jpg').touch()
    with closing(sqlite3.connect(h.state)) as db, db:
        db.execute('UPDATE threads SET cwd=?',(str(root),))
    with closing(sqlite3.connect(h.history)) as db, db:
        db.execute("UPDATE thread_turns SET status='inProgress',started_at=?",(int(time.time())-300,))
        cmd=dict(cwd=str(root),command="/bin/zsh -lc 'cd Video && tail -2 work/logs/mechanics'")
        db.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)",(CHAT,'render','commandExecution',json.dumps(cmd),1000,1000,1000,1000))
    return h, folder, log


class RenderTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.h,self.folder,self.log=fixture(self.root)

    def test_active_only(self):
        data=self.h.render_progress([CHAT])[CHAT]
        self.assertEqual((data['state'],data['done'],data['total'],data['seconds']),('rendering',24,100,76))
        self.assertNotIn(str(self.root),str(data))
        with closing(sqlite3.connect(self.h.history)) as db, db:
            db.execute("UPDATE thread_turns SET status='completed'")
        self.assertFalse(self.h.render_progress([CHAT]))

    def test_stale_error_complete_and_old_turn(self):
        now=self.log.stat().st_mtime
        self.assertIsNone(sample(self.folder,now+1,now+2))
        self.assertEqual(sample(self.folder,1,now+91)['state'],'quiet')
        with self.log.open('a') as f:
            f.write('Low disk headroom\n')
        self.assertEqual(sample(self.folder,1,now)['state'],'failed')
        for i in range(24,100):
            (self.folder/'work/render'/f'{i:04d}.jpg').touch()
        self.assertEqual(sample(self.folder,1,now)['state'],'framesReady')

    def test_no_redirect_or_non_frame_files(self):
        for name in ('_take0050.jpg','0923.jpg','0040.png'):
            (self.folder/'work/render'/name).touch()
        self.assertEqual(sample(self.folder,1,time.time())['done'],24)
        self.assertIsNone(render_folder(self.root,['cd ../Other && tail work/logs/start']))
        self.log.unlink()
        self.log.symlink_to(self.folder/'source/render.py')
        self.assertFalse(self.h.render_progress([CHAT]))
