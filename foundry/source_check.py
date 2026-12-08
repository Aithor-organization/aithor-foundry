"""Foundry's own strict check of admitted Python text, run beside the pinned AgentShield static compiler.

AgentShield looks for dangerous *calls*. An author who controls the input can reach the same function through a
variable, `getattr`, another file or a wrapper program, so here the burden is reversed: a program may only be started
with a fixed program name, a dangerous function or its module may not be handed around, and only standard modules known
not to run code may be imported. Over-reporting is intended. It is a filter for the approver, not a sandbox: third-party
packages, values that arrive at run time, files written and imported later, the environment a program is started with,
and what a fixed program does with its arguments are not seen. The text is only parsed, never imported or executed.
"""
from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from collections import Counter
from pathlib import Path
from .safety import read_file

SUBPROCESS = {"subprocess." + n for n in ("run", "Popen", "call", "check_call", "check_output")} | {"asyncio.create_subprocess_exec"}
EXEC = {
    "eval", "exec", "compile", "globals", "locals", "__builtins__", "breakpoint", "sys.modules",
    "os.system", "os.popen", "pty.spawn", "pty.fork", "os.fork", "os.forkpty", "os.posix_spawn", "os.posix_spawnp", "os.startfile",
    "subprocess.getoutput", "subprocess.getstatusoutput", "commands.getoutput", "commands.getstatusoutput",
    "asyncio.create_subprocess_shell", "runpy.run_path", "runpy.run_module", "pkgutil.resolve_name", "imp.load_source",
    "importlib.reload", "importlib.__import__", "importlib.util.spec_from_file_location", "importlib.util.module_from_spec",
    "pickle.load", "pickle.loads", "pickle.Unpickler", "yaml.load", "yaml.unsafe_load", "marshal.load", "marshal.loads", "shelve.open",
    "dill.load", "dill.loads", "jsonpickle.decode", "cPickle.load", "cPickle.loads",
    "logging.config", "logging.config.dictConfig", "logging.config.fileConfig", "logging.config.listen", "http.server.CGIHTTPRequestHandler",
    "types.FunctionType", "types.CodeType", "typing.ForwardRef", "typing.get_type_hints", "vars", "__loader__", "__spec__",
    "sys.meta_path", "sys.path_hooks", "sys._getframe", "inspect.currentframe", "inspect.stack", "inspect.trace",
    "inspect.getmodule", "importlib.metadata.EntryPoint", "importlib.metadata.entry_points",
} | {f"os.{kind}{tail}" for kind in ("exec", "spawn") for tail in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
IMPORTERS = {"__import__", "importlib.import_module"}
MODULES = {"os", "subprocess", "pty", "commands", "builtins", "importlib", "asyncio", "posix", "nt", "runpy", "sys", "imp", "pickle", "marshal"}
NATIVE = {"ctypes", "_ctypes", "cffi", "_posixsubprocess"}
DUNDERS = {
    "__globals__", "__builtins__", "__subclasses__", "__getattribute__", "__dict__", "__self__", "__func__", "__closure__", "__code__", "__loader__",
    "__spec__", "__mro__", "__bases__", "__base__", "__import__", "__annotations__", "f_globals", "f_locals", "f_builtins", "f_back", "gi_frame",
    "cr_frame", "ag_frame", "tb_frame", "_getframe", "currentframe", "_evaluate", "_importer", "temp_original", "load_module", "exec_module", "create_module", "get_field",
}
# Attributes that start a program or load native code whatever object they are called on.
STARTERS = {
    "subprocess_shell", "subprocess_exec", "create_subprocess_shell", "popen", "posix_spawn", "posix_spawnp", "startfile", "getoutput", "getstatusoutput",
    "load_extension", "IMAP4_stream", "set_executable", "runsource", "runcode", "enable_load_extension",
} | {f"{kind}{tail}" for kind in ("exec", "spawn") for tail in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
# The standard library is an allow list: naming the modules that run code (timeit, code, pdb, webbrowser, ...) always misses some.
SAFE_STDLIB = set("""
__future__ abc argparse array ast asyncio atexit base64 binascii bisect builtins bz2 calendar cmath cmd codecs collections colorsys compression concurrent
configparser contextlib contextvars copy csv dataclasses datetime decimal difflib email encodings enum errno faulthandler fcntl filecmp fileinput fnmatch
fractions ftplib functools getopt getpass gettext glob graphlib grp gzip hashlib heapq hmac html http imaplib importlib inspect io ipaddress itertools json
keyword linecache locale logging lzma mailbox math mimetypes mmap netrc ntpath numbers operator optparse os pathlib pkgutil platform plistlib poplib
posixpath pprint pwd queue quopri random re reprlib resource sched secrets select selectors shlex shutil signal smtplib socket socketserver sqlite3 ssl stat
statistics string stringprep struct subprocess sys sysconfig syslog tarfile tempfile termios textwrap threading time token tokenize tomllib traceback tty
types typing unicodedata unittest urllib uuid warnings wave weakref xml zipfile zlib zoneinfo
""".split())
REMOVED_STDLIB = {"imp", "distutils", "pipes", "commands", "popen2", "lib2to3", "cgi", "cgitb", "msilib", "asyncore", "smtpd"}
# Names that may not be reached through `getattr`.
REACHED = DUNDERS | STARTERS | {"os", "subprocess", "pty", "builtins", "importlib", "asyncio", "posix", "nt", "runpy", "sys", "imp", "pickle", "marshal", "Popen", "check_output", "check_call", "system", "fork", "forkpty", "run_path", "run_module", "eval", "exec"}
# Names that may not appear in a text (`string.Formatter` follows attributes written as text).
HIDDEN_IN_TEXT = ("__globals__", "__builtins__", "__subclasses__", "__import__", "__code__")
# Common and harmless private names of standard modules.
PUBLIC = {"_exit", "_MEIPASS", "__name__", "__doc__", "__version__", "__file__", "__init__", "__class__", "__path__"}
# Files Python can load and run without their source.
LOADABLE = {".pyc", ".pyo", ".pyd", ".so", ".dylib", ".dll", ".pth", ".pyw", ".pyz", ".egg", ".whl"}
LONGEST = 300  # characters in one name
BUDGET = 5_000_000  # characters of resolved names in total; beyond it every name counts as one that cannot be followed
DEEPEST = 30  # parts of one dotted name; a longer one is reported instead of followed
# Programs that run their arguments as commands even when their own name is fixed.
INTERPRETERS = {
    "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "cmd", "powershell", "pwsh", "python", "pypy", "perl", "ruby", "node", "deno", "bun", "php",
    "lua", "osascript", "awk", "gawk", "env", "sudo", "doas", "su", "xargs", "nohup", "timeout", "gtimeout", "nice", "setsid", "stdbuf", "busybox",
    "ssh", "script", "watch", "time", "command", "find", "make", "npx", "uvx", "docker", "wsl", "start", "rundll32", "mshta", "wscript", "cscript",
}
LOST = "<import chain too long to follow>"
HTTP = {m: (1 if m in ("request", "stream") else 0) for m in ("get", "post", "put", "patch", "delete", "head", "options", "request", "stream")}


def interpreter(program: str) -> bool:
    name = program.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    return name in INTERPRETERS or name.rstrip("0123456789.") in INTERPRETERS


def dotted(node: ast.AST) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        if len(parts) >= DEEPEST:
            return LOST
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return LOST if len(node.id) + sum(map(len, parts)) > LONGEST else ".".join([node.id, *reversed(parts)])


class Module:
    def __init__(self, rel: str, tree: ast.AST):
        self.rel, self.tree = rel, tree
        self.parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        self.aliases: dict[str, set[str]] = {}
        self.stars: list[tuple[int, str]] = []
        self.imports: list[tuple[int, str]] = []
        self.modules: set[str] = set()  # names bound by a plain `import`
        self.loads: dict[str, list[ast.Name]] = {}
        self.globals = {n for node in ast.walk(tree) if isinstance(node, ast.Global) for n in node.names}
        self.grown: dict[str, set[str | None]] = {}
        stores: dict[str, int] = {}
        values: dict[str, ast.AST] = {}
        self.attribute_stores = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load)}
        self.attributes = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.mentions: dict[str, int] = {}  # name -> how many files mention it; shared, filled in by Project
        self.plain: dict[str, bool] = {}
        self.own: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    self.imports.append((node.lineno, item.name))
                    self.modules.add(item.asname or item.name.split(".")[0])
                    self._alias(item.asname or item.name.split(".")[0], item.name if item.asname else item.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                self.imports.append((node.lineno, "." * node.level + base))
                for item in node.names:
                    if item.name == "*":
                        self.stars.append((node.lineno, base))
                    else:
                        self._alias(item.asname or item.name, f"{base}.{item.name}" if base else item.name)
            elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                stores[node.id] = stores.get(node.id, 0) + 1
            elif isinstance(node, ast.Name):
                self.loads.setdefault(node.id, []).append(node)
            elif isinstance(node, ast.arg):
                stores[node.arg] = stores.get(node.arg, 0) + 2
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                stores[node.name] = stores.get(node.name, 0) + 2
            elif isinstance(node, ast.ExceptHandler) and node.name:
                stores[node.name] = stores.get(node.name, 0) + 2
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
                stores[node.name] = stores.get(node.name, 0) + 2
            elif isinstance(node, ast.MatchMapping) and node.rest:
                stores[node.rest] = stores.get(node.rest, 0) + 2
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                values[node.targets[0].id] = node.value
        self.stores = stores
        self.bases = {base for _, base in self.imports}
        # `from x import *` may bind any name, so nothing is known to have a single value then
        self.values = {} if self.stars else {k: v for k, v in values.items() if stores.get(k) == 1 and k not in self.aliases}

    def _alias(self, name: str, target: str) -> None:
        self.aliases.setdefault(name, set()).add(target if len(target) <= LONGEST else LOST)

    def text(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and node.id in self.values and node.id not in self.attribute_stores:
            value = self.values[node.id]
            return value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) and len(value.value) <= 2000 else None
        return None

    def _local(self, name: str) -> bool:
        node: ast.AST | None = self.values[name]
        while node is not None and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node = self.parents.get(node)
        return node is not None and name not in self.globals

    def _only_grown(self, name: str, call: ast.Call) -> bool:
        """Every other use of the list variable appends to it or is the first argument of a call like this one."""
        head = (dotted(call.func) or "").split(".")[0]
        if len(self.aliases.get(head, ())) != 1 or head in self.stores or (self.mentions.get(name, 0) - (name in self.own) > 0 and not self._local(name)):
            return False
        if name not in self.grown:
            uses: set[str | None] = set()
            for node in self.loads.get(name, ()):
                parent = self.parents.get(node)
                if isinstance(parent, ast.Attribute) and parent.attr in ("append", "extend"):
                    outer = self.parents.get(parent)
                    if isinstance(outer, ast.Call) and outer.func is parent:
                        continue
                if isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Add) and parent.left is node and self._plain(parent.right):
                    continue
                uses.add(dotted(parent.func) if isinstance(parent, ast.Call) and parent.args[:1] == [node] else None)
            self.grown[name] = uses
        return self.grown[name] <= {dotted(call.func)} - {None, LOST}

    def _plain(self, node: ast.AST, depth: int = 0) -> bool:
        """A built-in list, so adding it cannot replace the first element (`__radd__`)."""
        if depth > DEEPEST:
            return False
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self._plain(node.left, depth + 1) and self._plain(node.right, depth + 1)
        if isinstance(node, ast.Name) and node.id in self.values:
            if node.id not in self.plain:
                self.plain[node.id] = False  # a name defined by itself
                self.plain[node.id] = self._plain(self.values[node.id], depth + 1)
            return self.plain[node.id]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("list", "sorted"):
            return node.func.id not in self.stores and node.func.id not in self.aliases and not self.stars
        return isinstance(node, (ast.List, ast.ListComp))

    def program(self, node: ast.AST | None, call: ast.Call, depth: int = 0) -> str | None:
        """The fixed program name of an argument list, or None when it is not one."""
        while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            depth += 1
            if depth > DEEPEST or not self._plain(node.right):
                return None
            node = node.left
        if isinstance(node, ast.Name) and isinstance(self.values.get(node.id), (ast.List, ast.BinOp)) and node.id not in self.attribute_stores:
            return self.program(self.values[node.id], call, depth + 1) if depth <= DEEPEST and self._only_grown(node.id, call) else None
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
            return self.text(node.elts[0])
        return None


