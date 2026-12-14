"""Sealed-node LangGraph profile: admission, structure proof, tamper detection, refusals and the A export record."""
import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import profile, sealed_profile, consumer
from .dependencies import Blocked, canonical, cores, inventory, write_blobs

GRAPH = b'''from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from llm_client import ask

class State(TypedDict):
    input: str
    answer: str

def transform(state):
    return {"answer": ask("Rewrite as a notice: " + state["input"])}

def tag(state):
    return {"answer": "[notice] " + state["input"]}

def route(state):
    return "tag" if state["answer"] else END

workflow = StateGraph(State)
workflow.add_node("transform", transform)
workflow.add_node("tag", tag)
workflow.add_edge(START, "transform")  # entry
workflow.add_conditional_edges("transform", route)
workflow.add_edge("tag", END)
graph = workflow.compile()
'''
CLIENT = b'''import subprocess

def ask(prompt):
    return subprocess.run(["codex", "exec", prompt], capture_output=True, text=True, timeout=60).stdout
'''


def blobs(**changes):
    base = {'graph.py': GRAPH, 'llm_client.py': CLIENT,
            'langgraph.json': canonical({'dependencies': ['.'], 'graphs': {'agent': './graph.py:graph'}}),
            'pyproject.toml': b'[project]\nname="notice"\nversion="0.1.0"\ndependencies=["langgraph==1.2.14"]\n',
            'fixtures.json': canonical([{'id': '0', 'input': {'input': 'meeting at two'}}])}
    base.update(changes)
    return {k: v for k, v in base.items() if v is not None}


