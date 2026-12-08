"""TEST-ONLY fixture cores never reach a release build. Pure functions/AST only: no build,
no PyInstaller, no copy into a release folder."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'packaging'))
import release_guard as guard


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REAL_LOCK = {'shield': {'path': 'core-packs/shield', 'version': '0.3.2', 'extensions': ['.py'], 'files': {}},
             'loop': {'path': 'core-packs/loop', 'version': '0.1.0', 'extensions': ['.js'], 'files': {}}}


def release_root(tmp, lock):
    root = Path(tmp)
    (root / 'cores.lock.json').write_text(json.dumps(lock), encoding='utf-8')
    return root


class LockMarkerTests(unittest.TestCase):
    def test_repository_fixture_lock_is_test_only(self):
        if not (ROOT / 'cores.lock.json').exists():
            self.skipTest('no cores.lock.json in this checkout')
        self.assertTrue(guard.is_test_only_lock((ROOT / 'cores.lock.json').read_bytes()))

    def test_release_lock_passes_and_each_marker_alone_is_refused(self):
        self.assertFalse(guard.is_test_only_lock(json.dumps(REAL_LOCK).encode()))
        for field, value in (('version', 'TEST-ONLY-x'), ('fixture_note', 'test-only fixture'),
                             ('path', 'test-only-fixture-cores/shield')):
            with self.subTest(field=field):
                lock = json.loads(json.dumps(REAL_LOCK)); lock['shield'][field] = value
                self.assertTrue(guard.is_test_only_lock(json.dumps(lock).encode()))


class MemberListTests(unittest.TestCase):
    def test_program_builder_release_sources_exclude_lock_and_fixture_cores(self):
        members = load('_build_program', 'platform_candidate_v014/build_program.py').release_sources(ROOT)
        self.assertTrue(members)
        self.assertFalse([n for n in members if guard.TEST_ONLY_DIR in n or n.endswith('cores.lock.json')])



if __name__ == '__main__':
    unittest.main()
