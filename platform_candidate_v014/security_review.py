"""Security review of an admitted source and of its candidate, derived from the pinned AgentShield static report and from
Foundry's own source check (foundry/source_check.py) that runs with it.

Shield's project-posture findings are text heuristics (for example "no audit_logs/ directory"). Foundry never edits a
package to make them disappear. Each finding in the reviewed table gets one disposition that names the control which
actually answers it: a candidate change, a field of the exported runtime policy, or a numbered Studio obligation
(STUDIO_OBLIGATIONS, also listed in docs/RUNTIME_POLICY_BUNDLE.md). Findings without such a control stay OPEN for the
approver. NEEDS_APPROVAL (the ACCEPTABLE table) names a risk of calling a program or the network that nothing here
contains: the approval of the plan accepts it. BLOCKING stops the approval, the recheck, and with it every export:
  - a finding at MEDIUM or above that neither table covers, and every source check finding,
  - every MEDIUM-or-above finding when the pinned Shield is not the reviewed version,
  - any finding the candidate adds to those of the admitted source (line numbers are not compared),
  - a Shield verdict other than PASS, unless NEEDS_APPROVAL findings alone explain a FAIL, and a BLOCKED source review (it stays blocked on the candidate).
  - Shield is installed but did not finish (timeout, crash, changed files): the input itself can cause that.
When Shield is not installed the review is NOT_RUN; the export then names `shield_static_review` as unverified.
Shield that ran on the source but not on the candidate blocks, because the added-finding gate cannot be evaluated.
The plan carries the source review, so the exact approval covers it; the recheck report carries the candidate review.
"""
from collections import Counter
from . import runtime_policy
from .dependencies import Blocked