class Project:
    def __init__(self, modules: list[Module]):
        self.modules = modules
        self.by_stem: dict[str, list[Module]] = {}
        self.cache: dict[tuple[int, str], set[str]] = {}
        self.spent = 0
        self.matches: dict[tuple[int, str, int], str | None] = {}
        stored = set().union(*(m.attribute_stores for m in modules))
        for module in modules:
            module.attribute_stores = stored
            module.own = module.attributes | {t.rsplit(".", 1)[-1] for targets in module.aliases.values() for t in targets}
            if module.stars:
                module.own |= set(module.stores) | set(module.loads)
        mentions = Counter(name for module in modules for name in module.own)
        for module in modules:
            module.mentions = mentions
        for module in modules:
            path = Path(module.rel)
            stem = path.parent.name if path.stem == "__init__" else path.stem
            self.by_stem.setdefault(stem, []).append(module)

    def names(self, module: Module, name: str) -> set[str]:
        """Every dotted name `name` may stand for, following imports through the project's own files."""
        key = (id(module), name)
        if key not in self.cache:
            names = self._names(module, name) if self.spent <= BUDGET else {LOST}
            self.spent += sum(map(len, names))
            self.cache[key] = names
        return self.cache[key]

    def _names(self, module: Module, name: str) -> set[str]:
        out: set[str] = set()
        seen, todo = {(id(module), name)}, [(module, name)]
        while todo:
            if len(seen) > 200 or len(out) > 200:
                return out | {LOST}  # reported, never silently cut off
            here, current = todo.pop()
            out.add(current)
            head, dot, rest = current.partition(".")
            for target in here.aliases.get(head, ()):
                if len(out) > 200:
                    break
                full = target + dot + rest
                out.add(full)
                parts = full.split(".")
                for index, part in enumerate(parts[:-1]):
                    for other in self.by_stem.get(part, ()):
                        if len(seen) > 200:
                            break
                        step = (other, ".".join(parts[index + 1:]))
                        if other is not here and len(parts) < 12 and (id(other), step[1]) not in seen:
                            seen.add((id(other), step[1]))
                            todo.append(step)
        return {n.removeprefix("builtins.").replace("asyncio.subprocess.", "asyncio.") for n in out}

    def found(self, module: Module, name: str, known: set[str]) -> str | None:
        key = (id(module), name, id(known))
        if key not in self.matches:
            self.matches[key] = self.match(self.names(module, name), known)
        return self.matches[key]

    def is_module(self, module: Module, name: str) -> bool:
        """`name` stands for an imported module rather than something inside one."""
        if name.split(".")[0] in module.modules:
            head, _, rest = name.partition(".")
            return not rest or name in module.aliases.get(head, ()) or name in module.bases
        for target in module.aliases.get(name, ()):
            parent, _, last = target.rpartition(".")
            # `from crewai.project import crew` names something inside an outside package, never the folder's own crew.py
            if parent and not parent.startswith(".") and parent.split(".")[0] not in self.by_stem: continue
            owners = self.by_stem.get(parent.rsplit(".", 1)[-1], ()) if parent else ()
            if last in self.by_stem and not any(last in o.stores or last in o.aliases for o in owners):
                return True
        return False

    @staticmethod
    def match(names: set[str], known: set[str]) -> str | None:
        """Exact name, or a dotted one at the end (`shutil.os.system`)."""
        for name in sorted(names):
            if name in known:
                return name
            parts = name.rsplit(".", 4)
            for count in (4, 3, 2):
                if len(parts) > count and ".".join(parts[-count:]) in known:
                    return ".".join(parts[-count:])
        return None


