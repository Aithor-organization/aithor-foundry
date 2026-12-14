"""Installed-SDK check record of a job (Engine): GUI-run checks and linked result folders bound to the export pins.

Part of `python -m platform_candidate_v014.tests` (kept in its own file for size; also runnable alone). No display and no
installed SDK: the venv verification and the child are doubles (sdk_delivery.environment/run_child) while sdk_delivery.check
itself writes the real start marker, receipt and failure files. The same path on the real installed SDK is in tests_sdk.
"""
import json
import shutil
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch
from . import consumer, sdk_delivery
from .dependencies import Blocked, canonical, digest, inventory, json_bytes
from .engine import Engine
from .profile import propose
from . import tests as base  # module import: a bare Tests name here would run that suite again

PROBE = {'phase': 'sdk_import', 'event': 'socket.bind', 'caller': 'urllib3/util/connection.py:_has_ipv6', 'address': "('::1', 0)"}


def child_out(before, after, answer=None):
    """A child result in the shape run_child returns, matching the authored oracle unless `answer` replaces one output."""
    cases = json_bytes(before['fixtures.json'])
    def side(blobs, nodes, edges, order, guard):
        rejected = {'completed': False, 'error_type': 'ValueError', 'error': sdk_delivery.GUARD_ERROR}
        return {'source_sha256': digest(blobs['graph.py']), 'is_compiled_state_graph': True, 'compiled_type': 'CompiledStateGraph', 'nodes': nodes, 'edges': edges,
                'cases': [{'id': c['id'], 'completed': True, 'output': dict(c['input'], **c['expected']), 'node_order': order} for c in cases],
                'probes': [{'id': 'at-limit', 'completed': True, 'output': {}}] + [dict(rejected, id=i) if guard else {'id': i, 'completed': True, 'output': {}} for i in ('over-limit', 'non-string', 'null')]}
    out = {'denied_events': [PROBE], 'runtime': {'langgraph': '1.2.14'}, 'phases': {}, 'models': [], 'tools': [],
           'artifacts': {'original': side(before, ['__end__', '__start__', 'transform'], [['__start__', 'transform'], ['transform', '__end__']], ['transform'], False),
                         'candidate': side(after, ['__end__', '__start__', 'foundry_input_guard', 'transform'], [['__start__', 'foundry_input_guard'], ['foundry_input_guard', 'transform'], ['transform', '__end__']], ['foundry_input_guard', 'transform'], True)}}
    if answer is not None: out['artifacts']['candidate']['cases'][0]['output']['answer'] = answer
    return out


def doubles(source, child=None, error=None):
    """Context managers replacing only the venv verification and the child; check() and its files stay real."""
    before = inventory(source); after = propose(before, 1000)[1]
    def run_child(python, request, workdir, timeout=None, raw_dir=None, sdk_env=None):
        if error is not None: raise error
        return child or child_out(before, after), {'exit_code': 0, 'duration_seconds': 0.1, 'stdout': b'{}', 'stderr': b''}
    return patch.object(sdk_delivery, 'environment', return_value={'lock_sha256': '0' * 64, 'venv': 'double'}), patch.object(sdk_delivery, 'run_child', run_child)


