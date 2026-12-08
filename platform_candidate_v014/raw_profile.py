"""Dependency-free single pure function delivery. Uploaded Python never executes."""
import ast
import difflib
import tomllib
from .dependencies import Blocked, json_bytes, pure
from .tool_profile import guard, need, shape
from . import input_rules

PROFILE = 'raw-python-single-pure-function-static-v1-candidate'
PLATFORM = 'Dependency-free Python source'
VERSION = '1'
FILES = frozenset(('agent.py', 'pyproject.toml', 'fixtures.json'))
PLAN_SCHEMA = 'foundry-raw-function-guard-plan/1'
PACKAGE_SCHEMA = 'foundry-independent-raw-function-source/1'


def detect(blobs):
    need(type(blobs) is dict and set(blobs) == FILES, 'RAW_FILES_UNSUPPORTED')
    need(all(type(v) is bytes for v in blobs.values()) and sum(map(len, blobs.values())) <= 1024*1024, 'RAW_PACKAGE_BUDGET')
    raw = blobs['agent.py']
    need(len(raw) <= pure.LIMITS['source_bytes'], 'SOURCE_BUDGET')
    try:
        project = tomllib.loads(blobs['pyproject.toml'].decode('utf-8'))
    except (ValueError, UnicodeError):
        raise Blocked('PROJECT_PARSE_FAILED') from None
    need(set(project) == {'project'} and type(project['project']) is dict
         and set(project['project']) == {'name', 'version', 'dependencies'}, 'PROJECT_FIELDS_UNSUPPORTED')
    meta = project['project']
    need(all(type(meta[k]) is str and 1 <= len(meta[k]) <= 100 for k in ('name', 'version')), 'PROJECT_IDENTITY_UNSUPPORTED')
    need(meta['dependencies'] == [], 'RAW_DEPENDENCIES_UNSUPPORTED')
    try:
        compiled = pure.lower(raw)
        tree = ast.parse(raw.decode('utf-8'))
        function = tree.body[0]
        need(not getattr(function, 'type_params', []), 'RAW_TYPE_PARAMETERS_UNSUPPORTED')
        lines = raw.decode('utf-8').splitlines(keepends=True)
        need(function.body[0].lineno > function.lineno and function.body[0].col_offset == 4
             and lines[function.body[0].lineno-1].startswith('    return '), 'RAW_LAYOUT_UNSUPPORTED')
        fixtures = pure.fixture_contract(json_bytes(blobs['fixtures.json']))
        review = pure.compare(raw, raw, fixtures)
    except pure.Unavailable as exc:
        raise Blocked('RAW_PURE_UNSUPPORTED: '+str(exc)) from exc
    need(review['status'] == 'FIXTURE_EQUIVALENT', 'BASELINE_ORACLE_FAILED')
    return {'profile': PROFILE, 'platform': PLATFORM, 'version': VERSION,
            'pure_source': raw.decode('utf-8'), 'pure_ir': compiled['ir'], 'fixture_review': review,
            'source_imported_or_executed': False,
            'analysis': {'input_boundary': 'MISSING_EXACT_STATE_TYPE_KEYS_AND_LENGTH_GUARD',
                         'applicable_change': 'guard agent entry before unchanged dict return',
                         'effects': 'no effects admitted in bounded expression grammar',
                         'native_sdk_execution': 'NOT_RUN', 'runtime_allowed': False}}


def propose(blobs, limit, invisible=False):
    inserted = guard(limit, invisible)
    admission = detect(blobs)
    need(all(len(c['input']['input']) <= limit for c in json_bytes(blobs['fixtures.json'])), 'FIXTURE_EXCEEDS_LIMIT')
    input_rules.check_fixtures(json_bytes(blobs['fixtures.json']), invisible)
    lines = blobs['agent.py'].decode('utf-8').splitlines(keepends=True)
    function = ast.parse(blobs['agent.py'].decode('utf-8')).body[0]
    lines.insert(function.body[0].lineno-1, inserted)
    raw = ''.join(lines).encode('utf-8')
    input_rules.parses(raw.decode('utf-8'))
    after = dict(blobs, **{'agent.py': raw})
    diff = ''.join(difflib.unified_diff(blobs['agent.py'].decode().splitlines(True), raw.decode().splitlines(True), fromfile='original/agent.py', tofile='candidate/agent.py'))
    return admission, after, diff


def recheck(before, after, limit, invisible=False):
    admission, expected, _ = propose(before, limit, invisible)
    need(after == expected, 'CANDIDATE_BYTES_CHANGED')
    # Independent of propose(): the original module with only the guard added, compared whole.
    wanted = ast.parse(before['agent.py'].decode('utf-8'))
    wanted.body[0].body[:0] = ast.parse('def agent(state):\n'+guard(limit, invisible)).body[0].body
    input_rules.only_changed(before, after, 'agent.py')
    input_rules.parses(after['agent.py'].decode('utf-8'))
    module = ast.parse(after['agent.py'].decode('utf-8'))
    need(shape(module) == shape(wanted), 'RAW_MODULE_CHANGED')
    function = module.body[0]; function.body = function.body[1:]
    new = ast.unparse(function).encode('utf-8')
    review = pure.compare(before['agent.py'], new, json_bytes(before['fixtures.json']))
    need(review['status'] == 'FIXTURE_EQUIVALENT', 'FUNCTION_LOSS')
    return input_rules.mark({'status': 'PASS_STATIC_DELIVERY', 'profile': PROFILE, 'platform': PLATFORM, 'version': VERSION,
            'scope': 'single dependency-free function; unchanged return AST and owned-IR authored fixtures, not Python execution',
            'fixture_review': review,
            'input_guard': {'type': 'exact dict with only input string', 'max_chars': limit, 'wiring': 'agent entry before original return'},
            'intended_behavior_change': 'reject malformed/extra-key/non-string/over-bound state',
            'native_sdk_execution': 'NOT_RUN', 'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN',
            'optimization': 'UNAVAILABLE: no runtime measurement', 'ongoing_operation': 'host responsibility'}, invisible)


def impact(admission):
    return {'preserved': ['original return expression bytes and output fields', 'comments', 'other files'],
            'changed': ['exact state type, keys and input length guard at function entry'], 'omitted': [],
            'A': 'dependency-free Python source; target Python NOT_RUN', 'B': 'UNAVAILABLE: no Studio conversion',
            'analysis': admission['analysis']}


def input_contract(limit):
    return {'logical_input': 'state: exact dict with only input:string', 'max_input_chars': limit,
            'entrypoint': 'agent.py:agent', 'output': 'authored string-valued dict; exact keys and expressions bound by source and fixtures',
            'dependencies': [], 'execution': 'NOT_RUN'}


EXPORT_README = '''# Bounded dependency-free Python source

agent.py contains one agent(state) function with a string-valued dict return.
Only literals, state["input"], concatenation and upper/lower are admitted.
The inserted entry guard requires exactly {input:string} within the reviewed
length bound. Original business source is preserved, including output fields.
Foundry evaluates an owned IR; it never imports or executes package Python.
This is not general raw Python, mixed SDK orchestration, runtime performance,
an OS sandbox, authentication, SDK execution permission or Studio conversion.
No approval transfers. Installed-SDK checking and result linking are unsupported.
'''
