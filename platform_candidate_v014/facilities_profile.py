"""One exact authored facilities-document change; no general agent conversion.

Input/candidate/oracle pins are reviewed historical bytes, not user declarations.
Only literal data is interpreted here. Submitted Python and bundled vendor code
are never imported. Exact pins identify this task, not a person or approval.
"""
import ast
import difflib
import sys
from pathlib import Path
from .dependencies import Blocked, digest, json_bytes, read_file

PROFILE = 'facilities-handoff-exact-source-v1'
VERSION = '1.2.14'
LIMIT = 1024
PLAN_SCHEMA = 'foundry-facilities-document-plan/1'
PACKAGE_SCHEMA = 'foundry-independent-facilities-source/1'
SCOPE = 'exact authored facilities A-to-B document change; owned literal/path/concat simulation, not target Python, bundled DSL or SDK execution'
INPUT_PINS = {'graph.py': '8994ce8ac938192f5f3bb591b49f39466fc51723556da79d1d2ae4e2b0d0a4e6', 'langgraph.json': '0516b27a9e35b81981288cbb139a96a4bfce6a7fab0e7037b3cc3f8b3c74765d', 'pyproject.toml': '615f09aadecaae544f6c53065bce7f7e596805d63546b5f480cb64c095597a7f', 'requirements.lock': '65cce0b46b72dd57789c43863c44f5568b98c98b236b5c9a423d93d22c43dfa7', 'vendor/__init__.py': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'vendor/declarative_expressions.py': '83e3598c49d8edd4dd97bb2ccb37677562cf0955c5e0496e329ffa521e7b0c21', 'vendor/declarative_workflow.py': '796d9d03f2aebf524d0500d4f09dae5ff770021a0a286b8536d8d4963b8c93f9'}
FILES = frozenset(INPUT_PINS)
CANDIDATE_PIN = 'ebd8770beb10a2ab5c222395580f35c1dcb5f19e2e88e558a1385c23a70ac118'
ORACLE_PIN = 'e43d78fcf37aadd2379caf369fe8d68c477d82f53a171401216e6e64fd285ecb'
DATA = Path(__file__).with_name('data') / 'facilities-handoff'
DATA_PINS = {'candidate-graph.py.txt': CANDIDATE_PIN, 'oracle.json': ORACLE_PIN}

def reference(name):
    raw = read_file(DATA / name)
    if digest(raw) != DATA_PINS[name]: raise Blocked('FACILITIES_REFERENCE_CHANGED: ' + name)
    return raw

def claims(blobs):
    return 'vendor/declarative_workflow.py' in blobs

def definition(raw):
    assignments = [n for n in ast.parse(raw).body if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == 'DEFINITION' for t in n.targets)]
    if len(assignments) != 1: raise Blocked('FACILITIES_DEFINITION_UNSUPPORTED')
    return ast.literal_eval(assignments[0].value)

def _expression(expr, text):
    # This evaluator is reached only after the entire original/candidate is pinned.
    if expr == {'op': 'path', 'path': 'input.input'}: return text
    if set(expr) == {'op', 'value'} and expr['op'] == 'literal' and type(expr['value']) is str:
        return expr['value']
    if set(expr) == {'op', 'args'} and expr['op'] == 'concat' and type(expr['args']) is list:
        return ''.join(_expression(arg, text) for arg in expr['args'])
    raise Blocked('FACILITIES_EXPRESSION_UNSUPPORTED')

def _simulate(defn, value):
    if type(value) is not dict or set(value) != {'input'} or type(value['input']) is not str or len(value['input']) > LIMIT:
        return {'error': 'foundry_bounded_string_input_required'}
    return {'value': _expression(defn['steps'][0]['config']['expression'], value['input'])}

