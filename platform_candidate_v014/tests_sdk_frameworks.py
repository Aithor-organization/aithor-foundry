"""Installed-SDK checks of the four source profiles; need prepared installations and are NOT part of `platform_candidate_v014.tests`.

Set FOUNDRY_SDK_INSTALLATIONS to a folder holding one sdk_prepare output per target, named by the target:
  python3.14 -m platform_candidate_v014.sdk_prepare --target openai-agents --output <dir>/openai-agents   (also pydantic-ai, google-adk)
  python3.14 -m platform_candidate_v014.sdk_prepare --target crewai --python <python3.13> --output <dir>/crewai
Without it, or with a target missing, the test FAILS with SDK_NOT_RUN (never skips), so a missing SDK cannot be read as a pass.
The journeys are the same Engine calls the desktop makes (prepare, approve, apply, verify, export, run the installed-SDK check,
reopen). The guard-removed cases hand an unguarded candidate to run_child directly (test-only, bypassing admission) to show the
installed SDK run is what catches it. No provider model is called.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import sdk_delivery, sdk_targets
from .dependencies import Blocked, canonical, inventory, json_bytes, read_file, write_blobs
from .engine import Engine

sys.path.insert(0, str(Path(__file__).absolute().parents[1]))  # the repository's tests/ package holds the authored workloads
from tests import test_crewai_static_delivery as crewai_cases, test_openai_static_delivery as openai_cases, test_tool_static_delivery as tool_cases

SOURCES = ('openai-agents', 'pydantic-ai', 'google-adk', 'crewai')


def review_tool(target):
    """A second, distinct tool workload: prefix only, no case change."""
    blobs = tool_cases.tool_blobs(target, '"Review draft:" + state["input"]'); cases = json_bytes(blobs['fixtures.json'])
    for case in cases: case['expected'] = {'answer': 'Review draft:' + case['input']['input']}
    return dict(blobs, **{'fixtures.json': canonical(cases)})


WORKLOADS = {'openai-agents': [openai_cases.blobs(task) for task in openai_cases.WORKLOADS],
             'pydantic-ai': [tool_cases.tool_blobs('pydantic-ai'), review_tool('pydantic-ai')],
             'google-adk': [tool_cases.tool_blobs('google-adk'), review_tool('google-adk')],
             'crewai': [crewai_cases.blobs(task) for task in crewai_cases.WORKLOADS]}
IMPORT_PROBE = 'SDK_IMPORT_PROBE_DENIED: %s from urllib3/util/connection.py:_has_ipv6 during SDK import; urllib3 then treats IPv6 as unavailable. Graph-phase denied attempts are judged separately.'


def installation(target):
    base = os.environ.get('FOUNDRY_SDK_INSTALLATIONS')
    if not base: raise AssertionError('SDK_NOT_RUN: FOUNDRY_SDK_INSTALLATIONS not set; installed-SDK checks of %s did not run and are not a pass' % target)
    root = Path(base) / target
    try: receipt = json_bytes(read_file(root / 'INSTALL_RECEIPT.json'))
    except (OSError, Blocked): raise AssertionError('SDK_NOT_RUN: no prepared %s installation at %s' % (target, root)) from None
    if receipt.get('sdk_target') != target: raise AssertionError('SDK_NOT_RUN: %s holds a %s installation' % (root, receipt.get('sdk_target')))
    blocked = sdk_targets.get(target)['loop_wakeup'] and sdk_delivery.local_wakeup()
    if blocked: raise AssertionError('SDK_NOT_RUN: this host or sandbox drops local socket-pair data (%s); the %s check refuses to start here' % (blocked, target))
    return root / 'venv', root / 'wheelhouse'


def assert_accounted(test, target, receipt):
    """PASS with no findings; every denial and qualification is one this target is known to produce."""
    test.assertEqual((receipt['status'], receipt['native_sdk_execution'], receipt['findings'], receipt['sdk_target'], receipt['models']),
                     ('PASS_INSTALLED_SDK_FIXTURES', 'RUN_COMPLETED', [], target, []))
    expected = []
    for event in receipt['denied_events']:
        test.assertEqual({k: event[k] for k in ('phase', 'event', 'caller')}, {'phase': 'sdk_import', 'event': 'socket.bind', 'caller': 'urllib3/util/connection.py:_has_ipv6'})
        expected.append(IMPORT_PROBE % event['address'])
    if target == 'openai-agents':  # the strict SDK schema refuses these before the callback; the guard is still proven by over-limit
        expected += ['SDK_REJECTED_BEFORE_GUARD: %s probe refused by openai-agents argument validation (ModelBehaviorError) before the Foundry guard ran' % p for p in ('non-string', 'null')]
    writes = receipt['scratch_writes'] if target != 'langgraph' else []
    if target == 'crewai':
        test.assertTrue(writes)
        for write in writes:  # only SDK code, only inside the private HOME/TMPDIR
            test.assertFalse(write['by'].startswith(('/', '..')), write); test.assertFalse(write['path'].startswith(('/', '..')), write)
        test.assertTrue(any(w['by'].startswith('crewai') for w in writes))
        test.assertTrue(all(type(w['count']) is int and w['count'] >= 1 for w in writes))
        test.assertEqual(sum(q.startswith('SDK_SCRATCH_WRITES: %d file writes ' % sum(w['count'] for w in writes)) for q in receipt['qualifications']), 1)
        expected += [q for q in receipt['qualifications'] if q.startswith('SDK_SCRATCH_WRITES: ')]
    else:
        test.assertEqual(writes, [])
    test.assertEqual(sorted(receipt['qualifications']), sorted(expected))


class InstalledSourceSdks(unittest.TestCase):
    def test_desktop_journey_runs_each_installed_sdk_and_reopens_the_result(self):
        for target in SOURCES:
            venv, house = installation(target)
            for number, before in enumerate(WORKLOADS[target]):
                with self.subTest(target=target, workload=number), tempfile.TemporaryDirectory(prefix='foundry-sdk-%s-' % target) as tmp:
                    root = Path(tmp); write_blobs(root / 'input', before); engine = Engine(root / 'store')
                    try:
                        row = engine.prepare(root / 'input', 1024); job = row['id']
                        self.assertEqual(sdk_targets.for_profile(row['payload']['profile']), target)
                        engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token']); engine.apply(job); engine.verify(job); engine.export(job, root / 'package')
                        package = inventory(root / 'package'); check = engine.run_sdk_check(job, venv, house)
                        self.assertEqual((check['outcome'], check['native_sdk_execution'], check['source']), ('PASS_INSTALLED_SDK_FIXTURES', 'RUN_COMPLETED', 'gui_run'))
                        receipt = json.loads(Path(check['file']).read_text(encoding='utf-8')); assert_accounted(self, target, receipt)
                        comparison = check['comparison']
                        self.assertEqual(comparison['matched'], len(json_bytes(before['fixtures.json'])))
                        self.assertTrue(all(n > 0 for n in comparison['invocation_total_ns'].values()))
                        self.assertFalse(comparison['probe_completed']['candidate']['over-limit'])
                        self.assertEqual(set(receipt['package']['executed_sha256']), {side + '/' + name for side in ('original', 'source') for name in sdk_targets.get(target)['files']})
                        self.assertEqual((receipt['sdk_env'], receipt['sdk_invocation']), (sdk_targets.get(target)['env'], sdk_delivery.INVOCATION[target]))
                        self.assertIsNone(sdk_delivery.receipt_contradiction(receipt))
                    finally: engine.close()
                    engine = Engine(root / 'store')
                    try:
                        self.assertEqual([c['outcome'] for c in engine.sdk_checks(job)], ['PASS_INSTALLED_SDK_FIXTURES']); self.assertEqual(engine.get(job)['state'], 'EXPORTED')
                        self.assertEqual(engine.link_sdk_check(job, Path(check['folder']))['file_sha256'], check['file_sha256'])  # the same bytes are not recorded twice
                    finally: engine.close()
                    self.assertEqual(inventory(root / 'input'), before); self.assertEqual(inventory(root / 'package'), package)

    def test_tool_output_limit_refuses_long_result_without_losing_fixtures(self):
        for target in SOURCES:
            if target == 'crewai':
                continue
            venv, house = installation(target)
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write_blobs(root / 'input', WORKLOADS[target][0])
                engine = Engine(root / 'store')
                try:
                    row = engine.prepare(root / 'input', 1024, output_limit=128)
                    job = row['id']
                    engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token'])
                    engine.save(job)
                    engine.export(job, root / 'package')
                    result = engine.run_sdk_check(job, venv, house)
                    self.assertEqual(result['outcome'], 'PASS_INSTALLED_SDK_FIXTURES', result)
                    receipt = json.loads(Path(result['file']).read_bytes())
                    self.assertEqual(receipt['probe_summary']['candidate']['at-limit']['error'], 'Foundry output contract rejected')
                    self.assertEqual(receipt['output_guard'], row['payload']['output_guard'])
                    self.assertEqual(receipt['workspace_observation']['files'], 0)
                finally:
                    engine.close()

    def test_a_candidate_without_its_guard_fails_under_the_installed_sdk(self):
        for target in SOURCES:
            venv, house = installation(target)
            with self.subTest(target=target), tempfile.TemporaryDirectory(prefix='foundry-sdk-unguarded-') as tmp:
                original = WORKLOADS[target][0]; lock = sdk_delivery.lock_entries(read_file(sdk_targets.lock_path(target)), target)
                sdk_delivery.environment(venv, read_file(sdk_targets.lock_path(target)), house, target)
                work = Path(tmp) / 'home'; work.mkdir()
                request = sdk_delivery.source_request_for(target, original, original, 1024, lock, work)  # the "candidate" is the unguarded original
                out, _ = sdk_delivery.run_child(venv.absolute() / 'bin' / 'python', request, work, sdk_env=sdk_targets.get(target)['env'], raw_dir=Path(tmp))
                status, findings = sdk_delivery.judge(original, original, 1024, out, target)
                self.assertNotEqual(status, 'PASS_INSTALLED_SDK_FIXTURES'); self.assertTrue(any('over-limit' in f for f in findings), findings)

    def test_a_venv_of_another_target_or_python_is_refused_before_it_starts(self):
        venv, house = installation('pydantic-ai'); _, own_house = installation('openai-agents')
        with tempfile.TemporaryDirectory(prefix='foundry-sdk-wrong-venv-') as tmp:
            root = Path(tmp)
            for name, target, house_used, pattern in (
                    ('both-other', 'openai-agents', house, 'SDK_WHEEL_MISSING_OR_HASH_MISMATCH: \\S+; the wheelhouse does not hold the openai-agents lock \\(select a separately prepared CPython 3\\.14 venv and wheelhouse matching the openai-agents lock\\)'),
                    ('venv-other', 'openai-agents', own_house, 'SDK_ENVIRONMENT_LOCK_MISMATCH: the venv does not hold exactly the openai-agents lock \\(select a separately prepared CPython 3\\.14 venv and wheelhouse matching the openai-agents lock\\)'),
                    ('python-other', 'crewai', house, 'SDK_ENVIRONMENT_PYTHON_UNSUPPORTED: crewai needs CPython 3.13, venv has 3\\.14\\S* \\(select a separately prepared CPython 3\\.13 venv and wheelhouse matching the crewai lock\\)')):
                base = root / name; base.mkdir(); write_blobs(base / 'input', WORKLOADS[target][0]); engine = Engine(base / 'store')
                try:
                    row = engine.prepare(base / 'input', 1024); job = row['id']
                    engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token']); engine.apply(job); engine.verify(job); engine.export(job, base / 'package')
                    check = engine.run_sdk_check(job, venv, house_used)
                    self.assertEqual((check['outcome'], check['native_sdk_execution']), ('REJECTED', 'NOT_RUN')); self.assertRegex(check['code'], pattern)
                    self.assertFalse(Path(check['folder']).exists())
                finally: engine.close()

    def test_a_host_that_drops_local_socket_data_refuses_event_loop_sdks_before_start(self):
        self.assertEqual({t for t, spec in sdk_targets.TARGETS.items() if spec['loop_wakeup']}, {'pydantic-ai', 'crewai'})
        with tempfile.TemporaryDirectory(prefix='foundry-sdk-wakeup-') as tmp:
            for target in ('pydantic-ai', 'crewai'):
                venv, house = installation(target); base = Path(tmp) / target; base.mkdir(); write_blobs(base / 'input', WORKLOADS[target][0]); engine = Engine(base / 'store')
                try:
                    row = engine.prepare(base / 'input', 1024); job = row['id']
                    engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token']); engine.apply(job); engine.verify(job); engine.export(job, base / 'package')
                    with patch.object(sdk_delivery, 'local_wakeup', return_value='PermissionError: [Errno 1] Operation not permitted'), \
                         patch.object(sdk_delivery, 'run_child', side_effect=AssertionError('child started')):
                        check = engine.run_sdk_check(job, venv, house)
                    self.assertEqual((check['outcome'], check['native_sdk_execution']), ('REJECTED', 'NOT_RUN'))
                    self.assertTrue(check['code'].startswith('SDK_HOST_LOCAL_SOCKETS_BLOCKED: this host or sandbox refuses data on a local AF_UNIX socket pair (PermissionError'), check['code'])
                    self.assertIn('Run the check outside the agent/OS sandbox; nothing was started', check['code']); self.assertFalse(Path(check['folder']).exists())
                finally: engine.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
