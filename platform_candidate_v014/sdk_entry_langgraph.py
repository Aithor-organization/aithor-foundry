"""LangGraph folders whose graph is not the top-level graph.py (the `src/<pkg>/graph.py` layout of the LangGraph templates).

The entry is a graph that langgraph.json names (`"graphs": {"agent": "./src/agent/graph.py:graph"}`): a module-level name
bound once to a compiled graph (`builder.compile(...)`). How text reaches it is read from the graph's input state, the
class given to StateGraph (or its `input_schema=`), following its bases inside the folder:
  - a `messages` field (or a MessagesState base): the text becomes one user message; the reply is the last message;
  - otherwise every field annotated `str` is a named input, like a CrewAI crew's inputs; a field of another type must be
    optional (a default, or a TypedDict key that is not required), since text cannot fill it.
Nothing is imported or run; the sealed LangGraph profile (top-level graph.py) is unchanged.
"""
import ast
import json
import re
from .sdk_entry_shapes import need, module_name, top_bindings, absolute

GRAPH_CLASSES = ('StateGraph',)
GRAPH_MODULES = ('langgraph.graph', 'langgraph.graph.state')


def entries(blobs):
    """[(path, name)] of the graphs langgraph.json names; a malformed file or an entry outside the folder is refused."""
    try: config = json.loads(blobs['langgraph.json'].decode('utf-8'))
    except (ValueError, UnicodeError, RecursionError): config = None
    graphs = config.get('graphs') if type(config) is dict else None
    need(type(graphs) is dict and 1 <= len(graphs) <= 10 and all(type(v) is str for v in graphs.values()),
         'SDK_ENTRY_UNSUPPORTED: langgraph.json must name its graphs as "graphs": {"agent": "./path/graph.py:graph"}')
    out = []
    for spec in graphs.values():
        m = re.fullmatch(r'(?:\./)?([A-Za-z0-9_][A-Za-z0-9_/]*\.py):([A-Za-z_][A-Za-z0-9_]*)', spec)
        need(m and m.group(1) in blobs, 'SDK_ENTRY_UNSUPPORTED: langgraph.json names %s, which is not a module:name in this folder' % spec)
        out.append((m.group(1), m.group(2)))
    return out


def assignment(tree, name):
    """The value of the one top-level `name = ...`, or None."""
    found = [n.value for n in tree.body if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id == name]
    return found[0] if len(found) == 1 else None


def compiled(value):
    """True for `x.compile(...)`, including a chain `StateGraph(S).add_node(...).compile()`: a graph, not a factory."""
    return isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == 'compile'


def state_graph(tree, value):
    """The StateGraph(...) call the compiled graph comes from, following the chain and plain names in the same module."""
    names = {a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom) and n.module in GRAPH_MODULES for a in n.names if a.name in GRAPH_CLASSES}
    for _ in range(50):
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in names: return value
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute): value = value.func.value
        elif isinstance(value, ast.Name) and top_bindings(tree).get(value.id) == 1: value = assignment(tree, value.id)
        else: return None
    return None


def find_class(modules, path, name, depth=0):
    """(path, ClassDef) for `name` as seen from module `path`: defined there or imported from a module of this folder."""
    if depth > 6: return None
    tree = modules[path]
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name: return path, node
    by_module = {module_name(p)[0]: p for p in modules}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and any((a.asname or a.name) == name for a in node.names):
            real = next(a.name for a in node.names if (a.asname or a.name) == name)
            target = by_module.get(absolute(path, node))
            return find_class(modules, target, real, depth + 1) if target else ('external', node.module)
    return None


FIELD_SOURCES = {'field': ('dataclasses',), 'Field': ('pydantic', 'sqlmodel')}


def declarations(tree):
    """{local name: 'field' | 'Field'} for dataclasses.field and pydantic Field as this module binds them, aliases included;
    a module alias (`import dataclasses as dc`) gives 'dc.field'."""
    out = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.update({a.asname or a.name: a.name for a in node.names if a.name in FIELD_SOURCES and node.module.split('.')[0] in FIELD_SOURCES[a.name]})
        if isinstance(node, ast.Import):
            for a in node.names:
                out.update({'%s.%s' % (a.asname or a.name, k): k for k, mods in FIELD_SOURCES.items() if a.name in mods})
    for _ in range(5):  # plain aliases: make_field = field
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                    and ast.unparse(node.value) in out: out[node.targets[0].id] = out[ast.unparse(node.value)]
    return out


