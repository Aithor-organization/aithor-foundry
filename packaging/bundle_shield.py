"""Refresh shield_core/ (the bundled AgentShield static compiler) from an AgentShield checkout, and re-pin it.

    python3 packaging/bundle_shield.py <AgentShield checkout> --version <AgentShield version>

Copies only the modules the static compiler imports, unchanged; `agent_shield/__init__.py` is Foundry's own one-line
file, because the upstream one imports the whole product. Review the diff before committing: this adopts new engine code.
"""
import argparse
import ast
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'shield_core'
INIT = b'"""AgentShield static compiler subset bundled with Foundry (see ../README.md). Replaces the upstream __init__.py."""\n'


def modules(package):
    """`compiler` and every module it reaches through relative imports."""
    found, todo = set(), ['compiler']
    while todo:
        name = todo.pop()
        if name in found: continue
        found.add(name)
        for node in ast.walk(ast.parse((package / (name + '.py')).read_bytes())):
            if isinstance(node, ast.ImportFrom) and node.level:
                names = [node.module.split('.')[0]] if node.module else [a.name for a in node.names]
                todo += [n for n in names if (package / (n + '.py')).is_file()]
    return sorted(found)


def lock(version, files):
    return {'path': 'shield_core', 'version': version, 'extensions': ['.py'],
            'files': {name: hashlib.sha256(raw).hexdigest() for name, raw in sorted(files.items())}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0]); parser.add_argument('source'); parser.add_argument('--version', required=True)
    args = parser.parse_args(argv); source = Path(args.source).resolve(); package = source / 'src/agent_shield'
    git = lambda *words: subprocess.run(['git', '-C', str(source), *words], capture_output=True, text=True, check=True, timeout=30).stdout.strip()
    if git('status', '--porcelain', '--', 'src/agent_shield', 'LICENSE', 'NOTICE'): raise SystemExit('refused: the AgentShield checkout has uncommitted changes')
    files = {'agent_shield/%s.py' % name: (package / (name + '.py')).read_bytes() for name in modules(package)}
    files['agent_shield/__init__.py'] = INIT
    (OUT / 'agent_shield').mkdir(parents=True, exist_ok=True)
    for path in (OUT / 'agent_shield').glob('*.py'): path.unlink()
    for name, raw in files.items(): (OUT / name).write_bytes(raw)
    for name in ('LICENSE', 'NOTICE'): (OUT / name).write_bytes((source / name).read_bytes())
    (OUT / 'lock.json').write_text(json.dumps(dict(lock(args.version, files), commit=git('rev-parse', 'HEAD')), indent=1) + '\n', encoding='utf-8')
    print('%d modules pinned' % len(files))


if __name__ == '__main__': main()
