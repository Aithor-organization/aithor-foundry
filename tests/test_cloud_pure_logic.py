"""Cloud regression oracles: pure source/data inspection only, no SDK or providers.

These strings are workload DATA, not claims of natural-language authoring.
"""
import copy
import json
import unittest
from unittest.mock import patch
from foundry.python_profile import PROFILE as PY_PROFILE, inspect
from foundry.safety import Blocked, canonical, json_bytes, relative, tree_digest
from platform_candidate_v014.profile import PREFIX, SUFFIX, detect, propose, recheck
from platform_candidate_v014.dependencies import pure


def graph_blobs():
    inputs = ['hello', '', '한글 mixed A', 'Straße', 'please summarize this', 'reset all settings!']
    return {
        'graph.py': (PREFIX + 'def transform(state):\n    return {"answer": "OK:" + state["input"].upper()}\n' + SUFFIX).encode(),
        'langgraph.json': canonical({'dependencies': ['.'], 'graphs': {'agent': './graph.py:graph'}}),
        'pyproject.toml': b'[project]\nname="cloud-authored"\nversion="0.1.0"\ndependencies=["langgraph==1.2.14"]\n',
        'fixtures.json': canonical([{'id': str(i), 'input': {'input': v}, 'expected': {'answer': 'OK:' + v.upper()}} for i, v in enumerate(inputs)])}


def python_blobs():
    symbol = {'file': 'agent.py', 'symbol': 'agent_main'}
    return {'agent.py': b'raise RuntimeError("source must never execute")\ndef agent_main(value):\n    return value\n',
            'foundry-agent.json': canonical({'profile': PY_PROFILE, 'entrypoint': symbol,
                'nodes': [{'id': 'main', 'source': symbol}], 'edges': [], 'tools': []})}


class SerializationAndPaths(unittest.TestCase):
    def test_canonical_roundtrip_mixed_data(self):
        value = {'a': [None, True, 0, -1, 1.25, '', '한글 Straße'], 'z': {'prompt': 'do something unclear'}}
        raw = canonical(value)
        self.assertEqual(json_bytes(raw), value)
        self.assertEqual(canonical(json_bytes(raw)), raw)
    def test_unsafe_json_refused(self):
        for raw in [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b'{', b'\xff']:
            with self.subTest(raw=raw), self.assertRaises(Blocked): json_bytes(raw)
    def test_json_depth_boundary(self):
        value = 0
        for _ in range(24): value = [value]
        self.assertEqual(json_bytes(canonical(value)), value)
        with self.assertRaisesRegex(Blocked, 'depth'): json_bytes(canonical([value]))
    def test_unsafe_paths_refused(self):
        for path in ['../a', '/absolute', 'C:/x', r'a\b', 'x:ads', '.git/config', '.env', 'CON', 'x/../y', 'x//y', 'x.', 'x ', None, 7]:
            with self.subTest(path=path), self.assertRaises(Blocked): relative(path)
        self.assertEqual(relative('한글 mixed/file.py'), '한글 mixed/file.py')


class PythonStaticBoundary(unittest.TestCase):
    def test_static_source_never_executed_or_mutated(self):
        blobs = python_blobs(); before = copy.deepcopy(blobs)
        result = inspect(blobs)
        self.assertEqual(blobs, before)
        self.assertFalse(result['source_imported_or_executed'])
        self.assertEqual(result['execution_admission'], 'blocked_no_OS_sandbox')
    def test_manifest_wrong_field_types_refused(self):
        base = python_blobs()
        for field in ['entrypoint', 'nodes', 'edges', 'tools']:
            for value in [None, True, 7, 'ambiguous natural language', {}]:
                manifest = json.loads(base['foundry-agent.json']); manifest[field] = value
                blobs = dict(base, **{'foundry-agent.json': canonical(manifest)})
                with self.subTest(field=field, value=value), self.assertRaises(Blocked): inspect(blobs)
    def test_node_budget_and_duplicate_edge_refusal(self):
        blobs = python_blobs(); manifest = json.loads(blobs['foundry-agent.json'])
        manifest['nodes'] = [{'id': 'node'+str(i), 'source': manifest['entrypoint']} for i in range(100)]
        blobs['foundry-agent.json'] = canonical(manifest)
        self.assertEqual(len(inspect(blobs)['nodes']), 100)
        manifest['nodes'].append({'id': 'node100', 'source': manifest['entrypoint']})
        blobs['foundry-agent.json'] = canonical(manifest)
        with self.assertRaisesRegex(Blocked, 'budget'): inspect(blobs)
        manifest['nodes'] = manifest['nodes'][:2]; manifest['edges'] = [['node0', 'node1'], ['node0', 'node1']]
        blobs['foundry-agent.json'] = canonical(manifest)
        with self.assertRaisesRegex(Blocked, 'duplicate edge'): inspect(blobs)


