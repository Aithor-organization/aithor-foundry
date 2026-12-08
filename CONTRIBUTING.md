# Contributing

Thank you for helping. During the alpha, please open an issue before a large
change so the scope can be agreed first.

## Ground rules

- Foundry never imports or executes the agent code it inspects. Changes must keep that.
- A new input shape needs its own profile, exact admission rules and refusal codes;
  do not widen an existing profile silently.
- Every refusal keeps its code first; guidance is appended after it.
- Add tests with the change. Both suites must pass:

```bash
python3 -B -m platform_candidate_v014.run_tests
python3 -B -m unittest discover -s tests -t .
```

Use Python 3.12 or newer **with Tk** (`python3 -c "import tkinter"` must succeed;
Homebrew: `brew install python-tk@3.14`, Debian/Ubuntu: `apt install python3-tk`).
Without Tk the desktop suites end in import errors. On Linux, run them under a
display such as `xvfb-run`.

Contributions are accepted under the Apache License 2.0 (see LICENSE).
