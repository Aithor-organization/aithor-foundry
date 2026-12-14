"""docs/API.md must say what the code does: names, signatures, states, refusal codes, options and result keys are compared
with the code or with a real inspect-to-export run, so the document fails here instead of going stale."""
import inspect
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from platform_candidate_v014 import cli, consumer, frontend_contract, review_view, runtime_policy, security_review, step_guide
from platform_candidate_v014.dependencies import cores
from platform_candidate_v014.engine import CALLS, Engine
from platform_candidate_v014.tests import fixtures

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / 'docs/API.md').read_text(encoding='utf-8')
# Engine methods that are parts of the documented calls, not calls of their own.
INTERNAL = {'state', 'entry', 'record', 'disjoint', 'checkpoint', 'bound', 'in_time', 'require_approval', 'folder', 'recovery_assessment',
            'export_record', 'begin_export', 'failed_export', 'export_b', 'sdk_pins', 'sdk_result', 'sdk_bind', 'sdk_record',
            'next_call', 'stopped'}
TEST_ONLY = {'fail_at'}  # fault injection used by the suites


def section(heading):
    level = re.match('#+', heading)[0]
    return re.split(r'\n#{1,%d} ' % len(level), DOC.split('\n' + heading + '\n', 1)[1], maxsplit=1)[0]


def first_column(text):
    return [cell for line in text.split('\n') if line.startswith('| `') for cell in re.findall('`([^`]+)`', line.split('|')[1])]


