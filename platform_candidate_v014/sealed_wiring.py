"""Static reading of a LangGraph graph.py whose nodes may call models or tools. Nothing is imported or executed.

The wiring reader admits one narrow construction: one `workflow = StateGraph(State)`, single-line top-level
`workflow.add_node/add_edge/add_conditional_edges` calls, exactly one `add_edge(START, "<node>")` and one final
`graph = workflow.compile(...)` whose only arguments are named compile options (checkpointer, store, interrupts, debug,
name, cache). Any other use of `workflow` is refused, because the guard proof below depends on the START edge being the
only way into the graph. Compile options are top-level code: the approval screen names them, and a checkpointer is the
documented way around the guard (update_state as the guard node).

Each node is classified. A node whose callback the owned pure grammar lowers is `pure`; every other node is `sealed`:
its bytes are hashed and kept unchanged, and what it visibly does is listed as findings. Findings are a keyword
inventory, not a safety verdict: a sealed node is NOT_INSPECTED.
"""
import ast
import copy
import hashlib
from foundry import source_check
from .dependencies import Blocked, pure

METHODS = ('add_node', 'add_edge', 'add_conditional_edges')
COMPILE_OPTIONS = ('checkpointer', 'store', 'interrupt_before', 'interrupt_after', 'debug', 'name', 'cache')


def langgraph_imported(tree):
    """Names graph.py binds only by importing them from langgraph (checkpointers, stores, caches): bound once, never global."""
    imported = {a.asname or a.name for st in tree.body if isinstance(st, ast.ImportFrom) and st.level == 0 and st.module
                and st.module.split('.')[0] == 'langgraph' for a in st.names if a.name != '*'}
    bound = source_check.bindings(tree)
    return {n for n in imported if len(bound.get(n, [])) == 1}


def is_compile(stmt, roots=frozenset()):
    """graph = workflow.compile(<named options only>), each option a literal or a call of a name imported from langgraph."""
    if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == 'graph'):
        return False
    call = stmt.value
    return (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'compile'
            and isinstance(call.func.value, ast.Name) and call.func.value.id == 'workflow' and not call.args
            and all(k.arg in COMPILE_OPTIONS and option_value(k.value, roots) for k in call.keywords))


def option_value(node, roots, depth=0):
    """A compile option runs while the graph is under construction, so it may hold only literals, lists or tuples of
    literals, and calls of a name graph.py imports from langgraph (MemorySaver(), InMemoryStore(), Saver.from_x("...")) with
    such arguments. A call of anything else could reach the graph and add a second way in; a sealed helper that replaces
    LangGraph objects at import time is the documented trust boundary, not refused here."""
    if depth > 3: return False
    if isinstance(node, ast.Constant): return True
    if isinstance(node, (ast.List, ast.Tuple)): return all(isinstance(e, ast.Constant) for e in node.elts)
    if isinstance(node, ast.Call):
        func = node.func
        while isinstance(func, ast.Attribute): func = func.value
        return (isinstance(func, ast.Name) and func.id in roots and all(option_value(a, roots, depth + 1) for a in node.args)
                and all(k.arg is not None and option_value(k.value, roots, depth + 1) for k in node.keywords))
    return False
GUARD = 'foundry_input_guard'
CALL_WORDS = ('subprocess', 'invoke', 'open', 'request', 'urlopen', 'system', 'popen', 'exec', 'eval', 'socket',
              'post', 'get', 'send', 'write', 'delete', 'remove', 'chat', 'complete', 'generate', 'ask', 'run')
PROGRAMS = ('codex', 'claude', 'curl', 'wget', 'bash', 'sh', 'python', 'ssh', 'rm')


def need(condition, reason):
    if not condition: raise Blocked(reason)


def sha(text): return hashlib.sha256(text.encode('utf-8')).hexdigest()


def literal(node):
    """A non-empty string constant that can be written back as UTF-8 source (a lone surrogate cannot). Names starting with
    two underscores are LangGraph's own: "__start__" written as a literal is a way in that no START edge shows."""
    if not (isinstance(node, ast.Constant) and type(node.value) is str and node.value) or node.value.startswith('__'): return None
    try: node.value.encode('utf-8')
    except UnicodeEncodeError: return None
    return node.value


def endpoint(node):
    if isinstance(node, ast.Name) and node.id in ('START', 'END'): return node.id
    return literal(node)


