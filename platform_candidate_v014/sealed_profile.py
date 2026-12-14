"""LangGraph graph whose nodes may call models or tools: seal them, guard the entry, prove nothing else changed.

Selected only after the exact pure LangGraph profile refuses a graph.py + langgraph.json folder. Uploaded Python is
never imported or executed. What this profile proves is narrower than the pure profile and says so everywhere:
  - every original function, module statement, extra module and support file is byte-for-byte (AST) unchanged,
  - the only change is one inserted input guard and the START edge rerouted through it,
  - each node is listed with its kind and findings; sealed nodes and extra modules are NOT_INSPECTED.
It does not predict outputs, evaluate the model, bound model or tool calls, or run anything.
"""
import ast
import difflib
import json
import re
import sys
import tomllib
import unicodedata
from .dependencies import Blocked, json_bytes
from . import input_rules, sealed_wiring as wiring

PROFILE = 'langgraph-python-sealed-nodes-static-v1-candidate'
PLATFORM = 'LangGraph Python (sealed nodes)'
VERSION = '1.2.14'
BASE = frozenset(('graph.py', 'langgraph.json', 'pyproject.toml', 'fixtures.json'))
REQUIRED = BASE - {'fixtures.json'}  # example inputs are optional: sealed outputs are not evaluated either way
FILES = BASE
PLAN_SCHEMA = 'foundry-langgraph-sealed-guard-plan/1'
PACKAGE_SCHEMA = 'foundry-independent-langgraph-sealed-source/1'
# Helper modules at the top level or in packages up to three folders deep, and UTF-8 text data next to them (prompts,
# JSON/YAML settings). Data files are kept byte for byte and listed; nothing reads or runs them here.
EXTRA = re.compile(r'^(?:[a-z_][a-z0-9_]{0,40}/){0,3}[a-z_][a-z0-9_]{0,40}\.py$')
DATA = re.compile(r'^(?:[a-z_][a-z0-9_-]{0,40}/){0,3}[a-z0-9_][a-z0-9_.-]{0,60}\.(json|ya?ml|txt|jinja2?|j2|prompt|tmpl)$')
PIN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}(\[[A-Za-z0-9_,.-]{1,80}\])?==[A-Za-z0-9][A-Za-z0-9_.+!-]{0,40}$')
MAX_EXTRA, MAX_DEPS, MAX_FILE = 40, 20, 256 * 1024
need = wiring.need


def claims(blobs):
    from . import facilities_profile
    return type(blobs) is dict and not facilities_profile.claims(blobs) and 'graph.py' in blobs and 'langgraph.json' in blobs and not any(
        n in blobs for n in ('agent.py', 'flow.py', 'tool.py', 'definition.json'))


def extras(blobs):
    return {k: v for k, v in blobs.items() if k not in BASE}


def dependencies(blobs):
    try: project = tomllib.loads(blobs['pyproject.toml'].decode('utf-8'))
    except (ValueError, UnicodeError): raise Blocked('PROJECT_PARSE_FAILED') from None
    need(set(project) == {'project'} and type(project['project']) is dict
         and set(project['project']) == {'name', 'version', 'dependencies'}, 'PROJECT_FIELDS_UNSUPPORTED')
    from .profile import identity
    identity(project['project'])
    deps = project['project']['dependencies']
    need(type(deps) is list and 1 <= len(deps) <= MAX_DEPS and all(type(d) is str for d in deps)
         and len(set(deps)) == len(deps) and 'langgraph==' + VERSION in deps,
         'SEALED_DEPENDENCIES_UNSUPPORTED: dependencies must include langgraph==%s (or a range that includes it)' % VERSION)
    plain_requirements(deps, 'SEALED_DEPENDENCIES_UNSUPPORTED')
    return deps


def plain_requirements(deps, code):
    """Each dependency is an exact pin or a plain range; the review lists the ranges as not pinned (compat.view)."""
    from .compat import unpinned
    odd = [d for d in deps if not (PIN.match(d) or unpinned(d))]
    need(not odd, '%s: %s is not reviewed: write each dependency as name, name==version or a plain range such as name>=1.2 '
         '(no environment marker ";" and no direct reference "@")' % (code, odd[0] if odd else ''))


