"""SDK agent folders (OpenAI Agents, PydanticAI, Google ADK, CrewAI, or a plain function that calls a model): seal every
file, add one Foundry entry that checks the input, prove nothing else changed.

Selected only after the existing exact profiles refuse a folder that has no graph.py, langgraph.json or flow.py. Uploaded
Python is never imported or executed. What this profile proves:
  - every original file is byte for byte unchanged and one file, foundry_entry.py, is added;
  - foundry_entry.py is exactly the reviewed text for the entry the review named (module, name, kind, limit);
  - that entry is one module-level binding of the reviewed kind in the original folder.
For OpenAI Agents it also reads the agent graph (agents, tools, handoffs, guardrails, where Runner starts them) and where
each function tool's model-chosen parameters go (agent_graph_openai); the model call itself stays sealed. It does not
predict the agent's output, bound model or tool calls, or run anything. The guard holds for callers
that come in through foundry_entry.run / run_sync; code that imports the agent module directly skips it.
"""
import ast
import difflib
import hashlib
import re
import sys
import tomllib
import unicodedata
from .dependencies import Blocked, json_bytes
from . import input_rules, sealed_wiring as wiring, sealed_profile as sealed
from . import sdk_entry_shapes as shapes, sdk_entry_template as template, sdk_entry_langgraph as langgraph, agent_graph_openai

PROFILE = 'sdk-agent-sealed-entry-static-v1-candidate'
PLATFORM = 'Python SDK agent (sealed, Foundry entry)'
PLAN_SCHEMA = 'foundry-sdk-agent-entry-plan/1'
PACKAGE_SCHEMA = 'foundry-independent-sdk-agent-entry-source/1'
FILES = frozenset(('pyproject.toml',))
PIN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}(\[[A-Za-z0-9_,.-]{1,80}\])?==[A-Za-z0-9][A-Za-z0-9_.+!-]{0,40}$')
OTHER_MARKERS = ('graph.py', 'flow.py', 'definition.json', 'sdk_admission.py')  # a langgraph.json without graph.py is a LangGraph src/ layout
# Like the sealed LangGraph files, but up to five folders deep: `crewai create flow` puts crews at src/<pkg>/crews/<crew>/config/.
EXTRA = re.compile(r'^(?:[a-z_][a-z0-9_]{0,40}/){0,5}[A-Za-z_][A-Za-z0-9_]{0,40}\.py$')  # CrewAI tools are often camelCase
DATA_EXT = r'(json|jsonl|ya?ml|txt|jinja2?|j2|prompt|tmpl|md|csv|html?|svg|sql)'
# Pictures and PDFs the agent's code names (compat keeps only those): sealed byte for byte, never decoded or inspected.
BINARY = re.compile(r'^(?:[a-z_][a-z0-9_-]{0,40}/){0,5}[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}\.(pdf|png|jpe?g|gif|webp|ico|bmp|parquet|sqlite3?)$', re.I)
DATA = re.compile(r'^(?:[a-z_][a-z0-9_-]{0,40}/){0,5}[A-Za-z0-9_][A-Za-z0-9_.-]{0,60}\.' + DATA_EXT + '$')
SDK_NAMES = sealed.SDK_NAMES | {'openai', 'anthropic', 'litellm', 'httpx'}
MAX_EXTRA, MAX_DEPS, MAX_BINARY = 100, 60, 2 * 1024 * 1024  # an ADK sample carries ~50 modules and ~30 dependencies
# The import name each agent SDK takes: a module of that name is a clash only when the folder uses that SDK (a CrewAI
# project may well have agents.py).
FRAMEWORK_NAMES = {'openai-agents': {'agents'}, 'pydantic-ai': {'pydantic_ai'}, 'google-adk': {'google'}, 'crewai': {'crewai'}}
need = shapes.need


def claims(blobs):
    from . import facilities_profile
    return (type(blobs) is dict and 'pyproject.toml' in blobs and not facilities_profile.claims(blobs)
            and not any(m in blobs for m in OTHER_MARKERS) and any(k.endswith('.py') for k in blobs))


