"""Fix guidance for an input folder a profile refused. It never admits anything and runs only after a refusal.

From file names and the pyproject dependency names alone (nothing is imported or executed) it says which framework the
folder points to, which of that profile's exact files are missing or extra, or that the folder mixes frameworks, and how to
fix it. The profile's own refusal code stays first and unchanged, so the refusal itself and every accepted input are as
before; only the explanation is added.
"""
import json
import re
import tomllib
from .dependencies import Blocked

COMMON = ('pyproject.toml', 'fixtures.json')
# framework: (marker files, exact files the profile admits, SDK dependency names, admitted source shape)
FAMILIES = {
    'LangGraph': (('graph.py', 'langgraph.json'), ('graph.py', 'langgraph.json') + COMMON, ('langgraph',),
                  'one StateGraph with a single transform node whose pure callback returns one dict from literals, state["input"], +, upper() and lower(); langgraph.json exactly {"dependencies": ["."], "graphs": {"agent": "./graph.py:graph"}}'),
    'CrewAI Flow': (('flow.py', 'sdk_admission.py'), ('flow.py', 'sdk_admission.py') + COMMON, ('crewai',),
                    'one Flow subclass with one @start method returning a pure expression over self.state["payload"]["input"], the reviewed sdk_admission.py and run(payload); crewai==1.15.30, requires-python >=3.10,<3.14'),
    'raw Python function': (('agent.py',), ('agent.py',) + COMMON, (),
                            'one pure function agent(state) returning one dict; no dependencies'),
    'OpenAI Agents tool': (('tool.py',), ('tool.py',) + COMMON, ('openai-agents',),
                           'one async @function_tool transform(input: str) -> str returning a pure expression, plus the reviewed binding; openai-agents==0.23.1 only'),
    'PydanticAI tool': (('tool.py',), ('tool.py',) + COMMON, ('pydantic-ai', 'pydantic-ai-slim'),
                        'one async transform(state: dict) -> dict returning {"answer": <pure expression>}, plus the reviewed FunctionToolset binding; pydantic-ai-slim==2.64.0 only'),
    'Google ADK tool': (('tool.py',), ('tool.py',) + COMMON, ('google-adk',),
                        'one async transform(state: dict) -> dict returning {"answer": <pure expression>}, plus the reviewed FunctionTool binding; google-adk==2.13.0 only'),
}
TOOLS = ('OpenAI Agents tool', 'PydanticAI tool', 'Google ADK tool')
NOT_INPUT = re.compile(r'(^|/)(__pycache__|\.git|\.venv|venv|node_modules|\.idea|\.vscode|\.pytest_cache|\.mypy_cache)(/|$)|\.pyc$|(^|/)(\.DS_Store|Thumbs\.db|\.gitignore|\.env[^/]*)$')


def dependency_names(blobs):
    try:
        project = tomllib.loads(blobs['pyproject.toml'].decode('utf-8')).get('project')
        deps = project.get('dependencies') if type(project) is dict else None
    except (KeyError, ValueError, UnicodeError, AttributeError): return None
    if type(deps) is not list: return None
    return [re.split(r'[\s<>=!~;\[(@]', d.strip(), maxsplit=1)[0].lower().replace('_', '-') for d in deps if type(d) is str and d.strip()]


def detected(blobs):
    """{framework: evidence} from marker files and SDK dependency names; tool.py alone names the tool frameworks by dependency."""
    deps = dependency_names(blobs) or []
    found = {}
    for name, (markers, _, sdk, _) in FAMILIES.items():
        files = [m for m in markers if m in blobs]
        named = [d for d in deps if d in sdk]
        if name in TOOLS:
            if files and named: found[name] = 'tool.py; dependency ' + ', '.join(named)
            elif named and 'agent.py' in blobs and not any(m in blobs for m in ('graph.py', 'flow.py')): found[name] = 'agent.py; dependency ' + ', '.join(named)
            elif named and not any(m in blobs for m in ('graph.py', 'flow.py', 'agent.py')): found[name] = 'dependency ' + ', '.join(named)
        elif files or named: found[name] = '; '.join(filter(None, (', '.join(files), named and 'dependency ' + ', '.join(named))))
    if 'agent.py' in blobs and len(found) > 1 and any(e.startswith('agent.py; dependency') or (n == 'CrewAI Flow' and 'dependency' in e) for n, e in found.items()):
        found.pop('raw Python function', None)  # an SDK named in pyproject says agent.py is that SDK's agent, not a dependency-free function
    if 'tool.py' in blobs and not any(n in found for n in TOOLS):
        found['SDK tool (framework not named)'] = 'tool.py; pyproject names none of openai-agents, pydantic-ai-slim, google-adk'
    return found


def shapes():
    return '; '.join('%s = %s' % (name, ', '.join(files)) for name, (_, files, _, _) in FAMILIES.items() if name not in TOOLS[1:]).replace(
        'OpenAI Agents tool =', 'SDK tool (OpenAI Agents, PydanticAI or Google ADK, named by its one pyproject dependency) =')


