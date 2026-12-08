"""Security review dispositions and the invisible-character input rule. Authored inert fixtures only.

Shield reports here are authored in the shape AgentShield 0.3.2 produced for a pure LangGraph source; `cores.shield`
itself builds the returned dict with only its lock and process boundaries replaced, so the production shape is used.
Generated guards are Foundry-authored text and are executed directly; no uploaded source is imported or executed.
`DesktopSecurityReview` needs a usable display and FAILS with GUI_NOT_RUN without one, like tests_desktop.
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from platform_candidate_v014 import (consumer, crewai_flow_profile, input_rules, openai_tool_profile, profile, runtime_policy as rp,
                                     security_review as sr, studio_b, tool_profile)
from platform_candidate_v014.dependencies import Blocked, canonical, cores, digest, inventory, json_bytes, tree_digest, write_blobs
from platform_candidate_v014.engine import Engine
from platform_candidate_v014.tests import fixtures as langgraph_fixtures
from tests import test_crewai_static_delivery as crew_tests, test_openai_static_delivery as openai_tests, test_raw_static_delivery as raw_tests
from tests.test_tool_static_delivery import tool_blobs

ROOT = Path(__file__).resolve().parent.parent
POSTURE = [('AS-39D00A5EDB', 'OBSERVABILITY_GAP', 'MEDIUM', 'No audit log directory detected', '.'),
           ('AS-41C6FF45F7', 'EXCESSIVE_AGENCY', 'MEDIUM', 'No runtime guard module detected', '.'),
           ('AS-AD7D9E0281', 'OBSERVABILITY_GAP', 'MEDIUM', 'No checkpoint / resume mechanism detected', '.'),
           ('AS-8F296720FC', 'OBSERVABILITY_GAP', 'MEDIUM', 'No golden set / security regression suite detected', '.'),
           ('AS-FD2B0BF422', 'EXCESSIVE_AGENCY', 'MEDIUM', 'No declared autonomy level / HITL boundary detected', '.'),
           ('AS-65227C84AA', 'TOOL_MISUSE', 'LOW', 'No tool registry / contract catalog detected', '.'),
           ('AS-16F46AB9DD', 'SECURITY_MISCONFIGURATION', 'LOW', 'No progressive rollout / rollback path detected', '.'),
           ('AS-CD5E0CB3F0', 'SUPPLY_CHAIN', 'LOW', 'No dependency lock file detected', 'pyproject.toml')]
EVAL = ('AS-A56085D6A5', 'UNSAFE_CODE_GENERATION', 'CRITICAL', 'Use of eval()', 'graph.py')
UNAVAILABLE = cores.unavailable('Shield', 'unit test: real adapter not invoked')

STUCK = dict(UNAVAILABLE, installed=True)  # the shape cores.shield gives an installed core that did not finish


def finding(ident, category, severity, title, path, line=1):
    return {'id': ident, 'category': category, 'severity': severity, 'title': title, 'location': {'path': path, 'line': line, 'column': 1},
            'confidence': 0.7, 'context': 'active'}


def shield(rows, version='0.3.2', status='PASS', checks=()):
    """cores.shield with only its lock read, pack check and worker process replaced."""
    pack = {'path': '.', 'version': version, 'extensions': ['.py'], 'files': {}}
    raw = {'status': status, 'findings': [finding(*row) for row in rows]}
    with patch.object(cores, 'shield_pack', return_value=pack), patch.object(cores, 'check_pack'), patch.object(cores, 'process', return_value={'report': raw, 'source_check': list(checks)}):
        result = cores.shield('.')
    assert result['status'] == 'observed', result
    return result


def sources():
    """One admitted source per guarded profile: (name, blobs, entry file)."""
    with tempfile.TemporaryDirectory() as name: langgraph = inventory(langgraph_fixtures(Path(name)))
    return [('langgraph', langgraph, 'graph.py'), ('pydantic-ai', tool_blobs('pydantic-ai'), 'tool.py'), ('google-adk', tool_blobs('google-adk'), 'tool.py'),
            ('openai-agents', openai_tests.blobs(), 'tool.py'), ('crewai-flow', crew_tests.blobs(), 'flow.py'), ('raw-python', raw_tests.blobs(), 'agent.py')]


def resolve(document, where):
    for key in where.strip('/').split('/'):
        if type(document) is not dict or key not in document: return False
        document = document[key]
    return True


class Table(unittest.TestCase):
    # AC1 -----------------------------------------------------------------------------------------------------------------
    def test_every_posture_finding_gets_one_disposition_and_no_blocking(self):
        result = sr.review(shield(POSTURE), profile.PROFILE)
        self.assertEqual(result['status'], 'REVIEWED'); self.assertEqual(len(result['findings']), 8)
        self.assertEqual({k: v for k, v in result['counts'].items() if v}, {'OPEN': 4, 'DELEGATED_TO_STUDIO': 3, 'ADDRESSED_BY_PACKAGE': 1})
        for row in result['findings']: self.assertEqual(row['disposition'], sr.TABLE[(row['category'], row['title'])][0])
        self.assertEqual(set(sr.TABLE), {(c, t) for _, c, _, t, _ in POSTURE})

    def test_studio_obligations_cited_by_the_table_are_documented(self):
        doc = (ROOT / 'docs/RUNTIME_POLICY_BUNDLE.md').read_text(encoding='utf-8')
        for number, text in sr.STUDIO_OBLIGATIONS.items(): self.assertIn('\n%d. %s\n' % (number, text), doc)
        cited = {int(b.split(':')[1]) for _, basis, _ in sr.TABLE.values() for b in basis if b.startswith('studio:')}
        self.assertTrue(cited <= set(sr.STUDIO_OBLIGATIONS))
        self.assertTrue(all(b.split(':')[0] in ('candidate', 'policy', 'studio') for _, basis, _ in sr.TABLE.values() for b in basis))

    # AC3 -----------------------------------------------------------------------------------------------------------------
    def test_unmapped_unknown_and_unreviewed_findings_fail_closed(self):
        low = ('AS-1', 'TOOL_MISUSE', 'LOW', 'Some new low finding', '.'); odd = ('AS-2', 'X', 'SEVERE', 'Unknown severity', '.')
        rows = {r['shield_id']: r for r in sr.review(shield(POSTURE + [EVAL, low, odd]), profile.PROFILE)['findings']}
        self.assertEqual((rows[EVAL[0]]['disposition'], rows['AS-1']['disposition'], rows['AS-2']['disposition'], rows['AS-2']['severity']),
                         ('BLOCKING', 'OPEN', 'BLOCKING', 'CRITICAL'))
        other = sr.review(shield(POSTURE, version='0.4.0'), profile.PROFILE)
        self.assertEqual(other['status'], 'BLOCKED')
        self.assertEqual({r['disposition'] for r in other['findings'] if r['severity'] == 'MEDIUM'}, {'BLOCKING'})
        self.assertEqual({r['disposition'] for r in other['findings'] if r['severity'] == 'LOW'}, {'OPEN'})
        self.assertEqual(sr.review(shield(POSTURE, version='0.3.2+foundry-review-url-prefix.2'), profile.PROFILE)['status'], 'REVIEWED')
        broken = dict(shield(POSTURE), raw={'status': 'PASS'})
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_SHIELD_REPORT_MALFORMED'): sr.review(broken, profile.PROFILE)

    # AC2 -----------------------------------------------------------------------------------------------------------------
    def test_findings_added_by_the_candidate_block_but_moved_lines_do_not(self):
        source = sr.review(shield(POSTURE + [EVAL]), profile.PROFILE)
        moved = sr.recheck(source, shield(POSTURE + [('AS-OTHERID', *EVAL[1:], 42)]), profile.PROFILE)  # same finding, another line and id
        self.assertFalse(any(r['note'] == 'added by the candidate' for r in moved['findings']))
        added = sr.recheck(sr.review(shield(POSTURE), profile.PROFILE), shield(POSTURE + [('AS-X', 'TOOL_MISUSE', 'LOW', 'No tool registry / contract catalog detected', 'graph.py')]), profile.PROFILE)
        self.assertEqual(added['status'], 'BLOCKED'); self.assertIn('added by the candidate', sr.blocking(added) + added['findings'][0]['note'])
        twice = sr.recheck(source, shield(POSTURE + [EVAL, ('AS-E2', *EVAL[1:])]), profile.PROFILE)
        self.assertEqual(sum(r['note'] == 'added by the candidate' for r in twice['findings']), 1)

    def test_shield_on_the_source_only_blocks_and_unavailable_everywhere_is_not_run(self):
        self.assertEqual(sr.recheck(sr.review(shield(POSTURE), profile.PROFILE), UNAVAILABLE, profile.PROFILE)['status'], 'BLOCKED')
        self.assertEqual(sr.recheck(sr.review(UNAVAILABLE, profile.PROFILE), UNAVAILABLE, profile.PROFILE)['status'], 'NOT_RUN')
        self.assertEqual(sr.recheck(sr.review(UNAVAILABLE, profile.PROFILE), shield(POSTURE), profile.PROFILE)['baseline'], 'SOURCE_NOT_RUN')
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_MISSING'): sr.recheck(None, UNAVAILABLE, profile.PROFILE)

    def test_an_installed_shield_that_did_not_finish_blocks_and_never_becomes_not_run(self):
        result = sr.review(STUCK, profile.PROFILE)
        self.assertEqual((result['status'], result['reasons'], result['findings']), ('BLOCKED', ['AgentShield is installed but did not finish its check'], []))
        for lang in ('ko', 'en'): self.assertIn('did not finish', sr.text(result, lang)); self.assertNotIn('None', sr.text(result, lang))
        for source in (shield(POSTURE), UNAVAILABLE, STUCK):
            self.assertEqual(sr.recheck(sr.review(source, profile.PROFILE), STUCK, profile.PROFILE)['status'], 'BLOCKED')
        self.assertEqual(sr.review(dict(shield(POSTURE), installed=True), profile.PROFILE)['status'], 'REVIEWED')  # an observed report is judged by its findings
        plan = {'checks': {'shield': STUCK, 'security_review': sr.not_run()}}; report = {'shield_candidate': UNAVAILABLE, 'security_review': sr.recheck(sr.not_run(), UNAVAILABLE, profile.PROFILE)}
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_NOT_DERIVED'): sr.verify_package(plan, report, profile.PROFILE)  # relabelled as not run

    def test_every_way_an_installed_shield_fails_is_marked_and_a_missing_one_is_not(self):
        import subprocess
        ok = {'shield': {'path': '.', 'version': '0.3.2', 'extensions': ['.py'], 'files': {}}}
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'ROOT', Path(name).resolve()):
            lock = cores.ROOT / 'cores.lock.json'
            self.assertNotIn('installed', cores.shield('.'))
            for raw in (b'{}', b'{"loop":{}}'): lock.write_bytes(raw); self.assertNotIn('installed', cores.shield('.'))
            for raw in (b'{', b'[]', b'null', b'{"shield":null}', b'{"shield":{}}', b'{"shield":[]}', b'\xff'):
                with self.subTest(raw):
                    lock.write_bytes(raw); result = cores.shield('.'); self.assertEqual((result['status'], result.get('installed')), ('unavailable', True))
                    if raw != b'{"shield":{}}': self.assertEqual(cores.loop(1, 1)['status'], 'unavailable')
            lock.write_bytes(canonical(ok))
            for error in (subprocess.TimeoutExpired('x', 15), OSError('x'), Blocked('worker failed'), ValueError('not json'), KeyError('x'), RecursionError(), MemoryError()):
                with self.subTest(type(error).__name__), patch.object(cores, 'check_pack'), patch.object(cores, 'process', side_effect=error):
                    self.assertIs(cores.shield('.')['installed'], True)
            (cores.ROOT / 'shield_core').mkdir(); bundled = cores.ROOT / 'shield_core/lock.json'; bundled.write_bytes(canonical(dict(ok['shield'], version='bundled')))
            for raw, version in ((b'{}', 'bundled'), (b'{"loop":{}}', 'bundled'), (canonical(ok), '0.3.2')):  # an operator's entry replaces the bundled core
                lock.write_bytes(raw); self.assertEqual(cores.shield_pack()['version'], version)
            lock.unlink(); self.assertEqual(cores.shield_pack()['version'], 'bundled'); bundled.write_bytes(b'{')
            self.assertIs(cores.shield('.')['installed'], True); bundled.unlink()
            lock.write_bytes(canonical({'shield': ok['shield']})); self.assertEqual(cores.loop(1, 1)['reason'], 'cores.lock.json has no loop entry')
            lock.unlink()
            try: lock.symlink_to(cores.ROOT / 'gone')
            except OSError: return  # no links on this host
            self.assertIs(cores.shield('.')['installed'], True)

    def test_only_the_listed_risks_can_be_accepted_by_the_approval(self):
        sandbox = ('AS-S', 'EXCESSIVE_AGENCY', 'HIGH', 'No execution sandbox configuration detected', '.')
        egress = ('AS-E', 'DATA_LEAKAGE', 'MEDIUM', 'No network egress control detected', '.')
        argument = ('AS-A', 'TOOL_MISUSE', 'LOW', 'Argument-injection surface in hardened subprocess call', 'llm.py')
        sink = ('AS-K', 'TOOL_MISUSE', 'HIGH', 'User-controlled subprocess sink', 'llm.py')
        for rows in ([sandbox], [egress], [sandbox, egress, argument]):
            with self.subTest(len(rows)):
                result = sr.review(shield(POSTURE + rows, status='FAIL'), profile.PROFILE)
                self.assertEqual((result['status'], result['reasons'], result['counts']['NEEDS_APPROVAL']), ('REVIEWED', [], len(rows)))
                self.assertEqual(sr.recheck(result, shield(POSTURE + rows, status='FAIL'), profile.PROFILE)['status'], 'REVIEWED')
                self.assertEqual(sr.recheck(sr.review(shield(POSTURE), profile.PROFILE), shield(POSTURE + rows, status='FAIL'), profile.PROFILE)['status'], 'BLOCKED')  # added by the candidate
                for lang, word in (('ko', '받아들이는 것입니다'), ('en', 'approving accepts')): self.assertIn(word, sr.text(result, lang))
        refused = {'another serious finding': ([sandbox, EVAL], {}), 'a sink': ([sandbox, sink], {}), 'an unexplained FAIL': ([argument], {}),
                   'a higher severity': ([(*sandbox[:2], 'CRITICAL', *sandbox[3:])], {}), 'egress at HIGH': ([(*egress[:2], 'HIGH', *egress[3:])], {}),
                   'a mapped finding raised to HIGH': ([sandbox, ('AS-H', 'OBSERVABILITY_GAP', 'HIGH', 'No audit log directory detected', '.')], {}),
                   'another Shield version': ([sandbox], {'version': '0.4.0'}), 'an unknown verdict': ([sandbox], {'status': 'ERROR'})}
        for name, (rows, change) in refused.items():
            with self.subTest(name): self.assertEqual(sr.review(shield(rows, **{'status': 'FAIL', **change}), profile.PROFILE)['status'], 'BLOCKED')
        self.assertEqual(sr.review(shield([sandbox], status='FAIL'), 'closed-json-b')['status'], 'BLOCKED')  # no policy field to name
        self.assertFalse(set(sr.ACCEPTABLE) & set(sr.TABLE))
        for _, basis, note, korean in sr.ACCEPTABLE.values():
            self.assertTrue(note.isascii() and korean)
            for item in basis:
                if item.startswith('policy:'): self.assertIn(item[8:].split('/')[0], rp.POLICY_KEYS)
                else: self.assertIn(int(item.split(':')[1]), sr.STUDIO_OBLIGATIONS)

    def test_a_blocked_source_stays_blocked_and_a_non_pass_verdict_blocks(self):
        blocked_source = sr.review(shield(POSTURE + [EVAL], status='FAIL'), profile.PROFILE)
        vanished = sr.recheck(blocked_source, shield(POSTURE), profile.PROFILE)  # the candidate report no longer shows the cause
        self.assertEqual((vanished['status'], vanished['reasons']), ('BLOCKED', ['the admitted source review is BLOCKED']))
        for rows in (POSTURE, []):  # a FAIL verdict blocks even when every finding is mapped, or when none is reported
            with self.subTest(len(rows)):
                failed = sr.review(shield(rows, status='FAIL'), profile.PROFILE)
                self.assertEqual((failed['status'], failed['reasons']), ('BLOCKED', ['AgentShield verdict FAIL']))
                self.assertEqual(sr.recheck(sr.review(shield(POSTURE), profile.PROFILE), shield(rows, status='FAIL'), profile.PROFILE)['status'], 'BLOCKED')
        self.assertEqual(sr.review(dict(shield(POSTURE), raw={'findings': []}), profile.PROFILE)['reasons'], ['AgentShield verdict missing'])
        # The consumer path: a report whose candidate Shield said FAIL cannot be admitted, honestly labelled or relabelled.
        plan = {'checks': {'shield': shield(POSTURE), 'security_review': sr.review(shield(POSTURE), profile.PROFILE)}}
        honest = {'shield_candidate': shield(POSTURE, status='FAIL')}; honest['security_review'] = sr.recheck(plan['checks']['security_review'], honest['shield_candidate'], profile.PROFILE)
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_BLOCKING'): sr.verify_package(plan, honest, profile.PROFILE)
        relabelled = dict(honest, security_review=dict(honest['security_review'], status='REVIEWED', reasons=[]))
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_NOT_DERIVED'): sr.verify_package(plan, relabelled, profile.PROFILE)
        self.assertIn('AgentShield verdict FAIL', sr.text(honest['security_review'], 'en'))

    def test_closed_json_b_profile_has_no_package_or_studio_controls(self):
        result = sr.review(shield(POSTURE), studio_b.PROFILE)
        self.assertEqual({r['disposition'] for r in result['findings']}, {'OPEN'})
        self.assertTrue(all(r['basis'] == [] for r in result['findings']))

    # AC5 (text) ----------------------------------------------------------------------------------------------------------
    def test_summary_lists_blocking_then_open_first(self):
        text = sr.text(sr.review(shield(POSTURE + [EVAL]), profile.PROFILE), 'en').splitlines()
        order = [line.split(']')[0].strip(' [') for line in text[1:]]
        shown = [next((d for d in sr.DISPOSITIONS if sr.SHOWN.get(d, d) == o), o) for o in order]  # on screen DELEGATED_TO_STUDIO reads _RUNTIME
        self.assertEqual(shown, sorted(shown, key=sr.DISPOSITIONS.index)); self.assertEqual(order[0], 'BLOCKING')
        self.assertIn('NOT_RUN', sr.text(sr.not_run(), 'ko')); self.assertIn('shield_static_review', sr.text(sr.not_run(), 'en'))


class DeliveryBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name); self.engine = Engine(self.root / 'work')
        self.loop = patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test: real adapter not invoked')); self.loop.start()

    def tearDown(self):
        self.engine.close(); self.loop.stop(); self.temp.cleanup()

    def job(self, blobs, shields, invisible=False):
        source = self.root / ('input-%d' % len(list(self.root.glob('input-*')))); write_blobs(source, blobs)
        with patch.object(cores, 'shield', side_effect=list(shields)):
            row = self.engine.prepare(source, 1000, None, invisible); self.engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], self.engine._issue_review(row))  # the gate behind approve, for a plan review() would give no token
            self.engine.apply(row['id']); self.engine.verify(row['id'])
        return source, self.engine.get(row['id'])

    def export(self, source, row):
        out = self.root / ('pkg-' + row['id']); result = self.engine.export(row['id'], out)
        pins = {'manifest_sha256': digest((out / 'manifest.json').read_bytes()), 'tree_sha256': result['tree_sha256'], 'producer_revision': self.engine.boot,
                'original_tree': tree_digest(inventory(source)), 'candidate_tree': tree_digest(inventory(self.engine.folder(row['id']) / 'candidate')),
                'plan_sha256': row['plan_hash'], 'report_sha256': row['report_hash']}
        return out, pins

    def rewrite(self, out, pins, changes):
        """A producer that rewrites JSON documents and the manifest consistently and hands over matching pins."""
        pkg = self.root / ('alt-%d' % len(list(self.root.glob('alt-*')))); shutil.copytree(out, pkg)
        for name, change in changes.items():
            document = json_bytes((pkg / name).read_bytes()); change(document); (pkg / name).write_bytes(canonical(document))
        manifest = json_bytes((pkg / 'manifest.json').read_bytes())
        manifest['files'] = {k: digest(v) for k, v in inventory(pkg).items() if k != 'manifest.json'}; (pkg / 'manifest.json').write_bytes(canonical(manifest))
        blobs = inventory(pkg)
        return pkg, dict(pins, manifest_sha256=digest(blobs['manifest.json']), tree_sha256=tree_digest(blobs), plan_sha256=digest(blobs['plan.json']),
                         report_sha256=digest(blobs['verification.json']))

    def langgraph(self):
        return sources()[0][1]


class Delivery(DeliveryBase):
    # AC6 -----------------------------------------------------------------------------------------------------------------
    def test_plan_binds_the_review_and_the_consumer_rederives_it(self):
        source, row = self.job(self.langgraph(), [shield(POSTURE), shield(POSTURE)])
        self.assertEqual(row['payload']['checks']['security_review'], sr.review(row['payload']['checks']['shield'], profile.PROFILE))
        self.assertEqual(digest(canonical(row['payload'])), row['plan_hash'])
        out, pins = self.export(source, row)
        policy = json_bytes((out / rp.POLICY_FILE).read_bytes())['policy']
        self.assertNotIn(rp.SHIELD_NOT_RUN, policy['unverified']); self.assertEqual(policy['evidence']['security_review'], 'REVIEWED')
        self.assertIs(row['payload']['checks']['shield']['approval_granted'], False)  # observed results state no authority too
        admitted = consumer.consume(out, pins)
        self.assertEqual(admitted['security_review']['status'], 'REVIEWED'); self.assertIn('security_review', admitted['bindings'])
        artifact = lambda d: d['evaluation_record']['config'].update(artifact_revision=digest(canonical(plan_after)))
        def relabel(plan):
            plan['checks']['security_review']['findings'][0]['disposition'] = 'ADDRESSED_BY_CANDIDATE'
            plan_after.clear(); plan_after.update(plan)
        plan_after = {}
        pkg, new = self.rewrite(out, pins, {'plan.json': relabel, 'handoff.json': artifact})
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_NOT_DERIVED'): consumer.consume(pkg, new)
        with self.assertRaisesRegex(Blocked, 'PLAN_PIN_MISMATCH'): consumer.consume(pkg, pins | {k: new[k] for k in ('manifest_sha256', 'tree_sha256')})

    # AC2 -----------------------------------------------------------------------------------------------------------------
    def test_a_finding_added_by_the_candidate_stops_the_recheck_and_every_export(self):
        extra = ('AS-NEW', 'TOOL_MISUSE', 'LOW', 'No tool registry / contract catalog detected', 'graph.py')
        with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_BLOCKING: LOW No tool registry'):
            self.job(self.langgraph(), [shield(POSTURE), shield(POSTURE + [extra])])
        job = self.engine.list()[0]['id']; self.assertEqual(self.engine.get(job)['state'], 'RECHECK_FAILED')
        with self.assertRaises(Blocked): self.engine.export(job, self.root / 'never')
        self.assertFalse((self.root / 'never').exists())

    def test_a_blocked_source_or_a_failed_candidate_verdict_stops_the_recheck_and_the_a_export(self):
        # The closed-JSON B profile needs the reviewed consumer core before its recheck reaches Shield; not covered here.
        cases = {'blocked source, clean candidate': ([shield(POSTURE + [EVAL], status='FAIL'), shield(POSTURE)],
                                                     'SECURITY_REVIEW_BLOCKING: the admitted source review is BLOCKED$'),
                 'mapped findings, candidate FAIL': ([shield(POSTURE), shield(POSTURE, status='FAIL')], 'SECURITY_REVIEW_BLOCKING: AgentShield verdict FAIL$')}
        for name, (shields, error) in cases.items():
            with self.subTest(name):
                known = {r['id'] for r in self.engine.list()}
                with patch.object(sr, 'need_open'), self.assertRaisesRegex(Blocked, error): self.job(self.langgraph(), shields)  # the gate behind approve
                job, = {r['id'] for r in self.engine.list()} - known
                self.assertEqual(self.engine.get(job)['state'], 'RECHECK_FAILED')
                with self.assertRaisesRegex(Blocked, 'REPORT_UNAVAILABLE_OR_CHANGED'): self.engine.export(job, self.root / ('never-' + job))
                self.assertFalse((self.root / ('never-' + job)).exists())

    def test_a_blocked_review_is_refused_at_approval_with_its_reasons(self):
        for shields, reason in (([shield(POSTURE + [EVAL], status='FAIL')], r'AgentShield verdict FAIL; CRITICAL Use of eval\(\) \(graph.py\)'),
                                ([STUCK], 'AgentShield is installed but did not finish')):
            with self.subTest(reason):
                known = {r['id'] for r in self.engine.list()}
                with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_BLOCKING: ' + reason): self.job(self.langgraph(), shields)
                job, = {r['id'] for r in self.engine.list()} - known
                self.assertEqual((self.engine.get(job)['state'], self.engine.approvals), ('REVIEW_REQUIRED', {}))
                with self.assertRaisesRegex(Blocked, 'APPROVAL_UNAVAILABLE'): self.engine.apply(job)

    def test_a_shield_that_stops_after_the_approval_blocks_the_recheck(self):
        for first in (shield(POSTURE), UNAVAILABLE):
            with self.subTest(first['status']), self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_BLOCKING: AgentShield is installed but did not finish'):
                self.job(self.langgraph(), [first, STUCK])

    def test_the_command_line_refuses_a_blocked_review_before_asking(self):
        import io
        from platform_candidate_v014 import cli
        source = self.root / 'cli-in'; write_blobs(source, self.langgraph()); asked = []
        with patch.object(cores, 'shield', return_value=STUCK):
            for extra in ([], ['--json']):
                out, err = io.StringIO(), io.StringIO()
                self.assertEqual(cli.main(['inspect', str(source), '--limit', '100', '--workspace', str(self.root / 'cli-ws'), *extra], out, err), cli.EXIT_REFUSED)
                self.assertIn('SECURITY_REVIEW_BLOCKING', err.getvalue()); self.assertIn('BLOCKED', out.getvalue()); self.assertNotIn('Review ready', out.getvalue())
            args = cli.parser().parse_args(['deliver', str(source), '--limit', '100', '--workspace', str(self.root / 'cli-ws'), '--out', str(self.root / 'cli-pkg')])
            with self.assertRaisesRegex(Blocked, 'SECURITY_REVIEW_BLOCKING'): cli.deliver(args, io.StringIO(), ask=asked.append, interactive=True)
        self.assertEqual((asked, (self.root / 'cli-pkg').exists()), ([], False))
        engine = Engine(self.root / 'cli-ws')
        try: self.assertEqual(sorted(r['state'] for r in engine.list()), ['REJECTED', 'REVIEW_REQUIRED', 'REVIEW_REQUIRED'])
        finally: engine.close()

    def test_the_consumer_refuses_a_package_whose_recorded_shield_verdict_is_fail(self):
        source, row = self.job(self.langgraph(), [shield(POSTURE), shield(POSTURE)])
        out, pins = self.export(source, row)

        def forged(plan_change=None, report_change=None):
            """Rewrites plan/verification and the handoff fields that bind their digests, as a consistent producer would."""
            after = {}
            def keep(name, change):
                def run(document): change(document, after); after[name] = document
                return run
            def handoff(document):
                if 'plan' in after: document['evaluation_record']['config']['artifact_revision'] = digest(canonical(after['plan']))
                if 'report' in after: document['evidence']['report_sha256'] = document['evaluation_record']['result']['sha256'] = digest(canonical(after['report']))
            changes = {'plan.json': keep('plan', plan_change)} if plan_change else {}
            if report_change: changes['verification.json'] = keep('report', report_change)
            return self.rewrite(out, pins, dict(changes, **{'handoff.json': handoff}))

        source_review = row['payload']['checks']['security_review']
        def fail(report, _): report['shield_candidate']['raw']['status'] = 'FAIL'
        def drop(report, _): del report['shield_candidate']['source_check']
        def add(report, _): report['shield_candidate']['source_check'] = [{'path': 'graph.py', 'line': 1, 'title': 'T', 'evidence': 'e'}]
        def add_and_rederive(report, after):
            add(report, after); report['security_review'] = sr.recheck(source_review, report['shield_candidate'], profile.PROFILE)
        def fail_and_rederive(report, after):
            fail(report, after); report['security_review'] = sr.recheck(after.get('plan', {'checks': {'security_review': source_review}})['checks']['security_review'], report['shield_candidate'], profile.PROFILE)
        def rederive(report, after): report['security_review'] = sr.recheck(after['plan']['checks']['security_review'], report['shield_candidate'], profile.PROFILE)
        def blocked_source(plan, _):
            plan['checks']['shield']['raw']['status'] = 'FAIL'; plan['checks']['security_review'] = sr.review(plan['checks']['shield'], profile.PROFILE)
        for (plan_change, report_change), error in (((None, fail), 'SECURITY_REVIEW_NOT_DERIVED'), ((None, fail_and_rederive), 'SECURITY_REVIEW_BLOCKING'),
                                                    ((blocked_source, rederive), 'SECURITY_REVIEW_BLOCKING'), ((None, drop), 'SECURITY_REVIEW_SOURCE_CHECK_MALFORMED'),
                                                    ((None, add), 'SECURITY_REVIEW_NOT_DERIVED'), ((None, add_and_rederive), 'SECURITY_REVIEW_BLOCKING')):
            with self.subTest((plan_change and plan_change.__name__, report_change.__name__)):
                pkg, new = forged(plan_change, report_change)
                with self.assertRaisesRegex(Blocked, error): consumer.consume(pkg, new)

    # AC4 -----------------------------------------------------------------------------------------------------------------
    def test_unavailable_shield_is_named_in_plan_report_policy_and_consumer(self):
        source, row = self.job(self.langgraph(), [UNAVAILABLE, UNAVAILABLE])
        self.assertEqual(row['payload']['checks']['security_review']['status'], 'NOT_RUN')
        self.assertEqual(self.engine.report(row['id'])['security_review']['status'], 'NOT_RUN')
        out, pins = self.export(source, row); policy = json_bytes((out / rp.POLICY_FILE).read_bytes())['policy']
        self.assertEqual(policy['unverified'][-1], rp.SHIELD_NOT_RUN); self.assertEqual(policy['evidence']['security_review'], 'NOT_RUN')
        self.assertEqual(consumer.consume(out, pins)['security_review']['status'], 'NOT_RUN')

    # AC8 -----------------------------------------------------------------------------------------------------------------
    def test_candidates_add_only_the_guard_and_never_files_that_silence_shield(self):
        for name, blobs, entry in sources():
            for invisible in (False, True):
                with self.subTest((name, invisible)):
                    _, candidate, _ = profile.propose(blobs, 1000, invisible=invisible)
                    self.assertEqual(set(candidate), set(blobs)); self.assertEqual({k for k in blobs if blobs[k] != candidate[k]}, {entry})


class InvisibleRule(unittest.TestCase):
    GUARDS = {'langgraph': (lambda: profile.guard(1000, True), '', 'foundry_input_guard', lambda f, s: f({'input': s})),
              'tool-and-raw': (lambda: tool_profile.guard(1000, True), 'def f(state):\n', 'f', lambda f, s: f({'input': s})),
              'openai-agents': (lambda: openai_tool_profile.guard(1000, True), 'def f(input):\n', 'f', lambda f, s: f(s)),
              'crewai-flow': (lambda: crewai_flow_profile.guard(1000, True), '', '_foundry_payload_guard', lambda f, s: f({'input': s}))}
    SCAN = [*range(0, 0x3000), *range(0xFEF0, 0x10000), *range(0xE0000, 0xE0100)]

    def compiled(self, key):
        text, prefix, name, call = self.GUARDS[key]
        scope = {}; exec(compile(prefix + text() + ('    return None\n' if prefix else ''), '<foundry guard>', 'exec'), scope)  # Foundry-authored text only
        def refused(value):
            try: call(scope[name], value)
            except ValueError: return True
            return False
        return refused

    # B1 ------------------------------------------------------------------------------------------------------------------
    def test_every_generated_guard_decides_exactly_like_the_table(self):
        for key in self.GUARDS:
            refused = self.compiled(key)
            with self.subTest(key):
                self.assertEqual([c for c in self.SCAN if refused(chr(c))], [c for c in self.SCAN if input_rules.rejects(chr(c))])
                for low, high in input_rules.RANGES: self.assertTrue(refused('a' + chr(low) + 'b') and refused(chr(high)))
                for ok in ('', 'hello', '한글 Mix', 'Straße', 'e\u0301', '\t\n\r', 'x' * 1000): self.assertFalse(refused(ok))
                self.assertTrue(refused('x' * 1001))

    # B2 ------------------------------------------------------------------------------------------------------------------
    def test_rule_off_keeps_every_guard_byte(self):
        for guard in (profile.guard, tool_profile.guard, openai_tool_profile.guard, crewai_flow_profile.guard):
            self.assertEqual(guard(500), guard(500, False)); self.assertNotIn('ord(', guard(500))

    # B4 / B5 -------------------------------------------------------------------------------------------------------------
    def test_fixtures_and_unguarded_profiles_refuse_the_rule(self):
        blobs = sources()[0][1]; cases = json_bytes(blobs['fixtures.json']); cases[0].update(input={'input': 'a\u200bb'}, expected={'answer': 'OK:A\u200bB'})
        with self.assertRaisesRegex(Blocked, 'FIXTURE_REJECTED_BY_INPUT_RULES'): profile.propose(dict(blobs, **{'fixtures.json': canonical(cases)}), 1000, invisible=True)
        for claimed in ({'vendor/declarative_workflow.py': b''}, {'definition.json': b'{}'}):
            with self.assertRaisesRegex(Blocked, 'INPUT_RULES_UNSUPPORTED_FOR_PROFILE'): profile.propose(claimed, 1000, invisible=True)

    def test_only_the_exact_rule_is_accepted(self):
        changed = input_rules.describe(); changed['reject_codepoint_ranges'].pop()
        with self.assertRaisesRegex(Blocked, 'INPUT_RULES_UNSUPPORTED'): input_rules.selected({'input_rules': changed})
        self.assertFalse(input_rules.selected({})); self.assertTrue(input_rules.selected({'input_rules': input_rules.describe()}))


class RuleDelivery(DeliveryBase):
    # B3 ------------------------------------------------------------------------------------------------------------------
    def test_six_profiles_deliver_and_consume_with_the_rule(self):
        for name, blobs, _ in sources():
            with self.subTest(name):
                source, row = self.job(blobs, [UNAVAILABLE, UNAVAILABLE], invisible=True)
                self.assertEqual(row['payload']['input_rules'], input_rules.describe())
                self.assertIn('input_rules', row['payload']['impact']['changed'][-1])
                self.assertEqual(self.engine.report(row['id'])['input_guard']['input_rules'], input_rules.describe())
                out, pins = self.export(source, row)
                self.assertEqual(json_bytes((out / rp.POLICY_FILE).read_bytes())['policy']['entrypoint']['input_rules'], input_rules.describe())
                self.assertEqual(consumer.consume(out, pins)['input_rules'], input_rules.describe())

    def test_dropping_the_rule_from_the_plan_is_caught(self):
        source, row = self.job(self.langgraph(), [UNAVAILABLE, UNAVAILABLE], invisible=True); out, pins = self.export(source, row)
        pkg, new = self.rewrite(out, pins, {'plan.json': lambda plan: plan.pop('input_rules')})
        with self.assertRaisesRegex(Blocked, 'CANDIDATE_NOT_DERIVED_FROM_ORIGINAL'): consumer.consume(pkg, new)


class DesktopSecurityReview(unittest.TestCase):
    # AC5 (screen) --------------------------------------------------------------------------------------------------------
    def test_review_precedes_the_diff_and_the_rule_is_restored_on_reopen(self):
        import tkinter as tk
        from platform_candidate_v014.desktop import Desktop, TEXT
        try: root = tk.Tk()
        except tk.TclError as exc: self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this focused Tk check did not run and is not a pass')
        root.withdraw()
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=shield(POSTURE)), patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            ui = Desktop(root, Path(name) / 'work'); ui.language.set('ko'); source = langgraph_fixtures(Path(name))
            try:
                job = ui.engine.prepare(source, 1000, None, True)['id']
                ui.refresh(); ui.jobs.set(job + ' | REVIEW_REQUIRED'); ui.reopen(); body = ui.text.get('1.0', 'end')
                self.assertLess(body.index('보안 심사 (AgentShield 0.3.2): REVIEWED'), body.index('--- original/graph.py'))
                self.assertLess(body.index('[OPEN]'), body.index('[DELEGATED_TO_RUNTIME]'))
                self.assertEqual((ui.widgets['approve'].winfo_manager(), str(ui.widgets['approve'].cget('state'))), ('pack', 'disabled'))  # opens with the tick
                with patch.object(cores, 'shield', return_value=STUCK): blocked = ui.engine.prepare(source, 1000)['id']
                ui.refresh(); ui.jobs.set(blocked + ' | REVIEW_REQUIRED'); ui.reopen()
                self.assertEqual((ui.guide_action.cget('text'), ui.widgets['approve'].winfo_manager(), ui.confirm_row.winfo_manager()), ('보안 심사에서 차단됐습니다', '', ''))
                self.assertNotEqual(str(ui.widgets['approve'].cget('style')), 'Primary.TButton'); self.assertIn('[BLOCKING]', ui.text.get('1.0', 'end'))
                ui.jobs.set(job + ' | REVIEW_REQUIRED'); ui.reopen()
                self.assertEqual(ui.invisible.get(), '1'); self.assertEqual(ui.labels['invisible'].cget('text'), TEXT['ko']['invisible'])
            finally: ui.close()


if __name__ == '__main__':
    unittest.main()
