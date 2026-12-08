"""Bind an existing captured source review to Studio's existing B6 inspector.

This is an explicit data-only API, not a source-to-graph translator. The trusted
host supplies the reviewed source-result and Studio inspector functions, and
    external pins. No callback, package or reviewer authenticity is certified here.
No path is opened and no package source is imported by this module.
"""
import hashlib
import json

PROFILE = 'foundry-source-review-to-studio-b6/v1-candidate'
FILES = frozenset(('manifest.json', 'mapping.json', 'fixtures.json',
                   'source/definition.json', 'evidence/verification.json',
                   'receipt.json'))

def need(value, code):
    if not value:
        raise ValueError(code)

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')

def parse(raw):
    def pairs(items):
        result = {}
        for name, value in items:
            need(name not in result, 'DUPLICATE_JSON_KEY')
            result[name] = value
        return result
    def nonfinite(_):
        raise ValueError('NONFINITE_JSON')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                          parse_constant=nonfinite)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('INVALID_JSON') from exc

def hash_string(value):
    return type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value)

def inspect_reviewed_source(source_result_raw, studio_package, *, profile,
                            reviewed_result_sha256, reviewed_source_manifest_sha256,
                            reviewed_studio_manifest_sha256,
                            consume_source_review, inspect_studio_package):
    """Cross-bind same captured bytes before calling the normal Studio inspector.

    Never infer a destination, request consent, save a draft, convert SDK/runtime
    evidence or inherit an approval. The ten-file CrewAI package is not imported
    into Studio: this reuses its exact original B6 source package only.
    """
    need(profile == PROFILE, 'EXPLICIT_STUDIO_SOURCE_REUSE_PROFILE_REQUIRED')
    need(all(hash_string(p) for p in (reviewed_result_sha256,
        reviewed_source_manifest_sha256, reviewed_studio_manifest_sha256)),
        'EXTERNAL_REVIEW_PINS_REQUIRED')
    need(type(source_result_raw) is bytes and 0 < len(source_result_raw) <= 2 * 1024 * 1024,
         'SOURCE_RESULT_BYTES_REQUIRED')
    need(type(studio_package) is dict and set(studio_package) == FILES
         and all(type(v) is bytes for v in studio_package.values()), 'EXACT_CAPTURED_STUDIO_B6_REQUIRED')
    package = dict(studio_package)  # Own names/immutable byte values; no reopen.
    need(sum(map(len, package.values())) <= 2 * 1024 * 1024, 'STUDIO_CAPTURE_BUDGET')
    need(sha(package['manifest.json']) == reviewed_studio_manifest_sha256,
         'EXTERNAL_STUDIO_MANIFEST_PIN_MISMATCH')
    consumed = consume_source_review(source_result_raw,
        reviewed_result_sha256=reviewed_result_sha256,
        expected_manifest_sha256=reviewed_source_manifest_sha256)
    need(type(consumed) is dict and consumed.get('status') == 'REVIEW_RESULT_READ_ONLY'
         and consumed.get('result_sha256') == reviewed_result_sha256
         and consumed.get('expected_manifest_sha256') == reviewed_source_manifest_sha256,
         'SOURCE_REVIEW_RESULT_BINDING')
    need(all(consumed.get(k) is False for k in ('runtime_allowed', 'approval_granted',
         'candidate_saved', 'export_authorized', 'promotion_allowed',
         'pin_supplier_authenticity_verified', 'package_tree_recomputed')),
         'SOURCE_REVIEW_AUTHORITY_BOUNDARY')
    return _inspect_bound(consumed['review'], package,
        reviewed_result_sha256, reviewed_source_manifest_sha256,
        reviewed_studio_manifest_sha256, inspect_studio_package)


def _inspect_bound(view, package, reviewed_result_sha256,
                   reviewed_source_manifest_sha256,
                   reviewed_studio_manifest_sha256, inspect_studio_package):
    envelope = parse(package['manifest.json'])
    receipt = parse(package['receipt.json'])
    try:
        manifest = envelope['manifest']
        source = receipt['evaluation_record']['source']
        refs = {n: {'bytes': len(raw), 'sha256': sha(raw)}
                for n, raw in package.items() if n != 'manifest.json'}
        need(manifest['schema'] == 'foundry-studio-b-envelope/v1'
             and manifest['mode'] == 'B'
             and manifest['files'] == refs, 'STUDIO_PACKAGE_CAPTURE_BINDING')
        need(envelope['sha256'] == sha(canonical(manifest))
             == view['source_package_sha256'], 'SOURCE_REVIEW_STUDIO_PACKAGE_ID_MISMATCH')
        need(source['modified_files'] == view['original_B_files']
             and sha(canonical(source['modified_files'])) == manifest['candidate_tree_sha256']
             == receipt['candidate_tree_sha256'], 'SOURCE_REVIEW_STUDIO_B7_MISMATCH')
        need(source['oracle_sha256'] == view['oracle_sha256']
             and source['prior_evidence_sha256'] == view['prior_evidence_sha256'],
             'SOURCE_REVIEW_STUDIO_EVIDENCE_MISMATCH')
        need(type(view['input_limit']) is int and view['input_limit'] == 1024
             and type(manifest['limitations']['input_limit']) is int
             and manifest['limitations']['input_limit'] == 1024
             and type(receipt['evaluation_record']['config']['operational_input_limit']) is int
             and receipt['evaluation_record']['config']['operational_input_limit'] == 1024,
             'EXPLICIT_STUDIO_1024_REQUIRED')
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError('MALFORMED_REUSE_BINDING') from exc
    entries = [{'path': n, 'content': package[n].decode('utf-8', errors='strict')} for n in sorted(FILES)]
    need({e['path']: e['content'].encode('utf-8') for e in entries} == package,
         'STUDIO_UTF8_CAPTURE_ROUNDTRIP')
    # The existing consumer still enforces its own closed definition, core pins,
    # map, 17 mandatory fixtures, provenance, snapshot and review-only limits.
    inspected = inspect_studio_package(entries)
    need(type(inspected) is dict and inspected.get('package_sha256') == envelope['sha256']
         and inspected.get('execution_authorized') is False
         and inspected.get('security') == 'unavailable'
         and inspected.get('graph_guards') == 'NOT_VERIFIED', 'STUDIO_INSPECTOR_RESULT_BOUNDARY')
    need(inspected.get('original_files') == {e['path']: e['content'] for e in entries},
         'STUDIO_INSPECTOR_CAPTURE_RETURN_BINDING')
    return {
        'schema': PROFILE, 'status': 'CROSS_BOUND_EXISTING_STUDIO_INSPECTION_ONLY',
        'source_result_sha256': reviewed_result_sha256,
        'source_manifest_sha256': reviewed_source_manifest_sha256,
        'studio_manifest_sha256': reviewed_studio_manifest_sha256,
        'studio_package_sha256': envelope['sha256'],
        'source_B_files': view['original_B_files'], 'oracle_sha256': view['oracle_sha256'],
        'prior_evidence_sha256': view['prior_evidence_sha256'], 'input_limit': 1024,
        'entries': entries, 'consumer_inspection': inspected,
        'reuse_meaning': 'Exact existing B6 source package reused; not CrewAI runtime/graph conversion',
        'consumer_storage': 'NOT_RUN', 'destination': None, 'fresh_destination_preview': 'NOT_RUN',
        'SDK': 'NOT_RUN', 'guarded_graph_execution': 'NOT_RUN',
        'runtime_allowed': False, 'approval_granted': False, 'candidate_saved': False,
        'export_authorized': False, 'promotion_allowed': False,
        'pin_authenticity_verified': False, 'package_reopened': False,
    }


