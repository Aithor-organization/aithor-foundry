"""Policy and closed conversion regressions. Never import an uploaded module."""
import io
import json
from pathlib import Path
import tempfile
import unittest

from platform_candidate_v014 import agent_policy, cli, consumer, profile, runtime_policy, studio_b
from platform_candidate_v014.dependencies import Blocked, canonical, inventory, write_blobs
from platform_candidate_v014.engine import Engine
from tests.test_sdk_entry import OPENAI, ADK
from tests.test_third_delivery import simple


def limits():
    return dict(max_output_tokens=64, max_tool_calls=1, handoffs=['billing'], tools={'weather': {'city': 5}})


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.src = self.root / 'input'
        write_blobs(self.src, OPENAI)

    def test_policy_review_and_receipt(self):
        policy = limits()
        engine = Engine(self.root / 'store')
        self.addCleanup(engine.close)
        row = engine.prepare(self.src, max_turns=3, output_limit=12, agent_policy=policy)
        job = row['id']
        policy['tools'].clear()
        review = engine.review(job, 'ko')
        self.assertIn('max_tool_calls', json.dumps(review))
        engine.approve(job, 'APPROVE ' + row['plan_hash'], review['token'])
        engine.save(job)
        engine.export(job, self.root / 'out')
        package = consumer.consume(self.root / 'out', engine.get(job)['export_pins'])
        self.assertEqual(package['agent_policy'], limits())
        blobs = inventory(self.root / 'out')
        self.assertEqual(json.loads(blobs[runtime_policy.POLICY_FILE])['policy']['entrypoint']['agent_policy'], limits())
        self.assertEqual(json.loads(blobs['handoff.json'])['task']['agent_policy'], limits())

    def test_decision_and_state_share_a_transaction(self):
        import sqlite3
        engine = Engine(self.root / 'store')
        self.addCleanup(engine.close)
        row = engine.prepare(self.src)
        job = row['id']
        engine.db.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON approval_log BEGIN SELECT RAISE(ABORT, 'full'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token'])
        self.assertNotIn(job, engine.approvals)
        self.assertEqual(engine.get(job)['state'], 'REVIEW_REQUIRED')
        engine.db.execute('DROP TRIGGER fail_insert')
        engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token'])
        self.assertEqual(engine.db.execute('SELECT decision FROM approval_log').fetchone()[0], 'APPROVED')
        engine.db.execute('DELETE FROM approval_log')
        with self.assertRaisesRegex(Blocked, 'LEDGER_INTEGRITY_BROKEN'):
            engine.save(job)

    def test_source_or_deadline_changed_during_prompt(self):
        engine = Engine(self.root / 'store')
        self.addCleanup(engine.close)
        for reason in ('ORIGINAL_CHANGED', 'APPROVAL_STATE_OR_EXPIRY'):
            def changed(prompt):
                if reason == 'ORIGINAL_CHANGED':
                    (self.src / 'agent.py').write_bytes(OPENAI['agent.py'] + b'\n# changed')
                else:
                    engine.deadlines[job] = 0
                return {'status': 'VERIFIED'}
            row = engine.prepare(self.src)
            job = row['id']
            engine.presence = changed
            with self.assertRaisesRegex(Blocked, reason):
                engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token'])
            self.assertNotIn(job, engine.approvals)

    def test_loop_needs_both_observations_and_does_not_pass_open_findings(self):
        from platform_candidate_v014.security_review import loop_metrics
        counts = dict(BLOCKING=0, NEEDS_APPROVAL=0, DELEGATED_TO_STUDIO=0, OPEN=2)
        review = dict(status='REVIEWED', baseline='COMPARED', counts=counts)
        case = dict(preserved_on_fixture=True, baseline_matches_oracle=True, candidate_matches_oracle=True)
        fixtures = dict(status='FIXTURE_EQUIVALENT', fixture_execution_performed=True, cases=[case])
        self.assertEqual(loop_metrics(fixtures, review), {'quality': 1, 'safety': 0})
        counts['OPEN'] = 0
        case['candidate_matches_oracle'] = False
        self.assertEqual(loop_metrics(fixtures, review), {'quality': 0, 'safety': 1})
        self.assertIsNone(loop_metrics({'status': 'SEALED_NOT_EVALUATED'}, review))
        self.assertIsNone(loop_metrics(fixtures, {'status': 'NOT_RUN'}))

    def test_cli_policy_file(self):
        path = self.root / 'policy.json'
        path.write_bytes(canonical(limits()))
        out = io.StringIO()
        self.assertEqual(cli.main(['inspect', str(self.src), '--limit', '100', '--workspace', str(self.root / 'store'),
                                  '--agent-policy', str(path), '--json'], out, io.StringIO()), 0)
        self.assertEqual(json.loads(out.getvalue())['agent_policy'], limits())
        path.write_bytes(b'{"tools":{},"tools":{}}')
        with self.assertRaises(Blocked):
            agent_policy.read(path)

    def test_modified_entry_fails_and_policy_is_opt_in(self):
        self.assertNotIn('run_measured', profile.propose(OPENAI, 100)[2])
        _, files, _ = profile.propose(OPENAI, 100, agent_policy=limits())
        self.assertIn(b'run_measured', files['foundry_entry.py'])
        files['foundry_entry.py'] = files['foundry_entry.py'].replace(b'used < policy', b'used <= policy')
        with self.assertRaises(Blocked):
            profile.recheck(OPENAI, files, 100, agent_policy=limits())

    def test_policy_unsupported_or_invalid_is_refused(self):
        with self.assertRaisesRegex(Blocked, 'AGENT_POLICY_UNSUPPORTED'):
            profile.propose(ADK, 100, agent_policy=limits())
        for change in [dict(max_output_tokens=True), dict(max_tool_calls=-1), dict(max_tool_calls=101),
                       dict(tools={'weather': {'region': 10}}), dict(tools={'unknown': {}}),
                       dict(tools={'weather': {'city': False}}), dict(handoffs=['billing']*2),
                       dict(handoffs=['missing']), dict(extra=True), dict(tools=[])]:
            with self.subTest(change=change), self.assertRaisesRegex(Blocked, 'AGENT_POLICY_INVALID'):
                profile.propose(OPENAI, 100, agent_policy={**limits(), **change})

    def test_closed_assignments_and_interpolation(self):
        raw = simple()
        raw['agent.py'] = b'def agent(state):\n    item = state["input"]\n    label = "OK:"\n    return {"answer": f"{label}{item}"}\n'
        draft, info = studio_b.from_raw(raw)
        self.assertFalse(info['source_executed'] or info['approval_transferred'])
        self.assertEqual(draft, studio_b.from_raw(simple())[0])
        for change in (b'item = state["input"].strip()', b'item = 1', b'item = state["input"]\n    item = ""',
                       b'unused = "x"\n    item = state["input"]', b'item = f"{state[\'input\']!s}"',
                       b'item = f"{state[\'input\']:10}"', b'item = state["input"]\n    print(item)'):
            with self.subTest(change=change), self.assertRaises(Blocked):
                studio_b.from_raw({**raw, 'agent.py': raw['agent.py'].replace(b'item = state["input"]', change)})