class ApiDocument(unittest.TestCase):
    def test_every_public_engine_method_is_documented_with_its_signature(self):
        for name, method in inspect.getmembers(Engine, inspect.isfunction):
            if name.startswith('_') or name in INTERNAL: continue
            with self.subTest(method=name):
                shown = re.findall(r'`%s\(([^`)]*)\)' % re.escape(name), DOC)
                wanted = ', '.join(p.name if p.default is p.empty else '%s=%r' % (p.name, p.default) for p in list(inspect.signature(method).parameters.values())[1:] if p.name not in TEST_ONLY)
                self.assertIn(wanted, shown)
        self.assertEqual(INTERNAL - {name for name, _ in inspect.getmembers(Engine, inspect.isfunction)}, set())

    def test_state_table_lists_every_state_and_the_calls_the_engine_accepts(self):
        table = {}
        for line in section('## 작업 상태').split('\n'):
            if line.startswith('| `'): cells = line.split('|'); table[re.search('`([^`]+)`', cells[1])[1]] = set(re.findall('`([^`]+)`', cells[3]))
        self.assertEqual(set(table), set(step_guide.NAMES) - {None})
        for state, calls in table.items():
            self.assertEqual(calls, {call for call, states in CALLS.items() if state in states}, state)

    def test_front_end_contract_names_real_refusals_and_the_shared_test(self):
        text = section('## 화면이 반드시 지킬 것'); rows = [line.split('|')[2] for line in text.split('\n') if line.startswith('| ') and not line.startswith('| 규칙')]
        listed = set(first_column(section('### `Engine`의 거부 코드'))); codes = set(re.findall('`([A-Z_]{6,})`', ' '.join(row for row in rows if row.startswith(' 엔진'))))
        self.assertTrue(codes); self.assertEqual(codes - listed, set())
        self.assertEqual({row.split(':')[0].strip() for row in rows}, {'엔진', '계약 시험', '화면의 의무'})
        for name in re.findall('`(FrontEndContract|ReferenceScreen)`', text): self.assertTrue(hasattr(frontend_contract, name))
        for path in re.findall(r'`(platform_candidate_v014/[a-z_]+\.py)`', text): self.assertTrue((ROOT / path).is_file(), path)

    def test_the_first_example_runs_as_written(self):
        code = re.search(r'```python\n(.*?)```', section('## 한 번에 보기'), re.S)[1]; shown = io.StringIO()
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')), patch.object(Path, 'home', return_value=Path(name).resolve()), redirect_stdout(shown):
            base = Path(name).resolve(); code = code.replace("Path('guarded-agent')", 'Path(%r)' % str(base / 'out')).replace("Path('examples/", "Path('%s/examples/" % ROOT.as_posix())  # a Windows path would turn \\a into an escape
            answer = lambda prompt: 'APPROVE ' + re.search(r'^Plan hash: (\w+)$', shown.getvalue(), re.M)[1]
            values = {'input': answer}; exec(compile(code, 'docs/API.md', 'exec'), values)
            self.assertEqual((values['report']['status'], (base / 'out/manifest.json').is_file()), ('PASS_STATIC_DELIVERY', True))

    def test_every_refusal_code_of_the_engine_is_listed_and_no_listed_code_is_invented(self):
        listed = set(first_column(section('### `Engine`의 거부 코드')))
        raised = set(re.findall(r"Blocked\('([A-Z][A-Z0-9_]{6,})", (ROOT / 'platform_candidate_v014/engine.py').read_text(encoding='utf-8')))
        self.assertEqual(raised - listed - {'CANCELLED'}, set())
        code = ''.join(p.read_text(encoding='utf-8') for p in (ROOT / 'platform_candidate_v014').glob('*.py') if not p.name.startswith('tests'))
        self.assertEqual({name for name in listed if name not in code}, set())

    def test_command_line_options_and_exit_codes(self):
        text = section('## 명령줄')
        for name, sub in next(a for a in cli.parser()._actions if a.dest == 'command').choices.items():
            line = next(row for row in text.split('\n') if 'cli %s ' % name in row)
            for action in sub._actions:
                for option in action.option_strings:
                    if option not in ('-h', '--help'): self.assertIn(option, line, name)
        self.assertEqual(set(re.findall(r'^\| ([0-9]+) \|', text, re.M)), {str(v) for v in (cli.EXIT_OK, cli.EXIT_ERROR, cli.EXIT_REFUSED, cli.EXIT_NOT_APPROVED, cli.EXIT_INTERRUPTED)})
        self.assertIn(str(cli.DEFAULT_WORKSPACE.name), text)
        for pin in consumer.PINS: self.assertIn('--' + pin.replace('_', '-'), section('### 패키지 받는 쪽 확인'))

    def test_security_review_values(self):
        text = section('### 보안 심사')
        for value in (security_review.SCHEMA, security_review.SOURCE_CHECK, *security_review.STATUSES, *security_review.DISPOSITIONS): self.assertIn('`%s`' % value, text)

    def test_documented_keys_and_files_match_a_real_run(self):
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            base = Path(name).resolve(); source = fixtures(base); engine = Engine(base / 'work'); out = base / 'out'
            try:
                row = engine.prepare(source, 1000); review = row['payload']['checks']['security_review']
                for key in first_column(section('### `prepare(source, limit=1000, cancel=None, reject_invisible=False, entry=None, reject_blank=False, output_limit=None, max_turns=None, agent_policy=None, check_env=False) -> row`')):
                    if '[' not in key: self.assertIn(key, dict(row, **row['payload']))
                self.assertEqual(set(first_column(section('### 보안 심사'))) & set(review), set(review) - {'baseline'})
                text = section("### `review(job, language='ko', expert=False) -> dict`"); answer = engine.review(row['id']); self.assertEqual(set(first_column(text)), set(answer))
                kinds = re.search(r'`kind`는 나오는 순서대로 (.*?)이며', text, re.S)[1]; self.assertEqual(re.findall('`([a-z_]+)`', kinds), [k for k in review_view.TITLES['ko'] if k not in ('changed', 'preserved')])
                self.assertEqual(list(review_view.TITLES['ko']), list(review_view.TITLES['en']))
                for key in answer['sections'][0]: self.assertIn('`%s`' % key, text)
                engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], answer['token']); engine.apply(row['id']); report = engine.verify(row['id'])
                self.assertEqual(report['status'], 'PASS_STATIC_DELIVERY'); self.assertIn('security_review', report)
                result = engine.export(row['id'], out)
                documented = first_column(section("### `export(job, destination, mode='A', cancel=None) -> dict`")); self.assertEqual(set(documented), set(result))
                listed = {n.rstrip('/') for n in first_column(section('## A 패키지 형식').split('\n### ')[0])}
                self.assertEqual({p.name for p in out.iterdir()}, listed - {'task-oracle.json'})
                self.assertEqual(json.loads((out / runtime_policy.POLICY_FILE).read_bytes())['policy']['schema'], 'foundry-runtime-policy/v1')
                self.assertEqual(consumer.consume(out, engine.get(row['id'])['export_pins'])['status'], 'STATIC_A_PACKAGE_ADMITTED')
                for key in ('id', 'source', 'state', 'ledger_state', 'export_path', 'recovery_certainty', 'recovery_reasons', 'recorded_unconfirmed_exports'):
                    self.assertIn(key, engine.list()[0]); self.assertIn('`%s`' % key, DOC)
            finally: engine.close()


if __name__ == '__main__':
    unittest.main()