def project(blobs):
    try: meta = tomllib.loads(blobs['pyproject.toml'].decode('utf-8'))
    except (ValueError, UnicodeError, RecursionError): raise Blocked('PROJECT_PARSE_FAILED') from None
    need(set(meta) == {'project'} and type(meta['project']) is dict and set(meta['project']) == {'name', 'version', 'dependencies'},
         'PROJECT_FIELDS_UNSUPPORTED')
    from .profile import identity
    identity(meta['project'])
    deps = meta['project']['dependencies']
    need(type(deps) is list and len(deps) <= MAX_DEPS and all(type(d) is str for d in deps) and len(set(deps)) == len(deps),
         'SDK_DEPENDENCIES_UNSUPPORTED: dependencies must be a list of at most %d different strings' % MAX_DEPS)
    sealed.plain_requirements(deps, 'SDK_DEPENDENCIES_UNSUPPORTED')
    return deps


def framework_of(deps, graph_config=False):
    """(framework key or None, version): the one agent SDK the folder names, pinned at the version Foundry reviewed.
    LangGraph counts only with a langgraph.json: elsewhere it is a library the agent uses."""
    from .compat import reviewed_versions
    reviewed = reviewed_versions()
    named = []
    for key, (dists, _, _, _) in shapes.FRAMEWORKS.items():
        if key == 'langgraph' and not graph_config: continue
        for d in deps:
            name = re.split(r'[\[=<>!~ ]', d, maxsplit=1)[0].lower().replace('_', '-')
            if name in dists: named.append((key, name, d.rsplit('==', 1)[1] if PIN.match(d) else None))
    need(len({k for k, _, _ in named}) <= 1, 'SDK_FRAMEWORKS_MIXED: one folder names one agent SDK: ' + ', '.join(sorted({n for _, n, _ in named})))
    need(named or not graph_config, 'SDK_DEPENDENCIES_UNSUPPORTED: langgraph.json is here but pyproject.toml does not depend on langgraph')
    if not named: return None, '1'
    key, name, version = named[0]
    need(reviewed.get(name) == version, 'SDK_VERSION_UNSUPPORTED: Foundry reviewed %s==%s; this folder asks for %s. Change that '
         'dependency to %s==%s (or a range that includes it)' % (name, reviewed.get(name), next(d for d in deps if re.split(r'[\[=<>!~ ]', d, maxsplit=1)[0].lower().replace('_', '-') == name), name, reviewed.get(name)))
    return key, version


