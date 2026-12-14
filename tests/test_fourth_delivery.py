"""Real engine exports, synthetic usage records and test-only signing keys."""
import base64
import datetime
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from platform_candidate_v014 import (cli, consumer, ed25519, policy_signature as ps, preflight, profile,
                                     runtime_policy, sdk_entry_template, sealed_container, usage_comparison)
from platform_candidate_v014.dependencies import Blocked, canonical, inventory, write_blobs
from platform_candidate_v014.engine import Engine
from tests import test_sdk_entry as examples


class Extensions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()

    def export(self):
        write_blobs(self.base / 'input', examples.OPENAI)
        engine = Engine(self.base / 'store')
        try:
            row = engine.prepare(self.base / 'input', output_limit=120, max_turns=2)
            job = row['id']
            review = engine.review(job, 'en')
            self.assertTrue(any('after the call' in section['text'] for section in review['sections']))
            engine.approve(job, 'APPROVE ' + row['plan_hash'], review['token'])
            engine.save(job)
            engine.export(job, self.base / 'out')
            return engine.get(job)
        finally:
            engine.close()

    def test_response_bound_reaches_pinned_consumer(self):
        row = self.export()
        package = consumer.consume(row['export_path'], row['export_pins'])
        self.assertEqual(package['output_guard']['max_chars_per_value'], 120)
        self.assertEqual(package['max_turns'], 2)
        self.assertEqual(package['fixture_status'], 'SEALED_NOT_EVALUATED')
        files = inventory(self.base / 'out')
        policy = json.loads(files[runtime_policy.POLICY_FILE])['policy']
        self.assertEqual(policy['entrypoint']['max_turns'], 2)
        self.assertEqual(json.loads(files['handoff.json'])['task']['max_turns'], 2)
        self.assertTrue(json.loads(files['verification.json'])['structure_proof']['runner_turn_bound'])
        self.assertEqual(policy['entrypoint']['output_schema'], {'type': 'string', 'maxLength': 120})
        self.assertEqual(json.loads(files['handoff.json'])['task']['output_guard'], package['output_guard'])
        self.assertTrue(json.loads(files['verification.json'])['structure_proof']['only_guarded_return'])

    def test_runner_turns_are_opt_in_and_bound_to_one_reviewed_call(self):
        self.assertNotIn('max_turns', profile.propose(examples.OPENAI, 200)[2])
        for invalid in (True, 0, 11, 1.0):
            with self.assertRaisesRegex(Blocked, 'MAX_TURNS_INVALID'):
                profile.propose(examples.OPENAI, 200, max_turns=invalid)
        for other in (examples.ADK, examples.CREWBASE, examples.PYDANTIC, examples.PLAIN):
            with self.assertRaisesRegex(Blocked, 'MAX_TURNS_UNSUPPORTED'):
                profile.propose(other, 200, max_turns=1)
        _, files, diff = profile.propose(examples.OPENAI, 200, max_turns=1)
        self.assertIn('Runner.run(_foundry_target, value, max_turns=1)', diff)
        files['foundry_entry.py'] = files['foundry_entry.py'].replace(b'max_turns=1', b'max_turns=2')
        with self.assertRaises(Blocked):
            profile.recheck(examples.OPENAI, files, 200, max_turns=1)

    def test_sealed_modules_preserved_and_changed_guards_refused(self):
        for files in (examples.OPENAI, examples.PYDANTIC, examples.ADK, examples.CREWBASE, examples.LANGGRAPH_SRC, examples.PLAIN):
            _, candidate, diff = profile.propose(files, 200, invisible=True, output_limit=7)
            self.assertIn('foundry_output_guard', diff)
            self.assertEqual({k: v for k, v in candidate.items() if k != 'foundry_entry.py'}, files)
            result = profile.recheck(files, candidate, 200, invisible=True, output_limit=7)
            self.assertTrue(result['structure_proof']['only_guarded_return'])
            candidate['foundry_entry.py'] = candidate['foundry_entry.py'].replace(b'OUTPUT_LIMIT = 7', b'OUTPUT_LIMIT = 8')
            with self.assertRaises(Blocked):
                profile.recheck(files, candidate, 200, invisible=True, output_limit=7)
        keyed = dict(examples.LANGGRAPH_SRC, **{'src/react/state.py': b'from dataclasses import dataclass\n@dataclass\nclass InputState:\n    topic: str\n@dataclass\nclass State(InputState):\n    steps: int = 0\n'})
        with self.assertRaisesRegex(Blocked, 'STRUCTURED_GRAPH'):
            profile.propose(keyed, 200, output_limit=7)

    def test_response_probe_is_mandatory_for_an_approved_limit(self):
        scope = {}
        exec(sdk_entry_template.output_guard(2), scope)  # only the generated guard
        guard = scope['foundry_output_guard']
        self.assertEqual(guard('한글'), '한글')
        for bad in (None, '가나다', {'text': 'a'}, 1, b'ab'):
            with self.assertRaisesRegex(ValueError, 'output contract rejected'):
                guard(bad)
        output = {'import': 'ok', 'limit': 5, 'bad': [dict(input='long', network_attempts=0, verdict='rejected')],
                  'good': {'returned': 'ok', 'network_attempts': 0}}
        self.assertEqual(sealed_container.judge(output, 5, output_limit=2)[0], 'GUARD_FINDINGS')
        output['output_probes'] = ['preserved', 'rejected', 'rejected', 'rejected']
        self.assertEqual(sealed_container.judge(output, 5, output_limit=2)[0], 'GUARD_OBSERVED_IN_CONTAINER')

    def test_budget_limits_include_per_case_regressions(self):
        row = self.export()
        data = {'schema': 'foundry-usage/1'}
        for side, costs in [('original', [500, 100]), ('candidate', [100, 200])]:
            data[side] = dict(tree_sha256=row['export_pins'][side + '_tree'],
                              cases=[dict(id='private-' + str(i), model='fixture', input_sha256=str(i)*64, output_sha256='a'*64,
                                          input_tokens=2, output_tokens=3, elapsed_ms=1, cost_usd_micros=n) for i, n in enumerate(costs)])
        data['candidate']['cases'].reverse()
        self.assertEqual(usage_comparison.compare(row, data, max_cost_micros=300, max_tokens=10)['status'], 'PAIRED')
        with self.assertRaisesRegex(Blocked, 'USAGE_BUDGET'):
            usage_comparison.compare(row, data, max_tokens=-1)
        path = self.base / 'usage.json'
        path.write_bytes(canonical(data))
        out = io.StringIO()
        code = cli.main(['compare-usage', row['id'], str(path), '--workspace', str(self.base / 'store'),
                         '--max-cost-micros', '299', '--max-tokens', '9', '--no-cost-increase'], out, io.StringIO())
        self.assertEqual(code, 2)
        self.assertNotIn('private-', out.getvalue())
        budget = json.loads(out.getvalue())['budget']
        self.assertEqual(budget['exceeded'], ['TOTAL_COST', 'TOTAL_TOKENS', 'CASE_COST_INCREASE'])
        self.assertEqual((budget['cost_increase_cases'], budget['largest_increase_usd_micros']), (1, 100))

    def test_pinned_signature_after_package_admission(self):
        row = self.export()
        policy = consumer.consume(row['export_path'], row['export_pins'])['runtime_policy']
        with self.assertRaisesRegex(Blocked, 'AND_PIN_REQUIRED'):
            preflight.check(row, signature='absent')
        openssl = shutil.which('openssl')
        if not openssl:
            self.skipTest('OpenSSL not installed')
        key, msg, sig = (self.base / n for n in ('test.pem', 'message', 'signature'))
        if subprocess.run([openssl, 'genpkey', '-algorithm', 'ed25519', '-out', str(key)], capture_output=True, timeout=30).returncode:
            self.skipTest('Ed25519 unavailable in local OpenSSL')
        msg.write_bytes(ps.message(policy['sha256']))
        subprocess.run([openssl, 'pkeyutl', '-sign', '-inkey', str(key), '-rawin', '-in', str(msg), '-out', str(sig)], check=True, timeout=30)
        public = subprocess.check_output([openssl, 'pkey', '-in', str(key), '-pubout', '-outform', 'DER'], timeout=30)[-32:]
        detached = self.base / 'signature.json'
        document = dict(schema=ps.SCHEMA, alg='Ed25519', policy_id=policy['policy_id'], policy_sha256=policy['sha256'],
                        key_id=ps.key_id(public), signature=base64.b64encode(sig.read_bytes()).decode())
        detached.write_bytes(canonical(document))
        report = preflight.check(row, signature=detached, public_key=public.hex())
        self.assertEqual(report['runtime_policy']['detached_signature']['status'], 'VALID')
        revocations = self.base / 'revoked.json'
        revocations.write_bytes(canonical([]))
        checked = preflight.check(row, signature=detached, public_key=public.hex(), revoked_keys=revocations)
        self.assertEqual(checked['runtime_policy']['detached_signature']['revocation'], 'NOT_IN_LOCAL_LIST')
        for ids, reason in [([ps.key_id(public)], 'SIGNING_KEY_REVOKED'), (['broken'], 'REVOCATIONS_INVALID')]:
            revocations.write_bytes(canonical(ids))
            with self.assertRaisesRegex(Blocked, reason):
                preflight.check(row, signature=detached, public_key=public.hex(), revoked_keys=revocations)
        self.assertFalse(report['release_authorized'])
        out = io.StringIO()
        code = cli.main(['preflight', row['id'], '--json', '--workspace', str(self.base / 'store'),
                         '--policy-key', public.hex(), '--policy-signature', str(detached)], out, io.StringIO())
        # Sealed entry has no installed pure-SDK target. A trusted signature cannot promote it.
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())['runtime_policy']['detached_signature']['status'], 'VALID')
        self.assertEqual(report['runtime_policy']['signature_status'], 'PENDING_ORG_SIGNATURE')
        for field, delta, error in [('issued_at', -1, 'NOT_YET_VALID'), ('expires_at', 0, 'EXPIRED')]:
            now = runtime_policy.instant(policy[field]) + datetime.timedelta(seconds=delta)
            with self.assertRaisesRegex(Blocked, error):
                ps.check(policy, detached.read_bytes(), public.hex(), now)
        for change in (dict(key_id='0'*64), dict(policy_id='x'), dict(policy_sha256='f'*64), dict(signature='broken'),
                       dict(signature=base64.b64encode(bytes(64)).decode()), dict(extra=1)):
            detached.write_bytes(canonical(dict(document, **change)))
            with self.assertRaises(Blocked):
                preflight.check(row, signature=detached, public_key=public.hex())
        detached.write_bytes(canonical(document))
        (self.base / 'out/source/agent.py').write_bytes(b'# changed')
        with self.assertRaisesRegex(Blocked, 'TREE_PIN_MISMATCH'):
            preflight.check(row, signature=detached, public_key=public.hex())

