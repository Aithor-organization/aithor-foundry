"""CLI over the real Engine: exit codes, the exact approval line, refusal of non-terminal approval, and the export."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import cli
from .dependencies import cores, inventory
from .engine import Engine
from .tests import fixtures


class Cli(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name).resolve()
        self.source = fixtures(self.root); self.ws = self.root / 'ws'
        for name in ('shield', 'loop'):
            p = patch.object(cores, name, return_value=cores.unavailable(name, 'unit test: real adapter not invoked')); p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *argv, **deliver_options):
        out, err = io.StringIO(), io.StringIO()
        if deliver_options:
            real = cli.deliver
            with patch.object(cli, 'deliver', lambda args, o: real(args, o, **deliver_options)):
                code = cli.main(list(argv), out, err)
        else:
            code = cli.main(list(argv), out, err)
        return code, out.getvalue(), err.getvalue()

    def states(self):
        engine = Engine(self.ws)
        try: return [row['state'] for row in engine.db.execute('SELECT state FROM jobs')]
        finally: engine.close()

    def test_inspect_prints_the_plan_and_exits_zero(self):
        code, out, _ = self.run_cli('inspect', str(self.source), '--limit', '100', '--workspace', str(self.ws))
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn('+def foundry_input_guard(state):', out); self.assertIn('Plan hash: ', out)
        code, out, _ = self.run_cli('inspect', str(self.source), '--limit', '100', '--workspace', str(self.ws), '--json')
        record = json.loads(out)
        self.assertEqual(record['diagnostics']['method'], 'AST_HEURISTIC')
        self.assertEqual(record['diagnostics']['cost_tokens_latency'], 'NOT_MEASURED')
        self.assertEqual((code, record['status'], len(record['plan_hash'])), (cli.EXIT_OK, 'REVIEW_REQUIRED', 64))

    def test_limit_defaults_to_the_app_value(self):
        code, out, _ = self.run_cli('inspect', str(self.source), '--workspace', str(self.ws))
        self.assertEqual(code, 0); self.assertIn('len(state["input"]) > 1000', out)
        from platform_candidate_v014 import cli
        self.assertEqual(cli.parser().parse_args(['inspect', 'x']).limit, cli.DEFAULT_LIMIT)

    def test_refusal_keeps_its_code_and_exits_two(self):
        code, out, err = self.run_cli('inspect', str(self.source), '--limit', '1', '--workspace', str(self.ws))
        self.assertEqual((code, out), (cli.EXIT_REFUSED, ''))
        self.assertTrue(err.startswith('REFUSED: FIXTURE_EXCEEDS_LIMIT'), err)

    def test_container_check_runs_agent_code_only_when_asked(self):
        with patch.object(Engine, 'run_container_check', side_effect=AssertionError('must not start')):
            code, out, err = self.run_cli('container-check', 'job-1', '--workspace', str(self.ws))
        self.assertEqual((code, out), (cli.EXIT_REFUSED, ''))
        self.assertTrue(err.startswith('REFUSED: CODE_EXECUTION_NOT_REQUESTED'), err)
        self.assertIn('--run-agent-code', err)
        with patch.object(Engine, 'run_container_check', return_value={'outcome': 'GUARD_OBSERVED_IN_CONTAINER', 'native_sdk_execution': 'RUN', 'file': 'x'}) as run:
            code, out, _ = self.run_cli('container-check', 'job-1', '--run-agent-code', '--workspace', str(self.ws))
        self.assertEqual(code, cli.EXIT_OK); run.assert_called_once()

    def test_deliver_exports_only_after_the_exact_line(self):
        typed = []
        def ask(prompt):
            line = prompt.splitlines()[1]; typed.append(line); return line
        code, out, err = self.run_cli('deliver', str(self.source), '--limit', '100', '--workspace', str(self.ws), '--out', str(self.root / 'pkg'), ask=ask, interactive=True)
        self.assertEqual((code, err), (cli.EXIT_OK, ''), err)
        self.assertTrue(typed[0].startswith('APPROVE ') and len(typed[0]) == 72)
        self.assertIn('Recheck: PASS_STATIC_DELIVERY', out)
        self.assertTrue((self.root / 'pkg/source/graph.py').is_file())
        self.assertEqual(self.states(), ['EXPORTED'])
        self.assertEqual(inventory(self.source), inventory(self.root / 'pkg/original'))  # the original travels unchanged

    def test_wrong_line_rejects_and_writes_nothing(self):
        code, out, _ = self.run_cli('deliver', str(self.source), '--limit', '100', '--workspace', str(self.ws), '--out', str(self.root / 'pkg'),
                                    ask=lambda prompt: 'APPROVE ' + '0' * 64, interactive=True)
        self.assertEqual(code, cli.EXIT_NOT_APPROVED); self.assertIn('Not approved', out)
        self.assertFalse((self.root / 'pkg').exists()); self.assertEqual(self.states(), ['REJECTED'])

    def test_piped_input_cannot_approve(self):
        asked = []
        code, _, err = self.run_cli('deliver', str(self.source), '--limit', '100', '--workspace', str(self.ws), '--out', str(self.root / 'pkg'),
                                    ask=lambda prompt: asked.append(prompt) or '', interactive=False)
        self.assertEqual((code, asked), (cli.EXIT_NOT_APPROVED, []))
        self.assertIn('APPROVAL_REQUIRES_TERMINAL', err)
        self.assertFalse((self.root / 'pkg').exists()); self.assertEqual(self.states(), ['REJECTED'])


if __name__ == '__main__':
    unittest.main()
