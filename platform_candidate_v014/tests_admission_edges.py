"""Exact edges of what each reader accepts: one value inside the edge is accepted, the next one is refused by name."""
import ast
import datetime
import io
import json
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from . import consumer, crewai_flow_profile, engine as engine_module, input_rules, openai_tool_profile, profile, raw_profile, runtime_policy as policy
from . import sealed_profile, sealed_wiring, security_review, tool_profile, workspace_lease
from .dependencies import Blocked, canonical, cores, inventory, json_bytes, relative, write_blobs
from .engine import Engine
from .tests import fixtures, need_links
from .tests_intake import ACCEPTED
from .tests_sealed import GRAPH, blobs as sealed_blobs
from tests.test_raw_static_delivery import blobs as raw_blobs

ALL = dict(ACCEPTED, raw=raw_blobs(), sealed=sealed_blobs())
BACKENDS = {'OpenAI Agents': openai_tool_profile, 'PydanticAI': tool_profile, 'Google ADK': tool_profile, 'CrewAI': crewai_flow_profile, 'raw': raw_profile}
CODE = {'OpenAI Agents': 'tool.py', 'PydanticAI': 'tool.py', 'Google ADK': 'tool.py', 'CrewAI': 'flow.py', 'raw': 'agent.py'}


def code(call, *args, **kwargs):
    try: call(*args, **kwargs)
    except Blocked as exc: return str(exc).split(' — ')[0]
    return None


def toml(blobs, old, new):
    raw = blobs['pyproject.toml']; assert old in raw, (old, raw)
    return dict(blobs, **{'pyproject.toml': raw.replace(old, new, 1)})


def named(blobs, field, value):
    lines = [(field + ' = ' + value) if line.split('=')[0].strip() == field else line for line in blobs['pyproject.toml'].decode().splitlines()]
    return dict(blobs, **{'pyproject.toml': ('\n'.join(lines) + '\n').encode()})


