"""Optional OS human-presence check (platform_candidate_v014.human_presence) and its use by Engine.approve and
Engine.run_sdk_check. The OS prompt itself is never shown here: helpers are replaced by recorders, except in the
opt-in live test (FOUNDRY_TEST_LIVE_PRESENCE=1), which asks the person at this machine to confirm."""
import os
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import patch
from platform_candidate_v014 import human_presence as hp
from platform_candidate_v014.dependencies import Blocked
from tests.test_security_review import DeliveryBase, POSTURE, shield


def fixed(status):
    calls = []

    def presence(reason):
        calls.append(reason); return hp.result('test', status, 'recorded by the test')
    presence.calls = calls
    return presence


class HelperTests(unittest.TestCase):
    def test_interpret(self):
        self.assertEqual(hp.interpret('windows_hello', 'RESULT:Verified')['status'], 'VERIFIED')
        for line in ('RESULT:Canceled', 'RESULT:RetriesExhausted', 'RESULT:Declined:-2', 'RESULT:'):
            self.assertEqual(hp.interpret('m', line)['status'], 'DECLINED', line)
        for line in ('AVAILABILITY:NotConfiguredForUser', 'AVAILABILITY:-7', 'HELPER_ERROR:TypeLoadException', '', 'garbage'):
            self.assertEqual(hp.interpret('m', line)['status'], 'UNAVAILABLE', line)

    def test_linux_has_no_mechanism(self):
        self.assertEqual(hp.verify('x', platform='linux', run=self.fail)['status'], 'NOT_PROVIDED')

    def test_macos_without_command_line_tools_never_runs_the_swift_shim(self):
        missing = types.SimpleNamespace(returncode=2, stdout='', stderr='')
        with patch.object(hp.Path, 'is_file', return_value=True), patch.object(hp.subprocess, 'run', return_value=missing):
            seen = hp.verify('x', platform='darwin', run=self.fail)
        self.assertEqual((seen['mechanism'], seen['status']), ('macos_local_authentication', 'UNAVAILABLE'))

    def recorded_run(self, stdout):
        seen = {}

        def run(argv, **kw):
            script = Path(argv[-1]); seen.update(argv=argv, env=kw['env'], exists=script.is_file(), text=script.read_text(encoding='utf-8-sig'), path=script, timeout=kw['timeout'])
            return types.SimpleNamespace(stdout=stdout, stderr='', returncode=0)
        return seen, run

    @unittest.skipUnless(sys.platform == 'win32', 'the Windows helper path needs Windows PowerShell')
    def test_windows_helper_gets_reason_by_environment_and_a_fixed_script_file(self):
        seen, run = self.recorded_run('noise\nRESULT:Verified\n')
        result = hp.verify('Approve plan $(evil) "quoted"', platform='win32', run=run)
        self.assertEqual(result['status'], 'VERIFIED')
        self.assertEqual(seen['env'][hp.REASON_VAR], 'Approve plan $(evil) "quoted"')
        self.assertTrue(seen['exists']); self.assertEqual(seen['text'], hp.WINDOWS); self.assertFalse(seen['path'].exists())
        self.assertNotIn('evil', ' '.join(seen['argv'])); self.assertEqual(seen['argv'][-2], '-File')
        self.assertNotIn('-EncodedCommand', seen['argv']); self.assertEqual(seen['timeout'], hp.TIMEOUT)

    @unittest.skipUnless(sys.platform == 'win32', 'the Windows helper path needs Windows PowerShell')
    def test_timeout_is_a_refusal(self):
        def run(argv, **kw): raise subprocess.TimeoutExpired(argv, kw['timeout'])
        self.assertEqual(hp.verify('x', platform='win32', run=run)['status'], 'DECLINED')

    def test_engine_options(self):
        self.assertEqual(hp.engine_options({}), {}); self.assertEqual(hp.engine_options({hp.SETTING: 'off'}), {})
        self.assertEqual(hp.engine_options({hp.SETTING: 'ask'}), {'presence': hp.verify})
        self.assertEqual(hp.engine_options({hp.SETTING: ' Require '}), {'presence': hp.verify, 'require_presence': True})
        with self.assertRaisesRegex(ValueError, 'off, ask or require'): hp.engine_options({hp.SETTING: 'yes'})

    @unittest.skipUnless(os.environ.get('FOUNDRY_TEST_LIVE_PRESENCE') == '1', 'live OS prompt: set FOUNDRY_TEST_LIVE_PRESENCE=1 and answer it')
    def test_live_prompt(self):
        seen = hp.verify('Foundry test: confirm you are here')
        print('\nlive presence:', seen)
        self.assertIn(seen['status'], ('VERIFIED', 'DECLINED', 'UNAVAILABLE', 'NOT_PROVIDED'))


