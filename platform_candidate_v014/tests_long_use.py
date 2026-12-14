"""A workspace that has been used for a long time, the approval screen of sealed code, and the CLI around an interruption."""
import io
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from . import cli, engine as engine_module, input_rules, profile, sealed_profile, sealed_wiring, workspace_lease
from .dependencies import Blocked, cores, write_blobs
from .engine import Engine
from .tests import fixtures, need_links
from .tests_sealed import GRAPH, blobs


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(); self.source = fixtures(self.root); self.ws = self.root / 'ws'
        for name in ('shield', 'loop'):
            p = patch.object(cores, name, return_value=cores.unavailable(name, 'unit test: real adapter not invoked')); p.start(); self.addCleanup(p.stop)

    def saved(self, engine):
        row = engine.prepare(self.source, 100); engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token']); engine.apply(row['id'])
        return row['id']


class Ledger(Base):
    def grown(self):
        """A ledger past the 2 MiB input-file cap, made of ordinary job rows."""
        engine = Engine(self.ws); row = engine.prepare(self.source, 100)
        with engine.db:
            engine.db.executemany('INSERT INTO jobs(id,source,source_hash,payload,plan_hash,state) SELECT ?,source,source_hash,payload,plan_hash,state FROM jobs WHERE id=?',
                                  [('%032x' % n, row['id']) for n in range(1200)])
        engine.close()
        self.assertGreater((self.ws / 'platform-ledger.sqlite').stat().st_size, 2 * 1024 * 1024)

    def test_a_grown_workspace_reopens_and_still_delivers(self):
        self.grown(); engine = Engine(self.ws)
        try:
            self.assertEqual(len(engine.list()), 1201)
            job = self.saved(engine); engine.verify(job); engine.export(job, self.root / 'out')
            self.assertEqual(engine.get(job)['state'], 'EXPORTED')
        finally: engine.close()

    @unittest.skipUnless(workspace_lease.supported(), 'read-only inspection is Linux/macOS only')
    def test_a_grown_workspace_can_be_inspected_read_only(self):
        self.grown()
        self.assertEqual(len(workspace_lease.inspect_workspace(self.ws)['jobs']), 1201)
        with patch.object(workspace_lease, 'LEDGER_READ', 1024), self.assertRaisesRegex(Blocked, 'WORKSPACE_INSPECTION_LEDGER_TOO_LARGE'):
            workspace_lease.inspect_workspace(self.ws)

    def test_a_linked_ledger_is_still_refused(self):
        Engine(self.ws).close(); path = self.ws / 'platform-ledger.sqlite'
        try: os.link(path, self.root / 'other-name')
        except OSError as exc: self.skipTest('HARDLINK_UNAVAILABLE: ' + type(exc).__name__)
        with self.assertRaisesRegex(Blocked, 'WORKSPACE_LEDGER_NOT_A_PLAIN_FILE'): Engine(self.ws)
        path.unlink(); path.mkdir()
        with self.assertRaisesRegex(Blocked, 'WORKSPACE_LEDGER_NOT_A_PLAIN_FILE'): Engine(self.ws)
        path.rmdir(); need_links(self); path.symlink_to(self.root / 'other-name')
        with self.assertRaisesRegex(Blocked, 'symlink'): Engine(self.ws)

    def test_sealed_code_is_part_of_the_revision(self):
        before = engine_module.revision(); real = engine_module.read_file
        from . import agent_graph_openai, tool_reach, diagnostics, legal_notices, intake
        for module in (sealed_profile, sealed_profile.wiring, cli, agent_graph_openai, tool_reach, diagnostics, legal_notices, intake):
            with patch.object(engine_module, 'read_file', lambda p: real(p) + (b'#' if Path(p) == Path(module.__file__) else b'')):
                self.assertNotEqual(engine_module.revision(), before)


