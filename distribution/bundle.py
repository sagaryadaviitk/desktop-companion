"""Build the install ZIP from reviewed paths, or from an immutable release tag."""

import hashlib
import io
import json
from pathlib import Path
import os
import re
import stat
import subprocess
import tempfile
import zipfile

MANIFEST = 'distribution/files.txt'
SOURCE_ROOT = Path(__file__).resolve().parents[1]


def source_paths(manifest):
    names = manifest.decode('utf-8').splitlines()
    if MANIFEST not in names or names != sorted(set(names)):
        raise ValueError('The source manifest must include itself and list unique, sorted paths.')
    for name in names:
        path = Path(name)
        if not name or path.is_absolute() or '..' in path.parts or path.as_posix() != name:
            raise ValueError(f'Invalid source manifest path: {name!r}')
    return names


def local_files(root):
    def read(name):
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f'Missing or symlinked source file: {name}')
        return path.read_bytes()

    return {name: read(name) for name in source_paths(read(MANIFEST))}


def release_files(root, tag):
    if not re.fullmatch(r'v[0-9]+(?:\.[0-9]+)+(?:-[a-zA-Z0-9.]+)?', tag):
        raise ValueError('Use a version tag such as v2026.12.03.')

    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args])

    commit = git('rev-parse', '--verify', f'refs/tags/{tag}^{{commit}}').decode().strip()
    with zipfile.ZipFile(io.BytesIO(git('archive', '--format=zip', commit))) as archive:
        entries = [e for e in archive.infolist() if not e.is_dir()]
        if MANIFEST not in archive.namelist():
            raise ValueError('This tag predates the source manifest.')
        names = source_paths(archive.read(MANIFEST))
        if sorted(e.filename for e in entries) != names:
            raise ValueError('The tagged source tree and distribution/files.txt differ.')
        if any(stat.S_ISLNK(e.external_attr >> 16) for e in entries):
            raise ValueError('The tagged source tree contains a symlink.')
        files = {name: archive.read(name) for name in names}
    files['RELEASE.json'] = (json.dumps({'version': tag, 'commit': commit}, indent=2) + '\n').encode()
    return files


def bundle(output, root=SOURCE_ROOT, *, release_tag=None):
    root = Path(root).resolve()
    output = Path(output).absolute()
    if output.suffix.lower() != '.zip' or output.is_symlink():
        raise ValueError('Choose a ZIP output file, not a symlink.')
    files = release_files(root, release_tag) if release_tag else local_files(root)
    checksums = [f'{hashlib.sha256(files[name]).hexdigest()}  {name}\n' for name in sorted(files)]
    files['SHA256SUMS'] = ''.join(checksums).encode()
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix='companion-export-', delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with zipfile.ZipFile(temporary, 'w') as archive:
            for name, content in sorted(files.items()):
                entry = zipfile.ZipInfo('desktop_companion/' + name)
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(entry, content, compress_type=zipfile.ZIP_DEFLATED)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return len(files)
