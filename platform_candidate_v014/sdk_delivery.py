"""Installed-SDK delivery check of an exported Foundry A package, run in a separate isolated venv (Linux).

The package profile picks the target (sdk_targets: LangGraph graph.py; OpenAI Agents, PydanticAI or Google ADK tool.py;
CrewAI flow.py + sdk_admission.py), and with it the reviewed lock, the CPython series and how the child invokes the SDK
(INVOCATION). Profiles without a target (raw Python, facilities, closed-JSON B) are refused before anything starts. The
steps below are written for LangGraph; the other targets differ only where named (lock, files, invocation, CrewAI's
private-folder writes in sdk_targets) and in two refusals before start: a venv or wheelhouse of another target, and, for the
SDKs that wake their event loop over a local socket pair, a host that drops that data (local_wakeup).

`check(package, pins, venv, wheelhouse, output)` and its CLI are the public entrypoint. In order, and before any
interpreter of the venv starts:
  1. the new output folder must not exist and must not overlap the package, venv, wheelhouse or lock;
  2. `consumer.consume` admits the package against pins from separately reviewed evidence (static, nothing executed), and
     the bytes used below must still have that pinned tree digest;
  3. every wheel named by the hash lock must be in the wheelhouse with exactly the locked sha256; the RECORD inside each
     such wheel (covered by that hash) gives the expected sha256 of every file it installs into site-packages. The venv
     must hold exactly those files with those hashes, plus only pip's own INSTALLER/REQUESTED/RECORD metadata. The
     installed RECORD files are never trusted, startup hooks (top-level *.pth, sitecustomize, usercustomize) are refused,
     system site-packages must be off and the interpreter must be the CPython series the lock was resolved for.
Then `<venv>/bin/python -I -B -c <child bytes>` runs once with a minimal environment and a timeout. It runs the
package's original/ and source/ graph.py with the installed SDK on the package's own fixtures and on input-contract
probes. The parent judges the result against the authored oracle and the declared guard wiring. The child's audit hook
denies every network/process/file-write attempt and records its phase: an attempt while the graphs load or run makes the
result non-passing; while the SDK is imported, only urllib3's IPv6 capability probe (bind to loopback port 0 from
urllib3/util/connection.py:_has_ipv6) is tolerated, still denied, and reported as a qualification of the result. A failure after the start is reported as such (never as
NOT_RUN), its raw output is kept, and nothing is retried automatically.

Not bound or not covered: the system interpreter and stdlib (recorded by hash only), console scripts in bin/ (generated
by pip, never run by this check), the time between verification and the run, and anything the SDK does that the audit
hook does not see. Execution boundary: only graph.py bytes that passed the exact-AST profile (one pure callback limited
to literals, state["input"], +, upper() and lower()) are executed; arbitrary user code is refused before any interpreter
starts. The SDK is third-party code running with the operator's privileges; the hook is a diagnostic, not an OS
sandbox. No provider model runs (the admitted graph has no model node) and nothing is imported into Studio.
"""
import argparse
import base64
import collections
import csv
import hashlib
import io
import json
import os
import socket
import re
import subprocess
import time
import zipfile
from pathlib import Path
from . import consumer, profile, sdk_targets, output_rules
from .dependencies import Blocked, canonical, digest, json_bytes, read_file, tree_digest

__all__ = ['check', 'environment', 'lock_entries', 'request_for', 'run_child', 'judge', 'findings_from', 'receipt_contradiction', 'main', 'StartedFailure']
HERE = Path(__file__).absolute().parent
CHILD = HERE / 'sdk_delivery_child.py'
LOCK = HERE / 'sdk_linux_cp314.lock'  # the LangGraph lock; every target's lock and CPython series are in sdk_targets
TIMEOUT = 60
OUTPUT_LIMIT = 8 * 1024 * 1024
GUARD_ERROR = 'Foundry input contract rejected'
LINE = re.compile(r'([a-z0-9][a-z0-9-]*)==([A-Za-z0-9.+!-]+) --hash=sha256:([0-9a-f]{64})')
INSTALLER_FILES = {'INSTALLER': b'pip\n', 'REQUESTED': b''}  # RECORD is pip-written too; it is present but never trusted
EXECUTION_CLASS = ('profile-admitted source only: graph.py bytes that passed the exact-AST LangGraph profile with one pure callback, re-admitted from the '
                   'pinned package before execution; arbitrary user code is refused before any interpreter starts')
SOURCE_EXECUTION_CLASS = ('profile-admitted source only: the %s bytes that passed the exact-AST %s profile with one pure callback, re-admitted from the '
                          'pinned package before execution; arbitrary user code is refused before any interpreter starts')
CHILD_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
PROBES = ('at-limit', 'over-limit', 'non-string', 'null')  # the input-contract probes request_for() sends
IMPORT_PROBE = {'event': 'socket.bind', 'caller': 'urllib3/util/connection.py:_has_ipv6'}


class StartedFailure(Blocked):
    """The SDK interpreter was started and the run did not complete as a judged result. Its effects are not confirmed."""
    def __init__(self, code, evidence):
        super().__init__(code); self.evidence = evidence


def need(condition, code):
    if not condition: raise Blocked(code)


