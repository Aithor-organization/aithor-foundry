"""The bundled AgentShield static compiler, run for real in its own process. Uploaded text is only read, never executed."""
import ast
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from platform_candidate_v014 import build_program, security_review as sr
from platform_candidate_v014.dependencies import cores, write_blobs
from platform_candidate_v014.engine import Engine
from platform_candidate_v014.tests_sealed import blobs as sealed_blobs

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / 'shield_core'
DANGER = 'import os\ndef z(p):\n    os.system("ls " + p)%s\n'
spec = importlib.util.spec_from_file_location('foundry_bundle_shield', ROOT / 'packaging/bundle_shield.py')
bundle = importlib.util.module_from_spec(spec); spec.loader.exec_module(bundle)


def own_lock(): return (ROOT / 'cores.lock.json').exists()


class Pins(unittest.TestCase):
    def test_the_lock_pins_exactly_the_bundled_files(self):
        lock = json.loads((CORE / 'lock.json').read_bytes()); files = {'agent_shield/' + p.name: p.read_bytes() for p in (CORE / 'agent_shield').glob('*.py')}
        self.assertRegex(lock.pop('commit'), '^[0-9a-f]{40}$'); self.assertEqual(lock, bundle.lock(lock['version'], files))
        self.assertEqual(lock['version'].split('+')[0], sr.REVIEWED_SHIELD); self.assertEqual(files['agent_shield/__init__.py'], bundle.INIT)
        self.assertEqual(sorted(files), sorted(['agent_shield/__init__.py'] + ['agent_shield/%s.py' % m for m in bundle.modules(CORE / 'agent_shield')]))
        for name in ('LICENSE', 'NOTICE', 'README.md'): self.assertTrue((CORE / name).read_bytes())

    def test_the_bundled_modules_import_only_the_standard_library(self):
        import sys
        for path in (CORE / 'agent_shield').glob('*.py'):
            for node in ast.walk(ast.parse(path.read_bytes())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
                for name in names:
                    if name.split('.')[0] == 'yaml': continue  # optional, only for policy files, which Foundry never passes
                    self.assertIn(name.split('.')[0], sys.stdlib_module_names, path.name)

    def test_a_changed_added_or_missing_file_is_an_unfinished_check(self):
        for change in (lambda c: (c / 'agent_shield/graph.py').write_bytes(b'#'), lambda c: (c / 'agent_shield/extra.py').write_bytes(b''),
                       lambda c: (c / 'agent_shield/graph.py').unlink(), lambda c: shutil.rmtree(c / 'agent_shield')):
            with tempfile.TemporaryDirectory() as name:
                root = Path(name).resolve(); shutil.copytree(CORE, root / 'shield_core', ignore=shutil.ignore_patterns('__pycache__')); change(root / 'shield_core')
                with patch.object(cores, 'ROOT', root), patch.object(cores, 'process') as spawn:
                    self.assertIs(cores.shield(root).get('installed'), True); spawn.assert_not_called()

    def test_the_release_build_carries_the_core_and_refuses_changed_bytes(self):
        members = build_program.release_sources(ROOT)
        for name in json.loads((CORE / 'lock.json').read_bytes())['files']: self.assertIn('shield_core/' + name, members)
        for name in ('lock.json', 'LICENSE', 'NOTICE'): self.assertIn('shield_core/' + name, members)
        for change, error in ((lambda c: (c / 'agent_shield/graph.py').write_bytes(b'#'), 'changed'), (lambda c: (c / 'agent_shield/extra.py').write_bytes(b''), 'inventory')):
            with tempfile.TemporaryDirectory() as name:
                root = Path(name).resolve()
                for folder in (*build_program.FOLDERS, build_program.FONTS, build_program.SHIELD):
                    if folder.startswith('foundry/') or folder == build_program.FONTS and (root / folder).exists(): continue
                    shutil.copytree(ROOT / folder, root / folder, ignore=shutil.ignore_patterns('__pycache__', 'evidence*'), dirs_exist_ok=True)
                build_program.release_sources(root); change(root / 'shield_core')
                with self.assertRaisesRegex(RuntimeError, error): build_program.release_sources(root)


class Runs(unittest.TestCase):
    def setUp(self):
        if own_lock(): self.skipTest("an operator's own cores.lock.json replaces the bundled core here")
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); self.root = Path(temp.name).resolve()

    def check(self, files):
        folder = self.root / ('s%d' % len(list(self.root.iterdir()))); write_blobs(folder, {k: v.encode() for k, v in files.items()})
        result = cores.shield(folder); self.assertEqual(result['status'], 'observed', result)
        return [(f['severity'], f['title']) for f in result['raw']['findings']] + [('HIGH', f['title']) for f in result['source_check']]

    def test_the_input_cannot_exempt_itself(self):
        danger = ('CRITICAL', 'Shell command execution via os.system()')
        for name, mark in (('a.py', ''), ('a.py', '  # nosec'), ('a.py', '  # agentshield: ignore'), ('venv_x.py', ''), ('tests/a.py', ''), ('venv/a.py', '')):
            with self.subTest(name + mark): self.assertIn(danger, self.check({name: DANGER % mark}))
        self.assertIn(('CRITICAL', 'subprocess with shell=True'),
                      self.check({'a.py': 'import subprocess\nq = input()\ndef z(p):\n    subprocess.run(["echo", p]); subprocess.run(q, shell=True)\n'}))
        self.assertIn(danger, self.check({'a.py': 'from os import system as go\ngo(input())\n'}))

    def test_a_dangerous_call_cannot_be_hidden_but_a_fixed_program_is_not_serious(self):
        serious = lambda files: [t for s, t in self.check(files) if s in ('CRITICAL', 'HIGH') and 'sandbox configuration' not in t]
        for code in ('import os\ndef unused():\n    import pickle as os\ndef z(p):\n    os.system(p)\n', 'import subprocess\ndef z():\n    subprocess.run(input())\n',
                     'import subprocess\nr = subprocess.run\nr(input(), shell=True)\n', 'import subprocess\ngetattr(subprocess, "run")(input(), shell=True)\n',
                     'import subprocess\ndef z(p):\n    subprocess.run(["sh", "-c", p])\n', 'import subprocess\ndef z(p):\n    subprocess.check_call(p, shell=True)\n', 'import timeit\ntimeit.timeit(input(), number=1)\n',
                     'import os\nos.__dict__["system"](input())\n', 'import asyncio\nasync def z(loop, p):\n    await loop.subprocess_shell(asyncio.SubprocessProtocol, p)\n',
                     'api_key' + '_x' * 33 + ' = "zq81kdl0aawe77"\n'):
            with self.subTest(code): self.assertTrue(serious({'a.py': code}))
        self.assertTrue(serious({'a.py': 'from os import system\n', 'b.py': 'import a\na.system(input())\n'}))
        self.assertEqual(serious({'a.py': 'import subprocess\ndef ask(p):\n    return subprocess.run(["codex", "exec", p], timeout=9).stdout\n'}), [])

    def test_the_packaged_app_never_runs_an_operators_pack(self):
        import sys
        (self.root / 'shield_core').mkdir(); (self.root / 'shield_core/lock.json').write_text('{"version": "bundled"}'); (self.root / 'cores.lock.json').write_text('{"shield": {"version": "own"}}')
        with patch.object(cores, 'ROOT', self.root):
            self.assertEqual(cores.shield_pack()['version'], 'own')
            with patch.object(sys, 'frozen', True, create=True): self.assertEqual(cores.shield_pack()['version'], 'bundled')

    def test_the_worker_refuses_a_core_loaded_from_elsewhere(self):
        import subprocess, sys
        (self.root / 'x').mkdir(); (self.root / 'other/agent_shield').mkdir(parents=True)
        for name in ('__init__', 'compiler', 'models'): (self.root / 'other/agent_shield' / (name + '.py')).write_text('AgentShieldCompiler = CompilerPolicy = None\n')
        code = 'import sys, io, runpy; sys.path.insert(0, %r); import agent_shield.compiler, agent_shield.models; sys.stdin = io.StringIO(%r); runpy.run_path(%r)' % (
            str(self.root / 'other'), json.dumps({'snapshot': str(self.root / 'x'), 'core_path': str(CORE)}), str(ROOT / 'foundry/shield_worker.py'))
        result = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertNotEqual(result.returncode, 0); self.assertIn('not loaded from the pinned pack', result.stderr)

    def test_long_lines_finish_and_hide_nothing(self):
        for unit in ('a', 'QUJD', 'token-', ' '):
            with self.subTest(unit): self.assertIn(('CRITICAL', 'Shell command execution via os.system()'), self.check({'a.py': '# ' + (unit * 60000)[:60000] + '\n' + DANGER % ''}))

    def test_a_sealed_agent_that_runs_a_program_is_exported_after_its_approval(self):
        source = self.root / 'in'; write_blobs(source, sealed_blobs()); engine = Engine(self.root / 'ws')
        try:
            row = engine.prepare(source, 200); review = row['payload']['checks']['security_review']
            self.assertEqual((review['status'], row['payload']['checks']['shield']['raw']['status']), ('REVIEWED', 'FAIL'))
            self.assertIn('No execution sandbox configuration detected', [r['title'] for r in review['findings'] if r['disposition'] == 'NEEDS_APPROVAL'])
            engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token']); engine.apply(row['id']); engine.verify(row['id']); engine.export(row['id'], self.root / 'out')
            self.assertEqual(engine.get(row['id'])['state'], 'EXPORTED')
        finally: engine.close()


if __name__ == '__main__': unittest.main()