def conditional(args):
    """Only `"node", route` with an optional literal path map: an expression here could rewire the graph (e.g. a nested
    workflow call) and the guard proof depends on the START edge being the only way in."""
    if len(args) not in (2, 3) or not literal(args[0]) or not isinstance(args[1], ast.Name) or args[1].id in ('workflow', 'START', 'END', GUARD):
        return False
    if len(args) == 2: return True
    paths = args[2]
    targets = paths.values if isinstance(paths, ast.Dict) else paths.elts if isinstance(paths, ast.List) else None
    keys = paths.keys if isinstance(paths, ast.Dict) else []
    return (targets is not None and all(isinstance(k, ast.Constant) and type(k.value) in (str, bool) for k in keys)
            and all(endpoint(t) not in (None, 'START') for t in targets))


def langgraph_names(tree):
    """START, END, StateGraph, MessagesState and add_messages mean LangGraph's own: each is imported under its own name from
    langgraph and bound nowhere else (the guard's message mode depends on the last two)."""
    ours = {'StateGraph', 'START', 'END', 'MessagesState', 'add_messages'}
    own = [s for s in tree.body if isinstance(s, ast.ImportFrom) and s.level == 0
           and s.module in ('langgraph.graph', 'langgraph.constants', 'langgraph.graph.state', 'langgraph.graph.message')]
    aliases = [a for s in own for a in s.names]
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in ours}
    need(used <= {a.name for a in aliases if a.asname in (None, a.name)}
         and not any((a.asname or a.name) in ours and a.asname not in (None, a.name) for a in aliases)
         and not ours & module_bindings(ast.Module([s for s in tree.body if s not in own], [])),
         'SEALED_IMPORT_UNSUPPORTED: StateGraph, START, END, MessagesState and add_messages must be imported from langgraph under their own names and not rebound')


def is_wiring(stmt):
    """A top-level `workflow.<method>(...)` expression statement."""
    return (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Attribute)
            and isinstance(stmt.value.func.value, ast.Name) and stmt.value.func.value.id == 'workflow')


def read(tree, guarded=False):
    """{'construct', 'compile', 'calls', 'nodes', 'start', 'edges'} for the admitted construction, else Blocked."""
    body = tree.body
    construct = [i for i, s in enumerate(body) if ast.dump(s) == ast.dump(ast.parse('workflow = StateGraph(State)').body[0])]
    roots = langgraph_imported(tree)
    compiled = [i for i, s in enumerate(body) if is_compile(s, roots)]
    need(len(construct) == 1 and len(compiled) == 1 and compiled[0] == len(body) - 1 and construct[0] < compiled[0],
         'SEALED_GRAPH_WIRING_UNSUPPORTED: exactly one workflow = StateGraph(State) and a final graph = workflow.compile(...) with named options only (%s), each a literal or a call of a name imported from langgraph such as MemorySaver()' % ', '.join(COMPILE_OPTIONS))
    c = construct[0]
    need(body[c].col_offset == 0 and (c == 0 or body[c - 1].end_lineno < body[c].lineno),
         'SEALED_GRAPH_WIRING_UNSUPPORTED: workflow = StateGraph(State) must have its line to itself')
    calls, nodes, starts, edges = [], {}, [], []
    for index, stmt in enumerate(body):
        inside = construct[0] < index < compiled[0]
        if is_wiring(stmt):
            need(inside, 'SEALED_GRAPH_WIRING_UNSUPPORTED: workflow calls outside construction and compile')
            call = stmt.value; method = call.func.attr
            need(method in METHODS and not call.keywords, 'SEALED_GRAPH_METHOD_UNSUPPORTED: only add_node, add_edge and add_conditional_edges with positional arguments')
            need(stmt.lineno == stmt.end_lineno and stmt.col_offset == 0, 'MULTILINE_OR_INLINE_GRAPH_WIRING_UNSUPPORTED')
            calls.append(index)
            if method == 'add_node':
                need(len(call.args) == 2 and literal(call.args[0]) and isinstance(call.args[1], ast.Name), 'SEALED_NODE_UNSUPPORTED: add_node("name", function)')
                name = literal(call.args[0])
                need(name not in nodes and (guarded or name != GUARD), 'SEALED_NODE_UNSUPPORTED: duplicate or reserved node name')
                nodes[name] = call.args[1].id
            elif method == 'add_edge':
                ends = [endpoint(a) for a in call.args]
                need(len(ends) == 2 and None not in ends and ends[1] != 'START' and ends[0] != 'END', 'SEALED_EDGE_UNSUPPORTED: add_edge with literal names, START first or END last')
                (starts if ends[0] == 'START' else edges).append((index, ends[1]) if ends[0] == 'START' else tuple(ends))
            else:
                need(conditional(call.args), 'SEALED_EDGE_UNSUPPORTED: add_conditional_edges("node", route[, {"key": "node" | END}])')
                edges.append(('conditional',) + tuple(ast.unparse(a) for a in call.args))
        else:
            mentions = any(isinstance(n, ast.Name) and n.id == 'workflow' for n in ast.walk(stmt))
            need(not mentions or index in (construct[0], compiled[0]), 'SEALED_GRAPH_WIRING_UNSUPPORTED: workflow used outside its wiring calls')
            need(not (inside and not mentions), 'SEALED_GRAPH_WIRING_UNSUPPORTED: only wiring calls between construction and compile')
        if not is_wiring(stmt) and index not in (construct[0], compiled[0]):
            need(not any(isinstance(n, ast.Name) and n.id == 'START' for n in ast.walk(stmt)), 'SEALED_GRAPH_WIRING_UNSUPPORTED: START used outside add_edge')
    need(len(starts) == 1, 'SEALED_ENTRY_UNSUPPORTED: exactly one add_edge(START, "<node>") is required')
    need(starts[0][1] in nodes, 'SEALED_ENTRY_UNSUPPORTED: START must lead to a declared node')
    return {'construct': construct[0], 'compile': compiled[0], 'calls': calls, 'nodes': nodes,
            'start': starts[0], 'edges': edges}