SCHEMA = 'foundry-security-review/2'
REVIEWED_SHIELD = '0.3.2'
SEVERITIES = ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'INFO')
BLOCKING_FROM = SEVERITIES.index('MEDIUM')
DISPOSITIONS = ('BLOCKING', 'NEEDS_APPROVAL', 'OPEN', 'DELEGATED_TO_STUDIO', 'ADDRESSED_BY_PACKAGE', 'ADDRESSED_BY_CANDIDATE')
STATUSES = ('REVIEWED', 'BLOCKED', 'NOT_RUN')
SOURCE_CHECK = 'FOUNDRY_SOURCE_CHECK'  # row category of Foundry's own check
STUDIO_OBLIGATIONS = {
    1: 'refuse to run on an envelope digest mismatch, expiry, revocation, or a missing, invalid or untrusted signature',
    2: 'default deny: refuse to register or call any tool not listed in tools',
    3: 'check every call argument against its args_schema and the approved scope',
    4: 'stop when a budget or loop limit is exceeded',
    5: 'refuse to run in an environment below isolation.min_level',
    6: 'record every refusal with a structured code',
    7: 'stop within the Studio-defined max_stop_seconds and switch to kill_switch.fallback_mode',
    8: 'only narrow the policy; widening it requires a new Foundry review',
}
# (category, title) as AgentShield 0.3.2 reports them -> (disposition, basis, note).
# Basis references: candidate:input_guard (recheck report), policy:/<path> (runtime-policy.json policy), studio:<n>.
TABLE = {
    ('EXCESSIVE_AGENCY', 'No runtime guard module detected'): (
        'DELEGATED_TO_STUDIO', ('candidate:input_guard', 'policy:/default', 'studio:2', 'studio:3'),
        'The candidate validates its own input; tool permissions at run time are enforced by Studio under the policy.'),
    ('TOOL_MISUSE', 'No tool registry / contract catalog detected'): (
        'ADDRESSED_BY_PACKAGE', ('policy:/tools', 'policy:/default'),
        'runtime-policy.json is the tool contract catalog; every tool it does not list is denied.'),
    ('EXCESSIVE_AGENCY', 'No declared autonomy level / HITL boundary detected'): (
        'OPEN', ('policy:/approval',),
        'The approval covers this static delivery only; no autonomy level for run time is declared.'),
    ('OBSERVABILITY_GAP', 'No audit log directory detected'): (
        'DELEGATED_TO_STUDIO', ('studio:6',), 'Studio records refusals; the source keeps no log of its own.'),
    ('OBSERVABILITY_GAP', 'No checkpoint / resume mechanism detected'): (
        'OPEN', (), 'Foundry delivers source only; whatever state the agent keeps, and checkpoints for it, are outside this delivery.'),
    ('OBSERVABILITY_GAP', 'No golden set / security regression suite detected'): (
        'OPEN', (), 'Fixtures, when present, check the function only; they are not an attack suite.'),
    ('SECURITY_MISCONFIGURATION', 'No progressive rollout / rollback path detected'): (
        'DELEGATED_TO_STUDIO', ('policy:/kill_switch', 'studio:7'), 'Rollout and rollback belong to Studio deployment.'),
    ('SUPPLY_CHAIN', 'No dependency lock file detected'): (
        'OPEN', ('policy:/dependencies/pyproject_sha256',),
        'Only the pyproject digest is pinned; there is no lock file or SBOM (the policy lists sbom as unverified).'),
}
# (category, title) -> (highest severity the approver may accept, basis, note, Korean note). Only the missing-control findings
# and the shell-free argument-list call an agent gets for calling a model program or a network address are here.
# Shell commands, eval, unsafe loaders, secrets and unknown findings are not: they stay BLOCKING.
ACCEPTABLE = {
    ('EXCESSIVE_AGENCY', 'No execution sandbox configuration detected'): (
        'HIGH', ('policy:/isolation', 'studio:5'), 'It runs programs. Foundry does not sandbox them; the policy asks Studio for isolation.',
        '프로그램을 실행합니다. Foundry는 격리하지 않으며, 격리는 실행 정책으로 Studio에 요구합니다.'),
    ('DATA_LEAKAGE', 'No network egress control detected'): (
        'MEDIUM', ('policy:/network', 'studio:2'), 'It calls the network. Foundry does not limit the addresses it can reach.',
        '네트워크를 호출합니다. 어디로 보내는지 Foundry는 제한하지 않습니다.'),
    ('TOOL_MISUSE', 'No idempotency key mechanism detected'): (
        'MEDIUM', ('policy:/tools', 'studio:2'), 'It looks like it writes or sends something; a retry can repeat that.',
        '쓰거나 보내는 동작이 있어 보이며, 재시도하면 같은 동작이 반복될 수 있습니다.'),
    ('TOOL_MISUSE', 'Argument-injection surface in hardened subprocess call'): (
        'LOW', ('policy:/isolation', 'studio:5'), 'An input reaches a program argument (no shell); one that starts with "-" can act as an option.',
        "입력이 프로그램 인자로 들어갑니다(셸 없음). '-'로 시작하는 입력은 옵션으로 읽힐 수 있습니다."),
}
DATA_FLOW = 'FOUNDRY_DATA_FLOW'  # row category of Foundry's data-path notes (source_check.data_flow): accepted knowingly, never blocking
ACCEPTABLE.update({
    (DATA_FLOW, 'SQL text that is not fixed in the source'): (
        'MEDIUM', (), 'SQL text is built at run time; if a model or a user writes it, it can read or change data the agent can reach.',
        'SQL 문장이 실행 중에 만들어집니다. 모델이나 사용자가 쓴 SQL이면 에이전트가 닿는 데이터를 읽거나 바꿀 수 있습니다.'),
    (DATA_FLOW, 'Network address decided at run time'): (
        'MEDIUM', ('policy:/network',), 'The address comes from run-time values; what it returns can carry instructions to a model (prompt injection).',
        '주소가 실행 중에 정해집니다. 받아 온 내용에 모델을 향한 지시가 섞일 수 있습니다(프롬프트 주입).'),
})
FAIL_CATEGORIES = ('UNSAFE_CODE_GENERATION', 'DATA_LEAKAGE')  # Shield fails these from MEDIUM, every other category from HIGH


def loop_metrics(fixtures, review):
    """Two binary proxies for the local fixture analysis, never a live quality or safety score."""
    if (not isinstance(fixtures, dict) or fixtures.get('status') != 'FIXTURE_EQUIVALENT'
            or fixtures.get('fixture_execution_performed') is not True
            or review.get('status') != 'REVIEWED' or review.get('baseline') != 'COMPARED'):
        return None
    cases = fixtures.get('cases')
    if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) for c in cases):
        return None
    matched = all(c.get(k) is True for c in cases for k in
                  ('preserved_on_fixture', 'baseline_matches_oracle', 'candidate_matches_oracle'))
    resolved = all(review['counts'].get(k) == 0 for k in
                   ('BLOCKING', 'NEEDS_APPROVAL', 'DELEGATED_TO_STUDIO', 'OPEN'))
    return {'quality': int(matched), 'safety': int(resolved)}


