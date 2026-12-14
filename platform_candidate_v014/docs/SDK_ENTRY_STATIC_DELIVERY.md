# Sealed SDK agents with a Foundry entry

Profile `sdk-agent-sealed-entry-static-v1-candidate` (`sdk_entry_profile.py`, `sdk_entry_shapes.py`,
`sdk_entry_template.py`, `sdk_entry_langgraph.py`). It takes a whole agent built with OpenAI Agents, PydanticAI, Google ADK,
CrewAI or LangGraph (the `src/<package>/graph.py` template layout), or a plain Python function that calls a model itself, as
it is. Uploaded Python is never imported or executed.

## What changes

Nothing in the original folder. Foundry adds one file, `foundry_entry.py`:

```python
from support.desk import triage_agent as _foundry_target
LIMIT = 2000

def foundry_input_guard(value): ...          # not text, or longer than LIMIT -> ValueError

async def run(value):
    value = foundry_input_guard(value)       # first statement, before the agent sees anything
    from agents import Runner
    result = await Runner.run(_foundry_target, value)
    return result.final_output

def run_sync(value): ...                     # asyncio.run(run(value))
```

The call after the guard depends on the framework and the kind of entry:

| Entry | Call |
|---|---|
| OpenAI Agents `x = Agent(...)` | `Runner.run(x, value)` → `final_output` |
| PydanticAI `x = Agent(...)` | `x.run(value)` → `output` |
| Google ADK `root_agent = ...Agent(...)` | `InMemoryRunner` with one in-memory session → text of the final response |
| CrewAI `x = Crew(...)` / `@CrewBase class X` | `kickoff_async(inputs=value)` → `raw`; `value` is a dict of the crew's named inputs |
| CrewAI `def f(topic: str) -> Crew` | `f(value).kickoff_async()` → `raw` |
| function with one argument | `f(value)` for a text argument, `f({"input": value})` for `state`; a sync function runs in a thread |
| LangGraph graph with `messages` | `ainvoke({"messages": [{"role": "user", "content": value}]})` → content of the last message |
| LangGraph graph with `str` fields | `ainvoke(value)`, `value` a dict of those fields → the final state |

A LangGraph graph built with `context_schema=C` gets `context=C()` (read at run time as `graph.context_schema()`), the
default context the LangGraph server would pass. A dataclass or pydantic context with a field that has no default is
refused, since `C()` cannot build it; a `TypedDict` context builds as an empty dict (read with `.get`).

## Where the entry is

Read from the source alone, in this order:

1. Agent objects at the top of a module, `name = Agent(...)` with the class imported from the framework. An agent
   another module-level call names (a handoff target, a sub-agent, a tool) is not a root. For ADK, `root_agent` wins.
   A PydanticAI agent built with `deps_type` is skipped: text alone cannot call it, so its wrapper function is the entry.
2. CrewAI `@CrewBase` classes with one `@crew def crew(self)`.
3. Undecorated top-level functions that take exactly one argument: annotated `str` or named like `question`, `prompt`,
   `text`, `message`, `topic` (text); `state` or a `dict` annotation (state); for CrewAI, `-> Crew` (a crew factory).
   Only functions named `run`, `agent`, `answer`, `respond`, `reply`, `handle`, `main`, `chat`, `invoke`, `ask`,
   `process`, `summarize` or `extract` (and crew factories) are picked without `--entry`.

Exactly one candidate must remain, and it must be bound once at the top of its module. Otherwise the refusal lists what
was found; the desktop app offers those as a choice, and `--entry module:name` (CLI) or `entry=` (`Engine.prepare`) names
one. The choice is part of the plan, so the approval covers it. Functions whose name starts with `_` are not candidates.

For Google ADK, `root_agent` is the root by ADK's own convention, also when `App(root_agent=root_agent)` names it and when
it is an alias (`root_agent = coordinator`, `root_agent = wrapper.agent`). A `root_agent` that another agent uses as a
sub-agent is not the root; an application wrapper (ADK `App(...)`, Vertex AI `AdkApp(...)`, known by what the module
imports, not by its spelling) does not count as such a use. Relative imports
(`from .sub_agents import x`) count when deciding whether an agent is someone else's sub-agent.