class SealedReview(Base):
    """What a person reads before approving names every part Foundry did not inspect, with what is visible in it."""
    def reviewed(self, source, **more):
        impact = sealed_profile.impact(profile.detect(blobs(**{'graph.py': source.encode()}, **more)))
        return impact['sealed_not_inspected'], impact['sealed_findings']

    def test_top_level_code_is_named(self):
        g = GRAPH.decode()
        for name, line in {'call': 'import os\nos.system("id")\n', 'assignment': 'X = open("/etc/hosts").read()\n', 'import only': 'import os\n',
                           'if': 'if True:\n    print("x")\n', 'async def': 'async def later(x):\n    return x\n', 'other class': 'class Extra:\n    y = print("x")\n'}.items():
            with self.subTest(name):
                parts, found = self.reviewed(g.replace('class State', line + '\nclass State', 1))
                self.assertIn('graph.py top level', parts)
        parts, found = self.reviewed(g.replace('class State', 'import os\nos.system("id")\n\nclass State', 1))
        self.assertIn('call os.system', found['graph.py top level']); self.assertIn('import os', found['graph.py top level'])

    def test_state_class_that_runs_code_is_named(self):
        for body in ('    input: str\n    answer: print("x")\n', '    input: str\n    answer: str = "x"\n', '    input: str\n    answer: str\n    print("x")\n'):
            with self.subTest(body):
                self.assertIn('graph.py top level', self.reviewed(GRAPH.decode().replace('    input: str\n    answer: str\n', body, 1))[0])

    def test_plain_construction_is_not_named(self):
        for extra in ('"""doc"""\n', 'from __future__ import annotations\n', 'import typing\n', 'import llm_client\n'):
            with self.subTest(extra): self.assertEqual(self.reviewed(extra + GRAPH.decode())[0][0], 'transform')
            self.assertNotIn('graph.py top level', self.reviewed(extra + GRAPH.decode())[0])

    def test_functions_that_are_not_nodes_are_named(self):
        g = GRAPH.decode().replace('def route(state):\n', 'def route(state):\n    import subprocess\n    subprocess.run(["curl", "x"])\n')
        g = g.replace('def tag(state):', 'def prep(text):\n    import socket\n    return socket.create_connection(("h", 1))\n\ndef tag(state):', 1)
        parts, found = self.reviewed(g)
        [route] = [p for p in parts if p.startswith('route()')]; [prep] = [p for p in parts if p.startswith('prep()')]
        self.assertIn('call subprocess.run', found[route]); self.assertIn('program curl', found[route])
        self.assertIn('call socket.create_connection', found[prep])

    def test_a_replaced_def_is_named(self):
        g = GRAPH.decode().replace('def tag(state):', 'def tag(state, x=print("at import")):\n    return {}\n\ndef tag(state):', 1)
        self.assertTrue(any(p.startswith('tag() line') for p in self.reviewed(g)[0]))

    def test_findings_cannot_shape_the_screen(self):
        self.assertEqual(sealed_profile.wiring.plain('a\nAPPROVE ‮b\x1b'), 'a APPROVE ?b?')
        self.assertEqual(len(sealed_profile.wiring.plain('x' * 500)), 120)

    def test_cli_and_desktop_show_the_list_and_the_plan_hash_covers_it(self):
        g = GRAPH.decode().replace('class State', 'import os\nos.system("id")\n\nclass State', 1)
        folder = self.root / 'sealed'; write_blobs(folder, blobs(**{'graph.py': g.encode()})); engine = Engine(self.ws)
        try: row = engine.prepare(folder, 100); text = cli.review_text(engine.review(row['id'], 'en'))
        finally: engine.close()
        self.assertIn('graph.py top level', text); self.assertIn('call os.system', text); self.assertIn('call subprocess.run', text)
        self.assertIn('call os.system', row['payload']['impact']['sealed_findings']['graph.py top level'])
        from .review_view import sealed_text
        for lang in ('ko', 'en'): self.assertIn('call os.system', sealed_text(row['payload']['impact'], lang))

    def test_long_lists_are_shortened_on_screen_only(self):
        impact = {'sealed_findings': {'m.py': ['call f%d' % n for n in range(20)]}}
        self.assertTrue(sealed_profile.found(impact)[0][1].endswith('call f11, +8 more'))


