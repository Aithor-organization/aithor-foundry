"""Regression journeys on authored fixtures. No input modules are imported."""
import json
import tempfile
import unittest
from pathlib import Path

from platform_candidate_v014 import consumer, diagnostics, input_rules, profile, sdk_entry_template
from platform_candidate_v014 import sealed_container, tests_sealed
from platform_candidate_v014.dependencies import Blocked, canonical, digest, inventory, tree_digest, write_blobs
from platform_candidate_v014.engine import Engine
from platform_candidate_v014.tests_intake import ACCEPTED
from platform_candidate_v014.tests_sealed_container import PASSING
from tests import test_sdk_entry as sdk
from tests.test_raw_static_delivery import blobs as raw


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.engine = Engine(self.base / 'work')
        self.addCleanup(self.engine.close)
        self.serial = 0

    def deliver(self, files, **options):
        self.serial += 1
        source = self.base / ('input-%d' % self.serial)
        out = self.base / ('package-%d' % self.serial)
        write_blobs(source, files)
        row = self.engine.prepare(source, 1024, **options)
        job = row['id']
        review = self.engine.review(job)
        self.assertIn('diagnostics', [item['kind'] for item in review['sections']])
        self.engine.approve(job, 'APPROVE ' + row['plan_hash'], review['token'])
        self.engine.save(job)
        self.engine.export(job, out)
        pins = self.engine.get(job)['export_pins']
        self.assertEqual(inventory(source), inventory(out / 'original'))
        result = consumer.consume(out, pins)
        self.assertEqual(result['status'], 'STATIC_A_PACKAGE_ADMITTED')
        self.assertEqual(result['profile'], row['payload']['profile'])
        self.assertEqual(result['diagnostics'], row['payload']['diagnostics'])
        return result, out, pins

    def test_metadata_does_not_change_the_profile_or_prevent_consumption(self):
        for name, files in dict(ACCEPTED, raw=raw()).items():
            original = files['pyproject.toml']
            variants = [original + extra for extra in (b'\ndescription="Example"\n',
                        b'\n[tool.example]\nenabled=true\n',
                        b'\n[build-system]\nrequires=["setuptools"]\nbuild-backend="setuptools.build_meta"\n')]
            if name != 'raw':
                self.assertIn(b'==', original)
                variants.append(original.replace(b'==', b'>='))
            for changed in variants:
                with self.subTest(name=name, change=changed):
                    result, out, _ = self.deliver({**files, 'pyproject.toml': changed})
                    self.assertEqual(result['profile'], profile.detect(files)['profile'])
                    self.assertEqual((out / 'source/pyproject.toml').read_bytes(), changed)

    def test_sealed_entries_only_establish_structure(self):
        two = dict(sdk.OPENAI, **{'agent.py': sdk.OPENAI['agent.py'].replace(b'handoffs=[billing], ', b'')})
        for files in (tests_sealed.blobs(), sdk.OPENAI, sdk.PYDANTIC, sdk.ADK, sdk.CREWBASE, sdk.LANGGRAPH_SRC, two):
            with self.subTest(project=files['pyproject.toml']):
                result, out, pins = self.deliver(files, entry='agent:billing' if files is two else None)
                self.assertEqual(result['fixture_status'], 'SEALED_NOT_EVALUATED')
                self.assertIsNone(result['runtime'])
                self.assertFalse(result['package_python_imported_or_executed'])
                self.assertEqual(result['native_sdk_execution'], 'NOT_RUN')
                changed = out / 'source' / result['diagnostics']['changed_files'][0]
                changed.write_bytes(changed.read_bytes() + b'\n')
                with self.assertRaisesRegex(Blocked, 'TREE_PIN_MISMATCH'):
                    consumer.consume(out, pins)

    def test_consistent_manifest_does_not_replace_a_fresh_check(self):
        _, out, pins = self.deliver(sdk.OPENAI)
        for path, expected in [('plan.json', 'DIAGNOSTICS_MISMATCH'), ('verification.json', 'REPORT_RECHECK_MISMATCH'),
                               ('handoff.json', 'HANDOFF_BINDING_MISMATCH')]:
            files = inventory(out)
            doc = json.loads(files[path])
            if path == 'plan.json':
                doc['diagnostics']['original']['model_call_candidates'] = 999
            elif path == 'verification.json':
                doc['sealed_behavior'] = 'VALIDATED'
            else:
                doc['evaluation_record']['model']['status'] = 'VALIDATED'
            files[path] = canonical(doc)
            manifest = json.loads(files['manifest.json'])
            manifest['files'][path] = digest(files[path])
            files['manifest.json'] = canonical(manifest)
            repinned = dict(pins, tree_sha256=tree_digest(files), manifest_sha256=digest(files['manifest.json']),
                            report_sha256=digest(files['verification.json']), plan_sha256=digest(files['plan.json']))
            with self.assertRaisesRegex(Blocked, expected):
                consumer._admit(files, repinned)

    def test_blank_rule_bound_to_plan_guard_and_policy(self):
        for reject_invisible in (False, True):
            result, out, _ = self.deliver(sdk.CREWBASE, reject_blank=True, reject_invisible=reject_invisible)
            policy = json.loads((out / 'runtime-policy.json').read_bytes())['policy']
            self.assertEqual(result['input_rules'], policy['entrypoint']['input_rules'])
            self.assertEqual(result['input_rules']['rule'], input_rules.BOTH if reject_invisible else input_rules.BLANK)
            self.assertIn('not item.strip()', (out / 'source/foundry_entry.py').read_text())
        with self.assertRaisesRegex(Blocked, 'FIXTURE_REJECTED_BY_INPUT_RULES'):
            profile.propose(ACCEPTED['LangGraph'], 1024, invisible=input_rules.BLANK)