class EngineTests(DeliveryBase):
    def prepared(self):
        source = self.root / 'input'
        from platform_candidate_v014.dependencies import write_blobs, cores
        write_blobs(source, self.langgraph())
        with patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')):
            return self.engine.prepare(source, 1000)

    def test_not_configured_is_recorded_not_asked(self):
        row = self.prepared()
        principal = self.engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], self.engine.review(row['id'])['token'])
        self.assertEqual(principal['human_presence']['status'], 'NOT_REQUESTED')

    def test_verified_approval_carries_the_result(self):
        self.engine.presence = fixed('VERIFIED'); row = self.prepared()
        principal = self.engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], self.engine.review(row['id'])['token'])
        self.assertEqual(principal['human_presence']['status'], 'VERIFIED'); self.assertIn(row['plan_hash'][:16], self.engine.presence.calls[0])
        self.assertEqual(self.engine.get(row['id'])['state'], 'APPROVED')

    def test_declined_approval_changes_nothing(self):
        self.engine.presence = fixed('DECLINED'); row = self.prepared()
        with self.assertRaisesRegex(Blocked, 'HUMAN_PRESENCE_DECLINED'): self.engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], self.engine.review(row['id'])['token'])
        self.assertEqual(self.engine.get(row['id'])['state'], 'REVIEW_REQUIRED'); self.assertNotIn(row['id'], self.engine.approvals)

    def test_wrong_confirmation_is_refused_before_any_prompt(self):
        self.engine.presence = fixed('VERIFIED'); row = self.prepared()
        with self.assertRaisesRegex(Blocked, 'EXACT_CONFIRMATION_REQUIRED'): self.engine.approve(row['id'], 'APPROVE wrong')
        self.assertEqual(self.engine.presence.calls, [])

    def test_required_presence_refuses_unavailable(self):
        self.engine.presence = fixed('NOT_PROVIDED'); self.engine.require_presence = True; row = self.prepared()
        with self.assertRaisesRegex(Blocked, 'HUMAN_PRESENCE_NOT_PROVIDED'): self.engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], self.engine.review(row['id'])['token'])
        self.engine.require_presence = False
        self.assertEqual(self.engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], self.engine.review(row['id'])['token'])['human_presence']['status'], 'NOT_PROVIDED')

    def exported(self):
        source, row = self.job(self.langgraph(), [shield(POSTURE), shield(POSTURE)])
        self.export(source, row)
        return row['id']

    def test_sdk_run_declined_starts_nothing(self):
        job = self.exported(); self.engine.presence = fixed('DECLINED')
        with self.assertRaisesRegex(Blocked, 'HUMAN_PRESENCE_DECLINED'): self.engine.run_sdk_check(job, 'venv', 'wheels')
        self.assertEqual(self.engine.sdk_checks(job), []); self.assertFalse((self.engine.root / 'sdk-checks' / job).exists())

    def test_sdk_run_records_the_presence_result(self):
        job = self.exported(); self.engine.presence = fixed('VERIFIED')
        check = self.engine.run_sdk_check(job, self.root / 'no-venv', self.root / 'no-wheels')  # refused by sdk_delivery, but recorded
        self.assertEqual(check['human_presence']['status'], 'VERIFIED'); self.assertEqual(check['outcome'], 'REJECTED')
        self.assertEqual(self.engine.integrity['status'], 'OK')


if __name__ == '__main__':
    unittest.main()
