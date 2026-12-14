"""Closed test inputs only. Candidate execution belongs to the separate installed SDK suite."""
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from platform_candidate_v014 import (cli, consumer, input_rules, output_rules, preflight, profile, runtime_policy,
                                     sdk_delivery, sdk_entry_template, studio_b, usage_comparison)
from platform_candidate_v014.dependencies import Blocked, canonical, inventory, write_blobs
from platform_candidate_v014.engine import Engine
from tests.test_raw_static_delivery import blobs as raw
from tests.test_openai_static_delivery import blobs as flat
from tests.test_tool_static_delivery import tool_blobs
from tests.test_crewai_static_delivery import blobs as flow


def simple():
    cases = [{'id': str(i), 'input': {'input': s}, 'expected': {'answer': 'OK:' + s}}
             for i, s in enumerate(['', 'hello', '한글', 'Straße'])]
    return dict(raw(), **{'agent.py': b'def agent(state):\n    return {"answer": "OK:" + state["input"]}\n',
                         'fixtures.json': canonical(cases)})


class ThirdDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def export(self):
        engine = Engine(self.root / 'workspace')
        self.addCleanup(engine.close)
        write_blobs(self.root / 'tool', tool_blobs())
        row = engine.prepare(self.root / 'tool', 500, output_limit=100)
        job = row['id']
        review = engine.review(job)
        self.assertTrue(any('100' in s['text'] for s in review['sections'] if s['kind'] == 'input_rules'))
        engine.approve(job, 'APPROVE ' + row['plan_hash'], review['token'])
        engine.save(job)
        engine.export(job, self.root / 'out')
        return engine.get(job)

    def test_output_plan_report_handoff_policy_and_pins(self):
        row = self.export()
        package = inventory(self.root / 'out')
        bound = output_rules.describe(100)
        for item in (row['payload'], json.loads(package['verification.json']), json.loads(package['handoff.json'])['task'],
                     json.loads(package[runtime_policy.POLICY_FILE])['policy']['entrypoint'],
                     consumer.consume(row['export_path'], row['export_pins'])):
            self.assertEqual(item['output_guard'], bound)
        self.assertEqual(inventory(self.root / 'tool'), tool_blobs())

    def test_only_admitted_transforms_can_be_bounded(self):
        for original in (tool_blobs(), tool_blobs('google-adk'), flat(), raw()):
            name = 'tool.py' if 'tool.py' in original else 'agent.py'
            _, after, diff = profile.propose(original, 1024, invisible=True, output_limit=128)
            self.assertIn('Foundry output contract rejected', diff)
            report = profile.recheck(original, after, 1024, invisible=True, output_limit=128)
            self.assertEqual(report['output_guard'], output_rules.describe(128))
            tampered = dict(after)
            tampered[name] = after[name].replace(b'> 128', b'> 129')
            with self.assertRaises(Blocked):
                profile.recheck(original, tampered, 1024, invisible=True, output_limit=128)
            with self.assertRaisesRegex(Blocked, 'FIXTURE_REJECTED_BY_OUTPUT_GUARD'):
                profile.propose(original, 1024, output_limit=1)
        for k in (True, 0, 20001, 1.0, '12'):
            with self.assertRaises(Blocked):
                profile.propose(raw(), 1024, output_limit=k)
        with self.assertRaisesRegex(Blocked, 'UNSUPPORTED_PROFILE'):
            profile.propose(flow(), 1024, output_limit=100)

    def test_draft_is_separate_and_never_approved(self):
        src = self.root / 'raw'
        write_blobs(src, simple())
        def make(path):
            return cli.main(['studio-draft', str(src), '--out', str(path), '--workspace', str(self.root / 'store')],
                            io.StringIO(), io.StringIO())
        self.assertEqual(make(src / 'nested'), 2)
        self.assertEqual(make(self.root / 'draft'), 0)
        self.assertEqual(make(self.root / 'draft'), 2)
        draft = inventory(self.root / 'draft')
        self.assertEqual(set(draft), studio_b.FILES)
        admitted = studio_b.detect(draft)
        self.assertEqual(studio_b.run(admitted['definition'], {'input': '한글'}), {'value': 'OK:한글'})
        self.assertEqual(inventory(src), simple())
        for case in (raw(), dict(simple(), LICENSE=b'preserve me'), dict(simple(), **{'agent.py': b'import os'})):
            with self.assertRaises(Blocked):
                studio_b.from_raw(case)
        upper = simple()
        upper['agent.py'] = upper['agent.py'].replace(b'state["input"]', b'state["input"].upper()')
        cases = json.loads(upper['fixtures.json'])
        for c in cases:
            c['expected']['answer'] = c['expected']['answer'].upper()
        upper['fixtures.json'] = canonical(cases)
        with self.assertRaisesRegex(Blocked, 'DRAFT_OPERATOR'):
            studio_b.from_raw(upper)

    def test_paired_usage_does_not_assume_savings_or_quality(self):
        row = self.export()
        data = {'schema': 'foundry-usage/1'}
        for side, cost in [('original', 35), ('candidate', 23)]:
            case = dict(id='q1', model='fixture', input_sha256='a'*64, output_sha256='b'*64,
                        input_tokens=20, output_tokens=15, cost_usd_micros=cost, elapsed_ms=100)
            data[side] = dict(tree_sha256=row['export_pins'][side+'_tree'], cases=[case])
        result = usage_comparison.compare(row, data)
        self.assertEqual(result['candidate_minus_original']['cost_usd_micros'], -12)
        self.assertEqual(result['quality'], 'NOT_EVALUATED')
        self.assertFalse(result['release_authorized'])
        case.update(model='changed', output_sha256='d'*64)
        self.assertEqual(usage_comparison.compare(row, data)['status'], 'REVIEW_REQUIRED')
        for change in (dict(input_tokens=True), dict(output_tokens=-1), dict(id='q2'), dict(input_sha256='e'*64), dict(secret='no')):
            tampered = copy.deepcopy(data)
            tampered['candidate']['cases'][0].update(change)
            with self.assertRaises(Blocked):
                usage_comparison.compare(row, tampered)
        data['candidate']['cases'].append(case)
        with self.assertRaisesRegex(Blocked, 'DUPLICATE'):
            usage_comparison.compare(row, data)
        data['candidate']['tree_sha256'] = 'c'*64
        with self.assertRaisesRegex(Blocked, 'TREE'):
            usage_comparison.compare(row, data)

    def test_workspace_observation_uses_only_metadata(self):
        (self.root / 'nested').mkdir()
        self.assertEqual(sdk_delivery.observe_workspace(self.root, False)['directories'], 1)
        (self.root / 'nested' / 'file').write_bytes(b'abc')
        with self.assertRaisesRegex(Blocked, 'UNEXPECTED_RESIDUE'):
            sdk_delivery.observe_workspace(self.root, False)
        self.assertEqual(sdk_delivery.observe_workspace(self.root, True), {'files': 1, 'directories': 1, 'bytes': 3})

    def test_workspace_observation_rejects_hardlinks_even_when_scratch_is_allowed(self):
        original = self.root / 'original'
        original.write_bytes(b'abc')
        (self.root / 'alias').hardlink_to(original)
        with self.assertRaisesRegex(Blocked, 'SDK_WORKSPACE_SPECIAL_FILE'):
            sdk_delivery.observe_workspace(self.root, True)

    def test_expiry_and_future_policy_never_authorize(self):
        row = self.export()
        package = consumer.consume(row['export_path'], row['export_pins'])
        with patch.object(consumer, 'consume', return_value=package):
            for year, issue in [('2001', 'RUNTIME_POLICY_EXPIRED'), ('2098', 'RUNTIME_POLICY_NOT_YET_VALID')]:
                package['runtime_policy'].update(issued_at=year+'-01-01T00:00:00+00:00', expires_at=year+'-01-31T00:00:00+00:00')
                report = preflight.check(row)
                self.assertIn(issue, report['issues'])
                self.assertFalse(report['release_authorized'])

    def test_ascii_shortcut_keeps_all_range_boundaries(self):
        scope = {'LIMIT': 100}
        exec(sdk_entry_template.text_guard(100, True), scope)  # only the product's fixed template
        points = set(range(128)) | {p for a, b in input_rules.RANGES for p in (max(0,a-1), a, b, b+1)}
        for point in points:
            value = 'x' + chr(point)
            if input_rules.rejects(value):
                with self.assertRaises(ValueError):
                    scope['foundry_input_guard'](value)
            else:
                self.assertEqual(scope['foundry_input_guard'](value), value)