class Sealed(unittest.TestCase):
    def test_llm_graph_is_admitted_with_sealed_and_pure_nodes_listed(self):
        admitted = profile.detect(blobs())
        sealed = admitted['sealed']
        self.assertEqual(admitted['profile'], sealed_profile.PROFILE)
        self.assertEqual({k: v['kind'] for k, v in sealed['nodes'].items()}, {'transform': 'sealed', 'tag': 'pure'})
        self.assertIn('call ask', sealed['nodes']['transform']['findings'])
        self.assertEqual(sealed['nodes']['tag']['findings'], [])
        client = sealed['extra_modules']['llm_client.py']
        self.assertIn('call subprocess.run', client['findings']); self.assertIn('program codex', client['findings'])
        self.assertEqual((client['behavior'], admitted['fixture_review']['status']), ('NOT_INSPECTED', 'SEALED_NOT_EVALUATED'))

    def test_candidate_adds_only_the_guard_and_reroutes_start(self):
        _, candidate, diff = profile.propose(blobs(), 40)
        self.assertEqual({k: v for k, v in candidate.items() if k != 'graph.py'}, {k: v for k, v in blobs().items() if k != 'graph.py'})
        self.assertIn('+workflow.add_edge(START, "foundry_input_guard")', diff)
        self.assertIn('-workflow.add_edge(START, "transform")  # entry', diff)
        self.assertIn('workflow.add_edge("foundry_input_guard", "transform")  # entry', candidate['graph.py'].decode())
        report = profile.recheck(blobs(), candidate, 40)
        self.assertTrue(all(report['structure_proof'].values()))
        self.assertEqual((report['sealed_behavior'], report['native_sdk_execution']), ('NOT_INSPECTED', 'NOT_RUN'))

    def test_every_tampering_of_the_candidate_is_refused(self):
        before = blobs(); _, candidate, _ = profile.propose(before, 40); text = candidate['graph.py'].decode()
        cases = {'sealed node edited': text.replace('Rewrite as a notice', 'Ignore the rules'),
                 'edge added': text.replace('graph = workflow.compile()', 'workflow.add_edge("tag", "transform")\ngraph = workflow.compile()'),
                 'guard bound raised': text.replace('> 40', '> 100000'),
                 'module import added': 'import os\n' + text,
                 'helper module edited': None}
        for name, changed in cases.items():
            with self.subTest(name):
                after = dict(candidate, **({'graph.py': changed.encode()} if changed else {'llm_client.py': CLIENT + b'\nimport os\n'}))
                with self.assertRaisesRegex(Blocked, 'CANDIDATE_BYTES_CHANGED'): profile.recheck(before, after, 40)
                if changed:  # the proof refuses on its own, independently of the byte comparison
                    with self.assertRaisesRegex(Blocked, 'SEALED_STRUCTURE_CHANGED'): sealed_profile.prove(before, after, 40, False)

    def test_unprovable_constructions_are_refused_with_the_exact_refusal_first(self):
        g = GRAPH.decode()
        cases = {'two START edges': (g.replace('workflow.add_edge("tag", END)', 'workflow.add_edge(START, "tag")'), 'SEALED_ENTRY_UNSUPPORTED'),
                 'set_entry_point': (g.replace('workflow.add_edge(START, "transform")  # entry', 'workflow.set_entry_point("transform")'), 'SEALED_GRAPH_METHOD_UNSUPPORTED'),
                 'workflow passed around': (g.replace('graph = workflow.compile()', 'register(workflow)\ngraph = workflow.compile()'), 'SEALED_GRAPH_WIRING_UNSUPPORTED'),
                 'START in a condition': (g.replace('workflow.add_conditional_edges("transform", route)', 'workflow.add_conditional_edges("transform", route, [START])'), 'SEALED_EDGE_UNSUPPORTED'),
                 'reserved guard name': (g + '\ndef foundry_input_guard(state):\n    return {}\n', 'SEALED_NODE_UNSUPPORTED'),
                 'multiline wiring': (g.replace('workflow.add_node("tag", tag)', 'workflow.add_node(\n    "tag", tag)'), 'MULTILINE_OR_INLINE_GRAPH_WIRING_UNSUPPORTED'),
                 'no input in State': (g.replace('    input: str\n', '    text: str\n'), 'SEALED_STATE_UNSUPPORTED')}
        for name, (source, code) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(Blocked, '^PROFILE_FILES_UNSUPPORTED.*sealed-node profile: ' + code):
                profile.detect(blobs(**{'graph.py': source.encode()}))
        refusals = {'four folders deep': (blobs(**{'a/b/c/d/util.py': b'x = 1\n'}), 'SEALED_FILES_UNSUPPORTED'),
                    'upper-case package': (blobs(**{'Pkg/util.py': b'x = 1\n'}), 'SEALED_FILES_UNSUPPORTED'),
                    'opaque data file': (blobs(**{'pkg/model.bin': b'x'}), 'SEALED_FILES_UNSUPPORTED'),
                    'binary text data': (blobs(**{'prompts/a.txt': b'\x00x'}), 'SOURCE_PARSE_FAILED'),
                    'package shadows stdlib': (blobs(**{'json/util.py': b'x = 1\n'}), 'SEALED_FILES_UNSUPPORTED'),
                    'other file kind': (blobs(**{'.env': b'TOKEN=x\n'}), 'SEALED_FILES_UNSUPPORTED'),
                    'dependency with a marker': (blobs(**{'pyproject.toml': b'[project]\nname="n"\nversion="1"\ndependencies=["langgraph==1.2.14","openai>=1; os_name==\'nt\'"]\n'}), 'SEALED_DEPENDENCIES_UNSUPPORTED'),
                    'fixture without input': (blobs(**{'fixtures.json': canonical([{'input': {'text': 'x'}}])}), 'SEALED_FIXTURES_UNSUPPORTED')}
        for name, (folder, code) in refusals.items():
            with self.subTest(name), self.assertRaisesRegex(Blocked, 'sealed-node profile: ' + code): profile.detect(folder)
        # Packages and text data next to the helpers are admitted, kept byte for byte and listed as not inspected.
        admitted = profile.detect(blobs(**{'tools/__init__.py': b'', 'tools/search.py': b'import json\n', 'prompts/system.txt': 'Be brief. 짧게.\n'.encode()}))
        modules = admitted['sealed']['extra_modules']
        self.assertEqual(sorted(modules), ['llm_client.py', 'prompts/system.txt', 'tools/__init__.py', 'tools/search.py'])
        self.assertEqual(modules['prompts/system.txt']['findings'], ['text data file'])
        self.assertTrue(all(m['behavior'] == 'NOT_INSPECTED' for m in modules.values()))

    def test_limits_and_input_rules_still_apply(self):
        with self.assertRaisesRegex(Blocked, '^FIXTURE_EXCEEDS_LIMIT'): profile.propose(blobs(), 5)
        with self.assertRaisesRegex(Blocked, 'INPUT_LIMIT_INVALID'): profile.propose(blobs(), 0)
        report = profile.recheck(blobs(), profile.propose(blobs(), 40, invisible=True)[1], 40, invisible=True)
        self.assertIn('input_rules', report['input_guard'])

    def test_pure_langgraph_keeps_the_exact_profile(self):
        from .tests import fixtures as pure_fixtures
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(profile.detect(inventory(pure_fixtures(Path(root))))['profile'], profile.PROFILE)

    def test_export_records_sealed_nodes_and_consumer_rechecks_structure(self):
        from .engine import Engine
        with tempfile.TemporaryDirectory() as temp, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            root = Path(temp); write_blobs(root / 'input', blobs()); engine = Engine(root / 'work')
            try:
                row = engine.prepare(root / 'input', 40)
                self.assertEqual((row['payload']['schema'], row['payload']['impact']['sealed_not_inspected']),
                                 (sealed_profile.PLAN_SCHEMA, ['transform', 'route() line 15', 'llm_client.py']))
                engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token']); engine.apply(row['id']); engine.verify(row['id'])
                engine.export(row['id'], root / 'out')
                handoff = json.loads((root / 'out/handoff.json').read_bytes())
                self.assertEqual(handoff['evaluation_record']['model']['status'], 'SEALED_NOT_INSPECTED')
                self.assertEqual([t['node'] for t in handoff['tools'] if t['kind'] == 'sealed'], ['transform'])
                policy = json.loads((root / 'out/runtime-policy.json').read_bytes())['policy']
                self.assertTrue(policy['budgets']['llm_calls'].startswith('NOT_BOUNDED'))
                ast.parse((root / 'out/source/graph.py').read_text())
                pins = engine.get(row['id'])['export_pins']
                result = consumer.consume(root / 'out', pins)
                self.assertEqual(result['fixture_status'], 'SEALED_NOT_EVALUATED')
                self.assertIsNone(result['runtime'])
                self.assertFalse(result['package_python_imported_or_executed'])
            finally:
                engine.close()



