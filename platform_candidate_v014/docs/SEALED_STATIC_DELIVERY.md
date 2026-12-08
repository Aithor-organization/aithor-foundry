# LangGraph sealed-node static delivery

`langgraph-python-sealed-nodes-static-v1-candidate` admits LangGraph agents whose
nodes call models, tools, files, networks or programs. Those nodes are **sealed**:
Foundry keeps their bytes unchanged, lists what they visibly do, and does not
inspect their content or behavior. The admitted change is one input guard in front
of the graph, and Foundry proves statically that nothing else changed.

This profile is tried only after the exact pure LangGraph profile refuses a
`graph.py` + `langgraph.json` folder for its shape or dependencies. A folder the
pure profile admits keeps the pure profile and its owned-IR fixture proof.

## Input

Before any profile reads the folder, `compat.collect` leaves out what a repository
carries besides the package, without reading it: documentation (`README*`, `*.md`,
`LICENSE` ...), `tests/`, `docs/`, `.github/`, caches, `.git`, virtual environments,
lock and requirements files, `Dockerfile`, editor files and example env files. They
are listed on the approval screen (`impact.input_compat.left_out`) and never packaged.
A real `.env` is refused (`SECRET_FILE_IN_INPUT`), and so is an example env file
that sets a secret-looking key to a value (`ENV_EXAMPLE_SECRET_VALUE`).

- `graph.py`, `langgraph.json`, `pyproject.toml`, optionally `fixtures.json`, plus up
  to 40 helper modules: `name.py` at the top level or `pkg/name.py` up to three
  folders deep, and UTF-8 text data next to them (`.json`, `.yaml`, `.txt`, `.jinja`,
  `.prompt`, `.tmpl`), kept byte for byte and listed as not inspected. Every
  `.py` file is plain UTF-8 as Python reads it: no BOM and no other coding
  declaration (all profiles refuse them with `SOURCE_ENCODING_UNSUPPORTED`), and
  without form feeds, vertical tabs or Unicode line/paragraph separators
  (`SOURCE_LINE_BREAK_UNSUPPORTED`). A helper module or package must not take the
  name of a standard-library module, of a declared dependency or of the
  LangGraph/LangChain packages, and `graph.py` must not bind at module level (or
  declare `global`) any name the guard uses (`SEALED_GUARD_NAME_REBOUND`).
- `langgraph.json` has `"dependencies": ["."]` and one graph at `./graph.py:graph`
  under any name; an `env` or `python_version` key is kept (the env file is not read).
- `pyproject.toml` has `[project]` name, version and dependencies; descriptive
  `[project]` fields, `requires-python`, `[build-system]`, `[tool.*]` and
  `[dependency-groups]` are kept and named as not reviewed, `dynamic` is refused.
  `langgraph` may be a version range that contains `1.2.14` (it is reviewed as
  `langgraph==1.2.14`); every other dependency is an exact `name==version` pin.
  The original file is exported byte for byte; Foundry installs nothing.
- `fixtures.json`, when present, lists 1–100 cases `{"input": {"input": "<text>"}}`
  (or `{"input": {"messages": [{"role": "user", "content": "<text>"}]}}` for a message
  state). An `expected` value may be present and is not evaluated.
- `graph.py` declares the state as `class State(TypedDict)` with `input: str`, or as a
  message state: `class State(MessagesState)` or a TypedDict with
  `messages: Annotated[list, add_messages]` (and no `input` field). It builds the
  graph in one narrow form:

```python
workflow = StateGraph(State)
workflow.add_node("transform", transform)          # top-level def in graph.py
workflow.add_edge(START, "transform")              # exactly one START edge
workflow.add_conditional_edges("transform", route) # optional
workflow.add_edge("transform", END)
graph = workflow.compile(checkpointer=MemorySaver()) # last statement; named options only
```

  Only single-line `add_node`, `add_edge` and `add_conditional_edges` calls with
  positional arguments appear between construction and compile. `workflow` is
  used nowhere else, START appears only in the one entry edge, and node names
  are literals. `add_conditional_edges` takes exactly `"node", route` and an
  optional literal path map (`{"key": "node" | END}` or `["node", ...]`); any other
  expression there is refused because it could rewire the graph.
  Node names, edge ends and path-map targets must not start with `__`: LangGraph's
  START is the string `"__start__"`, so the literal would be a second way in.
  `compile` takes only the named options `checkpointer`, `store`, `interrupt_before`,
  `interrupt_after`, `debug`, `name` and `cache`, each a literal or a call of a name that
  `graph.py` imports from langgraph and binds nowhere else (`MemorySaver()`); they run
  while the graph is built, so a call of anything else could add a second way in. They
  are listed on the approval screen (a checkpointer is the documented way around the
  guard, below).
  `StateGraph`, `START`, `END`, `MessagesState` and `add_messages` are imported from
  langgraph under their own names and bound nowhere else (`SEALED_IMPORT_UNSUPPORTED`).
  `set_entry_point`, subgraphs passed by variable, multi-line wiring and star
  imports in `graph.py` are refused, and the reserved name `foundry_input_guard`
  must not appear anywhere in `graph.py` or the helper modules.

## What is proved and what is not

Each node is classified. A node whose callback the owned pure grammar lowers is
`pure`. Every other node is `sealed` (`behavior: NOT_INSPECTED`), with a SHA-256
and a keyword inventory of imports, notable calls and program names. Helper
modules get the same record. The inventory is a list, not a safety verdict.

The candidate inserts `foundry_input_guard` (string type and length bound, with
the optional invisible-character rule) and reroutes the START edge through it. For a
message state the guard checks every human message (`role` user, or `type` human): its
content must be a string within the limit. Other message kinds the caller sends
(system, AI, tool) are not checked, and a message list with content blocks is refused.
The guard mode is read from the original source again in the recheck.
The recheck proves on the AST, independently of the candidate bytes, that:

- every original function is unchanged,
- the guard has exactly the reviewed shape,
- the original nodes are unchanged,
- only the START edge was rerouted,
- every other module statement is unchanged,
- the whole module keeps its statement order (so no statement moved across another),
- every other file is unchanged.

Not proved: model output, tool use, prompt-injection resistance, cost, call
counts, network egress, or anything a sealed node or helper module does. The
proof is about source structure, not runtime: module-level statements and helper
modules run when `graph.py` is imported, before any input reaches the guard, and
they can change runtime behavior (for example by replacing library objects).
They are listed under `module_findings` and `extra_modules` and stay NOT_INSPECTED.
Functions that are not nodes (routers, helpers, a def a later one replaces) are listed
under `functions`.
**The guard holds only if that code is trusted:** it can, for example, replace
LangGraph in `sys.modules`, patch builtins or replace a checkpointer class that a
compile option calls, and then the guard never runs or checks nothing. Foundry refuses the direct forms above, not every such path. The
runtime policy records `llm_calls`, `tool_calls` and `subprocess_spawns` as
`NOT_BOUNDED`, egress as `NOT_INSPECTED`, and adds `sealed_nodes` to
`unverified`. The handoff records the model as `SEALED_NOT_INSPECTED` and lists
the nodes with their findings under `tools`.

**The guard covers input that enters through START.** A caller that may pass
`Command(goto=...)` as the graph input starts a node directly. Observed with
langgraph 1.2.14: the target node runs in the same step as the guard, so its model
or tool calls happen even when the guard rejects, and `goto=Send("node", {...})`
gives the node a payload the guard never sees. Let untrusted callers send ordinary
input only. Only the `input` field is checked: if the caller can set other `State`
fields, nodes that read them get unchecked values. The exact pure LangGraph profile
has the same `Command` limit (its one node reads only `input`). A host that compiles
the graph again with a checkpointer adds another way: after
`update_state(config, values, as_node="foundry_input_guard")` the run continues after
the guard (observed: the model call happens on a 5071-character input).

The review screen names every part that was not inspected before the diff, with what is
visible in it: sealed nodes, functions that are not nodes, code at the top level of
graph.py (anything besides its typing, langgraph and helper imports, plain State
annotations, defs and the wiring, or a decorator, default or annotation that runs when
a def is defined) and helper modules. A name shared by two parts is numbered, and a
character that does not print is spelled out. The plan hash covers that list. B export is
unavailable. The captured-byte consumer refuses sealed packages
(`SEALED_PACKAGE_CONSUMPTION_UNSUPPORTED`) because its check re-derives owned-IR
outputs, which sealed nodes do not have. The installed-SDK check does not run
them either.
