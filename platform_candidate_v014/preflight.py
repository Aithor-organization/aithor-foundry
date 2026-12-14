"""Review host readiness and optional evidence without starting the SDK."""
import datetime
import os
import platform
import sys
from pathlib import Path

from . import policy_signature, runtime_policy, consumer, sdk_delivery, sdk_targets
from .dependencies import Blocked, read_file


def check(row, *, check_env=False, venv=None, wheelhouse=None, signature=None, public_key=None, revoked_keys=None):
    if not row['export_path'] or not row['export_pins']:
        raise Blocked('PREFLIGHT_NEEDS_PINNED_A_EXPORT')
    if bool(venv) != bool(wheelhouse):
        raise Blocked('PREFLIGHT_NEEDS_VENV_AND_WHEELHOUSE_TOGETHER')
    if (signature is None) != (public_key is None) or (revoked_keys is not None and signature is None):
        raise Blocked('PREFLIGHT_SIGNATURE_AND_PIN_REQUIRED')
    package = consumer.consume(row['export_path'], row['export_pins'])
    report = _common(package, check_env, venv, wheelhouse)
    issues = report['issues']
    policy = dict(package['runtime_policy'])
    now = datetime.datetime.now(datetime.timezone.utc)
    policy['detached_signature'] = {'status': 'NOT_CHECKED'}
    if signature is not None:
        try:
            raw = read_file(Path(signature).expanduser().absolute())
        except OSError as exc:
            raise Blocked('PREFLIGHT_SIGNATURE_UNREADABLE') from exc
        policy['detached_signature'] = policy_signature.check(policy, raw, public_key, now)
        if revoked_keys is not None:
            from .dependencies import json_bytes, digest
            try:
                data = read_file(Path(revoked_keys).expanduser().absolute())
            except OSError as exc:
                raise Blocked('PREFLIGHT_REVOCATIONS_UNREADABLE') from exc
            ids = json_bytes(data)
            if (type(ids) is not list or len(ids) > 4096
                    or not all(type(k) is str and policy_signature.HEX32.fullmatch(k) for k in ids)
                    or len(ids) != len(set(ids))):
                raise Blocked('PREFLIGHT_REVOCATIONS_INVALID')
            signed = policy['detached_signature']
            if signed['key_id'] in ids:
                raise Blocked('PREFLIGHT_SIGNING_KEY_REVOKED')
            signed.update(revocation='NOT_IN_LOCAL_LIST', revocations_sha256=digest(data))
    policy['expiry_checked'] = True
    policy['checked_at'] = now.isoformat()
    if now >= runtime_policy.instant(policy['expires_at']):
        issues.append('RUNTIME_POLICY_EXPIRED')
    if now < runtime_policy.instant(policy['issued_at']):
        issues.append('RUNTIME_POLICY_NOT_YET_VALID')
    report.update(schema='foundry-preflight/1', status='ATTENTION' if issues else 'CHECKS_PASSED',
                  tree_sha256=package['trees']['whole'], fixture_status=package['fixture_status'], runtime_policy=policy)
    return report


def handoff(engine, job, **options):
    """Require local evidence and current checks before routing a copy to an operator."""
    with engine.lock:
        engine._intact()
        row, _, _ = engine.bound(job, fresh_source=False)
        if (row['ledger_state'] != 'EXPORTED' or not row['export_pins']
                or row['plan_hash'] != row['export_pins']['plan_sha256']):
            raise Blocked('PREFLIGHT_EVIDENCE_REQUIRES_EXPORT')
        report = check(row, **options)
        checks = row['payload']['checks']
        issues = report['issues']
        signed = report['runtime_policy']['detached_signature']
        if signed['status'] != 'VALID':
            issues.append('POLICY_SIGNATURE_REQUIRED')
        if signed.get('revocation') != 'NOT_IN_LOCAL_LIST':
            issues.append('REVOCATION_CHECK_REQUIRED')
        if report['environment']['status'] != 'NAMES_ONLY':
            issues.append('ENVIRONMENT_CHECK_REQUIRED')
        if report['sdk']['files'] != 'VERIFIED':
            issues.append('VERIFIED_SDK_REQUIRED')
        if 'readiness' not in checks:
            issues.append('BEFORE_APPROVAL_CHECK_REQUIRED')
        proof = checks.get('dynamic_preview')
        if proof is None:
            issues.append('DOCKER_PREVIEW_REQUIRED')
        else:
            attempts = engine.sdk_checks(proof['previous_job'])
            if not any(item['attempt'] == proof['attempt'] and item.get('source') == 'preview'
                       and item.get('reviewed_plan') == proof['previous_plan']
                       and item.get('file_sha256') == proof['result_sha256']
                       and item.get('observed_now') == 'UNCHANGED'
                       and item.get('outcome') == 'GUARD_OBSERVED_IN_CONTAINER' for item in attempts):
                raise Blocked('PREFLIGHT_OBSERVATION_MISMATCH')
        report.update(status='ATTENTION' if issues else 'CHECKS_PASSED',
                      handoff_evidence='INCOMPLETE' if issues else 'COMPLETE',
                      plan_hash=row['plan_hash'])
        return report


