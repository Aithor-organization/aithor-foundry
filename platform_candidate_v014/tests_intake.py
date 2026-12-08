"""Refusal guidance for mixed, incomplete and cluttered input folders (intake.explain): the refusal is unchanged, every
accepted input is still accepted with the same result, and nothing is written or run for a refused folder."""
import sys
import tempfile
import unittest
from pathlib import Path
from . import intake, profile
from .dependencies import Blocked, inventory, write_blobs
from .engine import Engine

sys.path.insert(0, str(Path(__file__).absolute().parents[1]))  # the repository's tests/ package holds the authored workloads
from tests.test_crewai_static_delivery import blobs as crewai_blobs
from tests.test_openai_static_delivery import blobs as openai_blobs
from tests.test_tool_static_delivery import tool_blobs

EXAMPLE = Path(__file__).absolute().parents[1] / 'examples' / 'langgraph-input-guard' / 'input'
LANGGRAPH = {name: (EXAMPLE / name).read_bytes() for name in ('graph.py', 'langgraph.json', 'pyproject.toml', 'fixtures.json')}
ACCEPTED = {'LangGraph': LANGGRAPH, 'OpenAI Agents': openai_blobs(), 'PydanticAI': tool_blobs('pydantic-ai'), 'Google ADK': tool_blobs('google-adk'), 'CrewAI': crewai_blobs()}


def refusal(blobs):
    try: profile.propose(blobs, 1024)
    except Blocked as exc: return str(exc)
    raise AssertionError('admitted')