def read(data: bytes) -> str | None:
    """The text Python itself would run; None when it is not plain UTF-8 (a coding line can hide code)."""
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        return data.decode("utf-8-sig") if encoding in ("utf-8", "utf-8-sig") else None
    except (SyntaxError, UnicodeDecodeError):
        return None


def check(files: dict[str, ast.AST]) -> list[tuple[str, int, str, str]]:
    """(path, line, title, evidence) of every strict finding in the parsed Python files."""
    modules = [Module(rel, tree) for rel, tree in files.items()]
    for module in modules:
        _named_stores(module)
    project = Project(modules)
    found: dict[tuple[str, int, str, str], None] = {}
    for module in project.modules:
        def add(line: int, title: str, evidence: str) -> None:
            found[(module.rel, line, title, ascii(evidence)[1:-1][:80])] = None  # escaped: shown on the approval screen

        for line, base in module.stars:
            if base.split(".")[0] in MODULES:
                add(line, "Star import of a module that can run programs", base)
        for line, base in module.imports:
            top = base.split(".")[0]
            if top in NATIVE:
                add(line, "Native code access", base)
            elif (top in sys.stdlib_module_names or top in REMOVED_STDLIB) and top not in SAFE_STDLIB:
                add(line, "Standard module that can run code or is not known to be safe", base)
        for node in ast.walk(module.tree):
            _check_annotation(node, add)
            if isinstance(node, ast.Call):
                if any(k.arg == "eval_str" and not (isinstance(k.value, ast.Constant) and k.value.value is False) for k in node.keywords):
                    add(node.lineno, "Text evaluated as code", "eval_str")
                if isinstance(node.func, ast.Attribute) and node.func.attr == "system" and node.args and module.text(node.args[0]) is None:
                    add(node.lineno, "Use of a function that runs code or programs", "system")
            if isinstance(node, ast.Attribute) and node.attr in DUNDERS and not (node.attr == "__dict__" and isinstance(node.value, ast.Name) and node.value.id == "self" and "self" not in module.aliases):
                add(node.lineno, "Indirect access to interpreter internals", node.attr)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and any(t in node.value for t in HIDDEN_IN_TEXT):
                add(node.lineno, "Indirect access to interpreter internals", node.value)
            if isinstance(node, ast.Attribute) and node.attr in STARTERS:
                add(node.lineno, "Use of a function that runs code or programs", node.attr)
            if not isinstance(node, (ast.Name, ast.Attribute)) or not isinstance(node.ctx, ast.Load):
                continue
            name = dotted(node)
            if name is None:
                continue
            if name == LOST:
                add(node.lineno, "Name too long to follow", LOST)
                continue
            parent = module.parents.get(node)
            called = isinstance(parent, ast.Call) and parent.func is node
            names = project.names(module, name)
            if LOST in names:
                add(node.lineno, "Imports that cannot be followed", name)
            if (hit := project.found(module, name, EXEC)):
                add(node.lineno, "Use of a function that runs code or programs", hit)
            elif (hit := project.found(module, name, IMPORTERS)):
                wanted = module.text(parent.args[0]) if called and parent.args else None
                if wanted is None or wanted.split(".")[0] in MODULES | NATIVE or not _allowed(wanted):
                    add(node.lineno, "Dynamic import of a module that can run programs", hit)
            elif (hit := project.found(module, name, SUBPROCESS)):
                if not called:
                    add(node.lineno, "Indirect use of a function that starts programs", hit)
                else:
                    _check_program(module, parent, hit, add)
            elif (hit := project.found(module, name, REFLECT)):
                _check_reflection(module, parent if called else None, hit, add)
            elif called and any(n.split(".")[0] in ("requests", "httpx") and n.count(".") == 1 and n.split(".")[1] in HTTP for n in names):
                _check_url(module, parent, name, add)
            if name.split(".")[0] in module.aliases and any(_private(n) for n in names):
                add(node.lineno, "Private part of a standard module", name)
            if isinstance(parent, ast.Attribute):
                continue
            if any(n.rsplit(".", 1)[-1] in MODULES for n in names) and name.split(".")[0] in module.aliases:
                add(node.lineno, "A module that can run programs is handed around", name)
            elif not _tested(module, node, parent) and project.is_module(module, name):
                add(node.lineno, "A module is handed around", name)
    return list(found)