def normalize(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def lock_entries(raw, target='langgraph'):
    entries = {}
    for line in raw.decode('utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'): continue
        match = LINE.fullmatch(line)
        need(match and match[1] not in entries, 'LOCK_INVALID')
        entries[match[1]] = (match[2], match[3])
    name, version = sdk_targets.get(target)['pin']
    need(entries.get(name, ('',))[0] == version, 'LOCK_INVALID: ' + name + '==' + version + ' required')
    return entries


def _record_hash(raw):
    return 'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b'=').decode()


def trusted_files(wheelhouse, lock):
    """Expected site-packages files from the RECORD inside each lock-hashed wheel: ({path: hash}, {dist-info dir: (name, version)})."""
    wheelhouse = Path(wheelhouse).absolute()
    need(wheelhouse.is_dir() and not wheelhouse.is_symlink(), 'SDK_WHEELHOUSE_MISSING')
    by_hash = {}
    for wheel in sorted(wheelhouse.glob('*.whl')):
        need(wheel.is_file() and not wheel.is_symlink(), 'SDK_WHEELHOUSE_LINK_REFUSED')
        raw = wheel.read_bytes(); by_hash[hashlib.sha256(raw).hexdigest()] = raw
    expected, dists = {}, {}
    for name, (version, sha) in sorted(lock.items()):
        need(sha in by_hash, 'SDK_WHEEL_MISSING_OR_HASH_MISMATCH: ' + name)
        with zipfile.ZipFile(io.BytesIO(by_hash[sha])) as archive:
            members = {n for n in archive.namelist() if not n.endswith('/')}
            infos = {n.split('/', 1)[0] for n in members if n.split('/', 1)[0].endswith('.dist-info')}
            need(len(infos) == 1, 'SDK_WHEEL_LAYOUT_UNSUPPORTED: ' + name); info = infos.pop()
            meta = archive.read(info + '/METADATA').decode('utf-8').splitlines()
            need(normalize(next(l[6:] for l in meta if l.startswith('Name: '))) == name and next(l[9:] for l in meta if l.startswith('Version: ')) == version, 'SDK_WHEEL_IDENTITY_MISMATCH: ' + name)
            recorded = set()
            for row in csv.reader(io.StringIO(archive.read(info + '/RECORD').decode('utf-8'))):
                if not row or row[0] == info + '/RECORD': continue
                path = row[0]; top = path.split('/', 1)[0]
                need(not path.startswith('/') and '..' not in path.split('/') and row[1] and _record_hash(archive.read(path)) == row[1], 'SDK_WHEEL_RECORD_MISMATCH: ' + path)
                recorded.add(path)
                if top.endswith('.data'):  # only scripts (installed to bin/, never run by this check) are supported
                    need(path.startswith(top + '/scripts/'), 'SDK_WHEEL_LAYOUT_UNSUPPORTED: ' + path); continue
                need(path not in expected, 'SDK_WHEEL_PATH_COLLISION: ' + path); expected[path] = row[1]
            need(recorded == members - {info + '/RECORD'}, 'SDK_WHEEL_RECORD_MISMATCH: unrecorded member in ' + name)
        dists[info] = (name, version)
    return expected, dists


def _no_startup_links(path):
    path = Path(path).absolute()
    need(not any(p.is_symlink() for p in (path, *path.parents)), 'SDK_STARTUP_PATH_LINK')
    return path


def startup_contract(venv, series, cfg, cfg_raw):
    """Read-only pre-interpreter contract. SDK site remains enabled, but only the
    verified venv site may initialize. Trusted host interpreter/stdlib and the
    check/use race remain outside this local integrity gate; this is not isolation.
    """
    venv = _no_startup_links(venv); binary_dir = _no_startup_links(venv/'bin')
    python = binary_dir/'python'; resolved = Path(os.path.realpath(python))
    need(resolved.is_file() and cfg.get('executable') == str(resolved), 'SDK_ENVIRONMENT_INTERPRETER_MISMATCH')
    _no_startup_links(resolved)
    need(cfg.get('home') == str(resolved.parent), 'SDK_STARTUP_HOME_MISMATCH')
    links = []; current = python; seen = set()
    while current.is_symlink():
        need(current not in seen and len(links) < 5 and current.parent in (binary_dir, resolved.parent), 'SDK_STARTUP_INTERPRETER_LINK')
        seen.add(current); target = os.readlink(current)
        links.append({'path':str(current), 'target':target})
        current = Path(os.path.abspath(current.parent/target))
        _no_startup_links(current.parent)
    need(current == resolved, 'SDK_STARTUP_INTERPRETER_LINK')
    # CPython checks executable-directory cfg before its parent cfg.
    need(not os.path.lexists(binary_dir/'pyvenv.cfg'), 'SDK_STARTUP_SHADOW_CONFIG')
    for p in (resolved.parent/'pyvenv.cfg', resolved.parent.parent/'pyvenv.cfg'):
        need(not os.path.lexists(p), 'SDK_STARTUP_BASE_VENV_CONFIG')
    need(not os.path.lexists(binary_dir/'lib') and not os.path.lexists(binary_dir/'lib64'), 'SDK_STARTUP_SHADOW_SITE')
    site = _no_startup_links(venv/'lib'/('python'+series)/'site-packages')
    need(site.is_dir(), 'SDK_ENVIRONMENT_NOT_A_VENV')
    hooks = sorted(p.name for p in site.iterdir() if p.name.endswith('.pth') or p.name.startswith(('sitecustomize','usercustomize')))
    need(not hooks, 'SDK_ENVIRONMENT_STARTUP_HOOK: ' + ', '.join(hooks[:3]))
    alias = venv/'lib64'
    need(not os.path.lexists(alias) or (alias.is_symlink() and os.readlink(alias) == 'lib' and alias.resolve() == venv/'lib'), 'SDK_STARTUP_LIB64')
    names = {'python._pth', 'python3._pth', 'python'+series+'._pth', 'libpython'+series+'._pth'}
    for folder in {binary_dir, venv, resolved.parent, resolved.parent.parent/'lib'}:
        need(not any(os.path.lexists(folder/n) for n in names), 'SDK_STARTUP_PATH_OVERRIDE')
    return {'schema':'foundry-sdk-startup/1', 'cfg_path':str(venv/'pyvenv.cfg'),
            'cfg_sha256':digest(cfg_raw), 'home':cfg['home'], 'executable':str(resolved),
            'site':str(site), 'python_links':links, 'site_initialization':'VERIFIED_VENV_SITE',
            'startup_hooks':'REFUSED'}


def revalidate_startup(env, series):
    """Fail before spawn if the recorded startup inputs disappeared or changed."""
    try:
        raw = read_file(_no_startup_links(Path(env['startup']['cfg_path'])))
        need(digest(raw) == env['startup']['cfg_sha256'], 'SDK_STARTUP_CHANGED_AFTER_CHECK')
        cfg = dict(line.split(' = ', 1) for line in raw.decode('utf-8').splitlines())
        need(startup_contract(Path(env['venv']), series, cfg, raw) == env['startup'] and
             digest(Path(env['python']['resolved']).read_bytes()) == env['python']['sha256'], 'SDK_STARTUP_CHANGED_AFTER_CHECK')
    except Blocked:
        raise
    except (OSError, UnicodeError, ValueError):
        raise Blocked('SDK_STARTUP_UNAVAILABLE_BEFORE_START') from None


def environment(venv, lock_raw, wheelhouse, target='langgraph'):
    """Verify the venv against the lock-hashed wheels before anything in it runs; returns what was verified and what was not."""
    lock = lock_entries(lock_raw, target); venv = Path(venv).absolute(); series = sdk_targets.get(target)['python']
    prepare_hint = ' (select a separately prepared CPython %s venv and wheelhouse matching the %s lock)' % (series, target)
    need(venv.is_dir() and not venv.is_symlink(), 'SDK_ENVIRONMENT_MISSING: no venv at %s%s' % (venv, prepare_hint))
    try:
        cfg_raw = read_file(_no_startup_links(venv/'pyvenv.cfg')); cfg = {}
        for line in cfg_raw.decode('utf-8').splitlines():
            need(' = ' in line, 'SDK_STARTUP_CONFIG_SYNTAX')
            key, value = line.split(' = ', 1)
            need(key not in cfg and key in {'home','include-system-site-packages','version','executable','command','prompt','version_info','implementation','uv'}, 'SDK_STARTUP_CONFIG_KEY')
            cfg[key] = value
    except (OSError, Blocked, UnicodeError): raise Blocked('SDK_ENVIRONMENT_NOT_A_VENV') from None
    need(cfg.get('include-system-site-packages') == 'false', 'SDK_ENVIRONMENT_NOT_ISOLATED')
    # Only `version` (written by python -m venv) is accepted; uv writes just `version_info`, named here so the refusal is actionable.
    shown = cfg['version'] if 'version' in cfg else 'no version key' + ('; its version_info is ' + cfg['version_info'] if 'version_info' in cfg else '')
    need(cfg.get('version', '').startswith(series + '.'), 'SDK_ENVIRONMENT_PYTHON_UNSUPPORTED: %s needs CPython %s, venv has %s%s' % (target, series, shown, prepare_hint))
    python = venv / 'bin' / 'python'; resolved = Path(os.path.realpath(python))
    need(resolved.is_file() and resolved == Path(os.path.realpath(cfg.get('executable', ''))), 'SDK_ENVIRONMENT_INTERPRETER_MISMATCH')
    startup = startup_contract(venv, series, cfg, cfg_raw)
    site = venv / 'lib' / ('python' + series) / 'site-packages'
    need(site.is_dir() and not site.is_symlink(), 'SDK_ENVIRONMENT_NOT_A_VENV')
    try: expected, dists = trusted_files(wheelhouse, lock)
    except Blocked as exc:  # a wheelhouse made for another target, or damaged: say which lock it must match
        if not str(exc).startswith('SDK_WHEEL_MISSING_OR_HASH_MISMATCH'): raise
        raise Blocked('%s; the wheelhouse does not hold the %s lock%s' % (exc, target, prepare_hint)) from None
    present = set()
    for root, dirs, files in os.walk(site, followlinks=False):
        for name in dirs + files:
            path = Path(root) / name
            need(not path.is_symlink(), 'SDK_ENVIRONMENT_LINK_REFUSED')
            if name in files: present.add(path.relative_to(site).as_posix())
    need({p.split('/', 1)[0] for p in present if p.split('/', 1)[0].endswith('.dist-info')} == set(dists), 'SDK_ENVIRONMENT_LOCK_MISMATCH: the venv does not hold exactly the %s lock%s' % (target, prepare_hint))
    hooks = sorted(p.name for p in site.iterdir() if p.name.endswith('.pth') or p.name.startswith(('sitecustomize', 'usercustomize')))
    need(not hooks, 'SDK_ENVIRONMENT_STARTUP_HOOK: ' + ', '.join(hooks[:3]))
    unbound = 0
    for path in sorted(present):
        raw = (site / path).read_bytes(); top, _, leaf = path.partition('/')
        if path in expected: need(_record_hash(raw) == expected[path], 'SDK_ENVIRONMENT_FILE_MISMATCH: ' + path)
        elif top in dists and leaf in INSTALLER_FILES: need(raw == INSTALLER_FILES[leaf], 'SDK_ENVIRONMENT_FILE_MISMATCH: ' + path)
        elif top in dists and leaf == 'RECORD': unbound += 1
        else: raise Blocked('SDK_ENVIRONMENT_UNRECORDED_FILE: ' + path)
    missing = sorted(set(expected) - present)
    need(not missing, 'SDK_ENVIRONMENT_FILE_MISSING: ' + ', '.join(missing[:3]))
    return {'venv': str(venv), 'sdk_target': target, 'python': {'path': str(python), 'resolved': str(resolved), 'sha256': digest(resolved.read_bytes()), 'pyvenv_version': cfg['version']},
            'include_system_site_packages': False, 'lock_sha256': digest(lock_raw), 'wheelhouse': str(Path(wheelhouse).absolute()), 'wheels_verified_by_lock_hash': len(dists),
            'site_files': len(present), 'files_bound_to_locked_wheels': len(expected), 'pip_metadata_files': len(present) - len(expected), 'installed_record_files_untrusted': unbound,
            'startup_hook_files': hooks, 'startup':startup,
            'not_bound': ['system interpreter and stdlib (recorded by hash only)', 'bin/ console scripts generated by pip (never run by this check)',
                          'changes between this verification and the child run']}


def request_for(original, candidate, limit, lock):
    fixtures = json_bytes(original['fixtures.json'])
    probes = [{'id': i, 'input': v} for i, v in zip(PROBES, ('a' * limit, 'a' * (limit + 1), 17, None))]
    return {'schema': 'foundry-sdk-delivery-request/1', 'lock': {k: v[0] for k, v in lock.items()}, 'fixtures': fixtures, 'probes': probes,
            'artifacts': {'original': original['graph.py'].decode('utf-8'), 'candidate': candidate['graph.py'].decode('utf-8')}}


def source_request_for(target, original, candidate, limit, lock, scratch=None):
    """The request for a tool/Flow profile: every admitted file the target loads, per side; `scratch` only for scratch-write targets."""
    files = sdk_targets.get(target)['files']; fixtures = json_bytes(original['fixtures.json'])
    probes = [{'id': i, 'input': v} for i, v in zip(PROBES, ('a' * limit, 'a' * (limit + 1), 17, None))]
    return {'schema': 'foundry-sdk-delivery-request/1', 'framework': target, 'lock': {k: v[0] for k, v in lock.items()}, 'fixtures': fixtures, 'probes': probes,
            'artifacts': {side: {name: blobs[name].decode('utf-8') for name in files} for side, blobs in (('original', original), ('candidate', candidate))},
            'scratch': str(scratch) if scratch is not None and sdk_targets.get(target)['scratch_writes'] else None}


def shape_error(out):
    """Where the child's JSON differs from the shape that judge() and the receipt read; None when every read field is present and typed."""
    text = lambda v: type(v) is str
    def result(r, completed_fields):
        if type(r) is not dict or not text(r.get('id')) or type(r.get('completed')) is not bool: return False
        if 'elapsed_ns' in r and (type(r['elapsed_ns']) is not int or not 0 <= r['elapsed_ns'] < 2**63): return False
        if not r['completed']: return text(r.get('error_type')) and text(r.get('error'))
        return type(r.get('output')) is dict and all(type(r.get(k)) is list and all(text(x) for x in r[k]) for k in completed_fields)
    for key, kind in (('runtime', dict), ('phases', dict), ('denied_events', list), ('models', list), ('tools', list), ('artifacts', dict)):
        if type(out.get(key)) is not kind: return key
    if not all(type(e) is dict and all(text(e.get(k)) for k in ('phase', 'event', 'caller')) for e in out['denied_events']): return 'denied_events'
    for field in ('denied_events', 'scratch_writes'):
        if type(out.get(field, [])) is not list: return field
        for event in out.get(field, []):
            if type(event) is not dict or ('side' in event and (event['side'] not in ('original', 'candidate') or event.get('phase') != 'graph')):
                return field
    if out.get('framework', 'langgraph') != 'langgraph':
        if out['framework'] not in SOURCE_STRUCTURES: return 'framework'
        if type(out.get('scratch_writes')) is not list or not all(type(e) is dict and all(text(e.get(k)) for k in ('phase', 'event', 'caller', 'by', 'path')) and type(e.get('count')) is int and e['count'] >= 1 for e in out['scratch_writes']): return 'scratch_writes'
        for side, seen in out['artifacts'].items():
            if type(seen) is not dict or not text(seen.get('source_sha256')) or type(seen.get('files_sha256')) is not dict or not all(text(v) for v in seen['files_sha256'].values()): return side
            if 'load' in seen:
                if not (type(seen['load']) is dict and seen['load'].get('completed') is False and text(seen['load'].get('error_type')) and text(seen['load'].get('error'))): return side + '.load'
                continue
            if type(seen.get('structure')) is not dict: return side + '.structure'
            if type(seen.get('cases')) is not list or not all(result(c, ()) for c in seen['cases']): return side + '.cases'
            if type(seen.get('probes')) is not list or not all(result(r, ()) for r in seen['probes']): return side + '.probes'
        return None
    for side, seen in out['artifacts'].items():
        if type(seen) is not dict or not text(seen.get('source_sha256')): return side
        if 'load' in seen:
            if not (type(seen['load']) is dict and seen['load'].get('completed') is False and text(seen['load'].get('error_type')) and text(seen['load'].get('error'))): return side + '.load'
            continue
        if type(seen.get('is_compiled_state_graph')) is not bool or not text(seen.get('compiled_type')): return side
        if type(seen.get('nodes')) is not list or not all(text(n) for n in seen['nodes']): return side + '.nodes'
        if type(seen.get('edges')) is not list or not all(type(e) is list and len(e) == 2 and all(text(x) for x in e) for e in seen['edges']): return side + '.edges'
        if type(seen.get('cases')) is not list or not all(result(c, ('node_order',)) for c in seen['cases']): return side + '.cases'
        if type(seen.get('probes')) is not list or not all(result(r, ()) for r in seen['probes']): return side + '.probes'
    return None


def save_raw(raw_dir, stdout, stderr):
    if raw_dir is None: return
    for name, raw in (('stdout', stdout), ('stderr', stderr)):
        if raw is not None and not (Path(raw_dir) / ('child-' + name + '.bin')).exists(): write_new(Path(raw_dir) / ('child-' + name + '.bin'), raw)


def run_child(python, request, workdir, timeout=TIMEOUT, raw_dir=None, sdk_env=None):
    """Start the child once. Raw stdout/stderr go to raw_dir as soon as the child ends; any failure after the start raises
    StartedFailure; nothing is retried here. `sdk_env` adds the target's fixed SDK switches (sdk_targets), recorded by name."""
    child = read_file(CHILD); started = time.monotonic(); sdk_env = dict(sdk_env or {})
    command = [str(python), '-I', '-B', '-c', child.decode('utf-8')]
    meta = {'child_sha256': digest(child), 'argv': [str(python), '-I', '-B', '-c', '<sdk_delivery_child.py bytes>'], 'timeout_seconds': timeout, 'env_keys': sorted(set(CHILD_ENV) | set(sdk_env)) + ['HOME', 'TMPDIR']}
    try: proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=workdir, env=dict(CHILD_ENV, **sdk_env, HOME=str(workdir), TMPDIR=str(workdir)))
    except OSError as exc:  # exec failed: the interpreter did not start
        raise Blocked('SDK_INTERPRETER_NOT_STARTED: ' + type(exc).__name__) from None
    try: stdout, stderr = proc.communicate(canonical(request), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill(); stdout, stderr = proc.communicate(); save_raw(raw_dir, stdout, stderr)
        raise StartedFailure('SDK_RUN_TIMEOUT', dict(meta, exit_code=proc.returncode, killed_after_timeout=True, duration_seconds=time.monotonic() - started, stdout=stdout, stderr=stderr)) from None
    except OSError as exc:
        proc.kill(); proc.wait()
        raise StartedFailure('SDK_RUN_IO_FAILED: ' + type(exc).__name__, dict(meta, exit_code=proc.returncode, duration_seconds=time.monotonic() - started)) from None
    save_raw(raw_dir, stdout, stderr)
    done = subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)
    meta.update(exit_code=done.returncode, duration_seconds=time.monotonic() - started, stdout=done.stdout, stderr=done.stderr)
    failed = lambda code: StartedFailure(code, meta)
    if len(done.stdout) > OUTPUT_LIMIT: raise failed('SDK_OUTPUT_TOO_LARGE')
    try: out = json.loads(done.stdout)
    except ValueError: raise failed('SDK_RUN_FAILED: exit %s' % done.returncode) from None
    if type(out) is not dict or out.get('schema') != 'foundry-sdk-delivery-child/1': raise failed('SDK_OUTPUT_UNSUPPORTED')
    if done.returncode != 0 or 'refused' in out: raise failed('SDK_CHILD_REFUSED: ' + str(out.get('refused')))
    where = shape_error(out)
    if where: raise failed('SDK_OUTPUT_UNSUPPORTED: ' + where)
    return out, meta