def _common(package, check_env, venv, wheelhouse):
    if bool(venv) != bool(wheelhouse):
        raise Blocked('PREFLIGHT_NEEDS_VENV_AND_WHEELHOUSE')
    host = {'os': sys.platform, 'machine': platform.machine(), 'review_python': platform.python_version()}
    target = sdk_targets.for_profile(package['profile'])
    issues = []
    sdk = {'target': target, 'files': 'NOT_CHECKED'}
    if target is None:
        issues.append('NO_INSTALLED_SDK_TARGET')
    else:
        sdk.update(required_os='linux', required_machine='x86_64', required_cpython=sdk_targets.get(target)['python'])
        if host['os'] != 'linux' or host['machine'].lower() not in ('amd64', 'x86_64'):
            issues.append('SDK_HOST_UNSUPPORTED')
        if venv:
            env = sdk_delivery.environment(venv, read_file(sdk_targets.lock_path(target)), wheelhouse, target)
            sdk.update(files='VERIFIED', lock_sha256=env['lock_sha256'], wheels=env['wheels_verified_by_lock_hash'],
                       venv_python=env['python']['pyvenv_version'], limitations=env['not_bound'])
        else:
            issues.append('SDK_FILES_NOT_CHECKED')
    security = package['security_review']['status']
    if security != 'REVIEWED':
        issues.append('SECURITY_REVIEW_REQUIRED')
    review = package['diagnostics']
    names = {'status': 'NOT_CHECKED'}
    if not review:
        issues.append('STATIC_DIAGNOSTICS_UNAVAILABLE')
    else:
        scan = review['candidate']
        if scan['unparsed_count'] or scan['environment_count'] > len(scan['environment_names']):
            issues.append('STATIC_SCAN_INCOMPLETE')
        if check_env:
            # Iterate keys only. Even an empty value counts as present.
            missing = sorted(set(scan['environment_names']) - set(os.environ))
            names.update(status='NAMES_ONLY', checked=len(scan['environment_names']), missing=missing)
            if missing:
                issues.append('ENVIRONMENT_NAMES_MISSING')
        elif scan['environment_count']:
            issues.append('ENVIRONMENT_NAMES_NOT_CHECKED')
        if review['unpinned_dependencies']:
            issues.append('UNPINNED_DEPENDENCIES')
        if scan['network_candidates'] or scan['write_candidates']:
            issues.append('REVIEW_EFFECT_PERMISSIONS')
    return dict(profile=package['profile'], host=host, sdk=sdk, security_review=security, issues=issues,
                environment=names, agent_execution='NOT_RUN', release_authorized=False)


def preview(plan, *, check_env=False, venv=None, wheelhouse=None):
    """Check the proposed bytes. Signatures, validity dates and export pins do not exist yet."""
    report = _common(dict(profile=plan['profile'], diagnostics=plan.get('diagnostics'),
                          security_review=plan['checks']['security_review']), check_env, venv, wheelhouse)
    report.update(schema='foundry-review-preflight/1', stage='BEFORE_APPROVAL',
                  candidate_hash=plan['candidate_hash'], status='ATTENTION' if report['issues'] else 'CHECKS_PASSED',
                  fixture_status=plan['checks']['fixture_status'], runtime_policy={'status': 'NOT_ISSUED'})
    return report


def summary(report, lang='en'):
    ko = lang == 'ko'
    title = '승인 전 환경 점검' if ko else 'Before approval'
    lines = [title + ' · ' + report['status'],
             'Host %(os)s %(machine)s · Python %(review_python)s' % report['host'],
             'SDK %s · %s' % (report['sdk']['target'] or '—', report['sdk']['files'])]
    if report['environment'].get('missing'):
        lines.append(('누락된 환경 변수 이름 ' if ko else 'Missing names ') + ', '.join(report['environment']['missing']))
    lines.extend(report['issues'])
    lines.append('실행 정책 발급 전 · 배포 권한 없음' if ko else 'Runtime policy not issued. No deployment authorization.')
    return '\n'.join(lines)


def text(report):
    if report.get('stage') == 'BEFORE_APPROVAL':
        return summary(report)
    host, sdk = report['host'], report['sdk']
    lines = [report['status'] + ' · ' + report['profile'],
             'Host %(os)s %(machine)s · review Python %(review_python)s' % host,
             'SDK %s · files %s' % (sdk['target'] or 'unsupported', sdk['files']),
             'Security review ' + report['security_review'] + ' · fixtures ' + report['fixture_status'],
             'Environment ' + report['environment']['status']]
    if sdk['target']:
        lines.append('Requires Linux x86_64 CPython ' + sdk['required_cpython'])
    if report['environment'].get('missing'):
        lines.append('Missing names ' + ', '.join(report['environment']['missing']))
    lines.append('Detached policy signature ' + report['runtime_policy']['detached_signature']['status'])
    if 'handoff_evidence' in report:
        lines.append('Handoff evidence ' + report['handoff_evidence'])
    lines.extend(report['issues'])
    lines.append('No agent execution or deployment authorization.')
    return '\n'.join(lines)
