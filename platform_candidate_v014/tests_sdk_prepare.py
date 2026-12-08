"""Developer SDK preparation and authored-fixture driver on Linux: what is refused before anything is written or started.

No network, no download and no SDK: preparation steps are doubles where a step would run. The real preparation and the
real fixture run are separate observations (see docs/LINUX_QUICKSTART.ko.md); this file only pins their gates, including
the reported failure: a Windows embeddable installation handed to the Linux driver used to end in
`PermissionError: [Errno 13] … runtime/python.exe` after the output folder was made.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from . import sdk_delivery, sdk_fixture_driver, sdk_prepare, sdk_targets
from .dependencies import digest, read_file

WINDOWS_LOCK = Path(__file__).absolute().parent.parent / 'docs' / 'AUTHORED_SDK_REQUIREMENTS.lock'
ON_314 = sys.version_info[:2] == (3, 14)


def prepare(argv):
    out = io.StringIO()
    with redirect_stdout(out): code = sdk_prepare.main(argv)
    return code, json.loads(out.getvalue())


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux preparation gates')
class LinuxPreparation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        x64 = patch.object(sdk_prepare.platform, 'machine', return_value='x86_64'); x64.start(); self.addCleanup(x64.stop)  # an arm64 host stops at the machine gate, pinned below

    def tearDown(self):
        os.chmod(self.root, 0o700); self.temp.cleanup()

    def refused(self, argv, code):
        result = prepare(argv)
        self.assertEqual((result[0], result[1]['status'], result[1]['written']), (2, 'REJECTED', False))
        self.assertTrue(result[1]['code'].startswith(code), result[1]['code'])
        return result[1]

    def test_unsupported_interpreter_machine_lock_and_output_are_refused_before_writing(self):
        target = self.root / 'sdk'
        here = '%d.%d' % sys.version_info[:2]
        with patch.dict(sdk_targets.TARGETS['langgraph'], python='3.99'): self.refused(['--output', str(target)], 'SDK_PREPARE_PYTHON_UNSUPPORTED')
        if here != '3.13': self.refused(['--output', str(target), '--target', 'crewai'], 'SDK_PREPARE_PYTHON_UNSUPPORTED: crewai needs CPython 3.13')
        self.refused(['--output', str(target), '--target', 'autogen'], 'SDK_PREPARE_TARGET_UNKNOWN')
        self.refused(['--output', str(target), '--python', str(self.root / 'no-python')], 'SDK_PREPARE_PYTHON_UNUSABLE')
        with patch.dict(sdk_targets.TARGETS['langgraph'], python=here), patch.object(sdk_prepare.platform, 'machine', return_value='aarch64'): self.refused(['--output', str(target)], 'SDK_PREPARE_MACHINE_UNSUPPORTED')
        if ON_314:
            self.refused(['--output', str(target), '--lock', str(WINDOWS_LOCK)], 'SDK_PREPARE_LOCK_NOT_REVIEWED')  # the Windows cp313 lock
            self.refused(['--output', str(self.root / 'missing' / 'sdk')], 'SDK_PREPARE_OUTPUT_PARENT_MISSING')
            (self.root / 'taken').mkdir(); self.refused(['--output', str(self.root / 'taken')], 'SDK_PREPARE_OUTPUT_EXISTS')
            if os.geteuid() != 0:
                locked = self.root / 'locked'; locked.mkdir(); os.chmod(locked, 0o500)
                note = self.refused(['--output', str(locked / 'sdk')], 'SDK_PREPARE_OUTPUT_NOT_WRITABLE')
                self.assertIn('sandbox', note['code']); os.chmod(locked, 0o700)
        self.assertLessEqual({p.name for p in self.root.iterdir()}, {'taken', 'locked'})  # only the folders the test made
        self.assertFalse(any((self.root / name / 'sdk').exists() for name in ('taken', 'locked')))

    def test_other_platforms_are_refused_without_writing(self):
        with patch.object(sdk_prepare.sys, 'platform', 'darwin'): self.refused(['--output', str(self.root / 'sdk'), '--lock', str(WINDOWS_LOCK)], 'SDK_PREPARE_PLATFORM_UNSUPPORTED')
        self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(ON_314, 'runs the gated path only on CPython 3.14')
    def test_steps_use_owned_pip_env_and_a_failure_keeps_the_folder(self):
        seen = []
        def fail_download(root, name, command, env):
            seen.append((name, command, env))
            if name == 'download': raise RuntimeError('SDK_PREPARE_STEP_FAILED: download exit 1; see owned download.log')
        with patch.object(sdk_prepare, 'step', side_effect=fail_download): code, out = prepare(['--output', str(self.root / 'sdk')])
        self.assertEqual((code, out['status']), (3, 'PREPARATION_FAILED')); self.assertTrue((self.root / 'sdk').is_dir())
        self.assertEqual([s[0] for s in seen], ['pip-env', 'venv', 'download'])
        self.assertEqual(seen[0][1][:4], [os.path.realpath(sys.executable), '-I', '-m', 'venv'])  # pip comes from ensurepip in an owned env, not the system interpreter
        download = seen[2][1]
        self.assertEqual(download[0], str(self.root / 'sdk' / 'pip-env' / 'bin' / 'python'))
        for flag in ('--isolated', '--no-cache-dir', '--require-hashes', '--only-binary=:all:', '--no-deps'): self.assertIn(flag, download)
        self.assertEqual(download[-1], str(sdk_prepare.LINUX_LOCK))
        self.assertEqual(seen[2][2]['HOME'], str(self.root / 'sdk' / 'tmp')); self.assertNotIn('PIP_INDEX_URL', seen[2][2]); self.assertEqual(seen[2][2]['PYTHONDONTWRITEBYTECODE'], '1')
        seen.clear()
        with patch.object(sdk_prepare, 'step', side_effect=fail_download): prepare(['--output', str(self.root / 'oa'), '--target', 'openai-agents'])
        self.assertEqual(seen[2][1][-1], str(sdk_targets.lock_path('openai-agents')))  # each target installs only its own reviewed lock

    @unittest.skipUnless(ON_314, 'runs the gated path only on CPython 3.14')
    def test_unverified_environment_is_not_reported_prepared(self):
        with patch.object(sdk_prepare, 'step'), patch.object(sdk_delivery, 'environment', side_effect=sdk_delivery.Blocked('SDK_ENVIRONMENT_MISSING')):
            code, out = prepare(['--output', str(self.root / 'sdk')])
        self.assertEqual((code, out['status'], out['code']), (3, 'PREPARATION_FAILED', 'SDK_ENVIRONMENT_MISSING'))
        self.assertFalse((self.root / 'sdk' / 'INSTALL_RECEIPT.json').exists())


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux driver gates')
class LinuxFixtureDriver(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name); self.install = self.root / 'sdk'; self.install.mkdir()

    def tearDown(self): self.temp.cleanup()

    def drive(self, code):
        output = self.root / 'evidence'
        with patch.object(sys, 'argv', ['driver', '--installation', str(self.install), '--output', str(output)]), \
             patch.object(sdk_fixture_driver.subprocess, 'run', side_effect=AssertionError('no interpreter may start')):
            with self.assertRaisesRegex(ValueError, code): sdk_fixture_driver.main()
        self.assertFalse(output.exists())  # refused before the output folder exists

    def receipt(self, **fields):
        (self.install / 'INSTALL_RECEIPT.json').write_text(json.dumps(fields), encoding='utf-8')

    def test_windows_embeddable_installation_is_refused_before_start(self):
        (self.install / 'runtime').mkdir(); (self.install / 'runtime' / 'python.exe').write_bytes(b'MZ')  # the reported PermissionError case
        self.drive('SDK_INSTALLATION_RECEIPT_MISSING')
        self.receipt(schema='foundry-sdk-test-install/1', runtime='3.13.16')
        self.drive('SDK_INSTALLATION_PLATFORM_MISMATCH')

    def test_lock_and_environment_must_match_before_start(self):
        self.receipt(schema=sdk_prepare.LINUX_SCHEMA, lock_sha256='0' * 64)
        self.drive('SDK_INSTALLATION_LOCK_MISMATCH')
        self.receipt(schema=sdk_prepare.LINUX_SCHEMA, lock_sha256=digest(read_file(sdk_delivery.LOCK)))
        self.drive('SDK_INSTALLATION_NOT_VERIFIED: SDK_ENVIRONMENT_MISSING')
        self.receipt(schema=sdk_prepare.LINUX_SCHEMA, sdk_target='openai-agents', lock_sha256=digest(read_file(sdk_delivery.LOCK)))
        self.drive('SDK_INSTALLATION_TARGET_UNSUPPORTED')  # the authored fixtures are LangGraph graphs


if __name__ == '__main__':
    unittest.main(verbosity=2)