def import_probe(event):
    """urllib3's import-time IPv6 capability probe: a loopback bind to port 0, closed by urllib3 itself (denied here)."""
    return event.get('phase') == 'sdk_import' and {k: event.get(k) for k in IMPORT_PROBE} == IMPORT_PROBE and event.get('address') in ("('::1', 0)", "('127.0.0.1', 0)")


def qualifications(out):
    notes = ['SDK_IMPORT_PROBE_DENIED: %s from %s during SDK import; urllib3 then treats IPv6 as unavailable. Graph-phase denied attempts are judged separately.' % (e['address'], e['caller'])
             for e in out.get('denied_events', []) if import_probe(e)]
    framework = out.get('framework', 'langgraph')
    if framework == 'langgraph': return notes
    rejection = PRE_GUARD_REJECTION.get(framework)
    for probe in out.get('artifacts', {}).get('candidate', {}).get('probes', []):
        if rejection and probe.get('id') in ('non-string', 'null') and pre_guard_rejected(framework, probe):
            notes.append('SDK_REJECTED_BEFORE_GUARD: %s probe refused by %s argument validation (%s) before the Foundry guard ran' % (probe['id'], framework, probe['error_type']))
    writes = out.get('scratch_writes') or []
    if writes:
        callers = sorted({w['by'] for w in writes})
        notes.append('SDK_SCRATCH_WRITES: %d file writes by installed SDK code inside the private check HOME/TMPDIR (%s%s); network, package-code and outside writes stay denied'
                     % (sum(w['count'] for w in writes), ', '.join(callers[:5]), ', ...' if len(callers) > 5 else ''))
    return notes


