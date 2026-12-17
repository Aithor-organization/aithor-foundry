<p align="center">
  <img src="docs/assets/aithor-logo.png" alt="AITHOR" width="420">
</p>

<h1 align="center">AITHOR Foundry</h1>

<p align="center">
  <b>Review Python agents before you ship them. Catch risky code, check repeated model calls and save approved changes to a copy.</b><br>
  <b>English</b> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
  <img alt="npm release candidate" src="https://img.shields.io/badge/npm-0.1.0--rc.3-blue">
</p>

**Release status · 14 December 2026**
[aithor-foundry@0.1.0-rc.3](https://www.npmjs.com/package/aithor-foundry/v/0.1.0-rc.3) is available as a release candidate under the `next` tag. Both examples below also work directly from the Python source.

[Quick start](#quick-start) · [Two reviews](#two-reviews) · [Export and verify](#export-and-verify) · [Coverage](#coverage) · [Test results](#test-results) · [Documentation](#documentation)

[![Watch the 30-second demo of Foundry blocking a shell call](docs/assets/foundry-en-cover.png)](docs/assets/foundry-en.mp4)

**[Watch the 30-second CLI demo](docs/assets/foundry-en.mp4)** · [Download MP4](https://raw.githubusercontent.com/Aithor-organization/aithor-foundry/main/docs/assets/foundry-en.mp4) · [Try it without a model key](#two-reviews) · [Reproduce the benchmark](docs/MEASUREMENT.md)

The first example sends user input to a shell. Both proposed fixes remove the call, but only the uppercase rule matches all four fixtures. After approving the repair, you can preview a separate input guard in Docker and still decline it. Your original files stay put.

The video uses excerpts from a recorded run with scripted confirmations. The final benchmark is a separate local Qwen2.5 0.5B example. Across three lists, reusing identical inputs reduced model calls from 13 to 7 with the same outputs in the same order.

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
npm install -g --ignore-scripts aithor-foundry@0.1.0-rc.3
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

## Before approval

Use `inspect --check-env` for host and SDK readiness without executing the agent. It checks only whether environment names are present. Recheck a pending review with `preflight JOB_ID`.

**Remove a shell call.** Run the first example above with `inspect --json` and use the blocked review's `job` value. Preview `repair JOB_ID --operation upper --prefix "RESULT: " --json` to replace command execution with a text transformation. All supplied example outputs must match. The original stays blocked.

**Reduce repeated calls.** On a supported SDK input, `optimize JOB_ID --batch-function agent.py:request_each --json` previews batching independent calls. A simple synchronous list comprehension can also use `--reuse-identical` for deterministic string results. Avoid reuse when outputs should vary or each call has an effect, such as sending a notification.

For either command, replace `--json` with `--out new-input` to request a separate input copy after explicit consent and a security recheck. Review and approve the new input before exporting it. [Supported changes](docs/API.md) · [Measure per-request usage](docs/MEASUREMENT.md)

**Observe execution.** On supported SDK entries and exact LangGraph profiles, `deliver --preview-container` asks for RUN consent before executing agent code in Docker. Image and dependency downloads use the network. The agent runs offline. A successful check produces a new plan with the observed evidence. Export requires separate APPROVE consent for that plan.

**Review the handoff.** After export, `preflight JOB_ID --require-evidence` checks local Docker records, SDK files, environment, policy signature and key revocations in the producer workspace. Missing evidence stops the check. Passing it never deploys a copy or grants production authority.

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

## Test results

[GitHub Actions](https://github.com/Aithor-organization/aithor-foundry/actions/runs/49296355555) verified installation, GUI launch, backup, restore and reinstallation on Windows and Linux, and the Windows app build. We also installed the same archive on macOS. Interactive approval and receipt verification ran on macOS and Linux. See the [test instructions](docs/LOCAL_SETUP.md) and [archive smoke test](packaging/npm_smoke.py).

In the [local duplicate reuse example](docs/MEASUREMENT.md), Qwen2.5 0.5B processed three fixed lists with 13 calls and 568 tokens before the change and 7 calls and 305 tokens after it. Ordered outputs matched for all three. This example did not measure paid API charges.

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
