"""Where a tool's model-chosen arguments go, read from the source and never run.

A function tool's parameters are filled by the model: whatever the model writes arrives there. This module follows those
parameters through one function body (assignments, f-strings, joins, loops) and through calls to functions defined in
the same folder (up to three deep), and lists each file, network, SQL or code/shell call one of them reaches. It is a
reading of the text, not a proof: a value that leaves through an object attribute, a container mutation or a call into
a library is not followed, so "reaches nothing" means "no direct path found", not "safe".
"""
import ast
import sys

DEPTH = 3
FILE_CALLS = {'open', 'io.open', 'os.open', 'os.remove', 'os.unlink', 'os.rename', 'os.replace', 'os.makedirs', 'os.mkdir',
              'os.rmdir', 'os.removedirs', 'os.chmod', 'os.listdir', 'os.scandir', 'os.walk', 'pathlib.Path', 'aiofiles.open',
              'glob.glob', 'tempfile.NamedTemporaryFile', 'sqlite3.connect', 'shelve.open', 'dbm.open', 'zipfile.ZipFile', 'tarfile.open'}
MUTATORS = {'append', 'extend', 'insert', 'add', 'update', 'setdefault', 'attach', 'set_content', 'set_payload'}  # x.attach(v): v is now in x
LIBRARY = 'external library'  # a call into an installed package: named, its inside not followed
FILE_PREFIXES = ('shutil.',)
FILE_METHODS = {'write_text', 'write_bytes', 'read_text', 'read_bytes', 'unlink', 'rmdir', 'mkdir', 'rename', 'replace', 'touch', 'iterdir', 'glob', 'rglob'}
NET_PREFIXES = ('requests.', 'httpx.', 'urllib.request.', 'aiohttp.', 'urllib3.', 'socket.', 'http.client.', 'smtplib.', 'ftplib.')
NET_METHODS = {'get', 'post', 'put', 'patch', 'delete', 'head', 'request', 'stream', 'send', 'fetch', 'urlopen'}
NET_RECEIVERS = ('client', 'session', 'http')
SQL_METHODS = {'execute', 'executemany', 'executescript', 'fetch', 'fetchrow', 'fetchval', 'fetchone', 'fetchall'}  # not .text/.query: search clients use them
CODE_CALLS = {'eval', 'exec', 'compile', 'os.system', 'os.popen', '__import__', 'importlib.import_module', 'pickle.loads', 'marshal.loads'}
CODE_PREFIXES = ('subprocess.', 'asyncio.create_subprocess', 'pty.', 'runpy.')


def own(fn, classes=True):
    """The nodes fn runs itself, in source order: a nested function's or lambda's body runs only when it is called (its
    decorators and default values run here); a class body runs here. classes=False leaves out class bodies, whose
    assignments bind in the class, not in fn (for name bindings)."""
    todo = list(ast.iter_child_nodes(fn))[::-1]
    while todo:
        node = todo.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            a = node.args; now = getattr(node, 'decorator_list', []) + a.defaults + [d for d in a.kw_defaults if d is not None]
            todo.extend(now[::-1])
        elif isinstance(node, ast.ClassDef) and not classes: todo.extend((node.decorator_list + node.bases + [k.value for k in node.keywords])[::-1])
        else: todo.extend(list(ast.iter_child_nodes(node))[::-1])


