# CrewAI: bounded single-start Flow static delivery

This is a new original-source profile, distinct from the historical exact B6/B7-derived CrewAI review package. It admits exactly flow.py, sdk_admission.py, pyproject.toml and fixtures.json. No input module, vendor DSL, metadata gate, Flow, SDK or model is executed.

## Historical trust boundary remains intact

foundry/review/return_adapter.py validates the separately reviewed B6 manifest, package bytes, original B7 tree/vendor/definition and explicit input bound before invoking the host-supplied validate_closed callback. The callback is the host's trusted closed-definition validator, not data/code supplied by an input package. package_consumer.py checks its caller's separate reviewed manifest pin and the original/oracle bindings, retaining unavailable/non-transfer flags. These are source-review checks, not identity authentication or SDK execution permission. The existing API and pins are unchanged. New source does not inherit its approvals, oracle results or trust.

The new four-file source profile requires fresh inspection, exact hash approval, candidate/recheck and export pins. The old ten-file package is not admitted as this input. No permissive callback replaces validate_closed. The reviewed SDK metadata-gate source is reused byte-for-byte (SHA256 3933bfb4aec921662374de4e180a639c0c3ccf1eb37cbcd4c9e6bb0fdf7d368d), not invoked or represented as a complete environment admission.

## Exact new source contract

flow.py has a fixed metadata-gate import/call before the CrewAI import, one ReviewFlow(Flow), one @start() render_review(self), and public run(payload) which calls ReviewFlow().kickoff(inputs={"payload": payload}). Only the returned pure string expression varies: string literals, self.state["payload"]["input"], concatenation, upper/lower. No other methods, decorators/listeners, state paths, Agents/Tasks/Crews, delegation, await, dynamic calls, effects or extra source statements.

Only the return line may differ from this file:

```python
from sdk_admission import require_runtime_metadata
require_runtime_metadata()
from crewai.flow.flow import Flow, start

class ReviewFlow(Flow):
    @start()
    def render_review(self):
        return "REVIEW: " + self.state["payload"]["input"].upper()

def run(payload):
    return ReviewFlow().kickoff(inputs={"payload": payload})
```

sdk_admission.py must be the reviewed metadata gate, byte for byte. Write it with:

```
python3 -c "import pathlib; from foundry.review.crewai_adapter import SDK_ADMISSION; pathlib.Path('my-flow/sdk_admission.py').write_bytes(SDK_ADMISSION.encode())"
```

Metadata requires sole crewai==1.15.30 and requires-python=">=3.10,<3.14"; this is not an installed dependency lock. The current Python used for static inspection does not prove native SDK compatibility. Four to 128 independent authored fixtures use logical input dict and answer string; the owned IR bridge is not an observed Flow state/output result.

The candidate preserves original return/wrapper bytes, metadata gate and other files. It adds an exact payload-dict/key/string/length guard both at public run entry before Flow construction and at the start callback before the original return. Input handling changes for malformed/over-bound payloads are shown in the plan. Importing flow.py would already query metadata and import the SDK before run: these payload guards do not prevent or verify SDK/module initialization effects. Missing SDK state or scheduling semantics are not simulated as runtime success.

## Current lifecycle and limits

Inspect → exact APPROVE <plan hash> → save separate candidate → recheck → A export to a new folder → byte consumption/reopen is supported statically. CrewAI-specific plan/package schema and nested payload contract are verified by the existing consumer. Producer revision includes this profile and the original reviewed metadata source. Existing Linux lease, session-only identity-bound approval, source/revision checks, recovery/UNKNOWN and export intent/commit records remain effective. Old jobs are not migrated or rebound.

Installed-SDK check (2026-11-05): an exported job of this profile can run the installed-SDK check from the GUI or `sdk_delivery`, with the venv `sdk_prepare --target crewai --python <python3.13>` makes from the reviewed `sdk_crewai_cp313.lock` (CPython 3.13, 137 hash-pinned wheels; crewai 1.15.30 does not support 3.14). It runs the package's original and candidate `flow.py and sdk_admission.py` through the admitted `run(payload)`, which builds the Flow and calls `kickoff()` on the authored fixtures and the input-contract probes, with no provider model or credentials; the audit hook denies network, process and file writes; only for this target, writes by installed SDK code inside the check's private HOME/TMPDIR (credential key, temp, storage and lock files) are tolerated and listed in `scratch_writes` and `SDK_SCRATCH_WRITES`, while writes elsewhere or by package code stay denied. The SDK's telemetry, tracking, tracing and version-check switches are set off and recorded. A venv of another target is refused before it starts, with the command that prepares the right one. It is refused before start (`SDK_HOST_LOCAL_SOCKETS_BLOCKED`, NOT_RUN) on hosts that drop local socket-pair data. B/Studio conversion, general agent orchestration, actual tool GUI input, operating quality, optimization and performance remain unverified. Static PASS is not ready-to-run release or OS security certification.

Regression: python -B -m unittest tests.test_crewai_static_delivery -v. Two authored workloads (purchase review draft; normalized asset index) and malformed/altered/unsupported input/package controls. Tests use real local process identity for the new lifecycle; the legacy validator HOLD is a disclosed unit control, not a supplied production validator. No SDK or model runs.

Public source references: the preserved commit's [Flow re-export surface](https://raw.githubusercontent.com/crewAIInc/crewAI/38db11e3324fa0e23beb5eecd0d87e8e31ca2bb0/lib/crewai/src/crewai/flow/flow.py) and [project metadata](https://raw.githubusercontent.com/crewAIInc/crewAI/38db11e3324fa0e23beb5eecd0d87e8e31ca2bb0/lib/crewai/pyproject.toml). Existing reviewed local Flow authoring source is reused as the contract reference; no runtime source is installed or executed by this work.