def guidance(blobs):
    found = detected(blobs)
    if not found and 'pyproject.toml' not in blobs and any(k.endswith('.py') for k in blobs):
        sdk = sorted({m for raw in (v for k, v in blobs.items() if k.endswith('.py'))
                      for m in re.findall(rb'^\s*(?:from|import)\s+(crewai|langgraph|agents|pydantic_ai|google\.adk)\b', raw, re.M)})
        sdk = [m for m in sdk if m != b'agents' or not any(k in blobs for k in ('agents.py', 'agents/__init__.py'))]  # a local agents.py is not the OpenAI SDK
        return ('no pyproject.toml%s. Foundry reads the framework and its pinned version from pyproject.toml; requirements.txt and setup.py '
                'are not read. Fix: add pyproject.toml with [project] name, version and dependencies (the framework pinned to the version '
                'Foundry reviewed, e.g. "crewai==<version>"), keep the Python files as they are, and inspect the folder again'
                % ('; the code imports ' + ', '.join(m.decode() for m in sdk) if sdk else ''))
    if not found:
        return ('no supported framework detected (none of graph.py, flow.py, agent.py, tool.py); supported input folders hold exactly: %s. '
                'Fix: put one framework\'s files, and only those, in the folder' % shapes())
    if len(found) > 1 and set(found) <= set(TOOLS) and 'tool.py' in blobs:
        return ('one tool.py with more than one SDK dependency: %s. A tool targets exactly one SDK and is refused, never run, until it does. '
                'Fix: keep only the dependency of the SDK this tool.py binds to (its import and binding say which), or make one folder per SDK'
                % '; '.join('%s (%s)' % item for item in found.items()))
    if len(found) > 1:
        need = '; '.join('%s = %s' % (name, ', '.join(FAMILIES[name][1] if name in FAMILIES else ('tool.py',) + COMMON)) for name in found)
        return ('detected more than one framework: %s. One input folder holds one framework and is reviewed as one package; '
                'mixed folders are refused, never split or run. Fix: make one folder per framework, each with exactly its files (%s), and inspect them separately'
                % ('; '.join('%s (%s)' % item for item in found.items()), need))
    [(name, evidence)] = found.items()
    if 'agent.py' in blobs and name != 'raw Python function':
        return ('detected %s code in agent.py (%s). A whole %s agent is accepted as a sealed SDK agent (pyproject.toml plus its modules); '
                'the exact tool form is: %s. Fix: keep the agent folder as is and remove what the refusal names, or put one such function in %s with %s'
                % (name.removesuffix(' tool'), evidence, name.removesuffix(' tool'), FAMILIES[name][3],
                   ' and '.join(FAMILIES[name][1][:-2]), ', '.join(COMMON)))
    required = FAMILIES[name][1] if name in FAMILIES else ('tool.py',) + COMMON
    missing = [f for f in required if f not in blobs]; extra = sorted(f for f in blobs if f not in required)
    if name not in FAMILIES:  # the files are checked like any tool; the SDK must still be named
        files = '' if not (missing or extra) else '; '.join(filter(None, (missing and 'missing: ' + ', '.join(missing), extra and 'extra: ' + ', '.join(extra[:8])))) + '; required exactly: ' + ', '.join(required)
        return ('detected an SDK tool (%s)%s. Fix: %sname exactly one supported SDK in pyproject [project].dependencies: openai-agents==0.23.1, pydantic-ai-slim==2.64.0 or google-adk==2.13.0'
                % (evidence, '; ' + files if files else '', 'add ' + ', '.join(missing) + ' and ' if missing else ''))
    if missing or extra:
        parts = ['detected %s (%s)' % (name, evidence)]
        if missing: parts.append('missing: ' + ', '.join(missing))
        if extra:
            parts.append('extra: ' + ', '.join(extra[:8]) + (', ...' if len(extra) > 8 else ''))
        fix = []
        if missing: fix.append('add ' + ', '.join(missing))
        not_input = [f for f in extra if NOT_INPUT.search(f)]
        if not_input: fix.append('move %s out of the input folder (caches, VCS, editor and environment files are not part of a package)' % ', '.join(not_input[:4]))
        if len(not_input) < len(extra): fix.append('keep other files (%s) next to the input folder, not inside it' % ', '.join([f for f in extra if f not in not_input][:4]))
        return '%s; required exactly: %s. Fix: %s' % ('; '.join(parts), ', '.join(required), '; '.join(fix))
    return ('detected %s (%s) with exactly its files, but the source is outside the admitted shape: %s. '
            'Fix the construct the refusal names; nothing was run' % (name, evidence, FAMILIES[name][3]))


