# Local setup

The CLI requires Python 3.12 or newer. The optional desktop requires Tk. See [npm installation](NPM.md) for the source archive. No dependencies are installed automatically.
Python 3.11 is refused: it raises no audit event when a thread starts, so
`foundry/runtime_guard.py` could not deny thread starts there.

## Virtual environment

The app uses only the standard library, so the venv stays empty.

| OS | Create | Run with |
|---|---|---|
| Windows | `py -3.12 -m venv .venv` | `.venv\Scripts\python.exe`; `start-foundry-platform-candidate.cmd` uses `.venv\Scripts\pythonw.exe` |
| Linux / macOS | `python3.12 -m venv .venv` | `.venv/bin/python` |

On macOS with Homebrew Python, also install `python-tk@3.x`; see the
[macOS quick start](../platform_candidate_v014/docs/MACOS_QUICKSTART.ko.md).

## Optional adapters

The AgentShield static compiler (security review) is included in `shield_core/`
and runs by default. Loop and the native Compiler are external components and
are not distributed here. Their installation input (`cores.lock.json`) is absent,
and each adapter reports itself unavailable. Their absence does not block static A delivery.
When Shield is absent, its review is NOT_RUN. Failure of an installed Shield
blocks approval. See docs/SECURITY_REVIEW.md for the exact dispositions.

## Tests

```bash
python -B -m platform_candidate_v014.run_tests
python -B -m unittest discover -s tests -t .
```

The installed-SDK suites need a prepared Linux venv and report `SDK_NOT_RUN`
otherwise. That is "not run", not a pass.

## Building the desktop program

Build in a separate venv so the app venv stays empty. PyInstaller and its
dependencies are pinned by version and SHA-256 in
`platform_candidate_v014/build_pyinstaller.lock`.

Windows:

    py -3.12 -m venv %USERPROFILE%\FoundryWork\build-venv
    %USERPROFILE%\FoundryWork\build-venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: --no-deps -r platform_candidate_v014\build_pyinstaller.lock
    %USERPROFILE%\FoundryWork\build-venv\Scripts\python.exe -I platform_candidate_v014\build_program.py --source . --output %USERPROFILE%\FoundryWork\build-out
    %USERPROFILE%\FoundryWork\build-out\dist\FoundryDeliveryCandidate\FoundryDeliveryCandidate.exe --check

The output folder must not exist yet. The Windows EXE is unsigned
(`BUILD_RECEIPT.json` records `codesign: not applied`). macOS signing and
notarization are described in the macOS quick start.

## Continuous integration

`.github/workflows/ci.yml` runs both test suites with Python 3.12, then a locked
PyInstaller build plus `--check`. Pull requests run Windows and Linux; pushes to
`main` and manual runs also run macOS. Installed-SDK suites stay `SDK_NOT_RUN` there.
