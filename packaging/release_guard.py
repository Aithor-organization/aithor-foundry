"""Keep TEST-ONLY fixture cores out of every release build (stdlib only, no IO besides reads).

A test-only cores.lock.json (OUT/make_fixture_lock.py) points at empty packs and
marks itself with version 'TEST-ONLY-...' and a 'fixture_note'. Builders must refuse
it outright instead of shipping a lock that can never admit a real core, and must
never copy the test-only-fixture-cores/ directory. A real release lock passes.
"""
import json
from pathlib import Path, PurePosixPath

TEST_ONLY_DIR = 'test-only-fixture-cores'
MARK = 'TEST-ONLY'


class TestOnlyFixtureInRelease(ValueError):
    pass


def is_test_only_lock(raw):
    lock = json.loads(raw)
    if type(lock) is not dict:
        raise ValueError('cores.lock.json must be an object')
    for pack in lock.values():
        if type(pack) is not dict:
            continue
        version = pack.get('version')
        note = pack.get('fixture_note')
        path = PurePosixPath(str(pack.get('path', '')).replace('\\', '/'))
        if (isinstance(version, str) and version.upper().startswith(MARK)) or (
                isinstance(note, str) and MARK in note.upper()) or TEST_ONLY_DIR in path.parts:
            return True
    return False


def require_release_lock(path):
    """Return the lock bytes for a release copy; refuse a TEST-ONLY fixture lock."""
    raw = Path(path).read_bytes()
    if is_test_only_lock(raw):
        raise TestOnlyFixtureInRelease('refusing release build: %s is a TEST-ONLY fixture lock' % path)
    return raw


def ignore_test_only(directory, names):
    """shutil.copytree ignore callable: drop the fixture-core directory wherever it appears."""
    return {name for name in names if name == TEST_ONLY_DIR}


def check_release_members(members):
    """members: {release-relative name: source path}. Raise on fixture dir or TEST-ONLY lock."""
    for name, source in members.items():
        parts = PurePosixPath(str(name).replace('\\', '/')).parts
        if TEST_ONLY_DIR in parts or TEST_ONLY_DIR in Path(source).parts:
            raise TestOnlyFixtureInRelease('refusing release member from %s: %s' % (TEST_ONLY_DIR, name))
        if parts and parts[-1] == 'cores.lock.json' and is_test_only_lock(Path(source).read_bytes()):
            raise TestOnlyFixtureInRelease('refusing release member: TEST-ONLY lock %s' % name)
    return members