REFLECT = {"getattr", "setattr", "delattr", "inspect.getattr_static", "operator.attrgetter", "operator.methodcaller"}


def _private(name: str) -> bool:
    top, *rest = name.split(".")
    return top in sys.stdlib_module_names and any(part.startswith("_") and part not in PUBLIC for part in rest)


def _allowed(name: str) -> bool:
    top = name.split(".")[0]
    return top in SAFE_STDLIB or not (top in sys.stdlib_module_names or top in REMOVED_STDLIB)


def _named_stores(module: Module) -> None:
    """`setattr(x, "NAME", v)` and `patch.object(x, "NAME")` replace a name like `x.NAME = v` does."""
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Call) and len(node.args) > 1:
            func = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if func not in ("append", "extend", "run"):
                text = module.text(node.args[1]) if func in ("setattr", "delattr", "object") or func in module.aliases else None
                if text is not None and len(text) <= LONGEST and text.isidentifier():
                    module.attribute_stores.add(text)


def _tested(module: Module, node: ast.AST, parent: ast.AST | None) -> bool:
    """`if m is None` · `not m` · `patch.object(m, "name")` — the module itself goes nowhere."""
    if isinstance(parent, ast.Compare):
        return all(isinstance(op, (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)) for op in parent.ops)
    if isinstance(parent, ast.UnaryOp) or (isinstance(parent, (ast.If, ast.IfExp, ast.While)) and parent.test is node):
        return True
    return (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute) and parent.func.attr == "object" and parent.args[:1] == [node]
            and len(parent.args) > 1 and module.text(parent.args[1]) is not None and module.text(parent.args[1]) not in REACHED)


