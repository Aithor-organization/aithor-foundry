"""The demo at the top of README.md and README.ko.md must be real output: each `$ foundry ...` line is run (as the
installed `foundry` command's module) against a temporary workspace, and the lines printed under it must appear in what the command actually writes."""
import json
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READMES = ('README.md', 'README.ko.md')
COMMAND = '$ foundry '
MODULE = 'platform_candidate_v014.cli'  # what pyproject.toml installs as `foundry`


def demos(text):
    """(command arguments, expected lines, block kind) for every fenced block that starts with a command line."""
    found = []
    for block in text.split('```')[1::2]:
        kind, _, body = block.partition('\n')
        lines = body.rstrip('\n').split('\n')
        if lines[0].startswith(COMMAND): found.append(([MODULE, *lines[0][len(COMMAND):].split()], lines[1:], kind.strip()))
    return found


def run(args, workspace):
    return subprocess.run([sys.executable, '-B', '-m', *args, '--workspace', workspace], cwd=ROOT, capture_output=True,
                          text=True, encoding='utf-8', timeout=300)


class ReadmeDemo(unittest.TestCase):
    def test_foundry_command_is_the_cli_module(self):
        text = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        self.assertIn('foundry = "%s:main"' % MODULE, text)


    def test_demo_lines_are_real_output(self):
        for name in READMES:
            blocks = demos((ROOT / name).read_text(encoding='utf-8'))
            self.assertEqual([kind for _, _, kind in blocks], ['console', 'diff'], name)
            for args, expected, kind in blocks:
                with self.subTest(readme=name, kind=kind), tempfile.TemporaryDirectory() as workspace:
                    result = run(args, workspace)
                    if kind == 'console':  # the unsafe example: refused, so nothing can be approved or exported
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertEqual(result.stderr.strip().split('\n'), expected)
                    else:  # the safe example: the diff lines appear in this order in the review
                        self.assertEqual(result.returncode, 0, result.stderr)
                        printed = result.stdout.split('\n')
                        start = printed.index(expected[0])
                        self.assertEqual(printed[start:start + len(expected)], expected)

    def test_candidate_commands_and_archive_are_in_sync(self):
        from platform_candidate_v014 import cli
        folder = ROOT / 'packaging/npm'
        meta = json.loads((folder / 'package.template.json').read_bytes())
        # The registry pin is independent of the next locally built candidate.
        package = f"{meta['name']}@0.1.0-rc.1"
        archive = f"{meta['name']}-{meta['version']}.tgz"
        guide = (ROOT / 'docs/NPM.md').read_text(encoding='utf-8')
        self.assertIn('npm install -g --offline --ignore-scripts ./' + archive, guide)
        self.assertIn('npm install -g --ignore-scripts ' + package, guide)
        files = (folder / 'files.txt').read_text().splitlines()
        self.assertEqual(files, sorted(set(files)))
        self.assertTrue(all((ROOT / file).is_file() for file in files))
        parser = cli.parser()
        for name in READMES:
            text = (ROOT / name).read_text(encoding='utf-8')
            installs = re.findall(r'^npm install .+$', text, re.M)
            self.assertEqual(installs, ['npm install -g --ignore-scripts ' + package], name)
            commands = []
            for block in text.split('```')[1::2]:
                for line in block.splitlines()[1:]:
                    argv = shlex.split(line)
                    if not argv or argv[0] not in ('foundry', meta['name']):
                        continue
                    if argv[1] in ('--help', 'doctor', 'self-test'):
                        continue
                    if '>' in argv:
                        argv = argv[:argv.index('>')]
                    commands.append(parser.parse_args(argv[1:]).command)
            self.assertEqual(commands, ['deliver', 'jobs', 'receipt', 'verify'], name)

    def test_unsafe_example_is_the_shell_call_shown(self):
        source = (ROOT / 'examples/unsafe-shell-agent/input/graph.py').read_text(encoding='utf-8')
        for name in READMES:
            shown = demos((ROOT / name).read_text(encoding='utf-8'))
            text = (ROOT / name).read_text(encoding='utf-8')
            python = text.split('```python\n', 1)[1].split('```', 1)[0]
            self.assertIn(python, source, name)
            self.assertIn('examples/unsafe-shell-agent/input', shown[0][0], name)


if __name__ == '__main__':
    unittest.main()