# What each SDK object must be after loading the admitted source; compared exactly.
SOURCE_STRUCTURES = {
    'openai-agents': {'type': 'agents.tool.FunctionTool', 'is_function_tool': True, 'name': 'transform', 'strict_json_schema': True, 'parameters': ['input'], 'required': ['input']},
    'pydantic-ai': {'type': 'pydantic_ai.toolsets.function.FunctionToolset', 'is_function_toolset': True, 'tools': ['transform']},
    'google-adk': {'type': 'google.adk.tools.function_tool.FunctionTool', 'is_function_tool': True, 'name': 'transform'},
    'crewai': {'flow_subclass': True, 'start_method_defined': True, 'run_callable': True},
}
# A non-string/null probe the SDK itself refuses before calling the callback (strict JSON schema); recorded, not counted as the guard.
PRE_GUARD_REJECTION = {'openai-agents': ('ModelBehaviorError', 'Invalid JSON input for tool')}


def pre_guard_rejected(framework, probe):
    rejection = PRE_GUARD_REJECTION.get(framework)
    return bool(rejection) and probe.get('completed') is False and probe.get('error_type') == rejection[0] and rejection[1] in probe.get('error', '')


def source_findings(out, executed, expected, framework):
    """findings_from() for the tool/Flow profiles. `executed` gives, per side, the sha256 of every admitted file the child loaded."""
    findings = ['run: SDK_DENIED_EFFECT_ATTEMPTED %s %s %s' % (e.get('phase'), e.get('event'), e.get('caller')) for e in out.get('denied_events', []) if not import_probe(e)]
    main = sdk_targets.get(framework)['files'][0]
    for side in ('original', 'candidate'):
        seen = out['artifacts'].get(side)
        need(type(seen) is dict and seen.get('source_sha256') == executed[side].get(main) and seen.get('files_sha256') == executed[side], 'SDK_OUTPUT_UNBOUND: ' + side)
        if 'load' in seen: findings.append(side + ': SDK_LOAD_FAILED'); continue
        need(type(seen.get('cases')) is list and all(type(c) is dict and type(c.get('id')) is str and (c.get('completed') is False or (c.get('completed') is True and type(c.get('output')) is dict))
                                                   for c in seen['cases']), 'SDK_OUTPUT_UNSUPPORTED: ' + side)
        ids = [p.get('id') for p in seen.get('probes', [])]
        need(len(set(ids)) == len(ids), 'SDK_OUTPUT_UNSUPPORTED: probe reported twice: ' + side)
        need(set(ids) <= set(PROBES), 'SDK_OUTPUT_UNSUPPORTED: probe not requested: ' + side)
        if seen.get('structure') != SOURCE_STRUCTURES[framework]: findings.append(side + ': SDK_TOOL_STRUCTURE_MISMATCH')
        for case in seen['cases']:
            if not case['completed'] or (expected is not None and case['output'] != expected.get(case['id'])): findings.append(side + ': SDK_ORACLE_MISMATCH ' + case['id'])
        if expected is not None and [c['id'] for c in seen['cases']] != list(expected): findings.append(side + ': SDK_CASES_INCOMPLETE')
    probes = {p['id']: p for p in out['artifacts'].get('candidate', {}).get('probes', [])}
    at_limit = probes.get('at-limit', {})
    original_probe = next((p for p in out['artifacts']['original'].get('probes', []) if p['id'] == 'at-limit'), {})
    cap = output_rules.selected(out)
    answer = original_probe.get('output', {}).get('answer') if original_probe.get('completed') else None
    if cap is not None and type(answer) is str and len(answer) > cap:
        if not (at_limit.get('completed') is False and at_limit.get('error_type') == 'ValueError'
                and at_limit.get('error') == output_rules.ERROR):
            findings.append('candidate: SDK_OUTPUT_GUARD_NOT_ENFORCED')
    elif not at_limit.get('completed'):
        findings.append('candidate: SDK_GUARD_REJECTS_ADMITTED_INPUT')
    for name in ('over-limit', 'non-string', 'null'):
        probe = probes.get(name, {}); guarded = probe.get('completed') is False and probe.get('error_type') == 'ValueError' and GUARD_ERROR in probe.get('error', '')
        if not (guarded or (name != 'over-limit' and pre_guard_rejected(framework, probe))): findings.append('candidate: SDK_GUARD_NOT_ENFORCED ' + name)
    original = out['artifacts'].get('original', {})
    if 'load' not in original and not {p['id']: p for p in original.get('probes', [])}.get('at-limit', {}).get('completed'): findings.append('original: SDK_ORIGINAL_REJECTS_ADMITTED_INPUT')
    if out.get('models') or out.get('tools'): findings.append('run: SDK_MODEL_OR_TOOL_USE_RECORDED')
    return findings


