"""Static captured-byte consumption of one exported Foundry A package.

`consume(path, pins)` (and the CLI built on it) is the only public entrypoint. The caller supplies pins taken from separately
reviewed evidence, never from the package. The package directory is read into a byte snapshot (links, hardlinks, non-regular
files and archives are refused) and every check runs on that snapshot; a second read must yield identical bytes. That second
read only detects a change it happens to observe: it is not an atomic snapshot and not a defense against a concurrent writer
that restores the bytes between reads. The admission is about the bytes that were checked, nothing else.

No package Python is imported or executed. The matching profile regenerates the candidate and checks pure fixtures
or the sealed structure from the package's own `original/` bytes. Nothing is written. The producer revision is the pinned
one and is never replaced; the consumer is identified separately by the hash of this file plus the product revision it depends on
(`engine.revision()`, which does not include this file).

This is a bounded static admission. It is not native SDK execution, an OS sandbox, authentication, an installation, a Studio
import or a ready-to-run release; the package's NOT_RUN limitations must be present at their required locations and are carried
into the result.
"""
import argparse
import json
import re
import tomllib
from pathlib import Path
from . import injection_scan, diagnostics, legal_notices, profile, facilities_profile as facilities, runtime_policy, security_review, input_rules
from .dependencies import Blocked, canonical, digest, inventory, json_bytes, read_file, tree_digest

__all__ = ['consume', 'consumer_revision', 'main', 'PINS']
PINS = ('manifest_sha256', 'tree_sha256', 'producer_revision', 'original_tree', 'candidate_tree', 'plan_sha256', 'report_sha256')
FILES = frozenset({'README.md', 'handoff.json', 'manifest.json', 'plan.json', 'verification.json', *runtime_policy.FILES} | {side + '/' + name for side in ('original', 'source') for name in profile.FILES})
AUTHORITY_KEYS = ('approval_granted', 'production_apply', 'approval_transferred')
NOT_RUN_KEYS = ('native_sdk_execution', 'consumer_import_status', 'studio_import', 'os_sandbox', 'clean_host')
# Where the producer writes each non-inheritance / not-run statement; a value elsewhere with the same name does not stand in for it.
REQUIRED_NOT_RUN = {'handoff': [('acceptance', 'native_sdk_execution'), ('consumer_import_status',), ('evaluation_record', 'success_criteria', 'native_sdk_execution'), ('evaluation_record', 'provenance', 'studio_import')],
                    'report': [('native_sdk_execution',), ('os_sandbox',), ('clean_host',), ('fixture_review', 'os_sandbox'), ('fixture_review', 'clean_host')],
                    'plan': [('checks', 'sandbox', 'os_sandbox')]}
REQUIRED_FALSE = {'handoff': [('evaluation_record', 'provenance', 'approval_transferred')],
                  'report': [('fixture_review', 'approval_granted'), ('fixture_review', 'production_apply'), ('shield_candidate', 'approval_granted'), ('shield_candidate', 'production_apply'), ('loop', 'approval_granted'), ('loop', 'production_apply')],
                  'plan': [('checks', 'shield', 'approval_granted'), ('checks', 'shield', 'production_apply')]}
SCOPE = ('captured-byte static admission of one LangGraph A package; not native SDK execution, an OS sandbox, authentication, installation, '
         'a Studio import or a ready-to-run release')
MISSING = object()


def need(condition, code):
    if not condition: raise Blocked(code)


def at(document, path):
    """Value at a nested path, or MISSING when a step is absent or not an object."""
    for key in path:
        if type(document) is not dict or key not in document: return MISSING
        document = document[key]
    return document


def walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from walk(item)
    elif isinstance(value, list):
        for item in value: yield from walk(item)


def parsed(raw):
    data = json_bytes(raw)
    need(type(data) is dict, 'JSON_SHAPE_UNSUPPORTED')
    need(raw == canonical(data), 'JSON_NOT_CANONICAL')
    return data