def need(condition, code):
    if not condition: raise Blocked('SECURITY_REVIEW_' + code)


def available(profile_id):
    """Basis kinds that exist for this profile: profiles without an A runtime policy (closed-JSON B) have none."""
    return ('candidate', 'policy', 'studio') if profile_id in runtime_policy.ENTRYPOINTS else ()


def observed(shield):
    """Shield findings of an observed report, or None when Shield did not run. A malformed observed report, or one without the
    source check that always runs with it, is refused."""
    if type(shield) is not dict or shield.get('status') != 'observed': return None
    raw = shield.get('raw')
    findings = raw.get('findings') if type(raw) is dict else None
    need(type(findings) is list and all(type(f) is dict for f in findings), 'SHIELD_REPORT_MALFORMED')
    need(type(shield.get('source_check')) is list, 'SOURCE_CHECK_MALFORMED')
    return findings


def unfinished(shield):
    return type(shield) is dict and shield.get('status') != 'observed' and 'installed' in shield


def row_of(finding, reviewed, kinds):
    location = finding.get('location')
    row = {'category': finding.get('category'), 'title': finding.get('title'),
           'path': location.get('path') if type(location) is dict else None, 'shield_id': finding.get('id'),
           'severity': finding.get('severity') if finding.get('severity') in SEVERITIES else 'CRITICAL'}  # unknown severity fails closed
    need(all(type(row[k]) is str for k in ('category', 'title', 'path', 'shield_id')), 'SHIELD_REPORT_MALFORMED')
    entry = TABLE.get((row['category'], row['title'])) if reviewed else None
    accept = ACCEPTABLE.get((row['category'], row['title'])) if reviewed else None
    if accept and SEVERITIES.index(row['severity']) >= SEVERITIES.index(accept[0]) and all(b.split(':')[0] in kinds for b in accept[1]):
        return dict(row, disposition='NEEDS_APPROVAL', basis=list(accept[1]), note=accept[2])
    if entry is None:
        blocks = SEVERITIES.index(row['severity']) <= BLOCKING_FROM
        reason = 'not in the reviewed disposition table' if reviewed else 'Shield version is not the reviewed ' + REVIEWED_SHIELD
        return dict(row, disposition='BLOCKING' if blocks else 'OPEN', basis=[], note=reason)
    disposition, basis, note = entry
    missing = [b for b in basis if b.split(':')[0] not in kinds]
    if missing:  # the named control does not exist for this profile, so nothing answers the finding
        return dict(row, disposition='OPEN', basis=[], note=note + ' Not available for this profile: ' + ', '.join(missing) + '.')
    return dict(row, disposition=disposition, basis=list(basis), note=note)


def source_row(finding):
    """One source check finding: always HIGH and BLOCKING, whatever the Shield version or profile."""
    need(type(finding) is dict and all(type(finding.get(k)) is str for k in ('path', 'title', 'evidence')) and type(finding.get('line')) is int, 'SOURCE_CHECK_MALFORMED')
    return {'category': SOURCE_CHECK, 'title': finding['title'], 'path': finding['path'], 'shield_id': 'line %d' % finding['line'], 'severity': 'HIGH',
            'disposition': 'BLOCKING', 'basis': [], 'note': 'Foundry source check, line %d: %s' % (finding['line'], finding['evidence'])}


def flow_row(finding, kinds):
    """One data-path note: NEEDS_APPROVAL at MEDIUM; an unknown title or a malformed note is refused like a malformed report."""
    need(type(finding) is dict and all(type(finding.get(k)) is str for k in ('path', 'title', 'evidence')) and type(finding.get('line')) is int
         and (DATA_FLOW, finding['title']) in ACCEPTABLE, 'SOURCE_CHECK_MALFORMED')
    severity, basis, note, _ = ACCEPTABLE[(DATA_FLOW, finding['title'])]
    return {'category': DATA_FLOW, 'title': finding['title'], 'path': finding['path'], 'shield_id': 'line %d' % finding['line'], 'severity': severity,
            'disposition': 'NEEDS_APPROVAL', 'basis': [b for b in basis if b.split(':')[0] in kinds], 'note': note + ' (%s line %d: %s)' % (finding['path'], finding['line'], finding['evidence'])}


