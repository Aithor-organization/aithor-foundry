# OpenAI Agents SDK: bounded static function-tool delivery

The original source candidate now accepts one **flat input:string → string callback** with `openai-agents==0.23.1`. This is source inspection and delivery, not SDK, Agent, Runner or provider/model execution. The installed-SDK check (2026-11-05, below) runs the admitted tool through the SDK's own `FunctionTool`; it is not Agent, Runner or model execution.

Exactly three input files: tool.py, pyproject.toml, fixtures.json. The Python shape is:

```python
from agents import function_tool

async def transform(input: str) -> str:
    return "Draft: " + input

tool = function_tool(transform, strict_mode=True, use_docstring_info=False, failure_error_function=None)
```

pyproject.toml contains only [project] name, version and sole dependency openai-agents==0.23.1. Only one return containing string literals, input, concatenation, upper()/lower() is admitted. No decorators, extra parameters/defaults, other globals, context arguments, dynamic binding, effectful functions, await, Agent/Runner calls, extra files or mixed dependencies. Four to 128 authored oracle fixtures are required. Unsupported input is refused, not sent to an SDK.

The source patch inserts an exact-string and length guard at callback entry. It preserves the original return bytes and other files. This intentionally adds callback rejection for non-string/over-bound values. SDK JSON parsing, coercion, extra-key handling and validation remain unobserved. strict_mode=True is an exact source requirement, not an authentication or security proof. failure_error_function=None is preserved; SDK behavior is not simulated as a success receipt.

Fixtures use {"input":{"input":"text"},"expected":{"answer":"text"}} with unique id. That is an **owned-IR normalization**, not the native callback signature/result. Before normalization, every free name except input is refused: the bridge cannot make an undeclared state variable valid. The native source callback accepts a string and returns a string. Consumers verify this explicit input/output contract and cannot relabel it as the other profiles' nested-state dictionary.

Use the existing inspect → exact APPROVE <plan hash> → save candidate → recheck → A export to a new directory → reopen flow. The same static consumer checks the 11 output files, external recorded seven pins, source-derived profile/version, plan/report/handoff, preserved limitations and same candidate bytes. Producer revision includes openai_tool_profile.py. Session-only approval, current Linux lease/recovery and interrupted export records are unchanged. Old jobs are not migrated/rebound.

Installed-SDK check (2026-11-05): an exported job of this profile can run the installed-SDK check from the GUI or `sdk_delivery`, with the venv `sdk_prepare --target openai-agents` makes from the reviewed `sdk_openai_agents_cp314.lock` (CPython 3.14, 38 hash-pinned wheels). It runs the package's original and candidate `tool.py` through `FunctionTool.on_invoke_tool` (SDK JSON parsing, argument validation, callback) on the authored fixtures and the input-contract probes, with no provider model or credentials; the audit hook denies network, process and file writes. A venv of another target is refused before it starts, with the command that prepares the right one. The SDK's strict schema refuses the non-string and null probes before the callback runs; the receipt reports this as `SDK_REJECTED_BEFORE_GUARD` and the over-limit probe still proves the Foundry guard. No model call, authentication, Studio integration or release readiness is established.

Regression: python -B -m unittest tests.test_openai_static_delivery -v. Tests cover handoff_draft and inventory_label, real local process identity/isolated stores, negative bindings/signatures/free names/effects/limits/oracles/candidate mutations, re-pinned package metadata contradictions, SDK pre-start refusal and headless UI guidance. Native SDK and customer business quality are NOT_RUN/NOT_MEASURED. Other framework regression coverage remains separate.

## Public API provenance

The existing preserved sdk_tool_adapter.py already uses function_tool with strict_mode, use_docstring_info and failure_error_function. Read-only verification of the pinned official [tool source](https://raw.githubusercontent.com/openai/openai-agents-python/v0.23.1/src/agents/tool.py) confirms those callable options; the pinned [project metadata](https://raw.githubusercontent.com/openai/openai-agents-python/v0.23.1/pyproject.toml) identifies openai-agents 0.23.1. No SDK was downloaded, installed or imported. Source inspection is not an observed native runtime result.