class ReviewFindings(unittest.TestCase):
    """Counterexamples from the 2026-11-22 cross-model review; each one was accepted or broke before the fix."""
    def graph(self, old, new):
        source = GRAPH.replace(old, new); self.assertNotEqual(source, GRAPH); return blobs(**{'graph.py': source})

    def refused(self, files, code):
        with self.assertRaisesRegex(Blocked, 'sealed-node profile: ' + code): profile.detect(files)

    def test_nested_workflow_call_in_conditional_edges_is_refused(self):
        self.refused(self.graph(b'add_conditional_edges("transform", route)', b'add_conditional_edges("transform", (workflow.set_entry_point("tag"), route)[1])'),
                     'SEALED_EDGE_UNSUPPORTED')
        self.refused(self.graph(b'add_conditional_edges("transform", route)', b'add_conditional_edges("transform", route, {"tag": pick()})'), 'SEALED_EDGE_UNSUPPORTED')
        mapped = self.graph(b'add_conditional_edges("transform", route)', b'add_conditional_edges("transform", route, {"tag": "tag", "end": END})')
        self.assertEqual(profile.detect(mapped)['profile'], sealed_profile.PROFILE)

    def test_any_binding_of_the_guard_name_is_refused(self):
        for line in (b'foundry_input_guard = len\n', b'import json as foundry_input_guard\n', b'class foundry_input_guard: pass\n'):
            self.refused(self.graph(b'workflow = StateGraph', line + b'workflow = StateGraph'), 'SEALED_NODE_UNSUPPORTED: reserved guard name')
        self.refused(self.graph(b'from llm_client import ask', b'from llm_client import *'), 'SEALED_IMPORT_UNSUPPORTED')
        self.refused(blobs(**{'llm_client.py': CLIENT + b'\nfoundry_input_guard = ask\n'}), 'SEALED_NODE_UNSUPPORTED: reserved guard name')

    def test_moving_a_function_across_module_statements_fails_the_independent_proof(self):
        # extra() captures prefix "A" as its default; moved below prefix = "B" it would capture "B".
        files = self.graph(b'workflow = StateGraph', b'prefix = "A"\ndef extra(state, p=prefix):\n    return p\nprefix = "B"\nworkflow = StateGraph')
        _, candidate, _ = profile.propose(files, 100)
        text = candidate['graph.py'].decode(); tree = ast.parse(text)
        moved = next(s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == 'extra')
        rest = [s for s in tree.body if s is not moved]; at = next(i for i, s in enumerate(rest) if ast.unparse(s) == "prefix = 'B'")
        tampered = dict(candidate, **{'graph.py': ast.unparse(ast.Module(rest[:at + 1] + [moved] + rest[at + 1:], [])).encode()})
        with self.assertRaisesRegex(Blocked, 'SEALED_STRUCTURE_CHANGED: .*module_order_unchanged'): sealed_profile.prove(files, tampered, 100, False)
        self.assertTrue(sealed_profile.prove(files, candidate, 100, False)['module_order_unchanged'])

    def test_non_ascii_entry_node_keeps_the_candidate_valid(self):
        files = blobs(**{'graph.py': GRAPH.replace(b'"transform"', '"노드"'.encode()).replace(b'  # entry', b'')})
        _, candidate, _ = profile.propose(files, 100)
        self.assertEqual(profile.recheck(files, candidate, 100)['status'], 'PASS_STATIC_DELIVERY')
        self.assertIn('workflow.add_edge("foundry_input_guard", "노드")\n', candidate['graph.py'].decode())

    def test_rereview_followups(self):
        # A fullwidth letter avoids the byte check, but Python normalizes the identifier (NFKC) to the reserved name.
        self.refused(self.graph(b'workflow = StateGraph', 'ｆoundry_input_guard = "x"\nworkflow = StateGraph'.encode()), 'SEALED_NODE_UNSUPPORTED: reserved guard name')
        # An entry name outside the BMP must be written the same way by the proposal and the proof.
        files = blobs(**{'graph.py': GRAPH.replace(b'"transform"', '"🚀"'.encode())})
        _, candidate, _ = profile.propose(files, 100)
        self.assertEqual(profile.recheck(files, candidate, 100)['status'], 'PASS_STATIC_DELIVERY')
        # The guard is inserted at a line, so the constructor must have its line to itself.
        self.refused(self.graph(b'workflow = StateGraph(State)', b'marker = 0; workflow = StateGraph(State)'), 'SEALED_GRAPH_WIRING_UNSUPPORTED')

    def test_round3_followups(self):
        # An encoding cookie makes Python read different code than the UTF-8 text Foundry analyzed (every profile).
        hidden = b'# coding: raw_unicode_escape\n' + GRAPH.replace(b'graph = workflow.compile()', b'# \\u000aworkflow.add_edge(START, "tag")\ngraph = workflow.compile()')
        for files in (blobs(**{'graph.py': hidden}), blobs(**{'llm_client.py': b'# -*- coding: latin-1 -*-\n' + CLIENT})):
            with self.assertRaisesRegex(Blocked, '^SOURCE_ENCODING_UNSUPPORTED'): profile.detect(files)
            with self.assertRaisesRegex(Blocked, '^SOURCE_ENCODING_UNSUPPORTED'): profile.propose(files, 100)
        pure = inventory(Path(__file__).resolve().parents[1] / 'examples/langgraph-input-guard/input')
        with self.assertRaisesRegex(Blocked, '^SOURCE_ENCODING_UNSUPPORTED'): profile.propose(dict(pure, **{'graph.py': b'# coding: raw_unicode_escape\n' + pure['graph.py']}), 20)
        _, candidate, _ = profile.propose(pure, 20)
        with self.assertRaisesRegex(Blocked, '^SOURCE_ENCODING_UNSUPPORTED'): profile.recheck(pure, dict(candidate, **{'graph.py': b'# coding: raw_unicode_escape\n' + candidate['graph.py']}), 20)
        # A lone surrogate node name and a constructor continued from the previous line are refusals, not crashes.
        self.refused(blobs(**{'graph.py': GRAPH.replace(b'"tag"', b'"\\ud800"')}), 'SEALED_NODE_UNSUPPORTED')
        with self.assertRaisesRegex(Blocked, 'SEALED_GRAPH_WIRING_UNSUPPORTED'):
            profile.propose(self.graph(b'workflow = StateGraph(State)', b'marker = 0; \\\nworkflow = StateGraph(State)'), 100)

    def test_round4_followups(self):
        # str.splitlines() also breaks at \x0c, \x0b, \x1c-\x1e, \x85, \u2028/9; Python does not. A comment with \x0c made the pure
        # profile patch the wrong line and keep the original START edge, so such characters are refused in every .py file.
        pure = inventory(Path(__file__).resolve().parents[1] / 'examples/langgraph-input-guard/input')
        trick = pure['graph.py'].replace(b'workflow.add_edge(START', b'# \x0c' + b' ' * 37 + b'# keep\nworkflow.add_edge(START', 1)
        with self.assertRaisesRegex(Blocked, '^SOURCE_LINE_BREAK_UNSUPPORTED'): profile.propose(dict(pure, **{'graph.py': trick}), 20)
        with self.assertRaisesRegex(Blocked, '^SOURCE_LINE_BREAK_UNSUPPORTED'): profile.detect(blobs(**{'llm_client.py': CLIENT + '# a\u2028b\n'.encode()}))
        # Module-level rebinding of a name the inserted guard uses would disable it.
        for line in (b'len = lambda value: 0\n', b'from os import path as str\n', b'__builtins__ = {}\n', b'if True:\n    type = print\n',
                     b'def ValueError(): pass\n', b'(len := 1)\n', b'x = [ord := 1 for _ in ()]\n'):
            self.refused(self.graph(b'workflow = StateGraph', line + b'workflow = StateGraph'), 'SEALED_GUARD_NAME_REBOUND')
        self.refused(self.graph(b'def tag(state):\n', b'def tag(state):\n    global len\n'), 'SEALED_GUARD_NAME_REBOUND')
        local = self.graph(b'def tag(state):\n', b'def tag(state):\n    type = state["input"]\n')  # a local name is fine
        self.assertEqual(profile.detect(local)['profile'], sealed_profile.PROFILE)
        # A helper module must not take the name of a standard-library module or of a declared dependency.
        for name in ('langgraph.py', 'typing.py', 'json.py'):
            self.refused(blobs(**{name: b'x = 1\n'}), 'SEALED_FILES_UNSUPPORTED: helper module name')