SHAPES = {'original': ({'__start__', 'transform', '__end__'}, [['__start__', 'transform'], ['transform', '__end__']], ['transform']),
          'candidate': ({'__start__', 'foundry_input_guard', 'transform', '__end__'}, [['__start__', 'foundry_input_guard'], ['foundry_input_guard', 'transform'], ['transform', '__end__']], ['foundry_input_guard', 'transform'])}


def findings_from(out, executed, expected=None):
    """judge()'s findings from the child's records. `executed` gives the sha256 of each side's graph.py. `expected` (the
    authored oracle by case id) is None when only the records are at hand, as when a receipt is read back: a completed
    case's output and the case list are then not compared, and a wrong node order is reported where judge() may have
    reported the oracle mismatch of the same case instead."""
    if out.get('framework', 'langgraph') != 'langgraph': return source_findings(out, executed, expected, out['framework'])
    findings = ['run: SDK_DENIED_EFFECT_ATTEMPTED %s %s %s' % (e.get('phase'), e.get('event'), e.get('caller')) for e in out.get('denied_events', []) if not import_probe(e)]
    for side in ('original', 'candidate'):
        seen = out['artifacts'].get(side)
        need(type(seen) is dict and seen.get('source_sha256') == executed[side], 'SDK_OUTPUT_UNBOUND: ' + side)
        if 'load' in seen: findings.append(side + ': SDK_LOAD_FAILED'); continue
        need(type(seen.get('cases')) is list and type(seen.get('nodes')) is list and type(seen.get('edges')) is list and all(type(c) is dict and type(c.get('id')) is str and
             (c.get('completed') is False or (c.get('completed') is True and type(c.get('output')) is dict and type(c.get('node_order')) is list)) for c in seen['cases']), 'SDK_OUTPUT_UNSUPPORTED: ' + side)
        ids = [p.get('id') for p in seen.get('probes', [])]
        need(len(set(ids)) == len(ids), 'SDK_OUTPUT_UNSUPPORTED: probe reported twice: ' + side)  # a later entry must not hide an earlier one
        need(set(ids) <= set(PROBES), 'SDK_OUTPUT_UNSUPPORTED: probe not requested: ' + side)
        nodes, edges, order = SHAPES[side]
        if not seen['is_compiled_state_graph'] or set(seen['nodes']) != nodes or seen['edges'] != sorted(edges): findings.append(side + ': SDK_GRAPH_STRUCTURE_MISMATCH')
        for case in seen['cases']:
            if not case['completed'] or (expected is not None and case['output'] != expected.get(case['id'])): findings.append(side + ': SDK_ORACLE_MISMATCH ' + case['id'])
            elif case['node_order'] != order: findings.append(side + ': SDK_NODE_ORDER_MISMATCH ' + case['id'])
        if expected is not None and [c['id'] for c in seen['cases']] != list(expected): findings.append(side + ': SDK_CASES_INCOMPLETE')
    probes = {p['id']: p for p in out['artifacts'].get('candidate', {}).get('probes', [])}
    if not probes.get('at-limit', {}).get('completed'): findings.append('candidate: SDK_GUARD_REJECTS_ADMITTED_INPUT')
    for name in ('over-limit', 'non-string', 'null'):
        probe = probes.get(name, {})
        if probe.get('completed', True) or probe.get('error_type') != 'ValueError' or GUARD_ERROR not in probe.get('error', ''): findings.append('candidate: SDK_GUARD_NOT_ENFORCED ' + name)
    original = out['artifacts'].get('original', {})  # no guard there, but an input inside the contract must still run
    if 'load' not in original and not {p['id']: p for p in original.get('probes', [])}.get('at-limit', {}).get('completed'): findings.append('original: SDK_ORIGINAL_REJECTS_ADMITTED_INPUT')
    if out.get('models') or out.get('tools'): findings.append('run: SDK_MODEL_OR_TOOL_USE_RECORDED')  # the admitted graph has no model or tool node
    return findings


