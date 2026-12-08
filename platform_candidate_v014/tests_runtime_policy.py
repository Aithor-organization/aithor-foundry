"""Runtime policy bundle of A exports (foundry-runtime-policy/v1). Authored inert fixtures; nothing is executed or signed.

`DesktopSignature` needs a usable display and FAILS with GUI_NOT_RUN without one, like tests_desktop.
"""
import ast
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import runtime_policy as rp, profile, sealed_profile, tool_profile, openai_tool_profile, crewai_flow_profile, raw_profile, facilities_profile as facilities
from .dependencies import Blocked, canonical, cores, digest, inventory, tree_digest
from .engine import Engine
from .tests import fixtures

ALL_PROFILES = sorted(rp.ENTRYPOINTS)


def schemas(policy):
    yield policy['entrypoint']['input_schema']
    for tool in policy['tools']: yield tool['args_schema']


def objects(schema):
    if schema.get('type') == 'object':
        yield schema
        for child in schema['properties'].values(): yield from objects(child)


class RuntimePolicy(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name); self.source = fixtures(self.root)
        self.original = tree_digest(inventory(self.source)); self.engine = Engine(self.root / 'work')
        self.patches = [patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test: real adapter not invoked')),
                        patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test: real adapter not invoked'))]
        for item in self.patches: item.start()

    def tearDown(self):
        self.assertEqual(tree_digest(inventory(self.source)), self.original); self.engine.close()
        for item in self.patches: item.stop()
        self.temp.cleanup()

    def package(self):
        engine = self.engine; row = engine.prepare(self.source); engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token']); engine.apply(row['id']); engine.verify(row['id'])
        out = self.root / ('pkg-' + row['id']); result = engine.export(row['id'], out)
        report = engine.db.execute('SELECT report_hash FROM jobs WHERE id=?', (row['id'],)).fetchone()[0]
        pins = {'manifest_sha256': digest((out / 'manifest.json').read_bytes()), 'tree_sha256': result['tree_sha256'], 'producer_revision': engine.boot,
                'original_tree': self.original, 'candidate_tree': tree_digest(inventory(engine.folder(row['id']) / 'candidate')), 'plan_sha256': row['plan_hash'], 'report_sha256': report}
        return out, pins, result

    def facts(self, pins, out):
        return dict(original_tree=pins['original_tree'], candidate_tree=pins['candidate_tree'], producer_revision=pins['producer_revision'],
                    plan_sha256=pins['plan_sha256'], report_sha256=pins['report_sha256'], pyproject=(out / 'source/pyproject.toml').read_bytes(),
                    input_rules=None, shield_review='NOT_RUN')  # Shield is patched unavailable in this class

    def resign(self, out, pins, change, *, redigest=True):
        """A producer that rewrites the policy, its envelope digest, the signing request and the manifest consistently."""
        pkg = self.root / ('alt-%d' % len(list(self.root.glob('alt-*')))); shutil.copytree(out, pkg)
        envelope = json.loads((pkg / rp.POLICY_FILE).read_bytes()); change(envelope['policy'])
        if redigest:
            envelope['sha256'] = rp.signed_digest(envelope['policy'])
            request = json.loads((pkg / rp.REQUEST_FILE).read_bytes()); request['policy_sha256'] = envelope['sha256']; (pkg / rp.REQUEST_FILE).write_bytes(canonical(request))
        (pkg / rp.POLICY_FILE).write_bytes(canonical(envelope)); blobs = inventory(pkg)
        manifest = json.loads(blobs['manifest.json']); manifest['files'] = {k: digest(v) for k, v in blobs.items() if k != 'manifest.json'}
        (pkg / 'manifest.json').write_bytes(canonical(manifest)); blobs = inventory(pkg)
        return pkg, dict(pins, manifest_sha256=digest(blobs['manifest.json']), tree_sha256=tree_digest(blobs))

    # AC1 · AC7 · AC9 (result) -------------------------------------------------------------------------------------------
    def test_a_export_binds_policy_and_signing_request_into_the_manifest(self):
        from . import consumer
        out, pins, result = self.package(); blobs = inventory(out)
        manifest = json.loads(blobs['manifest.json']); envelope = json.loads(blobs[rp.POLICY_FILE]); request = json.loads(blobs[rp.REQUEST_FILE])
        self.assertEqual({k: manifest['files'][k] for k in rp.FILES}, {k: digest(blobs[k]) for k in rp.FILES})
        self.assertEqual(request['policy_sha256'], envelope['sha256']); self.assertEqual(envelope['sha256'], rp.signed_digest(envelope['policy']))
        # The signed digest is the Studio B canonical form, not the newline-terminated product file bytes.
        from . import studio_b
        self.assertEqual(envelope['sha256'], digest(studio_b.canonical(envelope['policy']))); self.assertNotEqual(envelope['sha256'], digest(canonical(envelope['policy'])))
        self.assertEqual((request['approval_plan_sha256'], request['subject']['candidate_tree_sha256']), (pins['plan_sha256'], pins['candidate_tree']))
        handoff = json.loads(blobs['handoff.json'])['runtime_policy']
        self.assertEqual((handoff['sha256'], handoff['signature_status'], handoff['enforcement']), (envelope['sha256'], 'PENDING_ORG_SIGNATURE', 'NOT_ENFORCED_BY_FOUNDRY'))
        self.assertEqual((result['runtime_policy_sha256'], result['signature_status'], result['release_status']),
                         (envelope['sha256'], 'PENDING_ORG_SIGNATURE', 'NOT_RELEASABLE_UNTIL_ORG_SIGNATURE'))
        admitted = consumer.consume(out, pins)
        self.assertEqual((admitted['runtime_policy']['sha256'], admitted['runtime_policy']['signature_status'], admitted['runtime_policy']['expiry_checked']),
                         (envelope['sha256'], 'PENDING_ORG_SIGNATURE', False))
        self.assertIn('runtime_policy', admitted['bindings'])
        self.assertFalse(any(name.endswith('.sig.json') for name in blobs)) # Foundry never produces a signature

    def test_signing_request_must_name_the_envelope_digest(self):
        from . import consumer
        out, pins, _ = self.package(); pkg = self.root / 'req'; shutil.copytree(out, pkg)
        request = json.loads((pkg / rp.REQUEST_FILE).read_bytes()); request['policy_sha256'] = '0' * 64; (pkg / rp.REQUEST_FILE).write_bytes(canonical(request))
        blobs = inventory(pkg); manifest = json.loads(blobs['manifest.json']); manifest['files'] = {k: digest(v) for k, v in blobs.items() if k != 'manifest.json'}
        (pkg / 'manifest.json').write_bytes(canonical(manifest)); blobs = inventory(pkg)
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_SIGNING_REQUEST_MISMATCH'):
            consumer.consume(pkg, dict(pins, manifest_sha256=digest(blobs['manifest.json']), tree_sha256=tree_digest(blobs)))

    # AC2 ---------------------------------------------------------------------------------------------------------------
    def test_tools_follow_the_admitted_profile_one_to_one(self):
        out, pins, _ = self.package(); policy = json.loads((out / rp.POLICY_FILE).read_bytes())['policy']
        self.assertEqual((policy['entrypoint']['kind'], policy['tools'], policy['budgets']['tool_calls']), ('langgraph_graph', [], 0))
        facts = self.facts(pins, out)
        for selected in ALL_PROFILES:
            with self.subTest(selected):
                derived = rp.derive({'profile': selected, 'platform': 'p', 'version': 'v'}, 50, **facts)
                tool = selected in tool_profile.PROFILES or selected == openai_tool_profile.PROFILE
                self.assertEqual([t['name'] for t in derived['tools']], ['transform'] if tool else [])
                if selected in (sealed_profile.PROFILE, profile.sdk_entry_profile.PROFILE):  # sealed code may call models and tools; never a zero budget
                    self.assertTrue(all(v.startswith('NOT_BOUNDED') for v in derived['budgets'].values()), derived['budgets'])
                    self.assertIn('sealed_nodes', derived['unverified']); self.assertTrue(derived['network']['egress'].startswith('NOT_INSPECTED'))
                    continue
                self.assertEqual(derived['budgets'], {'llm_calls': 0, 'tool_calls': 1 if tool else 0, 'subprocess_spawns': 0})
                if tool: self.assertEqual(derived['tools'][0]['args_schema'], derived['entrypoint']['input_schema'])
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_PROFILE_UNSUPPORTED'): rp.derive({'profile': 'foundry-closed-string-expression/v1', 'platform': 'p', 'version': 'v'}, 50, **facts)
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_PROFILE_UNSUPPORTED'): rp.derive({'profile': 'unknown'}, 50, **facts)

    def test_input_schema_matches_each_profile_declared_envelope(self):
        cases = {tool_profile.TARGETS['pydantic-ai']['profile']: ('state', 'input'), openai_tool_profile.PROFILE: ('input',),
                 crewai_flow_profile.PROFILE: ('inputs', 'payload', 'input'), raw_profile.PROFILE: ('state', 'input'), profile.PROFILE: ('input',), facilities.PROFILE: ('input',)}
        for selected, path in cases.items():
            with self.subTest(selected):
                node = rp.schema_of(rp.envelope_of(selected, 77), 77)
                for key in path: self.assertEqual(node['required'], [key]); node = node['properties'][key]
                self.assertEqual(node, {'type': 'string', 'maxLength': 77})

    def test_policy_with_an_extra_or_widened_tool_is_refused(self):
        from . import consumer
        out, pins, _ = self.package()
        extra = {'name': 'shell', 'args_schema': {'type': 'object', 'properties': {'cmd': {'type': 'string', 'maxLength': 9}}, 'required': ['cmd'], 'additionalProperties': False},
                 'risk': 'high', 'effects': 'x', 'requires_human_confirmation': True, 'egress_allowlist': []}
        cases = [(lambda p: p['tools'].append(extra), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW'),
                 (lambda p: p['network'].update(egress_allowlist=['example.com']), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW'),
                 (lambda p: p['budgets'].update(llm_calls=5), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW'),
                 (lambda p: p['entrypoint']['input_schema'].update(maxLength=10 ** 6), 'RUNTIME_POLICY_SCHEMA_NOT_STRICT'),
                 (lambda p: p['isolation'].update(min_level='L1'), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW'),
                 (lambda p: p['subject'].update(candidate_tree_sha256='1' * 64), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW'),
                 (lambda p: p['evidence'].update(report_sha256='2' * 64), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW')]
        for number, (change, code) in enumerate(cases):
            with self.subTest((number, code)):
                pkg, new = self.resign(out, pins, change)
                with self.assertRaisesRegex(Blocked, code): consumer.consume(pkg, new)

    # AC3 ---------------------------------------------------------------------------------------------------------------
    def test_every_object_schema_refuses_undeclared_properties(self):
        out, pins, _ = self.package(); facts = self.facts(pins, out)
        for selected in ALL_PROFILES:
            # a sealed SDK agent takes one text (a string schema) or a CrewAI crew's named inputs (an object): check the object form
            keyed = {'entry_facts': {'keys': ['topic', 'year']}} if selected == profile.sdk_entry_profile.PROFILE else {}
            derived = rp.derive(dict({'profile': selected, 'platform': 'p', 'version': 'v'}, **keyed), 50, **facts)
            for schema in schemas(derived):
                found = list(objects(schema)); self.assertTrue(found)
                for node in found:
                    with self.subTest(selected): self.assertIs(node['additionalProperties'], False); self.assertEqual(node['required'], sorted(node['properties']))
        loose = {'type': 'object', 'properties': {'state': {'type': 'object', 'properties': {'input': {'type': 'string', 'maxLength': 5}}, 'required': ['input'], 'additionalProperties': True}},
                 'required': ['state'], 'additionalProperties': False}
        self.assertFalse(rp.strict(loose)); self.assertFalse(rp.strict({'type': 'string'})); self.assertFalse(rp.strict({'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False}))
        from . import consumer
        pkg, new = self.resign(out, pins, lambda p: p['entrypoint']['input_schema'].update(additionalProperties=True))
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_SCHEMA_NOT_STRICT'): consumer.consume(pkg, new)

    # AC4 ---------------------------------------------------------------------------------------------------------------
    def test_any_byte_change_of_the_policy_files_is_refused(self):
        from . import consumer
        out, pins, _ = self.package()
        for name in rp.FILES:
            with self.subTest(name):
                pkg = self.root / ('b-' + name); shutil.copytree(out, pkg); (pkg / name).write_bytes((pkg / name).read_bytes() + b' ')
                with self.assertRaisesRegex(Blocked, 'TREE_PIN_MISMATCH'): consumer.consume(pkg, pins)
        missing = self.root / 'missing'; shutil.copytree(out, missing); (missing / rp.POLICY_FILE).unlink()
        with self.assertRaisesRegex(Blocked, 'PACKAGE_FILES_UNSUPPORTED'): consumer.consume(missing, pins)
        pkg, new = self.resign(out, pins, lambda p: p.update(default='allow'), redigest=False)
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_DIGEST_MISMATCH'): consumer.consume(pkg, new)
        pkg, new = self.resign(out, pins, lambda p: p.update(default='allow'))
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_DEFAULT_NOT_DENY'): consumer.consume(pkg, new)
        pkg, new = self.resign(out, pins, lambda p: p.update(expires_at='2099-01-01T00:00:00+00:00'))
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_LIFETIME_INVALID'): consumer.consume(pkg, new)
        pkg, new = self.resign(out, pins, lambda p: p.update(extra=1))
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_SHAPE_UNSUPPORTED'): consumer.consume(pkg, new)

    # AC5 ---------------------------------------------------------------------------------------------------------------
    def test_policy_names_the_approved_plan_without_transferring_approval(self):
        from . import consumer
        out, pins, _ = self.package(); policy = json.loads((out / rp.POLICY_FILE).read_bytes())['policy']
        self.assertEqual(policy['approval'], {'plan_sha256': pins['plan_sha256'], 'scope': 'the exact reviewed plan and its static delivery only', 'single_use': True, 'approval_transferred': False})
        pkg, new = self.resign(out, pins, lambda p: p['approval'].update(approval_transferred=True))
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_AUTHORITY_INFLATION'): consumer.consume(pkg, new)
        pkg, new = self.resign(out, pins, lambda p: p['tools'].append({'approval_granted': True}))
        with self.assertRaisesRegex(Blocked, 'RUNTIME_POLICY_AUTHORITY_INFLATION'): consumer.consume(pkg, new)
        self.engine.close(); self.engine = Engine(self.root / 'work'); self.assertEqual(self.engine.approvals, {}) # a restart inherits nothing

    # AC6 ---------------------------------------------------------------------------------------------------------------
    def test_limitations_and_status_cannot_be_dropped_or_inflated(self):
        from . import consumer
        out, pins, _ = self.package(); policy = json.loads((out / rp.POLICY_FILE).read_bytes())['policy']
        self.assertEqual(policy['unverified'], list(rp.UNVERIFIED) + [rp.SHIELD_NOT_RUN]); self.assertEqual(policy['evidence']['verification_level'], 'STATIC_ONLY')
        cases = [(lambda p: p.update(unverified=[]), 'RUNTIME_POLICY_UNVERIFIED_EMPTY'),
                 (lambda p: p.update(unverified=['sbom']), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW'),
                 (lambda p: p.update(enforcement='ENFORCED'), 'RUNTIME_POLICY_STATUS_INFLATED'),
                 (lambda p: p['signature'].update(status='SIGNED'), 'RUNTIME_POLICY_STATUS_INFLATED'),
                 (lambda p: p['evidence'].update(verification_level='RUNTIME_VERIFIED'), 'RUNTIME_POLICY_NOT_DERIVED_FROM_REVIEW')]
        for number, (change, code) in enumerate(cases):
            with self.subTest((number, code)):
                pkg, new = self.resign(out, pins, change)
                with self.assertRaisesRegex(Blocked, code): consumer.consume(pkg, new)
        for path in (Path(rp.__file__), Path(__file__).with_name('desktop.py')):
            text = path.read_text(encoding='utf-8'); self.assertNotIn("'ENFORCED'", text.replace("'NOT_ENFORCED_BY_FOUNDRY'", ''))

    # AC8 ---------------------------------------------------------------------------------------------------------------
    def test_foundry_source_neither_creates_nor_loads_a_private_key(self):
        tree = list(ast.walk(ast.parse(Path(rp.__file__).read_text(encoding='utf-8'))))
        imports = {alias.name.split('.')[0] for node in tree if isinstance(node, ast.Import) for alias in node.names}
        imports |= {node.module.split('.')[0] for node in tree if isinstance(node, ast.ImportFrom) and node.level == 0}
        self.assertEqual(imports, {'datetime', 'json', 're', 'uuid'}) # no crypto library; relative imports are first-party modules
        # Key creation/loading APIs and crypto library imports. Secret-scanner fixtures that merely contain PEM marker text are not key handling.
        pattern = re.compile(r'generate_private_key|load_(pem|der|ssh)_private_key|PrivateKey\.(generate|from_private_bytes)|SigningKey\(|nacl\.signing'
                             r'|^\s*(import|from)\s+(cryptography|nacl|ecdsa|Crypto)\b', re.M)
        root = Path(__file__).resolve().parent.parent; me = Path(__file__).resolve()
        hits = [str(p.relative_to(root)) for folder in ('foundry', 'platform_candidate_v014') for p in (root / folder).rglob('*.py')
                if p.resolve() != me and pattern.search(p.read_text(encoding='utf-8', errors='replace'))]
        self.assertEqual(hits, [])


class DesktopSignature(unittest.TestCase):
    # AC9 (screen) ------------------------------------------------------------------------------------------------------
    def test_exported_job_shows_signature_pending_and_never_releasable(self):
        import tkinter as tk
        from .desktop import Desktop
        from .review_view import SIGNATURE_PENDING
        self.assertIn('서명 대기', SIGNATURE_PENDING); self.assertIn('PENDING_ORG_SIGNATURE', SIGNATURE_PENDING); self.assertIn('not releasable', SIGNATURE_PENDING)
        try: root = tk.Tk()
        except tk.TclError as exc: self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this focused Tk check did not run and is not a pass')
        root.withdraw()
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            ui = Desktop(root, Path(name) / 'work'); source = fixtures(Path(name))
            try:
                job = ui.engine.prepare(source)['id']; ui.engine.approve(job, 'APPROVE ' + ui.engine.get(job)['plan_hash'], ui.engine.review(job)['token']); ui.engine.apply(job); ui.engine.verify(job)
                ui.refresh(); ui.jobs.set(job + ' | READY_STATIC_EXPORT'); ui.reopen(); self.assertNotIn('PENDING_ORG_SIGNATURE', ui.text.get('1.0', 'end'))
                ui.engine.export(job, Path(name) / 'out')
                ui.refresh(); ui.jobs.set(job + ' | EXPORTED'); ui.reopen(); body = ui.text.get('1.0', 'end')
                self.assertIn('서명 대기', body); self.assertIn('PENDING_ORG_SIGNATURE', body)
                self.assertNotIn('배포 가능', body); self.assertNotIn('ready to release', body.lower())
            finally: ui.close()


if __name__ == '__main__':
    unittest.main()
