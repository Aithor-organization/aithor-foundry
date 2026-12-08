# Dependency-free raw Python static delivery

`raw-python-single-pure-function-static-v1-candidate` connects the existing
Foundry-owned pure IR to review, exact hash approval, candidate storage, static
verification, A export, captured-byte consumption and normal reopening.
This is a narrow source contract, not general Python or mixed SDK support.

Input is exactly `agent.py`, `pyproject.toml` and `fixtures.json`. Metadata has
only `[project]` name, version and `dependencies=[]`. Build configuration,
additional files, manifests and SDK dependencies are refused. `agent.py` has
one undecorated synchronous `def agent(state)` with no annotations, defaults,
type parameters or other module statements, and one indented dict return.
Return values use string literals, `state["input"]`, concatenation and
argument-free `.upper()`/`.lower()`. Output keys are preserved; there need not
be an `answer` key. Existing pure-core source/AST/depth/value/fixture budgets
apply. The adapter never imports or executes the supplied Python.

Example:

```python
def agent(state):
    return {"answer": "DRAFT:" + state["input"].lower(), "review": "UNAPPROVED"}
```

Supply 4–128 authored cases, each with exactly `id`, `input: {input: string}`
and `expected: {string keys: string values}`. Every original result must match
its oracle before a proposal exists. This oracle is authored evidence, not
customer authentication, approval or a production quality measurement.
The maximum input length is an integer 1–10000; fixtures must fit the selected
limit. The patch inserts the existing exact-dict/input-key/string/length guard
at function entry before the unchanged return. Original source bytes,
comments, output fields and other files remain intact. Recheck requires the
exact proposed candidate bytes, exact guard AST, unchanged original function
AST after removing that guard, and equivalent owned-IR fixture results.
Malformed or over-limit inputs are intentionally newly rejected. Static
checks do not execute the guard or prove a target interpreter environment.

The desktop uses its existing proposal/diff/confirmation/save/recheck/A export
controls. New plan/package schemas distinguish raw source from SDK packages.
The A package has 13 files: original/candidate three-file sets plus plan,
verification, handoff, README, manifest and the two runtime policy bundle files
(`runtime-policy.json`, `signing-request.json`; see docs/RUNTIME_POLICY_BUNDLE.md). The consumer accepts separately
reviewed seven pins, rederives the candidate from original bytes, and checks
oracle, authority, limitation and handoff bindings. Pins establish record/byte
agreement, not cryptographic source authentication. Reopening retains job and
export records but never inherits session approval. Normal Linux identity,
lease, revision, recovery and append-only export intent contracts still apply.
Old UNKNOWN records and stores are not migrated or automatically retried.

Installed-SDK checking/result linking is unsupported and refused before an
attempt starts. `native_sdk_execution=NOT_RUN` remains in the shared receipt;
this does not imply that a raw package has an SDK dependency. Source revision
includes the raw adapter and its reused pure core/guard implementation.

Dynamic import/getattr, file/network effects, arbitrary calls, async/await,
framework orchestration and unverified composition are refused. A manifest's
source map is not an execution graph or permission. Adding dependency-free
metadata cannot make an effectful function admissible. The old raw source
with no metadata/fixtures is not silently rewritten; the author supplies the
explicit review package, preserving the original source separately.

Verification: `python -B -m unittest tests.test_raw_static_delivery` is a
headless source/IR and local Engine test, using temporary stores and real
local process identity where supported. UI assertions use Tcl/widget doubles,
not a real window. It does not install/import SDKs or execute target Python.
No native Python/SDK run, OS sandbox, real GUI input, business operation,
performance improvement or Studio integration is claimed.
