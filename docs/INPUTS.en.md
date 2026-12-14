# Accepted input in detail

[Back to the README](../README.md) · [한국어](INPUTS.md)

**Real agents that call models and tools are accepted for LangGraph, OpenAI Agents, PydanticAI, Google ADK, CrewAI, and
plain Python functions that call an SDK themselves.** Their code is sealed, never changed. For LangGraph Foundry puts a
check node into the graph; for the others it adds one file, `foundry_entry.py`, that checks the input and then calls the agent.

Foundry keeps supported UTF-8 notices including LICENSE, NOTICE and COPYING in both original/ and source/ for folder and ZIP inputs. This takes precedence over document exclusions. It refuses missing, partially selected or unsupported license declarations. Patterns in project.license-files may use wildcards in the final path component only.

You can point Foundry at the agent repository as it is. `README*`, `*.md`, `docs/`, `.github/`, `.git`,
caches, virtual environments, lock files, `requirements*.txt`, `Dockerfile` and `.env.example` are left out of the package
without being read, and listed on the approval screen. So is what a Python agent does not run: a web front end (`*.tsx`,
`*.js`), Terraform, shell scripts, notebooks, pictures for the README, deployment folders such as `scripts/`, `deployment/`
or `infra/`, and sub-projects with their own `pyproject.toml`. Test and evaluation code (`tests/`, `test/`, `eval/`, `evals/`, `evaluation/`
folders, `test_*.py`, `*_test.py`, `conftest.py`) and `deployment/` or `deploy/` folders inside the package are left out at any depth;
importing a left-out module (relative imports, `importlib.import_module` and `__import__` included) is refused. A test file counts as named only with its folder (`tests/conftest.py`); a bare `"conftest.py"` or a `*/conftest.py` glob is how a tool skips tests, not a use. Pickles (`*.pkl`, `*.pickle`, `*.joblib`) run code when loaded,
so they are never packaged: one the code names is refused, any other is left out and listed. CrewAI reads `trained_agents_data.pkl`
(written by `crewai train`) when present, so an exported crew runs without that training data. A picture, PDF, HTML page or data file the agent's code names is
kept, sealed, instead, also inside a folder that is left out; a reference to a script or another file whose absence could change what the agent does is refused with the
reason. Dependencies may be version ranges (`httpx>=0.27`); the approval screen lists them under "Dependencies without a fixed
version" (the agent SDK's range must include the version Foundry reviewed). A real `.env`, or an `.env.example` that sets a key or token to a
value, is refused; template placeholders such as `key_here`, `...` or `<your key>` are not values. `.py` files must be UTF-8 without a BOM or a `# coding:` declaration, and must not use form feeds,
vertical tabs or Unicode line separators: with those, Python could read different lines or code from what Foundry inspected.

| Format | Files | Code shape |
|---|---|---|
| **LangGraph agent (LLM and tool nodes)** | `graph.py`, `langgraph.json`, `pyproject.toml`, `fixtures.json` (optional) + up to 40 helper modules (packages up to three folders deep, text files such as prompts included) | LLM and tool nodes are **sealed** (not inspected, kept byte for byte). The state is `input: str` or a message list (`MessagesState`, `add_messages`). Options such as `compile(checkpointer=...)` are fine |
| **LangGraph template layout (`src/<package>/graph.py`)** | `langgraph.json` (where the graph is), `pyproject.toml` + up to 100 modules | every file **sealed**. The entry is the compiled graph `langgraph.json` names. A state with `messages` takes one text; a state of `str` fields takes named inputs. A `context_schema` gets its defaults. A graph that reads the store a LangGraph server provides (`runtime.store`, `get_store()`) without `compile(store=...)` is refused |
| **SDK agent (OpenAI Agents, PydanticAI, Google ADK, CrewAI, a hand-written function)** | `pyproject.toml` + up to 100 modules (`src/` layout, five folders deep, text files such as YAML or Markdown and the pictures or PDFs the code names included), `fixtures.json` (optional) | every file **sealed**. The entry is a top-level agent object (`Agent(...)`, ADK `root_agent`, `Crew`, `@CrewBase`) or a one-argument function (`def run(question: str)`, `def agent(state)`); when there are several, pick one in the app or pass `--entry module:name`. A CrewAI crew takes its `{topic}`-style placeholders as input keys. A crew that a Flow in the same folder runs is one step of that Flow and is not picked by itself (`--entry` naming it delivers only that crew) |
| LangGraph pure graph | `graph.py`, `langgraph.json`, `pyproject.toml`, `fixtures.json` | one `transform` node, a pure expression |
| CrewAI Flow | `flow.py`, `sdk_admission.py`, `pyproject.toml`, `fixtures.json` | one `@start`, a pure expression; `crewai==1.15.30` |
| Raw Python | `agent.py`, `pyproject.toml`, `fixtures.json` | a pure `agent(state)` function, no dependencies |
| OpenAI Agents tool | `tool.py`, `pyproject.toml`, `fixtures.json` | one `function_tool(transform, ...)` (not a decorator); `openai-agents==0.23.1` |
| PydanticAI tool | `tool.py`, `pyproject.toml`, `fixtures.json` | one `FunctionToolset` tool; `pydantic-ai-slim==2.64.0` |
| Google ADK tool | `tool.py`, `pyproject.toml`, `fixtures.json` | one `FunctionTool`; `google-adk==2.13.0` |

`[build-system]`, `[tool.*]` and descriptive fields in `pyproject.toml`, and the graph name and `env` in `langgraph.json`,
are accepted as they are. A range such as `langgraph>=1.2,<2` that contains the reviewed version (1.2.14) is accepted too;
what was read this way is written on the approval screen, and the original files are exported byte for byte. Every other
dependency must be an exact `name==version` pin.

A "pure expression" is a return expression that uses only fixed strings, `state["input"]`, `+`, and `upper()`/`lower()`
without arguments. For pure formats Foundry computes the result itself and checks that it equals the expected values in
`fixtures.json`. A LangGraph with LLM or tool nodes cannot have its output predicted, so Foundry proves only that the
original code is kept byte for byte and that the guard and its entry wiring are the only changes. Detailed rules:
[sealed nodes](../platform_candidate_v014/docs/SEALED_STATIC_DELIVERY.md) ·
[tools](../platform_candidate_v014/docs/TOOL_STATIC_DELIVERY.md) ·
[OpenAI](../platform_candidate_v014/docs/OPENAI_STATIC_DELIVERY.md) ·
[CrewAI](../platform_candidate_v014/docs/CREWAI_STATIC_DELIVERY.md) ·
[Raw Python](../platform_candidate_v014/docs/RAW_STATIC_DELIVERY.md) ·
[SDK agents](../platform_candidate_v014/docs/SDK_ENTRY_STATIC_DELIVERY.md)
