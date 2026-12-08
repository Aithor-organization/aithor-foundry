"""Where an SDK agent folder starts, read from its source alone (nothing is imported or run), and the Foundry entry file.

An entry is one of:
  - an agent object at module level: `x = Agent(...)` (OpenAI Agents, PydanticAI), `root_agent = Agent(...)` (Google ADK),
    `crew = Crew(...)`, or a `@CrewBase` class with an `@crew` method (CrewAI);
  - a function at module level that takes one argument: text (`def run(question: str)`), a state dict (`def agent(state)`)
    or, for CrewAI, a factory `def build(topic: str) -> Crew`.
The generated foundry_entry.py checks the input and then calls that entry; every original file stays byte for byte.
"""
import ast
import re
from .dependencies import Blocked

ENTRY_FILE = 'foundry_entry.py'
RESERVED = ('foundry_entry', 'foundry_input_guard', '_foundry_')
# framework key: (pyproject distribution names, import modules, agent classes, platform label)
FRAMEWORKS = {
    'openai-agents': (('openai-agents',), ('agents',), ('Agent',), 'OpenAI Agents Python'),
    'pydantic-ai': (('pydantic-ai', 'pydantic-ai-slim'), ('pydantic_ai',), ('Agent',), 'PydanticAI Python'),
    'google-adk': (('google-adk',), ('google.adk.agents', 'google.adk'), ('Agent', 'LlmAgent', 'SequentialAgent', 'ParallelAgent', 'LoopAgent'), 'Google ADK Python'),
    'crewai': (('crewai',), ('crewai',), ('Crew',), 'CrewAI Python'),
    # only with a langgraph.json and no top-level graph.py (the sealed LangGraph profile takes that); entries come from langgraph.json
    'langgraph': (('langgraph',), ('langgraph.graph',), ('StateGraph',), 'LangGraph Python'),
}
ENTRY_NAMES = frozenset(('run', 'agent', 'answer', 'respond', 'reply', 'handle', 'main', 'chat', 'invoke', 'ask', 'process', 'summarize', 'extract'))
TEXT_NAMES = frozenset(('text', 'query', 'question', 'prompt', 'message', 'input', 'user_input', 'request', 'topic', 'task', 'content'))
PLACEHOLDER = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]{0,40})\}')


def need(condition, reason):
    if not condition: raise Blocked(reason)


def module_name(path):
    """'pkg/mod.py' -> ('pkg.mod', False); 'src/pkg/mod.py' -> ('pkg.mod', True); 'pkg/__init__.py' -> ('pkg', False)."""
    parts = path.removesuffix('.py').split('/')
    src = len(parts) > 1 and parts[0] == 'src'
    if src: parts = parts[1:]
    if parts[-1] == '__init__' and len(parts) > 1: parts = parts[:-1]
    return '.'.join(parts), src


def imported_classes(tree, modules, classes):
    """Local names that mean one of `classes` from `modules`: {'Agent'} for `from agents import Agent`, {'adk.Agent'} for `import google.adk as adk`."""
    names = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in modules:
            names |= {a.asname or a.name for a in node.names if a.name in classes}
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in modules: names |= {'%s.%s' % (a.asname or a.name, c) for c in classes}
    return names


def top_bindings(tree):
    """{name: count} of every module-scope binding: assignment and unpacking targets, walrus, for/with/except targets,
    imports, defs, classes, match captures, plus every `global name` declared anywhere (a function can rebind it)."""
    counts = {}
    def add(name): counts[name] = counts.get(name, 0) + 1
    def visit(node, module_scope):
        if isinstance(node, ast.Global):
            for n in node.names: add(n)
        if module_scope:
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load): add(node.id)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): add(node.name)
            if isinstance(node, ast.alias): add((node.asname or node.name).split('.')[0])
            if isinstance(node, ast.ExceptHandler) and node.name: add(node.name)
            if isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name: add(node.name)
            if isinstance(node, ast.MatchMapping) and node.rest: add(node.rest)
        for field, value in ast.iter_fields(node):
            inner = module_scope and not (field == 'body' and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)))
            if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)) and field == 'generators':
                for gen in value:
                    for part in [gen.iter, *gen.ifs]: visit(part, module_scope)
                continue
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, ast.AST): visit(child, inner)
    visit(tree, True)
    return counts