def review(before, after):
    oracle = json_bytes(reference('oracle.json'))
    a, b = definition(before['graph.py']), definition(after['graph.py'])
    observations = []
    for case in oracle['cases']:
        original, candidate = _simulate(a, case['input']), _simulate(b, case['input'])
        if 'expected_error' in case:
            valid = original == candidate == {'error': case['expected_error']}
        else:
            valid = (original == case['expected_A'] and candidate == case['expected_B']
                     and candidate['value'] == original['value'] + oracle['B_added_review_text'])
        if not valid: raise Blocked('FACILITIES_ORACLE_MISMATCH: ' + case['id'])
        observations.append({'id': case['id'], 'original': original, 'candidate': candidate})
    return {'status': 'AUTHORED_TASK_ORACLE_MATCH', 'scope': SCOPE, 'observations': observations,
            'caseset_sha256': ORACLE_PIN, 'customer_validation': False,
            'runtime': {'interpreter': sys.version, 'kind': 'owned literal interpreter'},
            'native_sdk_execution': 'NOT_RUN', 'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN',
            'approval_granted': False, 'production_apply': False}

def detect(blobs):
    if set(blobs) != FILES: raise Blocked('FACILITIES_FILES_UNSUPPORTED: exact seven-file authored original required')
    if any(type(blobs[k]) is not bytes or digest(blobs[k]) != v for k, v in INPUT_PINS.items()):
        raise Blocked('FACILITIES_SOURCE_NOT_ADMITTED: only the reviewed original A bytes are supported')
    after = dict(blobs, **{'graph.py': reference('candidate-graph.py.txt')})
    return {'profile': PROFILE, 'platform': 'LangGraph Python / exact facilities document', 'version': VERSION,
            'fixture_review': review(blobs, after), 'source_imported_or_executed': False}

def propose(blobs, limit):
    if type(limit) is not int or limit != LIMIT:
        raise Blocked('FACILITIES_FIXED_INPUT_LIMIT: set maximum input characters to 1024; the existing boundary is preserved')
    admission = detect(blobs)
    after = dict(blobs, **{'graph.py': reference('candidate-graph.py.txt')})
    diff = ''.join(difflib.unified_diff(blobs['graph.py'].decode().splitlines(True),
              after['graph.py'].decode().splitlines(True), fromfile='original/graph.py', tofile='candidate/graph.py'))
    return admission, after, diff

def recheck(before, after, limit):
    admitted, expected, _ = propose(before, limit)
    if after != expected: raise Blocked('CANDIDATE_BYTES_CHANGED')
    return {'status': 'PASS_STATIC_DELIVERY', 'scope': SCOPE,
            'fixture_review': admitted['fixture_review'],
            'input_guard': {'type': 'exact dict input:string', 'max_chars': LIMIT,
                            'wiring': 'existing invoke boundary preserved; no new guard inserted'},
            'native_sdk_execution': 'NOT_RUN', 'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN',
            'optimization': 'UNAVAILABLE: no runtime measurement', 'ongoing_operation': 'NOT_RUN'}

def impact():
    return {'preserved': ['A document text / 원문 전체', 'source template, vendor and dependency lock',
                          'existing exact input:string boundary, maximum 1024 characters'],
            'changed': ['Append the three reviewed human-review checklist items and no-action disclaimer / 검토사항 3개와 작업 미승인 문구 추가'],
            'omitted': [], 'A': 'exact authored facilities source plus independent oracle; static delivery only',
            'B': 'UNAVAILABLE: this profile has no Studio conversion',
            'limits': 'No diagnosis, dispatch, repair, security enforcement, model/tool or general natural-language generation; synthetic task, not customer validation'}

EXPORT_README = '''# Exact authored facilities handoff source

source/ preserves the original seven-file closure except the reviewed DEFINITION
change in graph.py. original/ retains A. task-oracle.json records the prior full
expected A/B documents and boundary cases, not newly observed SDK results.

The three checklist items are text for human review, not performed checks or
authorization. No diagnosis, delivery, assignment or repair takes place.
Verification is owned literal/path/concat simulation, not execution of graph.py,
its vendor DSL, an installed SDK or a model. Native SDK execution NOT_RUN.
The current installed-SDK checker accepts the separate four-file guard profile
only and refuses this package before starting an attempt. No Studio conversion.
This is a static source deliverable, not an installed or operational release.
'''