def status_of(findings):
    return 'PASS_INSTALLED_SDK_FIXTURES' if not findings else findings[0].split(': ', 1)[1].split(' ')[0]


def judge(original, candidate, limit, out, target='langgraph'):
    """Compare the installed-SDK observations with the authored oracle and the declared wiring; returns (status, findings)."""
    fixtures = json_bytes(original['fixtures.json'])
    if target == 'langgraph':
        expected = {c['id']: dict(c['input'], **c['expected']) for c in fixtures}
        findings = findings_from(out, {'original': digest(original['graph.py']), 'candidate': digest(candidate['graph.py'])}, expected)
    else:  # the tool/Flow profiles return only the answer: a dict (nested-state tools) or a string, recorded as {'answer': ...}
        need(out.get('framework') == target, 'SDK_OUTPUT_UNBOUND: framework')
        files = sdk_targets.get(target)['files']
        executed = {side: {name: digest(blobs[name]) for name in files} for side, blobs in (('original', original), ('candidate', candidate))}
        findings = findings_from(out, executed, {c['id']: c['expected'] for c in fixtures})
    return status_of(findings), findings


def probe_summary(artifacts):
    return {side: {p['id']: ({'completed': True} if p['completed'] else {k: p[k] for k in ('completed', 'error_type', 'error')}) for p in artifacts[side].get('probes', [])} for side in ('original', 'candidate')}


def comparison(out, findings):
    """Only completed, aligned observations are comparable. Timings exclude graph.stream."""
    sides = ('original', 'candidate')
    records = out['artifacts']
    left, right = (records[side].get('cases', []) for side in sides)
    ids = [c['id'] for c in left]
    aligned = bool(ids) and len(set(ids)) == len(ids) and ids == [c['id'] for c in right]
    aligned = aligned and not any(finding == side + ': SDK_CASES_INCOMPLETE' for side in sides for finding in findings)
    pairs = []
    if aligned:
        for a, b in zip(left, right):
            complete = a['completed'] and b['completed']
            same = complete and canonical(a['output']) == canonical(b['output'])
            pairs.append({'id': a['id'], 'output': 'INCOMPLETE' if not complete else 'MATCH' if same else 'DIFFERENT'})
    timed = aligned and all(c['completed'] and 'elapsed_ns' in c for c in left + right)
    totals = {side: sum(c['elapsed_ns'] for c in records[side]['cases']) for side in sides} if timed else None
    effects = {}
    for side in (*sides, 'unassigned'):
        effects[side] = {
            'denied': sum(e.get('side', 'unassigned') == side for e in out['denied_events']),
            'scratch_writes': sum(e['count'] for e in out.get('scratch_writes', []) if e.get('side', 'unassigned') == side),
        }
    probes = {side: {p['id']: p['completed'] for p in records[side].get('probes', [])} for side in sides}
    return {'schema': 'foundry-sdk-comparison/1', 'aligned': aligned, 'pairs': pairs,
            'matched': sum(pair['output'] == 'MATCH' for pair in pairs), 'invocation_total_ns': totals,
            'probe_completed': probes, 'audit_events': effects, 'model_cost_tokens': 'NOT_MEASURED'}


def receipt_contradiction(receipt):
    """Why a completed-run receipt contradicts its own records, or None. The findings that follow from the records it
    carries (denied attempts, load failures, incomplete runs, graph structure, node order, guard probes) are derived again
    with judge()'s code; its status, findings, qualifications, probe summary, child exit code, package check and model/tool
    lists must agree with them. Only what needs the authored oracle (a completed case's output, the case list) is taken as
    reported, since the receipt does not carry the fixtures. A receipt that passes this is consistent, not authentic."""
    out = {'runtime': receipt.get('sdk_runtime'), 'phases': receipt.get('sdk_phases'), 'denied_events': receipt.get('denied_events'),
           'models': receipt.get('models'), 'tools': receipt.get('tools'), 'artifacts': receipt.get('observations')}
    target = receipt.get('sdk_target', 'langgraph')  # receipts written before other targets existed are LangGraph receipts
    if target not in sdk_targets.TARGETS: return 'records malformed: sdk_target'
    if 'output_guard' in receipt:
        if sdk_targets.get(target)['profile'] not in profile.TOOL_PROFILES: return 'output guard unsupported'
        out['output_guard'] = receipt['output_guard']
    if target != 'langgraph': out.update(framework=target, scratch_writes=receipt.get('scratch_writes'))
    where = shape_error(out)
    if where: return 'records malformed: ' + where
    if set(out['artifacts']) != {'original', 'candidate'}: return 'records malformed: artifacts'
    executed = receipt['package'].get('executed_sha256')
    if type(executed) is not dict: return 'records malformed: package.executed_sha256'
    if target == 'langgraph': executed = {'original': executed.get('original/graph.py'), 'candidate': executed.get('source/graph.py')}
    else: executed = {side: {name: executed.get(prefix + name) for name in sdk_targets.get(target)['files']} for side, prefix in (('original', 'original/'), ('candidate', 'source/'))}
    try: derived = findings_from(out, executed)
    except Blocked as exc: return 'records: ' + str(exc)
    reported = list(receipt['findings']); split = lambda f: (f.partition(': ')[0],) + f.partition(': ')[2].partition(' ')[::2]
    loaded = {side for side, seen in out['artifacts'].items() if 'load' not in seen}
    # judge() names at most one oracle or node-order mismatch per completed case it ran
    completed = collections.Counter((side, c['id']) for side in loaded for c in out['artifacts'][side]['cases'] if c['completed'])
    for finding in derived:
        side, code, case = split(finding); ordered = code == 'SDK_NODE_ORDER_MISMATCH'
        if finding in reported: reported.remove(finding)
        elif ordered and side + ': SDK_ORACLE_MISMATCH ' + case in reported: reported.remove(side + ': SDK_ORACLE_MISMATCH ' + case)
        else: return 'recorded but not reported: ' + finding
        if ordered: completed[side, case] -= 1
    for finding in reported:  # only findings that need the authored oracle may remain
        side, code, case = split(finding)
        if code == 'SDK_ORACLE_MISMATCH' and completed[side, case] > 0: completed[side, case] -= 1
        elif code == 'SDK_CASES_INCOMPLETE' and not case and side in loaded: loaded.discard(side)
        else: return 'reported without a record: ' + finding
    if 'workspace_observation' in receipt:
        observation = receipt['workspace_observation']
        fields = {'files', 'directories', 'bytes'}
        if (type(observation) is not dict or set(observation) != fields
                or any(type(v) is not int or v < 0 for v in observation.values())
                or (observation['files'] == 0 and observation['bytes'] != 0)
                or observation['files'] + observation['directories'] > 4096
                or (not sdk_targets.get(target)['scratch_writes'] and observation['files'])):
            return 'invalid child workspace observation'
    if receipt['status'] != status_of(receipt['findings']): return 'status does not follow the findings'
    if receipt['qualifications'] != qualifications(out): return 'qualifications do not follow the denied events'
    timed = any('elapsed_ns' in c for record in out['artifacts'].values() for c in record.get('cases', []))
    compared = comparison(out, receipt['findings'])
    if not receipt['findings'] and (not compared['aligned'] or compared['matched'] != len(compared['pairs'])):
        return 'pass requires matching outputs for aligned cases'
    if ('comparison' in receipt or timed) and canonical(receipt.get('comparison')) != canonical(compared):
        return 'comparison does not follow the observations'
    if receipt.get('probe_summary') != probe_summary(out['artifacts']): return 'probe summary does not follow the observations'
    if type(receipt.get('child')) is not dict or type(receipt['child'].get('exit_code')) is not int or receipt['child']['exit_code'] != 0: return 'child exit code is not 0'
    startup = receipt.get('environment', {}).get('startup')
    if startup is not None or 'startup_sha256' in receipt['child']:
        if type(startup) is not dict or startup.get('schema') != 'foundry-sdk-startup/1' or receipt['child'].get('startup_sha256') != digest(canonical(startup)):
            return 'startup evidence mismatch'
    # Legacy receipts without both fields stay legacy; no startup proof is inferred.
    if 'killed_after_timeout' in receipt['child']: return 'child recorded as timed out'  # the duration also counts start-up and raw-output writes, so it proves nothing
    if receipt['package'].get('unchanged_after_check') is not True: return 'package not recorded unchanged after the check'
    return None