# Import names a helper must not take: the folder is first on sys.path, so a helper with one of these names replaces the SDK.
SDK_NAMES = frozenset(('langgraph', 'langchain', 'langchain_core', 'langsmith', 'pydantic', 'pydantic_core', 'typing_extensions'))


def dist(pin):
    return re.split(r'[=<>!~\[ ]', pin, maxsplit=1)[0].lower().replace('-', '_').replace('.', '_')


def guard_names():
    """Global names the inserted guard looks up at call time (builtins included), for any limit and input rule."""
    from .profile import guard
    names = set()
    for invisible, source in ((False, guard(1)), (True, guard(1, True)), (False, messages_guard(1)), (True, messages_guard(1, True))):
        fn = ast.parse(source).body[0]
        stored = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)} | {a.arg for a in fn.args.args}
        names |= {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} - stored
    return names | {'__builtins__'}


def fixtures_of(blobs, mode='input'):
    if 'fixtures.json' not in blobs: return []
    cases = json_bytes(blobs['fixtures.json'])
    message = lambda m: type(m) is dict and set(m) == {'role', 'content'} and type(m['role']) is str and type(m['content']) is str
    shape = ((lambda i: set(i) == {'input'} and type(i['input']) is str) if mode == 'input' else
             (lambda i: set(i) == {'messages'} and type(i['messages']) is list and 1 <= len(i['messages']) <= 50 and all(map(message, i['messages']))))
    need(type(cases) is list and 1 <= len(cases) <= 100 and all(
        type(c) is dict and set(c) <= {'id', 'input', 'expected'} and type(c.get('input')) is dict and shape(c['input']) for c in cases),
        'SEALED_FIXTURES_UNSUPPORTED: a list of %s cases; expected values are not evaluated'
        % ('{"input": {"input": "<text>"}}' if mode == 'input' else '{"input": {"messages": [{"role": "user", "content": "<text>"}]}}'))
    return cases


def texts(case):
    """The user text of one example: the input string, or the content of each user message."""
    if 'input' in case['input']: return [case['input']['input']]
    return [m['content'] for m in case['input']['messages'] if m['role'] in ('user', 'human')]


def messages_guard(limit, invisible=False):
    """The guard for a graph whose State holds a message list: every human message's content must be text within limit."""
    if type(limit) is not int or not 1 <= limit <= 10000: raise Blocked('INPUT_LIMIT_INVALID')
    condition = f'type(text) is not str or len(text) > {limit}'
    if invisible: condition = '(' + condition + '\n' + input_rules.clause('text', 12, invisible) + ')'
    return f'''def foundry_input_guard(state):
    messages = state.get("messages")
    if type(messages) is not list or not messages:
        raise ValueError("Foundry input contract rejected")
    for message in messages:
        kind = message.get("role") if type(message) is dict else getattr(message, "type", None)
        if kind not in ("user", "human"):
            continue
        text = message.get("content") if type(message) is dict else getattr(message, "content", None)
        if {condition}:
            raise ValueError("Foundry input contract rejected")
    return {{}}

'''


def guard_for(mode, limit, invisible=False):
    from .profile import guard
    return guard(limit, invisible) if mode == 'input' else messages_guard(limit, invisible)


MESSAGES = re.compile(r'^Annotated\[(list|list\[\w+\]|Sequence\[\w+\]), add_messages\]$')


def input_mode(tree):
    """'input' for State(TypedDict) with input: str; 'messages' for State(MessagesState) or a TypedDict whose messages field
    uses add_messages (and has no input field); None otherwise."""
    for s in tree.body:
        if isinstance(s, ast.ClassDef) and s.name == 'State':
            bases = [ast.unparse(b) for b in s.bases]
            fields = {ast.unparse(a.target): ast.unparse(a.annotation) for a in s.body if isinstance(a, ast.AnnAssign)}
            if bases == ['TypedDict'] and fields.get('input') == 'str': return 'input'
            if 'input' in fields: return None
            if bases == ['MessagesState'] and 'messages' not in fields: return 'messages'
            if bases == ['TypedDict'] and MESSAGES.match(fields.get('messages', '')): return 'messages'
            return None
    return None