def parsed(blobs):
    """{path: AST} of every .py file, after the file-list, size and text checks."""
    extra = {k: v for k, v in blobs.items() if k not in ('pyproject.toml', 'fixtures.json')}
    odd = sorted(k for k in extra if not (EXTRA.fullmatch(k) or DATA.fullmatch(k) or BINARY.fullmatch(k)))
    need(not odd, 'SDK_FILES_UNSUPPORTED: %s%s cannot be sealed. %sFoundry keeps Python modules (up to five folders deep, folder '
         'names in lower case), UTF-8 text data (.json, .yaml, .txt, .md, .csv, .html, .sql, .jinja, .prompt) and pictures, PDFs or data tables the code names'
         % (', '.join(odd[:5]), ' and %d more' % (len(odd) - 5) if len(odd) > 5 else '',
            'A .pkl file is a pickle, which runs code when it is loaded; remove it (CrewAI writes it with `crewai train`). ' if any(k.endswith('.pkl') for k in odd) else ''))
    need(1 <= len(extra) <= MAX_EXTRA, 'SDK_FILES_UNSUPPORTED: %d files besides pyproject.toml; at most %d' % (len(extra), MAX_EXTRA))
    big = sorted(k for k, v in blobs.items() if type(v) is not bytes or len(v) > (MAX_BINARY if BINARY.fullmatch(k) else sealed.MAX_FILE))
    need(not big, 'SOURCE_BUDGET: %s is over %d KiB (pictures and PDFs: %d MiB)' % (big[0] if big else '', sealed.MAX_FILE // 1024, MAX_BINARY // 1048576))
    need(shapes.ENTRY_FILE not in blobs, 'SDK_ENTRY_RESERVED: foundry_entry.py is the file Foundry adds')
    from .profile import utf8_source
    utf8_source(blobs)  # Python must read every module as the same UTF-8 text analyzed here (no coding declaration)
    modules = {}
    try:
        for name, raw in extra.items():
            if BINARY.fullmatch(name): continue  # sealed as bytes, never decoded
            text = raw.decode('utf-8')
            if name.endswith('.py'): modules[name] = ast.parse(text)
            elif '\x00' in text: raise ValueError('NUL in a text data file')
    except (ValueError, SyntaxError, UnicodeError, RecursionError): raise Blocked('SOURCE_PARSE_FAILED') from None
    need(not any(r in unicodedata.normalize('NFKC', raw.decode('utf-8')) for name, raw in extra.items() if not BINARY.fullmatch(name) for r in shapes.RESERVED),
         'SDK_ENTRY_RESERVED: names starting foundry_entry, foundry_input_guard or _foundry_ are reserved')
    return extra, modules


def facts_of(blobs, entry=None):
    """Everything foundry_entry.py depends on, read from the original folder."""
    deps = project(blobs)
    framework, version = framework_of(deps, 'langgraph.json' in blobs)
    extra, modules = parsed(blobs)
    names = [shapes.module_name(k)[0] for k in modules]
    clash = sorted({n for n in names if names.count(n) > 1})
    need(not clash, 'SDK_FILES_UNSUPPORTED: two files import as the same module: ' + ', '.join(clash))
    plain = {shapes.module_name(k)[0] for k in modules if not k.endswith('/__init__.py')}
    masked = sorted(n for n in plain if any(m.startswith(n + '.') for m in names))
    need(not masked, 'SDK_FILES_UNSUPPORTED: a module file and a package folder share the name: ' + ', '.join(masked))
    tops = {n.split('.')[0] for n in names} | {k.split('/')[0] for k in extra if '/' in k and not k.startswith('src/')} | {k.split('/')[1] for k in extra if k.startswith('src/') and k.count('/') > 1}
    shadowing = sorted(k for k in tops if k.lower() in {n.lower() for n in sys.stdlib_module_names} | SDK_NAMES | FRAMEWORK_NAMES.get(framework, set()) | {sealed.dist(d) for d in deps})
    need(not shadowing, 'SDK_FILES_UNSUPPORTED: module name shadows a standard-library or dependency module: ' + ', '.join(shadowing))
    found = langgraph.candidates(blobs, modules) if framework == 'langgraph' else shapes.candidates(modules, framework)
    chosen = dict(shapes.choose(found, framework, entry))
    flow = shapes.flow_running(modules, chosen['name'], chosen['module']) if framework == 'crewai' and entry is None and chosen['kind'] == 'crewbase' else None
    need(flow is None, 'SDK_ENTRY_UNCLEAR: %s is one step of the Flow %s (%s); the Flow is the agent here, with its own state and inputs, '
         'and a crew taken out of it is not. Add a function that takes the text and starts the Flow, e.g. def run(topic: str), and '
         'name it with --entry, or name the crew with --entry to deliver only that crew' % ((chosen['name'], flow[1], flow[0]) if flow else ('', '', '')))
    graph_context = False
    if framework == 'langgraph': chosen['kind'], graph_keys, graph_context = langgraph.facts(modules, chosen['path'], chosen['name'])
    need(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,60}', chosen['name']) and all(re.fullmatch(r'[a-z_][a-z0-9_]*', p) for p in chosen['module'].split('.')),
         'SDK_ENTRY_UNSUPPORTED: the entry name and module path must be plain ASCII identifiers')
    keys = (shapes.crew_inputs(modules, extra, chosen) if chosen['kind'] in ('object', 'crewbase') and framework == 'crewai' else
            graph_keys if framework == 'langgraph' else None)
    need(keys is None or 1 <= len(keys) <= 10, 'SDK_ENTRY_INPUTS_UNSUPPORTED: this crew fills no {placeholder} from its inputs, so no input '
         'reaches it; add one such as {topic} to a task description, or name a one-argument function with --entry')
    return {'framework': framework, 'version': version, 'module': chosen['module'], 'name': chosen['name'], 'kind': chosen['kind'],
            'src': chosen['src'], 'async': chosen['async'], 'keys': keys, 'context': graph_context, 'path': chosen['path'], 'line': chosen['line'],
            'dependencies': deps}, extra, modules


def fixtures_of(blobs, keys):
    if 'fixtures.json' not in blobs: return []
    cases = json_bytes(blobs['fixtures.json'])
    shape = (lambda i: set(i) == {'input'} and type(i['input']) is str) if not keys else (lambda i: set(i) == set(keys) and all(type(v) is str for v in i.values()))
    need(type(cases) is list and 1 <= len(cases) <= 100 and all(type(c) is dict and set(c) <= {'id', 'input', 'expected'} and type(c.get('input')) is dict and shape(c['input']) for c in cases),
         'SDK_FIXTURES_UNSUPPORTED: a list of {"input": %s} cases; expected values are not evaluated'
         % ('{"input": "<text>"}' if not keys else '{' + ', '.join('"%s": "<text>"' % k for k in keys) + '}'))
    return [{'input': {'input': v}} for c in cases for v in c['input'].values()]


def report_of(facts, extra):
    """The sealed report in the shape the review screen and export already show: every file is a sealed part."""
    label = '%s:%s' % (facts['module'], facts['name'])
    return {'entry': label, 'entry_kind': facts['kind'], 'entry_file': facts['path'], 'entry_line': facts['line'], 'framework': facts['framework'],
            'input_mode': 'keys' if facts['keys'] else 'input', 'input_keys': facts['keys'], 'dependencies': facts['dependencies'],
            'nodes': {}, 'edges': [], 'functions': [], 'module_findings': [], 'module_code': False, 'sealed_count': 0,
            'extra_modules': {name: {'sha256': hashlib.sha256(raw).hexdigest(),
                                     'findings': wiring.findings(ast.parse(raw.decode('utf-8'))) if name.endswith('.py') else ['binary file the code names, not inspected'] if BINARY.fullmatch(name) else ['text data file'],
                                     'behavior': 'NOT_INSPECTED'} for name, raw in sorted(extra.items())}}


def detect(blobs, entry=None):
    need(claims(blobs), 'SDK_FILES_UNSUPPORTED')
    facts, extra, modules = facts_of(blobs, entry)
    cases = fixtures_of(blobs, facts['keys'])
    platform = shapes.FRAMEWORKS[facts['framework']][3] if facts['framework'] else 'Python function'
    return {'profile': PROFILE, 'platform': platform, 'version': facts['version'], 'source_imported_or_executed': False,
            'sealed': report_of(facts, extra), 'entry_facts': {k: facts[k] for k in ('framework', 'module', 'name', 'kind', 'src', 'async', 'keys', 'context')},
            'fixture_review': {'status': 'SEALED_NOT_EVALUATED', 'cases': len(cases), 'oracle': 'inputs only; the agent output is not predicted',
                               'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN', 'approval_granted': False, 'production_apply': False},
            **({'agent_graph': agent_graph_openai.extract(modules)} if facts['framework'] == 'openai-agents' else {}),
            'analysis': {'input_boundary': 'MISSING_INPUT_TYPE_AND_LENGTH_GUARD', 'applicable_change': 'add foundry_entry.py that checks the input before calling the entry',
                         'effects': ('the agent graph and where tool inputs go are read from the source; the model call and behavior are NOT_INSPECTED'
                                     if facts['framework'] == 'openai-agents' else 'every original file is NOT_INSPECTED') + '; findings are a keyword inventory, not a verdict',
                         'native_sdk_execution': 'NOT_RUN', 'runtime_allowed': False}}


def validate_turns(facts, max_turns):
    need(type(max_turns) is int and 1 <= max_turns <= 10, 'MAX_TURNS_INVALID')
    need(facts.get('framework') == 'openai-agents' and facts.get('kind') == 'object', 'MAX_TURNS_UNSUPPORTED_PROFILE')


def propose(blobs, limit, invisible=False, entry=None, output_limit=None, max_turns=None, agent_policy=None):
    from .profile import guard
    guard(limit, invisible)  # the limit is validated first, as in every profile
    admission = detect(blobs, entry)
    cases = fixtures_of(blobs, admission['entry_facts']['keys'])
    need(all(len(c['input']['input']) <= limit for c in cases), 'FIXTURE_EXCEEDS_LIMIT')
    input_rules.check_fixtures(cases, invisible)
    if output_limit is not None:
        need(admission['entry_facts']['kind'] != 'graph_keys', 'OUTPUT_GUARD_STRUCTURED_GRAPH_UNSUPPORTED')
    if max_turns is not None:
        validate_turns(admission['entry_facts'], max_turns)
    if agent_policy is not None:
        from .agent_policy import check
        agent_policy = check(admission, agent_policy)
    text = template.render(admission['entry_facts'], limit, invisible, output_limit, max_turns, agent_policy)
    input_rules.parses(text)
    candidate = dict(blobs, **{shapes.ENTRY_FILE: text.encode('utf-8')})
    diff = ''.join(difflib.unified_diff([], text.splitlines(True), fromfile='/dev/null', tofile='candidate/' + shapes.ENTRY_FILE))
    return admission, candidate, diff


def read_entry(tree):
    """The facts written in a foundry_entry.py, read back from its AST alone (the proof does not reuse the proposal)."""
    body = tree.body
    try:
        imp = next(s for s in body if isinstance(s, ast.ImportFrom) and [a.asname for a in s.names] == ['_foundry_target'])
        path = [s for s in body if isinstance(s, ast.Expr) and ast.unparse(s.value).startswith('_foundry_sys.path.insert(')]
        keys = next((s.value for s in body if isinstance(s, ast.Assign) and ast.unparse(s.targets[0]) == 'KEYS'), None)
        limit = next(s.value.value for s in body if isinstance(s, ast.Assign) and ast.unparse(s.targets[0]) == 'LIMIT' and isinstance(s.value, ast.Constant))
        need(imp.level == 0 and len(imp.names) == 1 and len(path) == 1 and (keys is None or isinstance(keys, ast.Tuple)), 'SDK_ENTRY_STRUCTURE_CHANGED: entry file')
        src = ast.unparse(path[0].value.args[1]).endswith("/ 'src')") if len(path[0].value.args) == 2 else None
        keys = None if keys is None else [ast.literal_eval(e) for e in keys.elts]
    except (StopIteration, AttributeError, IndexError, ValueError, TypeError, SyntaxError):
        raise Blocked('SDK_ENTRY_STRUCTURE_CHANGED: entry file') from None
    return {'module': imp.module, 'name': imp.names[0].name, 'src': src, 'keys': keys, 'limit': limit}


def prove(before, after, limit, invisible, entry=None, output_limit=None, max_turns=None, agent_policy=None):
    """Independent of propose(): the added file is the reviewed text for an entry that exists in the original."""
    added = set(after) - set(before)
    try: tree = ast.parse(after[shapes.ENTRY_FILE].decode('utf-8')) if shapes.ENTRY_FILE in after else None
    except (ValueError, SyntaxError, UnicodeError, RecursionError): raise Blocked('SDK_ENTRY_STRUCTURE_CHANGED: entry file') from None
    written = read_entry(tree) if tree is not None else None
    facts, _, modules = facts_of(before, entry)  # the entry and its kind are read from the original again
    path = next((p for p in modules if shapes.module_name(p)[0] == (written or {}).get('module')), None)
    bound = shapes.top_bindings(modules[path]) if path else {}
    checks = {'only_entry_file_added': added == {shapes.ENTRY_FILE} and set(before) <= set(after),
              'original_files_unchanged': all(after.get(k) == v for k, v in before.items()),
              'entry_names_the_reviewed_target': written is not None and (written['module'], written['name'], written['src'], written['keys'])
                                                 == (facts['module'], facts['name'], facts['src'], facts['keys']),
              'target_bound_once_in_original': written is not None and bound.get(written['name']) == 1,
              'limit_is_the_reviewed_limit': written is not None and written['limit'] == limit,
              'entry_is_the_reviewed_shape': tree is not None and ast.dump(tree) == ast.dump(ast.parse(template.render(facts, limit, invisible, output_limit, max_turns, agent_policy))),
              # byte for byte too: a coding declaration or comment can make Python read other code than the AST compared here
              'entry_is_the_reviewed_bytes': after.get(shapes.ENTRY_FILE) == template.render(facts, limit, invisible, output_limit, max_turns, agent_policy).encode('utf-8')}
    if output_limit is not None:
        run = next((n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'run'), None) if tree else None
        returns = [n.value for n in ast.walk(run) if isinstance(n, ast.Return)] if run else []
        checks['only_guarded_return'] = (len(returns) == 1 and isinstance(returns[0], ast.Call)
                                           and isinstance(returns[0].func, ast.Name) and returns[0].func.id == 'foundry_output_guard')
    if max_turns is not None:
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and ast.unparse(node.func) == 'Runner.run'] if tree else []
        checks['runner_turn_bound'] = (len(calls) == 1 and len(calls[0].keywords) == 1
                                       and calls[0].keywords[0].arg == 'max_turns'
                                       and ast.dump(calls[0].keywords[0].value) == ast.dump(ast.Constant(max_turns)))
    need(all(checks.values()), 'SDK_ENTRY_STRUCTURE_CHANGED: ' + ', '.join(k for k, v in checks.items() if not v))
    return checks