RFC8032 = [  # (secret seed, public key, message, signature), RFC 8032 section 7.1 TEST 1-3
    ('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60', 'd75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a', '',
     'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b'),
    ('4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb', '3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c', '72',
     '92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00'),
    ('c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7', 'fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025', 'af82',
     '6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a'),
]


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vectors(self):
        for seed, public, message, signature in RFC8032:
            seed, public, message, signature = map(bytes.fromhex, (seed, public, message, signature))
            self.assertTrue(ed25519.verify(public, message, signature))
            self.assertFalse(ed25519.verify(public, message + b'\x00', signature))

    def test_malformed_inputs_are_rejected(self):
        _, public, message, signature = map(bytes.fromhex, RFC8032[1])
        flipped = bytes([signature[0] ^ 1]) + signature[1:]
        high_s = signature[:32] + (int.from_bytes(signature[32:], 'little') + ed25519.L).to_bytes(32, 'little')  # S + L: same point, malleable
        for args in ((public, message, flipped), (public, message, high_s), (public[:31], message, signature), (public, message, signature[:63]),
                     (b'\xff' * 32, message, signature), (public, 'text', signature), (bytearray(public), message, signature)):
            self.assertFalse(ed25519.verify(*args))

    def test_small_order_and_identity_keys_never_verify(self):
        identity = (1).to_bytes(32, 'little')  # y = 1: the neutral element
        forged = identity + bytes(32)  # R = identity, S = 0 satisfies [S]B = R + [k]A when A is the identity
        self.assertTrue(ed25519.equal(ed25519.multiply(0, ed25519.BASE), ed25519.add(ed25519.decompress(identity), ed25519.multiply(5, ed25519.decompress(identity)))))
        self.assertFalse(ed25519.verify(identity, b'any message', forged))
        order_two = (ed25519.P - 1).to_bytes(32, 'little')  # y = -1, x = 0: order 2
        self.assertIsNotNone(ed25519.decompress(order_two)); self.assertTrue(ed25519.weak_key(ed25519.decompress(order_two)))
        self.assertFalse(ed25519.weak_key(ed25519.decompress(bytes.fromhex(RFC8032[0][1]))))
        mixed = ed25519.add(ed25519.decompress(bytes.fromhex(RFC8032[0][1])), ed25519.decompress(order_two))  # outside the prime-order subgroup
        self.assertTrue(ed25519.weak_key(mixed))
        for key in (identity, order_two, ed25519.compress(mixed)):
            with self.assertRaisesRegex(Blocked, 'PUBLIC_KEY_INVALID'): ps.public_key(key.hex())
