"""Source-only installed launcher. Uses the selected isolated interpreter and the local package."""
import sys

if sys.implementation.name != 'cpython' or sys.version_info < (3, 12):
    raise SystemExit(86)

import argparse
import hashlib
import json
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / 'runtime'
SAMPLE = RUNTIME / 'examples/langgraph-input-guard/input'


def verify_install():
    # Local consistency only. Distribution integrity comes from a separately verified archive.
    manifest = json.loads((ROOT / 'manifest.json').read_bytes())
    expected = manifest['files']
    actual = set()
    for folder in ('runtime', 'bin'):
        base = ROOT / folder
        if base.is_symlink() or not base.is_dir():
            raise ValueError('invalid package folder')
        for path in base.rglob('*'):
            if path.is_symlink() or path.is_junction():
                raise ValueError('unexpected link in package')
            if not path.is_dir():
                actual.add(path.relative_to(ROOT).as_posix())
    if actual != set(expected):
        raise ValueError('package file list changed')
    for name in sorted(actual):
        path = ROOT / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected[name]:
            raise ValueError('package checksum mismatch for ' + name)
    info = json.loads((ROOT / 'package.json').read_bytes())
    if (info['name'], info['version']) != ('aithor-foundry', manifest['version']):
        raise ValueError('package metadata mismatch')
    return manifest


def emit(data):
    print(json.dumps(data, ensure_ascii=False, sort_keys=True))


def diagnose(command, args, version):
    parser = argparse.ArgumentParser(prog='aithor-foundry ' + command)
    parser.add_argument('--json', action='store_true')
    opts = parser.parse_args(args)
    from platform_candidate_v014.engine import Engine, revision
    from platform_candidate_v014.dependencies import cores
    from platform_candidate_v014 import human_presence
    human_presence.engine_options()
    cores.check_pack(cores.shield_pack())
    try:
        import tkinter
        tk = str(tkinter.TkVersion)
    except (OSError, ImportError):
        tk = 'unavailable (optional GUI)'
    data = dict(version=version, python=sys.version.split()[0], interpreter=sys.executable,
                platform=sys.platform, tkinter=tk, display='NOT_TESTED', revision=revision(),
                package='VERIFIED', shield='PIN_CHECKED', agent_execution='NOT_RUN')
    if command == 'self-test':
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as tmp:
            engine = Engine(Path(tmp) / 'store')
            try:
                row = engine.prepare(SAMPLE)
                data['shield'] = row['payload']['checks']['security_review']['status']
                data['review'] = row['state']
                if data['shield'] != 'REVIEWED' or data['review'] != 'REVIEW_REQUIRED':
                    raise ValueError('bundled example could not be reviewed')
            finally:
                engine.close()
    data['status'] = 'OK'
    if opts.json:
        emit(data)
    else:
        for key, value in data.items():
            print(key, value)
    return 0


def main(args):
    manifest = verify_install()
    sys.path.insert(0, str(RUNTIME))
    command = args[0] if args else '--help'
    if command in ('-v', '--version'):
        print(manifest['version'])
        return 0
    if command in ('doctor', 'self-test'):
        return diagnose(command, args[1:], manifest['version'])
    if command == 'app':
        try:
            from platform_candidate_v014 import desktop
        except ImportError as exc:
            raise ValueError('The optional desktop requires Python with Tk. CLI commands work without Tk.') from exc
        if args[1:] == ['--check']:
            with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as tmp:
                window = desktop.tk.Tk()
                window.withdraw()
                ui = desktop.Desktop(window, Path(tmp) / 'store')
                try:
                    window.update_idletasks()
                    ui.language.set('ko')
                    window.update_idletasks()
                finally:
                    ui.close()
                emit(dict(status='GUI_OK', window='created_and_closed', workspace='temporary'))
            return 0
        sys.argv = ['aithor-foundry app', *args[1:]]
        return desktop.main()
    from platform_candidate_v014 import cli
    sys.argv[0] = 'aithor-foundry'
    if command in ('-h', '--help'):
        cli.parser().print_help()
        print('\nAdditional commands: doctor [--json], self-test [--json], app [--check | --workspace PATH], --version')
        return 0
    return cli.main(args)


if __name__ == '__main__':
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception as exc:
        print('Foundry startup failed:', str(exc).replace('\n', ' '), file=sys.stderr)
        raise SystemExit(2)
