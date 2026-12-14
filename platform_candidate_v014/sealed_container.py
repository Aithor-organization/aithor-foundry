"""Container check of an exported sealed SDK agent: does the package import with its SDK, and does the guard refuse what it
must before anything leaves? Foundry runs no uploaded code itself; only `docker run` is called, with list arguments.

  1. The exported package must still have the tree digest its job pinned at export; those bytes are copied into the new
     check folder, and only that copy is mounted, read-only.
  2. Download (network on): the image's own pip downloads the declared dependencies from PyPI, as wheels only; nothing
     downloaded is installed or started there, and the package is not mounted. Each dependency must be a plain requirement
     (name, extras, version clauses); anything else, pip options included, is refused. Install (no network, the run
     limits): the wheels go into a venv in the check folder; from here on dependency code may run. The versions are those
     PyPI gives at check time, not reviewed ones; every wheel's sha256 is recorded (dependencies.json).
  3. Run (no network, read-only root, no capabilities, an unprivileged user, memory, process and time limits):
     sealed_container_child imports foundry_entry and calls it with inputs the guard must refuse, then one it must pass.
     Network calls are stopped at the socket and counted.
GUARD_OBSERVED_IN_CONTAINER means: the container exited 0 with exactly one report carrying this run's random mark, it
imported, the limit is the approved one, every refusal probe was refused with no network attempt, and the good input passed
the guard. The package's own code runs in the same process as the probes, so a package that sets out to fake the report
can: this observes a package that does not hide, it is not evidence against one that does. What the agent then does, and
its model's answer, is not checked (NOT_RUN): there is no network. The container is Docker's isolation, not a Foundry
sandbox; the SDK and the agent run inside it.
"""
import hashlib
import json
import re
import secrets
import threading
import shlex
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from . import input_rules, output_rules
from .dependencies import Blocked, read_file, canonical, digest, inventory, json_bytes, tree_digest, write_blobs

PROFILE = 'sdk-agent-sealed-entry-static-v1-candidate'
IMAGES = {'3.14': 'python:3.14-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d',
          '3.13': 'python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3'}
PYTHON_OF = {'crewai': '3.13'}  # the CPython series its SDK ships wheels for; the rest use 3.14
PREPARE_TIMEOUT, RUN_TIMEOUT = 1800, 600
# Placeholder keys: SDKs refuse to build a client without one; with no network nothing can use them.
ENV = {'HOME': '/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'OPENAI_API_KEY': 'sk-foundry-container-check', 'ANTHROPIC_API_KEY': 'foundry-container-check',
       'GOOGLE_API_KEY': 'foundry-container-check', 'GEMINI_API_KEY': 'foundry-container-check', 'OPENAI_AGENTS_DISABLE_TRACING': '1',
       'CREWAI_DISABLE_TELEMETRY': 'true', 'CREWAI_TRACING_ENABLED': 'false', 'OTEL_SDK_DISABLED': 'true'}
PIP = 'python -I -m pip --isolated --disable-pip-version-check -q '
DOWNLOAD = PIP + 'download --no-cache-dir --index-url https://pypi.org/simple --only-binary=:all: -d /env/wheels -r /env/requirements.txt'
INSTALL = ('python -I -m venv --without-pip /env/venv && ' + PIP + '--python /env/venv/bin/python install --no-cache-dir --no-index '
           '--find-links /env/wheels --only-binary=:all: --no-compile -r /env/requirements.txt')
REQUIREMENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}(\[[A-Za-z0-9._-]{1,40}(,[A-Za-z0-9._-]{1,40}){0,9}\])?'
                         r'( ?(==|!=|>=|<=|>|<|~=) ?[A-Za-z0-9.*+!]{1,40}( ?, ?(==|!=|>=|<=|>|<|~=) ?[A-Za-z0-9.*+!]{1,40}){0,4})?')
OUTPUT_LIMIT = 1 << 20
CHILD = Path(__file__).with_name('sealed_container_child.py')
MARK = 'FOUNDRY_CONTAINER_RESULT '


def user():
    """The host user for the containers, so the check folder stays the operator's; root is refused (the code would run as root)."""
    import os
    if os.name == 'nt': return '65534:65534'  # Docker Desktop runs Linux containers and has no host user to map; run as nobody
    if os.getuid() == 0 or os.getgid() == 0: raise Blocked('CONTAINER_CHECK_ROOT_USER: run Foundry as a normal user; the container would run the agent as root')
    return '%d:%d' % (os.getuid(), os.getgid())