def objects(tree, framework):
    """[(name, line)] of `name = Class(...)` at module level for the framework's agent classes."""
    _, modules, classes, _ = FRAMEWORKS[framework]
    local = imported_classes(tree, modules, classes)
    # An agent built with deps_type needs dependencies the caller makes, so calling it with text alone cannot work:
    # its entry is the function that builds them (e.g. `async def answer(question: str)`).
    return [(node.targets[0].id, node.lineno) for node in tree.body
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) in local
            and not any(k.arg == 'deps_type' for k in node.value.keywords)]


def crewbase(tree):
    """[(class name, line)] of `@CrewBase class X:` holding one `@crew def ...(self)` method."""
    found = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and [ast.unparse(d) for d in node.decorator_list] == ['CrewBase']:
            crews = [m for m in node.body if isinstance(m, ast.FunctionDef) and [ast.unparse(d) for d in m.decorator_list] == ['crew']]
            if len(crews) == 1 and crews[0].name == 'crew': found.append((node.name, node.lineno))
    return found


def argument(fn, framework):
    """How a one-argument function takes the input: 'text', 'state' or 'crew_factory' (text in, a Crew out); None otherwise."""
    a = fn.args
    if a.posonlyargs or a.vararg or a.kwarg or a.kwonlyargs or len(a.args) != 1 or a.defaults: return None
    arg = a.args[0]; note = ast.unparse(arg.annotation) if arg.annotation else ''
    if framework == 'crewai' and fn.returns is not None and ast.unparse(fn.returns) == 'Crew' and note in ('', 'str'): return 'crew_factory'
    if note == 'str' or (not note and arg.arg in TEXT_NAMES): return 'text'
    if note in ('dict', 'dict[str, str]', 'Mapping[str, str]') or (not note and arg.arg == 'state'): return 'state'
    return None


def functions(tree, framework):
    """[(name, line, argument, is_async)] of undecorated module-level functions that could be the entry."""
    out = []
    for fn in tree.body:
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and not fn.decorator_list:
            how = argument(fn, framework)
            if how and not fn.name.startswith('_'): out.append((fn.name, fn.lineno, how, isinstance(fn, ast.AsyncFunctionDef)))  # _private is not a way in
    return out


def outer_names(expr):
    """Nodes of expr that read the module scope: a name a comprehension or lambda binds is left out where it is bound
    (its body, later clauses), not elsewhere in the same call. Iterative, so a deep expression cannot exhaust the stack."""
    out, stack = [], [(expr, frozenset())]
    while stack:
        node, hidden = stack.pop()
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            inner = set(hidden)
            for i, gen in enumerate(node.generators):
                stack.append((gen.iter, hidden if i == 0 else frozenset(inner)))  # the first iterable runs outside
                inner |= {t.id for t in ast.walk(gen.target) if isinstance(t, ast.Name)}
                stack += [(c, frozenset(inner)) for c in gen.ifs]
            stack += [(e, frozenset(inner)) for e in ([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt])]
            continue
        if isinstance(node, ast.Lambda):
            stack += [(d, hidden) for d in [*node.args.defaults, *node.args.kw_defaults] if d is not None]
            own = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs, node.args.vararg, node.args.kwarg]
            stack.append((node.body, hidden | {a.arg for a in own if a is not None}))  # its own parameters, not a nested lambda's
            continue
        if isinstance(node, ast.Name) and node.id in hidden: continue
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in hidden: continue
        out.append(node)
        stack += [(c, hidden) for c in ast.iter_child_nodes(node)]
    return out


def absolute(path, node):
    """The module an ImportFrom in file `path` names, with relative imports resolved (`from .sub import x` in app/agent.py
    -> app.sub); None when it climbs above the top package."""
    if node.level == 0: return node.module
    package = module_name(path)[0].split('.')
    if not path.endswith('__init__.py'): package = package[:-1]
    if node.level - 1 > len(package) or node.level - 1 == len(package) and not node.module: return None
    base = package[:len(package) - (node.level - 1)]
    return '.'.join(base + ([node.module] if node.module else []))