def recheck(before, after, limit, invisible=False, entry=None, output_limit=None, max_turns=None, agent_policy=None):
    admission, expected, _ = propose(before, limit, invisible, entry, output_limit, max_turns, agent_policy)
    need(after == expected, 'CANDIDATE_BYTES_CHANGED')
    input_rules.parses(after[shapes.ENTRY_FILE].decode('utf-8'))
    checks = prove(before, after, limit, invisible, entry, output_limit, max_turns, agent_policy)
    facts = admission['entry_facts']
    result = input_rules.mark({'status': 'PASS_STATIC_DELIVERY', 'profile': PROFILE, 'platform': admission['platform'], 'version': admission['version'],
            'scope': 'one added entry file; every original file sealed and NOT_INSPECTED; not SDK or model execution',
            'verification_level': 'STATIC_STRUCTURE_PRESERVATION_SEALED_ENTRY', 'structure_proof': checks,
            'sealed': admission['sealed'], 'sealed_behavior': 'NOT_INSPECTED', 'fixture_review': admission['fixture_review'],
            'input_guard': {'type': 'str' if not facts['keys'] else 'dict of str: ' + ', '.join(facts['keys']), 'max_chars': limit,
                            'wiring': 'foundry_entry.run -> guard -> ' + admission['sealed']['entry']},
            'intended_behavior_change': 'reject non-string or over-bound input before the agent runs',
            'native_sdk_execution': 'NOT_RUN', 'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN',
            'optimization': 'UNAVAILABLE: no runtime measurement', 'ongoing_operation': 'host responsibility'}, invisible)
    if output_limit is not None:
        from . import output_rules
        result['output_guard'] = output_rules.describe(output_limit)
        result['intended_behavior_change'] += '; reject non-text or over-bound final responses'
    if max_turns is not None:
        result['max_turns'] = max_turns
    if agent_policy is not None:
        result['agent_policy'] = agent_policy
        result['intended_behavior_change'] += '; stop at the approved Runner turn limit'
    return result