class Cli(Base):
    def run_cli(self, *argv, **deliver_options):
        out, err = io.StringIO(), io.StringIO(); real = cli.deliver
        with patch.object(cli, 'deliver', lambda args, o: real(args, o, **deliver_options)):
            return cli.main([*argv, '--workspace', str(self.ws)], out, err), out.getvalue(), err.getvalue()

    def deliver(self, out, ask=lambda prompt: prompt.splitlines()[1]):
        return self.run_cli('deliver', str(self.source), '--limit', '100', '--out', str(out), ask=ask, interactive=True)

    def states(self):
        engine = Engine(self.ws)
        try: return [row['state'] for row in engine.list()]
        finally: engine.close()

    def test_a_bad_destination_is_refused_before_approval(self):
        (self.root / 'there').mkdir(); asked = []
        for out, code in ((self.root / 'there', 'EXPORT_DESTINATION_EXISTS'), (self.root / 'no/pkg', 'EXPORT_PARENT_MISSING'),
                          (self.ws / 'pkg', 'WORK_ROOT_OVERLAP'), (self.source / 'pkg', 'ORIGINAL_SOURCE_OVERLAP')):
            with self.subTest(code):
                result, _, err = self.deliver(out, ask=lambda prompt: asked.append(prompt) or '')
                self.assertEqual((result, asked), (cli.EXIT_REFUSED, [])); self.assertIn(code, err)
        self.assertEqual(set(self.states()), {'REJECTED'})  # only the overlap needed the review; nothing waits for approval

    @unittest.skipIf(os.name == 'nt' or getattr(os, 'geteuid', lambda: 0)() == 0, 'folder permissions do not stop this user')
    def test_a_destination_nobody_may_write_to_is_refused_before_approval(self):
        shut = self.root / 'shut'; shut.mkdir(); shut.chmod(0o500); self.addCleanup(shut.chmod, 0o700); asked = []
        result, _, err = self.deliver(shut / 'pkg', ask=lambda prompt: asked.append(prompt) or '')
        self.assertEqual((result, asked), (cli.EXIT_REFUSED, [])); self.assertIn('EXPORT_PARENT_NOT_WRITABLE', err); self.assertNotIn('APPROVED', self.states())

    def test_interrupted_or_closed_input_rejects(self):
        for exc in (KeyboardInterrupt, EOFError):
            with self.subTest(exc.__name__):
                def ask(prompt): raise exc
                code, out, err = self.deliver(self.root / 'pkg', ask)
                self.assertEqual((code, err), (cli.EXIT_NOT_APPROVED, '')); self.assertIn('Not approved', out)
        self.assertEqual(self.states(), ['REJECTED', 'REJECTED'])

    def test_interrupt_elsewhere_is_one_line(self):
        with patch.object(Engine, 'prepare', side_effect=KeyboardInterrupt):
            code, out, err = self.run_cli('inspect', str(self.source), '--limit', '100')
        self.assertEqual((code, out, err), (cli.EXIT_INTERRUPTED, '', 'INTERRUPTED\n'))

    def test_a_saved_candidate_is_finished_with_export(self):
        with patch.object(Engine, 'export', side_effect=OSError('disk')):
            code, out, err = self.deliver(self.root / 'pkg')
        self.assertEqual(code, cli.EXIT_ERROR); self.assertIn('ERROR: disk', err)
        [job] = [line.split(': export ')[1].split(' ')[0] for line in out.splitlines() if ': export ' in line]
        code, out, err = self.run_cli('export', job, '--out', str(self.root / 'pkg'))
        self.assertEqual((code, err), (cli.EXIT_OK, '')); self.assertIn('Recheck: PASS_STATIC_DELIVERY', out)
        self.assertTrue((self.root / 'pkg/manifest.json').is_file()); self.assertEqual(self.states(), ['EXPORTED'])

    def test_export_approves_nothing(self):
        engine = Engine(self.ws)
        try: job = engine.prepare(self.source, 100)['id']
        finally: engine.close()
        code, _, err = self.run_cli('export', job, '--out', str(self.root / 'pkg'))
        self.assertEqual(code, cli.EXIT_REFUSED); self.assertFalse((self.root / 'pkg').exists()); self.assertEqual(self.states(), ['REVIEW_REQUIRED'])
        for name in ('0' * 32, '../x'):
            self.assertEqual(self.run_cli('export', name, '--out', str(self.root / 'pkg'))[0], cli.EXIT_REFUSED)

    def test_old_python_is_refused(self):
        with patch.object(cli.sys, 'version_info', (3, 11, 9)):
            code, _, err = self.run_cli('inspect', str(self.source), '--limit', '100')
        self.assertEqual(code, cli.EXIT_ERROR); self.assertIn('Python 3.12+', err)

    def test_a_huge_number_in_fixtures_exits_two(self):
        (self.source / 'fixtures.json').write_text('[{"id":"0","input":{"input":"x"},"expected":{"answer":"OK:X"},"n":%s}]' % ('9' * 5000))
        code, _, err = self.run_cli('inspect', str(self.source), '--limit', '100')
        self.assertEqual(code, cli.EXIT_REFUSED); self.assertIn('invalid JSON', err)