def consumer_revision(source_bytes, product_revision):
    return digest(canonical({'consumer.py': digest(source_bytes), 'product_revision': product_revision}))


def snapshot(path):
    try: return inventory(path)
    except OSError as exc: raise Blocked('PACKAGE_UNREADABLE: ' + type(exc).__name__) from exc


def consume(path, pins):
    """Admit the package at `path` against `pins`; raises Blocked(<code>) on any refusal."""
    need(isinstance(pins, dict) and set(pins) == set(PINS) and all(isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) for v in pins.values()), 'PINS_INVALID')
    path = Path(path)
    need(path.is_dir() and not path.is_symlink(), 'PACKAGE_MUST_BE_A_DIRECTORY')
    blobs = snapshot(path)
    result = _admit(blobs, pins)
    need(snapshot(path) == blobs, 'PACKAGE_CHANGED_DURING_CONSUMPTION')
    return result


def _admit(blobs, pins):
    """Internal: checks one already captured snapshot against already validated pins. Use consume()."""
    facility='original/vendor/declarative_workflow.py' in blobs
    original={k[len('original/'):]:v for k,v in blobs.items() if k.startswith('original/')}
    # Validate the envelope before parsing code. Sealed inputs have variable module lists.
    roots = {name for name in FILES if '/' not in name}
    expected_files = roots | {side + '/' + name for name in original for side in ('original', 'source')}
    if facility: expected_files.add('task-oracle.json')
    if 'source/foundry_entry.py' in blobs: expected_files.add('source/foundry_entry.py')
    need(set(blobs) == expected_files, 'PACKAGE_FILES_UNSUPPORTED')
    if facility:need(blobs['task-oracle.json']==facilities.reference('oracle.json'),'FACILITIES_ORACLE_CHANGED')
    need(digest(blobs['manifest.json']) == pins['manifest_sha256'], 'MANIFEST_PIN_MISMATCH')
    need(tree_digest(blobs) == pins['tree_sha256'], 'TREE_PIN_MISMATCH')
    side = {name: {k[len(name) + 1:]: v for k, v in blobs.items() if k.startswith(name + '/')} for name in ('original', 'source')}
    need(tree_digest(side['original']) == pins['original_tree'], 'ORIGINAL_TREE_PIN_MISMATCH')
    need(tree_digest(side['source']) == pins['candidate_tree'], 'CANDIDATE_TREE_PIN_MISMATCH')
    need(digest(blobs['plan.json']) == pins['plan_sha256'], 'PLAN_PIN_MISMATCH')
    need(digest(blobs['verification.json']) == pins['report_sha256'], 'REPORT_PIN_MISMATCH')
    manifest, plan, report, handoff = (parsed(blobs[name]) for name in ('manifest.json', 'plan.json', 'verification.json', 'handoff.json'))
    legal_notices.check_declarations(original, {})
    entry = plan.get('entry')
    need(entry is None or type(entry) is str, 'PLAN_BINDING_MISMATCH')
    detected = profile.detect(original, entry)
    selected_profile, selected_version = detected['profile'], detected['version']
    tool_source = selected_profile in profile.SOURCE_PROFILES
    need(tool_source or selected_profile in (profile.PROFILE, facilities.PROFILE), 'PACKAGE_FILES_UNSUPPORTED')
    need(facility == (selected_profile == facilities.PROFILE), 'PACKAGE_FILES_UNSUPPORTED')
    tool_backend = profile.source_backend(original) if tool_source else None
    sealed = selected_profile in (profile.sealed_profile.PROFILE, profile.sdk_entry_profile.PROFILE)
    plan_schema = getattr(tool_backend, 'PLAN_SCHEMA', 'foundry-sdk-tool-guard-plan/1') if tool_source else facilities.PLAN_SCHEMA if facility else 'foundry-langgraph-file-wiring-plan/1'
    package_schema = getattr(tool_backend, 'PACKAGE_SCHEMA', 'foundry-independent-sdk-tool-source/1') if tool_source else facilities.PACKAGE_SCHEMA if facility else 'foundry-independent-langgraph-source/1'
    # Every internal file carries its own refusal, so a producer that rewrites one file and its manifest consistently is still caught.
    need(manifest.get('producer_revision') == pins['producer_revision'], 'PRODUCER_REVISION_PIN_MISMATCH')
    need(set(manifest) == {'schema', 'mode', 'files', 'producer_revision', 'approval_authority'} and manifest['schema'] == package_schema
         and manifest['mode'] == 'A' and manifest['approval_authority'] == 'not transferable; no exported file can grant approval', 'MANIFEST_SHAPE_UNSUPPORTED')
    need(manifest['files'] == {k: digest(v) for k, v in blobs.items() if k != 'manifest.json'}, 'MANIFEST_FILES_MISMATCH')
    documents = {'manifest': manifest, 'plan': plan, 'report': report, 'handoff': handoff}
    for document in documents.values():
        for key, value in walk(document):
            need(key not in AUTHORITY_KEYS or value is False, 'AUTHORITY_INFLATION')
            need(key not in NOT_RUN_KEYS or value == 'NOT_RUN', 'LIMITATION_DROPPED')
    for name, paths in REQUIRED_NOT_RUN.items():
        for where in paths: need(at(documents[name], where) == 'NOT_RUN', 'REQUIRED_LIMIT_FIELD_INVALID')
    for name, paths in REQUIRED_FALSE.items():
        for where in paths: need(at(documents[name], where) is False, 'REQUIRED_LIMIT_FIELD_INVALID')
    limit = plan.get('limit')
    need(plan.get('schema') == plan_schema and plan.get('profile') == selected_profile and plan.get('platform_version') == selected_version
         and plan.get('revision') == pins['producer_revision'] and plan.get('source_hash') == pins['original_tree'] and plan.get('candidate_hash') == pins['candidate_tree']
         and type(limit) is int, 'PLAN_BINDING_MISMATCH')
    # Re-derive the candidate and plan diff from the package's own original bytes with the matching static profile (AST only, no execution).
    invisible = input_rules.selected(plan)
    output_limit = profile.output_rules.selected(plan)
    agent_policy = plan.get('agent_policy')
    need('agent_policy' not in plan or type(agent_policy) is dict, 'AGENT_POLICY_INVALID')
    max_turns = plan.get('max_turns')
    need('max_turns' not in plan or type(max_turns) is int, 'MAX_TURNS_INVALID')
    admission, expected, diff = profile.propose(side['original'], limit, invisible=invisible, entry=entry, output_limit=output_limit, max_turns=max_turns, agent_policy=agent_policy)
    need(expected == side['source'], 'CANDIDATE_NOT_DERIVED_FROM_ORIGINAL')
    need(plan.get('diff') == diff, 'PLAN_BINDING_MISMATCH')
    checks = plan.get('checks')
    # Host observations and optional Docker preview belong to the producer.
    # Never reclassify them as execution by the recipient or authorization to deploy.
    if type(checks) is dict and 'readiness' in checks:
        ready = checks['readiness']
        need(type(ready) is dict and ready.get('stage') == 'BEFORE_APPROVAL'
             and ready.get('candidate_hash') == pins['candidate_tree']
             and ready.get('release_authorized') is False and ready.get('agent_execution') == 'NOT_RUN'
             and ready.get('profile') == selected_profile and ready.get('runtime_policy') == {'status': 'NOT_ISSUED'},
             'READINESS_MISMATCH')
    if type(checks) is dict and 'dynamic_preview' in checks:
        proof = checks['dynamic_preview']
        effects = proof.get('observations') if type(proof) is dict else None
        need(type(effects) is dict and set(effects) == {'process_attempts', 'outside_write_attempts',
                                                         'import_network_attempts', 'scratch_opens'}
             and all(type(n) is int and n >= 0 and (k == 'scratch_opens' or n == 0)
                     for k, n in effects.items()), 'PREVIEW_MISMATCH')
        need('readiness' in checks and all(type(proof.get(k)) is str and re.fullmatch('[0-9a-f]{32}', proof[k])
                                           for k in ('previous_job', 'attempt')), 'PREVIEW_MISMATCH')
        need(selected_profile in (profile.PROFILE, profile.sdk_entry_profile.PROFILE) and type(proof) is dict
             and proof.get('candidate_hash') == pins['candidate_tree']
             and proof.get('outcome') == 'GUARD_OBSERVED_IN_CONTAINER'
             and proof.get('preview_execution') == 'RUN_IN_CONTAINER_NO_NETWORK'
             and proof.get('release_authorized') is False
             and all(type(proof.get(k)) is str and re.fullmatch('[0-9a-f]{64}', proof[k])
                     for k in ('previous_plan', 'dependencies_sha256', 'result_sha256')), 'PREVIEW_MISMATCH')
    if type(checks) is dict and 'prompt_injection' in checks:
        need(canonical(checks['prompt_injection']) == canonical(injection_scan.scan(original)), 'PLAN_BINDING_MISMATCH')
    if 'diagnostics' in plan:
        need(canonical(plan['diagnostics']) == canonical(diagnostics.inspect(original, expected, admission)), 'DIAGNOSTICS_MISMATCH')
    fresh = profile.recheck(side['original'], side['source'], limit, invisible=invisible, entry=entry, output_limit=output_limit, max_turns=max_turns, agent_policy=agent_policy)
    need(report.get('status') == 'PASS_STATIC_DELIVERY' and report.get('revision') == pins['producer_revision'] and report.get('candidate_hash') == pins['candidate_tree'], 'REPORT_BINDING_MISMATCH')
    for evidence in (report, at(handoff, ('task',))):
        need(type(evidence) is dict and ('output_guard' in evidence) == ('output_guard' in fresh)
             and canonical(evidence.get('output_guard')) == canonical(fresh.get('output_guard')), 'OUTPUT_GUARD_MISMATCH')
        need(('agent_policy' in evidence) == ('agent_policy' in fresh)
             and canonical(evidence.get('agent_policy')) == canonical(fresh.get('agent_policy')), 'AGENT_POLICY_MISMATCH')
        need(('max_turns' in evidence) == ('max_turns' in fresh)
             and canonical(evidence.get('max_turns')) == canonical(fresh.get('max_turns')), 'MAX_TURNS_MISMATCH')
    review = at(report, ('fixture_review',))
    need(type(review) is dict and (sealed or type(review.get('runtime')) is dict), 'REPORT_RECHECK_MISMATCH')
    need(all(report.get(k) == fresh[k] for k in ('status', 'scope', 'input_guard')), 'REPORT_RECHECK_MISMATCH')
    drop = lambda value: {k: v for k, v in value.items() if k != 'runtime'}  # the observing interpreter is reported, not compared
    need(drop(review) == drop(fresh['fixture_review']), 'REPORT_RECHECK_MISMATCH')
    if sealed:
        need(canonical({k: report.get(k) for k in fresh}) == canonical(fresh), 'REPORT_RECHECK_MISMATCH')
        need(review.get('status') == 'SEALED_NOT_EVALUATED', 'REPORT_RECHECK_MISMATCH')
    unavailable = {name: at(report, (key, 'status')) for name, key in (('shield', 'shield_candidate'), ('loop', 'loop'))}
    need(all(type(v) is str for v in unavailable.values()), 'REPORT_BINDING_MISMATCH')
    expected_handoff = {('schema',): 'foundry-studio-handoff/0.14-proposed', ('package_mode',): 'A', ('code_revision',): pins['producer_revision'],
                        ('source_tree_sha256',): pins['original_tree'], ('candidate_tree_sha256',): pins['candidate_tree'], ('evidence',): {'report_sha256': pins['report_sha256']},
                        ('result',): {'status': 'PASS_STATIC_DELIVERY'}, ('configuration',): {'max_input_chars': limit}, ('mapping',): {'B': 'BLOCKED_PENDING_CONSUMER_CONTRACT'},
                        ('model',): None, ('agent_version',): tomllib.loads(side['source']['pyproject.toml'].decode())['project']['version'],
                        ('evaluation_record', 'result', 'sha256'): pins['report_sha256'], ('evaluation_record', 'config', 'artifact_revision'): pins['plan_sha256'],
                        ('evaluation_record', 'input_task', 'caseset_sha256'): digest(facilities.reference('oracle.json') if facility else side['original'].get('fixtures.json', b'[]')),
                        ('evaluation_record', 'code_agent_version', 'producer_revision'): pins['producer_revision'], ('evaluation_record', 'code_agent_version', 'candidate_revision'): pins['candidate_tree'],
                        ('evaluation_record', 'code_agent_version', 'source_revision'): pins['original_tree'], ('evaluation_record', 'source', 'source_revision'): pins['original_tree']}
    if tool_source:
        contract=tool_backend.input_contract(limit)
        if sealed:
            record = admission['sealed']
            if record.get('input_mode') == 'keys':
                contract = dict(contract, logical_input='dict of text inputs: ' + ', '.join(record['input_keys']))
            input_description = ('inputs: ' + ', '.join(record['input_keys']) + ' (each a string)') if record.get('input_mode') == 'keys' else contract
            tools = [{'node': name, 'kind': node['kind'], 'findings': node['findings'], 'behavior': node['behavior']}
                     for name, node in record['nodes'].items()]
            if selected_profile == profile.sdk_entry_profile.PROFILE:
                tools.extend({'module': name, 'kind': 'sealed', 'findings': item['findings'], 'behavior': item['behavior']}
                             for name, item in record['extra_modules'].items())
            expected_handoff.update({('verification_kind',): 'static_structure_preservation_sealed_nodes',
                ('tools',): tools, ('evaluation_record','tools'): tools,
                ('evaluation_record','model','status'): 'SEALED_NOT_INSPECTED',
                ('evaluation_record','success_criteria','authored_fixture_oracle'): 'NOT_EVALUATED: sealed nodes',
                ('evaluation_record','cost','model_calls'): 'NOT_MEASURED',
                ('evaluation_record','verification_level'): 'STATIC_STRUCTURE_PRESERVATION_SEALED_NODES'})
        else:
            input_description = contract
        expected_handoff.update({('source_platform',):detected['platform'],('source_version',):selected_version,('task','input_contract'):contract,('evaluation_record','input_task','contract'):input_description,('evaluation_record','source','platform'):detected['platform'],('evaluation_record','source','platform_version'):selected_version})
        need(all(report.get(k)==fresh[k] for k in ('profile','platform','version','intended_behavior_change')), 'REPORT_RECHECK_MISMATCH')
    if facility:
        expected_handoff.update({('verification_kind',):'owned_exact_document_simulation',('task','input_contract'):'exact dict input:string, maximum 1024; existing boundary unchanged',('evaluation_record','success_criteria','authored_fixture_oracle'):'A preserved plus exact reviewed B document addition'})
    need(all(at(handoff, where) == value for where, value in expected_handoff.items()), 'HANDOFF_BINDING_MISMATCH')
    # Security review and runtime policy last, so every earlier refusal keeps its code. Both re-derive from this package's reviewed bytes.
    reviewed = security_review.verify_package(plan, report, selected_profile)
    if report['loop']['status'] == 'observed':
        metrics = security_review.loop_metrics(fresh['fixture_review'], reviewed)
        need(metrics is not None and canonical(report['loop'].get('observations')) ==
             canonical({'components': {'agent:fixture': metrics}}), 'LOOP_OBSERVATIONS_MISMATCH')
    policy = runtime_policy.verify(blobs, admission, limit, original_tree=pins['original_tree'], candidate_tree=pins['candidate_tree'],
                                   producer_revision=pins['producer_revision'], plan_sha256=pins['plan_sha256'], report_sha256=pins['report_sha256'],
                                   pyproject=side['source']['pyproject.toml'], input_rules=plan.get('input_rules'), output_guard=fresh.get('output_guard'), max_turns=max_turns, agent_policy=agent_policy, shield_review=reviewed['status'])
    policy_sha256 = json_bytes(blobs[runtime_policy.POLICY_FILE])['sha256']
    need(at(handoff, ('runtime_policy',)) == {'file': runtime_policy.POLICY_FILE, 'sha256': policy_sha256, 'signing_request': runtime_policy.REQUEST_FILE,
                                             'signature_status': runtime_policy.SIGNATURE_STATUS, 'enforcement': runtime_policy.ENFORCEMENT}, 'HANDOFF_BINDING_MISMATCH')
    from .engine import revision
    product = revision(); own = read_file(Path(__file__))
    scope = facilities.SCOPE if facility else SCOPE
    if tool_source:
        scope = fresh['scope'] if sealed else 'captured-byte static source admission; not SDK execution, authentication, installation, OS sandbox or Studio import'
    limitations = {'native_sdk_execution': at(handoff, ('acceptance', 'native_sdk_execution')), 'consumer_import_status': at(handoff, ('consumer_import_status',)),
                   'studio_import': at(handoff, ('evaluation_record', 'provenance', 'studio_import')), 'os_sandbox': at(report, ('os_sandbox',)), 'clean_host': at(report, ('clean_host',))}
    return {'status': 'STATIC_A_PACKAGE_ADMITTED', 'scope': scope, 'profile': selected_profile, 'native_sdk_execution': 'NOT_RUN', 'package_python_imported_or_executed': False,
            'producer_revision': pins['producer_revision'],
            'consumer': {'file_sha256': {'consumer.py': digest(own)}, 'product_revision': product, 'revision': consumer_revision(own, product)},
            'verification_level': fresh.get('verification_level', 'STATIC_ONLY'),
            'fixture_status': review['status'], 'diagnostics': plan.get('diagnostics'),
            'trees': {'whole': pins['tree_sha256'], 'original': pins['original_tree'], 'candidate': pins['candidate_tree']},
            'files': len(blobs), 'bytes': sum(map(len, blobs.values())), 'limitations': limitations, 'reported_unavailable': unavailable,
            'runtime': None if sealed else {'package_observed': review['runtime'], 'consumer_observed': fresh['fixture_review']['runtime']},
            'snapshot': 'read twice and compared; not atomic and not a defense against a writer that restores bytes between reads',
            'runtime_policy': {'sha256': policy_sha256, 'policy_id': policy['policy_id'], 'issued_at': policy['issued_at'], 'expires_at': policy['expires_at'], 'signature_status': runtime_policy.SIGNATURE_STATUS,
                               'enforcement': runtime_policy.ENFORCEMENT, 'expiry_checked': False},
            'security_review': {'status': reviewed['status'], 'shield_version': reviewed['shield_version'], 'counts': reviewed['counts']},
            'input_rules': plan.get('input_rules'), 'output_guard': fresh.get('output_guard'), 'max_turns': max_turns, 'agent_policy': agent_policy,
            'bindings': ['pins', 'manifest_files', 'authority_not_inflated', 'required_limits', 'plan_binding', 'plan_derivation', 'report_binding', 'report_recheck', 'handoff_bindings', 'security_review', 'runtime_policy']}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Static captured-byte admission of an exported Foundry A package; pins come from separate reviewed evidence.')
    parser.add_argument('package')
    for pin in PINS: parser.add_argument('--' + pin.replace('_', '-'), required=True)
    args = parser.parse_args(argv)
    try: print(json.dumps(consume(args.package, {pin: getattr(args, pin) for pin in PINS}), ensure_ascii=False, indent=1, sort_keys=True)); return 0
    except Blocked as exc:
        print(json.dumps({'status': 'REJECTED', 'code': str(exc), 'native_sdk_execution': 'NOT_RUN'}, sort_keys=True)); return 2


if __name__ == '__main__':
    raise SystemExit(main())