APP_WRAPPERS = {'App': ('google.adk.apps',), 'AdkApp': ('vertexai', 'google.adk')}


def app_call(tree, func):
    """True when func is ADK's App or Vertex AI's AdkApp, by what the module imports (not by spelling): `App` from
    google.adk.apps[.app], or `<module>.AdkApp` / `<module>.App` where <module> is imported from those packages. The local
    name must be bound once (an import later rebound to something else is not the wrapper)."""
    bound = top_bindings(tree)
    local = func.id if isinstance(func, ast.Name) else func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else None
    if local is None or bound.get(local) != 1 or '*' in bound: return False
    for node in ast.walk(tree):  # `apps.App = Agent` or setattr(apps, ...) changes what the wrapper name builds
        if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name) and node.value.id == local: return False
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('setattr', 'delattr') and node.args \
                and isinstance(node.args[0], ast.Name) and node.args[0].id == local: return False
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                if isinstance(func, ast.Name) and (a.asname or a.name) == func.id and a.name in APP_WRAPPERS \
                        and node.module.startswith(APP_WRAPPERS[a.name]): return True
                if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and (a.asname or a.name) == func.value.id \
                        and func.attr in APP_WRAPPERS and (node.module + '.' + a.name).startswith(APP_WRAPPERS[func.attr]): return True
        if isinstance(node, ast.Import) and isinstance(func, ast.Attribute) and func.attr in APP_WRAPPERS:
            if any((a.asname or a.name) == ast.unparse(func.value) and a.name.startswith(APP_WRAPPERS[func.attr]) for a in node.names): return True
    return False


def referenced(modules, path, name, app_ok=False):
    """True when a module-level call names the agent `name` of module `path` (a handoff target, a sub-agent or a tool is not
    the root): in its own module by name, elsewhere through `from <module> import name [as x]` or `<alias>.name`.
    app_ok: a call to an application wrapper (App(root_agent=...), AdkApp(agent=...)) does not count; it serves the root."""
    own = module_name(path)[0]
    for other, tree in modules.items():
        bound = top_bindings(tree)
        local = {name} if other == path else set()
        aliases = set()
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and absolute(other, node) == own:
                local |= {a.asname or a.name for a in node.names if a.name == name}
            if isinstance(node, ast.Import):
                aliases |= {a.asname or a.name for a in node.names if a.name == own}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                if app_ok and app_call(tree, node.value.func): continue
                inner = [n for arg in [*node.value.args, *[k.value for k in node.value.keywords]] for n in outer_names(arg)]
                # a name bound more than once in that module may mean another object: it eliminates nothing
                if any(isinstance(n, ast.Name) and n.id in local and bound.get(n.id) == 1 and '*' not in bound for n in inner): return True
                if any(isinstance(n, ast.Attribute) and n.attr == name and isinstance(n.value, ast.Name) and n.value.id in aliases
                       and bound.get(n.value.id) == 1 and '*' not in bound for n in inner): return True
    return False


def candidates(modules, framework):
    """Every possible entry: [{'path','module','src','name','kind','line','async'}], objects before functions."""
    out = []
    for path, tree in sorted(modules.items()):
        mod, src = module_name(path)
        counts = top_bindings(tree)
        star = '*' in counts  # `from x import *` may bind any name, so none is known to be bound once
        base = lambda name, kind, line, is_async=False: {'path': path, 'module': mod, 'src': src, 'name': name, 'kind': kind, 'line': line, 'async': is_async, 'once': counts.get(name) == 1 and not star}
        if framework:
            found = [(n, l) for n, l in objects(tree, framework) if not referenced(modules, path, n)]
            if framework == 'google-adk':  # ADK's own convention: root_agent is the root, also when App(root_agent=...) names it
                # or when it is an alias; a root_agent another agent uses as a sub-agent stays out
                found = [(n, l) for n, l in found if n != 'root_agent'] + [
                    (node.targets[0].id, node.lineno) for node in tree.body if isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id == 'root_agent' and isinstance(node.value, (ast.Call, ast.Name, ast.Attribute))
                    and not referenced(modules, path, 'root_agent', app_ok=True)]
            out += [base(n, 'object', l) for n, l in found]
            if framework == 'crewai': out += [base(n, 'crewbase', l) for n, l in crewbase(tree)]
        out += [base(n, how, l, a) for n, l, how, a in functions(tree, framework)]
    return out