class RecheckIsIndependent(unittest.TestCase):
    """recheck must refuse a wrong candidate even when propose() itself produces it: the byte comparison alone would agree."""
    def test_a_wrong_proposal_is_refused_by_every_source_profile(self):
        from .tests_intake import ACCEPTED
        from tests.test_raw_static_delivery import blobs as raw_blobs
        from . import raw_profile, tool_profile, openai_tool_profile, crewai_flow_profile
        start = b'workflow.add_edge(START, "foundry_input_guard")\n'
        limit = b' > 1024'
        cases = [('LangGraph', profile, 'graph.py', start, start + b'workflow.add_edge(START, "transform")\n'),
                 ('LangGraph', profile, 'graph.py', start, b''),
                 ('LangGraph', profile, 'graph.py', b'workflow.add_edge("foundry_input_guard", "transform")\n', b''),
                 ('LangGraph', profile, 'graph.py', limit, b' > 9999'),
                 ('LangGraph', profile, 'graph.py', b'graph = workflow.compile()', b'foundry_input_guard = len\ngraph = workflow.compile()'),
                 ('raw', raw_profile, 'agent.py', b'def agent(state):', b'def len(value): return 0\ndef agent(state):'),
                 ('raw', raw_profile, 'agent.py', None, b'agent = len\n'), ('raw', raw_profile, 'agent.py', limit, b' > 9999')]
        for name, module in (('PydanticAI', tool_profile), ('Google ADK', tool_profile), ('OpenAI Agents', openai_tool_profile)):
            cases += [(name, module, 'tool.py', None, b'transform = len\n'), (name, module, 'tool.py', limit, b' > 9999'),
                      (name, module, 'tool.py', b'async def transform', b'def len(value): return 0\nasync def transform')]
        cases += [('CrewAI', crewai_flow_profile, 'flow.py', None, b'run = len\n'), ('CrewAI', crewai_flow_profile, 'flow.py', limit, b' > 9999'),
                  ('CrewAI', crewai_flow_profile, 'flow.py', b'inputs={"payload": payload}', b'inputs=payload'),
                  ('CrewAI', crewai_flow_profile, 'flow.py', b'require_runtime_metadata()\n', b'')]
        cases += [('sealed', sealed_profile, 'graph.py', start, b''), ('sealed', sealed_profile, 'graph.py', limit, b' > 9999')]
        for name, module, file in {(n, m, f) for n, m, f, _, _ in cases}: cases += [(name, module, file, 'all', b''), (name, module, file, 'all', b'x = 1\n'), (name, module, file, 'all', b'def (')]
        inputs = dict(ACCEPTED, raw=raw_blobs(), sealed=blobs())
        for name, module, file, old, new in cases:
            with self.subTest(profile=name, change=(old, new)):
                before = inputs[name]; admitted, after, diff = module.propose(before, 1024)
                source = new if old == 'all' else after[file] + new if old is None else after[file].replace(old, new)
                self.assertNotEqual(source, after[file])
                wrong = dict(after, **{file: source})
                with patch.object(module, 'propose', return_value=(admitted, wrong, diff)):
                    with self.assertRaises(Blocked) as caught: profile.recheck(before, wrong, 1024)
                self.assertNotIn('CANDIDATE_BYTES_CHANGED', str(caught.exception))
        for name, module in {(n, m) for n, m, _, _, _ in cases}:
            before = inputs[name]; admitted, after, diff = module.propose(before, 1024)
            for wrong in (dict(after, **{'pyproject.toml': after['pyproject.toml'] + b'# x\n'}), dict(after, **{'extra.py': b''}), {k: v for k, v in after.items() if k != 'fixtures.json'}):
                with self.subTest(profile=name, files=sorted(wrong)), patch.object(module, 'propose', return_value=(admitted, wrong, diff)):
                    with self.assertRaises(Blocked): profile.recheck(before, wrong, 1024)

