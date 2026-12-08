"""Default test run: every tests*.py suite that needs nothing prepared outside this checkout.

    python -B -m platform_candidate_v014.run_tests          # default suites
    python -B -m platform_candidate_v014.run_tests --all    # also the installed-SDK suites (they FAIL with SDK_NOT_RUN without SDKs)

Installed-SDK suites are left out unless their environment variable is set. They are reported as SDK_NOT_RUN — not run,
and not a pass — and they still fail when named directly (their own docstrings explain why they never skip).
The temp folder is resolved first: Foundry refuses linked paths, and macOS temp folders sit behind the /var -> /private/var link.
"""
import argparse, os, sys, tempfile, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# suite -> environment variable that names its prepared SDK installation
NEEDS_SDK = {'tests_sdk': 'FOUNDRY_SDK_VENV', 'tests_sdk_frameworks': 'FOUNDRY_SDK_INSTALLATIONS', 'tests_sealed_container_docker': 'FOUNDRY_DOCKER_CHECK'}


def main(argv=None):
    parser = argparse.ArgumentParser(); parser.add_argument('--all', action='store_true'); parser.add_argument('-v', action='store_true')
    args = parser.parse_args(argv)
    tempfile.tempdir = os.path.realpath(tempfile.gettempdir()); os.environ['TMPDIR'] = tempfile.tempdir
    if not os.environ.get('FOUNDRY_PREFERENCES_TEST_EVIDENCE'):
        # The preference suite writes only into a new evidence folder inside the checkout and never reuses one.
        evidence = ROOT / 'evidence' / ('preferences-%d-%d' % (time.time_ns(), os.getpid())); evidence.mkdir(parents=True)
        os.environ['FOUNDRY_PREFERENCES_TEST_EVIDENCE'] = str(evidence)
    names, not_run = [], []
    for path in sorted(HERE.glob('tests*.py')):
        name = path.stem; variable = NEEDS_SDK.get(name)
        if variable and not args.all and not os.environ.get(variable): not_run.append('%s (%s not set)' % (name, variable)); continue
        names.append('platform_candidate_v014.' + name)
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(verbosity=2 if args.v else 1).run(suite)
    for item in not_run: print('SDK_NOT_RUN: %s - not run, not a pass' % item)  # ASCII: a cp949 console cannot encode an em dash
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__': raise SystemExit(main())
