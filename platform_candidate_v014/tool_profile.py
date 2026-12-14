"""Bounded SDK tool source inspection and guard insertion, never source import.

This adds authoring support, not permission to execute an uploaded module.
The actual SDK tool owns its argument envelope; our contract is the nested state.
"""
import ast
import copy
import difflib
import tomllib

from .dependencies import Blocked, json_bytes, pure
from . import input_rules

FILES = frozenset(('tool.py', 'pyproject.toml', 'fixtures.json'))
TARGETS = {
    'pydantic-ai': {
        'profile': 'pydantic-ai-single-async-tool-static-v1-candidate',
        'platform': 'PydanticAI Python', 'version': '2.64.0',
        'dependency': 'pydantic-ai-slim==2.64.0',
        'import': 'from pydantic_ai import FunctionToolset',
        'binding': 'toolset = FunctionToolset([transform])',
    },

    'google-adk': {
        'profile': 'google-adk-single-async-tool-static-v1-candidate',
        'platform': 'Google ADK Python', 'version': '2.13.0',
        'dependency': 'google-adk==2.13.0',
        'import': 'from google.adk.tools import FunctionTool',
        'binding': 'tool = FunctionTool(func=transform)',
    },
}
PROFILES = frozenset(t['profile'] for t in TARGETS.values())


def need(condition, reason):
    if not condition:
        raise Blocked(reason)


def shape(node):
    return ast.dump(node, include_attributes=False)


def guard(limit, invisible=False):
    need(type(limit) is int and 1 <= limit <= 10000, 'INPUT_LIMIT_INVALID')
    tail = '\n' + input_rules.clause('state["input"]', 12, invisible) if invisible else ''
    return (f'    if (type(state) is not dict or set(state) != {{"input"}}\n'
            f'            or type(state["input"]) is not str or len(state["input"]) > {limit}{tail}):\n'
            '        raise ValueError("Foundry input contract rejected")\n')


def _lower(function):
    expected = ast.parse('async def transform(state: dict) -> dict:\n    pass\n').body[0]
    need(type(function) is ast.AsyncFunctionDef and function.name == 'transform'
         and not function.decorator_list and not function.type_comment
         and not getattr(function, 'type_params', [])
         and shape(function.args) == shape(expected.args)
         and shape(function.returns) == shape(expected.returns),
         'TOOL_SIGNATURE_UNSUPPORTED')
    # Keep only the admitted pure grammar; do not execute async/decorator code.
    lowered = ast.FunctionDef(name='agent', args=copy.deepcopy(function.args),
        body=copy.deepcopy(function.body), decorator_list=[], returns=None,
        type_comment=None)
    lowered.args.args[0].annotation = None
    ast.fix_missing_locations(lowered)
    source = ast.unparse(lowered).encode('utf-8')
    try:
        result = pure.lower(source)
    except pure.Unavailable as exc:
        raise Blocked('PURE_TOOL_UNSUPPORTED: ' + str(exc)) from exc
    need(set(result['ir']['fields']) == {'answer'}, 'TOOL_OUTPUT_UNSUPPORTED')
    return source, result


def detect(blobs):
    need(type(blobs) is dict and set(blobs) == FILES, 'TOOL_PROFILE_FILES_UNSUPPORTED')
    need(all(type(v) is bytes for v in blobs.values())
         and sum(map(len, blobs.values())) <= 1024 * 1024, 'TOOL_PACKAGE_BYTES_BUDGET')
    raw = blobs['tool.py']
    need(len(raw) <= pure.LIMITS['source_bytes'], 'SOURCE_BUDGET')
    try:
        project = tomllib.loads(blobs['pyproject.toml'].decode('utf-8'))
    except (ValueError, UnicodeError):
        raise Blocked('PROJECT_PARSE_FAILED') from None
    need(set(project) == {'project'} and type(project['project']) is dict
         and set(project['project']) == {'name', 'version', 'dependencies'},
         'PROJECT_FIELDS_UNSUPPORTED')
    metadata = project['project']
    need(all(type(metadata[k]) is str and 1 <= len(metadata[k]) <= 100
             for k in ('name', 'version')), 'PROJECT_IDENTITY_UNSUPPORTED')
    matches = [t for t in TARGETS.values() if metadata['dependencies'] == [t['dependency']]]
    need(len(matches) == 1, 'TOOL_VERSION_OR_DEPENDENCIES_UNSUPPORTED')
    target = matches[0]
    try:
        tree = ast.parse(raw.decode('utf-8'))
    except (ValueError, SyntaxError, UnicodeError, RecursionError):
        raise Blocked('SOURCE_PARSE_FAILED') from None
    need(sum(1 for _ in ast.walk(tree)) <= pure.LIMITS['ast_nodes'], 'AST_BUDGET')
    need(len(tree.body) == 3
         and shape(tree.body[0]) == shape(ast.parse(target['import']).body[0])
         and shape(tree.body[2]) == shape(ast.parse(target['binding']).body[0]),
         'TOOL_BINDING_UNSUPPORTED: one exact SDK import, async callback and tool binding required')
    function = tree.body[1]
    source, lowered = _lower(function)
    # Line insertion cannot safely split a one-line function or tab indentation.
    lines = raw.decode('utf-8').splitlines(keepends=True)
    need(len(function.body) == 1 and function.body[0].lineno > function.lineno
         and lines[function.body[0].lineno - 1].startswith('    return ')
         and function.body[0].col_offset == 4, 'TOOL_LAYOUT_UNSUPPORTED')
    try:
        fixtures = pure.fixture_contract(json_bytes(blobs['fixtures.json']))
        review = pure.compare(source, source, fixtures)
    except pure.Unavailable as exc:
        raise Blocked('PURE_TOOL_FIXTURE_UNSUPPORTED: ' + str(exc)) from exc
    need(review['status'] == 'FIXTURE_EQUIVALENT', 'BASELINE_ORACLE_FAILED')
    return {'profile': target['profile'], 'platform': target['platform'],
            'version': target['version'], 'pure_source': source.decode('utf-8'),
            'pure_ir': lowered['ir'], 'fixture_review': review,
            'source_imported_or_executed': False,
            'analysis': {'input_boundary': 'MISSING_EXACT_STATE_TYPE_KEYS_AND_LENGTH_GUARD',
                         'applicable_change': 'guard nested state before business return',
                         'effects': 'none in admitted expression grammar',
                         'SDK_argument_envelope': 'framework-owned; not an authorization boundary',
                         'native_sdk_execution': 'NOT_RUN', 'runtime_allowed': False}}