def module_bindings(tree):
    """Names bound in the module scope of `tree` (assignments, imports, defs, classes, walrus, for/with/except targets,
    match captures) plus every name declared `global` anywhere. Function, lambda and class bodies are their own scope."""
    names = set()
    def visit(node, module_scope):
        if isinstance(node, ast.Global): names.update(node.names)
        if module_scope:
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load): names.add(node.id)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)): names.add(node.name)
            if isinstance(node, ast.alias): names.add((node.asname or node.name).split('.')[0])
            if isinstance(node, ast.ExceptHandler) and node.name: names.add(node.name)
            if isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name: names.add(node.name)
            if isinstance(node, ast.MatchMapping) and node.rest: names.add(node.rest)
        for field, value in ast.iter_fields(node):
            inner = module_scope and not (field == 'body' and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)))
            # Comprehension targets are local to the comprehension; a walrus inside one still binds the module.
            if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)) and field == 'generators':
                for gen in value:
                    for part in [gen.iter, *gen.ifs]: visit(part, module_scope)
                continue
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, ast.AST): visit(child, inner)
    visit(tree, True)
    return names


def findings(tree):
    """What a sealed part visibly does: imports, notable calls and program names. Listed only, never judged."""
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import): seen.update('import ' + a.name for a in node.names)
        if isinstance(node, ast.ImportFrom): seen.update('import ' + (node.module or '.') + '.' + a.name for a in node.names)
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if any(w in name.lower() for w in CALL_WORDS): seen.add('call ' + name)
        if isinstance(node, ast.Constant) and type(node.value) is str and node.value.split(' ')[0] in PROGRAMS: seen.add('program ' + node.value.split(' ')[0])
        if isinstance(node, ast.Attribute) and node.attr in ('environ', 'getenv'): seen.add('environment ' + node.attr)
    return sorted({plain(s) for s in seen})


def plain(text):
    """One printable line: findings are shown on the approval screen, so source text must not shape that screen."""
    text = ''.join(c if c.isprintable() else '?' for c in ' '.join(text.split()))
    return text if len(text) <= 120 else text[:117] + '...'


def classify(function):
    """'pure' when the owned grammar lowers the callback, else 'sealed'."""
    renamed = copy.deepcopy(function); renamed.name = 'agent'
    try: pure.lower(ast.unparse(renamed).encode('utf-8'))
    except Exception: return 'sealed'
    return 'pure'


def label(text):
    """A whole name on one line: names are never shortened, so two parts cannot end up looking alike."""
    return ''.join(c if c.isprintable() else ascii(c)[1:-1] for c in text) if text.strip() else '(blank name)'


def at_definition(fn):
    """What a def evaluates when it is defined, i.e. when graph.py is imported: decorators, defaults and annotations."""
    args = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs + [a for a in (fn.args.vararg, fn.args.kwarg) if a]
    values = [d for d in fn.args.defaults + fn.args.kw_defaults + [a.annotation for a in args] + [fn.returns] if d]
    return fn.decorator_list + [v for v in values if any(isinstance(n, RUNS) for n in ast.walk(v))]