def impact(admission):
    s = admission['sealed']; parts = wiring.not_inspected(s)
    what = 'text' if s['input_mode'] == 'input' else 'inputs ' + ', '.join(s['input_keys'])
    return {'preserved': ['every original file, byte for byte'],
            'changed': ['added foundry_entry.py: checks the %s (type and length) and then calls %s (%s); inputs above the bound are rejected'
                        % (what, s['entry'], s['entry_kind'])],
            'omitted': [], 'sealed_not_inspected': list(parts),
            # a file-list refusal of the exact forms only says no exact form was meant: it would read as advice to the approver
            'reviewed_as': 'sealed SDK agent; the exact profile refused it: ' + admission['exact_refusal']
                           if admission.get('exact_refusal') and not admission['exact_refusal'].startswith('PROFILE_FILES_UNSUPPORTED') else 'sealed SDK agent',
            'sealed_findings': {k: v for k, v in parts.items() if v},
            **({'agent_graph': agent_graph_openai.lines(admission['agent_graph'])} if admission.get('agent_graph') else {}),
            'A': '%s source with a Foundry entry; native SDK and model execution NOT_RUN' % admission['platform'],
            'B': 'UNAVAILABLE: a sealed agent has no Studio mapping', 'analysis': admission['analysis']}


def input_contract(limit):
    return {'logical_input': 'text (or, for a CrewAI crew or a LangGraph state of text fields, a dict of its named text inputs)', 'max_input_chars': limit,
            'entrypoint': 'foundry_entry.py:run (async) / run_sync', 'output': 'NOT_INSPECTED: produced by the sealed agent', 'execution': 'NOT_RUN'}


EXPORT_README = '''# SDK agent source with a Foundry entry

Every original file is unchanged. Foundry added one file, foundry_entry.py. Its
run(value) (async) and run_sync(value) check the input and then call the agent the
review named. They reject input that is not text, or not the named text inputs of a
CrewAI crew, and input longer than the reviewed bound.

The check holds only for callers that come in through foundry_entry. Code that
imports the agent module directly, or the agent's own tools, handoffs and model
replies, are not checked.

The agent and every other module are sealed: their bytes are hashed and unchanged,
and what they visibly do is listed in verification.json under "sealed". None of it
was inspected. Foundry does not predict output, evaluate the model, limit model or
tool calls, or run anything. This is not an OS sandbox, a safety verdict,
authentication, SDK execution permission or Studio conversion. No approval transfers.
'''
