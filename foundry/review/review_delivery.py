"""Portable review data, never extraction, installation or package execution.

The trusted host supplies both independently obtained digests and the existing
admission callable. This module authenticates neither the reviewer nor callbacks.
Logical labels are dictionary keys only; no filesystem path is interpreted.
"""
import base64
import binascii
import hashlib
import json

SCHEMA = 'foundry-crewai-review-delivery/v1-candidate'
PACKAGE = frozenset(('manifest.json', 'provenance.json', 'pyproject.toml',
    'foundry_crew/__init__.py', 'foundry_crew/flow.py', 'foundry_crew/kernel.py',
    'foundry_crew/sdk_admission.py', 'foundry_crew/vendor/__init__.py',
    'foundry_crew/vendor/declarative_workflow.py',
    'foundry_crew/vendor/declarative_expressions.py'))
ORIGINAL = frozenset(('graph.py', 'langgraph.json', 'pyproject.toml',
    'requirements.lock', 'vendor/__init__.py',
    'vendor/declarative_workflow.py', 'vendor/declarative_expressions.py'))
LABELS = frozenset(['package/'+n for n in PACKAGE] +
                   ['original-B/'+n for n in ORIGINAL] + ['oracle.json'])
LIMITS = {'runtime_allowed': False, 'approval_granted': False,
    'export_authorized': False, 'promotion_allowed': False,
    'SDK': 'NOT_RUN', 'file_loading_and_atomic_import': 'NOT_IMPLEMENTED',
    'security': 'unavailable', 'graph_guards': 'NOT_VERIFIED'}
MAX_BYTES = 2 * 1024 * 1024
MAX_ENVELOPE = 3 * 1024 * 1024


def need(ok, code):
    if not ok:
        raise ValueError(code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pin(raw):
    return {'bytes': len(raw), 'sha256': sha(raw)}


def refs(blobs):
    return {n: pin(b) for n, b in sorted(blobs.items())}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=True, allow_nan=False).encode('utf-8')


def digest(value):
    need(type(value) is str and len(value) == 64 and
         all(c in '0123456789abcdef' for c in value), 'EXTERNAL_DIGEST_REQUIRED')


def parse(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            need(k not in out, 'DUPLICATE_DELIVERY_KEY')
            out[k] = v
        return out
    def nonfinite(_):
        raise ValueError('NONFINITE_DELIVERY_JSON')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                          parse_constant=nonfinite)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('INVALID_DELIVERY_JSON') from exc


def admit_owned(package, original, oracle, manifest_pin, admit_captured):
    # Supply separate maps; a callback cannot mutate the host's owned maps.
    need(callable(admit_captured), 'EXISTING_ADMISSION_REQUIRED')
    view = admit_captured(dict(package), dict(original), oracle,
        trusted_manifest_sha256=manifest_pin, input_limit=1024)
    need(type(view) is dict and view.get('status') == 'CAPTURED_PACKAGE_REVIEW_ADMITTED'
         and view.get('manifest_sha256') == manifest_pin
         and sha(package['manifest.json']) == manifest_pin
         and view.get('captured_package_tree_sha256') == sha(canonical(refs(package)))
         and view.get('original_B_files') == refs(original)
         and view.get('oracle_sha256') == sha(oracle)
         and type(view.get('input_limit')) is int and view['input_limit'] == 1024,
         'DELIVERY_ADMISSION_BINDING_MISMATCH')
    need(all(view.get(k) is False for k in ('approval_granted', 'export_authorized',
         'promotion_allowed', 'native_runtime_equivalence'))
         and view.get('SDK') == 'NOT_RUN', 'DELIVERY_AUTHORITY_UPGRADE')
    return view


