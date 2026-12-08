"""loop_worker.mjs re-checks the pinned pack itself before importing the core.

Runs the first-party worker under node against a temporary product layout whose
pack holds a test-double core (not AgentLoop). No SDK, model or network.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which('node')
# Windows node cannot seed its CSPRNG without SYSTEMROOT; the product's own child environments keep it too (sdk_prepare).
ENV = {'PATH': os.environ.get('PATH', ''), **{k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR') if k in os.environ}}
DOUBLE = ('export const validatePolicy = p => p;\n'
          'export const buildLifecycleGraph = () => ({ nodes: [] });\n'
          'export const runAnalysis = () => ({ summary: { status: "pass" }, findings: [] });\n'
          'export const createRuntimePlan = () => ({ steps: [] });\n')


@unittest.skipIf(NODE is None, 'node not available')
class LoopWorkerPinTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        (self.root / 'foundry').mkdir()
        shutil.copy2(ROOT / 'foundry/loop_worker.mjs', self.root / 'foundry/loop_worker.mjs')
        self.pack = self.root / 'pack'; self.pack.mkdir()
        (self.pack / 'index.js').write_text(DOUBLE, encoding='utf-8')
        self.lock()

    def tearDown(self): self.tmp.cleanup()

    def lock(self, files=None):
        files = files if files is not None else {'index.js': hashlib.sha256((self.pack / 'index.js').read_bytes()).hexdigest()}
        (self.root / 'cores.lock.json').write_text(json.dumps({'loop': {'path': 'pack', 'version': 'test-double',
            'extensions': ['.js', '.mjs'], 'files': files}}), encoding='utf-8')

    def run_worker(self, core=None):
        request = {'core': str(core or self.pack / 'index.js'), 'policy': {}, 'observations': {}}
        return subprocess.run([NODE, str(self.root / 'foundry/loop_worker.mjs')], input=json.dumps(request),
                              capture_output=True, text=True, encoding='utf-8', timeout=15, shell=False,
                              env=ENV)

    def test_matching_pin_runs_test_double(self):
        r = self.run_worker()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(json.loads(r.stdout)['executionPerformed'])

    def test_changed_core_bytes_refused_before_import(self):
        (self.pack / 'index.js').write_text(DOUBLE + 'throw new Error("IMPORTED");\n', encoding='utf-8')
        r = self.run_worker()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('pinned core changed', r.stderr); self.assertNotIn('IMPORTED', r.stderr)

    def test_extra_core_file_refused(self):
        (self.pack / 'extra.mjs').write_text('export {};\n', encoding='utf-8')
        r = self.run_worker()
        self.assertNotEqual(r.returncode, 0); self.assertIn('inventory changed', r.stderr)

    def test_core_path_outside_pin_refused(self):
        other = self.root / 'other.js'; other.write_text(DOUBLE, encoding='utf-8')
        r = self.run_worker(core=other)
        self.assertNotEqual(r.returncode, 0); self.assertIn('does not match pinned pack', r.stderr)

    def test_link_inside_pack_refused(self):
        try: os.symlink(self.pack / 'index.js', self.pack / 'alias.js')
        except OSError as exc: self.skipTest('SYMLINK_UNAVAILABLE: this host cannot create symbolic links (' + type(exc).__name__ + '); the in-pack link refusal did not run')
        r = self.run_worker()
        self.assertNotEqual(r.returncode, 0); self.assertIn('link', r.stderr)


if __name__ == '__main__':
    unittest.main()
