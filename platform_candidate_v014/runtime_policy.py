"""Runtime policy bundle of an exported A package (foundry-runtime-policy/v1).

Foundry derives the policy only from statically reviewed facts (the admitted profile, its input
contract and the approved plan) and binds it into the package manifest. Foundry does not enforce
the policy, sign it or hold any key: an organization signer signs the envelope digest named in
signing-request.json outside Foundry, and Studio verifies that signature and enforces the policy.
Every field that Foundry cannot justify statically is named in `studio_defined` and left to Studio.
"""
import datetime
import json
import re
import uuid
from . import profile, sealed_profile, sdk_entry_profile, tool_profile, openai_tool_profile, crewai_flow_profile, raw_profile, facilities_profile as facilities, input_rules as rules
from .dependencies import Blocked, canonical, digest, json_bytes

SCHEMA = 'foundry-runtime-policy/v1'
REQUEST_SCHEMA = 'foundry-policy-signing-request/v1'
POLICY_FILE = 'runtime-policy.json'
REQUEST_FILE = 'signing-request.json'
FILES = (POLICY_FILE, REQUEST_FILE)
LIFETIME = datetime.timedelta(days=30)
SIGNATURE_STATUS = 'PENDING_ORG_SIGNATURE'
ENFORCEMENT = 'NOT_ENFORCED_BY_FOUNDRY'
UNVERIFIED = ('native_execution', 'os_isolation', 'runtime_enforcement', 'sbom', 'org_signature')
SHIELD_NOT_RUN = 'shield_static_review'  # appended to `unverified` when AgentShield did not review the candidate
STUDIO_DEFINED = ('wall_seconds', 'cost_usd', 'max_stop_seconds', 'same_call_repeat_limit')
AUTHORITY_KEYS = ('approval_granted', 'production_apply', 'approval_transferred')
POLICY_KEYS = frozenset({'schema', 'policy_id', 'issued_at', 'expires_at', 'subject', 'approval', 'default', 'entrypoint', 'tools', 'budgets',
                         'network', 'isolation', 'kill_switch', 'studio_defined', 'dependencies', 'evidence', 'enforcement', 'signature', 'unverified'})
REQUEST_KEYS = frozenset({'schema', 'policy_id', 'policy_sha256', 'subject', 'approval_plan_sha256', 'evidence', 'requested_at'})
# Entry point shape per admitted profile. Tool profiles expose exactly one framework tool, `transform`.
ENTRYPOINTS = {profile.PROFILE: 'langgraph_graph', facilities.PROFILE: 'langgraph_graph', crewai_flow_profile.PROFILE: 'crewai_flow',
               raw_profile.PROFILE: 'python_function', sealed_profile.PROFILE: 'langgraph_graph', sdk_entry_profile.PROFILE: 'foundry_entry', openai_tool_profile.PROFILE: 'sdk_tool', **{p: 'sdk_tool' for p in tool_profile.PROFILES}}
TOOL_NAME = 'transform'
ID = re.compile('[0-9a-f]{32}')
HEX = re.compile('[0-9a-f]{64}')