def isolation(name):
    """Options both containers get: removed on exit, read-only root, no capabilities, no privilege gain, unprivileged."""
    return ['docker', 'run', '--rm', '--name', name, '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--user', user(), '--tmpfs', '/tmp:rw,nosuid,size=512m']


LIMITS = ['--pids-limit', '256', '--memory', '2g']


def download_command(image, env, name):
    """The only container with network: the image's pip fetches wheels; nothing it downloads is installed or run here."""
    return isolation(name) + LIMITS + ['--network', 'bridge', '-e', 'HOME=/tmp', '-v', '%s:/env' % env, image, 'sh', '-c', DOWNLOAD]


def install_command(image, env, name):
    """No network: the wheels go into the venv; installed code may run from here on, so it gets the run limits."""
    return isolation(name) + LIMITS + ['--network', 'none', '-e', 'HOME=/tmp', '-v', '%s:/env' % env, image, 'sh', '-c', INSTALL]


def requirements_of(dependencies):
    """The declared dependencies as plain requirement lines; a line break, a pip option, a URL or a marker is refused."""
    for d in dependencies:
        if type(d) is not str or not REQUIREMENT.fullmatch(d.strip()):
            raise Blocked('CONTAINER_CHECK_DEPENDENCY_UNSUPPORTED: %r is not a plain requirement (name, extras, version clauses)' % str(d)[:80])
    return [d.strip() for d in dependencies]


def run_command(image, env, source, child, probes, name):
    flags = [a for k, v in sorted(ENV.items()) for a in ('-e', '%s=%s' % (k, v))]
    return isolation(name) + ['--network', 'none', *LIMITS, *flags, '-v', '%s:/pkg:ro' % source,
                              '-v', '%s:/env:ro' % env, '-v', '%s:/child.py:ro' % child, image, '/env/venv/bin/python', '-I', '-B', '/child.py',
                              '/pkg', json.dumps(probes)]


def probes(facts, limit, selection=False):
    """Inputs the guard must refuse, then one it must pass, in the entry's own input shape."""
    keys = facts.get('keys')
    extra_bad = []
    if selection in input_rules.BLANK_RULES: extra_bad.extend(['', ' '])
    if selection and selection != input_rules.BLANK: extra_bad.append('\u200b')
    if keys:
        good = {k: 'x' for k in keys}
        extra = next(n for n in ('extra', *('foundry_extra_%d' % i for i in range(len(keys) + 1))) if n not in keys)
        return {'bad': ['text', {}, dict(good, **{extra: 'x'}), {k: 'x' * (limit + 1) for k in keys}, {k: 1 for k in keys},
                        *[{**good, keys[0]: value} for value in extra_bad]], 'good': good}
    return {'bad': [None, 7, ['x'], 'x' * (limit + 1), *extra_bad], 'good': 'hello'[:limit]}


def judge(out, limit, expected=None, exit_code=0, output_limit=None):
    """(outcome, findings, qualifications) of the child's report; expected: how many refusal probes were sent."""
    probe = lambda p: isinstance(p, dict) and type(p.get('input')) is str and type(p.get('verdict')) is str and type(p.get('network_attempts')) is int
    if not isinstance(out, dict) or not isinstance(out.get('bad'), list) or not all(probe(p) for p in out['bad']):
        return 'RUN_FAILED', ['no single well-formed result line with this run\'s mark from the container (exit %s)' % exit_code], []
    if out.get('import') != 'ok': return 'IMPORT_FAILED', [str(out.get('import'))], []
    if exit_code != 0: return 'RUN_FAILED', ['the container exited %s after reporting' % exit_code], []
    good = out.get('good')
    text = lambda *keys: all(type(good.get(k)) is str for k in keys)
    answered = isinstance(good, dict) and type(good.get('network_attempts')) is int and (text('returned') or text('raised', 'message')) \
        and isinstance(good.get('first_hosts', []), list) and all(type(h) is str for h in good.get('first_hosts', []))
    if expected is not None and len(out.get('bad') or []) != expected or not answered:
        return 'RUN_FAILED', ['the report does not cover every probe'], []
    findings = []
    if out.get('limit') != limit: findings.append('limit in foundry_entry is %r, not the approved %d' % (out.get('limit'), limit))
    for probe in out.get('bad') or []:
        if probe['verdict'] != 'rejected': findings.append('input %s was not refused by the guard (%s)' % (probe['input'], probe['verdict']))
        elif probe['network_attempts']: findings.append('input %s: %d network attempts before the refusal' % (probe['input'], probe['network_attempts']))
    if not out.get('bad'): findings.append('no refused-input probe ran')
    good = out.get('good') or {}
    refused = good.get('raised') == 'ValueError' and good.get('message') == 'Foundry input contract rejected'
    if refused: findings.append('the good input was refused by the guard')
    reached = ('returned %s' % good['returned']) if 'returned' in good else '%s after %d network attempts (first: %s)' % (
        good.get('raised'), good.get('network_attempts', 0), ', '.join(good.get('first_hosts') or []) or 'none')
    observation = 'the good input was refused by the guard' if refused else 'the good input passed the guard and reached the agent: ' + reached
    qualifications = [observation, 'model answer NOT_RUN: the container has no network']
    qualifications.append('the package runs in the same process as the probes: a package that sets out to fake this report can, so this is not evidence against one')
    if output_limit is not None:
        if out.get('output_probes') != ['preserved', 'rejected', 'rejected', 'rejected']:
            findings.append('final response guard did not preserve boundary text and reject long and non-text responses')
        else:
            qualifications.append('synthetic response guard probes passed (limit %d); no model output measured' % output_limit)
    if findings: return 'GUARD_FINDINGS', findings, qualifications
    if 'raised' in good and not good.get('network_attempts'):  # the stand-in API keys are set, so this is the agent's own failure
        return 'AGENT_FAILED_BEFORE_NETWORK', ['the agent raised %s before any network call: %s; with stand-in API keys and no network, '
                                               'so a check of the key itself or of a setting the deployment provides can also cause this'
                                               % (good['raised'], ' '.join(str(good.get('message', '')).split())[:300])], qualifications[:1] + qualifications[2:]
    return 'GUARD_OBSERVED_IN_CONTAINER', findings, qualifications