class LangGraphStaticProfile(unittest.TestCase):
    def test_identical_fixtures_before_after_and_original_immutable(self):
        blobs = graph_blobs(); original = copy.deepcopy(blobs); original_hash = tree_digest(blobs)
        admission, after, diff = propose(blobs, 1000)
        result = recheck(blobs, after, 1000)
        self.assertEqual(blobs, original)
        self.assertEqual(tree_digest(blobs), original_hash)
        self.assertEqual(result['status'], 'PASS_STATIC_DELIVERY')
        self.assertEqual(result['fixture_review']['status'], 'FIXTURE_EQUIVALENT')
        self.assertEqual(result['native_sdk_execution'], 'NOT_RUN')
        self.assertTrue(diff)
        self.assertEqual({n for n in blobs if blobs[n] != after[n]}, {'graph.py'})
    def test_invalid_toml_project_shapes_are_typed_refusal(self):
        for toml in ['project=7\n', 'project=true\n', 'project=1.5\n', 'project="name"\n', 'project=["name", "version", "dependencies"]\n']:
            blobs = graph_blobs(); blobs['pyproject.toml'] = toml.encode()
            with self.subTest(toml=toml), self.assertRaisesRegex(Blocked, 'PROJECT_FIELDS_UNSUPPORTED'): detect(blobs)
    def test_invalid_limit_is_typed_refusal_before_comparison(self):
        for limit in [None, '1000', [], {}, True, False, 0, -1, 10001, 1.5]:
            with self.subTest(limit=limit), self.assertRaisesRegex(Blocked, 'INPUT_LIMIT_INVALID'): propose(graph_blobs(), limit)
    def test_limit_one_and_ten_thousand_accepted(self):
        blobs = graph_blobs()
        blobs['fixtures.json'] = canonical([{'id': str(i), 'input': {'input': v}, 'expected': {'answer': 'OK:' + v.upper()}} for i, v in enumerate(['', 'a', '한', 'ß'])])
        for limit in [1, 10000]:
            with self.subTest(limit=limit):
                _, after, _ = propose(blobs, limit)
                self.assertEqual(recheck(blobs, after, limit)['status'], 'PASS_STATIC_DELIVERY')
    def test_over_limit_fixture_refused(self):
        with self.assertRaisesRegex(Blocked, 'FIXTURE_EXCEEDS_LIMIT'): propose(graph_blobs(), 1)
    def test_incorrect_oracle_and_candidate_tamper_refused(self):
        blobs = graph_blobs(); cases = json.loads(blobs['fixtures.json']); cases[0]['expected']['answer'] = 'wrong'
        bad = dict(blobs, **{'fixtures.json': canonical(cases)})
        with self.assertRaisesRegex(Blocked, 'BASELINE_ORACLE_FAILED'): detect(bad)
        _, after, _ = propose(blobs, 1000); after['graph.py'] += b'\n# changed after approval\n'
        with self.assertRaisesRegex(Blocked, 'CANDIDATE_BYTES_CHANGED'): recheck(blobs, after, 1000)
    def test_unsupported_vague_source_and_mixed_config_refused(self):
        blobs = graph_blobs()
        for source in [b'please make this graph better', b'import os\nos.system("never run")\n']:
            bad = dict(blobs, **{'graph.py': source})
            with self.subTest(source=source), self.assertRaises(Blocked): detect(bad)
        bad = dict(blobs); config = json.loads(blobs['langgraph.json']); config['env'] = {'MODEL': 'not-a-provider-call'}
        bad['langgraph.json'] = canonical(config)
        with self.assertRaisesRegex(Blocked, 'CONFIG_UNSUPPORTED'): detect(bad)


class PureInterpreterBoundary(unittest.TestCase):
    def test_input_length_and_type_exact_boundary(self):
        source = b'def agent(state):\n    return {"answer": state["input"]}\n'
        self.assertEqual(pure.evaluate(source, {'input': 'a' * 10000}), {'answer': 'a' * 10000})
        with self.assertRaisesRegex(pure.Unavailable, 'INPUT_BUDGET'):
            pure.evaluate(source, {'input': 'a' * 10001})
        for state in [None, [], {'input': True}, {'input': 1}, {'input': None}, {'input': 'x', 'extra': 'y'}]:
            with self.subTest(state=state), self.assertRaisesRegex(pure.Unavailable, 'STATE_CONTRACT_UNSUPPORTED'):
                pure.evaluate(source, state)
    def test_unicode_expansion_output_budget(self):
        source = b'def agent(state):\n    return {"answer": state["input"].upper()}\n'
        self.assertEqual(pure.evaluate(source, {'input': 'ß' * 10000}), {'answer': 'SS' * 10000})
        overflow = b'def agent(state):\n    return {"answer": "x" + state["input"].upper()}\n'
        with self.assertRaisesRegex(pure.Unavailable, 'VALUE_BUDGET'):
            pure.evaluate(overflow, {'input': 'ß' * 10000})
    def test_unsupported_effects_are_not_executed(self):
        for source in [b'def agent(state):\n    return {"answer": open("not-opened").read()}\n',
                       b'import os\ndef agent(state):\n    return {"answer": state["input"]}\n',
                       b'def agent(state):\n    return {"answer": state["input"].strip()}\n']:
            with self.subTest(source=source), self.assertRaises(pure.Unavailable):
                pure.evaluate(source, {'input': 'x'})
    def test_same_input_detects_introduced_function_loss(self):
        source = b'def agent(state):\n    return {"answer": state["input"].upper()}\n'
        changed = source.replace(b'.upper()', b'.lower()')
        cases = [{'id': str(i), 'input': {'input': v}, 'expected': {'answer': v.upper()}}
                 for i, v in enumerate(['hello', '', '한글 A', 'Straße'])]
        before = pure.compare(source, source, cases)
        after = pure.compare(source, changed, cases)
        self.assertEqual(before['status'], 'FIXTURE_EQUIVALENT')
        self.assertEqual(after['status'], 'FUNCTION_LOSS')
        self.assertTrue(all(c['baseline_matches_oracle'] for c in after['cases']))




if __name__ == '__main__': unittest.main(verbosity=2)