def separate(output, protected):
    output = Path(os.path.realpath(output))
    for path in protected:
        path = Path(os.path.realpath(path))
        need(output != path and path not in output.parents and output not in path.parents, 'OUTPUT_OVERLAPS_INPUT')
    need(not os.path.lexists(output), 'OUTPUT_EXISTS')
    return output


def write_new(path, raw):
    with Path(path).open('xb') as handle: handle.write(raw)


def started_failure(output, base, code, evidence):
    raw = {k: evidence.get(k) or b'' for k in ('stdout', 'stderr')}
    save_raw(output, raw['stdout'], raw['stderr'])  # already saved by run_child when the child ended; kept for direct callers
    raw = {k: (output / ('child-' + k + '.bin')).read_bytes() for k in raw}
    receipt = dict(base, status='SDK_RUN_FAILED_AFTER_START', code=code, native_sdk_execution='STARTED_RESULT_NOT_CONFIRMED',
                   child={k: v for k, v in evidence.items() if k not in raw}, raw_output={k: {'file': 'child-' + k + '.bin', 'sha256': digest(v), 'bytes': len(v)} for k, v in raw.items()},
                   effects='UNCONFIRMED: the child ran with the operator privileges; the audit hook denies network/process/file-write only as a diagnostic',
                   retry='not automatic: reconcile the effects first; a new check needs a new output folder')
    write_new(output / 'SDK_DELIVERY_FAILURE.json', json.dumps(receipt, ensure_ascii=False, indent=1, sort_keys=True, default=str).encode('utf-8'))
    raise StartedFailure(code, {'receipt': str(output / 'SDK_DELIVERY_FAILURE.json')})


def local_wakeup():
    """None when one byte crosses a local AF_UNIX socket pair here, else why not (the error asyncio would swallow)."""
    try:
        a, b = socket.socketpair()
        with a, b:
            b.settimeout(2); a.send(b'\0')
            return None if b.recv(1) == b'\0' else 'no byte arrived'
    except OSError as exc: return '%s: %s' % (type(exc).__name__, exc)


INVOCATION = {'langgraph': 'CompiledStateGraph.invoke/stream', 'openai-agents': 'FunctionTool.on_invoke_tool (SDK JSON parsing, argument validation, callback)',
              'pydantic-ai': "Agent.run_sync with the SDK's local FunctionModel scripting one tool call", 'google-adk': 'FunctionTool.run_async without a model or tool context',
              'crewai': 'the admitted run(), which builds the Flow and calls kickoff()'}


def observe_workspace(root, allow_scratch):
    """After child exit, count residual paths from the parent without reading their contents."""
    import stat
    totals = {'files': 0, 'directories': 0, 'bytes': 0}
    pending = [root]
    while pending:
        directory = pending.pop()
        current = directory.lstat()
        need(stat.S_ISDIR(current.st_mode) and not (getattr(current, 'st_file_attributes', 0) & 0x400),
             'SDK_WORKSPACE_CHANGED')
        with os.scandir(directory) as entries:
            for item in entries:
                # Count even empty host-created directories (e.g. Rosetta's cache).
                # DirEntry.stat() reports zero links on Windows. Get the actual
                # link count without following symlinks or traversing junctions.
                path = Path(item.path)
                info = path.lstat()
                need(not (getattr(info, 'st_file_attributes', 0) & 0x400), 'SDK_WORKSPACE_SPECIAL_FILE')
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                    totals['directories'] += 1
                else:
                    need(allow_scratch, 'SDK_UNEXPECTED_RESIDUE')
                    need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'SDK_WORKSPACE_SPECIAL_FILE')
                    totals['files'] += 1
                    totals['bytes'] += info.st_size
                need(totals['files'] + totals['directories'] <= 4096, 'SDK_WORKSPACE_BUDGET')
    return totals


