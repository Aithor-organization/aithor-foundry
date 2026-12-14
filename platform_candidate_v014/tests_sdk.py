"""Installed-SDK checks; need the hash-locked venv and wheelhouse and are NOT part of `platform_candidate_v014.tests`.

Set FOUNDRY_SDK_VENV and FOUNDRY_SDK_WHEELHOUSE (built from sdk_linux_cp314.lock, see docs/README.md). Without them every
test FAILS with SDK_NOT_RUN (never skips), so a missing SDK cannot be read as a pass. The authored first-party sources in
the negative tests are handed to run_child directly (test-only, bypassing admission) to show what the installed SDK and
the diagnostic hook observe; check() itself only executes profile-admitted bytes. No provider model is called.
"""
import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import sdk_delivery
from .dependencies import Blocked, cores, digest, inventory, read_file, tree_digest
from .engine import Engine
from .profile import propose
from .tests import fixtures


def installed():
    venv, house = os.environ.get('FOUNDRY_SDK_VENV'), os.environ.get('FOUNDRY_SDK_WHEELHOUSE')
    if not venv or not house: raise AssertionError('SDK_NOT_RUN: FOUNDRY_SDK_VENV/FOUNDRY_SDK_WHEELHOUSE not set; installed-SDK checks did not run and are not a pass')
    return Path(venv), Path(house)


def assert_clean_sdk_receipt(test, receipt):
    """A capability probe need not occur; every observed denial and qualification must still be accounted for."""
    test.assertEqual((receipt['status'], receipt['native_sdk_execution'], receipt['findings']),
                     ('PASS_INSTALLED_SDK_FIXTURES', 'RUN_COMPLETED', []))
    allowed = [{'phase': 'sdk_import', 'event': 'socket.bind', 'caller': 'urllib3/util/connection.py:_has_ipv6', 'address': address}
               for address in ("('::1', 0)", "('127.0.0.1', 0)")]
    test.assertIsInstance(receipt['denied_events'], list)
    expected = []
    for event in receipt['denied_events']:
        test.assertIn(event, allowed)  # graph-phase, other caller/address/event and malformed records are not tolerated
        expected.append('SDK_IMPORT_PROBE_DENIED: %s from %s during SDK import; urllib3 then treats IPv6 as unavailable. Graph-phase denied attempts are judged separately.' % (event['address'], event['caller']))
    test.assertEqual(receipt['qualifications'], expected)  # no missing, extra or unexplained qualifications


class SdkReceiptContract(unittest.TestCase):
    """Synthetic receipt boundaries only; no environment, SDK import or child execution."""
    @staticmethod
    def receipt(events=(), qualifications=()):
        return {'status': 'PASS_INSTALLED_SDK_FIXTURES', 'native_sdk_execution': 'RUN_COMPLETED', 'findings': [],
                'denied_events': list(events), 'qualifications': list(qualifications)}

    def test_absent_and_exact_import_probes_are_accepted(self):
        assert_clean_sdk_receipt(self, self.receipt())
        for address in ("('::1', 0)", "('127.0.0.1', 0)"):
            event = {'phase': 'sdk_import', 'event': 'socket.bind', 'caller': 'urllib3/util/connection.py:_has_ipv6', 'address': address}
            note = 'SDK_IMPORT_PROBE_DENIED: '+address+' from urllib3/util/connection.py:_has_ipv6 during SDK import; urllib3 then treats IPv6 as unavailable. Graph-phase denied attempts are judged separately.'
            assert_clean_sdk_receipt(self, self.receipt([event], [note]))

    def test_graph_and_other_denials_are_not_accepted(self):
        probe = {'phase': 'sdk_import', 'event': 'socket.bind', 'caller': 'urllib3/util/connection.py:_has_ipv6', 'address': "('::1', 0)"}
        for event in (dict(probe, phase='graph'), dict(probe, caller='other.py:f'), dict(probe, event='socket.connect'),
                      dict(probe, address="('0.0.0.0', 80)"), {}, 'socket.bind'):
            with self.subTest(event=event), self.assertRaises(AssertionError):
                assert_clean_sdk_receipt(self, self.receipt([event]))

    def test_failed_unconfirmed_and_unexplained_receipts_are_not_accepted(self):
        probe = {'phase': 'sdk_import', 'event': 'socket.bind', 'caller': 'urllib3/util/connection.py:_has_ipv6', 'address': "('::1', 0)"}
        for receipt in (dict(self.receipt(), status='SDK_ORACLE_MISMATCH'), dict(self.receipt(), native_sdk_execution='STARTED_RESULT_NOT_CONFIRMED'),
                        dict(self.receipt(), findings=['unexpected effect']), self.receipt(qualifications=['unexplained']), self.receipt([probe]),
                        dict(self.receipt(), denied_events=None)):
            with self.subTest(receipt=receipt), self.assertRaises(AssertionError):
                assert_clean_sdk_receipt(self, receipt)