def _check_annotation(node: ast.AST, add) -> None:
    """A text annotation is run as code by whoever resolves it (pydantic, get_type_hints)."""
    parts = [node.annotation] if isinstance(node, (ast.arg, ast.AnnAssign)) else [node.returns] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else []
    for part in parts:
        for item in ast.walk(part) if part is not None else ():
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                try:
                    inner = ast.parse(item.value.strip(), mode="eval")
                except (SyntaxError, ValueError, RecursionError, MemoryError):
                    continue
                if any(isinstance(n, (ast.Call, ast.Lambda, ast.NamedExpr)) or (isinstance(n, ast.Attribute) and n.attr in REACHED) for n in ast.walk(inner)):
                    add(item.lineno, "A text annotation that runs code", item.value)


def _check_reflection(module: Module, call: ast.Call | None, hit: str, add) -> None:
    if call is None or any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        add(1 if call is None else call.lineno, "Attribute access that cannot be read", hit)
        return
    wanted = call.args[:1] if hit == "operator.methodcaller" else call.args if hit.startswith("operator.") else call.args[1:2]
    own = isinstance(call.args[0], ast.Name) and call.args[0].id in ("self", "cls") and call.args[0].id not in module.aliases if call.args else False
    for item in wanted:
        text = module.text(item)
        if text is None:
            if not own or hit.startswith("operator."):
                add(call.lineno, "Attribute access that cannot be read", hit)
        elif set(text.split(".")) & REACHED:
            add(call.lineno, "Attribute access that cannot be read", f"{hit} {text}")