def detect(blobs):
    need(claims(blobs), 'SEALED_FILES_UNSUPPORTED')
    need(REQUIRED <= set(blobs), 'SEALED_FILES_UNSUPPORTED: graph.py, langgraph.json and pyproject.toml are required (fixtures.json is optional)')
    extra = extras(blobs)
    need(len(extra) <= MAX_EXTRA and all(EXTRA.fullmatch(k) or DATA.fullmatch(k) for k in extra),
         'SEALED_FILES_UNSUPPORTED: besides the four files only up to %d helper modules (name.py, or pkg/name.py up to three folders deep) '
         'and UTF-8 text data files (.json, .yaml, .txt, .jinja, .prompt) are admitted' % MAX_EXTRA)
    need(all(type(v) is bytes and len(v) <= MAX_FILE for v in blobs.values()), 'SOURCE_BUDGET')
    need(json_bytes(blobs['langgraph.json']) == {'dependencies': ['.'], 'graphs': {'agent': './graph.py:graph'}},
         'CONFIG_UNSUPPORTED: dynamic factories, environment values, extra graphs/settings require separate review')
    deps = dependencies(blobs)
    try:
        tree = ast.parse(blobs['graph.py'].decode('utf-8'))
        for name, raw in extra.items():
            text = raw.decode('utf-8')
            if name.endswith('.py'): ast.parse(text)
            elif '\x00' in text: raise ValueError('NUL in a text data file')
    except (ValueError, SyntaxError, UnicodeError): raise Blocked('SOURCE_PARSE_FAILED') from None  # RecursionError: SOURCE_TOO_COMPLEX (bounded)
    mode = input_mode(tree)
    need(mode, 'SEALED_STATE_UNSUPPORTED: class State(TypedDict) with input: str, or a message state (class State(MessagesState), or messages: Annotated[list, add_messages]), is required')
    # The inserted def rebinds this module-level name, so any earlier binding or reference would silently change meaning.
    need(all(wiring.GUARD not in unicodedata.normalize('NFKC', raw.decode('utf-8')) for raw in [blobs['graph.py'], *extra.values()]), 'SEALED_NODE_UNSUPPORTED: reserved guard name foundry_input_guard appears in the source')
    need(not any(isinstance(n, ast.ImportFrom) and any(a.name == '*' for a in n.names) for n in ast.walk(tree)),
         'SEALED_IMPORT_UNSUPPORTED: star imports hide which names graph.py binds')
    wiring.langgraph_names(tree)
    tops = {k.split('/')[0].removesuffix('.py') for k in extra if k.endswith('.py')}  # an import name is the first path part
    shadowing = [k for k in sorted(tops) if k in sys.stdlib_module_names or k in SDK_NAMES | {dist(d) for d in deps}]
    need(not shadowing, 'SEALED_FILES_UNSUPPORTED: helper module name shadows a standard-library or dependency module: ' + ', '.join(sorted(shadowing)))
    rebound = sorted(wiring.module_bindings(tree) & guard_names())
    need(not rebound, 'SEALED_GUARD_NAME_REBOUND: graph.py binds %s at module level, which the inserted guard uses' % ', '.join(rebound))
    graph = wiring.read(tree)
    report = wiring.inventory_of(tree, graph, extra)
    report['dependencies'] = deps
    cases = fixtures_of(blobs, mode)
    report['input_mode'] = mode
    return {'profile': PROFILE, 'platform': PLATFORM, 'version': VERSION, 'source_imported_or_executed': False,
            'sealed': report,
            'fixture_review': {'status': 'SEALED_NOT_EVALUATED', 'cases': len(cases), 'oracle': 'inputs only; outputs of sealed nodes are not predicted',
                               'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN', 'approval_granted': False, 'production_apply': False},
            'analysis': {'input_boundary': 'MISSING_INPUT_TYPE_AND_LENGTH_GUARD', 'applicable_change': 'guard node before the START target',
                         'effects': 'sealed nodes and helper modules are NOT_INSPECTED; findings are a keyword inventory, not a verdict',
                         'native_sdk_execution': 'NOT_RUN', 'runtime_allowed': False}}


def reroute_text(first):
    """The three wiring lines that replace `add_edge(START, first)`. One writer for proposal and proof, so a name that
    needs escaping (non-ASCII, outside the BMP, quotes) is spelled identically in both."""
    return ('workflow.add_node("{g}", {g})\nworkflow.add_edge(START, "{g}")\nworkflow.add_edge("{g}", {n})'
            .format(g=wiring.GUARD, n=json.dumps(first, ensure_ascii=False)))