def optional(cls, node, typed_dict, known=None):
    """True when the field may be left out of the input: a default (dataclass, pydantic), or a TypedDict key that is not
    required (total=False, NotRequired[...]). A TypedDict key is otherwise required: TypedDict has no defaults."""
    note = node.annotation.value if isinstance(node.annotation, ast.Subscript) else node.annotation
    marker = ast.unparse(note).rsplit('.', 1)[-1]
    if typed_dict:
        total = next((k.value for k in cls.keywords if k.arg == 'total'), None)
        return marker == 'NotRequired' or marker != 'Required' and isinstance(total, ast.Constant) and total.value is False
    value = node.value
    if value is None or isinstance(value, ast.Constant) and value.value is Ellipsis: return False
    kind = (known or {}).get(ast.unparse(value.func)) if isinstance(value, ast.Call) else None
    if kind is None and isinstance(value, ast.Call) and ast.unparse(value.func).rsplit('.', 1)[-1] in FIELD_SOURCES:
        kind = ast.unparse(value.func).rsplit('.', 1)[-1]
    if kind:
        # dataclasses.field() / pydantic Field(): a default only through default=, default_factory= or Field(<value>)
        given = [k.value for k in value.keywords if k.arg in ('default', 'default_factory')]
        if kind == 'Field' and value.args: given.append(value.args[0])
        return any(not (isinstance(g, ast.Constant) and g.value is Ellipsis) for g in given)
    return True


def is_typed_dict(modules, path, cls, depth=0):
    """True for a TypedDict (MessagesState is one), also through a base class of this folder."""
    if depth > 6: return False
    for base in cls.bases:
        if ast.unparse(base) in ('TypedDict', 'typing.TypedDict', 'typing_extensions.TypedDict', 'MessagesState'): return True
        found = find_class(modules, path, base.id) if isinstance(base, ast.Name) else None
        if found and found[0] != 'external' and is_typed_dict(modules, found[0], found[1], depth + 1): return True
    return False


def fields(modules, path, cls, depth=0):
    """{field: (annotation, has_default)} of a state class and its bases in this folder; MessagesState adds messages."""
    out = {}
    if depth > 6: return out
    typed_dict = is_typed_dict(modules, path, cls)
    for base in cls.bases:
        if not isinstance(base, ast.Name): continue
        if base.id == 'MessagesState': out['messages'] = ('list', True); continue
        found = find_class(modules, path, base.id)
        if found and found[0] != 'external': out.update(fields(modules, found[0], found[1], depth + 1))
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out[node.target.id] = (ast.unparse(node.annotation), optional(cls, node, typed_dict, declarations(modules[path])))
    return out


def context(modules, path, call):
    """True when StateGraph(..., context_schema=C) names a class here that C() can build: the entry passes C(), as the
    LangGraph server would; without it the nodes see runtime.context None. A dataclass or pydantic model needs a default
    for every field; a TypedDict always builds (an empty context, read with .get). False when there is no context_schema."""
    schema = next((k.value for k in call.keywords if k.arg == 'context_schema'), None)
    if schema is None: return False
    found = find_class(modules, path, schema.id) if isinstance(schema, ast.Name) else None
    need(found and found[0] != 'external', 'SDK_ENTRY_INPUTS_UNSUPPORTED: the graph\'s context_schema %s is not a class in this folder' % ast.unparse(schema))
    missing = [] if is_typed_dict(modules, found[0], found[1]) else sorted(
        k for k, (_, default) in fields(modules, found[0], found[1]).items() if not default)
    need(not missing, 'SDK_ENTRY_INPUTS_UNSUPPORTED: the context_schema %s needs %s without a default; Foundry passes the default context only'
         % (found[1].name, ', '.join(missing)))
    return True


def reachable(modules, start):
    """The module files `start` imports, directly or through other modules of the folder, with `start` itself."""
    by_name = {module_name(p)[0]: p for p in modules}
    seen, todo = set(), [start]
    while todo:
        path = todo.pop()
        if path in seen: continue
        seen.add(path)
        for node in ast.walk(modules[path]):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                base = absolute(path, node)
                if base: names = [base] + [base + '.' + a.name for a in node.names]
            for name in names:
                parts = name.split('.')
                todo += [by_name[m] for m in ('.'.join(parts[:i]) for i in range(1, len(parts) + 1)) if m in by_name]
    return seen


