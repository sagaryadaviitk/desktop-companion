import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

from distribution.bundle import bundle, MANIFEST


class BundleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'source'
        self.output = Path(temp.name) / 'release.zip'
        (self.root / 'distribution').mkdir(parents=True)
        (self.root / 'web').mkdir()
        (self.root / MANIFEST).write_text(MANIFEST + '\nweb/index.html\n')
        self.page = self.root / 'web/index.html'
        self.page.write_text('public app')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], text=True).strip()

    def tag(self):
        self.git('init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
                 '-c', 'commit.gpgSign=false', 'commit', '-qm', 'fixture')
        self.git('-c', 'tag.gpgSign=false', 'tag', 'v1.0')

    def test_reproducible_local_export_excludes_unlisted_files_and_checks_every_entry(self):
        (self.root / 'web/local-notes.html').write_text('local')
        self.build()
        first = self.output.read_bytes()
        self.page.touch()
        self.build()
        self.assertEqual(first, self.output.read_bytes())
        with ZipFile(self.output) as archive:
            prefix = 'desktop_companion/'
            self.assertEqual(set(archive.namelist()),
                             {prefix + name for name in (MANIFEST, 'web/index.html', 'SHA256SUMS')})
            for line in archive.read(prefix + 'SHA256SUMS').decode().splitlines():
                digest, name = line.split('  ')
                self.assertEqual(digest, hashlib.sha256(archive.read(prefix + name)).hexdigest())

    def build(self):
        bundle(self.output, self.root)

    def test_missing_required_asset_and_symlink_leave_previous_export_intact(self):
        self.build()
        original = self.output.read_bytes()
        self.page.unlink()
        with self.assertRaisesRegex(ValueError, 'web/index.html'):
            self.build()
        self.page.symlink_to(self.root / MANIFEST)
        with self.assertRaisesRegex(ValueError, 'web/index.html'):
            self.build()
        self.assertEqual(original, self.output.read_bytes())

    def test_release_uses_tagged_files_and_commit_even_after_working_tree_changes(self):
        self.tag()
        original = self.git('rev-parse', 'HEAD')
        self.page.write_text('uncommitted')
        bundle(self.output, self.root, release_tag='v1.0')
        with ZipFile(self.output) as archive:
            prefix = 'desktop_companion/'
            self.assertEqual(archive.read(prefix + 'web/index.html'), b'public app')
            self.assertEqual(json.loads(archive.read(prefix + 'RELEASE.json')),
                             {'version': 'v1.0', 'commit': original})
            self.assertIn(b'  RELEASE.json\n', archive.read(prefix + 'SHA256SUMS'))

    def test_release_rejects_incomplete_manifest_and_non_version_refs(self):
        (self.root / 'unexpected.txt').write_text('fixture')
        self.tag()
        for tag, message in [('v1.0', 'differ'), ('HEAD', 'version tag')]:
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, message):
                bundle(self.output, self.root, release_tag=tag)
        self.assertFalse(self.output.exists())
