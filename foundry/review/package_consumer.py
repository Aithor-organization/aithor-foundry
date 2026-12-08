"""Pure captured-byte admission for the existing narrow CrewAI source package.

The caller must supply a separately reviewed manifest digest, not a digest
obtained from the untrusted package. This is review admission, never export,
runtime authority, atomic file loading, or a sandbox.
"""
import hashlib
import json

TARGET = 'crewai-single-deterministic-flow/1.15.30-candidate'
FILES = frozenset({
    'manifest.json', 'provenance.json', 'pyproject.toml',
    'foundry_crew/__init__.py', 'foundry_crew/flow.py',
    'foundry_crew/kernel.py', 'foundry_crew/sdk_admission.py',
    'foundry_crew/vendor/__init__.py',
    'foundry_crew/vendor/declarative_workflow.py',
    'foundry_crew/vendor/declarative_expressions.py',
})
ORIGINAL_FILES = frozenset({
    'graph.py', 'langgraph.json', 'pyproject.toml', 'requirements.lock',
    'vendor/__init__.py', 'vendor/declarative_workflow.py',
    'vendor/declarative_expressions.py',
})


def need(condition, code):
    if not condition:
        raise ValueError(code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def refs(blobs):
    return {name: {'bytes': len(raw), 'sha256': sha(raw)}
            for name, raw in sorted(blobs.items())}


def parse(raw):
    def pairs(items):
        out = {}
        for key, value in items:
            need(key not in out, 'DUPLICATE_JSON_KEY')
            out[key] = value
        return out

    def nonfinite(value):
        raise ValueError('NONFINITE_JSON')

    try:
        result = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                            parse_constant=nonfinite)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('INVALID_JSON') from exc
    need(type(result) is dict, 'JSON_OBJECT_REQUIRED')
    return result


def capture(blobs, names, code):
    need(type(blobs) is dict and set(blobs) == names, code)
    need(all(type(value) is bytes for value in blobs.values()), 'BYTES_REQUIRED')
    # Own the name/value snapshot. Bytes are immutable; do not claim that later
    # filesystem reopening/import consumes this same snapshot atomically.
    return dict(blobs)


def admit_captured(blobs, original_b, oracle, *, trusted_manifest_sha256,
                   input_limit):
    """Validate existing package bindings without importing any package source."""
    package = capture(blobs, FILES, 'PACKAGE_FILE_SET_MISMATCH')
    original = capture(original_b, ORIGINAL_FILES, 'ORIGINAL_FILE_SET_MISMATCH')
    need(type(oracle) is bytes, 'ORACLE_BYTES_REQUIRED')
    need(type(input_limit) is int and input_limit == 1024, 'EXPLICIT_1024_REQUIRED')
    need(type(trusted_manifest_sha256) is str
         and len(trusted_manifest_sha256) == 64
         and all(c in '0123456789abcdef' for c in trusted_manifest_sha256),
         'EXTERNAL_MANIFEST_PIN_REQUIRED')
    need(sha(package['manifest.json']) == trusted_manifest_sha256,
         'TRUSTED_MANIFEST_MISMATCH')
    manifest = parse(package['manifest.json'])
    need(set(manifest) == {'schema', 'files', 'target', 'runtime_admission',
                           'export_authorized'}, 'MANIFEST_SHAPE_MISMATCH')
    need(manifest['schema'] == 'foundry-crewai-source-inventory/v1'
         and manifest['target'] == TARGET, 'UNSUPPORTED_PACKAGE_PROFILE')
    need(manifest['runtime_admission'] == 'NOT_RUN'
         and manifest['export_authorized'] is False, 'AUTHORITY_UPGRADE_REJECTED')
    payload = {n: raw for n, raw in package.items() if n != 'manifest.json'}
    need(manifest['files'] == refs(payload), 'PACKAGE_BYTES_MISMATCH')
    provenance = parse(package['provenance.json'])
    need(provenance.get('schema') == 'foundry-crewai-flow-source-candidate/v1'
         and provenance.get('target') == TARGET
         and provenance.get('crewai_version') == '1.15.30'
         and provenance.get('official_commit') ==
             '38db11e3324fa0e23beb5eecd0d87e8e31ca2bb0',
         'PROVENANCE_PROFILE_MISMATCH')
    need(type(provenance.get('input_limit')) is int
         and provenance['input_limit'] == input_limit, 'PROVENANCE_LIMIT_MISMATCH')
    need(provenance.get('original_B_files') == refs(original),
         'ORIGINAL_SOURCE_BINDING_MISMATCH')
    need(provenance.get('oracle_sha256') == sha(oracle), 'ORACLE_BINDING_MISMATCH')
    for name in ('vendor/__init__.py', 'vendor/declarative_workflow.py',
                 'vendor/declarative_expressions.py'):
        need(package['foundry_crew/' + name] == original[name],
             'VENDOR_BYTES_MISMATCH')
    need(all(provenance.get(n) is False for n in (
        'approval_granted', 'approval_transferred', 'export_authorized',
        'promotion_allowed')), 'AUTHORITY_UPGRADE_REJECTED')
    need(provenance.get('security') == 'unavailable'
         and provenance.get('graph_guards') == 'NOT_VERIFIED'
         and provenance.get('CrewAI_SDK') == 'NOT_RUN'
         and provenance.get('source_status') == 'REVIEW_CANDIDATE_ONLY'
         and provenance.get('source_plan_sha256') is None,
         'LIMITATION_OR_PLAN_UPGRADE_REJECTED')
    package_tree = sha(json.dumps(refs(package), sort_keys=True,
                                 separators=(',', ':')).encode())
    return {
        'status': 'CAPTURED_PACKAGE_REVIEW_ADMITTED',
        'manifest_sha256': trusted_manifest_sha256,
        'captured_package_tree_sha256': package_tree,
        'original_B_files': refs(original), 'oracle_sha256': sha(oracle),
        'input_limit': input_limit, 'target': TARGET,
        'source_package_sha256': provenance['source_package_sha256'],
        'prior_evidence_sha256': provenance['prior_evidence_sha256'],
        'information_loss': provenance['information_loss'],
        'native_runtime_equivalence': False, 'SDK': 'NOT_RUN',
        'security': 'unavailable', 'graph_guards': 'NOT_VERIFIED',
        'approval_granted': False, 'export_authorized': False,
        'promotion_allowed': False,
        'file_loading_and_atomic_import': 'NOT_IMPLEMENTED',
    }