def propose(blobs, limit, invisible=False):
    from .profile import guard
    guard(limit, invisible)  # the limit is validated before anything else, as before
    admission = detect(blobs); mode = admission['sealed']['input_mode']
    inserted = guard_for(mode, limit, invisible)
    cases = [{'input': {'input': t}} for c in fixtures_of(blobs, mode) for t in texts(c)]
    need(all(len(c['input']['input']) <= limit for c in cases), 'FIXTURE_EXCEEDS_LIMIT')
    input_rules.check_fixtures(cases, invisible)
    text = blobs['graph.py'].decode('utf-8'); tree = ast.parse(text); graph = wiring.read(tree)
    # Python's own line breaks only (str.splitlines also splits on \x0c, \u2028 ... inside literals); AST columns are UTF-8 bytes.
    lines = re.findall(r'[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z', text)
    edge = tree.body[graph['start'][0]]; first = graph['start'][1]; original = lines[edge.lineno - 1]
    lines[edge.lineno - 1] = reroute_text(first) + original.encode('utf-8')[edge.end_col_offset:].decode('utf-8')
    lines.insert(tree.body[graph['construct']].lineno - 1, inserted)
    source = ''.join(lines)
    try: ast.parse(source)
    except SyntaxError: raise Blocked('SEALED_GRAPH_WIRING_UNSUPPORTED: the guard cannot be inserted at this line (e.g. a line continued with a backslash)') from None
    candidate = dict(blobs, **{'graph.py': source.encode('utf-8')})
    diff = ''.join(difflib.unified_diff(text.splitlines(True), source.splitlines(True), fromfile='original/graph.py', tofile='candidate/graph.py'))
    return admission, candidate, diff


def ordered(tree, graph, reroute, inserted):
    """The whole candidate module in order: the original body with the guard def before construction and the START edge
    replaced by the reroute. Comparing it catches a statement moved across another (e.g. a def past the assignment its
    default reads), which the per-kind lists above cannot see."""
    body = [ast.dump(s) for s in tree.body]
    body[graph['start'][0]:graph['start'][0] + 1] = reroute
    body.insert(graph['construct'], ast.dump(ast.parse(inserted).body[0]))
    return body


def prove(before, after, limit, invisible):
    """Independent of propose(): the AST-level statement that only the guard and the START reroute changed."""
    a, b = ast.parse(before['graph.py'].decode('utf-8')), ast.parse(after['graph.py'].decode('utf-8'))
    shape = guard_for(input_mode(a), limit, invisible)  # the mode is read from the original again, not taken from the proposal
    ga, gb = wiring.read(a), wiring.read(b, guarded=True)
    fa = [ast.dump(s) for s in a.body if isinstance(s, ast.FunctionDef)]
    fb = [ast.dump(s) for s in b.body if isinstance(s, ast.FunctionDef) and s.name != wiring.GUARD]
    guards = [ast.dump(s) for s in b.body if isinstance(s, ast.FunctionDef) and s.name == wiring.GUARD]
    oa = [ast.dump(s) for s in a.body if not isinstance(s, ast.FunctionDef) and not wiring.is_wiring(s)]
    ob = [ast.dump(s) for s in b.body if not isinstance(s, ast.FunctionDef) and not wiring.is_wiring(s)]
    calls = lambda t, g: [ast.dump(t.body[i]) for i in g['calls']]
    reroute = [ast.dump(s) for s in ast.parse(reroute_text(ga['start'][1])).body]
    expected = calls(a, ga); at = ga['calls'].index(ga['start'][0]); expected[at:at + 1] = reroute
    checks = {'original_functions_unchanged': fa == fb,
              'guard_is_the_reviewed_shape': guards == [ast.dump(ast.parse(shape).body[0])],
              'nodes_unchanged_except_guard': {k: v for k, v in gb['nodes'].items() if k != wiring.GUARD} == ga['nodes'],
              'only_start_edge_rerouted': calls(b, gb) == expected,
              'other_module_code_unchanged': oa == ob,
              'module_order_unchanged': [ast.dump(s) for s in b.body] == ordered(a, ga, reroute, shape),
              'other_files_unchanged': {k: v for k, v in after.items() if k != 'graph.py'} == {k: v for k, v in before.items() if k != 'graph.py'}}
    need(all(checks.values()), 'SEALED_STRUCTURE_CHANGED: ' + ', '.join(k for k, v in checks.items() if not v))
    return checks