class IntakeGuidance(unittest.TestCase):
    def test_accepted_inputs_are_unchanged(self):
        for name, blobs in ACCEPTED.items():
            with self.subTest(name=name):
                admission, candidate, diff = profile.propose(blobs, 1024)
                self.assertNotIn('INPUT_GUIDANCE', repr(admission)); self.assertTrue(diff); self.assertEqual(set(candidate), set(blobs))

    def test_missing_and_extra_files_name_the_framework_and_the_fix(self):
        tool = tool_blobs('pydantic-ai')
        for name, blobs, code, expected in (
                ('missing', {k: v for k, v in tool.items() if k != 'fixtures.json'}, 'TOOL_PROFILE_FILES_UNSUPPORTED', 'detected PydanticAI tool (tool.py; dependency pydantic-ai-slim); missing: fixtures.json; required exactly: tool.py, pyproject.toml, fixtures.json. Fix: add fixtures.json'),
                ('readme', dict(tool, **{'README.md': b'# notes'}), 'TOOL_PROFILE_FILES_UNSUPPORTED', 'extra: README.md; required exactly: tool.py, pyproject.toml, fixtures.json. Fix: keep other files (README.md) next to the input folder, not inside it'),
                ('cache', dict(tool, **{'__pycache__/tool.cpython-314.pyc': b'x'}), 'TOOL_PROFILE_FILES_UNSUPPORTED', 'Fix: move __pycache__/tool.cpython-314.pyc out of the input folder'),
                ('gitignore', dict(LANGGRAPH, **{'.gitignore': b'.venv\n'}), 'PROFILE_FILES_UNSUPPORTED', 'detected LangGraph (graph.py, langgraph.json; dependency langgraph); extra: .gitignore'),
                ('crewai', {k: v for k, v in crewai_blobs().items() if k != 'sdk_admission.py'}, 'CREW', 'detected CrewAI Flow (flow.py; dependency crewai); missing: sdk_admission.py'),
                ('adk', dict(tool_blobs('google-adk'), **{'notes.txt': b'x'}), 'TOOL_PROFILE_FILES_UNSUPPORTED', 'detected Google ADK tool (tool.py; dependency google-adk); extra: notes.txt')):
            with self.subTest(name=name):
                text = refusal(blobs); self.assertTrue(text.startswith(code), text)  # the refusal code stays first
                self.assertIn(' — INPUT_GUIDANCE: ', text); self.assertIn(expected, text)
                self.assertEqual(text.count('INPUT_GUIDANCE'), 1, text)  # propose() and detect() are both guided; the guidance is added once

    def test_mixed_frameworks_are_refused_with_one_folder_per_framework(self):
        text = refusal(dict(LANGGRAPH, **{'tool.py': tool_blobs()['tool.py']}))
        self.assertIn('detected more than one framework: LangGraph (graph.py, langgraph.json; dependency langgraph); SDK tool (framework not named)', text)
        self.assertIn('mixed folders are refused, never split or run. Fix: make one folder per framework', text)
        text = refusal(dict(crewai_blobs(), **{'graph.py': LANGGRAPH['graph.py'], 'langgraph.json': LANGGRAPH['langgraph.json']}))
        self.assertIn('LangGraph (graph.py, langgraph.json)', text); self.assertIn('CrewAI Flow (flow.py, sdk_admission.py; dependency crewai)', text)
        both = openai_blobs(); both['pyproject.toml'] = both['pyproject.toml'].replace(b'"openai-agents==0.23.1"', b'"openai-agents==0.23.1","pydantic-ai-slim==2.64.0"')
        text = refusal(both); self.assertTrue(text.startswith('OPENAI_TOOL_VERSION_OR_DEPENDENCIES_UNSUPPORTED'), text)
        self.assertIn('one tool.py with more than one SDK dependency: OpenAI Agents tool (tool.py; dependency openai-agents); PydanticAI tool (tool.py; dependency pydantic-ai-slim)', text)

    def test_incomplete_source_and_empty_folders_keep_their_refusal(self):
        # A folder that also carries an unadmitted file is refused by both profiles; the exact refusal and its guidance stay first.
        text = refusal(dict(LANGGRAPH, **{'graph.py': LANGGRAPH['graph.py'].replace(b'return', b'pass #', 1), 'notes.bin': b'x'}))
        self.assertTrue(text.startswith('PROFILE_FILES_UNSUPPORTED'), text); self.assertIn('sealed-node profile: SEALED_FILES_UNSUPPORTED', text)
        from .profile import exact
        try: exact(dict(LANGGRAPH, **{'graph.py': LANGGRAPH['graph.py'].replace(b'return', b'pass #', 1)}))
        except Blocked as exc: text = intake.explain(LANGGRAPH, exc).args[0]
        else: raise AssertionError('admitted by the exact profile')
        self.assertTrue(text.startswith('PURE_PROFILE_UNSUPPORTED: SINGLE_DICT_RETURN_REQUIRED'), text)
        self.assertIn('detected LangGraph (graph.py, langgraph.json; dependency langgraph) with exactly its files, but the source is outside the admitted shape', text)
        self.assertIn('nothing was run', text)
        text = refusal({}); self.assertIn('no supported framework detected', text); self.assertIn('CrewAI Flow = flow.py, sdk_admission.py, pyproject.toml, fixtures.json', text)
        unnamed = dict(tool_blobs(), **{'pyproject.toml': b'[project]\nname="t"\nversion="0.1.0"\ndependencies=[]\n'})
        self.assertIn('Fix: name exactly one supported SDK in pyproject [project].dependencies', refusal(unnamed))
        alone = refusal({'tool.py': tool_blobs()['tool.py']})  # no pyproject: the SDK is unnamed and two files are missing
        self.assertIn('missing: pyproject.toml, fixtures.json; required exactly: tool.py, pyproject.toml, fixtures.json. Fix: add pyproject.toml, fixtures.json and name exactly one supported SDK', alone)

    def test_refusals_not_about_the_file_list_do_not_tell_the_user_to_move_files(self):
        from .tests_sealed import blobs as sealed_blobs, GRAPH, CLIENT
        text = LANGGRAPH['graph.py']
        cases = [  # (blobs, limit, invisible, refusal code at the start or after the sealed marker, words the fix must name)
            (dict(LANGGRAPH, **{'graph.py': b'# coding: latin-1\n' + text}), 1024, False, 'SOURCE_ENCODING_UNSUPPORTED', 'UTF-8'),
            (sealed_blobs(**{'llm_client.py': b'\xef\xbb\xbf' + CLIENT}), 1024, False, 'SOURCE_ENCODING_UNSUPPORTED', 'UTF-8'),
            (sealed_blobs(**{'llm_client.py': CLIENT + b'# a\x0cb\n'}), 1024, False, 'SOURCE_LINE_BREAK_UNSUPPORTED', 'line'),
            (dict(LANGGRAPH, **{'graph.py': text + b'# a\x0cb\n'}), 1024, False, 'SOURCE_LINE_BREAK_UNSUPPORTED', 'line'),
            (sealed_blobs(**{'graph.py': GRAPH.replace(b'class State', b'len = 3\n\nclass State')}), 1024, False, 'sealed-node profile: SEALED_GUARD_NAME_REBOUND', 'graph.py'),
            (sealed_blobs(**{'graph.py': GRAPH.replace(b'workflow.add_edge(START, "transform")  # entry', b'workflow.add_edge(START, pick())')}), 1024, False, 'sealed-node profile: ', 'graph.py'),
            (sealed_blobs(**{'fixtures.json': b'[{"id":"0","input":{"input":"a\\u200bb"}}]'}), 1024, True, 'FIXTURE_REJECTED_BY_INPUT_RULES', 'fixtures.json'),
            (sealed_blobs(), 0, False, 'INPUT_LIMIT_INVALID', '10000'),
            (LANGGRAPH, 0, False, 'INPUT_LIMIT_INVALID', '10000'),
            (dict(LANGGRAPH, **{'fixtures.json': LANGGRAPH['fixtures.json'].replace(b'RESULT: STRASSE', b'not this')}), 1024, False, 'BASELINE_ORACLE_FAILED', 'expected')]
        for blobs, limit, invisible, code, word in cases:
            with self.subTest(code=code, files=sorted(blobs)):
                with self.assertRaises(Blocked) as caught: profile.propose(blobs, limit, invisible=invisible)
                refused, _, fix = str(caught.exception).partition(' — INPUT_GUIDANCE: ')
                self.assertIn(code, refused); self.assertNotIn('INPUT_GUIDANCE', fix)
                self.assertIn(word, fix); self.assertIn('Fix: ', fix)
                for wrong in ('next to the input folder', 'extra:', 'outside the admitted shape'): self.assertNotIn(wrong, fix)

    def test_sealed_file_refusals_name_what_the_sealed_profile_admits(self):
        from .tests_sealed import blobs as sealed_blobs
        for extra in ('.env', 'a/b/c/d/tool.py', 'json.py'):  # pkg/tool.py is admitted now; four folders deep is not
            with self.subTest(extra=extra):
                text = refusal(sealed_blobs(**{extra: b'x = 1\n'}))
                fix = text.split(' — INPUT_GUIDANCE: ')[1]
                self.assertNotIn('extra: llm_client.py', fix); self.assertNotIn('(llm_client.py', fix)
                if extra != 'json.py': self.assertIn('extra: ' + extra, fix); self.assertIn('keep the helper modules: llm_client.py', fix)

    def test_facilities_and_studio_b_keep_their_own_messages(self):
        exc = Blocked('X')
        self.assertIs(intake.explain({'vendor/declarative_workflow.py': b''}, exc), exc); self.assertIs(intake.explain({'definition.json': b'{}'}, exc), exc)

    def test_a_refused_folder_creates_no_job_and_leaves_the_input_as_it_was(self):
        with tempfile.TemporaryDirectory(prefix='foundry-intake-') as tmp:
            root = Path(tmp); before = dict(LANGGRAPH, **{'tool.py': tool_blobs()['tool.py']}); write_blobs(root / 'input', before)
            engine = Engine(root / 'store')
            try:
                with self.assertRaisesRegex(Blocked, 'INPUT_GUIDANCE: detected more than one framework'): engine.prepare(root / 'input', 1024)
                self.assertEqual(engine.list(), [])
            finally: engine.close()
            self.assertEqual(inventory(root / 'input'), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
