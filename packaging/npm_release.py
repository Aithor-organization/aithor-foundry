"""Build a source-only npm tarball from a public checkout. No install or publication."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'packaging/npm'
sys.path.insert(0, str(ROOT / 'packaging'))
from release_guard import check_release_members


def encoded(data):
    return (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def collect():
    if (ROOT / 'release/public').exists() or (ROOT / 'offline_installer_candidate').exists():
        raise ValueError('Use the sanitized public checkout for npm packaging')
    if (ROOT / 'cores.lock.json').exists():
        raise ValueError('Use a clean checkout without operator core configuration')
    paths = (TEMPLATE / 'files.txt').read_text().splitlines()
    if not paths or paths != sorted(set(paths)):
        raise ValueError('Expected a unique sorted package list')
    sources = {}
    for name in paths:
        path = ROOT / name
        if (path.resolve() != path or not path.is_relative_to(ROOT) or path.relative_to(ROOT).as_posix() != name
                or path.parts[len(ROOT.parts)] not in ('platform_candidate_v014', 'foundry', 'examples',
                    'shield_core', 'pure_profile_candidate_v012', 'projection_adapter_candidate_v013')
                or 'vendor' in path.parts or path.name.startswith('.') or path.name == 'cores.lock.json'
                or path.suffix not in {'.json', '.py', '.mjs', '.txt', '.lock', '.toml', '.otf', '.ttf'}
                and name not in ('shield_core/NOTICE', 'shield_core/LICENSE')):
            raise ValueError('Unapproved release path ' + name)
        sources[name] = path
    check_release_members(sources)
    # Reuse the app's font and Shield pin checks, but include only the reviewed runtime.
    sys.path.insert(0, str(ROOT))
    from platform_candidate_v014.build_program import release_sources
    for name in release_sources(ROOT):
        if name.startswith(('shield_core/', 'platform_candidate_v014/fonts/')) and name not in sources:
            raise ValueError('Missing required component ' + name)
    blobs = {'runtime/' + name: path.read_bytes() for name, path in sources.items()}
    for name in ['aithor-foundry.cjs', 'launch.py']:
        blobs['bin/' + name] = (TEMPLATE / name).read_bytes()
    info = json.loads((TEMPLATE / 'package.template.json').read_bytes())
    if info['name'] != 'aithor-foundry' or any(k in info for k in ('scripts', 'dependencies', 'optionalDependencies', 'devDependencies', 'peerDependencies')):
        raise ValueError('Unexpected package or installation hooks')
    blobs['manifest.json'] = encoded({'version': info['version'], 'files': {k: sha(v) for k, v in blobs.items()}})
    blobs['package.json'] = encoded(info)
    for name in ['README.md', 'README.ko.md']:
        blobs[name] = (TEMPLATE / name).read_bytes()
    for name in ['LICENSE', 'NOTICE']:
        blobs[name] = (ROOT / name).read_bytes()
    return blobs


def verify(archive, blobs):
    wanted = {'package/' + k: v for k, v in blobs.items()}
    with tarfile.open(archive, 'r:gz') as stream:
        for member in stream:
            if member.name not in wanted or not member.isfile() or member.mode & 0o7000:
                raise ValueError('Unexpected package member ' + member.name)
            data = wanted.pop(member.name)
            if member.size != len(data) or stream.extractfile(member).read() != data:
                raise ValueError('Changed package bytes ' + member.name)
            if member.name.endswith('.cjs') and not member.mode & 0o111:
                raise ValueError('Missing CLI executable bit')
    if wanted:
        raise ValueError('Missing package members ' + str(sorted(wanted)))


def build(out):
    blobs = collect()
    out.mkdir(parents=True, exist_ok=False)
    info = json.loads(blobs['package.json'])
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for name, data in blobs.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (stage / 'bin/aithor-foundry.cjs').chmod(0o755)
        npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
        if not npm:
            raise RuntimeError('npm is required to pack this distribution')
        packed = subprocess.run([npm, 'pack', '--json', '--offline', '--ignore-scripts'], cwd=stage,
                                stdout=subprocess.PIPE, check=True, timeout=120)
        metadata, = json.loads(packed.stdout)
        name = 'aithor-foundry-' + info['version'] + '.tgz'
        if metadata['filename'] != name:
            raise ValueError('Unexpected npm filename')
        archive = stage / name
        verify(archive, blobs)
        raw = archive.read_bytes()
        integrity = 'sha512-' + base64.b64encode(hashlib.sha512(raw).digest()).decode('ascii')
        if metadata['integrity'] != integrity:
            raise ValueError('npm integrity does not match the archive')
        (out / name).write_bytes(raw)
    result = dict(name=info['name'], version=info['version'], tarball=name, integrity=metadata['integrity'],
                  sha256=sha(raw), files=len(blobs), registry_published=False,
                  file_sha256={k: sha(v) for k, v in blobs.items()})
    (out / 'receipt.json').write_bytes(encoded(result))
    (out / 'SHA256SUMS').write_text(sha(raw) + '  ' + name + '\n', encoding='utf-8')
    print(name, result['sha256'], result['files'], 'files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    build(parser.parse_args().out.resolve())