def check(package, pins, venv, wheelhouse, output, lock_path=None, timeout=TIMEOUT):
    output = separate(output, (package, venv, wheelhouse) + ((lock_path,) if lock_path is not None else ()))
    admitted = consumer.consume(package, pins)
    target = sdk_targets.for_profile(admitted.get('profile'))
    if target is None: raise Blocked('SDK_CHECK_UNSUPPORTED_PROFILE: %s has no installed-SDK check (supported: %s)' % (admitted.get('profile'), ', '.join(sdk_targets.TARGETS)))
    spec = sdk_targets.get(target); lock_path = Path(lock_path) if lock_path is not None else sdk_targets.lock_path(target)
    separate(output, (lock_path,))
    blobs = consumer.snapshot(Path(package))
    need(tree_digest(blobs) == pins['tree_sha256'], 'PACKAGE_CHANGED_AFTER_ADMISSION')
    original = {k[len('original/'):]: v for k, v in blobs.items() if k.startswith('original/')}
    candidate = {k[len('source/'):]: v for k, v in blobs.items() if k.startswith('source/')}
    limit = json_bytes(blobs['plan.json'])['limit']
    lock_raw = read_file(lock_path); env = environment(venv, lock_raw, wheelhouse, target)
    blocked = spec['loop_wakeup'] and local_wakeup()
    if blocked: raise Blocked('SDK_HOST_LOCAL_SOCKETS_BLOCKED: this host or sandbox refuses data on a local AF_UNIX socket pair (%s); %s wakes its asyncio event loop from a worker thread over such a pair, so the run would hang until the timeout. Run the check outside the agent/OS sandbox; nothing was started' % (blocked, target))
    output.mkdir(); work = output / 'child-home'; work.mkdir()
    executed = {side + '/' + name: digest(files[name]) for side, files in (('original', original), ('source', candidate)) for name in spec['files']}
    model_note = ('NOT_RUN: the admitted graph has no model node; no credentials are passed' if target == 'langgraph' else
                  'NOT_RUN: %s; no provider model and no credentials are passed' % INVOCATION[target])
    execution_class = EXECUTION_CLASS if target == 'langgraph' else SOURCE_EXECUTION_CLASS % (' and '.join(spec['files']), admitted['profile'])
    base = {'schema': 'foundry-installed-sdk-delivery-check/1', 'execution_class': execution_class, 'environment': env, 'sdk_target': target,
            'package': {'path': str(Path(package).absolute()), 'tree_sha256': pins['tree_sha256'], 'producer_revision': pins['producer_revision'], 'static_admission': admitted['status'],
                        'consumer': admitted['consumer'], 'executed_sha256': executed, 'fixtures_sha256': digest(original['fixtures.json']), 'limit': limit},
            'not_run': {'provider_model_execution': model_note, 'arbitrary_user_code': 'REFUSED_BY_ADMISSION',
                        'os_sandbox': 'NOT_RUN: audit hook is a diagnostic, not isolation', 'studio_import': 'NOT_RUN', 'clean_host': 'NOT_RUN', 'packaging_or_menu_integration': 'NOT_PROVIDED'}}
    if target != 'langgraph': base.update(sdk_invocation=INVOCATION[target], sdk_env=spec['env'])
    # Written before the start and never removed after it: without a final receipt next to it, the result is unconfirmed.
    started = output / 'SDK_RUN_STARTED.json'
    write_new(started, json.dumps({'schema': 'foundry-installed-sdk-delivery-start/1', 'native_sdk_execution': 'STARTED_RESULT_NOT_CONFIRMED', 'package': base['package'],
                                   'lock_sha256': env['lock_sha256'], 'child_sha256': digest(read_file(CHILD)), 'confirmed_only_by': ['SDK_DELIVERY_RECEIPT.json', 'SDK_DELIVERY_FAILURE.json'],
                                   'if_neither_exists': 'result and effects unconfirmed; reconcile before any new check; never retried automatically'}, sort_keys=True).encode('utf-8'))
    lock = lock_entries(lock_raw, target)
    request = request_for(original, candidate, limit, lock) if target == 'langgraph' else source_request_for(target, original, candidate, limit, lock, work)
    try:
        if 'startup' in env:  # production environment() always supplies this; legacy test doubles do not
            revalidate_startup(env, spec['python'])
        out, meta = run_child(Path(venv).absolute() / 'bin' / 'python', request, work, timeout, raw_dir=output, sdk_env=spec['env'])
        if 'startup' in env: meta['startup_sha256'] = digest(canonical(env['startup']))
    except StartedFailure as exc: started_failure(output, base, str(exc), exc.evidence)
    except Blocked:  # the interpreter did not start: remove only what was made for it
        started.unlink(); work.rmdir(); output.rmdir(); raise
    try:
        try:
            observation = observe_workspace(work, spec['scratch_writes'])
        except OSError as exc:
            raise Blocked('SDK_WORKSPACE_UNREADABLE') from exc
        out.pop('output_guard', None)
        if admitted.get('output_guard'):
            out['output_guard'] = admitted['output_guard']
        status, findings = judge(original, candidate, limit, out, target)
        need(consumer.snapshot(Path(package)) == blobs, 'PACKAGE_CHANGED_DURING_SDK_CHECK')
    except Blocked as exc: started_failure(output, base, str(exc), meta)
    receipt = dict(base, status=status, findings=findings, native_sdk_execution='RUN_COMPLETED', package=dict(base['package'], unchanged_after_check=True),
                   child=dict({k: v for k, v in meta.items() if k not in ('stdout', 'stderr')}, stdout_sha256=digest(meta['stdout']), stderr_sha256=digest(meta['stderr'])),
                   sdk_runtime=out['runtime'], observations=out['artifacts'], probe_summary=probe_summary(out['artifacts']), denied_events=out['denied_events'], qualifications=qualifications(out), sdk_phases=out.get('phases'), models=out['models'], tools=out['tools'])
    receipt['workspace_observation'] = observation
    if 'output_guard' in out: receipt['output_guard'] = out['output_guard']
    receipt['comparison'] = comparison(out, findings)
    if target != 'langgraph': receipt['scratch_writes'] = out['scratch_writes']
    write_new(output / 'SDK_DELIVERY_RECEIPT.json', json.dumps(receipt, ensure_ascii=False, indent=1, sort_keys=True).encode('utf-8'))
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run an exported Foundry A package with its profile's installed SDK (LangGraph, OpenAI Agents, PydanticAI, Google ADK or CrewAI) from a hash-locked isolated venv.")
    parser.add_argument('package'); parser.add_argument('--venv', required=True); parser.add_argument('--wheelhouse', required=True, help='folder with the wheels named by the lock')
    parser.add_argument('--output', required=True, help='new, nonexistent folder outside the package, venv and wheelhouse')
    parser.add_argument('--lock', default=None, help="reviewed lock; default: the lock of the package profile's target (sdk_targets)")
    for pin in consumer.PINS: parser.add_argument('--' + pin.replace('_', '-'), required=True)
    args = parser.parse_args(argv)
    try: receipt = check(args.package, {pin: getattr(args, pin) for pin in consumer.PINS}, args.venv, args.wheelhouse, args.output, args.lock)
    except StartedFailure as exc:
        print(json.dumps({'status': 'SDK_RUN_FAILED_AFTER_START', 'code': str(exc), 'native_sdk_execution': 'STARTED_RESULT_NOT_CONFIRMED', 'receipt': exc.evidence.get('receipt')}, sort_keys=True)); return 4
    except Blocked as exc:
        print(json.dumps({'status': 'REJECTED', 'code': str(exc), 'native_sdk_execution': 'NOT_RUN'}, sort_keys=True)); return 2
    print(json.dumps({'status': receipt['status'], 'findings': receipt['findings'], 'qualifications': receipt['qualifications'], 'comparison': receipt['comparison'], 'native_sdk_execution': 'RUN_COMPLETED', 'receipt': str(Path(args.output).absolute() / 'SDK_DELIVERY_RECEIPT.json')}, sort_keys=True))
    return 0 if receipt['status'] == 'PASS_INSTALLED_SDK_FIXTURES' else 3


if __name__ == '__main__':
    raise SystemExit(main())