def docker_ready():
    """True when the docker command answers with a server version within 15 seconds."""
    if not shutil.which('docker'): return False
    try: return subprocess.run(['docker', 'version', '--format', '{{.Server.Version}}'], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired): return False


MANUAL = 'Install and start Docker (Docker Desktop on macOS and Windows), then run the check again; Foundry runs nothing outside a container.'


def run(command, timeout, cancel, name, log):
    """Run one docker command; stdout and stderr are drained as they come (the last OUTPUT_LIMIT bytes of each kept, stderr
    written to `log`), and MARK is counted over the whole of stdout. A timeout, a cancellation or more than 64 times
    OUTPUT_LIMIT of output in all kills its container. Returns (exit code, stdout kept, MARK occurrences)."""
    started, total, marks = time.monotonic(), [0], [0]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    kept = {'out': bytearray(), 'err': bytearray()}
    def drain(stream, key):
        tail, needle = b'', MARK.encode()
        with stream:
            for chunk in iter(lambda: stream.read(65536), b''):
                total[0] += len(chunk); kept[key].extend(chunk); del kept[key][:-OUTPUT_LIMIT]
                if key == 'out': window = tail + chunk; marks[0] += window.count(needle) - tail.count(needle); tail = window[-(len(needle) - 1):]
    readers = [threading.Thread(target=drain, args=(process.stdout, 'out'), daemon=True), threading.Thread(target=drain, args=(process.stderr, 'err'), daemon=True)]
    for reader in readers: reader.start()
    try:
        while process.poll() is None:
            why = 'TIMED_OUT' if time.monotonic() - started > timeout else 'CANCELLED' if cancel is not None and cancel.is_set() else \
                  'OUTPUT_TOO_LARGE' if total[0] > 64 * OUTPUT_LIMIT else None
            if why:
                try: subprocess.run(['docker', 'kill', name], capture_output=True, timeout=30)
                finally: process.kill(); process.wait(timeout=60)
                raise Blocked('CONTAINER_CHECK_%s: %s' % (why, name))
            time.sleep(0.2)
        for reader in readers: reader.join(timeout=10)
        if total[0] > 64 * OUTPUT_LIMIT: raise Blocked('CONTAINER_CHECK_OUTPUT_TOO_LARGE: %s' % name)  # also when it finished between polls
    finally:
        Path(log).write_bytes(bytes(kept['err']))
    return process.returncode, bytes(kept['out']).decode('utf-8', 'replace'), marks[0]


def check(export_path, pins, facts, limit, requirements, folder, cancel=None):
    """The container check of one exported package; writes result.json in the new `folder` and returns the result."""
    if not docker_ready(): raise Blocked('CONTAINER_UNAVAILABLE: Docker is not running or not installed; nothing was run. ' + MANUAL)
    package = inventory(export_path)
    if tree_digest(package) != pins['tree_sha256']: raise Blocked('CONTAINER_CHECK_PACKAGE_CHANGED: the exported package no longer has the tree its job pinned at export')
    source = {k[len('source/'):]: v for k, v in package.items() if k.startswith('source/')}
    if tree_digest(source) != pins['candidate_tree']: raise Blocked('CONTAINER_CHECK_PACKAGE_CHANGED: source/ is not the approved candidate')
    return check_source(source, json_bytes(package['plan.json']), pins, facts, limit, requirements, folder, cancel)