def recheck(before, after, limit, invisible=False):
    admission, expected, _ = propose(before, limit, invisible)
    need(after == expected, 'CANDIDATE_BYTES_CHANGED')
    input_rules.only_changed(before, after, 'graph.py')
    input_rules.parses(after['graph.py'])
    checks = prove(before, after, limit, invisible)
    return input_rules.mark({'status': 'PASS_STATIC_DELIVERY', 'profile': PROFILE, 'platform': PLATFORM, 'version': VERSION,
            'scope': 'structure-preserving guard insertion; sealed nodes and helper modules NOT_INSPECTED; not LangGraph SDK or model execution',
            'verification_level': 'STATIC_STRUCTURE_PRESERVATION_SEALED_NODES', 'structure_proof': checks,
            'sealed': admission['sealed'], 'sealed_behavior': 'NOT_INSPECTED', 'fixture_review': admission['fixture_review'],
            'input_guard': {'type': 'str', 'max_chars': limit, 'wiring': 'START -> guard -> ' + admission['sealed']['entry']},
            'intended_behavior_change': 'reject non-string or over-bound input before any node runs',
            'native_sdk_execution': 'NOT_RUN', 'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN',
            'optimization': 'UNAVAILABLE: no runtime measurement', 'ongoing_operation': 'host responsibility'}, invisible)


def impact(admission):
    sealed = admission['sealed']
    names = ', '.join('%s (%s)' % (wiring.label(k), v['kind']) for k, v in sealed['nodes'].items())
    parts = wiring.not_inspected(sealed)
    return {'preserved': ['every original function, node, edge except START, module statement and file, byte for byte'],
            'changed': ['START edge: input type/length guard before %s; inputs above bound now rejected' % wiring.label(sealed['entry'])
                        if sealed.get('input_mode', 'input') == 'input' else
                        'START edge: guard before %s checks every human message (content must be text within the limit); '
                        'other message kinds the caller sends are not checked' % wiring.label(sealed['entry'])],
            'omitted': [], 'sealed_not_inspected': list(parts),
            'sealed_findings': {k: v for k, v in parts.items() if v},
            'A': 'LangGraph source with sealed nodes (%s); native SDK and model execution NOT_RUN' % names,
            'B': 'UNAVAILABLE: sealed nodes have no Studio mapping', 'analysis': admission['analysis']}


def found(impact, shown=12):
    """(part, keywords) rows of the sealed parts. A keyword list, not a safety verdict; the whole list is in the plan."""
    return [(part, ', '.join(words[:shown]) + (', +%d more' % (len(words) - shown) if len(words) > shown else ''))
            for part, words in impact.get('sealed_findings', {}).items()]


def input_contract(limit):
    return {'logical_input': 'state input:string', 'max_input_chars': limit, 'entrypoint': 'graph.py:graph',
            'output': 'NOT_INSPECTED: produced by sealed nodes', 'execution': 'NOT_RUN'}


EXPORT_README = '''# LangGraph source with sealed nodes

graph.py keeps every original function, node and edge. Foundry added one node,
foundry_input_guard, between START and the original first node. It rejects
input that is not a string or is longer than the reviewed bound.

The guard covers ordinary input, which enters through START. A caller that may pass
Command(goto=...) as the graph input starts a node directly, beside the guard, and
calling a node function skips it too. With a checkpointer, update_state(...,
as_node="foundry_input_guard") continues after the guard. Accept only ordinary input
from untrusted callers.
Only the input field is checked; other State fields a caller sets are not.

Nodes that call models, tools, files, networks or programs are sealed: their
bytes are hashed and unchanged, and what they visibly do is listed in
verification.json under "sealed". The same list covers functions that are not nodes
(routers, helpers), code at the top level of graph.py and helper modules. None of
these were inspected. Foundry does not predict their output, evaluate the model, limit
model or tool calls, or run anything. This is not an OS sandbox, a safety
verdict, authentication, SDK execution permission or Studio conversion.
No approval transfers.
'''