DELIVERY_PROFILE = 'foundry-delivery-to-studio-b6/v1-candidate'


def inspect_reviewed_delivery(delivery_raw, studio_package, *, profile,
        reviewed_delivery_sha256, reviewed_source_manifest_sha256,
        reviewed_studio_manifest_sha256, consume_review_delivery,
        admit_source_package, inspect_studio_package):
    """Explicit data delivery profile, not a forged old CLI result or SDK import.

    Calls the existing delivery/source admission, then the unchanged B6 binding
    and inspector. Trusted host supplies reviewed functions/digests; no identity
    authentication, destination lookup, storage, approval or runtime is added.
    """
    need(profile == DELIVERY_PROFILE, 'EXPLICIT_DELIVERY_STUDIO_PROFILE_REQUIRED')
    need(all(hash_string(p) for p in (reviewed_delivery_sha256,
        reviewed_source_manifest_sha256, reviewed_studio_manifest_sha256)),
        'EXTERNAL_REVIEW_PINS_REQUIRED')
    need(type(delivery_raw) is bytes and 0 < len(delivery_raw) <= 3*1024*1024
         and sha(delivery_raw) == reviewed_delivery_sha256, 'REVIEWED_DELIVERY_BYTES_CHANGED')
    need(type(studio_package) is dict and set(studio_package) == FILES
         and all(type(v) is bytes for v in studio_package.values()), 'EXACT_CAPTURED_STUDIO_B6_REQUIRED')
    package = dict(studio_package)
    need(sum(map(len, package.values())) <= 2*1024*1024, 'STUDIO_CAPTURE_BUDGET')
    need(sha(package['manifest.json']) == reviewed_studio_manifest_sha256,
         'EXTERNAL_STUDIO_MANIFEST_PIN_MISMATCH')
    received = consume_review_delivery(delivery_raw,
        trusted_delivery_sha256=reviewed_delivery_sha256,
        trusted_manifest_sha256=reviewed_source_manifest_sha256,
        admit_captured=admit_source_package)
    need(type(received) is dict and set(received) == {'review','package','original_B','oracle'},
         'DELIVERY_CONSUMER_RESULT_SHAPE')
    review = received['review']
    need(type(review) is dict
         and review.get('status') == 'DELIVERY_BYTES_RECAPTURED_AND_SOURCE_REVIEW_ADMITTED'
         and review.get('delivery_sha256') == reviewed_delivery_sha256,
         'DELIVERY_CONSUMER_RESULT_BINDING')
    view = review['admission']
    need(type(view) is dict and view.get('status') == 'CAPTURED_PACKAGE_REVIEW_ADMITTED'
         and view.get('manifest_sha256') == reviewed_source_manifest_sha256
         and all(view.get(k) is False for k in ('native_runtime_equivalence',
             'approval_granted','export_authorized','promotion_allowed'))
         and view.get('SDK') == 'NOT_RUN', 'DELIVERY_REVIEW_AUTHORITY_BOUNDARY')
    # _inspect_bound still verifies the existing B6/raw manifest and its native
    # B7/oracle/evidence/input1024, then calls the unchanged Studio inspector.
    result = _inspect_bound(view, package, reviewed_delivery_sha256,
        reviewed_source_manifest_sha256, reviewed_studio_manifest_sha256,
        inspect_studio_package)
    # Do not label delivery bytes as the old CLI source-result representation.
    del result['source_result_sha256']
    result.update(schema=DELIVERY_PROFILE,
        status='DELIVERY_CROSS_BOUND_EXISTING_STUDIO_INSPECTION_ONLY',
        delivery_sha256=reviewed_delivery_sha256,
        source_input_kind='Explicit portable delivery data; not legacy CLI view',
        package_tree_recomputed_by_delivery_consumer=True)
    return result