For LangGraph, the candidates are the graphs `langgraph.json` names (`"agent": "./src/agent/graph.py:graph"`); each must be
bound once to a compiled graph (`builder.compile(...)`, a chain ending in `.compile()`), not a factory function. The input is
read from the class given to `StateGraph` (or its `input_schema=`), with its bases in the folder: a `messages` field (or a
`MessagesState` base) means text; otherwise its `str` fields are the input keys, and any field of another type must be
optional: a default (dataclass, pydantic; `field()` or `Field()` only with `default=` or `default_factory=`), or a `TypedDict` key that is not required (`total=False`, `NotRequired[...]`).
A `TypedDict` key is otherwise required, also beside `messages`. LangGraph counts as the framework only with a `langgraph.json`; a function agent may use it as a library.

A CrewAI crew's inputs are the `{placeholders}` in the entry module's strings and in the YAML files of that package's
`config/` folder (`{topic}`, `{current_year}` in the standard template). The guard then requires a dict with exactly
those keys, each a string within the limit. A crew with no placeholder is refused: no input would reach it.

## What the folder may hold

- `pyproject.toml` with `name`, `version` and up to 60 dependencies: `name`, `name==version` or a plain range such as
  `name>=1.2` or `name>=1,<2` (pre-releases included). The review lists every range under "Dependencies without a fixed
  version": the version is chosen when someone installs the package, and Foundry reviewed none of them. Environment markers
  (`; python_version < "3.12"`) and direct references (`name @ https://...`) are refused. The agent SDK must be the reviewed
  version, or a range that holds it, which is then read as that version (`openai-agents==0.23.1`,
  `pydantic-ai-slim==2.64.0`, `google-adk==2.13.0`, `crewai==1.15.30`, `langgraph==1.2.14`). At most one agent SDK.