def build_delivery(package, original_b, oracle, *, trusted_manifest_sha256,
                   admit_captured):
    """Return local review data bytes after ordinary source admission.

    No transport permission or self-authenticated trust is created. The caller
    must deliver the new raw envelope digest through its normal review channel.
    """
    digest(trusted_manifest_sha256)
    need(type(package) is dict and set(package) == PACKAGE, 'PACKAGE_FILE_SET_MISMATCH')
    need(type(original_b) is dict and set(original_b) == ORIGINAL, 'ORIGINAL_FILE_SET_MISMATCH')
    captured = {'package/'+n: b for n, b in package.items()}
    captured.update({'original-B/'+n: b for n, b in original_b.items()})
    captured['oracle.json'] = oracle
    need(all(type(b) is bytes for b in captured.values()), 'DELIVERY_BYTES_REQUIRED')
    need(sum(map(len, captured.values())) <= MAX_BYTES, 'DELIVERY_DECODED_BUDGET')
    owned_package = {n: captured['package/'+n] for n in PACKAGE}
    owned_original = {n: captured['original-B/'+n] for n in ORIGINAL}
    admit_owned(owned_package, owned_original, oracle, trusted_manifest_sha256, admit_captured)
    rows = {n: {**pin(b), 'base64': base64.b64encode(b).decode('ascii')}
            for n, b in sorted(captured.items())}
    raw = canonical({'schema': SCHEMA, 'input_limit': 1024,
                     'limitations': LIMITS, 'files': rows}) + b'\n'
    need(len(raw) <= MAX_ENVELOPE, 'DELIVERY_RAW_BUDGET')
    return raw


def consume_delivery(raw, *, trusted_delivery_sha256, trusted_manifest_sha256,
                     admit_captured):
    """Decode once and re-admit exact18 bytes; no extraction/import/preflight.

    Digests are explicit host review inputs, never read as authority from this
    envelope. They prove byte agreement, not signature, identity or permission.
    Returned captured maps contain bytes for a separately reviewed next host.
    """
    digest(trusted_delivery_sha256)
    digest(trusted_manifest_sha256)
    need(type(raw) is bytes and len(raw) <= MAX_ENVELOPE, 'DELIVERY_RAW_BUDGET')
    need(sha(raw) == trusted_delivery_sha256, 'TRUSTED_DELIVERY_MISMATCH')
    obj = parse(raw)
    need(type(obj) is dict and set(obj) == {'schema', 'input_limit', 'limitations', 'files'},
         'DELIVERY_SHAPE_MISMATCH')
    need(obj['schema'] == SCHEMA and type(obj['input_limit']) is int
         and obj['input_limit'] == 1024, 'DELIVERY_PROFILE_OR_LIMIT_MISMATCH')
    # Type-aware equality: numeric zero must not impersonate an authority false.
    need(type(obj['limitations']) is dict and canonical(obj['limitations']) == canonical(LIMITS),
         'DELIVERY_LIMITATIONS_CHANGED')
    rows = obj['files']
    need(type(rows) is dict and set(rows) == LABELS, 'EXACT_18_DELIVERY_FILES_REQUIRED')
    captured = {}; total = 0
    for n in sorted(rows):
        row = rows[n]
        need(type(row) is dict and set(row) == {'bytes', 'sha256', 'base64'}
             and type(row['bytes']) is int and 0 <= row['bytes'] <= MAX_BYTES
             and type(row['base64']) is str, 'DELIVERY_FILE_RECORD_INVALID')
        digest(row['sha256'])
        try:
            b = base64.b64decode(row['base64'], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError('DELIVERY_BASE64_INVALID') from exc
        need(base64.b64encode(b).decode('ascii') == row['base64'], 'DELIVERY_BASE64_NONCANONICAL')
        need(pin(b) == {'bytes': row['bytes'], 'sha256': row['sha256']}, 'DELIVERY_FILE_BYTES_MISMATCH')
        total += len(b)
        need(total <= MAX_BYTES, 'DELIVERY_DECODED_BUDGET')
        captured[n] = b
    package = {n: captured['package/'+n] for n in PACKAGE}
    original = {n: captured['original-B/'+n] for n in ORIGINAL}
    oracle = captured['oracle.json']
    view = admit_owned(package, original, oracle, trusted_manifest_sha256, admit_captured)
    return {'review': {'status': 'DELIVERY_BYTES_RECAPTURED_AND_SOURCE_REVIEW_ADMITTED',
        'delivery_sha256': trusted_delivery_sha256, 'captured_files': refs(captured),
        'admission': view, 'limitations': dict(LIMITS),
        'trust': 'External caller digests; authenticity and callbacks not certified',
        'package_source_execution': 'NOT_RUN', 'filesystem_extraction': 'NOT_IMPLEMENTED'},
        'package': package, 'original_B': original, 'oracle': oracle}
