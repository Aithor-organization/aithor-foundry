# Security review and the invisible-character input rule

Code: `platform_candidate_v014/security_review.py`, `platform_candidate_v014/input_rules.py`, `foundry/source_check.py`.
Bundled core: `shield_core/`. Tests: `tests/test_security_review.py`, `tests/test_bundled_shield.py`, `tests/test_source_check.py`.

## Disposition table

`prepare` runs the pinned AgentShield static compiler, and then Foundry's own source check (`foundry/source_check.py`), on the
admitted source in one separate process. The two results are recorded apart (`raw` and `source_check`). It records `checks.security_review` in the plan,
so `APPROVE <plan hash>` covers it. `verify` runs both on the candidate and records `security_review` in the report.
The approval screen shows the review before the diff, BLOCKING, NEEDS_APPROVAL and OPEN findings first.

AgentShield's project-posture findings are text heuristics: adding a matching file or keyword makes them disappear without
adding any control. Foundry never does that. Each finding gets exactly one disposition:

| Disposition | Meaning |
|---|---|
| `ADDRESSED_BY_CANDIDATE` | The candidate change answers it |
| `ADDRESSED_BY_PACKAGE` | A field of the exported `runtime-policy.json` answers it |
| `DELEGATED_TO_STUDIO` | A numbered Studio obligation (`docs/RUNTIME_POLICY_BUNDLE.md`) answers it |
| `OPEN` | Nothing in the delivery answers it; the approver accepts it by approving the plan |
| `NEEDS_APPROVAL` | A risk of calling a program or the network that nothing here contains; approving the plan accepts it |
| `BLOCKING` | The recheck fails with `SECURITY_REVIEW_BLOCKING` and no export is possible |

Every source check finding is HIGH and BLOCKING. A Shield finding is BLOCKING when it is MEDIUM or above and in neither reviewed table, when the pinned Shield version is not the
reviewed one (`0.3.2`; a local build suffix after `+` is ignored), or when the candidate adds it to the findings of the
admitted source (category, title and path are compared; line numbers are not). Unknown severities count as CRITICAL.

NEEDS_APPROVAL exists for agents that call a model through `subprocess` or `urllib`. It covers exactly four findings
(`ACCEPTABLE` in the code), each up to the severity AgentShield gives it: no execution sandbox, no network egress control, no
idempotency key, and an argument-list call without a shell. Shell commands, `shell=True`, `eval`, unsafe loaders, secrets, a
command whose program is not fixed in the source, and `requests`/`httpx` calls whose arguments come from the input or whose
address is not fixed stay BLOCKING. `urllib` addresses are not restricted; the approver accepts that.

The review as a whole is `BLOCKED`, and lists its reasons, when any finding is BLOCKING, when the AgentShield verdict is not
`PASS` (a `FAIL` verdict blocks even if every finding is mapped, unless every finding that makes AgentShield fail is NEEDS_APPROVAL), or when the admitted source review was already `BLOCKED`.
The closed-JSON B profile has no runtime policy, so findings answered by policy fields or Studio obligations stay OPEN there.
Its recheck needs the reviewed consumer core before it reaches Shield, so the B-profile review gate has no end-to-end test
without that core (NOT_RUN as of 2026-11-15).

A `BLOCKED` source review is refused at `approve` (`SECURITY_REVIEW_BLOCKING: <reasons>`); the CLI `inspect` then exits 2.

## Data-path notes

The same worker also records `data_flow` (`source_check.data_flow`): SQL passed to `execute`, `executemany` or
`executescript` whose text is not fixed in the source, and a network address (`urllib.request.Request`, `urlopen` with an
address) decided at run time rather than a fixed `https://host/` prefix. Each becomes a `FOUNDRY_DATA_FLOW` row, MEDIUM and
`NEEDS_APPROVAL`, with its file and line: the approver accepts it knowingly, it never blocks. It is a keyword-level reading,
like the source check: it does not follow where the value comes from, and a query or address built another way is not
listed. A review recorded before these notes existed has no `data_flow` and re-derives unchanged.

## When AgentShield is not installed, or does not finish

Foundry ships the AgentShield static compiler in `shield_core/` and runs it unless an operator's `cores.lock.json` has its own
`shield` entry (source runs only; the packaged app always uses its own copy). The input is treated as untrusted: `nosec` markers, detector wording and `tests/` or `venv/` names inside it
exempt nothing. With neither core, Shield is not installed and the source check does not run either. The review is then `NOT_RUN`, the export is still allowed, the runtime policy lists `shield_static_review` as unverified and the
approval screen says so.
An installed Shield or a source check that does not finish (time limit, crash, oversized report, changed files, unreadable lock)
makes the review `BLOCKED`: the reviewed input can cause it, for example with code nested too deeply, so it never becomes `NOT_RUN`.
If Shield ran on the source but not on the candidate, the review is `BLOCKED`: the added-finding check cannot be evaluated.

## What the check cannot see

It reads Python text and never runs it. A program may only be started by a fixed name, and a dangerous function or its module
handed around through a variable, `getattr`, a star import or another file is BLOCKING (`foundry/source_check.py`);
so are a list of known shells, interpreters and wrapper programs, reflection with a name that is not fixed, private parts of
standard modules, and any standard module outside the list known not to run code. It is a filter for the approver, not a sandbox, and a determined author can still
get past it. Third-party packages, files written and imported later, the environment a program is started with, what a fixed program does with its arguments, code in native
extensions and values that arrive at run time are not seen, and the posture findings can be silenced by a matching word. The sealed-part list on the approval screen and the person who
approves are the controls for that.

## Consumer

`consumer.consume` re-derives both reviews from the Shield reports and source checks recorded in `plan.json` and `verification.json` and refuses
a mismatch (`SECURITY_REVIEW_NOT_DERIVED`) or a blocked review (`SECURITY_REVIEW_BLOCKING`). It cannot rerun Shield.

## Invisible-character input rule

An optional rule, chosen before inspection (`Engine.prepare(..., reject_invisible=True)`, or the checkbox under
Options). The input guard of every source profile (LangGraph, PydanticAI, Google ADK, OpenAI Agents, CrewAI Flow, raw
Python function) then also refuses C0/C1 controls except TAB, LF and CR, soft hyphen, Arabic letter mark, Mongolian vowel
separator, zero-width characters, bidirectional embeddings, overrides and isolates, invisible operators, BOM and Unicode tag
characters. The ranges are a fixed table (`input_rules.RANGES`), not the interpreter's Unicode database.

- Off by default; with the rule off every candidate byte is unchanged.
- Fixtures containing a refused character are refused (`FIXTURE_REJECTED_BY_INPUT_RULES`).
- The facilities profile (exact existing boundary) and the closed-JSON B profile refuse the rule (`INPUT_RULES_UNSUPPORTED_FOR_PROFILE`).
- Not covered: homoglyphs, variation selectors, visible prompt text. Text that legitimately uses ZWJ (emoji sequences) or ZWNJ
  (Persian and other scripts) is refused while the rule is on.
- Installed-SDK runs of packages with the rule on: NOT_RUN as of 2026-11-15 (the check needs the Linux SDK environment).