def summarize(rows, shield_version, reasons=()):
    """`reasons` are blocking causes that are not single findings (a Shield FAIL verdict, a blocked source review)."""
    rank = lambda r: (DISPOSITIONS.index(r['disposition']), SEVERITIES.index(r['severity']), r['category'], r['title'], r['path'], r['shield_id'])
    rows = sorted(rows, key=rank)
    counts = Counter(r['disposition'] for r in rows)
    return {'schema': SCHEMA, 'status': 'BLOCKED' if counts['BLOCKING'] or reasons else 'REVIEWED', 'shield_version': shield_version,
            'table_reviewed_for': 'AgentShield ' + REVIEWED_SHIELD, 'counts': {d: counts[d] for d in DISPOSITIONS},
            'severity_counts': {s: sum(r['severity'] == s for r in rows) for s in SEVERITIES}, 'reasons': list(reasons), 'findings': rows}


def not_run():
    return {'schema': SCHEMA, 'status': 'NOT_RUN', 'shield_version': None, 'table_reviewed_for': 'AgentShield ' + REVIEWED_SHIELD,
            'counts': {d: 0 for d in DISPOSITIONS}, 'severity_counts': {s: 0 for s in SEVERITIES}, 'reasons': [], 'findings': []}


def review(shield, profile_id):
    """Disposition table of one Shield check (`cores.shield` result) for the admitted profile.

    A Shield verdict other than PASS blocks, whatever the dispositions of its findings (AgentShield reports PASS or FAIL),
    unless every finding that makes Shield fail is NEEDS_APPROVAL."""
    findings = observed(shield)
    if findings is None: return summarize([], None, ['AgentShield is installed but did not finish its check']) if unfinished(shield) else not_run()
    version = shield.get('version')
    reviewed = type(version) is str and version.split('+')[0] == REVIEWED_SHIELD
    kinds = available(profile_id); verdict = shield['raw'].get('status')
    rows = [row_of(f, reviewed, kinds) for f in findings]
    causes = [r for r in rows if SEVERITIES.index(r['severity']) <= SEVERITIES.index('MEDIUM' if r['category'] in FAIL_CATEGORIES else 'HIGH')]
    explained = verdict == 'FAIL' and causes and all(r['disposition'] == 'NEEDS_APPROVAL' for r in causes)
    reasons = [] if verdict == 'PASS' or explained else ['AgentShield verdict ' + (verdict if type(verdict) is str else 'missing')]
    flows = shield.get('data_flow', [])  # absent in reviews recorded before data-path notes existed
    need(type(flows) is list, 'SOURCE_CHECK_MALFORMED')
    return summarize(rows + [source_row(f) for f in shield['source_check']] + [flow_row(f, kinds) for f in flows], version if type(version) is str else None, reasons)


def recheck(source_review, candidate_shield, profile_id):
    """Candidate review. Compared with the source review when both ran: an added finding is BLOCKING.
    A BLOCKED source review keeps the candidate review BLOCKED even when the candidate report no longer shows the cause."""
    need(type(source_review) is dict and source_review.get('schema') == SCHEMA and source_review.get('status') in STATUSES, 'MISSING')
    result = review(candidate_shield, profile_id)
    if source_review['status'] == 'NOT_RUN': return dict(result, baseline='SOURCE_NOT_RUN')
    # Shield ran on the source but not on the candidate: the added-finding gate cannot be evaluated, so it blocks.
    if result['status'] == 'NOT_RUN':
        return dict(result, status='BLOCKED', baseline='CANDIDATE_NOT_RUN', reasons=['AgentShield ran on the source but not on the candidate'])
    key = lambda r: (r['category'], r['title'], r['path'])
    allowed = Counter(key(r) for r in source_review['findings']); seen = Counter(); rows = []
    for row in sorted(result['findings'], key=lambda r: key(r) + (r['shield_id'],)):
        seen[key(row)] += 1
        rows.append(row if seen[key(row)] <= allowed[key(row)] else dict(row, disposition='BLOCKING', basis=[], note='added by the candidate'))
    reasons = result['reasons'] + (['the admitted source review is BLOCKED'] if source_review['status'] == 'BLOCKED' else [])
    return dict(summarize(rows, result['shield_version'], reasons), baseline='COMPARED')