class StaticReview(unittest.TestCase):
    def test_diagnostics_only_count_static_sites(self):
        text = b'import os\nkey=os.environ["TEST_CONFIG"]\nfor x in data:\n    model.invoke("private prompt")\n'
        result = diagnostics.scan({'agent.py': text})
        self.assertEqual(result['model_call_candidates'], 1)
        self.assertEqual(result['inside_loops'], 1)
        self.assertEqual(result['locations'], [{'file': 'agent.py', 'line': 4, 'in_loop': True}])
        self.assertEqual(result['environment_names'], ['TEST_CONFIG'])
        self.assertNotIn('private prompt', str(result))
        self.assertEqual(diagnostics.scan({'empty.py': b'pass'})['model_call_candidates'], 0)

    def test_only_product_generated_guard_text_is_executed(self):
        for rule in (input_rules.BLANK, input_rules.BOTH):
            scope = {'LIMIT': 100}
            exec(sdk_entry_template.text_guard(100, rule), scope)
            guard = scope['foundry_input_guard']
            self.assertEqual(guard(' ok '), ' ok ')
            for value in ('', '  ', '\t\n', '\u3000', None):
                with self.assertRaises(ValueError): guard(value)
            if rule == input_rules.BOTH:
                with self.assertRaises(ValueError): guard('a\u200b')

    def test_container_probes_and_qualifications_respect_the_limit(self):
        for limit in (1, 3, 4, 5):
            probes = sealed_container.probes({}, limit)
            self.assertTrue(0 < len(probes['good']) <= limit)
            self.assertEqual(len(probes['bad'][-1]), limit + 1)
        for keys in (None, ['topic', 'year']):
            trials = sealed_container.probes({'keys': keys}, 3, input_rules.BOTH)['bad']
            self.assertEqual([v['topic'] if keys else v for v in trials[-3:]], ['', ' ', '\u200b'])
        refused = dict(PASSING, good={'raised': 'ValueError', 'message': 'Foundry input contract rejected', 'network_attempts': 0})
        status, _, notes = sealed_container.judge(refused, 200)
        self.assertEqual(status, 'GUARD_FINDINGS')
        self.assertNotIn('passed the guard', str(notes))
