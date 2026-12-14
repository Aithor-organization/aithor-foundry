"""Offline tests of the approval boundaries. Only the Docker adapter is substituted."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from platform_candidate_v014 import cli, consumer, optimization, sealed_container as docker
from platform_candidate_v014.dependencies import Blocked, canonical, cores, digest, inventory, write_blobs
from platform_candidate_v014.engine import Engine
from tests.test_sdk_entry import OPENAI


LOOP = b'\ndef request_each(model, cities):\n    return [model.invoke(city) for city in cities]\n'
TARGET = 'agent.py:request_each'


def fake_check(candidate, plan, pins, facts, limit, requirements, folder, cancel, *, preview):
    assert preview and 'foundry_entry.py' in candidate
    result = dict(outcome='GUARD_OBSERVED_IN_CONTAINER', findings=[], image=docker.IMAGES['3.14'],
                  tree_sha256=pins['candidate_tree'], producer_revision=pins['producer_revision'],
                  native_sdk_execution='RUN_IN_CONTAINER_NO_NETWORK',
                  child=dict(effects=dict(scratch_opens=0, process_attempts=0,
                                          import_network_attempts=0, outside_write_attempts=0)))
    raw = canonical(result)
    write_blobs(folder, {'result.json': raw, 'dependencies.json': b'{}'})
    return dict(result, file=str(folder / 'result.json'), file_sha256=digest(raw))


class ReviewBoundaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.src, self.out, self.store = (self.root / x for x in ('src', 'out', 'store'))
        self.blobs = {**OPENAI, 'agent.py': OPENAI['agent.py'] + LOOP}
        write_blobs(self.src, self.blobs)
        self.e = Engine(self.store)
        self.addCleanup(lambda: self.e and self.e.close())
        self.enterContext(patch.object(docker, 'docker_ready', return_value=True))
        self.run_check = self.enterContext(patch.object(docker, 'check_source', side_effect=fake_check))

    def prepare(self, **opts):
        row = self.e.prepare(self.src, 20, entry='agent:triage', **opts)
        self.job = row['id']
        self.hash = row['plan_hash']
        self.review = self.e.review(self.job)
        return row

    def cli_args(self, *argv):
        self.e.close()
        self.e = None
        return [*argv, self.job, '--workspace', str(self.store)]

    def preview(self):
        return self.e.preview_container(self.job, 'RUN ' + self.hash, self.review['token'])

    def test_preflight_is_bound_and_does_not_expose_environment_values(self):
        path = self.src / 'agent.py'
        path.write_bytes(path.read_bytes() + b'\nimport os\nkey = os.getenv("DEMO_FOR_REVIEW")\n')
        with patch.dict(os.environ, DEMO_FOR_REVIEW='never-include-this-value'):
            row = self.prepare(check_env=True)
        plan = row['payload']
        check = plan['checks']['readiness']
        self.assertEqual((check['candidate_hash'], check['stage']), (plan['candidate_hash'], 'BEFORE_APPROVAL'))
        self.assertEqual(check['environment']['status'], 'NAMES_ONLY')
        self.assertGreater(check['environment']['checked'], 0)
        self.assertNotIn('never-include-this-value', json.dumps(row))
        self.assertFalse(check['release_authorized'])
        self.run_check.assert_not_called()
        args = self.cli_args('preflight', '--json')
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(args, out, err), cli.EXIT_REFUSED, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())['plan_hash'], self.hash)
        self.assertEqual(cli.main(args + ['--policy-key', 'x'], io.StringIO(), err), cli.EXIT_REFUSED)
        self.assertIn('PREFLIGHT_SIGNATURE_REQUIRES_EXPORT', err.getvalue())

    def test_preview_requires_run_and_exact_token(self):
        self.prepare()
        self.assertTrue(self.review['preview_available'])
        for text, token in [('APPROVE ' + self.hash, self.review['token']), ('RUN ' + self.hash, 'stale')]:
            with self.assertRaises(Blocked):
                self.e.preview_container(self.job, text, token)
        with patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'test')):
            with self.assertRaisesRegex(Blocked, 'PREVIEW_REQUIRES_SECURITY_REVIEW'):
                self.preview()
        self.run_check.assert_not_called()

    def test_preview_expires_previous_review_and_requires_separate_approval(self):
        self.prepare()
        row = self.preview()
        self.assertEqual(self.e.get(self.job)['ledger_state'], 'REJECTED')
        self.assertNotEqual(self.hash, row['plan_hash'])
        self.assertEqual(row['state'], 'REVIEW_REQUIRED')
        self.assertFalse(self.out.exists())
        job = row['id']
        with self.assertRaisesRegex(Blocked, 'REVIEW_TOKEN_REQUIRED'):
            self.e.approve(job, 'APPROVE ' + row['plan_hash'], self.review['token'])
        review = self.e.review(job)
        self.assertFalse(review['preview_available'])
        self.e.approve(job, 'APPROVE ' + row['plan_hash'], review['token'])
        self.e.save(job)
        self.e.export(job, self.out)
        self.assertEqual(consumer.consume(self.out, self.e.get(job)['export_pins'])['status'],
                         'STATIC_A_PACKAGE_ADMITTED')
        self.assertEqual(inventory(self.src), self.blobs)

    def test_preview_evidence_cannot_be_replaced(self):
        self.prepare()
        row = self.preview()
        review = self.e.review(row['id'])
        Path(self.e.sdk_checks(self.job)[0]['file']).write_bytes(b'{}')
        with self.assertRaisesRegex(Blocked, 'PREVIEW_EVIDENCE_CHANGED'):
            self.e.approve(row['id'], 'APPROVE ' + row['plan_hash'], review['token'])

    def test_runtime_findings_retire_review_without_approval(self):
        self.prepare()
        def fail(*args, **kwargs):
            return dict(fake_check(*args, **kwargs), outcome='GUARD_FINDINGS', findings=['process_attempts'])
        self.run_check.side_effect = fail
        with self.assertRaisesRegex(Blocked, 'PREVIEW_FAILED'):
            self.preview()
        self.assertEqual(self.e.get(self.job)['ledger_state'], 'REJECTED')
        self.assertEqual(self.e.sdk_checks(self.job)[0]['findings'], ['process_attempts'])
        self.assertFalse(self.out.exists())

    def test_batch_is_a_new_input_and_cannot_overwrite(self):
        self.prepare()
        args = cli.parser().parse_args(self.cli_args('optimize', '--batch-function', TARGET, '--out', str(self.out)))
        with self.assertRaises(cli.NotApproved):
            cli.optimize(args, io.StringIO(), interactive=False)
        with self.assertRaises(cli.NotApproved):
            cli.optimize(args, io.StringIO(), lambda _: 'APPROVE ' + self.hash, True)
        self.assertFalse(self.out.exists())
        out = io.StringIO()
        self.assertEqual(cli.optimize(args, out, lambda prompt: prompt.splitlines()[0], True), cli.EXIT_OK)
        self.assertIn('DRAFT_REQUIRES_NEW_REVIEW', out.getvalue())
        self.assertIn(b'return model.batch(cities) if cities else []', inventory(self.out)['agent.py'])
        self.assertEqual(inventory(self.src), self.blobs)
        self.assertEqual(set(inventory(self.out)), set(self.blobs))
        with self.assertRaisesRegex(Blocked, 'EXPORT_DESTINATION_EXISTS'):
            cli.optimize(args, io.StringIO(), interactive=True)
        self.e = Engine(self.store)
        self.e._intact()
        self.assertEqual(self.e.get(self.job)['state'], 'REVIEW_REQUIRED')
        self.assertEqual(self.e.prepare(self.out, 20, entry='agent:triage')['state'], 'REVIEW_REQUIRED')
        self.run_check.assert_not_called()

    def test_draft_binds_destination_and_source(self):
        self.prepare()
        proposal, _ = optimization.propose(self.e, self.job, TARGET, self.out)
        consent = 'OPTIMIZE ' + proposal['proposal_hash']
        with self.assertRaisesRegex(Blocked, 'PROPOSAL_CHANGED'):
            optimization.apply(self.e, dict(proposal, destination=str(self.root / 'other')), consent)
        (self.src / 'agent.py').write_bytes(self.blobs['agent.py'] + b'\n')
        with self.assertRaisesRegex(Blocked, 'ORIGINAL_CHANGED'):
            optimization.apply(self.e, proposal, consent)
        self.assertFalse(self.out.exists())

    def test_usage_no_claim_for_changed_outputs_models_or_cost_increases(self):
        self.prepare()
        plan, _ = optimization.propose(self.e, self.job, TARGET, self.out)
        self.assertIsNone(plan['usage'])
        case = dict(id='one', model='demo', input_sha256='a'*64, output_sha256='b'*64,
                    cost_usd_micros=2, input_tokens=1, output_tokens=2, elapsed_ms=3)
        data = {'schema': 'foundry-usage/1'}
        for side, tree in plan['trees'].items():
            data[side] = dict(tree_sha256=tree, cases=[case.copy()])
        for change in (dict(cost_usd_micros=3), dict(model='other'), dict(output_sha256='c'*64)):
            data['candidate']['cases'] = [{**case, 'cost_usd_micros': 1, **change}]
            review, _ = optimization.propose(self.e, self.job, TARGET, self.out, data)
            self.assertFalse(review['usage']['cost_reduction_in_supplied_records'])
            with self.assertRaisesRegex(Blocked, 'USAGE_REVIEW_REQUIRED'):
                optimization.apply(self.e, review, 'OPTIMIZE ' + review['proposal_hash'], data)
        data['candidate']['cases'] = [dict(case, cost_usd_micros=1)]
        review, _ = optimization.propose(self.e, self.job, TARGET, self.out, data)
        self.assertTrue(review['usage']['cost_reduction_in_supplied_records'])
        self.assertFalse(review['release_authorized'])
        self.assertFalse(self.out.exists())

    def test_rewrite_refuses_loop_filters_decorators_and_shadowing(self):
        for code in (LOOP.replace(b'cities]', b'cities if city]'), b'@decorator' + LOOP,
                     LOOP.replace(b'city', b'model')):
            with self.assertRaises(Blocked):
                optimization.rewrite({'agent.py': code}, TARGET)

    def test_reuse_option_is_pinned_to_proposal_and_apply(self):
        self.prepare()
        args = cli.parser().parse_args(['optimize', self.job, '--batch-function', TARGET,
                                        '--reuse-identical', '--json', '--workspace', str(self.store)])
        self.assertTrue(args.reuse_identical)
        regular, _ = optimization.propose(self.e, self.job, TARGET, self.out)
        reused, _ = optimization.propose(self.e, self.job, TARGET, self.out, reuse_identical=True)
        self.assertNotEqual(regular['proposal_hash'], reused['proposal_hash'])
        self.assertTrue(reused['reuse_identical'])
        with self.assertRaisesRegex(Blocked, 'PROPOSAL_CHANGED'):
            optimization.apply(self.e, dict(reused, reuse_identical=False),
                               'OPTIMIZE ' + reused['proposal_hash'])
        optimization.apply(self.e, reused, 'OPTIMIZE ' + reused['proposal_hash'])
        self.assertIn(b'batch_unique', inventory(self.out)['agent.py'])
        self.assertEqual(inventory(self.src), self.blobs)

    def test_shell_aliases_and_popen_need_blocked_original(self):
        example = Path(__file__).resolve().parents[1] / 'examples/unsafe-shell-agent/input'
        original = inventory(example)
        original['graph.py'] = original['graph.py'].replace(b'\r\n', b'\n')
        variants = (
            original['graph.py'].replace(b'import subprocess', b'import subprocess as sp')
                                .replace(b'subprocess.run(', b'sp.run('),
            original['graph.py'].replace(b'import subprocess', b'import os')
                                .replace(b'    out = subprocess.run(state["input"], shell=True, capture_output=True, text=True)\n    return {"answer": out.stdout}',
                                         b'    return {"answer": os.popen(state["input"]).read()}'),
        )
        for index, graph in enumerate(variants):
            with self.subTest(index=index):
                source = self.root / f'variant-{index}'
                write_blobs(source, {**original, 'graph.py': graph})
                row = self.e.prepare(source, 200)
                self.assertEqual(row['payload']['checks']['security_review']['status'], 'BLOCKED')
                destination = self.root / f'repaired-{index}'
                draft, _ = optimization.propose(self.e, row['id'], 'graph.py:transform', destination,
                                                 operation='upper', prefix='RESULT: ')
                optimization.apply(self.e, draft, 'REPAIR ' + draft['proposal_hash'])
                self.assertEqual(inventory(source)['graph.py'], graph)
                self.assertNotIn(b'popen', inventory(destination)['graph.py'])
                self.assertEqual(self.e.get(row['id'])['ledger_state'], 'REVIEW_REQUIRED')

    def test_repair_uses_only_passing_examples_and_never_unblocks_original(self):
        example = Path(__file__).resolve().parents[1] / 'examples/unsafe-shell-agent/input'
        before = inventory(example)
        row = self.e.prepare(example, 200)
        job = row['id']
        self.assertEqual(row['payload']['checks']['security_review']['status'], 'BLOCKED')
        self.assertFalse(self.e.review(job)['preview_available'])
        with self.assertRaises(Blocked):
            optimization.propose(self.e, job, 'graph.py:transform', self.out, operation='lower', prefix='RESULT: ')
        self.assertFalse(self.out.exists())
        draft, _ = optimization.propose(self.e, job, 'graph.py:transform', self.out, operation='upper', prefix='RESULT: ')
        with self.assertRaisesRegex(Blocked, 'EXACT_CONFIRMATION_REQUIRED'):
            optimization.apply(self.e, draft, 'OPTIMIZE ' + draft['proposal_hash'])
        optimization.apply(self.e, draft, 'REPAIR ' + draft['proposal_hash'])
        self.assertNotIn(b'subprocess', inventory(self.out)['graph.py'])
        self.assertEqual(inventory(example), before)
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_BLOCKING'):
            self.e.approve(job, 'APPROVE ' + row['plan_hash'], None)
        new = self.e.prepare(self.out, 200)
        self.assertEqual(new['payload']['checks']['security_review']['status'], 'REVIEWED')
        self.assertTrue(self.e.review(new['id'])['preview_available'])
        self.run_check.assert_not_called()

    def test_handoff_gate_refuses_missing_evidence_and_detects_post_export_edits(self):
        from platform_candidate_v014 import preflight
        self.prepare()
        with self.assertRaisesRegex(Blocked, 'PREFLIGHT_EVIDENCE_REQUIRES_EXPORT'):
            preflight.handoff(self.e, self.job)
        row = self.preview()
        job = row['id']
        self.e.approve(job, 'APPROVE ' + row['plan_hash'], self.e.review(job)['token'])
        self.e.save(job)
        self.e.export(job, self.out)
        result = preflight.handoff(self.e, job, check_env=True)
        self.assertEqual(result['handoff_evidence'], 'INCOMPLETE')
        self.assertFalse(result['release_authorized'])
        self.assertIn('POLICY_SIGNATURE_REQUIRED', result['issues'])
        self.assertIn('REVOCATION_CHECK_REQUIRED', result['issues'])
        self.assertIn('VERIFIED_SDK_REQUIRED', result['issues'])
        self.assertNotIn('DOCKER_PREVIEW_REQUIRED', result['issues'])
        # Unit-test aggregation only. Signature, environment and SDK verifiers
        # have their own integration tests. This is not a signed deployment.
        prepared = dict(result, issues=[], sdk={'files': 'VERIFIED'}, runtime_policy={
            'detached_signature': {'status': 'VALID', 'revocation': 'NOT_IN_LOCAL_LIST'}})
        with patch.object(preflight, 'check', return_value=prepared):
            complete = preflight.handoff(self.e, job, check_env=True)
        self.assertEqual(complete['handoff_evidence'], 'COMPLETE')
        self.assertFalse(complete['release_authorized'])
        Path(self.e.sdk_checks(self.job)[0]['file']).with_name('dependencies.json').write_bytes(b'[]')
        with self.assertRaisesRegex(Blocked, 'PREVIEW_EVIDENCE_CHANGED'):
            preflight.handoff(self.e, job)

    def test_handoff_without_preview_is_refused_in_cli(self):
        row = self.prepare()
        self.e.approve(self.job, 'APPROVE ' + row['plan_hash'], self.review['token'])
        self.e.save(self.job)
        self.e.export(self.job, self.out)
        args = self.cli_args('preflight', '--json', '--require-evidence')
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(args, out, err), cli.EXIT_REFUSED, err.getvalue())
        self.assertIn('DOCKER_PREVIEW_REQUIRED', json.loads(out.getvalue())['issues'])