def explain(blobs, exc):
    """The same refusal with guidance appended; facilities and Studio B inputs keep their own messages."""
    from . import facilities_profile
    if facilities_profile.claims(blobs) or 'definition.json' in blobs: return exc
    # propose() calls detect(); both are guided, so a refusal reaching the outer wrapper already carries its guidance.
    if ' — INPUT_GUIDANCE: ' in str(exc): return exc
    if str(exc) == 'FIXTURE_EXCEEDS_LIMIT':  # the folder is fine; the chosen maximum is below an authored fixture
        try: longest = max(len(c['input']['input']) for c in json.loads(blobs['fixtures.json']))
        except Exception: return Blocked('%s — INPUT_GUIDANCE: an authored fixture input is longer than the maximum input characters you set. '
                                         'Fix: raise the maximum, or shorten that fixture' % exc)
        return Blocked('%s — INPUT_GUIDANCE: the longest authored fixture input is %d characters, more than the maximum input characters you set. '
                       'Fix: set the maximum to %d or more, or shorten that fixture' % (exc, longest, longest))
    try: text = reason(blobs, str(exc)) or guidance(blobs)
    except Exception: return exc  # guidance never replaces the refusal
    return Blocked('%s — INPUT_GUIDANCE: %s' % (exc, text))


SOURCE = 'source text, not the file list: '  # step_guide.FAILURES names this kind of refusal by this text
# refusal code: what to fix. These say nothing about which files the folder holds, so the file-list guidance would mislead.
REASONS = {
    'SOURCE_ENCODING_UNSUPPORTED': SOURCE + 'the named file is not plain UTF-8 to Python, so the reviewed text could differ from the code that runs. '
                                            'Fix: save it as UTF-8 without a BOM and remove any coding declaration other than utf-8',
    'SOURCE_LINE_BREAK_UNSUPPORTED': SOURCE + 'the named file holds a character some tools read as a line end and Python does not. '
                                              'Fix: remove it, or write it as an escape such as \\x0c or \\u2028 inside the string',
    'SOURCE_TOO_COMPLEX': SOURCE + 'an expression is too deep to analyze. Fix: split it into smaller expressions',
    'invalid JSON': 'fixtures.json or langgraph.json is not plain JSON, or holds a number of more than 4300 digits. Fix: save it as valid UTF-8 JSON',
    'SOURCE_SURROGATE_UNSUPPORTED': 'a string escape in the source or fixtures is not a character. Fix: remove the \\ud800-\\udfff escape',
    'CANDIDATE_LAYOUT_UNSUPPORTED': SOURCE + 'the guard needs its own line there. Fix: write each definition line and its return on separate lines without a backslash',
    'FIXTURE_REJECTED_BY_INPUT_RULES': 'an input in fixtures.json conflicts with the selected rule for blank text or invisible/control characters. '
                                       'Fix: review the input contract and fixtures before changing the rule',
    'INPUT_LIMIT_INVALID': 'the maximum input characters must be a whole number. Fix: choose 1 to 10000',
    'PROJECT_IDENTITY_UNSUPPORTED': 'pyproject.toml name and version must be text of 1 to 100 characters. Fix: put both in quotes, e.g. version = "0.1.0"',
    'BASELINE_ORACLE_FAILED': 'an expected value in fixtures.json is not what the source computes. Fix: correct that expected value, or the source',
}


def reason(blobs, refusal):
    """Guidance that follows from the refusal code rather than from the file list, or None."""
    from . import profile, sealed_profile as sealed
    if refusal.split(':')[0] in REASONS: return REASONS[refusal.split(':')[0]]
    if '; SDK entry profile: ' in refusal or refusal.startswith('SDK_'):
        # Both readings refused: the exact form's file-list fix first, then what the sealed SDK agent reading needs.
        exact = guidance(blobs) if '; SDK entry profile: ' in refusal else ''
        return ((exact + '. Read as a whole SDK agent instead, ' if exact else SOURCE + 'the folder was reviewed as an SDK agent: ')
                + 'pyproject.toml plus its Python modules; Foundry adds foundry_entry.py and changes nothing else. '
                'Fix: change what the SDK entry refusal names; when it says the entry is unclear, pick one of the listed starting points '
                '(the app offers them; on the command line pass --entry module:name); nothing was run')
    if not profile.sealed(blobs): return None
    # The sealed profile reviewed this folder: helper modules belong in it, so never advise moving them out.
    helpers = [k for k in sealed.extras(blobs) if sealed.EXTRA.match(k)]
    if not sealed.BASE <= set(blobs) or len(sealed.extras(blobs)) > len(helpers):
        kept = guidance({k: v for k, v in blobs.items() if k not in helpers})
        return kept + ('; keep the helper modules: ' + ', '.join(sorted(helpers)[:8]) if helpers else '')
    return SOURCE + 'the folder was reviewed as LangGraph with sealed nodes (graph.py plus helper modules). Fix: change what the refusal names last; nothing was run'