def aliases(nodes):
    """{local name: dotted origin} for the given import statements: `import requests as r` -> {'r': 'requests'}.
    Called with a module's top-level statements, then with a function's own body on top."""
    out = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for a in node.names: out[a.asname or a.name.split('.')[0]] = a.name if a.asname else a.name.split('.')[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for a in node.names: out[a.asname or a.name] = node.module + '.' + a.name
    return out


def dotted(node, names):
    """'requests.get' for `r.get` after `import requests as r`; None for anything that is not a plain dotted name."""
    parts = []
    while isinstance(node, ast.Attribute): parts.append(node.attr); node = node.value
    if not isinstance(node, ast.Name): return None
    head = names.get(node.id, node.id)
    return '.'.join([head] + parts[::-1])


def uses(node, tainted):
    return any(isinstance(n, ast.Name) and n.id in tainted for n in ast.walk(node))


def built_text(node, tainted):
    """A query text put together from a model-chosen value (f-string, +, %, .format) rather than a fixed string."""
    if isinstance(node, ast.JoinedStr): return uses(node, tainted)
    if isinstance(node, ast.BinOp): return uses(node, tainted)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ('format', 'join'): return uses(node, tainted)
    return isinstance(node, ast.Name) and node.id in tainted


def spread(fn, tainted):
    """Every local name a model-chosen value flows into inside fn, by assignment, loop or with target."""
    tainted = set(tainted); body = list(own(fn))  # a nested function's names and calls are its own
    while True:  # names only grow and are finite, so this ends
        before = len(tainted)
        for node in body:
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None and uses(node.value, tainted):
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                    tainted |= {n.id for n in ast.walk(target) if isinstance(n, ast.Name)}
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MUTATORS and isinstance(node.func.value, ast.Name)
                  and any(uses(a, tainted) for a in list(node.args) + [k.value for k in node.keywords])):
                tainted.add(node.func.value.id)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)) and uses(node.iter, tainted):
                tainted |= {n.id for n in ast.walk(node.target) if isinstance(n, ast.Name)}
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None and uses(item.context_expr, tainted):
                        tainted |= {n.id for n in ast.walk(item.optional_vars) if isinstance(n, ast.Name)}
        if len(tainted) == before: return tainted


def bound_names(target):
    """The names an assignment target rebinds: `a`, `a, (b, *c)`; not `a.x` or `a[0]`, which change what a holds."""
    if isinstance(target, ast.Name): return [target]
    if isinstance(target, ast.Starred): return bound_names(target.value)
    if isinstance(target, (ast.Tuple, ast.List)): return [n for e in target.elts for n in bound_names(e)]
    return []


def opened(node):
    """(target, value) pairs a statement binds: `f = open(...)`, `with open(...) as f`."""
    if isinstance(node, ast.Assign): return [(t, node.value) for t in node.targets]
    if isinstance(node, ast.AnnAssign) and node.value is not None: return [(node.target, node.value)]
    if isinstance(node, (ast.With, ast.AsyncWith)): return [(i.optional_vars, i.context_expr) for i in node.items if i.optional_vars is not None]
    return []


def is_open(value, names):
    if isinstance(value, ast.Await): value = value.value
    if not isinstance(value, ast.Call): return False
    name = dotted(value.func, names)
    return name in ('open', 'io.open', 'aiofiles.open', 'gzip.open', 'codecs.open') or isinstance(value.func, ast.Attribute) and value.func.attr == 'open'


def root(node):
    """The name a chain of attributes and calls starts from: `service` in service.users().messages().send."""
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)): node = node.func if isinstance(node, ast.Call) else node.value
    return node if isinstance(node, ast.Name) else None


def local_names(fn):
    """Names fn binds itself: every kind of parameter, what its own body assigns or imports; not `nonlocal`/`global` ones."""
    a = fn.args
    out = {p.arg for p in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]}
    shared = set()
    for node in own(fn, classes=False):
        targets = [t for t, _ in opened(node)] + ([node.target] if isinstance(node, (ast.AugAssign, ast.For, ast.AsyncFor)) else [])
        out |= {n.id for t in targets for n in bound_names(t)}
        if isinstance(node, (ast.Import, ast.ImportFrom)): out |= set(aliases([node]))
        if isinstance(node, (ast.Nonlocal, ast.Global)): shared |= set(node.names)
    return out - shared


WRAPPERS = {'csv.writer', 'csv.DictWriter', 'io.TextIOWrapper', 'io.BufferedWriter', 'pickle.Pickler'}  # write through a file


def wraps(value, env, names):
    """`writer = f` (the same handle) or `w = csv.writer(f)` (a writer on that file); not any call that reads f."""
    if isinstance(value, ast.Name): return env.get(value.id)
    if isinstance(value, ast.Call) and dotted(value.func, names) in WRAPPERS:
        return next(('file' for a in value.args if isinstance(a, ast.Name) and env.get(a.id) == 'file'), None)
    return None