def blocking(result):
    return '; '.join(result['reasons'] + [r['severity'] + ' ' + r['title'] + ' (' + r['path'] + ')' for r in result['findings'] if r['disposition'] == 'BLOCKING'])


def need_open(plan):
    """Refuse a plan whose source review is BLOCKED: its recheck and export would be refused anyway."""
    found = plan.get('checks', {}).get('security_review')
    if type(found) is dict and found.get('status') == 'BLOCKED': raise Blocked('SECURITY_REVIEW_BLOCKING: ' + blocking(found))


def verify_package(plan, report, profile_id):
    """Consumer check: both reviews re-derive from the Shield reports recorded beside them, and nothing blocks."""
    checks = plan.get('checks')
    need(type(checks) is dict and 'security_review' in checks and 'security_review' in report, 'MISSING')
    need(checks['security_review'] == review(checks.get('shield'), profile_id), 'NOT_DERIVED')
    need(report['security_review'] == recheck(checks['security_review'], report.get('shield_candidate'), profile_id), 'NOT_DERIVED')
    need(report['security_review']['status'] != 'BLOCKED', 'BLOCKING')
    return report['security_review']


# On screen, the recorded DELEGATED_TO_STUDIO disposition and its studio:<n> basis read as the runtime that runs the exported
# package (AITHOR Studio, or any runtime that enforces runtime-policy.json). Only the text changes: the recorded review keeps
# its schema, so packages exported before still re-derive and verify.
SHOWN = {'DELEGATED_TO_STUDIO': 'DELEGATED_TO_RUNTIME'}


def shown(line):
    return (line.replace('DELEGATED_TO_STUDIO', SHOWN['DELEGATED_TO_STUDIO']).replace('studio:', 'runtime:')
            .replace('enforced by Studio', 'enforced by the runtime').replace('Studio records', 'The runtime records')
            .replace('belong to Studio deployment', 'belong to the runtime that deploys the package')
            .replace('asks Studio for', 'asks the runtime for').replace('Studio에 요구', '실행 환경에 요구'))


def text(result, lang):
    """Approval-screen summary. BLOCKING, NEEDS_APPROVAL and OPEN come first; finding titles stay in Shield's own words."""
    ko = lang == 'ko'
    if result is None: return ('보안 심사: 이 계획에 기록되지 않았습니다.' if ko else 'Security review: not recorded in this plan.') + '\n'
    if result['status'] == 'NOT_RUN':
        return ('보안 심사: NOT_RUN — AgentShield가 설치되지 않았습니다. '
                '내보내는 실행 정책은 shield_static_review를 미검증으로 표시합니다.\n' if ko else
                'Security review: NOT_RUN — AgentShield is not installed. '
                'The exported runtime policy lists shield_static_review as unverified.\n')
    counts = ' · '.join(SHOWN.get(d, d) + ' ' + str(result['counts'][d]) for d in DISPOSITIONS if result['counts'][d])
    head = ('보안 심사' if ko else 'Security review') + ' (AgentShield ' + (result['shield_version'] or '-') + '): ' + result['status'] + (' — ' + counts if counts else '')
    if result['status'] == 'BLOCKED':
        head += ' — ' + ('차단 사유가 있어 재검사와 내보내기가 거부됩니다.' if ko else 'blocking causes stop the recheck and every export.')
        head += ''.join('\n  [BLOCKING] ' + reason for reason in result['reasons'])
    elif result['counts']['NEEDS_APPROVAL']:
        head += ' — ' + ('승인하면 아래 [NEEDS_APPROVAL] 위험을 받아들이는 것입니다.' if ko else 'approving accepts the [NEEDS_APPROVAL] risks below.')
    note = lambda r: (ACCEPTABLE[(r['category'], r['title'])][3] + (' (%s %s)' % (r['path'], r['shield_id'].replace('line', '줄')) if r['category'] == DATA_FLOW else '')
                      if ko and r['disposition'] == 'NEEDS_APPROVAL' else r['note'])
    lines = [shown('  [' + r['disposition'] + '] ' + r['severity'] + ' ' + r['title'] + ' — ' + note(r) + (' (' + ', '.join(r['basis']) + ')' if r['basis'] else ''))
             for r in result['findings']]
    return '\n'.join([head] + lines) + '\n'
