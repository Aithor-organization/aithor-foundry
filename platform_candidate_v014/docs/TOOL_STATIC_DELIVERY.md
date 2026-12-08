# Bounded PydanticAI / Google ADK static delivery

Current source authoring profiles: pydantic-ai-slim==2.64.0 FunctionToolset and google-adk==2.13.0 FunctionTool. This adopts the reviewed three-file candidate into the current Engine; it does not adopt its older engine, identity or core doubles. Existing Linux lease, interrupted-effect records, exact session approval and export intent/commit history remain in use. tool_profile.py participates in the producer revision. Existing jobs are never migrated or rebound; new source revisions need new review jobs.

Input: exactly tool.py, pyproject.toml, fixtures.json. One exact SDK import and binding, async transform(state: dict) -> dict with one answer field, bounded string literals/input/concat/upper/lower only. See tool_profile.TARGETS and tests/test_tool_static_delivery.py. Four to 128 independent authored fixtures are required. Mixed SDK imports/dependencies, aliases, decorators, await, callback cross-calls, effects, already guarded sources and arbitrary Agent/Runner orchestration remain explicit refusals.

Only the answer expression may differ from these files.

PydanticAI:

```python
from pydantic_ai import FunctionToolset

async def transform(state: dict) -> dict:
    return {"answer": "TAG:" + state["input"].upper()}

toolset = FunctionToolset([transform])
```

Google ADK:

```python
from google.adk.tools import FunctionTool

async def transform(state: dict) -> dict:
    return {"answer": "TAG:" + state["input"].upper()}

tool = FunctionTool(func=transform)
```

Inspection never imports submitted Python or SDKs. It proposes an exact state-dict/key/string/length guard before the original return; invalid/over-bound states intentionally change to rejection. Original business expression bytes and other files stay unchanged. Review the exact diff and limitations, approve APPROVE <full plan hash>, save candidate, recheck, export A to a new directory, and reopen the recorded job. A contains 13 files including original/source, plan, verification, manifest, handoff and the two runtime policy bundle files (docs/RUNTIME_POLICY_BUNDLE.md). Its platform/version and nested state contract name the actual SDK. No SDK installation or execution follows.

The existing static consumer re-derives the exact candidate from original bytes, checks the seven externally recorded export pins, required NOT_RUN/non-transfer fields, tool report metadata and the nested input contract. This is byte-bound static admission, not source authentication, an OS sandbox, native SDK success or a ready-to-run release. B conversion is unsupported.

Installed-SDK check (2026-11-05): an exported job of this profile can run the installed-SDK check from the GUI or `sdk_delivery`, with the venv `sdk_prepare --target pydantic-ai|google-adk` makes from the reviewed `sdk_pydantic_ai_cp314.lock / sdk_google_adk_cp314.lock` (CPython 3.14, 17 / 48 hash-pinned wheels). It runs the package's original and candidate `tool.py` through PydanticAI's `Agent.run_sync` with the SDK's local `FunctionModel` scripting one tool call, or ADK's `FunctionTool.run_async` on the authored fixtures and the input-contract probes, with no provider model or credentials; the audit hook denies network, process and file writes. A venv of another target is refused before it starts, with the command that prepares the right one. PydanticAI is refused before start (`SDK_HOST_LOCAL_SOCKETS_BLOCKED`, NOT_RUN) on hosts that drop local socket-pair data, such as agent sandboxes. Only a result whose package pins equal this job's export pins is linked. Historical PydanticAI/ADK public tool comparisons are separate evidence, not Agent/provider/model orchestration or proof of these latest bytes.

Regression: python -B -m unittest tests.test_tool_static_delivery -v. The source tests are AST/owned-IR tests; delivery tests use temporary stores and actual local process identity, not human-presence verification. UI guidance uses Tcl and widget doubles with no window. Core availability is reported honestly. The admitted exact async tool subset is not general multi-framework support. CrewAI static review delivery, OpenAI adapter gaps and mixed/raw analysis retain their separate contracts.


OpenAI static continuation (2026-11-04): the additional [flat-string function-tool profile](OPENAI_STATIC_DELIVERY.md) supports bounded source review/approval/candidate/A delivery/consumption/reopen. It has a distinct argument/result contract; it is not the nested-state PydanticAI/ADK profile, an Agent/Runner runtime, SDK execution permission or Studio integration.


CrewAI static continuation (2026-11-04): the separate [single-start Flow source profile](CREWAI_STATIC_DELIVERY.md) connects strict original-source inspection and exact approval to candidate/A export/byte consumption/reopen. It preserves the historical B6/B7 API and host-validator boundary; no inherited authority or native SDK/Flow/Studio execution is granted.