def _check_program(module: Module, call: ast.Call, hit: str, add) -> None:
    for keyword in call.keywords:
        if keyword.arg in (None, "executable", "preexec_fn"):
            add(call.lineno, "Program start with an unreadable option", hit)
        if keyword.arg == "shell" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False):
            add(call.lineno, "Program start through a shell", hit)
    if hit == "asyncio.create_subprocess_exec":
        program = module.text(call.args[0]) if call.args else None
    else:
        argv = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "args"), None)
        program = module.program(argv, call)
        if len(call.args) > 1:  # bufsize, executable, ... by position
            program = None
    if program is None:
        add(call.lineno, "Program start without a fixed program name", hit)
    elif interpreter(program):
        add(call.lineno, "Program start through a shell, interpreter or wrapper", f"{hit} {program}"[:80])


def _check_url(module: Module, call: ast.Call, name: str, add) -> None:
    index = HTTP.get(name.rsplit(".", 1)[-1], 0)
    url = call.args[index] if len(call.args) > index else next((k.value for k in call.keywords if k.arg == "url"), None)
    text = module.text(url) if url is not None else None
    if text is None:  # `"https://host/" + x` and f"https://host/{x}" keep a fixed host
        while isinstance(url, ast.BinOp) and isinstance(url.op, ast.Add):
            url = url.left
        if isinstance(url, ast.JoinedStr) and url.values:
            url = url.values[0]
        prefix = module.text(url) if url is not None else None
        text = prefix if prefix and re.match(r"https?://[^/@]+/", prefix) else None
    if text is None:
        add(call.lineno, "Network call without a fixed address", name)