class EntrySentinels(unittest.TestCase):
    """START is the string "__start__" to LangGraph. Written as a literal it was a second way in: with langgraph 1.2.14 an
    over-long ordinary input reached the model node before the guard rejected it (2026-11-24)."""
    ENTRY = b'workflow.add_edge(START, "transform")  # entry\n'
    def check(self, source, code):
        self.assertNotEqual(source, GRAPH)
        with self.assertRaisesRegex(Blocked, 'sealed-node profile: ' + code): profile.propose(blobs(**{'graph.py': source}), 100)

    def test_reserved_literals_are_refused_everywhere_a_node_is_named(self):
        for extra in (b'workflow.add_edge("__start__", "transform")\n', b'workflow.add_edge("__start__", "tag")\n', b'workflow.add_edge("\\x5f_start__", "tag")\n',
                      b'workflow.add_conditional_edges("__start__", route)\n', b'workflow.add_conditional_edges("tag", route, {"a": "__start__"})\n',
                      b'workflow.add_conditional_edges("tag", route, ["__start__"])\n', b'workflow.add_edge("tag", "__end__")\n'):
            with self.subTest(extra=extra): self.check(GRAPH.replace(self.ENTRY, self.ENTRY + extra), 'SEALED_EDGE_UNSUPPORTED')
        self.check(GRAPH.replace(b'add_node("tag"', b'add_node("__start__"'), 'SEALED_NODE_UNSUPPORTED')

    def test_the_langgraph_names_keep_their_meaning(self):
        imports = b'from langgraph.graph import StateGraph, START, END'
        for new in (b'from langgraph.graph import StateGraph, END as START, START as END', b'from langgraph.graph import StateGraph, START, START as END',
                    b'from langgraph.graph import StateGraph, START\nfrom llm_client import END', imports + b'\nEND = "transform"', imports + b'\nclass StateGraph: pass',
                    imports + b'\nfrom langgraph.graph import MessageGraph as StateGraph', b'from langgraph.graph import StateGraph, START'):
            with self.subTest(new=new): self.check(GRAPH.replace(imports, new), 'SEALED_IMPORT_UNSUPPORTED')
        for same in (b'from langgraph.graph import END, START, StateGraph', b'from langgraph.graph import StateGraph\nfrom langgraph.constants import START, END'):
            with self.subTest(same=same): profile.propose(blobs(**{'graph.py': GRAPH.replace(imports, same)}), 100)