class InstalledSdk(unittest.TestCase):
    def setUp(self):
        self.venv, self.house = installed(); self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.lock = sdk_delivery.lock_entries(read_file(sdk_delivery.LOCK)); self.source = fixtures(self.root); self.before = inventory(self.source)
        self.after = propose(self.before, 1000)[1]

    def tearDown(self): self.temp.cleanup()

    def child(self, candidate, timeout=sdk_delivery.TIMEOUT):
        work = self.root / ('w%d' % len(list(self.root.iterdir()))); work.mkdir()
        return sdk_delivery.run_child(self.venv / 'bin' / 'python', sdk_delivery.request_for(self.before, candidate, 1000, self.lock), work, timeout)[0]

    def test_exported_package_runs_on_the_installed_sdk(self):
        with patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            engine = Engine(self.root / 'work')
            try:
                row = engine.prepare(self.source); engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token']); engine.apply(row['id']); engine.verify(row['id'])
                out = self.root / 'pkg'; result = engine.export(row['id'], out)
                pins = {'manifest_sha256': digest((out / 'manifest.json').read_bytes()), 'tree_sha256': result['tree_sha256'], 'producer_revision': engine.boot, 'original_tree': tree_digest(self.before),
                        'candidate_tree': tree_digest(self.after), 'plan_sha256': row['plan_hash'], 'report_sha256': engine.db.execute('SELECT report_hash FROM jobs WHERE id=?', (row['id'],)).fetchone()[0]}
            finally: engine.close()
        receipt = sdk_delivery.check(out, pins, self.venv, self.house, self.root / 'sdk')
        assert_clean_sdk_receipt(self, receipt)
        self.assertEqual(receipt['sdk_runtime']['langgraph'], '1.2.14'); self.assertEqual(receipt['environment']['wheels_verified_by_lock_hash'], 38)
        comparison = receipt['comparison']
        self.assertTrue(comparison['aligned'])
        self.assertEqual(comparison['matched'], len(json.loads(self.before['fixtures.json'])))
        self.assertTrue(all(n > 0 for n in comparison['invocation_total_ns'].values()))
        self.assertFalse(comparison['probe_completed']['candidate']['over-limit'])
        self.assertTrue(comparison['probe_completed']['original']['over-limit'])
        self.assertEqual(receipt['observations']['candidate']['nodes'], ['__end__', '__start__', 'foundry_input_guard', 'transform'])
        self.assertEqual(receipt['probe_summary']['original']['over-limit'], {'completed': True})  # the disclosed behavior change is real on the SDK
        self.assertTrue((self.root / 'sdk/SDK_DELIVERY_RECEIPT.json').is_file())
        self.assertIsNone(sdk_delivery.receipt_contradiction(json.loads((self.root / 'sdk/SDK_DELIVERY_RECEIPT.json').read_bytes())))  # a real receipt agrees with its own records

    def test_engine_runs_the_check_for_its_job_and_records_the_receipt(self):
        # The GUI's path: Engine.run_sdk_check with the pins recorded at export, on the real installed SDK.
        with patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            engine = Engine(self.root / 'work')
            try:
                row = engine.prepare(self.source); engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token']); engine.apply(row['id']); engine.verify(row['id']); engine.export(row['id'], self.root / 'pkg')
                from . import preflight
                report = preflight.check(engine.get(row['id']), venv=self.venv, wheelhouse=self.house)
                self.assertEqual((report['sdk']['files'], report['sdk']['wheels']), ('VERIFIED', 38))
                self.assertEqual(report['issues'], ['SECURITY_REVIEW_REQUIRED'])
                check = engine.run_sdk_check(row['id'], self.venv, self.house); pins = engine.get(row['id'])['export_pins']; listed = engine.sdk_checks(row['id'])
            finally: engine.close()
        receipt = json.loads(Path(check['file']).read_bytes())
        assert_clean_sdk_receipt(self, receipt)
        self.assertEqual(check['comparison'], receipt['comparison'])
        self.assertEqual((check['outcome'], check['native_sdk_execution'], check['findings'], check['qualifications']),
                         (receipt['status'], receipt['native_sdk_execution'], receipt['findings'], receipt['qualifications']))
        self.assertEqual((check['tree_sha256'], check['producer_revision']), (pins['tree_sha256'], pins['producer_revision'])); self.assertEqual(listed, [check])
        self.assertEqual(Path(check['file']).parent.parent, self.root / 'work' / 'sdk-checks' / row['id'])

    def test_function_loss_and_missing_guard_are_observed_by_the_sdk(self):
        loss = dict(self.after, **{'graph.py': self.after['graph.py'].replace(b'.upper()', b'.lower()')})
        status, findings = sdk_delivery.judge(self.before, loss, 1000, self.child(loss))
        self.assertEqual(status, 'SDK_ORACLE_MISMATCH'); self.assertTrue(all(f.startswith('candidate: SDK_ORACLE_MISMATCH') for f in findings))
        status, findings = sdk_delivery.judge(self.before, self.before, 1000, self.child(self.before))
        self.assertEqual(status, 'SDK_GRAPH_STRUCTURE_MISMATCH'); self.assertEqual(sum('SDK_GUARD_NOT_ENFORCED' in f for f in findings), 3)

    def test_effect_attempts_are_denied_recorded_and_never_pass(self):
        source = (b'try:\n    open("written-by-fixture.txt", "w")\nexcept PermissionError:\n    pass\n' + self.after['graph.py'])
        out = self.child(dict(self.after, **{'graph.py': source}))
        self.assertIn({'phase': 'graph', 'side': 'candidate', 'event': 'open-for-write', 'caller': '<admitted candidate graph.py>:<module>', 'path': 'written-by-fixture.txt'}, out['denied_events']); self.assertFalse(any(p.name == 'written-by-fixture.txt' for p in self.root.rglob('*')))
        self.assertEqual(sdk_delivery.comparison(out, [])['audit_events']['candidate']['denied'], 1)
        self.assertEqual(sdk_delivery.judge(self.before, dict(self.after, **{'graph.py': source}), 1000, out)[0], 'SDK_DENIED_EFFECT_ATTEMPTED')
        # The tolerated import probe is tied to urllib3's code and the import phase: the same loopback probe from package code is a graph-phase
        # failure. In the graph phase socket creation is already denied (audited before the OS is asked), so the attempt is recorded the same
        # way whether or not an OS sandbox would refuse socket() itself, and swallowing the error does not make it pass.
        out = self.child(dict(self.after, **{'graph.py': b'import socket\nsocket.socket(socket.AF_INET6).bind(("::1", 0))\n'}))
        self.assertIn({'phase': 'graph', 'side': 'candidate', 'event': 'socket.__new__', 'caller': '<admitted candidate graph.py>:<module>', 'family': '10'}, out['denied_events']); self.assertEqual(out['artifacts']['candidate']['load']['error_type'], 'PermissionError')
        swallowed = b'try:\n    import socket\n    socket.socket()\nexcept PermissionError:\n    pass\n' + self.after['graph.py']
        out = self.child(dict(self.after, **{'graph.py': swallowed}))
        self.assertEqual([e for e in out['denied_events'] if e['phase'] == 'graph'], [{'phase': 'graph', 'side': 'candidate', 'event': 'socket.__new__', 'caller': '<admitted candidate graph.py>:<module>', 'family': '2'}])
        self.assertEqual(sdk_delivery.judge(self.before, dict(self.after, **{'graph.py': swallowed}), 1000, out)[0], 'SDK_DENIED_EFFECT_ATTEMPTED')
        # Name resolution without a socket object (gethostbyname/gethostbyaddr/getnameinfo) is a network attempt too, even when its error is swallowed.
        for call, event in (('socket.gethostbyname("localhost")', 'socket.gethostbyname'), ('socket.gethostbyaddr("127.0.0.1")', 'socket.gethostbyaddr'),
                            ('socket.getnameinfo(("127.0.0.1", 80), 0)', 'socket.getnameinfo')):
            lookup = ('try:\n    import socket\n    %s\nexcept OSError:\n    pass\n' % call).encode() + self.after['graph.py']
            out = self.child(dict(self.after, **{'graph.py': lookup}))
            self.assertIn(event, [e['event'] for e in out['denied_events'] if e['phase'] == 'graph'], call)
            self.assertEqual(sdk_delivery.judge(self.before, dict(self.after, **{'graph.py': lookup}), 1000, out)[0], 'SDK_DENIED_EFFECT_ATTEMPTED', call)
        out = self.child(dict(self.after, **{'graph.py': b'import socket\nsocket.create_connection(("127.0.0.1", 9), timeout=1)\n'}))
        self.assertTrue(any(e['phase'] == 'graph' and e['event'].startswith('socket.') for e in out['denied_events'])); self.assertEqual(out['artifacts']['candidate']['load']['error_type'], 'PermissionError')

    def test_timeout_and_environment_mismatch_are_reported_after_start(self):
        with self.assertRaisesRegex(sdk_delivery.StartedFailure, 'SDK_RUN_TIMEOUT'): self.child(dict(self.after, **{'graph.py': b'while True:\n    pass\n'}), timeout=5)
        work = self.root / 'lockdiff'; work.mkdir(); request = sdk_delivery.request_for(self.before, self.after, 1000, self.lock); request['lock']['langgraph'] = '1.2.19'
        with self.assertRaisesRegex(sdk_delivery.StartedFailure, 'SDK_CHILD_REFUSED: CHILD_ENVIRONMENT_MISMATCH'): sdk_delivery.run_child(self.venv / 'bin' / 'python', request, work)

    def test_real_environment_is_verified_and_non_venv_refused(self):
        got = sdk_delivery.environment(self.venv, read_file(sdk_delivery.LOCK), self.house)
        self.assertEqual((got['wheels_verified_by_lock_hash'], got['startup_hook_files']), (38, [])); self.assertEqual(got['site_files'], got['files_bound_to_locked_wheels'] + got['pip_metadata_files'])
        with self.assertRaisesRegex(Blocked, 'SDK_ENVIRONMENT_NOT_A_VENV'): sdk_delivery.environment('/usr', read_file(sdk_delivery.LOCK), self.house)


if __name__ == '__main__':
    unittest.main(verbosity=2)