def server_store(modules, start):
    """(path, how) of the first read, in the graph module `start` and what it imports, of the store a LangGraph server
    injects: `runtime.store` (a parameter named runtime or annotated Runtime[...]), `get_store()`, or a node parameter
    `store` annotated BaseStore; None when nothing reads it."""
    for path, tree in sorted((p, modules[p]) for p in reachable(modules, start)):
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)): continue
            args = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
            runtimes = {a.arg for a in args if a.arg == 'runtime' or a.annotation is not None and re.match(r'(\w+\.)*Runtime\b', ast.unparse(a.annotation))}
            if any(a.arg == 'store' and a.annotation is not None and 'BaseStore' in ast.unparse(a.annotation) for a in args):
                return path, 'the parameter store of %s' % fn.name
            for node in ast.walk(fn):
                if isinstance(node, ast.Attribute) and node.attr == 'store' and isinstance(node.value, ast.Name) and node.value.id in runtimes:
                    return path, '%s.store in %s' % (node.value.id, fn.name)
        getters = {'get_store'} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('langgraph')
                                   for a in n.names if a.name == 'get_store' and a.asname}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func).split('.')[-1] in getters and not node.args and not node.keywords:
                return path, '%s()' % ast.unparse(node.func)
    return None


def facts(modules, path, name):
    """(kind, keys, context) for the graph `name` of module `path`: kind 'graph_messages' (keys None) or 'graph_keys'
    ([str fields]); context is True when the entry must pass the default context (see context())."""
    tree = modules[path]
    value = assignment(tree, name)
    need(value is not None and compiled(value), 'SDK_ENTRY_UNSUPPORTED: %s:%s must be bound once to a compiled graph (builder.compile(...)); '
         'a graph factory function is not read' % (path, name))
    own = [k.value for k in value.keywords if k.arg == 'store']  # compile(store=None), or a name bound to None, brings no store
    given = own[0] if own else None
    for _ in range(10):
        if not isinstance(given, ast.Name) or top_bindings(tree).get(given.id) != 1: break
        given = assignment(tree, given.id)
    store = None if own and not (given is None or isinstance(given, ast.Constant) and given.value is None) else server_store(modules, path)
    need(store is None, 'SDK_ENTRY_INPUTS_UNSUPPORTED: %s reads the store a LangGraph server provides (%s), and the graph is compiled '
         'without one; Foundry\'s entry runs the graph with no server, so the agent would stop there. Compile it with a store '
         '(builder.compile(store=...)) or run it on a LangGraph server' % store if store else '')
    call = state_graph(tree, value)
    need(call is not None and (call.args or call.keywords), 'SDK_ENTRY_INPUTS_UNSUPPORTED: the StateGraph(...) that %s compiles is not found in %s' % (name, path))
    schema = next((k.value for k in call.keywords if k.arg in ('input_schema', 'input')), call.args[0] if call.args else None)
    found = find_class(modules, path, schema.id) if isinstance(schema, ast.Name) else None
    ctx = context(modules, path, call)
    if isinstance(schema, ast.Name) and schema.id == 'MessagesState': return 'graph_messages', None, ctx
    need(found and found[0] != 'external', 'SDK_ENTRY_INPUTS_UNSUPPORTED: the graph\'s input state %s is not a class in this folder'
         % (ast.unparse(schema) if schema is not None else '(none)'))
    state = fields(modules, found[0], found[1])
    if 'messages' in state:
        other = sorted(k for k, (_, default) in state.items() if k != 'messages' and not default)
        need(not other, 'SDK_ENTRY_INPUTS_UNSUPPORTED: besides messages the input state needs %s, which text cannot fill' % ', '.join(other))
        return 'graph_messages', None, ctx
    text = sorted(k for k, (note, _) in state.items() if note == 'str')
    other = sorted(k for k, (note, default) in state.items() if note != 'str' and not default)
    need(text and not other and len(text) <= 10, 'SDK_ENTRY_INPUTS_UNSUPPORTED: the input state %s has %s; Foundry passes text only '
         '(a messages field, or fields annotated str)' % (found[1].name, ', '.join('%s: %s' % (k, state[k][0]) for k in (other or sorted(state))) or 'no fields'))
    return 'graph_keys', text, ctx


def candidates(blobs, modules):
    """Every graph langgraph.json names, as entry candidates in the shape sdk_entry_shapes.candidates gives."""
    out = []
    for path, name in entries(blobs):
        need(path in modules, 'SDK_ENTRY_UNSUPPORTED: langgraph.json names %s, which is not a Python module here' % path)
        mod, src = module_name(path); tree = modules[path]
        line = next((n.lineno for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)), 0)
        out.append({'path': path, 'module': mod, 'src': src, 'name': name, 'kind': 'graph', 'line': line, 'async': True,
                    'once': top_bindings(tree).get(name) == 1 and '*' not in top_bindings(tree)})
    return out
