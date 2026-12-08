"""Input compatibility (platform_candidate_v014/compat.py and the sealed-profile extensions): what real agent repositories
carry is admitted, kept byte for byte and named; what changes the reviewed shape is still refused. Nothing is run."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from foundry import source_check
from platform_candidate_v014 import compat, profile, security_review, sealed_profile
from platform_candidate_v014.dependencies import Blocked, cores, inventory, tree_digest
from platform_candidate_v014.engine import Engine

LLM = b'''import json
import os
import urllib.request


def chat(system, user):
    request = urllib.request.Request(os.environ["LLM_URL"], data=json.dumps([system, user]).encode())
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())["text"]
'''
FAKE_KEY = b'sk-proj-' + b'Q7vR2mXc9LpT' + b'4wZs8NbK'  # a made-up key, split so secret scanners do not flag the test
GRAPH = b'''from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import StateGraph, START, END
from typing import TypedDict

from llm import chat


class State(TypedDict, total=False):
    input: str
    answer: str


def reply(state):
    return {"answer": chat("Be brief.", state["input"])}


workflow = StateGraph(State)
workflow.add_node("reply", reply)
workflow.add_edge(START, "reply")
workflow.add_edge("reply", END)
graph = workflow.compile(checkpointer=MemorySaver())
'''
PYPROJECT = (b'[project]\nname = "support"\nversion = "1.0.0"\nrequires-python = ">=3.11"\ndescription = "x"\n'
             b'dependencies = ["langgraph>=1.2,<2"]\n\n[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n\n'
             b'[tool.ruff]\nline-length = 110\n')
LANGGRAPH = b'{\n  "dependencies": ["."],\n  "graphs": {"support": "./graph.py:graph"},\n  "env": ".env"\n}\n'
REPO = {'graph.py': GRAPH, 'llm.py': LLM, 'pyproject.toml': PYPROJECT, 'langgraph.json': LANGGRAPH}
NOISE = {'README.md': b'# Support\n', '.gitignore': b'.env\n', '.env.example': b'LLM_URL=\nLLM_API_KEY=\nMODEL=gpt-4.1-mini\n',
         'tests/test_graph.py': b'def test(): pass\n', '.git/HEAD': b'ref: refs/heads/main\n', '__pycache__/graph.cpython-314.pyc': b'\0'}


def write(root, files):
    for name, data in files.items():
        path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
    return root


def code(call, *args):
    try: call(*args)
    except Blocked as exc: return str(exc)
    raise AssertionError('admitted')


class Collect(unittest.TestCase):
    def test_repository_noise_is_left_out_unread_and_listed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = write(Path(temp) / 'repo', dict(REPO, **NOISE))
            blobs, left = compat.collect(root)
            self.assertEqual(sorted(blobs), sorted(REPO))
            self.assertEqual(sorted(left), ['.env.example', '.git/', '.gitignore', 'README.md', '__pycache__/', 'tests/'])
            archive = Path(temp) / 'repo.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                for name, data in dict(REPO, **NOISE).items(): z.writestr(name, data)
            zipped, zleft = compat.collect(archive)
            self.assertEqual(zipped, blobs); self.assertEqual(sorted(zleft), sorted(left))

    def test_secrets_are_still_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = write(Path(temp) / 'a', dict(REPO, **{'.env': b'LLM_API_KEY=sk-live\n'}))
            self.assertIn('SECRET_FILE_IN_INPUT', code(compat.collect, root))
            root = write(Path(temp) / 'b', dict(REPO, **{'.env.example': b'LLM_API_KEY=' + FAKE_KEY + b'\n'}))
            self.assertIn('ENV_EXAMPLE_SECRET_VALUE', code(compat.collect, root))
            root = write(Path(temp) / 'c', dict(REPO, **{'.env.example': b'API_KEY=<your key>\nTOKEN=""\n'}))
            self.assertEqual(sorted(compat.collect(root)[0]), sorted(REPO))
            # Placeholders seen in published agent templates are examples, not secrets.
            examples = (b'SERPER_API_KEY=KEY # https://serper.dev/ (free tier)\nOPENAI_API_KEY=key_here\nTAVILY_API_KEY=....\n'
                        b'GOOGLE_API_KEY=PASTE_YOUR_API_KEY_HERE\nOAUTH_CLIENT_SECRET=<TODO: update-this-value>\n'
                        b'OAUTH_TOKEN_URI=https://oauth2.googleapis.com/token  # note\nCLIENT_SECRET="prod-api-client-secret"\n'
                        b'CREDENTIAL_STORE=auto\nexport GITHUB_TOKEN=\n')
            root = write(Path(temp) / 'e', dict(REPO, **{'.env.example': examples}))
            self.assertEqual(sorted(compat.collect(root)[0]), sorted(REPO))
            for n, real in enumerate((b'API_KEY=real-value', b'API_KEY=sk-live', b'TOKEN_URL=https://api.test/t?token=a1b2c3',
                         b'TOKEN=https://user:pw@host/x', b'API_KEY="' + FAKE_KEY[8:20] + b'" # set', b'PASSWORD=hunter2',
                         b'API_KEY=sk-ant-api03-Here9x' + FAKE_KEY[8:], b'PASSWORD=MySecretPassword', b'SECRET=supersecretpassword',
                         # inputs from an independent review: words, hidden suffixes, secrets in URL paths, '#' inside quotes
                         b'PASSWORD=LavenderMoon', b'PASSWORD=violet-token-moon-river', b'API_KEY=' + FAKE_KEY + b'here',
                         b'TOKEN_URL=https://api.test/t/' + FAKE_KEY, b'PASSWORD="x #N7!qB2$zR9"', b'API_TOKEN=https://api.test/t',
                         b'API_KEY=sk-live-A7b9C2d4E6f8-here', b'TOKEN_URL=https://api.test/t/hunter2',
                         b'TOKEN_URL=https://api.test/t/LavenderMoon', b'API_KEY=<x>' + FAKE_KEY,
                         b'PASSWORD="here\\"N7!qB2$zR9"', b'TOKEN_URL=https://api.test/t/violet-token-moon-river')):
                root = write(Path(temp) / ('r%d' % n), dict(REPO, **{'.env.example': real + b'\n'}))
                self.assertIn('ENV_EXAMPLE_SECRET_VALUE', code(compat.collect, root), real)
            root = write(Path(temp) / 'd', dict(REPO, **{'pkg/.env': b'X=1\n'}))  # below the top level it is a sensitive path
            self.assertRaises(Blocked, compat.collect, root)

    def test_what_a_python_agent_does_not_run_is_set_aside_and_listed(self):
        aside = {'frontend/src/App.tsx': b'x', 'frontend/package.json': b'{}', 'terraform/main.tf': b'x', 'scripts/deploy.py': b'x = 1\n',
                 'static/diagram.png': b'\x89PNG', 'notebook.ipynb': b'{}', 'pkg/README.md': b'# x\n', 'ingest/pyproject.toml': b'[project]\n',
                 'ingest/job.py': b'x = 1\n', '.gcloudignore': b'x\n', 'web/app.py': b'x = 1\n'}
        for zipped in (False, True):
            with self.subTest(zipped=zipped), tempfile.TemporaryDirectory() as temp:
                root = write(Path(temp) / 'repo', dict(REPO, **aside))
                if zipped:
                    archive = Path(temp) / 'repo.zip'
                    with zipfile.ZipFile(archive, 'w') as z:
                        for name, data in dict(REPO, **aside).items(): z.writestr(name, data)
                    root = archive
                blobs, left = compat.collect(root)
                self.assertEqual(sorted(blobs), sorted(REPO) + ['web/app.py'])  # a web/ folder with Python is kept: it may be the agent
                for name in ('frontend/', 'terraform/', 'scripts/', 'static/', 'notebook.ipynb', 'pkg/README.md', 'ingest/', '.gcloudignore'):
                    self.assertIn(name, left)
                self.assertEqual((left['frontend/'], left['terraform/'], left['ingest/']), ('web front end folder, not read', 'infrastructure or deployment folder, not read', 'separate project with its own pyproject.toml, not read'))

    def test_a_set_aside_file_the_agent_names_is_kept_or_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            reads = GRAPH.replace(b'from llm import chat', b'from llm import chat\nMANUAL = "knowledge/manual.pdf"')
            blobs, left = compat.collect(write(Path(temp) / 'a', dict(REPO, **{'graph.py': reads, 'knowledge/manual.pdf': b'%PDF\x00'})))
            self.assertIn('knowledge/manual.pdf', blobs); self.assertNotIn('knowledge/manual.pdf', left)  # kept, sealed as bytes
            runs = GRAPH.replace(b'from llm import chat', b'from llm import chat\nSETUP = "tools/setup.sh"')
            self.assertIn('LEFT_OUT_FILE_USED: graph.py names tools/setup.sh', code(compat.collect, write(Path(temp) / 'b', dict(REPO, **{'graph.py': runs, 'tools/setup.sh': b'x'}))))
            told = b'"""See tools/setup.sh."""\n' + GRAPH + b'# runs tools/setup.sh\n'
            compat.collect(write(Path(temp) / 'c', dict(REPO, **{'graph.py': told, 'tools/setup.sh': b'x'})))  # a docstring or comment only tells
            serves = GRAPH.replace(b'from llm import chat', b'from llm import chat\nUI = "frontend/"')
            _, left = compat.collect(write(Path(temp) / 'd', dict(REPO, **{'graph.py': serves, 'frontend/App.tsx': b'x'})))
            self.assertIn('named by graph.py', left['frontend/'])  # a folder is noted, not refused

    def test_a_file_inside_a_folder_set_aside_is_kept_or_refused_too(self):
        logo = GRAPH.replace(b'from llm import chat', b'from llm import chat\nLOGO = "images/logo.png"')
        files = dict(REPO, **{'graph.py': logo, 'images/logo.png': b'\x89PNG\r\n\x1a\n', 'images/other.png': b'\x89PNG'})
        for zipped in (False, True):
            with self.subTest(zipped=zipped), tempfile.TemporaryDirectory() as temp:
                root = write(Path(temp) / 'repo', files)
                if zipped:
                    root = Path(temp) / 'repo.zip'
                    with zipfile.ZipFile(root, 'w') as z:
                        for name, data in files.items(): z.writestr(name, data)
                blobs, left = compat.collect(root)
                self.assertIn('images/logo.png', blobs); self.assertNotIn('images/other.png', blobs)  # only what the code names
                self.assertIn('kept: images/logo.png', left['images/'])
        with tempfile.TemporaryDirectory() as temp:
            big = dict(files, **{'images/logo.png': b'\x89PNG' + b'0' * (2 * 1024 * 1024)})
            self.assertIn('LEFT_OUT_FILE_TOO_LARGE: the agent\'s code names images/logo.png', code(compat.collect, write(Path(temp) / 'a', big)))
        with tempfile.TemporaryDirectory() as temp:  # a kept settings file names a further file; a picture named like a doc
            reads = GRAPH.replace(b'from llm import chat', b'from llm import chat\nCONFIG = "images/config.json"\nBADGE = "images/README.png"')
            blobs, left = compat.collect(write(Path(temp) / 'a', dict(REPO, **{'graph.py': reads, 'images/config.json': b'{"image": "images/logo.png"}',
                                                                               'images/logo.png': b'\x89PNG', 'images/README.png': b'\x89PNG'})))
            self.assertTrue({'images/config.json', 'images/logo.png', 'images/README.png'} <= set(blobs))
            upper = dict(REPO, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nCONFIG = "images/config.JSON"'),
                                  'images/config.JSON': b'{"image": "images/logo.png"}', 'images/logo.png': b'\x89PNG'})
            self.assertIn('images/logo.png', compat.collect(write(Path(temp) / 'b', upper))[0])  # extensions in any case
        with tempfile.TemporaryDirectory() as temp:
            runs = GRAPH.replace(b'from llm import chat', b'from llm import chat\nRUN = "scripts/run.sh"')
            self.assertIn('LEFT_OUT_FILE_USED: graph.py names scripts/run.sh',
                          code(compat.collect, write(Path(temp) / 'a', dict(REPO, **{'graph.py': runs, 'scripts/run.sh': b'x'}))))
            short = GRAPH.replace(b'from llm import chat', b'from llm import chat\nRUN = "a.sh"')  # a short name is checked too
            self.assertIn('LEFT_OUT_FILE_USED: graph.py names a.sh', code(compat.collect, write(Path(temp) / 'b', dict(REPO, **{'graph.py': short, 'a.sh': b'x'}))))

    def test_nested_test_evaluation_deployment_and_pickle_files_are_left_out(self):
        with tempfile.TemporaryDirectory() as temp:
            files = dict(REPO, **{'helpers/__init__.py': b'', 'helpers/eval/__init__.py': b'', 'helpers/eval/run_eval.py': b'import os\nos.system("x")\n',
                                  'eval/custom_metrics.py': b'import os\n', 'eval/data/case.test.json': b'{}',
                                  'helpers/tests/test_x.py': b'import subprocess\n', 'helpers/deployment/deploy.py': b'import subprocess\n',
                                  'test_graph.py': b'import os\n', 'helpers/conftest.py': b'import os\n', 'trained_agents_data.pkl': b'\x80\x04N.'})
            blobs, left = compat.collect(write(Path(temp) / 'a', files))
            for name in ('eval/', 'helpers/eval/', 'helpers/tests/', 'helpers/deployment/', 'test_graph.py', 'helpers/conftest.py', 'trained_agents_data.pkl'):
                self.assertIn(name, left)
            self.assertFalse([k for k in blobs if 'eval' in k or 'tests' in k or 'deploy' in k or k.endswith(('.pkl', 'conftest.py', 'test_graph.py'))])
            self.assertIn('pickle', left['trained_agents_data.pkl'])
            archive = Path(temp) / 'a.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                for name, data in files.items(): z.writestr(name, data)
            self.assertEqual(sorted(compat.collect(archive)[1]), sorted(left))
            # what the code imports or names may not be left out
            relative = dict(files, **{'helpers/__init__.py': b'from .eval import run_eval\n'})
            self.assertIn('LEFT_OUT_PACKAGE_IMPORTED: helpers/__init__.py imports helpers.eval', code(compat.collect, write(Path(temp) / 'b', relative)))
            dotted = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nfrom helpers.deployment import deploy')})
            self.assertIn('LEFT_OUT_PACKAGE_IMPORTED: graph.py imports helpers.deployment', code(compat.collect, write(Path(temp) / 'c', dotted)))
            for line in (b'mod = __import__("helpers", fromlist=["eval"])', b'from importlib import import_module as load\nmod = load("helpers.eval")',
                         b'import importlib as il\nmod = il.import_module("helpers.tests")', b'imp = __import__\nmod = imp("helpers.deployment")',
                         b'import builtins as bi\nmod = bi.__import__("helpers.eval")', b'import importlib\nmod = importlib.import_module(".eval", "helpers")',
                         b'import importlib\npkg = "helpers"\nmod = importlib.import_module(".tests", package=pkg)', b'mod = __import__("eval", globals(), None, [], 1)',
                         b'mod = __import__("", globals(), None, ["eval"], 1)'):
                dynamic = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\n' + line)})
                self.assertIn('LEFT_OUT_PACKAGE_IMPORTED', code(compat.collect, write(Path(temp) / ('i%d' % hash(line)), dynamic)), line)
            # a data file in a left-out evaluation folder that the code names is kept (sealed); a script it names is refused
            data = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nCASES = "eval/data/case.test.json"')})
            kept_blobs, kept_left = compat.collect(write(Path(temp) / 'e', data))
            self.assertIn('eval/data/case.test.json', kept_blobs); self.assertIn('kept: eval/data/case.test.json', kept_left['eval/'])
            script = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nMETRICS = "eval/custom_metrics.py"')})
            self.assertIn('LEFT_OUT_FILE_USED: graph.py names eval/custom_metrics.py', code(compat.collect, write(Path(temp) / 'f', script)))
            named = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nDATA = "trained_agents_data.pkl"')})
            self.assertIn('LEFT_OUT_FILE_USED: graph.py names trained_agents_data.pkl, a pickle', code(compat.collect, write(Path(temp) / 'd', named)))
            huge = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nmod = __import__("x", level=1000000000000)')})
            self.assertIn('graph.py', compat.collect(write(Path(temp) / 'l', huge))[0])  # a huge level is read, not built into a string
            unrelated = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nimport importlib\nimportlib.import_module(".other", "helpers")')})
            self.assertNotIn('helpers/eval/run_eval.py', compat.collect(write(Path(temp) / 'g', unrelated))[0])
            # a top-level tests/ folder is name-checked the same way: named data kept, a named script refused, an import refused
            top = dict(REPO, **{'tests/__init__.py': b'', 'tests/test_graph.py': b'import os\n', 'tests/cases.json': b'{}', 'tests/helper.py': b'import os\n'})
            top_blobs, top_left = compat.collect(write(Path(temp) / 'h', top))
            self.assertIn('tests/', top_left); self.assertFalse([k for k in top_blobs if k.startswith('tests/')])
            with_data = dict(top, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nCASES = "tests/cases.json"')})
            self.assertEqual([k for k in compat.collect(write(Path(temp) / 'j', with_data))[0] if k.startswith('tests/')], ['tests/cases.json'])
            for extra, why in ((b'HELPER = "tests/helper.py"', 'LEFT_OUT_FILE_USED: graph.py names tests/helper.py'),
                               (b'import tests.test_graph', 'LEFT_OUT_PACKAGE_IMPORTED: graph.py imports tests')):
                used = dict(top, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\n' + extra)})
                self.assertIn(why, code(compat.collect, write(Path(temp) / ('k%d' % hash(extra)), used)))
            # a coverage/lint skip list names test files by glob, which is not a use
            skip = dict(top, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nOMIT = "*/tests/*,*/test_*.py,*/conftest.py"\nSKIP = name == "conftest.py" or name == "test_graph.py"')})
            self.assertFalse([k for k in compat.collect(write(Path(temp) / 'm', skip))[0] if k.startswith('tests/')])
            readme = dict(top, **{'tests/README.py': b'import os\n', 'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nRUN = "README.py"')})
            self.assertIn('LEFT_OUT_FILE_USED: graph.py names tests/README.py', code(compat.collect, write(Path(temp) / 'o', readme)))
            runs = dict(top, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nSUITE = "tests/test_graph.py"')})
            self.assertIn('LEFT_OUT_FILE_USED: graph.py names tests/test_graph.py', code(compat.collect, write(Path(temp) / 'n', runs)))

    def test_refusals_say_what_a_real_repository_misses(self):
        with tempfile.TemporaryDirectory() as temp:
            only_notebook = write(Path(temp) / 'a', {'demo.ipynb': b'{}', 'README.md': b'x'})
            self.assertIn('NOTHING_TO_PACKAGE: everything in the folder', code(compat.collect, only_notebook))
            legacy = write(Path(temp) / 'b', {'main.py': b'from crewai import Crew\nfrom agents import A\n', 'agents.py': b'from crewai import Agent\n',
                                              'requirements.txt': b'crewai\n'})
            from platform_candidate_v014 import intake
            blobs = compat.collect(legacy)[0]
            text = intake.guidance(blobs)
            self.assertIn('no pyproject.toml; the code imports crewai.', text)
            self.assertNotIn('agents,', text)

    def test_a_left_out_package_that_the_code_imports_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            files = dict(REPO, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nfrom tests.support import extra'),
                                  'tests/__init__.py': b'', 'tests/support.py': b'extra = 1\n'})
            self.assertIn('LEFT_OUT_PACKAGE_IMPORTED: graph.py imports tests', code(compat.collect, write(Path(temp) / 'a', files)))
            archive = Path(temp) / 'a.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                for name, data in files.items(): z.writestr(name, data)
            self.assertIn('LEFT_OUT_PACKAGE_IMPORTED', code(compat.collect, archive))
            dynamic = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nimport importlib\nextra = importlib.import_module("tests.support")')})
            self.assertIn('LEFT_OUT_PACKAGE_IMPORTED', code(compat.collect, write(Path(temp) / 'b', dynamic)))
            keyword = dict(files, **{'graph.py': GRAPH.replace(b'from llm import chat', b'from llm import chat\nimport importlib\nextra = importlib.import_module(name="tests.support")')})
            self.assertIn('LEFT_OUT_PACKAGE_IMPORTED', code(compat.collect, write(Path(temp) / 'c', keyword)))
            duplicate = Path(temp) / 'dup.zip'
            with zipfile.ZipFile(duplicate, 'w') as z:
                for name, data in REPO.items(): z.writestr(name, data)
                z.writestr('.env.example', b'API_KEY=real-value\n'); z.writestr('.env.example', b'API_KEY=\n')
            self.assertIn('duplicate/colliding path', code(compat.collect, duplicate))

    def test_example_env_files_are_bounded_and_read_whole(self):
        with tempfile.TemporaryDirectory() as temp:
            hidden = b'#' * 70000 + b'\nAPI_KEY=real-value\n'  # a secret after 64 KiB of comments
            self.assertIn('ENV_EXAMPLE_TOO_LARGE', code(compat.collect, write(Path(temp) / 'a', dict(REPO, **{'.env.example': hidden}))))
            late = b'#\n' * 2000 + b'API_KEY=real-value\n'
            self.assertIn('ENV_EXAMPLE_SECRET_VALUE', code(compat.collect, write(Path(temp) / 'b', dict(REPO, **{'.env.example': late}))))
            archive = Path(temp) / 'bomb.zip'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                for name, data in REPO.items(): z.writestr(name, data)
                z.writestr('.env.example', b'#' * (8 * 1024 * 1024))  # compresses to a few KiB
            self.assertIn('ENV_EXAMPLE_TOO_LARGE', code(compat.collect, archive))

    def test_an_empty_skip_reads_exactly_as_before(self):
        with tempfile.TemporaryDirectory() as temp:
            root = write(Path(temp) / 'repo', REPO)
            self.assertEqual(compat.collect(root), (inventory(root), {}))


class View(unittest.TestCase):
    def test_version_ranges(self):
        for spec, ok in (('>=1.2,<2', True), ('~=1.2.0', True), ('==1.2.*', True), ('>=1.2.14', True), ('!=1.2.13', True),
                         ('>=1.3', False), ('<1.2.14', False), ('~=1.3', False), ('==1.1.*', False), ('>=1.2rc1', None), ('', None),
                         ('>=1,!=1.2.14.0.*', False), ('==1.2.14.0.*', True), ('!=1.2.14.*', False)):
            with self.subTest(spec): self.assertIs(compat.contains(spec, '1.2.14'), ok)

    def test_repository_metadata_is_read_past_and_named_and_kept_byte_for_byte(self):
        admission, candidate, diff = profile.propose(REPO, 500)
        self.assertEqual(admission['profile'], sealed_profile.PROFILE)
        notes = ' | '.join(admission['input_compat'])
        for part in ('build-system, tool', 'description, requires-python', 'reviewed as langgraph==1.2.14', 'graph name "support"', 'env ".env"'):
            self.assertIn(part, notes)
        self.assertEqual({k: v for k, v in candidate.items() if k != 'graph.py'}, {k: v for k, v in REPO.items() if k != 'graph.py'})
        self.assertNotIn('fixtures.json', candidate)
        self.assertEqual(profile.recheck(REPO, candidate, 500)['status'], 'PASS_STATIC_DELIVERY')
        for name in ('pyproject.toml', 'langgraph.json'):  # the candidate may not carry the canonical reading
            seen, _, _ = compat.view(REPO)
            self.assertIn('CANDIDATE_BYTES_CHANGED', code(profile.recheck, REPO, dict(candidate, **{name: seen[name]}), 500))

    def test_the_review_lists_unpinned_dependencies_under_their_own_heading(self):
        from platform_candidate_v014 import review_view
        impact = {'input_compat': {'left_out': {}, 'read_as': ['not pinned: httpx>=0.27', 'pyproject.toml tables kept but not reviewed: tool']}}
        ko = review_view.impact_text(impact, 'ko', False)
        self.assertIn('버전이 고정되지 않은 의존성', ko); self.assertIn('  - httpx>=0.27', ko)
        self.assertIn('다르게 읽은 설정', ko); self.assertNotIn('not pinned:', ko)
        self.assertIn('Dependencies without a fixed version', review_view.impact_text(impact, 'en', False))

    def test_what_changes_the_reviewed_shape_is_still_refused(self):
        def with_project(text): return dict(REPO, **{'pyproject.toml': text})
        self.assertIn('SEALED_DEPENDENCIES_UNSUPPORTED', code(profile.detect, with_project(PYPROJECT.replace(b'>=1.2,<2', b'>=2'))))
        loose = with_project(PYPROJECT.replace(b'"langgraph>=1.2,<2"', b'"langgraph==1.2.14", "httpx>=0.27", "rich"'))
        profile.detect(loose)  # a plain range or a bare name is admitted and listed as not pinned
        self.assertEqual([n for n in compat.view(loose)[1] if n.startswith(compat.UNPINNED)], ['not pinned: httpx>=0.27', 'not pinned: rich'])
        for odd in (b'"httpx>=0.27; python_version<\'3.12\'"', b'"httpx @ https://example.test/httpx.whl"', b'"httpx>=0.27,<0.28,===1"'):
            with self.subTest(odd=odd):
                self.assertIn('SEALED_DEPENDENCIES_UNSUPPORTED', code(profile.detect, with_project(PYPROJECT.replace(b'"langgraph>=1.2,<2"', b'"langgraph==1.2.14", ' + odd))))
        self.assertIn('PROJECT_FIELDS_UNSUPPORTED', code(profile.detect, with_project(PYPROJECT.replace(b'description = "x"', b'dynamic = ["readme"]'))))
        self.assertIn('CONFIG_UNSUPPORTED', code(profile.detect, dict(REPO, **{'langgraph.json': LANGGRAPH.replace(b'./graph.py:graph', b'./graph.py:make_graph')})))
        self.assertIn('CONFIG_UNSUPPORTED', code(profile.detect, dict(REPO, **{'langgraph.json': LANGGRAPH.replace(b'"env"', b'"http"')})))


class SealedShapes(unittest.TestCase):
    def test_compile_options(self):
        admitted = profile.detect(REPO)
        self.assertIn('compile option checkpointer=MemorySaver() (update_state can skip the input guard)', admitted['sealed']['module_findings'])
        rebound = GRAPH.replace(b'workflow = StateGraph(State)', b'MemorySaver = dict\n\nworkflow = StateGraph(State)')  # no longer LangGraph's
        self.assertIn('SEALED_GRAPH_WIRING_UNSUPPORTED', code(profile.detect, dict(REPO, **{'graph.py': rebound})))
        captured = GRAPH.replace(b'workflow = StateGraph(State)', b'match chat:\n    case MemorySaver:\n        pass\n\nworkflow = StateGraph(State)')
        self.assertIn('SEALED_GRAPH_WIRING_UNSUPPORTED', code(profile.detect, dict(REPO, **{'graph.py': captured})))  # case x rebinds x
        for fine in (b'workflow.compile(checkpointer=MemorySaver(), interrupt_before=["reply"], debug=False, name="support")',
                     b'workflow.compile(checkpointer=MemorySaver(serde=None))'):
            with self.subTest(fine): profile.detect(dict(REPO, **{'graph.py': GRAPH.replace(b'workflow.compile(checkpointer=MemorySaver())', fine)}))
        for wrong in (b'workflow.compile(MemorySaver())', b'workflow.compile(checkpointer=MemorySaver(), retry=1)',
                      b'workflow.compile(checkpointer=workflow)', b'workflow.compile(**{"checkpointer": MemorySaver()})',
                      b'workflow.compile(name=(locals()["workflow"].add_edge(START, "reply"), "x")[1])',
                      b'workflow.compile(checkpointer=globals()["MemorySaver"]())', b'workflow.compile(checkpointer=(lambda: None)())',
                      b'workflow.compile(checkpointer=make().saver)', b'workflow.compile(interrupt_before=[x for x in "ab"])',
                      b'workflow.compile(checkpointer=chat())', b'workflow.compile(checkpointer=saver)', b'workflow.compile(checkpointer=os.getenv("X"))'):
            with self.subTest(wrong):
                self.assertIn('SEALED_GRAPH_WIRING_UNSUPPORTED', code(profile.detect, dict(REPO, **{'graph.py': GRAPH.replace(b'workflow.compile(checkpointer=MemorySaver())', wrong)})))

    def messages(self, state):
        graph = GRAPH.replace(b'from langgraph.graph import StateGraph, START, END', b'from langgraph.graph import StateGraph, START, END, MessagesState\nfrom langgraph.graph.message import add_messages\nfrom typing import Annotated')
        graph = graph.replace(b'class State(TypedDict, total=False):\n    input: str\n    answer: str\n', state)
        # Exact metadata, so a proposal patched in below is compared in the same bytes the profile sees.
        return dict(REPO, **{'graph.py': graph.replace(b'chat("Be brief.", state["input"])', b'chat("Be brief.", state["messages"][-1].content)'),
                             'pyproject.toml': b'[project]\nname="s"\nversion="1"\ndependencies=["langgraph==1.2.14"]\n',
                             'langgraph.json': b'{"dependencies":["."],"graphs":{"agent":"./graph.py:graph"}}'})

    def test_message_state_gets_the_message_guard(self):
        for state in (b'class State(MessagesState):\n    citations: list\n', b'class State(TypedDict):\n    messages: Annotated[list, add_messages]\n'):
            with self.subTest(state):
                blobs = self.messages(state)
                admission, candidate, diff = profile.propose(blobs, 300)
                self.assertEqual(admission['sealed']['input_mode'], 'messages')
                self.assertIn(sealed_profile.messages_guard(300).strip(), candidate['graph.py'].decode())
                self.assertEqual(profile.recheck(blobs, candidate, 300)['status'], 'PASS_STATIC_DELIVERY')
                # The plain input guard in its place is refused by the independent proof.
                wrong = dict(candidate, **{'graph.py': candidate['graph.py'].decode().replace(sealed_profile.messages_guard(300), profile.guard(300)).encode()})
                with patch.object(sealed_profile, 'propose', return_value=(admission, wrong, diff)):
                    self.assertIn('SEALED_STRUCTURE_CHANGED', code(profile.recheck, blobs, wrong, 300))

    def test_message_guard_behavior(self):
        namespace = {}; exec(sealed_profile.messages_guard(5), namespace); guard = namespace['foundry_input_guard']  # Foundry's own text
        message = lambda kind, content: type('M', (), {'type': kind, 'content': content})()
        def passes(state):
            try: guard(state); return True
            except ValueError: return False
        self.assertTrue(passes({'messages': [message('human', 'hi'), message('ai', 'x' * 99)]}))
        self.assertTrue(passes({'messages': [{'role': 'user', 'content': 'hi'}]}))
        for state in ({}, {'messages': []}, {'messages': 'hi'}, {'messages': [message('human', 'x' * 6)]},
                      {'messages': [message('human', [{'type': 'text', 'text': 'hi'}])]}, {'messages': [message('human', 'x' * 6), message('human', 'ok')]}):
            with self.subTest(state): self.assertFalse(passes(state))

    def test_message_fixtures_and_unclear_state(self):
        blobs = self.messages(b'class State(MessagesState):\n    pass\n')
        fixtures = json.dumps([{'input': {'messages': [{'role': 'user', 'content': 'x' * 301}]}}]).encode()
        self.assertIn('FIXTURE_EXCEEDS_LIMIT', code(profile.propose, dict(blobs, **{'fixtures.json': fixtures}), 300))
        both = self.messages(b'class State(MessagesState):\n    input: str\n')  # input next to messages: which one to guard is unclear
        self.assertIn('SEALED_STATE_UNSUPPORTED', code(profile.detect, both))


class DataFlow(unittest.TestCase):
    def test_notes_need_approval_and_never_block(self):
        with tempfile.TemporaryDirectory() as temp:
            root = write(Path(temp), {'db.py': b'import sqlite3\nQ = "SELECT 1"\ndef a(c, sql):\n    c.execute(sql)\n    c.execute(Q)\n    c.execute("SELECT ?", (1,))\n',
                                      'net.py': b'import urllib.request\nBASE = "https://api.example.com/"\ndef f(url, r):\n    urllib.request.Request(url)\n'
                                                b'    urllib.request.Request(BASE + "v1")\n    urllib.request.Request("https://api.example.com/x" + url)\n    urllib.request.urlopen(r)\n'
                                                b'def g(url):\n    req = urllib.request.Request("https://api.example.com/y")\n    urllib.request.urlopen(req)\n    urllib.request.urlopen(url)\n'
                                                b'def h(url):\n    q = urllib.request.Request("https://api.example.com/z")\n    q = url\n    urllib.request.urlopen(q)\n'})
            notes = source_check.data_flow(root)
            self.assertEqual([(n['path'], n['line'], n['title']) for n in notes],
                             [('db.py', 4, 'SQL text that is not fixed in the source'), ('net.py', 4, 'Network address decided at run time'),
                              ('net.py', 7, 'Network address decided at run time'), ('net.py', 11, 'Network address decided at run time'),
                              ('net.py', 15, 'Network address decided at run time')])
            shield = {'status': 'observed', 'version': '0.3.2', 'raw': {'status': 'PASS', 'findings': []}, 'source_check': [], 'data_flow': notes}
            result = security_review.review(shield, sealed_profile.PROFILE)
            self.assertEqual(result['status'], 'REVIEWED'); self.assertEqual(result['counts']['NEEDS_APPROVAL'], 5)
            self.assertIn('db.py 줄 4', security_review.text(result, 'ko'))
            # A Request spelled like urllib's but defined locally, or a rebound urllib, proves nothing.
            fake = write(Path(temp) / 'fake', {'a.py': b'def Request(u):\n    return u\ndef f(url):\n    r = Request("x")\n    urlopen(r)\n',
                                               'b.py': b'import urllib.request\nurllib = object()\ndef f():\n    r = urllib.request.Request("x")\n    urllib.request.urlopen(r)\n',
                                               'c.py': b'from urllib.request import Request, urlopen\ndef f():\n    r = Request("https://api.example.com/x")\n    urlopen(r)\n'})
            self.assertEqual([(n['path'], n['line']) for n in source_check.data_flow(fake)], [('a.py', 5), ('b.py', 5)])
            # A review recorded before the notes existed re-derives unchanged.
            self.assertEqual(security_review.review(dict(shield, data_flow=[]), sealed_profile.PROFILE)['counts']['NEEDS_APPROVAL'], 0)
            self.assertIn('SOURCE_CHECK_MALFORMED', code(security_review.review, dict(shield, data_flow=[dict(notes[0], title='other')]), sealed_profile.PROFILE))


class Guidance(unittest.TestCase):
    def test_a_whole_sdk_agent_in_agent_py_is_named_as_that_sdk(self):
        for dependency, name in (('openai-agents==0.23.1', 'OpenAI Agents'), ('pydantic-ai-slim==2.64.0', 'PydanticAI'), ('google-adk==2.13.0', 'Google ADK')):
            with self.subTest(name):
                text = code(profile.detect, {'agent.py': b'from x import Agent\n', 'pyproject.toml': ('[project]\nname="a"\nversion="1"\ndependencies=["%s"]\n' % dependency).encode()})
                self.assertIn('detected %s code in agent.py' % name, text); self.assertNotIn('raw Python function', text)


class Engine_(unittest.TestCase):
    def test_a_repository_folder_goes_from_inspect_to_export_with_its_original_metadata(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            root = Path(temp); source = write(root / 'repo', dict(REPO, **NOISE)); before = tree_digest(inventory(source, skip=frozenset(('.git', '__pycache__'))))
            engine = Engine(root / 'ws')
            try:
                row = engine.prepare(source, 500)
                compat_impact = row['payload']['impact']['input_compat']
                self.assertEqual(sorted(compat_impact['left_out']), ['.env.example', '.git/', '.gitignore', 'README.md', '__pycache__/', 'tests/'])
                self.assertIn('reviewed as langgraph==1.2.14', ' '.join(compat_impact['read_as']))
                engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], engine.review(row['id'])['token'])
                engine.apply(row['id']); engine.verify(row['id']); engine.export(row['id'], root / 'out')
                exported = inventory(root / 'out')
                self.assertEqual(exported['original/pyproject.toml'], PYPROJECT); self.assertEqual(exported['source/pyproject.toml'], PYPROJECT)
                self.assertEqual(exported['source/langgraph.json'], LANGGRAPH)
                packaged = sorted(n.split('/', 1)[1] for n in exported if n.startswith(('original/', 'source/')))
                self.assertEqual(sorted(set(packaged)), sorted(REPO))  # the left-out files are in neither copy
            finally: engine.close()
            self.assertEqual(tree_digest(inventory(source, skip=frozenset(('.git', '__pycache__')))), before)


if __name__ == '__main__':
    unittest.main()