def check_folder(root) -> list[dict]:
    """Every finding in the Python files below `root`, in a stable order. A link or an oversized file is refused, not skipped."""
    root = Path(root)
    trees: dict[str, ast.AST] = {}
    found: list[tuple[str, int, str, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_symlink() and path.is_dir():
            continue
        rel = path.relative_to(root).as_posix()
        if path.suffix.lower() in LOADABLE:
            found.append((rel, 1, "A file that Python can load without its source", path.suffix))
        if path.suffix.lower() == ".py":
            text = read(read_file(path))
            try:
                trees[rel] = ast.parse(text if text is not None else "(")
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                found.append((rel, 1, "A Python file that cannot be read", "not plain UTF-8" if text is None else "does not parse"))
    return [dict(zip(("path", "line", "title", "evidence"), item)) for item in sorted(found + check(trees))]


SQL_CALLS = ("execute", "executemany", "executescript")
FETCH_CALLS = {"urllib.request.urlopen", "urllib.request.Request", "urlopen", "Request"}


def _fixed_text(module: Module, node: ast.AST | None) -> bool:
    """A string the source fixes: a literal or module constant, or such a string joined with others of its kind."""
    if node is None: return False
    if module.text(node) is not None: return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add): return _fixed_text(module, node.left) and _fixed_text(module, node.right)
    return False


def bindings(tree: ast.AST) -> dict[str, list[ast.AST]]:
    """Every node that binds each name anywhere in the tree: assignments and walrus, for/with/except targets, imports,
    def/class, parameters, global/nonlocal, match captures (case x / *x / **x) and type parameters."""
    out: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        names = ([node.id] if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) else
                 [node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else
                 [a.asname or a.name.split(".")[0] for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else
                 list(node.names) if isinstance(node, (ast.Global, ast.Nonlocal)) else
                 [node.arg] if isinstance(node, ast.arg) else
                 [node.name] if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name else
                 [node.rest] if isinstance(node, ast.MatchMapping) and node.rest else
                 [node.name] if type(node).__name__ in ("TypeVar", "ParamSpec", "TypeVarTuple") else [])
        for name in names: out.setdefault(name, []).append(node)
    return out


def data_flow(root) -> list[dict]:
    """Data paths the approver should accept knowingly, never a refusal: SQL text that is not fixed in the source (it may come
    from a model or a user) and network addresses decided at run time (what they return may carry instructions to a model).
    A keyword-level reading like check(); a parameter-bound query with fixed SQL and a fixed https address are not listed."""
    root = Path(root); found = {}
    for path in sorted(root.rglob("*.py")):
        if path.is_symlink(): continue
        text = read(read_file(path))
        try: module = Module(path.relative_to(root).as_posix(), ast.parse(text if text is not None else "("))
        except (SyntaxError, ValueError, RecursionError, MemoryError): continue  # check_folder reports an unreadable file
        _named_stores(module)
        # A name counts as a Request object only when it is bound once, by name = Request(...), where Request is urllib's:
        # either "from urllib.request import Request" (bound once) or urllib.request.Request with urllib bound only by
        # "import urllib.request". A spelling alone is not enough: a local Request() could return a run-time address.
        bound = bindings(module.tree)
        def only(name, test): return len(bound.get(name, [])) == 1 and test(bound[name][0])
        constructors = set()
        if only("Request", lambda n: isinstance(n, ast.ImportFrom) and n.module == "urllib.request" and n.level == 0
                and any(a.name == "Request" and a.asname is None for a in n.names)): constructors.add("Request")
        if bound.get("urllib") and all(isinstance(n, ast.Import) and all(a.asname is None and a.name.startswith("urllib")
                                                                       for a in n.names if (a.asname or a.name.split(".")[0]) == "urllib")
                                       for n in bound["urllib"]): constructors.add("urllib.request.Request")
        requests = {name for name, owners in bound.items() if len(owners) == 1 and isinstance(owners[0], ast.Name)
                    and isinstance(module.parents.get(owners[0]), ast.Assign) and len(module.parents[owners[0]].targets) == 1
                    and isinstance(module.parents[owners[0]].value, ast.Call) and (dotted(module.parents[owners[0]].value.func) or "") in constructors}
        for node in ast.walk(module.tree):
            if not isinstance(node, ast.Call): continue
            name = dotted(node.func) or ""
            first = node.args[0] if node.args else None
            if name.rsplit(".", 1)[-1] in SQL_CALLS and "." in name and not _fixed_text(module, first):
                found[(module.rel, node.lineno, "SQL text that is not fixed in the source", name)] = None
            elif name in FETCH_CALLS and first is not None and not _fixed_text(module, first) and not (name.endswith('urlopen') and isinstance(first, ast.Name) and first.id in requests):
                # urlopen(request) opens a Request built elsewhere; that Request(...) call is where the address is read
                prefix = first
                while isinstance(prefix, ast.BinOp) and isinstance(prefix.op, ast.Add): prefix = prefix.left
                fixed = module.text(prefix)
                if not (fixed and re.match(r"https://[^/@]+/", fixed)):
                    found[(module.rel, node.lineno, "Network address decided at run time", name)] = None
    return [dict(zip(("path", "line", "title", "evidence"), (rel, line, title, ascii(ev)[1:-1][:80]))) for rel, line, title, ev in sorted(found)]
