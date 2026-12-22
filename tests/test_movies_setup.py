import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import manage
from response_assets import ResponseAssets


class MoviesSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.movies = root / 'Movies'
        self.movies.mkdir()
        self.policy = root / '.state/chat-outputs.json'
        for mock in (patch.object(manage, 'ROOT', root), patch.object(Path, 'home', return_value=root),
                     patch('manage.doctor', return_value=[]), patch('manage.mobile_answers'),
                     patch('manage.save')):
            mock.start()
            self.addCleanup(mock.stop)

    def setup_cli(self, *flags):
        args = ['manage.py', 'setup', '--without-app', *flags]
        with patch.object(sys, 'argv', args), contextlib.redirect_stdout(io.StringIO()):
            manage.main()

    def test_fresh_setup_requires_opt_in_and_can_repeat(self):
        self.setup_cli()
        self.assertFalse(self.policy.exists())
        self.setup_cli('--with-movies')
        self.setup_cli('--with-movies')
        self.assertEqual(self.policy.stat().st_mode & 0o777, 0o600)
        self.assertFalse(json.loads(self.policy.read_text())['browser_snapshots'])
        assets = ResponseAssets(self.policy.parent / 'responses', None)
        self.assertEqual(assets.output_folders(), (self.movies,))

    def test_preserve_existing_policy_and_reject_links(self):
        self.policy.parent.mkdir()
        self.policy.write_text('{"folders":[]}')
        with self.assertRaises(SystemExit):
            self.setup_cli('--with-movies')
        self.assertEqual(self.policy.read_text(), '{"folders":[]}')
        self.policy.unlink()
        self.movies.rmdir()
        self.movies.symlink_to(self.movies.parent)
        with self.assertRaises(SystemExit):
            self.setup_cli('--with-movies')
        self.assertFalse(self.policy.exists())
