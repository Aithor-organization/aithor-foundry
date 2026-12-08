<p align="center">
  <img src="docs/assets/aithor-logo.png" alt="AITHOR" width="420">
</p>

<h1 align="center">AITHOR Foundry</h1>

<p align="center">
  <b>Stop unsafe AI agents before they ship, without running a single line of their code.</b><br>
  <b>English</b> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
  <img alt="Dependencies: none" src="https://img.shields.io/badge/dependencies-none-brightgreen">
  <img alt="Status: alpha" src="https://img.shields.io/badge/status-alpha-orange">
</p>

---

If the agent you are about to ship passes user input straight to a shell, who notices, and when?

```python
def transform(state):
    out = subprocess.run(state["input"], shell=True, capture_output=True, text=True)
```

Foundry never runs this code. It only reads it, and refuses it before an approval is even possible.

```console
$ foundry inspect examples/unsafe-shell-agent/input --limit 200
REFUSED: SECURITY_REVIEW_BLOCKING: AgentShield verdict FAIL; CRITICAL subprocess with shell=True (graph.py); HIGH Program start through a shell (graph.py); HIGH Program start without a fixed program name (graph.py)
```

For an agent without such risks, Foundry proposes a change that puts a guard in front of its input, and exports a
guarded copy **only after a person approves that change by its exact hash**. The original folder is never changed.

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