def bound(callee, call, tainted, handles):
    """(parameters that receive a model value, {parameter: handle kind} for handles passed in) for one call of callee.
    Extra positional values land in *args and extra keywords in **kwargs."""
    a = callee.args; positional = [p.arg for p in a.posonlyargs + a.args]
    passed, given = set(), {}
    for i, value in enumerate(call.args):
        target = positional[i] if i < len(positional) else a.vararg.arg if a.vararg else None
        if target is None: continue
        if uses(value, tainted): passed.add(target)
        if isinstance(value, ast.Name) and value.id in handles: given[target] = handles[value.id]
    names = {p.arg for p in a.posonlyargs + a.args + a.kwonlyargs}
    for k in call.keywords:
        target = k.arg if k.arg in names else a.kwarg.arg if a.kwarg else None
        if target is None: continue
        if uses(k.value, tainted): passed.add(target)
        if isinstance(k.value, ast.Name) and k.value.id in handles: given[target] = handles[k.value.id]
    # A parameter left out takes its default, written where the helper is defined: `def h(x=v)` then `h()`.
    filled = set(positional[:len(call.args)]) | {k.arg for k in call.keywords if k.arg}
    defaults = list(zip(positional[len(positional) - len(a.defaults):], a.defaults)) + [(p.arg, d) for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
    passed |= {p for p, d in defaults if p not in filled and uses(d, tainted)}
    return passed, given


def library(name, names, tops):
    """True for a dotted name that starts at an imported installed package (not the standard library, the SDK or the folder)."""
    root = name.split('.')[0] if name else ''
    return bool(root) and root not in sys.stdlib_module_names and root not in ('agents', '__future__') and root not in tops and any(
        v.split('.')[0] == root for v in names.values())


def handle_kind(value, names, tops):
    """What a bound value is a handle to: 'file' (an opened file), 'network' (a client of a network module), LIBRARY, or None."""
    if is_open(value, names): return 'file'
    if isinstance(value, ast.Await): value = value.value
    name = dotted(value.func, names) if isinstance(value, ast.Call) else None
    if name and name.startswith(NET_PREFIXES): return 'network'
    if name and library(name, names, tops): return LIBRARY
    return None


def kind_of(call, name, tainted, handles=None, names=None):
    """'file', 'network', 'SQL', 'code/shell' or None for one call that a model-chosen value reaches."""
    if name and (name in CODE_CALLS or name.startswith(CODE_PREFIXES)): return 'code/shell'
    if name and (name in FILE_CALLS or name.startswith(FILE_PREFIXES) or name.endswith('.Path')): return 'file'
    if name and name.startswith(NET_PREFIXES): return 'network'
    if name in ('sqlalchemy.text', 'sqlalchemy.sql.text', 'sqlalchemy.sql.expression.text') and call.args and built_text(call.args[0], tainted): return 'SQL'
    if isinstance(call.func, ast.Attribute):
        method, receiver = call.func.attr, call.func.value
        if method in SQL_METHODS and call.args and built_text(call.args[0], tainted): return 'SQL'
        if method in FILE_METHODS and uses(receiver, tainted): return 'file'
        if method in ('write_text', 'write_bytes') and any(uses(a, tainted) for a in list(call.args) + [k.value for k in call.keywords]): return 'file'
        base = root(receiver)  # service.users().messages().send(...): the handle is `service`
        held = (handles or {}).get(base.id) if base is not None else None
        passed = any(uses(a, tainted) for a in list(call.args) + [k.value for k in call.keywords])  # response.json() is not a new call out
        if held and passed: return held
        if passed and isinstance(receiver, ast.Call) and wraps(receiver, handles or {}, names or {}) == 'file':
            return 'file'  # csv.writer(f).writerow(value)
        if method in NET_METHODS and any(r in ast.unparse(receiver).lower() for r in NET_RECEIVERS): return 'network'
    # json.dump(value, f), pickle.dump(...), writer(f).writerow(...): a model value written into an opened file
    if any(isinstance(a, ast.Name) and (handles or {}).get(a.id) == 'file' for a in call.args) and any(uses(a, tainted) for a in call.args): return 'file'
    return None


def reach(fn, params, path, visible, names, depth=0, seen=None, tops=frozenset(), inherited=None, given=None):
    """[(kind, call text, path, line, params)] of the calls fn makes with a value from `params`.
    visible(path) -> {name: (path, def node, import names)}: the folder's module-level functions a file can call.
    inherited: the enclosing function's handles a nested helper can use (closures); given: handles passed in as arguments
    ({parameter: kind})."""
    seen = set() if seen is None else seen
    key = (path, fn.name, fn.lineno, fn.col_offset)  # a nested helper may share its enclosing function's name
    if not params or key in seen or depth > DEPTH: return []
    seen = seen | {key}
    tainted = spread(fn, params); found = []
    pos = lambda n: (n.lineno, n.col_offset)
    end = lambda n: (n.end_lineno, n.end_col_offset)
    body = list(own(fn)); binds = list(own(fn, classes=False))  # a class body binds in the class
    # One pass in source order over what fn binds: imports, assignments and helper definitions. After each one, the import
    # aliases, the handles (open files, clients) and the helpers in force; a later binding never reaches back.
    a = fn.args; own_params = {p.arg for p in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]}
    imports, env, helpers = {k: v for k, v in names.items() if k not in own_params}, dict({k: v for k, v in (inherited or {}).items() if k not in local_names(fn)}, **(given or {})), {}
    history = [((0, 0), dict(imports), dict(env), dict(helpers))]
    for node in sorted((n for n in binds if opened(n) or isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef))), key=pos):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for local, origin in aliases([node]).items(): imports[local] = origin; env.pop(local, None); helpers.pop(local, None)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            helpers[node.name] = node; imports.pop(node.name, None); env.pop(node.name, None)
        else:
            # Each binding takes effect once its own right-hand side ran: `f = f.write(v)` writes through the old f, and in
            # `with open(p) as f, wrap(f):` the second item and the body already see f.
            for target, value in opened(node):
                kind = handle_kind(value, imports, tops) or wraps(value, env, imports)
                for n in bound_names(target):  # `resend.api_key = ...` sets an attribute; `resend` still names the module
                    imports.pop(n.id, None); helpers.pop(n.id, None)
                    if kind: env[n.id] = kind
                    else: env.pop(n.id, None)
                history.append((end(value), dict(imports), dict(env), dict(helpers)))
            continue
        history.append((end(node), dict(imports), dict(env), dict(helpers)))
    state = lambda where: next(h[1:] for h in reversed(history) if h[0] <= where)
    at = lambda where: state(where)[0]
    names = at((10 ** 9, 0))
    for call in [n for n in body if isinstance(n, ast.Call)]:
        args = list(call.args) + [k.value for k in call.keywords]
        here, handles, helpers = state(pos(call))
        inner = helpers.get(call.func.id) if isinstance(call.func, ast.Name) else None
        captured = ({n.id for n in ast.walk(inner) if isinstance(n, ast.Name) and n.id in tainted} - local_names(inner)
                    if inner else set())  # `def write(): open(path)`: a value it reads from fn, not one it binds itself
        if not captured and not any(uses(a, tainted) for a in args) and not (isinstance(call.func, ast.Attribute) and uses(call.func.value, tainted)): continue
        # A helper whose source is here is followed, so the report names the call inside it that reaches out.
        if inner:  # a closure sees fn's imports and handles as they are when it is called
            passed, given = bound(inner, call, tainted, handles)
            found += reach(inner, passed | captured, path, visible, here, depth + 1, seen, tops, handles, given)
            continue
        shadowed = isinstance(call.func, ast.Name) and call.func.id in local_names(fn) and call.func.id not in here  # `h = str; h(v)`
        callee = visible(path).get(call.func.id) if isinstance(call.func, ast.Name) and not shadowed else None
        if callee:
            cpath, cdef, cnames = callee; passed, given = bound(cdef, call, tainted, handles)
            found += reach(cdef, passed, cpath, visible, cnames, depth + 1, seen, tops, None, given)
            continue
        name = dotted(call.func, here); kind = kind_of(call, name, tainted, handles, here)
        if kind: found.append((kind, ast.unparse(call.func)[:60], path, call.lineno))
        elif library(name, here, tops): found.append((LIBRARY, ast.unparse(call.func)[:60], path, call.lineno))
    return found