def flow_running(modules, crew, module):
    """(path, flow class) of a CrewAI Flow in the folder that uses the crew class `crew` of module `module`, or None: such a
    crew is one step of the Flow, and the Flow (with its own state and inputs) is the agent the folder delivers."""
    for path, tree in sorted(modules.items()):
        imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        flows = {'Flow'} | {a.asname for n in imports if (n.module or '').startswith('crewai') for a in n.names if a.name == 'Flow' and a.asname}
        crews = ({crew} if module_name(path)[0] == module else set()) | {
            a.asname or a.name for n in imports if absolute(path, n) == module for a in n.names if a.name == crew}
        holders = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name == module}
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef): continue
            bases = [ast.unparse(b.value if isinstance(b, ast.Subscript) else b) for b in cls.bases]
            if not any(b in flows or b.endswith('.Flow') for b in bases): continue  # Flow, an alias of it, or flow.Flow
            if any(isinstance(n, ast.Name) and n.id in crews or isinstance(n, ast.Attribute) and n.attr == crew and ast.unparse(n.value) in holders
                   for n in ast.walk(cls)):
                return path, cls.name
    return None


def choose(found, framework, entry=None):
    """The one entry, by --entry 'module:name' or by the rules below; a refusal lists what was found."""
    listed = ', '.join('%s:%s (%s, %s line %d)' % (c['module'], c['name'], c['kind'], c['path'], c['line']) for c in found[:8]) or 'none'
    if entry is not None:
        need(type(entry) is str and re.fullmatch(r'[A-Za-z_][\w.]{0,120}:[A-Za-z_]\w{0,60}', entry), 'SDK_ENTRY_OPTION_INVALID: --entry module:name, e.g. my_agent.agent:root_agent')
        picked = [c for c in found if '%s:%s' % (c['module'], c['name']) == entry]
        need(len(picked) == 1, 'SDK_ENTRY_NOT_FOUND: %s is not an agent object or a one-argument function here; found: %s' % (entry, listed))
        chosen = picked[0]
    else:
        objs = [c for c in found if c['kind'] in ('object', 'crewbase', 'graph')]
        if framework == 'google-adk' and [c for c in objs if c['name'] == 'root_agent']: objs = [c for c in objs if c['name'] == 'root_agent']
        named = [c for c in found if c['kind'] not in ('object', 'crewbase', 'graph') and (c['name'] in ENTRY_NAMES or c['kind'] == 'crew_factory')]
        pool = objs or named
        crews = framework == 'crewai' and len(pool) > 1 and all(c['kind'] == 'crewbase' for c in pool)
        need(len(pool) == 1, 'SDK_ENTRY_UNCLEAR: %s entry found; name it with --entry module:name%s. Found: %s'
             % ('no' if not pool else 'more than one', '. Several crews usually mean a CrewAI Flow runs them; a Flow is not an entry '
                'Foundry can call (its state declares no input), so either deliver one crew, or add a function that takes the text and '
                'starts the flow, e.g. def run(topic: str), and name that' if crews else '', listed))
        chosen = pool[0]
    need(chosen['once'], 'SDK_ENTRY_REBOUND: %s is bound more than once at the top of %s' % (chosen['name'], chosen['path']))
    need(not (chosen['kind'] in ('object', 'crewbase') and not framework), 'SDK_ENTRY_UNSUPPORTED')
    return chosen


def crew_inputs(modules, extras, chosen):
    """Placeholder names a CrewAI entry fills from its inputs: {name} in the entry module's string literals and in the
    YAML files of that package's config folder."""
    names = set()
    for node in ast.walk(modules[chosen['path']]):
        if isinstance(node, ast.Constant) and type(node.value) is str: names |= set(PLACEHOLDER.findall(node.value))
    folder = chosen['path'].rsplit('/', 1)[0] + '/' if '/' in chosen['path'] else ''
    for name, raw in extras.items():
        if name.startswith(folder + 'config/') and name.endswith(('.yaml', '.yml')): names |= set(PLACEHOLDER.findall(raw.decode('utf-8')))
    return sorted(names)