class SdkCheckRecord(unittest.TestCase):
    T = base.Tests; setUp = T.setUp; tearDown = T.tearDown; prepare = T.prepare; approved = T.approved; ready = T.ready; package = T.package; del T

    def exported(self):
        out, pins = self.package(); return self.engine.list()[0]['id'], out, pins

    def run_check(self, job, **double):
        venv, house = self.root / 'venv', self.root / 'wheelhouse'; venv.mkdir(exist_ok=True); house.mkdir(exist_ok=True)
        env, child = doubles(self.source, **double)
        with env, child: return self.engine.run_sdk_check(job, venv, house)

    def test_comparison_is_derived_and_only_displayed_while_unchanged(self):
        from .review_view import sdk_text
        job, _, _ = self.exported()
        before = inventory(self.source)
        out = child_out(before, propose(before, 1000)[1], answer='different')
        for record in out['artifacts'].values():
            for case in record['cases']:
                case['elapsed_ns'] = 500
        check = self.run_check(job, child=out)
        comparison = check['comparison']
        self.assertEqual(comparison['matched'], 3)
        self.assertEqual(comparison['pairs'][0]['output'], 'DIFFERENT')
        self.assertEqual(comparison['invocation_total_ns']['original'], 2000)
        self.assertEqual(comparison['audit_events']['unassigned']['denied'], 1)
        view = lambda: sdk_text(self.engine, self.engine.get(job), self.engine.sdk_checks(job))
        self.assertIn('3/4', view())
        path = Path(check['file'])
        data = json.loads(path.read_bytes())
        data['comparison']['matched'] = 4
        path.write_bytes(canonical(data))
        self.assertNotIn('Output matches', view())
        with self.assertRaisesRegex(Blocked, 'CONTRADICTORY: comparison'):
            self.engine.sdk_result(path.parent)
        del data['comparison']
        self.assertIn('comparison', sdk_delivery.receipt_contradiction(data))
        data['observations']['original']['cases'][0]['elapsed_ns'] = True
        self.assertIn('malformed', sdk_delivery.receipt_contradiction(data))

    def test_legacy_receipts_and_incomplete_pairs(self):
        job, _, _ = self.exported()
        path = Path(self.run_check(job)['file'])
        data = json.loads(path.read_bytes())
        del data['comparison']
        path.write_bytes(canonical(data))
        self.assertNotIn('comparison', self.engine.sdk_result(path.parent))
        data['observations']['candidate']['cases'][0]['output']['answer'] = 'tampered'
        self.assertIn('matching outputs', sdk_delivery.receipt_contradiction(data))
        out = dict(artifacts=data['observations'], denied_events=[])
        cases = out['artifacts']['candidate']['cases']
        cases[0]['completed'] = False
        report = sdk_delivery.comparison(out, [])
        self.assertEqual(report['pairs'][0]['output'], 'INCOMPLETE')
        self.assertIsNone(report['invocation_total_ns'])
        self.assertFalse(sdk_delivery.comparison(out, ['candidate: SDK_CASES_INCOMPLETE'])['aligned'])
        cases.reverse()
        self.assertFalse(sdk_delivery.comparison(out, [])['aligned'])
        cases.pop()
        self.assertFalse(sdk_delivery.comparison(out, [])['aligned'])
        for record in out['artifacts'].values():
            record['cases'] = cases + cases
        self.assertFalse(sdk_delivery.comparison(out, [])['aligned'])

    def test_export_records_the_seven_consumer_pins(self):
        job, out, pins = self.exported(); recorded = self.engine.get(job)['export_pins']
        self.assertEqual(recorded, pins); self.assertEqual(consumer.consume(out, recorded)['status'], 'STATIC_A_PACKAGE_ADMITTED')

    def test_gui_run_records_the_receipt_with_its_job(self):
        job, out, pins = self.exported(); check = self.run_check(job); receipt = json.loads(Path(check['file']).read_bytes())
        self.assertEqual((check['outcome'], check['native_sdk_execution'], check['source'], check['events'], check['findings']), ('PASS_INSTALLED_SDK_FIXTURES', 'RUN_COMPLETED', 'gui_run', ['STARTED', 'RESULT'], []))
        self.assertEqual(Path(check['file']), self.engine.root / 'sdk-checks' / job / check['attempt'] / 'SDK_DELIVERY_RECEIPT.json')
        self.assertEqual((receipt['status'], receipt['package']['path'], receipt['package']['tree_sha256'], receipt['package']['producer_revision']), ('PASS_INSTALLED_SDK_FIXTURES', str(out), pins['tree_sha256'], pins['producer_revision']))
        self.assertEqual((check['tree_sha256'], check['observed_now'], check['qualifications']), (pins['tree_sha256'], 'UNCHANGED', receipt['qualifications'])); self.assertEqual(len(check['qualifications']), 1)
        mismatch = self.run_check(job, child=child_out(inventory(self.source), propose(inventory(self.source), 1000)[1], answer='x'))
        self.assertEqual(mismatch['outcome'], 'SDK_ORACLE_MISMATCH'); self.assertTrue(mismatch['findings'] and all(f.startswith('candidate: SDK_ORACLE_MISMATCH') for f in mismatch['findings']))
        self.assertEqual([c['outcome'] for c in self.engine.sdk_checks(job)], ['PASS_INSTALLED_SDK_FIXTURES', 'SDK_ORACLE_MISMATCH'])
        self.assertEqual(self.engine.get(job)['state'], 'EXPORTED')  # the job state machine is not touched
        listed = self.engine.sdk_checks(job); self.engine.close(); self.engine = Engine(self.root / 'work')  # a reopened store shows the same record
        self.assertEqual(self.engine.sdk_checks(job), listed)

    def test_gui_run_outcomes_are_recorded_by_kind(self):
        job, out, pins = self.exported()
        # Refused before any interpreter by the real venv check: recorded as REJECTED/NOT_RUN, and no output folder remains.
        rejected = self.engine.run_sdk_check(job, self.root / 'absent-venv', self.root / 'absent-wheelhouse')
        self.assertEqual((rejected['outcome'], rejected['native_sdk_execution'], rejected['file']), ('REJECTED', 'NOT_RUN', None)); self.assertFalse(Path(rejected['folder']).exists())
        self.assertTrue(rejected['code'].startswith('SDK_ENVIRONMENT_MISSING: no venv at '), rejected['code']); self.assertIn('separately prepared CPython 3.14', rejected['code']); self.assertNotIn('sdk_prepare --target', rejected['code'])
        failed = self.run_check(job, error=sdk_delivery.StartedFailure('SDK_RUN_TIMEOUT', {'stdout': b'partial', 'stderr': b'killed'}))
        self.assertEqual((failed['outcome'], failed['native_sdk_execution'], failed['code'], Path(failed['file']).name, failed['observed_now']), ('SDK_RUN_FAILED_AFTER_START', 'STARTED_RESULT_NOT_CONFIRMED', 'SDK_RUN_TIMEOUT', 'SDK_DELIVERY_FAILURE.json', 'UNCHANGED'))
        with self.assertRaisesRegex(OSError, 'disk gone'): self.run_check(job, error=OSError('disk gone'))
        with self.assertRaises(base.Interrupted): self.run_check(job, error=base.Interrupted())  # stands in for a process that ended mid-check
        errored, stopped = self.engine.sdk_checks(job)[-2:]
        self.assertEqual((errored['outcome'], errored['reason'], errored['error'], errored['events']), ('STARTED_RESULT_NOT_CONFIRMED', 'NO_RECORDED_RESULT', 'OSError: disk gone', ['STARTED', 'ERROR']))
        self.assertEqual((stopped['outcome'], stopped['reason'], stopped.get('error'), stopped['events']), ('STARTED_RESULT_NOT_CONFIRMED', 'NO_RECORDED_RESULT', None, ['STARTED']))
        self.assertTrue((Path(stopped['folder']) / 'SDK_RUN_STARTED.json').is_file())  # the record is not resolved from what the folder holds
        # A failure while reading the result back, or a read-back result naming another package, is recorded as an error, not a result.
        with patch.object(Engine, 'sdk_result', side_effect=OSError('read failed')), self.assertRaisesRegex(OSError, 'read failed'): self.run_check(job)
        other, _, other_pins = self.exported(); real = Engine.sdk_result
        with patch.object(Engine, 'sdk_result', lambda engine, folder: dict(real(engine, folder), tree_sha256=other_pins['tree_sha256'])), self.assertRaisesRegex(Blocked, 'SDK_RESULT_FOR_OTHER_PACKAGE'): self.run_check(job)
        for view, error in zip(self.engine.sdk_checks(job)[-2:], ('OSError: read failed', 'Blocked: SDK_RESULT_FOR_OTHER_PACKAGE')):
            self.assertEqual((view['outcome'], view['events'], view['error']), ('STARTED_RESULT_NOT_CONFIRMED', ['STARTED', 'ERROR'], error))

    def test_check_and_link_need_the_recorded_pins_of_an_exported_A_package(self):
        ready = self.ready()['id']; calls = (lambda j: self.engine.run_sdk_check(j, self.root / 'v', self.root / 'w'), lambda j: self.engine.link_sdk_check(j, self.root))
        for call in calls:
            with self.assertRaisesRegex(Blocked, 'SDK_CHECK_NEEDS_EXPORTED_A_PACKAGE'): call(ready)
        job, out, pins = self.exported()
        with self.assertRaisesRegex(Blocked, 'SDK_ENVIRONMENT_NOT_CHOSEN'): self.engine.run_sdk_check(job, '', ' ')
        with self.engine.db: self.engine.db.execute('UPDATE jobs SET export_pins=NULL WHERE id=?', (job,))  # an export made before pins were recorded
        for call in calls:
            with self.assertRaisesRegex(Blocked, 'SDK_CHECK_UNAVAILABLE_EXPORT_PINS_UNRECORDED'): call(job)
        self.assertEqual(self.engine.db.execute('SELECT COUNT(*) FROM installed_sdk_checks').fetchone()[0], 0); self.assertFalse((self.engine.root / 'sdk-checks').exists())

    def test_a_result_folder_is_linked_only_to_the_job_whose_pins_it_names(self):
        job, out, pins = self.exported(); check = self.run_check(job); folder = Path(check['file']).parent
        other, _, _ = self.exported()
        with self.assertRaisesRegex(Blocked, 'SDK_RESULT_FOR_OTHER_PACKAGE'): self.engine.link_sdk_check(other, folder)
        self.assertEqual(self.engine.sdk_checks(other), [])
        self.assertEqual(self.engine.link_sdk_check(job, folder), self.engine.sdk_checks(job)[0]); self.assertEqual(len(self.engine.sdk_checks(job)), 1)  # same file and bytes: not recorded twice
        separate = self.root / 'separate-run'; shutil.copytree(folder, separate); linked = self.engine.link_sdk_check(job, separate)
        self.assertEqual((linked['source'], linked['outcome'], linked['events'], linked['file']), ('linked_folder', 'PASS_INSTALLED_SDK_FIXTURES', ['LINKED'], str(separate / 'SDK_DELIVERY_RECEIPT.json')))
        # The record names a file, not its authenticity: later changes show at display time and rewrite nothing.
        (separate / 'SDK_DELIVERY_RECEIPT.json').write_bytes(b'{}'); self.assertEqual(self.engine.sdk_checks(job)[-1]['observed_now'], 'CHANGED')
        (separate / 'SDK_DELIVERY_RECEIPT.json').unlink(); latest = self.engine.sdk_checks(job)[-1]; self.assertEqual((latest['observed_now'], latest['outcome']), ('ABSENT', 'PASS_INSTALLED_SDK_FIXTURES'))
        marker = self.root / 'marker-only'; marker.mkdir(); shutil.copy(folder / 'SDK_RUN_STARTED.json', marker)
        self.assertEqual(self.engine.link_sdk_check(job, marker)['outcome'], 'STARTED_RESULT_NOT_CONFIRMED')

    def test_missing_ambiguous_or_malformed_result_folders_are_refused(self):
        job, out, pins = self.exported(); folder = Path(self.run_check(job)['file']).parent; receipt = json.loads((folder / 'SDK_DELIVERY_RECEIPT.json').read_bytes())
        def made(name, files):
            target = self.root / name; target.mkdir()
            for file, data in files.items(): (target / file).write_bytes(data if isinstance(data, bytes) else canonical(data))
            return target
        name = 'SDK_DELIVERY_RECEIPT.json'
        with self.subTest(code='symlink', target='link'):
            base.need_links(self); link = self.root / 'link'; link.symlink_to(folder, target_is_directory=True)
            with self.assertRaisesRegex(Blocked, 'symlink'): self.engine.link_sdk_check(job, link)
        for target, code in ((self.root / 'missing', 'SDK_RESULT_FOLDER_MISSING'), (made('empty', {}), 'SDK_RESULT_NOT_FOUND'),
                             (made('both', {name: receipt, 'SDK_DELIVERY_FAILURE.json': receipt}), 'SDK_RESULT_AMBIGUOUS'), (made('not-json', {name: b'{'}), 'SDK_RESULT_MALFORMED'),
                             (made('array', {name: [receipt]}), 'SDK_RESULT_MALFORMED'), (made('findings', {name: dict(receipt, findings='none')}), 'SDK_RESULT_MALFORMED'),
                             (made('not-run', {name: dict(receipt, native_sdk_execution='NOT_RUN')}), 'SDK_RESULT_MALFORMED'),
                             (made('status-rejected', {name: dict(receipt, status='REJECTED')}), 'SDK_RESULT_MALFORMED'), (made('status-started', {name: dict(receipt, status='STARTED_RESULT_NOT_CONFIRMED')}), 'SDK_RESULT_MALFORMED'),
                             (made('status-failed', {name: dict(receipt, status='SDK_RUN_FAILED_AFTER_START', findings=['x'])}), 'SDK_RESULT_MALFORMED'), (made('pass-findings', {name: dict(receipt, findings=['x'])}), 'SDK_RESULT_MALFORMED'),
                             (made('mismatch-no-findings', {name: dict(receipt, status='SDK_ORACLE_MISMATCH')}), 'SDK_RESULT_MALFORMED'), (made('schema', {name: dict(receipt, schema='other/1')}), 'SDK_RESULT_MALFORMED'),
                             (made('tree', {name: dict(receipt, package=dict(receipt['package'], tree_sha256=None))}), 'SDK_RESULT_MALFORMED')):
            with self.subTest(code=code, target=target.name), self.assertRaisesRegex(Blocked, code): self.engine.link_sdk_check(job, target)
        self.assertEqual(len(self.engine.sdk_checks(job)), 1)

    def test_a_receipt_whose_own_records_contradict_its_status_is_refused(self):
        # The status is not taken on its word: judge()'s code runs again over the records the receipt carries.
        job, out, pins = self.exported(); folder = Path(self.run_check(job)['file']).parent; good = json.loads((folder / 'SDK_DELIVERY_RECEIPT.json').read_bytes())
        case = good['observations']['candidate']['cases'][0]['id']
        def made(name, change):
            receipt = json.loads(json.dumps(good)); change(receipt); target = self.root / name; target.mkdir()
            (target / 'SDK_DELIVERY_RECEIPT.json').write_bytes(canonical(receipt)); return target
        def failed_case(r): r['observations']['candidate']['cases'][0] = {'id': case, 'completed': False, 'error_type': 'RuntimeError', 'error': 'boom'}
        def failed_load(r): r['observations']['original'] = {'source_sha256': r['observations']['original']['source_sha256'], 'load': {'completed': False, 'error_type': 'SyntaxError', 'error': 'x'}}
        def reported(status, *findings): return lambda r: r.update(status=status, findings=list(findings))
        refused = {
            'graph-phase denied attempt': lambda r: r['denied_events'].append({'phase': 'graph', 'event': 'socket.connect', 'caller': 'graph.py:transform'}),
            'import-phase attempt other than the probe': lambda r: r['denied_events'].append({'phase': 'sdk_import', 'event': 'subprocess.Popen', 'caller': 'x.py:y'}),
            'failed case': failed_case, 'failed load': failed_load,
            'guard not enforced': lambda r: r['observations']['candidate']['probes'][1].update(completed=True, output={}),
            'wrong node order': lambda r: r['observations']['candidate']['cases'][0].update(node_order=['transform']),
            'nonzero exit code': lambda r: r['child'].update(exit_code=1), 'package changed': lambda r: r['package'].update(unchanged_after_check=False),
            'model use': lambda r: r['models'].append('gpt'), 'qualification dropped': lambda r: r.update(qualifications=[]),
            'probe summary edited': lambda r: r['probe_summary']['candidate']['null'].update(error='other'),
            'unbound observations': lambda r: r['package']['executed_sha256'].update({'source/graph.py': '0' * 64}),
            'records missing': lambda r: r.pop('observations'),
            'probe reported twice': lambda r: r['observations']['candidate']['probes'].insert(1, {'id': 'over-limit', 'completed': True, 'output': {}}),
            'child timed out': lambda r: r['child'].update(killed_after_timeout=True),
            'unrequested failed probe': lambda r: (r['observations']['candidate']['probes'].append({'id': 'extra', 'completed': False, 'error_type': 'RuntimeError', 'error': 'boom'}),
                                                   r['probe_summary']['candidate'].update(extra={'completed': False, 'error_type': 'RuntimeError', 'error': 'boom'})),
            'original rejects admitted input': lambda r: (r['observations']['original']['probes'][0].update(completed=False, error_type='RuntimeError', error='x'),
                                                          r['probe_summary']['original'].update({'at-limit': {'completed': False, 'error_type': 'RuntimeError', 'error': 'x'}})),
            'finding without a record': reported('SDK_DENIED_EFFECT_ATTEMPTED', 'run: SDK_DENIED_EFFECT_ATTEMPTED graph socket.connect x'),
            'status not from the first finding': reported('SDK_GRAPH_STRUCTURE_MISMATCH', 'candidate: SDK_ORACLE_MISMATCH ' + case),
            'finding twice': reported('SDK_ORACLE_MISMATCH', 'candidate: SDK_ORACLE_MISMATCH ' + case, 'candidate: SDK_ORACLE_MISMATCH ' + case)}
        for name, change in refused.items():
            with self.subTest(name), self.assertRaisesRegex(Blocked, 'SDK_RESULT_CONTRADICTORY'): self.engine.link_sdk_check(job, made(name.replace(' ', '-'), change))
        self.assertEqual(len(self.engine.sdk_checks(job)), 1)
        # Consistent receipts stay accepted; what needs the authored oracle (a completed case's output) is taken as reported.
        def order(*findings): return lambda r: (r['observations']['candidate']['cases'][0].update(node_order=['transform']), reported(findings[0].split(' ')[1], *findings)(r))
        for name, change, outcome in (('oracle', reported('SDK_ORACLE_MISMATCH', 'candidate: SDK_ORACLE_MISMATCH ' + case), 'SDK_ORACLE_MISMATCH'),
                                      ('order', order('candidate: SDK_NODE_ORDER_MISMATCH ' + case), 'SDK_NODE_ORDER_MISMATCH'),
                                      ('order-and-oracle', order('candidate: SDK_ORACLE_MISMATCH ' + case), 'SDK_ORACLE_MISMATCH')):
            with self.subTest(name): self.assertEqual(self.engine.link_sdk_check(job, made('ok-' + name, change))['outcome'], outcome)
        # Every receipt check() writes is read back as written: failing children judged by the real judge() give RESULT rows, not ERROR.
        before = inventory(self.source); after = propose(before, 1000)[1]; attempt = {'phase': 'graph', 'event': 'socket.connect', 'caller': 'graph.py:transform'}
        def failing(change): child = child_out(before, after); change(child); return child
        def unloaded(c): c['artifacts']['original'] = {'source_sha256': c['artifacts']['original']['source_sha256'], 'load': {'completed': False, 'error_type': 'SyntaxError', 'error': 'x'}}
        def first(c): return c['artifacts']['candidate']['cases'][0]
        for change, status in ((unloaded, 'SDK_LOAD_FAILED'), (lambda c: c['denied_events'].extend([attempt, attempt]), 'SDK_DENIED_EFFECT_ATTEMPTED'),
                               (lambda c: c['artifacts']['candidate']['cases'].pop(0), 'SDK_CASES_INCOMPLETE'), (lambda c: first(c).update(node_order=['transform']), 'SDK_NODE_ORDER_MISMATCH'),
                               (lambda c: first(c).update(node_order=['transform'], output={}), 'SDK_ORACLE_MISMATCH'), (lambda c: c['artifacts']['candidate']['probes'][1].update(completed=True, output={}), 'SDK_GUARD_NOT_ENFORCED'),
                               (lambda c: c['artifacts']['original']['probes'][0].update(completed=False, error_type='RuntimeError', error='x'), 'SDK_ORIGINAL_REJECTS_ADMITTED_INPUT'),
                               (lambda c: c['artifacts']['candidate']['cases'].append(dict(first(c), output={})), 'SDK_ORACLE_MISMATCH'),
                               (lambda c: c['models'].append('gpt'), 'SDK_MODEL_OR_TOOL_USE_RECORDED'),
                               (lambda c: c['artifacts']['candidate']['cases'].extend([{'id': 'x: SDK_NODE_ORDER_MISMATCH y', 'completed': False, 'error_type': 'E', 'error': 'e'},
                                                                                       dict(first(c), id='x: SDK_NODE_ORDER_MISMATCH y', output={})]), 'SDK_ORACLE_MISMATCH')):  # a repeated case id: oracle mismatch, then incomplete
            with self.subTest(status): check = self.run_check(job, child=failing(change)); self.assertEqual((check['outcome'], check['events'], bool(check['findings'])), (status, ['STARTED', 'RESULT'], True))
        # The GUI run reads its own receipt back the same way: a contradiction there is an ERROR row, never a result.
        child = failing(lambda c: c['denied_events'].append(attempt))
        with patch.object(sdk_delivery, 'judge', return_value=('PASS_INSTALLED_SDK_FIXTURES', [])), self.assertRaisesRegex(Blocked, 'SDK_RESULT_CONTRADICTORY'): self.run_check(job, child=child)
        self.assertEqual(self.engine.sdk_checks(job)[-1]['events'], ['STARTED', 'ERROR'])

    def test_older_store_gains_an_empty_pin_column_and_record_table(self):
        work = self.root / 'older'; engine = Engine(work)
        try: self.package(engine); job = engine.list()[0]['id']
        finally: engine.close()
        db = sqlite3.connect(work / 'platform-ledger.sqlite'); columns = 'id,source,source_hash,payload,plan_hash,state,report_hash,export_path'
        with db: db.execute('DROP TABLE installed_sdk_checks'); db.execute('ALTER TABLE jobs DROP COLUMN export_pins')  # the store before pins and the check record existed
        before = [tuple(r) for r in db.execute('SELECT * FROM jobs ORDER BY rowid')]; db.close()
        engine = Engine(work)
        try:
            db = sqlite3.connect(work / 'platform-ledger.sqlite'); after = [tuple(r) for r in db.execute('SELECT ' + columns + ' FROM jobs ORDER BY rowid')]
            pins = [r[0] for r in db.execute('SELECT export_pins FROM jobs')]; rows = db.execute('SELECT COUNT(*) FROM installed_sdk_checks').fetchone()[0]; db.close()
            self.assertEqual((after, pins, rows), (before, [None], 0))
            with self.assertRaisesRegex(Blocked, 'SDK_CHECK_UNAVAILABLE_EXPORT_PINS_UNRECORDED'): engine.run_sdk_check(job, self.root / 'v', self.root / 'w')
            self.assertIsNone(engine.get(engine.prepare(self.source)['id'])['export_pins'])  # the named-column insert works on the migrated table
        finally: engine.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
