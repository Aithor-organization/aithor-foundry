"""Portable checkout integration only: no SDK, preflight, kernel or Studio host.

Run: python -I -S -B tests/test_review_integration.py
Existing product/SDK acceptance cases are not replayed. This checks the new
repository import paths, wrapper composition and exact copied source/fixtures.
"""
import ast
import hashlib
import importlib.abc
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FORBIDDEN = []
GUARD = {'active': True}


class NoRuntime(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if GUARD['active'] and fullname.split('.')[0] in ('crewai', 'crewai_core', 'foundry_crew'):
            FORBIDDEN.append(fullname)
            raise AssertionError('SDK_OR_GENERATED_SOURCE_IMPORT_FORBIDDEN')
        return None


BLOCKER = NoRuntime()
sys.meta_path.insert(0, BLOCKER)


def audit(event, args):
    if GUARD['active'] and (event.startswith(('socket.', 'subprocess.', 'ctypes.')) or event in ('sqlite3.connect', 'os.system')):
        raise AssertionError('FORBIDDEN_EFFECT:'+event)


sys.addaudithook(audit)
from foundry import review
GUARD['active'] = False
sys.meta_path.remove(BLOCKER)


def setUpModule():
    GUARD['active'] = True
    sys.meta_path.insert(0, BLOCKER)


def tearDownModule():
    GUARD['active'] = False
    if BLOCKER in sys.meta_path:
        sys.meta_path.remove(BLOCKER)

sha = lambda raw: hashlib.sha256(raw).hexdigest()


class CheckoutIntegration(unittest.TestCase):
    def test_exact_source_and_fixture_relocation(self):
        index=json.loads((ROOT/'docs/review-delivery/SOURCE_PROVENANCE.json').read_bytes())
        for rel,row in index['files'].items():
            if rel.startswith('historical-result:'):continue
            b=(ROOT/rel).read_bytes()
            self.assertEqual({'bytes':len(b),'sha256':sha(b)},
                             {k:row[k] for k in ('bytes','sha256')},rel)
        # Copied sources syntax only, never import generated root/Flow/kernel.
        for path in (ROOT/'foundry/review').glob('*.py'):
            ast.parse(path.read_bytes(),filename=str(path))
        self.assertEqual(FORBIDDEN,[])
        self.assertFalse(any(n.split('.')[0] in ('crewai','crewai_core','foundry_crew') for n in sys.modules))


if __name__=='__main__':unittest.main(verbosity=2)