def check_source(source, plan, pins, facts, limit, requirements, folder, cancel=None, *, preview=False):
    # Both exported packages and reviewed, not-yet-approved proposals use this isolated runner.
    if tree_digest(source) != pins['candidate_tree']:
        raise Blocked('CONTAINER_CHECK_PACKAGE_CHANGED')
    folder = Path(folder); folder.mkdir(parents=True)
    write_blobs(folder / 'source', source); (folder / 'env').mkdir()
    (folder / 'env' / 'requirements.txt').write_text(''.join(r + '\n' for r in requirements_of(requirements)))
    (folder / 'child.py').write_bytes(CHILD.read_bytes())
    image = IMAGES[PYTHON_OF.get(facts['framework'], '3.14')]
    name = 'foundry-check-' + uuid.uuid4().hex[:12]
    for step, command in (('download', download_command), ('install', install_command)):
        code, _, _ = run(command(image, folder / 'env', name + '-' + step), PREPARE_TIMEOUT, cancel, name + '-' + step, folder / (step + '.log'))
        if code: raise Blocked('CONTAINER_PREPARE_FAILED: %s of the declared dependencies as wheels failed (exit %d); see %s' % (step, code, folder / (step + '.log')))
    wheels = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((folder / 'env' / 'wheels').glob('*.whl')) if p.is_file() and not p.is_symlink()}
    (folder / 'dependencies.json').write_bytes(canonical({'resolved_at_check': True, 'reviewed': False, 'image': image,
                                                          'requirements': requirements, 'wheels_sha256': wheels}))
    selection = input_rules.selected(plan)
    output_limit = output_rules.selected(plan)
    sent, mark = probes(facts, limit, selection), secrets.token_hex(16)
    if preview:
        sent['preview'] = True
        if facts.get('exact_graph'):
            sent.update(exact_graph=True, good='x' * limit)
    if output_limit is not None:
        sent['output_limit'] = output_limit
    if tree_digest(inventory(folder / 'source')) != pins['candidate_tree'] or read_file(folder / 'child.py') != CHILD.read_bytes():
        raise Blocked('CONTAINER_CHECK_PACKAGE_CHANGED')
    code, stdout, marks = run(run_command(image, folder / 'env', folder / 'source', folder / 'child.py', dict(sent, mark=mark), name), RUN_TIMEOUT, cancel, name, folder / 'run.log')
    (folder / 'run.out').write_text(stdout)
    lines = [l[len(MARK) + len(mark) + 1:] for l in stdout.splitlines() if l.startswith(MARK + mark + ' ')]
    try: out = json.loads(lines[0]) if len(lines) == 1 and marks == 1 else None
    except ValueError: out = None
    outcome, findings, qualifications = judge(out, limit, len(sent['bad']), code, output_limit)
    if preview and outcome == 'GUARD_OBSERVED_IN_CONTAINER':
        effects = out.get('effects')
        keys = {'process_attempts', 'outside_write_attempts', 'scratch_opens', 'import_network_attempts'}
        if (type(effects) is not dict or set(effects) != keys
                or not all(type(n) is int and n >= 0 for n in effects.values())):
            outcome, findings = 'RUN_FAILED', ['missing preview observations']
        else:
            for key in sorted(keys - {'scratch_opens'}):
                if effects[key]:
                    findings.append(key)
            if facts.get('exact_graph') and 'returned' not in out['good']:
                findings.append('graph did not return at the input limit')
            if facts.get('exact_graph') and out['good']['network_attempts']:
                findings.append('unexpected graph network access')
            if findings:
                outcome = 'GUARD_FINDINGS'
    qualifications.append('%d dependency wheels resolved at check time, not reviewed (dependencies.json)' % len(wheels))
    result = {'outcome': outcome, 'native_sdk_execution': 'RUN_IN_CONTAINER_NO_NETWORK', 'findings': findings, 'qualifications': qualifications,
              'tree_sha256': pins['tree_sha256'], 'producer_revision': pins['producer_revision'], 'image': image, 'container_exit': code, 'child': out}
    raw = canonical(result); (folder / 'result.json').write_bytes(raw)
    return dict(result, file=str(folder / 'result.json'), file_sha256=digest(raw))
