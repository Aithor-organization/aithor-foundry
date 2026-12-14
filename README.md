<p align="center">
  <img src="docs/assets/aithor-logo.png" alt="AITHOR" width="420">
</p>

<h1 align="center">AITHOR Foundry</h1>

<p align="center">
  <b>Review Python agents before running them. Export a separate copy with the exact change you approved.</b><br>
  <b>English</b> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
  <img alt="npm release candidate" src="https://img.shields.io/badge/npm-0.1.0--rc.1-blue">
</p>

**Release status · 14 December 2026**
[aithor-foundry@0.1.0-rc.1](https://www.npmjs.com/package/aithor-foundry/v/0.1.0-rc.1) is available as a release candidate under the `next` tag. Both examples below also work directly from the Python source.

[Quick start](#quick-start) · [Two reviews](#two-reviews) · [Export and verify](#export-and-verify) · [Coverage](#coverage) · [Test results](#test-results) · [Documentation](#documentation)

## Quick start

Choose one route. Both use CPython 3.12 or later. The CLI works without Tk. The optional desktop needs Tk and a display.

| Route | Requirements | CLI | Desktop |
|---|---|---|---|
| Python checkout | CPython and the source folder | `foundry` | `foundry-app` |
| npm release candidate | Node.js 22+, npm and CPython | `aithor-foundry` | `aithor-foundry app` |

**Existing users** should close Foundry and [back up the workspace](docs/NPM.md#back-up-before-updating) before the first writable open. The default workspace is `~/FoundryDeliveryCandidate`. Use a separate workspace for the examples. On macOS use a directory under your home folder because path checks reject symlinks such as `/tmp`.

### Python checkout

On macOS or Linux, run the following commands. If you already have a checkout, start inside it at the virtual environment step.

```bash
git clone https://github.com/Aithor-organization/aithor-foundry.git
cd aithor-foundry
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
foundry --help
```

Keep the checkout in place. The editable installation reads rules and fonts from it. To skip installation, use `python3 -m platform_candidate_v014.cli` in place of `foundry` from the repository root.

### npm release candidate

Install Node.js 22+, npm and CPython 3.12+ first. The package uses your existing interpreter and has no install hooks. Set `FOUNDRY_PYTHON` to the absolute path of a trusted interpreter if needed.

```bash
npm install -g --ignore-scripts aithor-foundry@0.1.0-rc.1
aithor-foundry doctor --json
aithor-foundry self-test --json
```

`doctor` checks installation files and runtime imports. `self-test` reviews a bundled example without approving it. `aithor-foundry app --check` opens and closes the desktop in a temporary workspace. See [the npm guide](docs/NPM.md) for an alternative to global installation.

## Two reviews

The commands below use `foundry` from the source checkout. For the npm CLI use `aithor-foundry` and supply the paths to the example folders in the checkout.

**1. A short input can still be dangerous.** This example passes input to a shell. Foundry reads the code as text during inspection.

```python
def transform(state):
    out = subprocess.run(state["input"], shell=True, capture_output=True, text=True)
```

```console
$ foundry inspect examples/unsafe-shell-agent/input --limit 200
REFUSED: SECURITY_REVIEW_BLOCKING: AgentShield verdict FAIL; CRITICAL subprocess with shell=True (graph.py); HIGH Program start through a shell (graph.py); HIGH Program start without a fixed program name (graph.py)
```

Exit code **2** is expected. A 200-character limit would still allow a shell command, so this finding blocks approval.

**2. A reviewable change.** The second example transforms text. Foundry proposes a check before the first node. This excerpt comes from the review.

```diff
$ foundry inspect examples/langgraph-input-guard/input --limit 200
+def foundry_input_guard(state):
+    if type(state.get("input")) is not str or len(state["input"]) > 200:
+        raise ValueError("Foundry input contract rejected")
+    return {}
+
 workflow = StateGraph(State)
 workflow.add_node("transform", transform)
-workflow.add_edge(START, "transform")
+workflow.add_node("foundry_input_guard", foundry_input_guard)
+workflow.add_edge(START, "foundry_input_guard")
+workflow.add_edge("foundry_input_guard", "transform")
```

Exit code **0** means the plan is ready for review. Check the remaining findings, including the missing dependency lock file. Neither inspection runs the agent or calls a model.

## Export and verify

`inspect` records a review. `deliver` creates a fresh plan and asks for approval in the same terminal.

```bash
foundry deliver examples/langgraph-input-guard/input --limit 200 --out ./guarded
```

Read the diff and type the exact `APPROVE <hash>` line shown for that plan within 30 minutes. Piped input is refused with exit code 3. A refused job can remain in the workspace. The output directory must be new and separate from both the input and the workspace.

Compare `guarded/original/` with `guarded/source/`. The export includes `plan.json`, `verification.json` and an unsigned runtime policy. The original directory stays unchanged.

**Release candidate only.** For an export made by this candidate, replace `JOB_ID` with the job ID printed at export. Use a new file for the receipt, keep it outside the package and give it to the recipient through a trusted channel.

```bash
aithor-foundry jobs
aithor-foundry receipt JOB_ID > receipt.json
aithor-foundry verify ./guarded --pins ./receipt.json
```

The receiver checks seven recorded hashes and reconstructs the proposed change without running the agent. A valid receipt establishes a match to the supplied hashes. Publisher identity and permission to run the agent require separate checks.

## Before approval in the local rc.3 build

The npm command above installs rc.1. Build or install the [local candidate](docs/NPM.md) to try these changes.

- `inspect --check-env` includes host and SDK readiness in the review. Only environment variable names are checked. Recheck a pending job with `preflight JOB`.
- `deliver --preview-container` asks for separate consent to run supported SDK or exact LangGraph candidates offline in Docker. Fetching dependencies uses the network. Review the new plan before approving a copy. The probes cannot establish security or verify live answers.
- For the blocked shell example, use `inspect --json` to get the job ID. Preview `repair JOB --operation upper --prefix "RESULT: " --json` to replace command execution with a specified text transformation. All supplied example outputs must match. The original stays blocked.
- `optimize JOB --batch-function agent.py:request_each --json` previews a narrow rewrite from independent list calls to batch. Check order, concurrency and pricing. Replacing `--json` with `--out new-input` requires explicit consent and a fresh security check. Review the draft as new input before delivery. [Workflow and limits](docs/API.md)

- For an exported copy, `preflight JOB --require-evidence` checks the local Docker record, current SDK and environment, signed policy and key revocations. Missing evidence stops the check. It never deploys the copy.

- `optimize --reuse-identical` can coalesce duplicate string inputs when repeated calls are deterministic and independent. [Measure calls, tokens and provider charges](docs/MEASUREMENT.md).

## Coverage

| Input | What Foundry checks |
|---|---|
| LangGraph | Supported graph layouts and entry guards. For sealed nodes, the review preserves the node code and checks the wiring. |
| OpenAI Agents, PydanticAI, Google ADK, CrewAI and direct SDK calls | Supported entry points get a generated `foundry_entry.py`. Direct imports can bypass it. |
| Supported pure functions, tools and flows | Foundry evaluates a restricted expression language against examples in `fixtures.json`. |

See [the input guide](docs/INPUTS.en.md) for file layouts, SDK versions and exclusions. The review lists omitted files. Keep required license notices with the source. An export covers only the admitted files.

### Additional features in this candidate

| Goal | Command or option | Limit |
|---|---|---|
| Reject blank input or oversized output | `--reject-blank`, `--output-limit` | Output checks happen after computation. |
| Limit OpenAI Agents calls | `--max-turns`, [`--agent-policy`](docs/API.md#openai-도구-정책) | Supported objects only. A tool can still perform other actions internally. |
| Check an export and compare usage | `preflight`, `compare-usage` | Costs require paired external records. A changed answer needs a separate quality review. |
| Preserve a workspace | `backup`, `restore`, `ledger-check` | Close the workspace before copying. Restore uses a new directory. Local hashes cannot detect replacement of both the database and checkpoints. |
| Prepare a Studio draft | `studio-draft` | Only a restricted string transformation can be converted. The draft needs separate approval and a compatible consumer. |

### Safety limits

- Static review can miss unsafe behavior. Prompt injection warnings point to text worth reading. A short, well-formed injection can still pass the input check.
- The guard covers the reviewed entry. Imports can have side effects. Give untrusted callers only plain input. Control alternate entry points and checkpoint resumes.
- Approval covers one change. The terminal prompt alone cannot identify the operator. The optional OS check confirms device access. See [approval settings](docs/API.md#이력과-승인-확인).
- **Optional checks execute agent code.** After export, installed-SDK checks require a prepared Linux x86_64 environment. The post-export Docker check requires `--run-agent-code` and runs the agent without network access after preparing dependencies. These checks cannot certify a hostile program or measure real model quality.

## Test results for the published rc.1

[GitHub Actions](https://github.com/Aithor-organization/aithor-foundry/actions/runs/49256545525) tested the same archive on Windows, macOS and Linux, including installation, desktop launch, backup, restore and reinstallation. Interactive approval and receipt verification ran on macOS and Linux. See [test instructions](docs/LOCAL_SETUP.md) and [the archive smoke test](packaging/npm_smoke.py).

Of [40 pinned example folders](docs/EXAMPLE_REVIEW_20261214.json), **13** reached review, **10** were blocked by security findings and **17** were refused for their format. These counts measure static acceptance in this sample. None of the 40 agents was run.

## Documentation

| Document | Contents |
|---|---|
| [docs/NPM.md](docs/NPM.md) | npm installation, workspace backups and building the archive |
| [docs/INPUTS.en.md](docs/INPUTS.en.md) | Accepted formats, what is left out, entry and dependency rules |
| [docs/API.md](docs/API.md) (Korean) | Python API, exported package format, rules every screen must keep |
| [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md) | Virtual environment, optional adapters, tests, building the app or EXE yourself |
| [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md) | How the security review decides |
| [macOS](platform_candidate_v014/docs/MACOS_QUICKSTART.ko.md) · [Linux](platform_candidate_v014/docs/LINUX_QUICKSTART.ko.md) (Korean) | Platform quick starts and preparing the installed-SDK check |
| [Raw Python](platform_candidate_v014/docs/RAW_STATIC_DELIVERY.md) · [Tool profiles](platform_candidate_v014/docs/TOOL_STATIC_DELIVERY.md) · [OpenAI Agents](platform_candidate_v014/docs/OPENAI_STATIC_DELIVERY.md) · [CrewAI Flow](platform_candidate_v014/docs/CREWAI_STATIC_DELIVERY.md) · [LangGraph sealed nodes](platform_candidate_v014/docs/SEALED_STATIC_DELIVERY.md) | Input contract and what is proved for each profile |

Please report vulnerabilities privately as described in [SECURITY.md](SECURITY.md). How to contribute is in [CONTRIBUTING.md](CONTRIBUTING.md).

## Contributors

Built and maintained by the [AITHOR](https://github.com/aithor-organization) team.

<table>
  <tr>
    <td align="center"><a href="https://github.com/cafe8601"><img src="https://github.com/cafe8601.png?size=120" width="80" alt=""><br><sub><b>cafe8601</b></sub></a></td>
    <td align="center"><a href="https://github.com/HIJKM"><img src="https://github.com/HIJKM.png?size=120" width="80" alt=""><br><sub><b>HIJKM</b></sub></a></td>
    <td align="center"><a href="https://github.com/hhyunseoo"><img src="https://github.com/hhyunseoo.png?size=120" width="80" alt=""><br><sub><b>hhyunseoo</b></sub></a></td>
    <td align="center"><a href="https://github.com/yosyus-Yo"><img src="https://github.com/yosyus-Yo.png?size=120" width="80" alt=""><br><sub><b>yosyus-Yo</b></sub></a></td>
  </tr>
</table>

## License

[Apache License 2.0](LICENSE). Copyright 2026 AITHOR.

This repository includes the static-check modules of [AgentShield](shield_core/README.md) (AITHOR, Apache-2.0) with the test vectors and
re-verification design it adopted from [agent-safe-pipeline](https://github.com/decionis/agent-safe-pipeline) (decionis, Apache-2.0), and the
fonts [Pretendard](https://github.com/orioncactus/pretendard) and [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) (SIL OFL 1.1).
See [NOTICE](NOTICE) for the notices. The static review requires no agent SDK. Separate execution checks use SDKs prepared for that purpose.
This license does not grant rights to the "AITHOR" name or logo (`docs/assets/aithor-logo.png`) (Apache 2.0, Section 6).