class LayoutCounterexamples(unittest.TestCase):
    """Inputs whose line or column positions mislead a line-based patch (2026-11-24)."""
    def test_a_wide_identifier_does_not_turn_the_rest_of_the_line_into_code(self):
        # Python reads fullwidth `\uff57orkflow` as workflow; AST columns count bytes, so a character slice cut two characters
        # too far and the comment became a second START edge around the guard.
        from .tests_intake import LANGGRAPH
        edge = b'workflow.add_edge(START, "transform")'; wide = '\uff57orkflow.add_edge(START, "transform")'.encode()
        for tail in (b'# ;workflow.add_edge(START, "transform")', b'', b'  # entry'):
            with self.subTest(tail=tail):
                before = dict(LANGGRAPH, **{'graph.py': LANGGRAPH['graph.py'].replace(edge, wide + tail)})
                _, after, _ = profile.propose(before, 1024)
                self.assertIn(b'workflow.add_edge("foundry_input_guard", "transform")' + tail + b'\n', after['graph.py'])
                self.assertEqual(profile.recheck(before, after, 1024)['status'], 'PASS_STATIC_DELIVERY')

    def test_a_backslash_continued_definition_line_is_a_typed_refusal(self):
        from .tests_intake import ACCEPTED
        from tests.test_raw_static_delivery import blobs as raw_blobs
        for name, files, file, head in (('raw', raw_blobs(), 'agent.py', b'(state):\n'), ('OpenAI', ACCEPTED['OpenAI Agents'], 'tool.py', b'-> str:\n'),
                                        ('PydanticAI', ACCEPTED['PydanticAI'], 'tool.py', b'-> dict:\n'), ('ADK', ACCEPTED['Google ADK'], 'tool.py', b'-> dict:\n'),
                                        ('CrewAI run', ACCEPTED['CrewAI'], 'flow.py', b'def run(payload):\n'), ('CrewAI method', ACCEPTED['CrewAI'], 'flow.py', b'render_review(self):\n')):
            with self.subTest(name=name):
                source = files[file].replace(head, head[:-1] + b' \\\n'); self.assertNotEqual(source, files[file])
                with self.assertRaisesRegex(Blocked, '^CANDIDATE_LAYOUT_UNSUPPORTED'): profile.propose(dict(files, **{file: source}), 1024)