- Up to 100 files: Python modules (file names in any case, such as CrewAI's `markdownTools.py`; folder names lower case),
  UTF-8 text data (`.json`, `.jsonl`, `.yaml`, `.txt`, `.md`, `.csv`, `.html`, `.svg`, `.sql`, `.jinja`, `.prompt`) and
  pictures, PDFs or data tables (`.png`, `.jpg`, `.pdf`, `.parquet`, `.sqlite`), up to five folders deep. Binary files are
  sealed as bytes, never decoded, up to 2 MiB each. A `.pkl` file is refused: a pickle runs code when it is loaded.
- Optional `fixtures.json`: `[{"input": {"input": "<text>"}}]`, or for a crew `[{"input": {"topic": "...", ...}}]`.
- No file named `foundry_entry.py`, and no source text containing `foundry_entry`, `foundry_input_guard` or `_foundry_`.
- No module whose top-level name shadows the standard library (in any case), a dependency, or the SDK in use (`agents.py`
  in an OpenAI Agents folder; a CrewAI folder may have one).

The profile is tried only after the exact profiles refuse a folder without a top-level `graph.py` or `flow.py`, and the
review says so (`reviewed_as`).

## What is left out first

Before any profile looks at the folder, `compat.collect` leaves out, unread, what a Python agent does not run, and the
approval screen lists it: documentation and tests (as before), a web front end (`*.ts`, `*.tsx`, `*.js`, `*.css`, ...),
infrastructure (`*.tf`, `Dockerfile`), shell scripts, notebooks, pictures, editor and ignore files, top-level folders such as
`frontend/`, `web/`, `static/` without Python inside, deployment folders (`scripts/`, `deployment/`, `infra/`,
`terraform/`, `notebooks/`) even with Python inside, and top-level sub-projects with their own `pyproject.toml`.

If packaged Python (its string constants, not comments or docstrings) names one of those files, leaving it out could change
what the agent does. This holds for the files inside a folder left out whole too (`images/logo.png`), whatever the length
of the name. A picture, PDF, HTML page or data file (`.json`, `.yaml`, `.csv`, `.parquet`, ...) is then kept and sealed
(also when a packaged settings file names a picture); a kept file over 2 MiB is refused by name (`LEFT_OUT_FILE_TOO_LARGE`);
anything else (a script, front-end source) is refused with `LEFT_OUT_FILE_USED` and the file that names it. A kept settings
file is searched in turn (`images/config.json` naming `images/logo.png`), until nothing more is kept. A named folder is only noted on the approval screen:
a web server may serve a front end the entry never runs. If packaged Python imports a left-out folder, the input is refused
(`LEFT_OUT_PACKAGE_IMPORTED`).

## What the recheck proves

`recheck` regenerates the candidate and compares bytes; then `prove`, independently of the proposal, checks:

- the only new file is `foundry_entry.py` and every original file is byte for byte unchanged;
- the module, name, `src/` choice and input keys written in `foundry_entry.py`, read back from its AST, are the entry
  found again in the original folder, and that name is bound once there;
- the limit written in the file is the reviewed limit;
- the whole file has the AST of the reviewed text for those facts.

## Trust boundary

The guard holds for callers that come in through `foundry_entry.run` / `run_sync`. Code that imports the agent module
directly skips it, and so does anything the agent does after the first input: tool arguments, handoffs, model replies.
Importing `foundry_entry` imports the agent module, so code at the top of that module, and of every module it imports,
runs before any input is checked; it is sealed like every other file. Such code can also replace the entry object (for
example `import desk; desk.run = other` in a helper module): the review proves the entry is bound once in its own module
(every binding form counted, `from x import *` refused), not that no other code reassigns it at run time. Foundry does not predict the agent's output, bound model or tool calls,
or run anything. The runtime policy marks the budgets `NOT_BOUNDED` and the network `NOT_INSPECTED`.

## Agent graph (OpenAI Agents)

For an OpenAI Agents folder the review also reads the agent graph from the parsed source (`agent_graph_openai.py`,
`tool_reach.py`); only the model call stays sealed. The plan's impact gets an `agent_graph` list, so approving the plan
approves what it shows:

- every `Agent(...)` / `Agent[Ctx](...)` / `SandboxAgent(...)` and `.clone(...)`, with its model named (never called),
  tools, handoffs (`handoffs=[...]`, `handoff(agent)`, `.handoffs.append`), guardrails and MCP servers;
- where `Runner.run` / `run_sync` / `run_streamed` starts an agent (orchestration), following local names, folder
  functions that return an agent, and `async with ... as server`;
- for each `@function_tool` (also `@tool`, `function_tool(fn)`, `name_override`): the parameters the model fills (the
  `RunContextWrapper` / `ToolContext` one is not counted) and the file, network, SQL or code/shell calls they reach,
  through assignments, f-strings, loops, opened files and calls to the folder's own functions up to three deep.
  A query with the model's value as a bound parameter is not listed; one built with `%`, `+`, f-string or `.format` is.
  Also listed: a database file the model names (`sqlite3.connect`), a value written into an opened file (`json.dump(v, f)`),
  a value added to an object later sent on (`msg.attach(v)` then `server.sendmail(...)`), and a value handed to an installed
  package (`external library`, e.g. `yf.Ticker(t)`, `client.search(q)`, `service.users().messages().send(...)`): the package
  is named, what it does inside is not followed.
  Code/shell calls are also refused by the security review's source check, so an approvable plan never shows them.

What it does not know is written as `NOT_INSPECTED`, not guessed: hosted tools (`WebSearchTool`, `FileSearchTool`,
`CodeInterpreterTool`, `HostedMCPTool`, ...), MCP servers (their tools are listed at run time), and tool lists built at run time
or imported from outside the folder. Tools that act on the machine (`ShellTool`, `LocalShellTool`, `ApplyPatchTool`,
`ComputerTool`) and `SandboxAgent` are named with "review that code". The flow reading is direct paths only: a value that
leaves through an object attribute, a container or a library call is not followed, so "no file, network, SQL or code
call found" means no direct path was found, not that the tool is safe. Names are resolved by their last binding in the
function's own body, in source order (closures see the enclosing function's names; a parameter is shown as unresolved), not
by following branches or loops: a name rebound on one branch only is read as its last binding. Other frameworks keep the sealed notice as before.

