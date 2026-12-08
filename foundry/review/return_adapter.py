"""Pure, review-only Studio B data -> original vendor-source proposal.

This exact authored-profile candidate is not an Engine export adapter or SDK.
No file I/O, source execution, approval, storage or runtime grant occurs here.
"""
import ast
import copy
import difflib
import hashlib
import json

PROFILE = 'authored-business-studio-return/v1-candidate'
MANIFEST_PIN = 'c0f26dd7097b938ddcb16069f9f7ee80faa6326cc126dff102994587c0b59333'
PACKAGE_PIN = '089184cb6fafc55a43fb9bde8c650ab2035fa1e1b1cb45fd1d1fa51ef9447932'
PACKAGE_FILES = {'manifest.json', 'mapping.json', 'fixtures.json',
                 'source/definition.json', 'evidence/verification.json', 'receipt.json'}
SOURCE_FILES = {'graph.py', 'langgraph.json', 'pyproject.toml', 'requirements.lock',
                'vendor/__init__.py', 'vendor/declarative_workflow.py',
                'vendor/declarative_expressions.py'}


def need(ok, code):
    if not ok:
        raise ValueError(code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def refs(blobs):
    return {n: {'bytes': len(b), 'sha256': sha(b)} for n, b in sorted(blobs.items())}


def parse(raw):
    def pairs(items):
        result = {}
        for k, v in items:
            need(k not in result, 'DUPLICATE_JSON_KEY')
            result[k] = v
        return result
    def constant(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def source_definition(raw):
    need(type(raw) is bytes and len(raw) <= 65536, 'GRAPH_SOURCE_BUDGET')
    tree = ast.parse(raw)
    assignments = [n for n in tree.body if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == 'DEFINITION' for t in n.targets)]
    need(len(assignments) == 1 and len(assignments[0].targets) == 1,
         'EXACT_LITERAL_DEFINITION_REQUIRED')
    value = assignments[0].value
    definition = ast.literal_eval(value)
    # AST columns count UTF-8 bytes, not Unicode characters.
    lines = raw.splitlines(keepends=True)
    start = sum(map(len, lines[:value.lineno - 1])) + value.col_offset
    end = sum(map(len, lines[:value.end_lineno - 1])) + value.end_col_offset
    return definition, start, end


def propose(package, original_b, *, input_limit, preface=None, validate_closed):
    """Recover exact original B, or propose one additive closed-expression edit.

    The original expression (including its review/authority disclaimer), public
    wrapper and six other files are immutable. A changed candidate needs fresh
    oracle review and ordinary Engine admission; prior fixtures never certify it.
    """
    need(type(input_limit) is int and input_limit == 1024, 'EXPLICIT_1024_REQUIRED')
    need(type(package) is dict and set(package) == PACKAGE_FILES, 'EXACT_SIX_FILE_PACKAGE_REQUIRED')
    need(all(type(v) is bytes for v in package.values()) and
         sum(map(len, package.values())) <= 2 * 1024 * 1024, 'PACKAGE_BYTES_BUDGET')
    need(sha(package['manifest.json']) == MANIFEST_PIN, 'TRUSTED_MANIFEST_CHANGED')
    envelope = parse(package['manifest.json'])
    manifest = envelope['manifest']
    need(envelope['sha256'] == PACKAGE_PIN == sha(canonical(manifest)), 'PACKAGE_BINDING')
    need(manifest['files'] == refs({n: b for n, b in package.items() if n != 'manifest.json'}),
         'PACKAGE_FILE_BINDING')
    need(type(original_b) is dict and set(original_b) == SOURCE_FILES and
         all(type(v) is bytes for v in original_b.values()), 'EXACT_ORIGINAL_SEVEN_REQUIRED')
    need(sha(canonical(refs(original_b))) == manifest['candidate_tree_sha256'], 'ORIGINAL_B_TREE_CHANGED')
    prior = parse(package['receipt.json'])
    original_refs = prior['evaluation_record']['source']['modified_files']
    need(refs(original_b) == original_refs, 'ORIGINAL_B_SOURCE_BINDING')
    definition = parse(package['source/definition.json'])
    source_value, start, end = source_definition(original_b['graph.py'])
    need(source_value == definition, 'DEFINITION_SOURCE_MISMATCH')
    validate_closed(definition)
    candidate_definition = copy.deepcopy(definition)
    if preface is not None:
        need(type(preface) is str and 1 <= len(preface) <= 64 and '\x00' not in preface,
             'BOUNDED_ADDITIVE_PREFACE_REQUIRED')
        preface.encode('utf-8')
        expression = candidate_definition['steps'][0]['config']['expression']
        candidate_definition['steps'][0]['config']['expression'] = {
            'op': 'concat', 'args': [{'op': 'literal', 'value': preface}, expression]}
        validate_closed(candidate_definition)
    candidate = dict(original_b)
    if preface is not None:
        raw = original_b['graph.py']
        replacement = repr(candidate_definition).encode('utf-8')
        candidate['graph.py'] = raw[:start] + replacement + raw[end:]
        recovered, new_start, new_end = source_definition(candidate['graph.py'])
        need(recovered == candidate_definition, 'CANDIDATE_LITERAL_READBACK')
        need(raw[:start] == candidate['graph.py'][:new_start] and
             raw[end:] == candidate['graph.py'][new_end:], 'WRAPPER_BYTES_CHANGED')
    changed = candidate != original_b
    diff = ''.join(difflib.unified_diff(original_b['graph.py'].decode('utf-8').splitlines(True),
                                      candidate['graph.py'].decode('utf-8').splitlines(True),
                                      fromfile='original-B/graph.py', tofile='candidate/graph.py'))
    proposal = {
        'profile': PROFILE, 'status': 'SOURCE_PROPOSAL_ONLY',
        'change_kind': 'ADDITIVE_EXPRESSION_PREFACE' if changed else 'NO_CHANGE_NEEDED',
        'input_limit': 1024, 'source_package_sha256': PACKAGE_PIN,
        'source_package_manifest_sha256': MANIFEST_PIN,
        'original_B_files': refs(original_b), 'candidate_files': refs(candidate),
        'oracle_sha256': prior['evaluation_record']['source']['oracle_sha256'],
        'prior_evidence_sha256': prior['evaluation_record']['source']['prior_evidence_sha256'],
        'prior_fixture_result_inherited': False, 'functional_recheck': 'NOT_RUN',
        'required_next': 'fresh changed-output oracle review and functional recheck' if changed
                         else 'ordinary admission still required; no authority conveyed',
        'difference_cause': 'explicit literal preface concatenated before unchanged original expression' if changed
                            else 'exact seven original B bytes recovered without serialization',
        'diff': diff, 'source_bytes_modified': False,
        'wrapper_bytes_preserved': True, 'vendor_and_lock_bytes_preserved': True,
        'plan_sha256': None, 'approval_transferred': False, 'approval_granted': False,
        'candidate_saved_by_Engine': False, 'export_authorized': False,
        'security': 'unavailable', 'graph_guards': 'NOT_VERIFIED', 'promotion_allowed': False,
        'SDK': 'NOT_RUN', 'Studio_storage': 'NOT_RUN', 'Engine': 'NOT_RUN',
        'original_Foundry_PID_UNKNOWN': 'UNCHANGED_NOT_ACCESSED',
    }
    return candidate, candidate_definition, proposal