def signed_digest(policy):
    """The digest an organization signer signs and Studio verifies: SHA-256 of the Studio B canonical form
    (sorted compact UTF-8 JSON, no trailing newline), not of the file bytes."""
    return digest(json.dumps(policy, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8'))


def need(condition, code):
    if not condition: raise Blocked('RUNTIME_POLICY_' + code)


def envelope_of(selected, limit, admission=None):
    """The argument envelope the admitted profile already declares; a 'string' leaf means input:string up to `limit`."""
    if selected in tool_profile.PROFILES: return tool_profile.input_contract(limit)['SDK_argument_envelope']
    if selected == openai_tool_profile.PROFILE: return openai_tool_profile.input_contract(limit)['SDK_argument_envelope']
    if selected == crewai_flow_profile.PROFILE: return crewai_flow_profile.input_contract(limit)['SDK_argument_envelope']
    if selected == raw_profile.PROFILE: return {'state': {'input': 'string'}}
    if selected == sdk_entry_profile.PROFILE:  # foundry_entry.run(value): one text, or a CrewAI crew's named text inputs
        keys = (admission or {}).get('entry_facts', {}).get('keys')
        return {k: 'string' for k in keys} if keys else 'string'
    return {'input': 'string'}  # LangGraph graph state, including the exact facilities document


def schema_of(envelope, limit):
    if envelope == 'string': return {'type': 'string', 'maxLength': limit}
    need(type(envelope) is dict and envelope, 'ENVELOPE_UNSUPPORTED')
    return {'type': 'object', 'properties': {k: schema_of(v, limit) for k, v in envelope.items()}, 'required': sorted(envelope), 'additionalProperties': False}


def strict(schema):
    """True when every object schema, however nested, refuses undeclared properties and requires all declared ones."""
    if type(schema) is not dict: return False
    if schema.get('type') == 'string': return set(schema) == {'type', 'maxLength'} and type(schema['maxLength']) is int and schema['maxLength'] > 0
    return (schema.get('type') == 'object' and set(schema) == {'type', 'properties', 'required', 'additionalProperties'} and schema['additionalProperties'] is False
            and type(schema['properties']) is dict and schema['properties'] and schema['required'] == sorted(schema['properties'])
            and all(strict(child) for child in schema['properties'].values()))


def derive(admission, limit, *, original_tree, candidate_tree, producer_revision, plan_sha256, report_sha256, pyproject, input_rules, shield_review, output_guard=None, max_turns=None, agent_policy=None):
    """Every policy field except policy_id and the two timestamps, from reviewed facts only.

    `input_rules` is the plan's optional input rule (None when off); `shield_review` is the candidate security review status."""
    selected = admission.get('profile')
    need(selected in ENTRYPOINTS, 'PROFILE_UNSUPPORTED')
    need(type(limit) is int and limit > 0, 'LIMIT_INVALID')
    rules.selected({'input_rules': input_rules})
    need(shield_review in ('REVIEWED', 'NOT_RUN'), 'SHIELD_REVIEW_INVALID')
    kind = ENTRYPOINTS[selected]; input_schema = schema_of(envelope_of(selected, limit, admission), limit)
    tools = [{'name': TOOL_NAME, 'args_schema': input_schema, 'risk': 'low', 'effects': 'none in the admitted pure grammar',
              'requires_human_confirmation': False, 'egress_allowlist': []}] if kind == 'sdk_tool' else []
    policy = {
        'schema': SCHEMA,
        'subject': {'profile': selected, 'platform': admission['platform'], 'platform_version': admission['version'],
                    'source_tree_sha256': original_tree, 'candidate_tree_sha256': candidate_tree, 'producer_revision': producer_revision},
        'approval': {'plan_sha256': plan_sha256, 'scope': 'the exact reviewed plan and its static delivery only', 'single_use': True, 'approval_transferred': False},
        'default': 'deny',
        # The rule is enforced by the guard in the candidate source; Studio may enforce it again at the call boundary.
        'entrypoint': dict({'kind': kind, 'input_schema': input_schema}, **({'input_rules': input_rules} if input_rules else {})),
        'tools': tools,
        # Per invocation. The admitted grammars contain no model call, subprocess or network effect.
        'budgets': {'llm_calls': 0, 'tool_calls': len(tools), 'subprocess_spawns': 0},
        'network': {'egress': 'none', 'egress_allowlist': []},
        'isolation': {'min_level': 'L2', 'filesystem': {'root': 'read-only', 'writable': []}},
        'kill_switch': {'fallback_mode': 'refuse'},
        'studio_defined': list(STUDIO_DEFINED),
        'dependencies': {'pyproject_sha256': digest(pyproject), 'sbom': None},
        'evidence': {'plan_sha256': plan_sha256, 'report_sha256': report_sha256, 'verification_level': 'STATIC_ONLY', 'security_review': shield_review},
        'enforcement': ENFORCEMENT,
        'signature': {'status': SIGNATURE_STATUS, 'key_custody': 'organization signer outside Foundry; Foundry holds no private key'},
        'unverified': list(UNVERIFIED) + ([SHIELD_NOT_RUN] if shield_review == 'NOT_RUN' else []),
    }
    if agent_policy is not None:
        from .agent_policy import check
        policy['entrypoint']['agent_policy'] = check(admission, agent_policy)
    if max_turns is not None:
        sdk_entry_profile.validate_turns(admission.get('entry_facts', {}), max_turns)
        policy['entrypoint']['max_turns'] = max_turns
    if output_guard is not None:
        need(selected in profile.TOOL_PROFILES or selected in (raw_profile.PROFILE, sdk_entry_profile.PROFILE), 'OUTPUT_GUARD_PROFILE')
        profile.output_rules.selected({'output_guard': output_guard})
        policy['entrypoint']['output_guard'] = output_guard
        if selected == sdk_entry_profile.PROFILE:
            policy['entrypoint']['output_schema'] = {'type': 'string', 'maxLength': output_guard['max_chars_per_value']}
    if selected in (sealed_profile.PROFILE, sdk_entry_profile.PROFILE):
        # Sealed nodes may call models, tools, programs and networks; nothing here bounds them, and the policy says so.
        unbounded = 'NOT_BOUNDED: sealed nodes NOT_INSPECTED'
        policy['budgets'] = {'llm_calls': unbounded, 'tool_calls': unbounded, 'subprocess_spawns': unbounded}
        policy['network'] = {'egress': 'NOT_INSPECTED: sealed nodes', 'egress_allowlist': []}
        policy['unverified'] = policy['unverified'] + ['sealed_nodes']
    return policy


def request_for(policy, policy_sha256):
    return {'schema': REQUEST_SCHEMA, 'policy_id': policy['policy_id'], 'policy_sha256': policy_sha256,
            'subject': {k: policy['subject'][k] for k in ('source_tree_sha256', 'candidate_tree_sha256', 'producer_revision')},
            'approval_plan_sha256': policy['approval']['plan_sha256'],
            'evidence': {'plan_sha256': policy['evidence']['plan_sha256'], 'report_sha256': policy['evidence']['report_sha256']},
            'requested_at': policy['issued_at']}


def build(admission, limit, *, now=None, policy_id=None, **facts):
    """Bytes of runtime-policy.json and signing-request.json. Refuses rather than emit a policy that verify() would refuse."""
    now = (now or datetime.datetime.now(datetime.timezone.utc)).replace(microsecond=0)
    policy = dict(derive(admission, limit, **facts), policy_id=policy_id or uuid.uuid4().hex, issued_at=now.isoformat(), expires_at=(now + LIFETIME).isoformat())
    envelope = {'policy': policy, 'sha256': signed_digest(policy)}
    files = {POLICY_FILE: canonical(envelope), REQUEST_FILE: canonical(request_for(policy, envelope['sha256']))}
    verify(files, admission, limit, **facts)
    return files


def parsed(raw):
    try: data = json_bytes(raw)
    except Exception as exc: raise Blocked('RUNTIME_POLICY_JSON_INVALID') from exc
    need(type(data) is dict and raw == canonical(data), 'JSON_NOT_CANONICAL')
    return data


def instant(value):
    need(type(value) is str, 'TIME_INVALID')
    try: moment = datetime.datetime.fromisoformat(value)
    except ValueError as exc: raise Blocked('RUNTIME_POLICY_TIME_INVALID') from exc
    need(moment.tzinfo is not None and moment.utcoffset() == datetime.timedelta(0) and moment.microsecond == 0 and moment.isoformat() == value, 'TIME_INVALID')
    return moment


def walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from walk(item)
    elif isinstance(value, list):
        for item in value: yield from walk(item)


def verify(files, admission, limit, **facts):
    """Admit the two policy files against facts re-derived by the caller; returns the policy. Static only: expiry is Studio's check."""
    need(type(files) is dict and all(name in files for name in FILES), 'FILES_MISSING')
    envelope = parsed(files[POLICY_FILE])
    need(set(envelope) == {'policy', 'sha256'} and type(envelope['policy']) is dict and type(envelope['sha256']) is str, 'ENVELOPE_SHAPE')
    policy = envelope['policy']
    need(envelope['sha256'] == signed_digest(policy), 'DIGEST_MISMATCH')
    need(set(policy) == POLICY_KEYS and policy['schema'] == SCHEMA, 'SHAPE_UNSUPPORTED')
    need(type(policy['policy_id']) is str and ID.fullmatch(policy['policy_id']), 'ID_INVALID')
    need(instant(policy['expires_at']) - instant(policy['issued_at']) == LIFETIME, 'LIFETIME_INVALID')
    for key, value in walk(policy): need(key not in AUTHORITY_KEYS or value is False, 'AUTHORITY_INFLATION')
    need(policy['default'] == 'deny', 'DEFAULT_NOT_DENY')
    need(strict(policy['entrypoint'].get('input_schema') if type(policy['entrypoint']) is dict else None)
         and type(policy['tools']) is list and all(type(t) is dict and strict(t.get('args_schema')) for t in policy['tools']), 'SCHEMA_NOT_STRICT')
    need(type(policy['unverified']) is list and policy['unverified'], 'UNVERIFIED_EMPTY')
    need(policy['enforcement'] == ENFORCEMENT and type(policy['signature']) is dict and policy['signature'].get('status') == SIGNATURE_STATUS, 'STATUS_INFLATED')
    expected = derive(admission, limit, **facts)
    need(canonical({k: v for k, v in policy.items() if k in expected}) == canonical(expected), 'NOT_DERIVED_FROM_REVIEW')
    request = parsed(files[REQUEST_FILE])
    need(set(request) == REQUEST_KEYS and request == request_for(policy, envelope['sha256']), 'SIGNING_REQUEST_MISMATCH')
    need(all(type(v) is str and HEX.fullmatch(v) for v in (request['policy_sha256'], request['approval_plan_sha256'])), 'SIGNING_REQUEST_MISMATCH')
    return policy