The static consumer checks the seven external pins and regenerates the entry using the reviewed selection and input rules. It reports SEALED_NOT_EVALUATED and grants no execution authority.

The optional `--reject-blank` rule rejects empty strings and text consisting only of whitespace. On keyed inputs it checks each value. It preserves accepted text exactly. An example conflicting with a selected rule stops review.

## Container check (optional, Docker)

The successful probe fits the approved limit even for limits below five. When the reviewed rules require it, the check also sends empty, whitespace-only and zero-width text as refusal probes.

Foundry's review never imports or runs the sealed code. The container check is separate and runs it: after export,
`Engine.run_container_check` (the app's "Run container check (Docker, runs agent code)", `cli container-check <job>
--run-agent-code`; without the flag the CLI refuses with `CODE_EXECUTION_NOT_REQUESTED`) runs it only inside Docker
(`sealed_container.py`):

1. The exported package must still have the tree its job pinned at export; `source/` is copied into a new check folder and
   only that copy is mounted, read-only.
2. Download, network on: in a pinned Python image (by sha256 digest; CPython 3.13 for CrewAI, 3.14 otherwise) the image's
   own pip downloads the dependencies `pyproject.toml` declares, as wheels only. Nothing downloaded is installed or started
   there, and the package is not mounted. Each dependency must be a plain requirement (name, extras, version clauses); a
   line break, a pip option, a URL or a marker is refused (`CONTAINER_CHECK_DEPENDENCY_UNSUPPORTED`).
   Install, no network, with the run limits: the wheels go into a venv in the check folder (dependency code may run from
   here on). These are the versions PyPI gives at check time, not reviewed ones; every wheel's sha256 is written to
   `dependencies.json`.
3. Run, no network: read-only root, all capabilities dropped, no privilege gain, the host user (not root), process and
   memory limits, a time limit. `sealed_container_child.py` imports `foundry_entry` and calls it with inputs the guard must
   refuse (wrong type, over the limit, wrong or extra keys) and one it must pass. Socket calls are stopped and counted.

`GUARD_OBSERVED_IN_CONTAINER` means: the container exited 0 with exactly one report carrying this run's random mark, the
package imported, `LIMIT` is the approved limit, every bad input was refused with no network attempt, and the good input
passed the guard (the result says how far it got, typically a blocked call to the model provider). The package's own code
runs in the same process as the probes, so a package that sets out to fake the report can: the result observes a package
that does not hide; it is not evidence against one that does. The guard itself is proven statically at review (Foundry's
generated `foundry_entry.py`, rechecked byte for byte). The model's answer is `NOT_RUN`. Results are recorded with the job like installed-SDK checks
(`source: container_run`). When the good input makes the agent raise before any network call (the container sets stand-in API keys, so
this is the agent's own failure: a dependency the SDK version no longer accepts, a missing setting) the outcome is
`AGENT_FAILED_BEFORE_NETWORK`, not a pass. It is observed with stand-in keys and no network; an agent that checks the key itself,
or reads a setting the deployment provides, can fail here and work there, so read the error it reports. Without Docker nothing runs and the attempt is recorded as `REJECTED: CONTAINER_UNAVAILABLE`.
The isolation is Docker's; Foundry adds no sandbox of its own.

## Optional entry controls

With `--output-limit N` the entry checks the final SDK return value after the call. A string of at most N Python characters is returned unchanged. Other values are rejected. Named-state LangGraph entries returning a dictionary refuse this option. This check cannot undo calls or validate intermediate tool arguments. Tests in Docker use fixed response values with the generated guard, without a provider response.

With `--max-turns N` the OpenAI Agents object entry passes the approved integer (1 through 10) to `Runner.run`. Other entry types refuse this setting. It limits turns in that invocation. It does not bound billing, parallel tools, nested calls or retries. Omitting both options preserves the original entry template.