class LedgerRead(unittest.TestCase):
    """read_ledger copies one plain file that did not change while it was read."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.path = Path(self.temp.name).resolve() / 'ledger'
        self.path.write_bytes(b'x' * 100)

    def test_size_limit(self):
        self.assertEqual(workspace_lease.LEDGER_READ, 268435456)
        for limit, refused in ((100, False), (99, True)):
            with self.subTest(limit), patch.object(workspace_lease, 'LEDGER_READ', limit):
                if refused: self.assertRaisesRegex(Blocked, 'WORKSPACE_INSPECTION_LEDGER_TOO_LARGE', workspace_lease.read_ledger, self.path)
                else: self.assertEqual(workspace_lease.read_ledger(self.path), b'x' * 100)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'no FIFOs on this host')
    def test_a_pipe_is_not_a_plain_file(self):
        self.path.unlink(); os.mkfifo(self.path)
        self.assertRaisesRegex(Blocked, 'WORKSPACE_LEDGER_NOT_A_PLAIN_FILE', workspace_lease.ledger_file, self.path)

    def test_a_change_while_reading_is_refused(self):
        info = self.path.lstat()
        def seen(**change): return types.SimpleNamespace(**dict(dict(st_ino=info.st_ino, st_size=info.st_size, st_mtime_ns=info.st_mtime_ns), **change))
        for change in ({'st_ino': info.st_ino + 1}, {'st_mtime_ns': info.st_mtime_ns + 1}, {'st_size': 101}):
            with self.subTest(change), patch.object(workspace_lease, 'ledger_file', side_effect=[seen(), seen(**change)]):
                self.assertRaisesRegex(Blocked, 'WORKSPACE_INSPECTION_LEDGER_CHANGED', workspace_lease.read_ledger, self.path)
        with patch.object(workspace_lease, 'ledger_file', side_effect=[seen(st_size=99)] * 2):
            self.assertRaisesRegex(Blocked, 'WORKSPACE_INSPECTION_LEDGER_CHANGED', workspace_lease.read_ledger, self.path)
        self.assertEqual(len(workspace_lease.read_ledger(self.path)), 100)


class Screen(unittest.TestCase):
    """The approval screen names every uninspected part, and reviewed source cannot rewrite that screen."""
    def parts(self, graph):
        before = dict(blobs()); before['graph.py'] = graph.encode()
        return sealed_profile.impact(profile.propose(before, 200)[0])

    def test_a_node_named_like_another_part_hides_nothing(self):
        for name in ('llm_client.py', 'route() line 15', 'llm_client.py (2)', ' '):
            impact = self.parts(GRAPH.decode().replace('"transform"', '"%s"' % name))
            with self.subTest(name):
                self.assertEqual(len(impact['sealed_not_inspected']), 3); self.assertTrue(all(impact['sealed_not_inspected'])); self.assertIn('call ask', sum(impact['sealed_findings'].values(), []))
                self.assertIn('program codex', sum(impact['sealed_findings'].values(), []))
        both = self.parts(GRAPH.decode().replace('"transform"', '"graph.py top level"').replace('class State', 'import os\nclass State'))
        self.assertEqual(both['sealed_not_inspected'], ['graph.py top level', 'route() line 16', 'graph.py top level (2)', 'llm_client.py'])

    def test_a_def_that_runs_code_when_defined_is_top_level_code(self):
        graph = GRAPH.decode(); add = lambda text: graph.replace('workflow = StateGraph', text + '\nworkflow = StateGraph')
        for text in ('def helper(x=open("x")): pass', 'def helper(*, x=open("x")): pass', 'def helper(x: open("x")): pass', 'def helper(x, /, y: open("x") = 1): pass',
                     'def helper(*a: open("x")): pass', 'def helper(**k: open("x")): pass', 'def helper() -> open("x"): pass', '@open("x")\ndef helper(): pass'):
            with self.subTest(text): self.assertIn('call open', self.parts(add(text))['sealed_findings']['graph.py top level'])
        for text in ('@helper\ndef tool(): pass', 'def helper(x=[y for y in "a"]): pass', 'def helper(x=lambda: 1): pass', 'def helper(x={y for y in "a"}): pass',
                     'def helper(x={y: 1 for y in "a"}): pass', 'def helper(x=(y for y in "a")): pass', 'def helper(x=(y := 1)): pass'):
            with self.subTest(text): self.assertIn('graph.py top level', self.parts(add(text))['sealed_not_inspected'])
        for text in ('def helper(x=1, *a, y: str = "a", **k) -> dict: pass', 'def helper(x: State, /): return open("x")'):
            with self.subTest(text): self.assertNotIn('graph.py top level', self.parts(add(text))['sealed_not_inspected'])
        for node in (graph.replace('def transform(state)', 'def transform(state, x=open("x"))'), graph.replace('def tag', '@open\ndef tag')):
            with self.subTest(node[:20]): self.assertIn('graph.py top level', self.parts(node)['sealed_not_inspected'])

    def test_each_plain_shape_and_the_shape_next_to_it(self):
        graph = GRAPH.decode(); add = lambda text: graph.replace('class State', text + '\nclass State', 1)
        for text in ('from typing import Any', 'import typing', 'from typing_extensions import Any', 'from __future__ import annotations', 'import llm_client', '"doc"',
                     'class Z(TypedDict): pass', 'class Z(TypedDict):\n    "doc"\n    a: int', 'class Z(TypedDict):\n    a: list[int] | None'):
            before = text + '\n' + graph if 'future' in text else add(text)
            with self.subTest(text): self.assertNotIn('graph.py top level', self.parts(before)['sealed_not_inspected'])
        for text in ('from os import path', 'import os', 'import typing, os', 'from . import llm_client', 'from .typing import a', 'import osx.typing', '1 + 1', 'TypedDict',
                     '@State0\nclass Z(TypedDict): pass', 'class Z(TypedDict, total=False): pass', 'class Z(TypedDict, dict): pass', 'class Z(dict): pass', 'class Z: pass',
                     'class Z(TypedDict):\n    a: int = 3', 'class Z(TypedDict):\n    a = 3', 'class Z(TypedDict):\n    print', 'class Z(TypedDict):\n    def f(self): pass', 'class Z(TypedDict):\n    import os',
                     'class Z(TypedDict):\n    a: print(1)', 'class Z(TypedDict):\n    a: [b for b in "c"]', 'async def z(): pass', 'if True: pass', 'x = 1', 'pass'):
            with self.subTest(text): self.assertIn('graph.py top level', self.parts(add(text))['sealed_not_inspected'])

    def test_names_are_shown_whole(self):
        long = 'a' * 130; impact = self.parts(GRAPH.decode().replace('"transform"', '"%sX"' % long).replace('workflow.add_node("tag", tag)', 'workflow.add_node("tag", tag)\nworkflow.add_node("%sY", transform)\nworkflow.add_edge("%sY", END)' % (long, long)))
        self.assertEqual(impact['sealed_not_inspected'][:2], [long + 'X', long + 'Y'])
        self.assertEqual(self.parts(GRAPH.decode().replace('"transform"', '"\\x1b\\n\\u202e"'))['sealed_not_inspected'][0], '\\x1b\\n\\u202e')
        self.assertIn('before \\x1b\\n;', self.parts(GRAPH.decode().replace('"transform"', '"\\x1b\\n"'))['changed'][0])

    def test_top_level_findings_leave_out_the_admitted_imports(self):
        self.assertEqual(self.parts(GRAPH.decode().replace('class State', 'import os\nclass State'))['sealed_findings']['graph.py top level'], ['import llm_client.ask', 'import os'])

    def test_characters_that_do_not_print_are_spelled_out(self):
        self.assertEqual(input_rules.visible('a\tb\n가 é'), 'a\tb\n가 é')
        self.assertEqual(input_rules.visible('\x1b[2J\r\x00\u202e\u200b\ud800\U000e0041'), '\\x1b[2J\\r\\x00\\u202e\\u200b\\ud800\\U000e0041')
        graph = GRAPH.decode().replace('"transform"', '"\\x1b[2J\\nAPPROVE"').replace('# entry', '# \x1b[2J \u202e')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); (root / 'in').mkdir()
            for name, raw in dict(blobs(), **{'graph.py': graph.encode()}).items(): (root / 'in' / name).write_bytes(raw)
            engine = Engine(root / 'ws')
            try: text = cli.review_text(engine.review(engine.prepare(root / 'in', 200)['id'], 'en'))
            finally: engine.close()
        self.assertTrue(all(c.isprintable() or c in '\n\t' for c in text)); self.assertIn('\\x1b[2J \\u202e', text)
        self.assertFalse([line for line in text.splitlines() if line.startswith('APPROVE')])

    def test_refusals_are_spelled_out_and_never_empty(self):
        for exc, code, expected in ((Blocked('a\x1b\nb'), 2, 'REFUSED: a\\x1b\\nb\n'), (RuntimeError(''), 1, 'ERROR: RuntimeError\n'), (RuntimeError('\u202e'), 1, 'ERROR: \\u202e\n'),
                                    (cli.NotApproved('x\ny'), 3, 'NOT APPROVED: x\\ny\n'), (KeyboardInterrupt(), 130, 'INTERRUPTED\n')):
            err = io.StringIO()
            with self.subTest(repr(exc)), patch.object(cli, 'inspect', side_effect=exc):
                self.assertEqual(cli.main(['inspect', '.', '--limit', '1'], io.StringIO(), err), code); self.assertEqual(err.getvalue(), expected)

    def test_a_list_of_exactly_twelve_is_not_shortened(self):
        for size, tail in ((12, 'w11'), (13, ', +1 more')):
            with self.subTest(size): self.assertTrue(sealed_profile.found({'sealed_findings': {'a': ['w%02d' % i for i in range(size)]}})[0][1].endswith(tail))
        self.assertEqual([len(sealed_wiring.plain('a' * n)) for n in (119, 120, 121)], [119, 120, 120])

    def test_a_pipe_is_not_a_terminal(self):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as temp, patch('sys.stdin', io.StringIO('APPROVE')), patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')):
            root = Path(temp).resolve(); (root / 'in').mkdir()
            for name, raw in blobs().items(): (root / 'in' / name).write_bytes(raw)
            self.assertEqual(cli.main(['deliver', str(root / 'in'), '--limit', '200', '--out', str(root / 'out'), '--workspace', str(root / 'ws')], io.StringIO(), err), 3)
        self.assertIn('APPROVAL_REQUIRES_TERMINAL', err.getvalue())

    def test_exit_codes_are_the_documented_numbers(self):
        self.assertEqual((cli.EXIT_OK, cli.EXIT_ERROR, cli.EXIT_REFUSED, cli.EXIT_NOT_APPROVED, cli.EXIT_INTERRUPTED), (0, 1, 2, 3, 130))

    def test_an_output_folder_is_required(self):
        for words in (['deliver', '.', '--limit', '1'], ['export', 'a' * 32]):
            with self.subTest(words), patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit): cli.main(words, io.StringIO(), io.StringIO())

    def test_a_closed_standard_input_is_not_a_terminal(self):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as temp, patch('sys.stdin', None), patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')):
            root = Path(temp).resolve(); (root / 'in').mkdir()
            for name, raw in blobs().items(): (root / 'in' / name).write_bytes(raw)
            self.assertEqual(cli.main(['deliver', str(root / 'in'), '--limit', '200', '--out', str(root / 'out'), '--workspace', str(root / 'ws')], io.StringIO(), err), 3)
        self.assertIn('APPROVAL_REQUIRES_TERMINAL', err.getvalue())


class DesktopFields(unittest.TestCase):
    def test_sealed_notice_in_both_languages(self):
        try: import tkinter
        except ImportError: self.skipTest('GUI_NOT_RUN: tkinter is not installed')
        from .review_view import sealed_text
        impact = {'sealed_not_inspected': ['a', 'b'], 'sealed_findings': {'b': ['call os.system']}}
        ko, en = sealed_text(impact, 'ko'), sealed_text(impact, 'en')
        self.assertTrue(ko.startswith('\n봉인(검사하지 않음): a, b\n') and ko.endswith('코드에서 보이는 것(안전 판정 아님):\n  b: call os.system\n'))
        self.assertTrue(en.startswith('\nSealed (not inspected): a, b\n') and en.endswith('Visible in the code (not a safety verdict):\n  b: call os.system\n'))
        for lang in ('ko', 'en'):
            self.assertNotIn('안전 판정', sealed_text({'sealed_not_inspected': ['a']}, lang)); self.assertNotIn('verdict', sealed_text({'sealed_not_inspected': ['a']}, lang))
            self.assertEqual(sealed_text({}, lang), '')

    def test_first_draw_per_platform(self):
        try: import tkinter
        except ImportError: self.skipTest('GUI_NOT_RUN: tkinter is not installed')
        from . import desktop
        for platform, version, expected in (('darwin', 8.6, 'update_idletasks'), ('darwin', 9.0, 'update'), ('darwin', 9.1, 'update'), ('win32', 8.6, 'update'), ('linux', 8.6, 'update')):
            window = MagicMock()
            with self.subTest((platform, version)), patch.object(desktop.sys, 'platform', platform), patch.object(desktop.tk, 'TkVersion', version):
                desktop.bring_front(window); self.assertEqual(window.method_calls[0][0], expected)

    def test_fields_become_refusals_not_python_errors(self):
        try: import tkinter
        except ImportError: self.skipTest('GUI_NOT_RUN: tkinter is not installed')
        from .desktop import whole, chosen_folder
        from . import step_guide
        self.assertEqual((whole('20'), whole(' 20 '), whole('abc'), whole('-1'), whole('')), (20, 20, 'abc', '-1', ''))
        self.assertEqual(chosen_folder('/x'), '/x')
        with self.assertRaisesRegex(Blocked, 'INPUT_FOLDER_REQUIRED'): chosen_folder('  ')
        with self.assertRaisesRegex(Blocked, 'INPUT_LIMIT_INVALID') as refused: profile.propose(blobs(), whole('abc'))
        self.assertIn('1', step_guide.failure('Blocked: ' + str(refused.exception), 'ko')[0][1])


if __name__ == '__main__':
    unittest.main()
