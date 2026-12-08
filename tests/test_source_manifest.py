"""docs/SOURCE_MANIFEST.json pins match the bytes in this checkout (one subTest per file)."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = json.loads((ROOT / 'docs/SOURCE_MANIFEST.json').read_bytes())
sha = lambda path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


class SourceManifestPinTests(unittest.TestCase):
    def test_source_repository_pins(self):
        for entry in MANIFEST['source']:
            with self.subTest(path=entry['path']):
                self.assertEqual(sha(entry['path']), entry['repository_sha256'])

    def test_authored_addition_pins(self):
        for entry in MANIFEST['authored_additions']:
            with self.subTest(path=entry['path']):
                self.assertEqual(sha(entry['path']), entry['sha256'])

    def test_user_approved_repins_present(self):
        added = {e['path'] for e in MANIFEST['authored_additions']}
        self.assertTrue({'foundry/runtime_guard.py', 'foundry/review/guarded_preflight.py'} <= added)
        loop = next(e for e in MANIFEST['source'] if e['path'] == 'foundry/loop_worker.mjs')
        self.assertEqual(loop['original_sha256'], '071b90ee819334569b17224b2cb364fd5176a6d2e0aa2aa68032b33f536de135')
        self.assertIn('USER-APPROVED', loop['changes_after_baseline'])


if __name__ == '__main__':
    unittest.main()
