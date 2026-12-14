"""Exercise the actual archive, npm-generated shims and CLI in a disposable prefix."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def run(cwd, command, *args, status=0, env=None):
    result = subprocess.run([str(x) for x in (command, *args)], cwd=cwd, env=env,
                            input='', capture_output=True, encoding='utf-8', errors='replace', timeout=120)
    if result.returncode != status:
        raise RuntimeError(f'{command} {args} returned {result.returncode}, expected {status}\n'
                           f'{result.stderr[-900:]}\n{result.stdout[-500:]}')
    return result.stdout


def check(ok, description):
    if not ok:
        raise RuntimeError(description)


def deliver_for_fixture(cwd, app, sample, store, output, env):
    """Only this script's bundled test example. No outside agent input is accepted."""
    import errno
    import pty
    import re
    import select
    master, slave = pty.openpty()
    process = subprocess.Popen([app, 'deliver', sample, '--workspace', store, '--out', output],
                               cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    try:
        deadline = time.monotonic() + 90
        data = b''
        sent = False
        while time.monotonic() < deadline and len(data) < 2**20:
            if not select.select([master], [], [], 1)[0]:
                if process.poll() is not None:
                    break
                continue
            try:
                block = os.read(master, 16384)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    break
                raise
            if not block:
                break
            data += block
            prompt = re.search(rb'\r?\n(APPROVE [a-f0-9]{64})\r?\n> $', data)
            if prompt and not sent:
                os.write(master, prompt[1] + b'\n')
                sent = True
        check(sent and process.wait(timeout=8) == 0, repr(data[-450:]))
        return re.search(rb'\r?\nJob: ([0-9a-f]{32})\r?\n', data)[1].decode()
    finally:
        os.close(master)
        if process.poll() is None:
            process.kill()
            process.wait()


def smoke(archive, base, gui):
    npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
    check(npm, 'npm unavailable')
    prefix = base / 'local'
    options = ['--prefix', prefix, '--global', '--offline', '--ignore-scripts', '--no-fund', '--no-audit']
    env = {**os.environ, 'FOUNDRY_PYTHON': sys.executable, 'FOUNDRY_HUMAN_PRESENCE': 'off',
           'NPM_CONFIG_CACHE': str(base / 'cache'), 'NPM_CONFIG_UPDATE_NOTIFIER': 'false'}
    work = base / '한글 and spaces'
    work.mkdir()
    # A directory with a matching module name in the caller's cwd must not be imported.
    (work / 'json.py').write_text("raise RuntimeError('working directory imported')\n")
    run(work, npm, 'install', *options, archive, env=env)
    win = os.name == 'nt'
    app = prefix / ('aithor-foundry.cmd' if win else 'bin/aithor-foundry')
    package = prefix / ('node_modules' if win else 'lib/node_modules') / 'aithor-foundry'
    sample = package / 'runtime/examples/langgraph-input-guard/input'
    shutil.copytree(sample, work / 'input folder')
    sample = work / 'input folder'
    store = work / 'my jobs'
    def cli(*args, status=0):
        return run(work, app, *args, env=env, status=status)
    report = json.loads(cli('doctor', '--json'))
    check('verify' in cli('--help'), 'missing receipt verification')
    check('aithor-foundry' in cli('inspect', '--help'), 'wrong CLI name')
    check(report['status'] == 'OK' and report['version'] == cli('--version').strip(), 'version or doctor')
    check(json.loads(cli('self-test', '--json'))['shield'] == 'REVIEWED', 'self-test')
    if gui:
        check(json.loads(cli('app', '--check'))['status'] == 'GUI_OK', 'Tk window')
    run(work, app, 'doctor', status=2, env={**env, 'FOUNDRY_PYTHON': str(base/'missing')})
    review = json.loads(cli('inspect', sample.name, '--workspace', store, '--json'))
    check(review['status'] == 'REVIEW_REQUIRED', 'inspection')
    cli('deliver', sample, '--workspace', store, '--out', work/'denied', status=3)
    check(not (work/'denied').exists(), 'piped approval')
    if not win:
        output = work / 'approved'
        job = deliver_for_fixture(work, app, sample, store, output, env)
        pins = work / 'pins.json'
        pins.write_text(cli('receipt', job, '--workspace', store), encoding='utf-8')
        check(json.loads(cli('verify', output, '--pins', pins))['status'] == 'STATIC_A_PACKAGE_ADMITTED', 'receipt')
        (output / 'verification.json').write_bytes(b'{}')
        cli('verify', output, '--pins', pins, status=2)
    before = cli('jobs', '--workspace', store)
    backup = base / 'saved'
    saved = json.loads(cli('backup', '--workspace', store, '--out', backup))
    fresh = base / 'restored'
    cli('restore', backup, '--sha256', saved['sha256'], '--out', fresh)
    check(before == cli('jobs', '--workspace', fresh), 'backup mismatch')
    target = package / 'runtime/platform_candidate_v014/engine.py'
    target.write_bytes(target.read_bytes() + b'\n# accidental edit\n')
    cli('doctor', status=2)
    run(work, npm, 'uninstall', *options, 'aithor-foundry', env=env)
    check(not app.exists() and store.exists(), 'removal')
    run(work, npm, 'install', *options, archive, env=env)
    check(before == cli('jobs', '--workspace', store), 'workspace lost after reinstall')
    check(json.loads(cli('ledger-check', '--workspace', store))['status'] == 'OK', 'history')
    run(work, npm, 'uninstall', *options, 'aithor-foundry', env=env)
    print(json.dumps(dict(status='PASS', version=report['version'], python=report['python'],
                          platform=sys.platform, node=run(work, 'node', '-v').strip(),
                          npm=run(work, npm, '-v').strip(), desktop_checked=gui,
                          terminal_roundtrip=not win, restored=True, reinstalled=True)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--gui', action='store_true')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as folder:
        smoke(args.archive.resolve(), Path(folder), args.gui)