class Identity(unittest.TestCase):
    """name and version travel into the JSON handoff; a TOML date or NaN once passed inspection and failed at export."""
    def test_every_profile_accepts_only_short_text(self):
        for name, blobs in ALL.items():
            for field in ('name', 'version'):
                for value in ('1', '1.5', 'nan', '2024-01-01', 'true', '["a"]', '{a = "b"}', '""', '"%s"' % ('a' * 101)):
                    with self.subTest(name=name, field=field, value=value[:12]):
                        self.assertIn('PROJECT_IDENTITY_UNSUPPORTED', code(profile.propose, named(blobs, field, value), 1024) or '')
                for value in ('"a"', '"%s"' % ('a' * 100)):
                    with self.subTest(name=name, field=field, size=len(value)): self.assertIsNone(code(profile.propose, named(blobs, field, value), 1024))

    def test_a_refusal_comes_before_any_job(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); write_blobs(root / 'in', named(sealed_blobs(), 'version', '2024-01-01')); engine = Engine(root / 'ws')
            try:
                self.assertIn('PROJECT_IDENTITY_UNSUPPORTED', code(engine.prepare, root / 'in', 100)); self.assertEqual(engine.list(), [])
            finally: engine.close()

    def test_setting_the_wall_clock_back_does_not_lengthen_a_review_or_an_approval(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')):
            root = Path(temp).resolve(); write_blobs(root / 'in', sealed_blobs()); engine = Engine(root / 'ws'); wall = engine_module.time.time; clock = engine_module.steady
            shift = lambda w, s: (patch.object(engine_module.time, 'time', lambda: wall() + w), patch.object(engine_module, 'steady', lambda: clock() + s))
            def at(w, s, call):
                a, b = shift(w, s)
                with a, b: return code(call)
            try:
                for w, s, ok in ((0, 0, True), (1700, 1700, True), (-50, 0, True), (1810, 1810, False), (-3600, 0, False), (0, 1810, False), (-900, 1810, False)):
                    with self.subTest(wall=w, steady=s):
                        row = engine.prepare(root / 'in', 1000); call = lambda: engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token'])
                        self.assertEqual(at(w, s, call), None if ok else 'APPROVAL_STATE_OR_EXPIRY')
                        row = engine.prepare(root / 'in', 1000); call(); self.assertIn('APPROVAL_UNAVAILABLE' if not ok else 'None', str(at(w, s, lambda: engine.apply(row['id']))))
                row = engine.prepare(root / 'in', 1000); engine.close(); engine = Engine(root / 'ws')  # reopened: the deadline restarts from what the wall clock leaves, once
                self.assertEqual(at(900, 0, lambda: engine.approve(row['id'], 'no')), 'EXACT_CONFIRMATION_REQUIRED')
                self.assertEqual(at(0, 1000, lambda: engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token'])), 'APPROVAL_STATE_OR_EXPIRY')
                self.assertIsNone(at(0, 0, lambda: engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token'])))
            finally: engine.close()

    def test_the_steady_clock_moves_forward_at_wall_speed(self):
        a, w = engine_module.steady(), engine_module.time.perf_counter(); engine_module.time.sleep(0.05)
        self.assertAlmostEqual(engine_module.steady() - a, engine_module.time.perf_counter() - w, delta=0.05); self.assertGreater(engine_module.steady(), a)
        if os.name != 'nt': self.assertIsNotNone(engine_module.STEADY)  # Windows: monotonic counts sleep by itself

    def test_an_input_that_cannot_be_opened_is_refused_like_any_other(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); engine = Engine(root / 'ws')
            try:
                self.assertIn('INPUT_NOT_FOUND', code(engine.prepare, root / 'typo', 100)); self.assertIn('INPUT_NOT_FOUND', code(engine.prepare, root / 'no' / 'a.zip', 100))
                whole = io.BytesIO()
                with zipfile.ZipFile(whole, 'w', zipfile.ZIP_DEFLATED) as archive: archive.writestr('agent.py', b'x = 1\n' * 500)
                raw = whole.getvalue(); start = 30 + len('agent.py'); packed = raw.index(b'PK\x01\x02') - start
                for name, data in (('text', b'not a zip'), ('empty', b''), ('cut', raw[:len(raw) // 2]), ('data', raw[:start] + b'\xff' * packed + raw[start + packed:]),
                                   ('method', raw[:8] + b'\x63' + raw[9:].replace(b'\x14\x00\x00\x00\x08\x00', b'\x14\x00\x00\x00\x63\x00', 1))):
                    with self.subTest(name):
                        (root / (name + '.zip')).write_bytes(data); self.assertIn('INPUT_UNREADABLE', code(engine.prepare, root / (name + '.zip'), 100) or '')
                if os.name != 'nt' and os.geteuid() != 0:
                    write_blobs(root / 'locked', sealed_blobs()); (root / 'locked' / 'graph.py').chmod(0)
                    self.assertIn('INPUT_UNREADABLE: PermissionError', code(engine.prepare, root / 'locked', 100)); (root / 'locked' / 'graph.py').chmod(0o600)
                self.assertEqual(engine.list(), []); self.assertEqual(list((root / 'ws' / 'jobs').iterdir()), [])
            finally: engine.close()


class Project(unittest.TestCase):
    def test_other_tables_fields_and_broken_toml(self):
        for name, blobs in ALL.items():
            with self.subTest(name):
                self.assertIn('PROJECT_PARSE_FAILED', code(profile.detect, dict(blobs, **{'pyproject.toml': b'[project'})))
                self.assertIn('PROJECT_PARSE_FAILED', code(profile.detect, dict(blobs, **{'pyproject.toml': b'\xff'})))
                # Build and tool tables and descriptive [project] fields are read past (compat.view) and named in the review.
                admitted = profile.detect(dict(blobs, **{'pyproject.toml': blobs['pyproject.toml'] + b'[tool.x]\ny = 1\n'}))
                self.assertIn('pyproject.toml tables kept but not reviewed: tool', admitted['input_compat'])
                admitted = profile.detect(dict(blobs, **{'pyproject.toml': blobs['pyproject.toml'] + b'readme = "x"\n'}))
                self.assertIn('pyproject.toml [project] fields kept but not reviewed: readme', admitted['input_compat'])
                # Fields that change what is installed or built are still refused.
                self.assertIn('PROJECT_FIELDS_UNSUPPORTED', code(profile.detect, dict(blobs, **{'pyproject.toml': blobs['pyproject.toml'] + b'dynamic = ["x"]\n'})))
                self.assertIn('PROJECT_FIELDS_UNSUPPORTED', code(profile.detect, dict(blobs, **{'pyproject.toml': blobs['pyproject.toml'] + b'[other]\ny = 1\n'})))
                self.assertIn('PROJECT_FIELDS_UNSUPPORTED', code(profile.detect, dict(blobs, **{'pyproject.toml': b'project = 1\n'})))

    def test_files_bytes_and_budgets(self):
        for name, backend in BACKENDS.items():
            blobs = ALL[name]
            with self.subTest(name):
                self.assertIn('FILES_UNSUPPORTED', code(backend.detect, dict(blobs, extra=b'')))
                self.assertIn('FILES_UNSUPPORTED', code(backend.detect, None))
                self.assertIn('BUDGET', code(backend.detect, dict(blobs, **{'fixtures.json': 'text'})))
                self.assertIn('BUDGET', code(backend.detect, dict(blobs, **{'fixtures.json': b' ' * (1024 * 1024)})))
                room = 1024 * 1024 - sum(len(v) for k, v in blobs.items() if k != 'fixtures.json') - len(blobs['fixtures.json'])
                for extra, refused in ((room, False), (room + 1, True)):
                    self.assertEqual('BUDGET' in (code(backend.detect, dict(blobs, **{'fixtures.json': blobs['fixtures.json'] + b' ' * extra})) or ''), refused)
                source = blobs[CODE[name]]; limit = profile.pure.LIMITS['source_bytes']
                self.assertEqual(code(backend.detect, dict(blobs, **{CODE[name]: source + b'#' * (limit + 1 - len(source))})), 'SOURCE_BUDGET')
                self.assertNotEqual(code(backend.detect, dict(blobs, **{CODE[name]: source + b'#' * (limit - len(source))})), 'SOURCE_BUDGET')
                self.assertIsNotNone(code(backend.detect, dict(blobs, **{CODE[name]: b'def (\n'})))

    def test_limit_edges(self):
        for name, blobs in ALL.items():
            for limit, ok in ((10000, True), (10001, False), (0, False), (-1, False), (True, False), ('100', False), (100.0, False)):
                with self.subTest(name=name, limit=limit):
                    found = code(profile.propose, blobs, limit); self.assertEqual(found, None if ok else 'INPUT_LIMIT_INVALID')

    def test_one_line_bodies_are_refused(self):
        for name in BACKENDS:
            source = ALL[name][CODE[name]].decode(); lines = source.splitlines()
            at = next(i for i, line in enumerate(lines) if line.lstrip().startswith('return '))
            joined = '\n'.join(lines[:at - 1] + [lines[at - 1] + ' ' + lines[at].lstrip()] + lines[at + 1:]) + '\n'
            with self.subTest(name): self.assertIn('LAYOUT_UNSUPPORTED', code(BACKENDS[name].detect if name == 'raw' else profile.detect, dict(ALL[name], **{CODE[name]: joined.encode()})))
        # The exact raw profile refuses the layout; nothing is inserted into a sealed SDK entry, so that profile takes the folder.
        self.assertEqual(profile.detect(dict(ALL['raw'], **{'agent.py': b'def agent(state): return {"answer": state["input"]}\n'}))['profile'], profile.sdk_entry_profile.PROFILE)

    def test_tool_signatures(self):
        for name in ('OpenAI Agents', 'PydanticAI', 'Google ADK'):
            source = ALL[name]['tool.py'].decode()
            for old, new in (('async def', '@x\nasync def'), ('async def', 'def'), ('async def transform(', 'async def transform[T]('), (') -> ', ') -> None or ')):
                with self.subTest(name=name, new=new): self.assertIn('SIGNATURE_UNSUPPORTED', code(profile.detect, dict(ALL[name], **{'tool.py': source.replace(old, new, 1).encode()})))

    def test_the_reviewed_crewai_gate_is_pinned(self):
        with patch.object(crewai_flow_profile.reviewed, 'SDK_ADMISSION', crewai_flow_profile.reviewed.SDK_ADMISSION + '\n'):
            self.assertEqual(code(profile.detect, ALL['CrewAI']), 'CREW_REVIEWED_METADATA_GATE_CHANGED')


class ExactLangGraph(unittest.TestCase):
    def test_refusals(self):
        base = ACCEPTED['LangGraph']; g = base['graph.py'].decode()
        for name, source, wanted in (
                ('async', g.replace('def transform', 'async def transform', 1), 'NODE_UNSUPPORTED'), ('prefix', g.replace('answer: str', 'answer: int', 1), 'GRAPH_UNSUPPORTED'),
                ('output', g.replace('{"answer":', '{"other":', 1), 'STATE_OUTPUT_UNSUPPORTED')):
            with self.subTest(name): self.assertTrue(code(profile.exact, dict(base, **{'graph.py': source.encode()})).startswith(wanted))
        limit = profile.pure.LIMITS['source_bytes']
        self.assertEqual(code(profile.exact, dict(base, **{'graph.py': base['graph.py'] + b'#' * (limit + 1 - len(base['graph.py']))})), 'SOURCE_BUDGET')
        self.assertIsNone(code(profile.exact, dict(base, **{'graph.py': base['graph.py'] + b'#' * (limit - len(base['graph.py']))})))

    def test_closed_json_has_no_input_rules(self):
        self.assertEqual(code(profile.propose, {'definition.json': b'{}'}, 100, invisible=True), 'INPUT_RULES_UNSUPPORTED_FOR_PROFILE')
        self.assertEqual(code(profile.recheck, {'definition.json': b'{}'}, {}, 100, invisible=True), 'INPUT_RULES_UNSUPPORTED_FOR_PROFILE')


class Sealed(unittest.TestCase):
    def refused(self, **changes): return code(sealed_profile.detect, sealed_blobs(**changes)) or ''

    def test_configuration(self):
        for config in ({'dependencies': ['.'], 'graphs': {'agent': './other.py:graph'}}, {'dependencies': ['.'], 'graphs': {'agent': './graph.py:graph', 'b': './graph.py:graph'}},
                       {'dependencies': ['.'], 'graphs': {'agent': './graph.py:graph'}, 'env': '.env'}):
            with self.subTest(config): self.assertIn('CONFIG_UNSUPPORTED', self.refused(**{'langgraph.json': canonical(config)}))

    def test_state_and_nodes(self):
        g = GRAPH.decode()
        for name, old, new, wanted in (('dict state', 'class State(TypedDict)', 'class State(dict)', 'SEALED_STATE'), ('int input', 'input: str', 'input: int', 'SEALED_STATE'),
                                       ('other class', 'class State(TypedDict)', 'class Other(TypedDict)', 'SEALED_STATE'), ('other field', '    input: str\n', '    text: str\n', 'SEALED_STATE'),
                                       ('imported node', 'add_node("tag", tag)', 'add_node("tag", ask)', 'SEALED_NODE'), ('async node', 'def tag', 'async def tag', 'SEALED_NODE'),
                                       ('duplicate node', 'add_node("tag", tag)', 'add_node("transform", tag)', 'SEALED_NODE'), ('reserved node', 'add_node("tag", tag)', 'add_node("foundry_input_guard", tag)', 'SEALED_NODE'),
                                       ('wiring first', 'workflow = StateGraph(State)\n', 'workflow.add_edge("tag", END)\nworkflow = StateGraph(State)\n', 'SEALED_GRAPH_WIRING'),
                                       ('not the last line', 'graph = workflow.compile()\n', 'graph = workflow.compile()\nx = 1\n', 'SEALED_GRAPH_WIRING'),
                                       ('two constructions', 'workflow = StateGraph(State)\n', 'workflow = StateGraph(State)\nworkflow = StateGraph(State)\n', 'SEALED_GRAPH_WIRING'),
                                       ('two statements', 'workflow = StateGraph(State)\n', 'x = 1; workflow = StateGraph(State)\n', 'SEALED_GRAPH_WIRING'),
                                       ('START elsewhere', 'class State', 'x = START\n\nclass State', 'SEALED_GRAPH_WIRING'),
                                       ('other object', 'graph = workflow.compile()', 'other.add_node("z", tag)\ngraph = workflow.compile()', 'SEALED_GRAPH_WIRING')):
            with self.subTest(name):
                self.assertIn(old, g); found = self.refused(**{'graph.py': g.replace(old, new, 1).encode()})
                self.assertTrue(found.startswith(wanted), found)

    def test_files_and_fixtures(self):
        with patch.object(sealed_profile, 'MAX_FILE', len(GRAPH)): self.assertEqual(self.refused(**{'graph.py': GRAPH}), '')
        with patch.object(sealed_profile, 'MAX_FILE', len(GRAPH) - 1): self.assertEqual(self.refused(), 'SOURCE_BUDGET')
        self.assertEqual(self.refused(**{'llm_client.py': 'text'}), 'SOURCE_BUDGET')
        self.assertEqual(self.refused(**{'agent.py': b'x = 1\n'}), 'SEALED_FILES_UNSUPPORTED')
        for cases in ([], {}, [{'input': {'input': 1}}], [{'input': ['x']}], ['x'], [{'input': {'input': 'x', 'y': 'z'}}], [{'input': {'input': 'x'}, 'more': 1}], [{'input': {'input': 'x'}}] * 101):
            with self.subTest(str(cases)[:40]): self.assertIn('SEALED_FIXTURES_UNSUPPORTED', self.refused(**{'fixtures.json': canonical(cases)}))
        self.assertEqual(self.refused(**{'fixtures.json': canonical([{'input': {'input': 'x'}}] * 100)}), '')

    def test_counts_and_findings(self):
        report = profile.detect(sealed_blobs())['sealed']; self.assertEqual(report['sealed_count'], 1)
        seen = sealed_profile.wiring.findings(ast.parse('from . import x\nimport os\nos.environ["A"]\nos.getenv("B")\n"curl x"\n"curlx"\n'))
        self.assertEqual(seen, sorted(['import ..x', 'import os', 'environment environ', 'environment getenv', 'call os.getenv', 'program curl']))


class InputRules(unittest.TestCase):
    # Written out on purpose: a change to the rule's ranges must be a change here too.
    RANGES = ((0x0, 0x8), (0xB, 0xC), (0xE, 0x1F), (0x7F, 0x9F), (0xAD, 0xAD), (0x61C, 0x61C), (0x180E, 0x180E), (0x200B, 0x200F), (0x202A, 0x202E),
              (0x2060, 0x2064), (0x2066, 0x206F), (0xFEFF, 0xFEFF), (0xFFF9, 0xFFFB), (0xE0000, 0xE007F))

    def test_rule_and_inserted_guard_agree_at_every_edge(self):
        namespace = {}; exec(compile(profile.guard(10, True), 'guard', 'exec'), namespace); guard = namespace['foundry_input_guard']  # our own generated text
        def refused(char):
            try: guard({'input': char}); return False
            except ValueError: return True
        inside = lambda point: any(low <= point <= high for low, high in self.RANGES)
        for point in sorted({p for low, high in self.RANGES for p in (low - 1, low, high, high + 1) if p >= 0} | {0x41, 0x20, 0x1F600}):
            with self.subTest(hex(point)):
                self.assertEqual(input_rules.rejects('a' + chr(point)), inside(point)); self.assertEqual(refused(chr(point)), inside(point))
        self.assertTrue(refused('a' * 11)); self.assertFalse(refused('a' * 10))

    def test_fixtures_are_checked_only_when_the_rule_is_on(self):
        hidden, plain = [{'input': {'input': 'a​'}}], [{'input': {'input': 'a'}}]
        self.assertEqual(code(input_rules.check_fixtures, hidden, True), 'FIXTURE_REJECTED_BY_INPUT_RULES')
        self.assertIsNone(code(input_rules.check_fixtures, hidden, False)); self.assertIsNone(code(input_rules.check_fixtures, plain, True))


class Files(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root = Path(self.temp.name).resolve()

    def archive(self, *entries):
        path = self.root / ('a%d.zip' % len(list(self.root.iterdir())))
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, data, mode in entries:
                info = zipfile.ZipInfo(name); info.compress_type = zipfile.ZIP_DEFLATED; info.external_attr = mode << 16; z.writestr(info, data)
        return path

    def test_json(self):
        for raw in (b'9' * 5000, b'[' + b'9' * 5000 + b']', b'{', b'\xff', b'NaN', b'{"a":1,"a":2}', b'[' * 100000, b'[' * 26 + b']' * 26, b'"' + b'a' * (2 * 1024 * 1024) + b'"'):
            with self.subTest(raw[:20]): self.assertIsNotNone(code(json_bytes, raw))
        self.assertEqual(json_bytes(b'[' + b'9' * 4000 + b']'), [int('9' * 4000)]); self.assertIsNone(code(json_bytes, b'[' * 24 + b']' * 24))

    def test_file_kinds_and_sizes(self):
        folder = self.root / 'in'; folder.mkdir(); (folder / 'a').write_bytes(b'x' * (2 * 1024 * 1024))
        self.assertEqual(set(inventory(folder)), {'a'})
        (folder / 'a').write_bytes(b'x' * (2 * 1024 * 1024 + 1)); self.assertIn('oversize', code(inventory, folder))
        (folder / 'a').write_bytes(b'x')
        try: os.link(folder / 'a', self.root / 'b')
        except OSError as exc: self.skipTest('HARDLINK_UNAVAILABLE: ' + type(exc).__name__)
        self.assertIn('hardlink', code(inventory, folder))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'no FIFOs on this host')
    def test_a_fifo_is_refused_not_read(self):
        folder = self.root / 'in'; folder.mkdir(); os.mkfifo(folder / 'p'); self.assertIn('nonregular', code(inventory, folder))

    @unittest.skipIf(os.name == 'nt' or getattr(os, 'geteuid', lambda: 0)() == 0, 'folder permissions do not stop this user')
    def test_an_unreadable_subfolder_is_refused(self):
        folder = self.root / 'in'; (folder / 'sub').mkdir(parents=True); (folder / 'a').write_bytes(b'x'); (folder / 'sub').chmod(0)
        try: self.assertIn('unreadable folder', code(inventory, folder))
        finally: (folder / 'sub').chmod(0o700)

    def test_paths(self):
        self.assertIsNone(code(relative, 'a' * 240)); self.assertIsNotNone(code(relative, 'a' * 241))
        for value in ('', None, '/a', 'a//b', '../a', 'a/.', 'a\\b', 'c:a', 'a\x00', 'nul.txt', 'a ', 'a.', '.env', 'x/.GIT/y'):
            with self.subTest(value): self.assertIsNotNone(code(relative, value))

    def test_archives(self):
        ok = 0o100644
        self.assertEqual(set(inventory(self.archive(('d/', b'', 0o040755), ('d/a', b'x', ok)))), {'d/a'})
        for name, entries, wanted in (('link', [('a', b'b', 0o120777)], 'special'), ('device', [('a', b'', 0o020644)], 'special'), ('case', [('a', b'x', ok), ('A', b'x', ok)], 'colliding'),
                                      ('file and folder', [('a', b'x', ok), ('a/b', b'x', ok)], 'colliding'), ('folder then file', [('a/b', b'x', ok), ('a', b'x', ok)], 'colliding'),
                                      ('bomb', [('a', b'\0' * 1000000, ok)], 'bomb'), ('climb', [('../a', b'x', ok)], 'unsafe')):
            with self.subTest(name): self.assertIn(wanted, code(inventory, self.archive(*entries)))
        path = self.archive(('a', b'x', ok)); raw = bytearray(path.read_bytes())
        for magic, offset in ((b'PK\x03\x04', 6), (b'PK\x01\x02', 8)):
            at = raw.index(magic) + offset; raw[at:at + 2] = struct.pack('<H', 1)
        path.write_bytes(raw); self.assertEqual(code(inventory, path), 'encrypted archive')
        from foundry import safety
        with patch.object(safety, 'MAX_TOTAL', 10):
            small = self.root / 'f'; small.mkdir(); (small / 'a').write_bytes(b'x' * 10); self.assertIsNone(code(inventory, small))
            (small / 'b').write_bytes(b'x'); self.assertEqual(code(inventory, small), 'inventory budget exceeded')


class EngineChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root = Path(self.temp.name).resolve(); self.source = fixtures(self.root)
        for name in ('shield', 'loop'):
            p = patch.object(cores, name, return_value=cores.unavailable(name, 'unit test: real adapter not invoked')); p.start(); self.addCleanup(p.stop)
        self.engine = Engine(self.root / 'ws'); self.addCleanup(self.engine.close)

    def saved(self):
        row = self.engine.prepare(self.source, 100); self.engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], self.engine.review(row['id'])['token']); self.engine.apply(row['id']); return row['id']

    def test_options(self):
        for value in (1, 0, None, 'yes'): self.assertEqual(code(self.engine.prepare, self.source, 100, reject_invisible=value), 'INPUT_RULES_OPTION_INVALID')

    def test_a_candidate_changed_during_the_recheck_is_refused(self):
        job = self.saved(); path = self.engine.folder(job) / 'candidate/graph.py'; real = security_review.recheck
        def change(*args):
            path.write_bytes(path.read_bytes() + b'\n'); return real(*args)
        with patch.object(security_review, 'recheck', change): self.assertEqual(code(self.engine.verify, job), 'CANDIDATE_CHANGED_DURING_RECHECK')
        self.assertEqual(self.engine.get(job)['state'], 'RECHECK_FAILED')

    def test_a_candidate_changed_after_the_recheck_is_not_exported(self):
        job = self.saved(); self.engine.verify(job); path = self.engine.folder(job) / 'candidate/graph.py'; raw = path.read_bytes()
        path.write_bytes(raw + b'\n'); self.assertEqual(code(self.engine.export, job, self.root / 'out'), 'EXPORT_RECHECK_REQUIRED'); self.assertFalse((self.root / 'out').exists())
        path.write_bytes(raw); self.engine.export(job, self.root / 'out')

    def test_bytes_changed_while_exporting_are_not_recorded_as_exported(self):
        job = self.saved(); self.engine.verify(job); real = engine_module.write_blobs
        def write(destination, files):
            real(destination, files); (Path(destination) / 'extra').write_bytes(b'x')
        with patch.object(engine_module, 'write_blobs', write): self.assertEqual(code(self.engine.export, job, self.root / 'out'), 'EXPORT_BYTES_CHANGED')
        self.assertEqual(self.engine.get(job)['state'], 'UNKNOWN_RECOVERY_REQUIRED')

    def test_consumer_edges(self):
        job = self.saved(); self.engine.verify(job); self.engine.export(job, self.root / 'out'); pins = self.engine.get(job)['export_pins']
        self.assertIsNone(code(consumer.consume, self.root / 'out', pins))
        key = sorted(pins)[0]
        for bad in (dict(pins, **{key: 1}), dict(pins, **{key: pins[key].upper() + 'x'}), dict(pins, **{key: 'a' * 63}), {k: v for k, v in pins.items() if k != key}, None):
            self.assertIn('PINS_INVALID', code(consumer.consume, self.root / 'out', bad) or '')
        self.assertIn('PACKAGE_MUST_BE_A_DIRECTORY', code(consumer.consume, self.root / 'out/manifest.json', pins))
        need_links(self); (self.root / 'link').symlink_to(self.root / 'out', target_is_directory=True)
        self.assertIn('PACKAGE_MUST_BE_A_DIRECTORY', code(consumer.consume, self.root / 'link', pins))

    def test_consumer_reads_every_plan_binding(self):
        job = self.saved(); self.engine.verify(job); self.engine.export(job, self.root / 'out'); pins = self.engine.get(job)['export_pins']
        for field, value in (('schema', 'x'), ('profile', 'x'), ('platform_version', 'x'), ('revision', 'x'), ('source_hash', 'x'), ('candidate_hash', 'x'), ('limit', '100'), ('limit', True), ('diff', 'x')):
            files = dict(inventory(self.root / 'out')); plan = json_bytes(files['plan.json']); plan[field] = value; files['plan.json'] = canonical(plan)
            manifest = json_bytes(files['manifest.json']); manifest['files']['plan.json'] = consumer.digest(files['plan.json']); files['manifest.json'] = canonical(manifest)
            repinned = dict(pins, plan_sha256=consumer.digest(files['plan.json']), manifest_sha256=consumer.digest(files['manifest.json']), tree_sha256=consumer.tree_digest(files))
            with self.subTest(field=field, value=value): self.assertIn('PLAN_BINDING_MISMATCH', code(consumer._admit, files, repinned) or '')

    def test_security_review_must_be_recorded(self):
        self.assertIn('MISSING', code(security_review.verify_package, {}, {}, profile.PROFILE)); self.assertIn('MISSING', code(security_review.verify_package, {'checks': {}}, {'security_review': {}}, profile.PROFILE))


class Policy(unittest.TestCase):
    FACTS = dict(original_tree='a' * 64, candidate_tree='b' * 64, producer_revision='c' * 64, plan_sha256='d' * 64, report_sha256='e' * 64, pyproject=b'x', input_rules=None, shield_review='NOT_RUN')
    ADMISSION = {'profile': profile.PROFILE, 'platform': 'LangGraph Python', 'version': profile.VERSION}

    def verify(self, change=None, request=None, raw=None, **facts):
        facts = dict(self.FACTS, **facts); files = policy.build(self.ADMISSION, 100, **self.FACTS)
        body = json_bytes(files[policy.POLICY_FILE])['policy']
        if change: change(body)
        envelope = {'policy': body, 'sha256': policy.signed_digest(body)}; signing = policy.request_for(body, envelope['sha256'])
        files = {policy.POLICY_FILE: canonical(envelope), policy.REQUEST_FILE: canonical(signing)}
        if raw: raw(files)
        return code(policy.verify, files, self.ADMISSION, 100, **facts)

    def test_accepts_its_own_output(self): self.assertIsNone(self.verify())

    def test_limits_and_schemas(self):
        for limit in (0, -1, True, '1', None): self.assertEqual(code(policy.derive, self.ADMISSION, limit, **self.FACTS), 'RUNTIME_POLICY_LIMIT_INVALID')
        self.assertIsNone(code(policy.derive, self.ADMISSION, 1, **self.FACTS))
        for schema, ok in (({'type': 'string', 'maxLength': 1}, True), ({'type': 'string', 'maxLength': 0}, False), ({'type': 'string', 'maxLength': '1'}, False), ({'type': 'string'}, False), (None, False)):
            self.assertEqual(bool(policy.strict(schema)), ok)

    def test_times(self):
        for value in ('2026-01-01T00:00:00', '2026-01-01T00:00:00+09:00', '2026-01-01T00:00:00.5+00:00', '2026-01-01 00:00:00+00:00', 'x', 1):
            with self.subTest(value): self.assertEqual(code(policy.instant, value), 'RUNTIME_POLICY_TIME_INVALID')
        self.assertIsNone(code(policy.instant, '2026-01-01T00:00:00+00:00'))

    def test_envelope_identity_and_json_form(self):
        for value in (1, 'a' * 31, 'A' * 32, 'a' * 33):
            with self.subTest(value): self.assertEqual(self.verify(lambda body: body.update(policy_id=value)), 'RUNTIME_POLICY_ID_INVALID')
        self.assertEqual(code(policy.verify, None, self.ADMISSION, 100, **self.FACTS), 'RUNTIME_POLICY_FILES_MISSING')
        for name in policy.FILES: self.assertEqual(self.verify(raw=lambda files: files.pop(name)), 'RUNTIME_POLICY_FILES_MISSING')
        for value in ([], {'policy': [], 'sha256': 'x'}, {'policy': {}, 'sha256': 1}, {'policy': {}, 'sha256': 'x', 'more': 1}):
            with self.subTest(value): self.assertIn(self.verify(raw=lambda files: files.update({policy.POLICY_FILE: canonical(value)})), ('RUNTIME_POLICY_ENVELOPE_SHAPE', 'RUNTIME_POLICY_JSON_NOT_CANONICAL'))
        self.assertEqual(self.verify(raw=lambda files: files.update({policy.POLICY_FILE: files[policy.POLICY_FILE] + b' '})), 'RUNTIME_POLICY_JSON_NOT_CANONICAL')
        self.assertEqual(self.verify(raw=lambda files: files.update({policy.POLICY_FILE: b'['})), 'RUNTIME_POLICY_JSON_INVALID')

    def test_the_request_holds_digests(self):
        self.assertEqual(code(policy.build, self.ADMISSION, 100, **dict(self.FACTS, plan_sha256='not a digest')), 'RUNTIME_POLICY_SIGNING_REQUEST_MISMATCH')


@unittest.skipUnless(workspace_lease.supported(), 'Linux/macOS workspace lease')
class Lease(unittest.TestCase):
    def test_owner_fields(self):
        good = {'schema': workspace_lease.SCHEMA, 'pid': 1, 'instance': 'a' * 32, 'scope': 'b' * 64}; check = workspace_lease.LinuxLease.validate
        self.assertIsNone(code(check, good)); self.assertIsNone(code(check, dict(good, pid=2147483647)))
        for field, values in (('pid', (0, -1, 2147483648, '1', True, None)), ('instance', (1, 'a' * 31, 'A' * 32)), ('scope', (1, 'b' * 63, 'B' * 64)), ('schema', ('x', None))):
            for value in values:
                with self.subTest(field=field, value=value): self.assertIn('WORKSPACE_BUSY_OR_OWNER_UNKNOWN', code(check, dict(good, **{field: value})))
        for value in (None, [], {}, dict(good, more=1)): self.assertIsNotNone(code(check, value))

    def test_inspection_refuses_unexpected_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); engine = Engine(root / 'ws'); now = datetime.datetime.now().isoformat()
            with engine.db: engine.db.execute('INSERT INTO installed_sdk_checks(job,attempt,event,detail,at) VALUES(?,?,?,?,?)', ('j', 'a', 'e', None, now))
            engine.close(); self.assertEqual(len(workspace_lease.inspect_workspace(root / 'ws')['sdk_events']), 1)
            for column, value in (('event', None), ('job', b'j'), ('detail', b'x')):
                engine = Engine(root / 'ws')
                with engine.db: engine.db.execute('UPDATE installed_sdk_checks SET job=?,event=?,detail=?', ('j', 'e', None)); engine.db.execute('UPDATE installed_sdk_checks SET %s=?' % column, (value,))
                engine.close()
                with self.subTest(column): self.assertEqual(code(workspace_lease.inspect_workspace, root / 'ws'), 'WORKSPACE_INSPECTION_ROW_INVALID')


class MoreRefusals(unittest.TestCase):
    """Malformed shapes end in a refusal, never in a Python error, and the findings list holds only what it names."""
    def sealed(self, **change):
        before = dict(sealed_blobs()); before.update(change); return before

    def test_sealed_fixtures(self):
        for cases in ([{'id': 'a'}], [{'id': 'a', 'input': None}], [{'id': 'a', 'input': 'input'}], ['input'], {'input': {'input': 'x'}}, []):
            with self.subTest(cases): self.assertIn('SEALED_FIXTURES_UNSUPPORTED', code(profile.propose, self.sealed(**{'fixtures.json': canonical(cases)}), 200) or '')

    def test_sealed_state(self):
        for line in (b'input = str', b'input: int', b'other: str', b'pass'):
            with self.subTest(line): self.assertIn('SEALED_STATE_UNSUPPORTED', code(profile.propose, self.sealed(**{'graph.py': GRAPH.replace(b'    input: str', b'    ' + line)}), 200) or '')

    def test_findings_name_only_environment_attributes(self):
        tree = ast.parse('import os\nx = os.environ\ny = os.sep\nz = os.getenv\n')
        self.assertEqual([f for f in sealed_wiring.findings(tree) if f.startswith('environment')], ['environment environ', 'environment getenv'])

    def test_reserved_and_repeated_node_names(self):
        for old, new in ((b'add_node("tag", tag)', b'add_node("foundry_input_guard", tag)'), (b'add_node("tag", tag)', b'add_node("transform", tag)')):
            with self.subTest(new): self.assertIn('SEALED_NODE_UNSUPPORTED', code(profile.propose, self.sealed(**{'graph.py': GRAPH.replace(old, new)}), 200) or '')

    def test_tool_project_must_be_a_table(self):
        for name in ('OpenAI Agents', 'PydanticAI', 'Google ADK', 'CrewAI', 'LangGraph'):
            with self.subTest(name): self.assertIsInstance(code(profile.propose, dict(ACCEPTED[name], **{'pyproject.toml': b'project = 1\n'}), 200), str)


class BadJson(unittest.TestCase):
    def test_the_refusal_names_the_file_kind(self):
        for raw in (b'[' + b'9' * 5000 + b']', b'{'):
            with self.subTest(raw[:2]), self.assertRaisesRegex(Blocked, 'invalid JSON — INPUT_GUIDANCE: fixtures.json or langgraph.json'):
                profile.propose(dict(ACCEPTED['LangGraph'], **{'fixtures.json': raw}), 200)


class Documents(unittest.TestCase):
    """The source shapes printed in the profile documents are admitted as written."""
    def test_printed_sources_are_admitted(self):
        answers = {'CREWAI': lambda text: 'REVIEW: ' + text.upper(), 'TOOL': lambda text: 'TAG:' + text.upper(), 'OPENAI': lambda text: 'Draft: ' + text}
        docs = Path(__file__).resolve().parent / 'docs'; seen = []
        for name, file in (('CREWAI', 'flow.py'), ('TOOL', 'tool.py'), ('OPENAI', 'tool.py')):
            for body in (docs / (name + '_STATIC_DELIVERY.md')).read_text('utf-8').split('```python\n')[1:]:
                body = body.split('```')[0]
                key = {'CREWAI': 'CrewAI', 'OPENAI': 'OpenAI Agents'}.get(name) or ('PydanticAI' if 'pydantic_ai' in body else 'Google ADK')
                before = dict(ACCEPTED[key], **{file: body.encode()}); cases = json.loads(before['fixtures.json'])
                for case in cases: case['expected']['answer'] = answers[name](case['input']['input'])
                before['fixtures.json'] = canonical(cases)
                with self.subTest(key): self.assertEqual(profile.propose(before, 200)[0]['profile'], profile.propose(ACCEPTED[key], 200)[0]['profile'])
                seen.append(key)
        self.assertEqual(seen, ['CrewAI', 'PydanticAI', 'Google ADK', 'OpenAI Agents'])


if __name__ == '__main__':
    unittest.main()
