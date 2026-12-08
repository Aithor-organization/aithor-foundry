"""Consume a reviewed source view as data; never grant execution or approval."""
import json
from . import result_review as reader

PROFILE = 'crewai-source-review-result/v1-candidate'
SOURCE_PROFILE = 'crewai-source-package-review/v1-candidate'
TARGET = 'crewai-single-deterministic-flow/1.15.30-candidate'
FALSE_FIELDS = frozenset(('native_runtime_equivalence', 'approval_granted',
    'export_authorized', 'promotion_allowed', 'pin_authenticity_verified_by_CLI',
    'runtime_allowed', 'plan_persisted', 'approval_requested', 'candidate_saved'))
NOT_RUN_FIELDS = frozenset(('SDK', 'Engine', 'DB', 'Studio'))
HASH_FIELDS = frozenset(('manifest_sha256', 'captured_package_tree_sha256',
    'oracle_sha256', 'source_package_sha256', 'prior_evidence_sha256'))
FIELDS = FALSE_FIELDS | NOT_RUN_FIELDS | HASH_FIELDS | frozenset((
    'schema', 'profile', 'status', 'original_B_files', 'input_limit', 'target',
    'information_loss', 'security', 'graph_guards',
    'file_loading_and_atomic_import', 'trust_supplier', 'capture'))
INFORMATION_LOSS = {
    'computation_definition_and_vendor': 'NONE_BY_LITERAL_AND_BYTES',
    'guard_and_approval_enforcement': 'NOT_TRANSLATED; preserve as unavailable/NOT_VERIFIED, never success',
    'native_runtime_trace': 'DIFFERENT_FRAMEWORK_NOT_CLAIMED_EQUIVALENT',
    'public_input_and_output_values': 'kernel contract checked; SDK NOT_RUN',
}


def consume_captured(raw, *, reviewed_result_sha256, expected_manifest_sha256):
    """External pins are caller inputs; their authenticity is not certified here.

    The view lacks a full ten-file inventory. Its package-tree digest is retained,
    not independently recomputed. No input source, SDK, store or reference path
    from the view is opened, imported or executed.
    """
    reader.need(reader.hash_string(reviewed_result_sha256)
                and reader.hash_string(expected_manifest_sha256),
                'EXTERNAL_RESULT_AND_MANIFEST_PINS_REQUIRED')
    reader.need(type(raw) is bytes and 0 < len(raw) <= reader.MAX_BYTES,
                'SOURCE_RESULT_BUDGET')
    reader.need(reader.digest(raw) == reviewed_result_sha256,
                'REVIEWED_SOURCE_RESULT_BYTES_CHANGED')
    view = reader.parse(raw)
    reader.need(type(view) is dict and set(view) == FIELDS,
                'SOURCE_RESULT_EXACT_VIEW_REQUIRED')
    reader.need(view['schema'] == 'foundry-source-package-review/1-candidate'
                and view['profile'] == SOURCE_PROFILE
                and view['status'] == 'CAPTURED_PACKAGE_REVIEW_ADMITTED'
                and view['target'] == TARGET, 'SOURCE_RESULT_PROFILE')
    reader.need(all(reader.hash_string(view[n]) for n in HASH_FIELDS)
                and view['manifest_sha256'] == expected_manifest_sha256,
                'SOURCE_RESULT_PROVENANCE_PINS')
    reader.bound_pin_map(view['original_B_files'])  # Shape only; no filesystem.
    reader.need(view['oracle_sha256'] ==
                'e43d78fcf37aadd2379caf369fe8d68c477d82f53a171401216e6e64fd285ecb'
                and type(view['input_limit']) is int and view['input_limit'] == 1024,
                'SOURCE_RESULT_INPUT_CONTRACT')
    reader.need(all(view[n] is False for n in FALSE_FIELDS)
                and all(view[n] == 'NOT_RUN' for n in NOT_RUN_FIELDS),
                'SOURCE_RESULT_AUTHORITY_UPGRADE')
    reader.need(view['information_loss'] == INFORMATION_LOSS
                and view['security'] == 'unavailable'
                and view['graph_guards'] == 'NOT_VERIFIED'
                and view['file_loading_and_atomic_import'] == 'NOT_IMPLEMENTED'
                and view['trust_supplier'] == 'explicit reviewer-provided CLI manifest SHA256'
                and view['capture'] == 'existing safe reader; same captured bytes to admission',
                'SOURCE_RESULT_LIMITATIONS_CHANGED')
    return {
        'schema': 'foundry-consumed-source-review/1-candidate',
        'profile': PROFILE, 'status': 'REVIEW_RESULT_READ_ONLY',
        'result_bytes': len(raw), 'result_sha256': reviewed_result_sha256,
        'expected_manifest_sha256': expected_manifest_sha256,
        'pin_supplier_authenticity_verified': False,
        'package_tree_recomputed': False, 'review': view,
        'runtime_allowed': False, 'approval_granted': False,
        'candidate_saved': False, 'export_authorized': False,
        'promotion_allowed': False,
        'consumption_scope': 'Pinned prior review view only; not package import or runtime acceptance',
    }


def main(argv):
    # Explicit additive syntax; the native single-path mode remains in reader.
    reader.need(type(argv) is list and len(argv) == 7
                and argv[0:1] == ['--profile'] and argv[1] == PROFILE
                and argv[2] == '--reviewed-result-sha256'
                and argv[4] == '--reviewed-manifest-sha256',
                'EXPLICIT_SOURCE_RESULT_PROFILE_AND_PINS_REQUIRED')
    reader.need(reader.hash_string(argv[3]) and reader.hash_string(argv[5]),
                'EXTERNAL_RESULT_AND_MANIFEST_PINS_REQUIRED')
    raw = reader.read_regular(argv[6])
    view = consume_captured(raw, reviewed_result_sha256=argv[3],
                            expected_manifest_sha256=argv[5])
    print(json.dumps(view, ensure_ascii=False, allow_nan=False))
    return 0