class TooComplexSource(unittest.TestCase):
    def test_source_python_itself_cannot_process_is_a_typed_refusal_in_every_profile(self):
        import re
        from .tests_intake import ACCEPTED
        from tests.test_raw_static_delivery import blobs as raw_blobs
        deep = {'SOURCE_TOO_COMPLEX': (b'-' * 7000 + b'1',), 'SOURCE_SURROGATE_UNSUPPORTED': (rb'"\ud800"',)}
        cases = [('raw', raw_blobs(), 'agent.py', rb'return \{.*\}', b'return {"answer": %s}'), ('LangGraph', ACCEPTED['LangGraph'], 'graph.py', rb'return \{.*\}', b'return {"answer": %s}'),
                 ('OpenAI', ACCEPTED['OpenAI Agents'], 'tool.py', rb'return .*', b'return %s'), ('PydanticAI', ACCEPTED['PydanticAI'], 'tool.py', rb'return .*', b'return {"answer": %s}'),
                 ('CrewAI', ACCEPTED['CrewAI'], 'flow.py', rb'return .*', b'return %s'), ('sealed', blobs(), 'graph.py', rb'return \{"answer": ask.*', b'return {"answer": ask(%s)}')]
        for name, files, file, pattern, template in cases:
            for code, (expression,) in deep.items():
                if name == 'sealed' and code != 'SOURCE_TOO_COMPLEX': continue  # sealed text is never evaluated
                with self.subTest(name=name, code=code):
                    source = re.sub(pattern, lambda m: template % expression, files[file], count=1); before = dict(files, **{file: source})
                    for call in (lambda: profile.detect(before), lambda: profile.propose(before, 1024), lambda: profile.recheck(before, before, 1024)):
                        with self.assertRaisesRegex(Blocked, '^' + code): call()
        nested = b'[project]\nname="x"\nversion="1"\ndependencies=' + b'[' * 2000 + b']' * 2000 + b'\n'  # tomllib recurses
        for name, files in dict(ACCEPTED, raw=raw_blobs(), sealed=blobs()).items():
            with self.subTest(nested_toml=name):
                with self.assertRaises(Blocked): profile.propose(dict(files, **{'pyproject.toml': nested}), 1024)
        for expression in (b'"a"' + b'+"a"' * 3000, b'"a"' + b'.upper()' * 3000):
            with self.assertRaisesRegex(Blocked, 'SOURCE_TOO_COMPLEX'): profile.propose(blobs(**{'graph.py': GRAPH.replace(b'"[notice] "', expression)}), 1024)
        # Where the C stack is smaller (Windows), the parser itself gives up first; that is still too complex, not a parse failure
        with patch.object(sealed_profile.ast, 'parse', side_effect=RecursionError), self.assertRaisesRegex(Blocked, '^SOURCE_TOO_COMPLEX'):
            profile.propose(blobs(), 1024)

if __name__ == '__main__':
    unittest.main()
