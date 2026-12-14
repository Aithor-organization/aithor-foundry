"""Build SBOM and optional Authenticode signing (packaging/supply_chain.py) plus their build_program argument checks.

No PyInstaller build runs here; signtool is replaced by a recorder except in the one test that runs the real
`signtool verify` against an unsigned file (Windows with the SDK only).
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'packaging'))
import supply_chain as sc

RUNTIME = {'cpython': '3.12.10', 'tcl_tk': '8.6.15'}
ENV = {'altgraph': '0.17.4', 'pefile': '2024.8.26', 'pyinstaller': '6.22.3', 'pyinstaller-hooks-contrib': '2025.8'}
THUMB = 'a' * 40


class SbomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.exe = Path(self.tmp.name) / 'FoundryDeliveryCandidate.exe'; self.exe.write_bytes(b'MZ program bytes')

    def document(self, **change):
        args = dict(executable=self.exe, source_hashes={'platform_candidate_v014/engine.py': 'e' * 64, 'foundry/__init__.py': 'f' * 64},
                    pyinstaller_version='6.22.3', runtime=RUNTIME, environment=ENV, timestamp='2026-11-18T00:00:00Z')
        args.update(change)
        return sc.sbom(**args)

    def test_shape_is_cyclonedx_1_5(self):
        doc = self.document()
        self.assertEqual((doc['bomFormat'], doc['specVersion'], doc['version']), ('CycloneDX', '1.5', 1))
        self.assertRegex(doc['serialNumber'], r'^urn:uuid:[0-9a-f-]{36}$')
        self.assertEqual(doc['metadata']['component']['hashes'], [{'alg': 'SHA-256', 'content': sc.sha256(self.exe)}])
        refs = [c['bom-ref'] for c in doc['components']]
        self.assertEqual(len(refs), len(set(refs)))
        for ref in doc['dependencies'][0]['dependsOn']: self.assertIn(ref, refs)

    def test_carried_and_build_only_parts_are_separated(self):
        by_ref = {c['bom-ref']: c for c in self.document()['components']}
        for ref in ('cpython', 'tcl-tk', 'pyinstaller-bootloader', 'file:foundry/__init__.py', 'file:platform_candidate_v014/engine.py'):
            self.assertEqual(by_ref[ref]['scope'], 'required')
        self.assertEqual(by_ref['build:pefile'], {'type': 'library', 'bom-ref': 'build:pefile', 'name': 'pefile', 'version': '2024.8.26',
                                                  'purl': 'pkg:pypi/pefile@2024.8.26', 'scope': 'excluded',
                                                  'description': 'build interpreter inventory; runtime inclusion not established'})
        self.assertNotIn('build:pyinstaller', by_ref)  # listed once, as the carried bootloader
        self.assertEqual(by_ref['file:platform_candidate_v014/engine.py']['hashes'][0]['content'], 'e' * 64)

    def test_same_inputs_same_document_and_new_exe_new_serial(self):
        self.assertEqual(self.document(), self.document())
        first = self.document()['serialNumber']
        self.exe.write_bytes(b'MZ other bytes')
        self.assertNotEqual(self.document()['serialNumber'], first)

    def test_sidecar_file_and_receipt_fields(self):
        fields = sc.write_sbom(self.tmp.name, self.document())
        path = Path(self.tmp.name) / 'bom.cdx.json'
        self.assertEqual(fields, {'sbom': 'bom.cdx.json', 'sbom_format': 'CycloneDX 1.5 JSON', 'sbom_sha256': sc.sha256(path)})
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['bomFormat'], 'CycloneDX')

    def test_build_inventory_bound_to_receipt_and_program(self):
        files = {'module.py': 'd' * 64}
        record = dict(schema='foundry-independent-program-build/1', exe_sha256=sc.sha256(self.exe), source_hashes=files)
        record.update(sc.write_sbom(self.tmp.name, self.document(source_hashes=files)))
        path = Path(self.tmp.name) / 'BUILD_RECEIPT.json'
        path.write_text(json.dumps(record), encoding='utf-8')
        self.assertEqual(sc.verify_build(self.tmp.name, self.exe)['files'], 1)
        path.write_text(json.dumps(dict(record, source_hashes={})), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'SOURCE_MISMATCH'):
            sc.verify_build(self.tmp.name, self.exe)
        path.write_text(json.dumps(record), encoding='utf-8')
        self.exe.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'ARTIFACT_MISMATCH'):
            sc.verify_build(self.tmp.name, self.exe)
        self.exe.write_bytes(b'MZ program bytes')
        (path.parent / sc.SBOM_FILE).write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'ARTIFACT_MISMATCH'):
            sc.verify_build(self.tmp.name, self.exe)

    def test_live_build_environment_and_runtime(self):
        env = sc.build_environment()
        self.assertEqual(list(env), sorted(env))
        for name in env: self.assertEqual(name, name.lower())
        try: import tkinter  # noqa: F401  a build interpreter always has Tk (build_program copies its licence)
        except ImportError: self.skipTest('TKINTER_ABSENT: this interpreter has no tkinter, so it cannot build the program; runtime_versions did not run')
        self.assertEqual(sc.runtime_versions()['cpython'], sys.version.split()[0])

    def test_purl_normalizes_names(self):
        self.assertEqual(sc.purl('PyInstaller_Hooks.Contrib', '1'), 'pkg:pypi/pyinstaller-hooks-contrib@1')


class SigningArgsTests(unittest.TestCase):
    def test_not_requested_is_allowed_everywhere(self):
        for platform in ('win32', 'darwin', 'linux'): self.assertIsNone(sc.check_signing_args(None, None, platform))

    def test_requested_needs_windows_thumbprint_and_timestamp(self):
        self.assertIsNone(sc.check_signing_args(THUMB, 'http://timestamp.example', 'win32'))
        self.assertIn('Windows only', sc.check_signing_args(THUMB, 'http://ts', 'darwin'))
        self.assertIn('40-hex-digit', sc.check_signing_args('a' * 39, 'http://ts', 'win32'))
        self.assertIn('40-hex-digit', sc.check_signing_args('g' * 40, 'http://ts', 'win32'))
        self.assertIn('requires --timestamp-url', sc.check_signing_args(THUMB, None, 'win32'))
        self.assertIn('requires --timestamp-url', sc.check_signing_args(THUMB, 'ftp://ts', 'win32'))
        self.assertIn('requires --authenticode-sha1', sc.check_signing_args(None, 'http://ts', 'win32'))

    def test_explicit_signtool_must_exist(self):
        with self.assertRaisesRegex(RuntimeError, 'signtool not found'): sc.find_signtool(str(ROOT / 'no-such-signtool.exe'))


class AuthenticodeTests(unittest.TestCase):
    def recorder(self, verify_output):
        calls = []

        def run_tool(command, timeout, what):
            calls.append((command, what))
            return types.SimpleNamespace(stdout=verify_output if what == 'signtool verify' else 'Done Adding Additional Store', stderr='')
        return calls, run_tool

    def test_sign_then_verify_commands(self):
        calls, run_tool = self.recorder('서명 확인 완료')
        result = sc.authenticode('x.exe', THUMB, 'http://ts.example', 'signtool.exe', run_tool)
        self.assertEqual(calls[0], (['signtool.exe', 'sign', '/sha1', THUMB, '/fd', 'SHA256', '/tr', 'http://ts.example', '/td', 'SHA256', 'x.exe'], 'signtool sign'))
        self.assertEqual(calls[1], (['signtool.exe', 'verify', '/pa', '/tw', '/v', 'x.exe'], 'signtool verify'))
        self.assertEqual(result['codesign'], 'authenticode sha1:' + THUMB.upper()); self.assertTrue(result['authenticode']['timestamped'])

    def test_timestamp_warning_fails_the_build(self):
        from platform_candidate_v014.build_program import run_tool
        with self.assertRaisesRegex(RuntimeError, 'exit 2'):
            run_tool([sys.executable, '-c', 'raise SystemExit(2)'], 20, 'signtool verify')

    @unittest.skipUnless(sys.platform == 'win32', 'signtool is Windows only')
    def test_real_signtool_rejects_an_unsigned_file(self):
        try: tool = sc.find_signtool()
        except RuntimeError as exc: self.skipTest(str(exc))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'unsigned.exe'; target.write_bytes(b'MZ' + bytes(510))  # never signed
            proc = subprocess.run([tool, 'verify', '/pa', '/v', str(target)], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(proc.returncode, 0); self.assertNotIn('Successfully verified', proc.stdout)


class BuildProgramArgsTests(unittest.TestCase):
    def run_args(self, *args):
        return subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'platform_candidate_v014/build_program.py'), '--source', str(ROOT), '--output', str(ROOT / 'never-created'), *args],
                              capture_output=True, text=True, timeout=60)

    def test_signing_errors_stop_before_any_output_folder(self):
        for args, text in ((('--authenticode-sha1', 'xyz', '--timestamp-url', 'http://ts'), '40-hex-digit' if sys.platform == 'win32' else 'Windows only'),
                           (('--timestamp-url', 'http://ts'), 'requires --authenticode-sha1'),
                           (('--signtool', 'signtool.exe'), 'requires --authenticode-sha1')):
            proc = self.run_args(*args)
            self.assertEqual(proc.returncode, 2, proc.stderr); self.assertIn(text, proc.stderr)
        self.assertFalse((ROOT / 'never-created').exists())


if __name__ == '__main__':
    unittest.main()