RUNS = (ast.Call, ast.Await, ast.NamedExpr, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def module_code(tree, wiring, extras):
    """True when importing graph.py runs something besides the admitted construction: its own imports (typing, langgraph and
    the folder's listed helper modules), a docstring, plain `class State` annotations, defs that run nothing when defined and
    the wiring calls."""
    known = {'typing', 'typing_extensions', 'langgraph', '__future__'} | {name.split('/')[0].removesuffix('.py') for name in extras if name.endswith('.py')}
    def declares(stmt):
        if isinstance(stmt, ast.Import): return all(a.name.split('.')[0] in known for a in stmt.names)
        if isinstance(stmt, ast.ImportFrom): return stmt.level == 0 and stmt.module.split('.')[0] in known
        if isinstance(stmt, ast.Expr): return isinstance(stmt.value, ast.Constant)
        if isinstance(stmt, ast.ClassDef):
            return (not stmt.decorator_list and not stmt.keywords and [ast.unparse(b) for b in stmt.bases] in (['TypedDict'], ['MessagesState'])
                    and not any(isinstance(n, RUNS) for n in ast.walk(stmt))
                    and all(isinstance(s, ast.Pass) or isinstance(s, ast.AnnAssign) and s.value is None
                            or isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) for s in stmt.body))
        return isinstance(stmt, ast.FunctionDef) and not at_definition(stmt)
    inside = {wiring['construct'], *wiring['calls']}
    if not tree.body[wiring['compile']].value.keywords: inside.add(wiring['compile'])  # compile options are code at the top level
    return any(i not in inside and not declares(s) for i, s in enumerate(tree.body))


def not_inspected(report):
    """{part: findings} of everything the approval screen must name as not inspected, in reading order."""
    rows = [(label(name), n['findings']) for name, n in report['nodes'].items() if n['kind'] == 'sealed']
    rows += [('%s() line %d' % (f['function'], f['line']), f['findings']) for f in report['functions']]
    if report['module_code']: rows.append(('graph.py top level', [f for f in report['module_findings'] if not f.startswith(('import langgraph.', 'import typing.'))]))
    rows += [(name, m['findings']) for name, m in report['extra_modules'].items()]
    parts = {}
    for name, found in rows:  # a node may be named like a file or another part: one part must never replace another
        n = 1
        while (name if n == 1 else '%s (%d)' % (name, n)) in parts: n += 1
        parts[name if n == 1 else '%s (%d)' % (name, n)] = found
    return parts


def inventory_of(tree, wiring, extras):
    """The reviewed sealed report: every node with kind, hash and findings, plus the extra modules."""
    functions = {f.name: f for f in tree.body if isinstance(f, ast.FunctionDef)}
    nodes, used = {}, []
    for name, target in wiring['nodes'].items():
        need(target in functions and target != GUARD, 'SEALED_NODE_UNSUPPORTED: node function must be a top-level def in graph.py')
        fn = functions[target]; kind = classify(fn); used.append(fn)
        nodes[name] = {'function': target, 'kind': kind, 'sha256': sha(ast.unparse(fn)),
                       'findings': [] if kind == 'pure' else findings(fn), 'behavior': 'OWNED_GRAMMAR' if kind == 'pure' else 'NOT_INSPECTED'}
    # Every other top-level def: routers, helpers, and a def a later one of the same name replaces.
    others = [f for f in tree.body if isinstance(f, ast.FunctionDef) and not any(f is u for u in used)]
    module = ast.Module([s for s in tree.body if not isinstance(s, ast.FunctionDef)]
                        + [ast.Expr(value) for s in tree.body if isinstance(s, ast.FunctionDef) for value in at_definition(s)], [])
    return {'entry': wiring['start'][1], 'nodes': nodes, 'edges': [list(e) for e in wiring['edges']],
            'functions': [{'function': f.name, 'line': f.lineno, 'sha256': sha(ast.unparse(f)), 'findings': findings(f), 'behavior': 'NOT_INSPECTED'} for f in others],
            'module_findings': findings(module) + ['compile option %s=%s%s' % (k.arg, ast.unparse(k.value)[:60], ' (update_state can skip the input guard)' if k.arg == 'checkpointer' else '')
                                                   for k in tree.body[wiring['compile']].value.keywords],
            'module_code': module_code(tree, wiring, extras),
            'extra_modules': {name: {'sha256': hashlib.sha256(raw).hexdigest(),
                                     'findings': findings(ast.parse(raw.decode('utf-8'))) if name.endswith('.py') else ['text data file'],
                                     'behavior': 'NOT_INSPECTED'} for name, raw in sorted(extras.items())},
            'sealed_count': sum(1 for n in nodes.values() if n['kind'] == 'sealed')}