def propose(blobs, limit, invisible=False):
    guard_source = guard(limit, invisible)
    admission = detect(blobs)
    need(all(len(c['input']['input']) <= limit for c in json_bytes(blobs['fixtures.json'])),
         'FIXTURE_EXCEEDS_LIMIT')
    input_rules.check_fixtures(json_bytes(blobs['fixtures.json']), invisible)
    tree = ast.parse(blobs['tool.py'])
    lines = blobs['tool.py'].decode('utf-8').splitlines(keepends=True)
    lines.insert(tree.body[1].body[0].lineno - 1, guard_source)
    raw = ''.join(lines).encode('utf-8')
    input_rules.parses(raw)
    candidate = dict(blobs, **{'tool.py': raw})
    diff = ''.join(difflib.unified_diff(blobs['tool.py'].decode('utf-8').splitlines(True),
        raw.decode('utf-8').splitlines(True), fromfile='original/tool.py', tofile='candidate/tool.py'))
    return admission, candidate, diff


def recheck(before, after, limit, invisible=False):
    admission, expected, _ = propose(before, limit, invisible)
    need(after == expected, 'CANDIDATE_BYTES_CHANGED')
    # Independent of propose(): the original module with only the guard added, compared whole (import, binding and all).
    wanted = ast.parse(before['tool.py'])
    wanted.body[1].body[:0] = ast.parse('async def f(state):\n' + guard(limit, invisible)).body[0].body
    input_rules.only_changed(before, after, 'tool.py')
    input_rules.parses(after['tool.py'])
    module = ast.parse(after['tool.py'])
    need(shape(module) == shape(wanted), 'TOOL_MODULE_CHANGED')
    function = module.body[1]; function.body = function.body[1:]
    new, _ = _lower(function)
    old = admission['pure_source'].encode('utf-8')
    need(old == new, 'TOOL_BUSINESS_SOURCE_CHANGED')
    review = pure.compare(old, new, json_bytes(before['fixtures.json']))
    need(review['status'] == 'FIXTURE_EQUIVALENT', 'FUNCTION_LOSS')
    return input_rules.mark({'status': 'PASS_STATIC_DELIVERY', 'profile': admission['profile'],
            'platform': admission['platform'], 'version': admission['version'],
            'scope': 'exact SDK tool binding and unchanged bounded business expression; not SDK execution',
            'fixture_review': review, 'input_guard': {'type': 'exact dict with only input string',
                'max_chars': limit, 'wiring': 'actual tool callback entry before original return'},
            'intended_behavior_change': 'reject malformed/extra-key/non-string/over-bound state',
            'native_sdk_execution': 'NOT_RUN', 'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN',
            'optimization': 'UNAVAILABLE: no runtime measurement', 'ongoing_operation': 'host responsibility'}, invisible)


def impact(admission):
    return {'preserved': ['original business expression bytes', 'SDK binding', 'exact dependency pin', 'original files'],
            'changed': ['callback entry guard: exact dict, only input string, configured length bound'],
            'omitted': [], 'A': admission['platform'] + ' independent source; native SDK execution NOT_RUN by Engine',
            'B': 'UNAVAILABLE: no approved Studio conversion for this SDK tool',
            'analysis': admission['analysis']}


EXPORT_README = '''# Independent SDK tool source candidate

This is a static source delivery, not execution permission, native SDK success,
an installed runtime, OS isolation, Studio import, or provider/model integration.
See handoff.json for the exact platform/version. In a separately admitted normal
SDK environment, tool.py exposes its ordinary FunctionToolset or FunctionTool.
The caller/SDK owns the argument envelope; logical input is its state payload.
The inserted callback guard rejects malformed or over-bound state before the
unchanged bounded business expression. No installation or user code executes
during Foundry inspection. Original source and evidence are included separately.
'''


def input_contract(limit):
    return {'logical_input':'state: exact dict with only input:string',
            'max_input_chars':limit, 'SDK_argument_envelope':{'state':{'input':'string'}},
            'envelope_policy':'framework-owned; only callback state is guarded'}