**Contents**: [What it does](#what-it-does) · [Quick start](#quick-start) · [Accepted input](#accepted-input) ·
[What it does not guarantee](#what-it-does-not-guarantee) · [Test results](#test-results) · [Command line](#command-line-cli) ·
[Documentation](#documentation) · [License](#license)

## What it does

A security scanner stops at telling you what it found. Foundry is the gate before release that also answers
**what a person approved, and what actually shipped**.

| Risk | What Foundry does |
|---|---|
| Code you received for review runs on your machine | Foundry never imports or runs agent code; it reads it as text, and calls no model. The security check itself runs in a separate process with a time limit |
| Code with shell commands, `eval` or secrets ships as is | [AgentShield](shield_core/README.md) static analysis and Foundry's own source check run together. One blocking finding refuses approval, recheck and export |
| The agent accepts any input | Foundry proposes a guard at the entry point that checks the input's type and length (and, if you choose, invisible characters) |
| Code other than what was reviewed ships | Approval binds to one SHA-256 hash of the plan. If the original or Foundry changes after the review, it is refused, and the saved copy is rebuilt from the original copy and compared |
| Approval without a person | Approval needs the exact `APPROVE <hash>` line and a one-time token issued only when the review is shown. Approval is possible only within 30 minutes of the review, while the same program is still running |
| The receiver has no reason to trust the package | The receiver checks the package against 7 hashes recorded separately at export, and rebuilds the guarded copy from the original copy inside it to compare. It runs none of the package's code |

For OpenAI Agents, the review shows the agents, tools, handoffs, guardrails and run flow, and whether the tool inputs the model
fills reach a file, network, SQL or code call, all read from the source. What Foundry cannot tell is written as not inspected,
not guessed. Nothing outside the Python standard library and Tk is needed to run it.

Foundry is **alpha**. Please read [What it does not guarantee](#what-it-does-not-guarantee) before you use it.

## Quick start

You need Python 3.12 or later with Tk (check with `python3 -c "import tkinter"`). On macOS use the python.org installer or
`brew install python@3.14 python-tk@3.14`; on Linux the packages in the [Linux quick start](platform_candidate_v014/docs/LINUX_QUICKSTART.ko.md)
(Korean); on Windows the [python.org](https://www.python.org/downloads/windows/) installer.

```bash
git clone https://github.com/aithor-organization/aithor-foundry.git
cd aithor-foundry
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
foundry-app                  # opens the app
```

In Windows PowerShell, run `py -3.12 -m venv .venv`, `.venv\Scripts\pip install -e .` and `.venv\Scripts\foundry-app` in turn.
Foundry reads its security rules and fonts from this folder, so install it in editable mode (`-e`); pip fetches only the build tool (setuptools).
The workspace defaults to `~/FoundryDeliveryCandidate`; change it with `--workspace`. On macOS `/tmp` and `/var` are symbolic links,
which the safety checks refuse, so use a path under your home folder.

In the app, choose `examples/langgraph-input-guard/input` as the input folder and press **Inspect**. Read the review, tick the box,
press **Approve and save**, then **Export**: a guarded copy appears in a new folder. The **How to use** button at the top right opens
step-by-step help. The language button at the top right switches the screens to Korean, and the choice is kept for that workspace.

| Step | What happens |
|---|---|
| 1. Inspect | Foundry reads the folder, checks that it matches an accepted format and runs the security check. If it does not match or holds code that must be blocked, it refuses and shows the reason and how to fix it |
| 2. Approve and save | Foundry shows the security review, the code change (diff) and its impact. When you tick the box and approve, the approval binds only to the hash of the plan on screen. Foundry saves the guarded copy apart from the original and checks it again at once |
| 3. Export | Foundry writes the guarded source, a copy of the original, the plan and verification records, and an unsigned runtime policy to a new folder |

## Accepted input

**Real agents that call models and tools are accepted for LangGraph, OpenAI Agents, PydanticAI, Google ADK, CrewAI, and
plain Python functions that call an SDK themselves.** Their code is sealed: never run, never changed, pinned by hash and kept as is.
For LangGraph Foundry puts a guard node into the graph; for the others it adds one `foundry_entry.py` that checks the input and then calls the agent.

Point Foundry at the agent repository as it is. Documentation, test and evaluation code, deployment scripts, a web front end,
notebooks, caches, lock files and pickle files are left out unread and listed on the approval screen. Pictures and data files the
agent's code names are sealed and kept; importing a left-out module or naming a left-out script is refused, as is a real `.env`
or an `.env.example` that holds a value.

Every Python file in the folder is security-checked, even one the agent never uses. A folder holding many examples (such as the
OpenAI Agents `examples/`) can be blocked as a whole by one shared helper; in that case copy only the files your agent needs into a
new folder and check that.

| Format | What it needs |
|---|---|
| SDK agent (OpenAI Agents · PydanticAI · Google ADK · CrewAI · a function you wrote) | `pyproject.toml` + modules (up to five folders deep) |
| LangGraph agent | `graph.py` · `langgraph.json` · `pyproject.toml` + helper modules, or `src/<package>/graph.py` named by `langgraph.json` |
| Exact forms (LangGraph · CrewAI Flow · raw Python · one SDK tool) | 3 to 4 fixed files; Foundry computes the result itself and compares it with `fixtures.json` |

The files of each format, how the entry is chosen, the dependency version rules and what is proved about sealed code are in
[Accepted input in detail](docs/INPUTS.en.md).

## What it does not guarantee

Know these three first. Open the groups below for the details.

- **It does not run the agent, so it cannot tell how well it behaves.** It runs no agent code, SDK or model, and does not inspect the content of sealed nodes or helper modules.
- **It checks only the form and length of the input.** It does not stop a short, well-formed prompt injection.
- **Some call paths skip the guard.** Give untrusted callers only plain input through the guarded entry point.

<details>
<summary><b>What the review covers</b></summary>

- It never runs agent code, an SDK or a model while inspecting, approving or exporting, so it does not judge how well the agent actually behaves
- It does not inspect the content or behavior of sealed LLM and tool nodes, functions that are not nodes, top-level code in `graph.py`, or helper modules. The approval screen lists their names and findings, but that list is keyword based, not a safety verdict
- SQL built at run time and network addresses decided at run time are shown as NEEDS_APPROVAL on the approval screen; they are not blocked. This is keyword based and can miss values built another way
- It is not an OS sandbox, an authentication system or a malware scanner. The exported runtime policy is unsigned and Foundry does not enforce it

</details>

<details>
<summary><b>What the guard covers</b></summary>

- It checks only the form and length of the input (and, if chosen, invisible characters). It does not stop a short, well-formed prompt injection. A refusal is raised as `ValueError`
- Refusing invisible characters also refuses normal text that uses ZWJ (U+200D) joined emoji such as family emoji, or ZWNJ (U+200C)
- For a message state, only human messages are checked. System, AI and tool messages the caller sends are not, and a message whose content is a list of blocks is refused
- LangGraph: only input entering at START is checked. A caller that can pass `Command(goto=...)` as graph input can run a node directly, and in a graph with a checkpointer, continuing after `update_state(..., as_node="foundry_input_guard")` skips the guard. Allow only plain input from untrusted callers
- SDK agents: only the first input that comes in through `foundry_entry.run` or `run_sync` is checked. Importing the agent module directly skips it, and tool arguments, handoffs and model replies are not checked. Importing `foundry_entry` runs the top of the agent module before any input is checked

</details>

<details>
<summary><b>Checks that run agent code (optional)</b></summary>

- They are kept apart from the review, available only after export, and start only when you ask (the app's "Checks that run agent code" panel, or `--run-agent-code` in the CLI). Neither calls a model
- The installed-SDK check works only on Linux x86_64
- The Docker container check (`foundry container-check <job ID> --run-agent-code`) imports the package with its SDK inside a container with no network, a read-only file system and no capabilities, and checks that bad input is refused before anything leaves. The package's code runs in the same process as the probes, so it does not catch a package that sets out to fake the result. It does not check the model's answer, and the dependencies are wheels PyPI gives at check time, not reviewed versions (their sha256 is recorded in the result). The isolation is Docker's, not a Foundry sandbox

</details>

## Test results

On this public repository (2026-12-08, macOS · Python 3.14) the default suite gives 413 passed · 13 skipped and `tests/` gives 267 passed · 62 skipped.
Skipped tests need private inputs this repository does not include and are not counted as passes; the installed-SDK and Docker checks are not in these numbers.
How to run the tests is in [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md), and `tests/test_readme.py` compares the two example outputs at the top with real output.

Each framework's official example folders went into `foundry inspect` unchanged (2026-12-08).

| Examples | Folders | Reviewed, passed | Reviewed, blocked by the security check | Refused for their format |
|---|---:|---:|---:|---:|
| LangChain official templates (react-agent etc.) | 4 | 2 | 0 | 2 |
| [Google ADK samples](https://github.com/google/adk-samples) `contrib/python` | 14 | 4 | 9 | 1 |
| [CrewAI examples](https://github.com/crewAIInc/crewAI-examples) `crews` · `flows` | 22 | 8 | 1 | 13 |
| **Total** | 40 | 14 | 10 | 16 |

A security block is the check finding things such as user input reaching a file path, a value that looks like a secret, or a program
started without a fixed name. A format refusal comes from an SDK version outside the reviewed one, several entry points, or an older
example without `pyproject.toml`; the refusal says what to change.

## Command line (CLI)

The command line uses the same engine and the same default workspace as the app, so jobs appear in both. Only one program can
open a workspace at a time.

```bash
# Review only (no approval). Exit code 0 when a review is ready, 2 when refused — handy in CI
foundry inspect ./my-agent                 # the maximum input length defaults to 1000, as in the app; change it with --limit 200
foundry inspect ./my-agent --json

# Review → type the APPROVE line at the terminal → save → check again → export
foundry deliver ./my-agent --limit 200 --out ./my-agent-guarded

# Approved and saved, but the export failed: check again and export (no new approval)
foundry export <job ID> --out ./my-agent-guarded
```

The approval line must be typed **at an interactive terminal**: piped or redirected input is refused with `APPROVAL_REQUIRES_TERMINAL`
and nothing is written (exit code 3). A wrong line, Ctrl-C or Ctrl-D also refuses. This only stops an approval from flowing in by
accident; it does not prove that a person typed it. A program that drives a pseudo-terminal can still answer, just as it could click the desktop app.

## Documentation

| Document | Contents |
|---|---|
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
See [NOTICE](NOTICE) for the notices. LangGraph, CrewAI, OpenAI Agents SDK, PydanticAI and Google ADK are neither included nor installed;
Foundry only reads code written with them.
This license does not grant rights to the "AITHOR" name or logo (`docs/assets/aithor-logo.png`) (Apache 2.0, Section 6).
