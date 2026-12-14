"""Input compatibility: what real agent repositories hold besides the package, and the metadata variants they use.

Two steps, both before any profile looks at the input, and neither imports or runs anything:
  collect(source)  reads the folder or ZIP like dependencies.inventory, but leaves out documentation, tests, caches,
                   VCS and editor files without reading them. They are listed (name and size) and never packaged.
                   A real .env, or an example env file holding a secret-looking value, is still refused.
  view(blobs)      gives the profiles a canonical reading of pyproject.toml and langgraph.json (extra build/tool tables,
                   descriptive [project] fields, a framework version range that contains the reviewed version, any graph
                   name, an env key). The profiles judge that reading; restore() puts the original bytes back, so the package and the candidate
                   keep every original file byte for byte and the view never reaches the disk.
What is not in the reviewed shape is passed through unchanged and the profile refuses it as before.
"""
import json
import os
import re
import stat
import tomllib
import zipfile
from pathlib import Path
from .dependencies import Blocked, inventory
from . import legal_notices
from .compat_aside import ASIDE_NOTE, ENV_EXAMPLE, PICKLE, PICKLE_NOTE, aside, folder_note, resolve, settle, unpruned

# Directories left out wherever they are; their contents are not read.
SKIP_DIRS = frozenset(('.git', '.hg', '.svn', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.tox', '.nox',
                       '.venv', 'venv', 'node_modules', '.idea', '.vscode', '.ipynb_checkpoints', 'build', 'dist'))
TOP_DIRS = frozenset(('.github', '.gitlab', '.devcontainer'))  # left out at the top level only; tests/ is set aside (compat_aside)
ANY_FILES = re.compile(r'^(\.DS_Store|Thumbs\.db|desktop\.ini|.*\.pyc|.*\.pyo)$')
TOP_FILES = re.compile(r'^((README|LICENSE|LICENCE|NOTICE|COPYING|CHANGELOG|CHANGES|CONTRIBUTING|CODE_OF_CONDUCT|SECURITY|AUTHORS|'
                       r'HISTORY)([._-].*)?|.*\.(md|rst)|\.gitignore|\.gitattributes|\.editorconfig|\.python-version|\.pre-commit-config\.yaml|'
                       r'\.dockerignore|Dockerfile|docker-compose.*\.ya?ml|compose\.ya?ml|Makefile|uv\.lock|poetry\.lock|pdm\.lock|'
                       r'requirements.*\.txt|\.env\.(example|sample|template|dist))$', re.I)
SECRET_KEY = re.compile(r'(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE)', re.I)
PLACEHOLDER = re.compile(r'^(|<.*>|\$\{.*\}|your[-_ ].*|change[-_ ]?me|x+|\.\.\.|replace[-_ ]?me|todo|none|null|example.*)$', re.I)
# Besides PLACEHOLDER, a value is taken for an example rather than a secret only in these narrow forms: a template phrase
# whose words stand apart (key_here, PASTE_YOUR_API_KEY_HERE, sk-..., <...>); a word of the key's own name (SERPER_API_KEY=KEY)
# or a name that ends like the key (CLIENT_SECRET=prod-api-client-secret); a mode word (auto); and, under a key that names
# an address (..._URI, ..._URL, ..._ENDPOINT), a URL with no user part, query or fragment whose path has only short lower-case words (one or two) or versions.
# Known gap: a passphrase of short words plus a template word (violet-moon-river-here) reads like PASTE_YOUR_KEY_HERE.
# A word inside a longer token (sk-ant-...Here9x) does not count. Anything else under a secret-looking key is refused.
PLACEHOLDER_WORDS = re.compile(r'(^|[^A-Za-z0-9])(your|here|paste|replace|example|sample|dummy|placeholder|todo|changeme|insert|fill|x{3,})'
                               r'($|[^A-Za-z0-9])|\.{3}', re.I)
PHRASE_TOKEN = re.compile(r'[A-Za-z]{1,12}')  # every part of a template phrase is a short word: no digits, no long random run
MODE_WORDS = {'auto', 'none', 'null', 'true', 'false', 'default', 'disabled', 'enabled', 'env', 'file', 'memory', 'local'}


def placeholder(value, key):
    tokens = [t for t in re.split(r'[^A-Za-z0-9]+', value) if t]
    if PLACEHOLDER.match(value) or value.lower() in MODE_WORDS: return True
    if PLACEHOLDER_WORDS.search(value) and all(PHRASE_TOKEN.fullmatch(t) for t in tokens): return True
    words, own = re.split(r'[-_]', value.lower()), re.split(r'_', key.lower())
    if re.fullmatch(r'[A-Za-z]+([-_][A-Za-z]+)*', value) and (set(words) <= set(own) or words[-1] == own[-1] and len(words) >= 2): return True
    url = re.fullmatch(r'[a-z][a-z0-9+.-]*://([^/@?#\s]+)(/[^@?#\s]*)?', value, re.I)
    # path segments are short lower-case words or a version (/token, /v1/token): nothing that could be a password
    return bool(url and re.search(r'(URI|URL|ENDPOINT)$', key, re.I)
                and all(re.fullmatch(r'([a-z]{1,12}(-[a-z]{1,12})?|v[0-9]{1,2}|)', seg) for seg in (url.group(2) or '').split('/')[1:]))


def env_value(raw):
    """The value of one assignment: a quoted value up to its closing quote, otherwise the text before an inline comment.
    An unclosed quote is read whole, so nothing after it is taken for a comment."""
    raw = raw.strip()
    if raw[:1] == "'":
        end = raw.find("'", 1)
        return raw[1:end] if end > 0 else raw[1:]
    if raw[:1] == '"':  # a backslash escapes the next character, so \" does not end the value
        quoted = re.match(r'"((?:[^"\\]|\\.)*)"', raw)
        return re.sub(r'\\(.)', r'\1', quoted.group(1)) if quoted else raw[1:]
    return re.split(r'\s#', raw, maxsplit=1)[0].strip()


def excluded(rel, is_dir):
    parts = rel.split('/')
    if is_dir: return parts[-1] in SKIP_DIRS or parts[-1].endswith('.egg-info') or (len(parts) == 1 and parts[0] in TOP_DIRS)
    if ANY_FILES.match(parts[-1]): return True
    if legal_notices.is_notice(rel): return False
    return len(parts) == 1 and bool(TOP_FILES.match(parts[0]))


ENV_EXAMPLE_MAX = 64 * 1024


def env_example(name, data):
    """An example env file is left out, unless it holds a value for a secret-looking key: then it is a real secret file."""
    if len(data) > ENV_EXAMPLE_MAX: raise Blocked('ENV_EXAMPLE_TOO_LARGE: %s is over %d bytes; move it out of the input folder' % (name, ENV_EXAMPLE_MAX))
    for line in data.decode('utf-8', 'replace').splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        value, key = env_value(value), key.strip()
        if sep and not key.startswith('#') and SECRET_KEY.search(key) and not placeholder(value, key):
            raise Blocked('ENV_EXAMPLE_SECRET_VALUE: %s sets %s; remove the value (keep KEY=) or move the file out of the input folder' % (name, key.strip()))


def left_modules(left):
    """Dotted module names of the left-out folders and .py files ('app/eval/' -> app.eval, 'src/pkg/tests/x_test.py' ->
    pkg.tests.x_test, top-level 'tests/' -> tests). A path part that is not an identifier cannot be imported and is skipped."""
    out = set()
    for key in left:
        parts = key.rstrip('/').removesuffix('.py').split('/')
        if not key.endswith('/') and not key.endswith('.py') and len(parts) > 1: continue
        if len(parts) > 1 and parts[0] == 'src': parts = parts[1:]
        if parts and all(p.isidentifier() for p in parts): out.add('.'.join(parts))
    return out


def imported_left_out(blobs, left):
    """Refuse when packaged Python imports a module that was left out (a package named tests/, app/eval/, a test file ...):
    leaving it out would change what the package imports. Relative imports are resolved. Parse failures are left to the profiles."""
    names = left_modules(left)
    if not names: return
    import ast, importlib.util
    from .sdk_entry_shapes import absolute
    hits = lambda module: [n for n in names if module == n or module.startswith(n + '.')]
    for path, raw in sorted(blobs.items()):
        if not path.endswith('.py'): continue
        try: tree = ast.parse(raw.decode('utf-8'))
        except (ValueError, SyntaxError, UnicodeError, RecursionError, MemoryError): continue
        # the import functions under every local name: `from importlib import import_module as load`, `imp = __import__`
        loaders = {'__import__', 'importlib.import_module', 'import_module', 'builtins.__import__'}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in ('importlib', 'builtins') and node.level == 0:
                loaders |= {a.asname or a.name for a in node.names if a.name in ('import_module', '__import__')}
            if isinstance(node, ast.Import):
                loaders |= {'%s.%s' % (a.asname, f) for a in node.names if a.asname
                            for f in {'importlib': ('import_module',), 'builtins': ('__import__',)}.get(a.name, ())}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Name, ast.Attribute)) and ast.unparse(node.value) in loaders:
                loaders |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        for node in ast.walk(tree):
            target = (node.args[0] if isinstance(node, ast.Call) and node.args else
                      next((k.value for k in node.keywords if k.arg == 'name'), None) if isinstance(node, ast.Call) else None)
            dynamic = isinstance(target, ast.Constant) and type(target.value) is str and ast.unparse(node.func) in loaders
            if isinstance(node, ast.Import): wanted = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = absolute(path, node)
                wanted = [] if base is None else [base] + [base + '.' + a.name for a in node.names if a.name != '*']
            elif dynamic:  # __import__('pkg', fromlist=['eval']) imports pkg.eval too
                fromlist = node.args[3] if len(node.args) > 3 else next((k.value for k in node.keywords if k.arg == 'fromlist'), None)
                members = [e.value for e in fromlist.elts if isinstance(e, ast.Constant) and type(e.value) is str] if isinstance(fromlist, (ast.List, ast.Tuple)) else []
                level = node.args[4] if len(node.args) > 4 else next((k.value for k in node.keywords if k.arg == 'level'), None)
                module = '.' * min(level.value, 256) + target.value if isinstance(level, ast.Constant) and type(level.value) is int and level.value > 0 else target.value
                if module.startswith('.'):  # import_module('.eval', 'helpers'): resolved against a literal package, else against any
                    package = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == 'package'), None)
                    try: module = importlib.util.resolve_name(module, package.value) if isinstance(package, ast.Constant) and type(package.value) is str else None
                    except (ImportError, ValueError): module = None
                    if module is None:  # unresolved: any left-out module ending with the name or one of its fromlist members
                        tails = [t for t in [target.value.lstrip('.')] + ['.'.join(filter(None, (target.value.lstrip('.'), m))) for m in members] if t]
                        wanted = [n for n in names if any(('.' + n).endswith('.' + t) for t in tails)]
                if module is not None: wanted = [module] + [module + '.' + m for m in members]
            else: wanted = []
            hit = sorted({n for module in wanted for n in hits(module)})
            if hit: raise Blocked('LEFT_OUT_PACKAGE_IMPORTED: %s imports %s, which Foundry leaves out of the package as documentation, tests, '
                                  'evaluation or build output; rename that package or move what it needs into a helper module' % (path, hit[0]))


def nothing_left(read, left):
    """read(); 'empty input' becomes a refusal that says everything was set aside (a folder holding only a notebook)."""
    try: return read()
    except Blocked as exc:
        if str(exc) != 'empty input' or not left: raise
        shown = ', '.join(sorted(left)[:6]) + (', ...' if len(left) > 6 else '')
        raise Blocked('NOTHING_TO_PACKAGE: everything in the folder is documentation, tests, notebooks or other files a Python agent does '
                      'not run (%s). A Python agent folder needs pyproject.toml and its Python modules' % shown) from None


def collect(source):
    """(package blobs, {left-out name: description}). Everything else is read exactly as dependencies.inventory reads it."""
    path = Path(source)
    left = {}

    def checked(blobs, omitted=()):
        legal_notices.check_declarations(blobs, omitted)
        return blobs, dict(sorted(left.items()))

    if path.is_file() and path.suffix.lower() == '.zip':
        with zipfile.ZipFile(path) as archive:
            names = [e.filename for e in archive.infolist()]
            sizes = {e.filename: e.file_size for e in archive.infolist()}
            if len({n.casefold() for n in names}) != len(names): raise Blocked('duplicate/colliding path')  # one entry per name
            drop, set_aside = set(), set()
            for name in names:
                parts = name.rstrip('/').split('/')
                for depth in range(1, len(parts) + 1):
                    rel, is_dir = '/'.join(parts[:depth]), depth < len(parts) or name.endswith('/')
                    if excluded(rel, is_dir):
                        drop.add(name); left[rel + ('/' if is_dir else '')] = 'directory, not read' if is_dir else 'file, not read'; break
                    if aside(rel, is_dir, lambda what='python': rel + '/pyproject.toml' in names if what == 'project' else any(n.startswith(rel + '/') and n.endswith('.py') for n in names)):
                        drop.add(name); set_aside.add(rel + ('/' if is_dir else ''))
                        left[rel + ('/' if is_dir else '')] = folder_note(rel, rel + '/pyproject.toml' in names) if is_dir else (PICKLE_NOTE % sizes[name] if PICKLE.match(parts[depth - 1]) else 'not part of a Python agent, not read'); break
            for name in names:
                if name not in drop and name.lower() == '.env': raise Blocked('SECRET_FILE_IN_INPUT: .env is not read or packaged; move it out of the input folder')
            for name in sorted(drop):
                if not name.endswith('/') and ENV_EXAMPLE.match(name.rsplit('/', 1)[-1]):
                    info = archive.getinfo(name)  # sizes are checked before anything is decompressed
                    if info.file_size > ENV_EXAMPLE_MAX or info.compress_size > ENV_EXAMPLE_MAX: env_example(name, b'x' * (ENV_EXAMPLE_MAX + 1))
                    with archive.open(info) as f: env_example(name, f.read(ENV_EXAMPLE_MAX + 1))
        if not drop: return checked(inventory(path))
        inside = {d: [n for n in names if n.startswith(d) and not n.endswith('/') and not any(
                      excluded('/'.join(n.split('/')[:k]), k < len(n.split('/'))) for k in range(2, len(n.split('/')) + 1))]
                  for d in set_aside if d.endswith('/')}
        blobs, keep, noted = nothing_left(lambda: resolve(lambda keep: inventory(path, skip=drop - keep), set_aside, inside, sizes.get), left)
        settle(left, keep, noted)
        imported_left_out(blobs, left)
        return checked(blobs, drop - keep)
    if not path.is_dir(): return checked(inventory(path))
    prune, set_aside, inside, inside_dirs = [], set(), {}, {}
    def listed(folder, rel):  # the names in a folder set aside whole, without reading them; excluded folders stay out
        files, skipped = [], set()
        for root, dirs, names in os.walk(folder, followlinks=False):
            sub = Path(root).relative_to(path).as_posix() + '/'
            for d in list(dirs):
                if excluded(sub + d, True): dirs.remove(d); skipped.add(sub + d)
            for n in names:
                name = sub + n
                if excluded(name, False): skipped.add(name)
                else: files.append(name)
        inside[rel + '/'], inside_dirs[rel + '/'] = files, skipped
    def has_python(folder, what='python'):
        if what == 'project': return (folder / 'pyproject.toml').is_file()  # a separate project (a front-end server, an ingestion job)
        return any(f.endswith('.py') for _, _, fs in os.walk(folder, followlinks=False) for f in fs)
    for root, dirs, files in os.walk(path, followlinks=False):
        rel_root = Path(root).relative_to(path).as_posix()
        rel_root = '' if rel_root == '.' else rel_root + '/'
        for name in list(dirs):
            if excluded(rel_root + name, True):
                dirs.remove(name); prune.append(rel_root + name); left[rel_root + name + '/'] = 'directory, not read'
            elif aside(rel_root + name, True, lambda what='python': has_python(Path(root) / name, what)):
                dirs.remove(name); prune.append(rel_root + name); set_aside.add(rel_root + name + '/'); left[rel_root + name + '/'] = folder_note(name, has_python(Path(root) / name, 'project'))
                listed(Path(root) / name, rel_root + name)
        for name in files:
            rel = rel_root + name
            if not rel_root and name.lower() == '.env':
                raise Blocked('SECRET_FILE_IN_INPUT: .env is not read or packaged; move it out of the input folder')
            if excluded(rel, False):
                info = (Path(root) / name).lstat()
                if not stat.S_ISREG(info.st_mode): raise Blocked('symlink/nonregular file: ' + rel)
                if ENV_EXAMPLE.match(name):
                    if info.st_size > ENV_EXAMPLE_MAX: env_example(rel, b'x' * (ENV_EXAMPLE_MAX + 1))
                    with open(Path(root) / name, 'rb') as f: env_example(rel, f.read(ENV_EXAMPLE_MAX + 1))
                prune.append(rel); left[rel] = 'file, %d bytes, not read' % info.st_size if not ENV_EXAMPLE.match(name) else 'file, %d bytes' % info.st_size
            elif aside(rel, False):
                info = (Path(root) / name).lstat()
                if not stat.S_ISREG(info.st_mode): raise Blocked('symlink/nonregular file: ' + rel)
                prune.append(rel); set_aside.add(rel); left[rel] = (PICKLE_NOTE if PICKLE.match(name) else ASIDE_NOTE[False]) % info.st_size
    blobs, keep, noted = nothing_left(lambda: resolve(lambda keep: inventory(path, skip=unpruned(prune, keep, inside, inside_dirs)), set_aside,
                                                      inside, lambda name: (path / name).lstat().st_size), left)
    settle(left, keep, noted)
    imported_left_out(blobs, left)
    omitted = set(prune).union(*inside.values(), *inside_dirs.values()) - keep
    return checked(blobs, omitted)



# ---- view: canonical metadata for the profiles ----
PROJECT_EXTRA = frozenset(('description', 'readme', 'license', 'license-files', 'authors', 'maintainers', 'keywords', 'classifiers',
                           'urls', 'scripts', 'gui-scripts', 'entry-points', 'optional-dependencies', 'requires-python'))
TOP_EXTRA = frozenset(('build-system', 'tool', 'dependency-groups'))
CLAUSE = re.compile(r'^\s*(==|!=|>=|<=|>|<|~=)\s*([0-9]+(?:\.[0-9]+)*)(\.\*)?\s*$')
# A clause of a range the review lists as not pinned: PEP 440 releases with pre-, post- and dev-release parts (>=0.4b0).
LOOSE_CLAUSE = re.compile(r'^\s*(==|!=|>=|<=|>|<|~=)\s*([0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?)(\.\*)?\s*$')
REQUIREMENT = re.compile(r'^\s*([A-Za-z0-9][A-Za-z0-9_.-]*)\s*((?:\[[A-Za-z0-9_,.\s-]*\])?)\s*(.*?)\s*$')


def reviewed_versions():
    """SDK package -> the one version a profile reviews (read from the profiles, not repeated here)."""
    from . import profile, crewai_flow_profile, openai_tool_profile, tool_profile
    versions = {'langgraph': profile.VERSION, 'crewai': crewai_flow_profile.VERSION, 'openai-agents': openai_tool_profile.VERSION}
    for spec in tool_profile.TARGETS.values():
        name, _, version = spec['dependency'].partition('==')
        versions[name] = version
    return versions


def release(text):
    return tuple(int(x) for x in text.split('.'))


def contains(specifier, version):
    """True when every clause of a plain version range admits version; None when a clause is outside this small grammar."""
    v = release(version)
    for clause in specifier.split(','):
        m = CLAUSE.match(clause)
        if not m: return None
        op, raw, star = m.groups(); w = release(raw)
        pad = lambda t, n: t + (0,) * (n - len(t))
        n = max(len(v), len(w)); a, b = pad(v, n), pad(w, n)
        if star:
            if op not in ('==', '!='): return None
            match = pad(v, len(w))[:len(w)] == w  # PEP 440: the candidate is zero-padded to the prefix length
            ok = match if op == '==' else not match
        elif op == '~=':
            if len(w) < 2: return None
            ok = a >= b and v[:len(w) - 1] == w[:-1]
        else:
            ok = {'==': a == b, '!=': a != b, '>=': a >= b, '<=': a <= b, '>': a > b, '<': a < b}[op]
        if not ok: return False
    return True


def pinned(requirement, versions):
    """'langgraph>=1.2,<2' -> ('langgraph==1.2.14', note) when the range contains the reviewed version; else (unchanged, None)."""
    m = REQUIREMENT.match(requirement)
    if not m or ';' in requirement or '@' in requirement: return requirement, None
    name, extras, spec = m.groups(); key = name.lower().replace('_', '-')
    if key not in versions or not spec or spec.startswith('==') and ',' not in spec and '*' not in spec: return requirement, None
    if contains(spec, versions[key]) is not True: return requirement, None
    exact = '%s%s==%s' % (name, extras.replace(' ', ''), versions[key])
    return exact, '%s: range %s contains the reviewed version; reviewed as %s' % (name, spec, exact)


def unpinned(requirement):
    """True for a plain requirement without an exact version: `name`, `name[extra]>=1.2`, `name>=1,<2`, `name~=1.4`.
    Environment markers (;) and direct references (@) are not this form."""
    m = REQUIREMENT.match(requirement)
    if not m or ';' in requirement or '@' in requirement: return False
    spec = m.group(3)
    if not spec: return True
    clauses = [LOOSE_CLAUSE.match(c) for c in spec.split(',')]
    return all(clauses) and not (len(clauses) == 1 and clauses[0].group(1) == '==' and not clauses[0].group(3))


UNPINNED = 'not pinned: '  # prefix of the notes the review lists under their own heading


def toml_string(value):
    return json.dumps(value, ensure_ascii=False)


def project_view(raw, crew):
    """Canonical pyproject bytes and notes, or (None, []) when the file is outside what the view reads (the profile decides)."""
    try: meta = tomllib.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError, RecursionError, MemoryError): return None, []  # the profile reports it
    project = meta.get('project')
    if type(project) is not dict or not set(meta) <= {'project'} | TOP_EXTRA: return None, []
    if not {'name', 'version', 'dependencies'} <= set(project) or not set(project) <= {'name', 'version', 'dependencies'} | PROJECT_EXTRA: return None, []
    if not all(type(project[k]) is str for k in ('name', 'version')) or type(project['dependencies']) is not list: return None, []
    if not all(type(d) is str for d in project['dependencies']): return None, []
    notes = []
    extra_top = sorted(set(meta) - {'project'}); extra_project = sorted(set(project) - {'name', 'version', 'dependencies'} - ({'requires-python'} if crew else set()))
    if extra_top: notes.append('pyproject.toml tables kept but not reviewed: ' + ', '.join(extra_top))
    if extra_project: notes.append('pyproject.toml [project] fields kept but not reviewed: ' + ', '.join(extra_project))
    versions = reviewed_versions(); deps = []
    for d in project['dependencies']:
        exact, note = pinned(d, versions); deps.append(exact)
        if note: notes.append(note)
        elif unpinned(d): notes.append(UNPINNED + d)
    lines = ['[project]', 'name = ' + toml_string(project['name']), 'version = ' + toml_string(project['version'])]
    if crew and 'requires-python' in project: lines.append('requires-python = ' + toml_string(project['requires-python']))
    lines.append('dependencies = [%s]' % ', '.join(toml_string(d) for d in deps))
    view = ('\n'.join(lines) + '\n').encode('utf-8')
    return view, notes


def graph_view(raw):
    """A langgraph.json naming any one graph at ./graph.py:graph, optionally with env, reads as the reviewed form."""
    try: config = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError, RecursionError, MemoryError): return None, []
    if type(config) is not dict or not {'dependencies', 'graphs'} <= set(config) or not set(config) <= {'dependencies', 'graphs', 'env', 'python_version'}: return None, []
    graphs = config['graphs']
    if config['dependencies'] != ['.'] or type(graphs) is not dict or len(graphs) != 1 or list(graphs.values()) != ['./graph.py:graph']: return None, []
    [name] = graphs
    if type(name) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name): return None, []
    if not all(type(config.get(k, '')) is str for k in ('env', 'python_version')): return None, []
    notes = [] if name == 'agent' else ['langgraph.json graph name "%s" kept' % name]
    if 'env' in config: notes.append('langgraph.json env "%s" kept; that file is not read or packaged' % config['env'])
    if 'python_version' in config: notes.append('langgraph.json python_version "%s" kept but not reviewed' % config['python_version'])
    return b'{"dependencies":["."],"graphs":{"agent":"./graph.py:graph"}}', notes


def view(blobs):
    """(blobs the profiles judge, notes, names added only to the view). The input dict is not changed."""
    if type(blobs) is not dict or not all(type(v) is bytes for v in blobs.values()): return blobs, [], ()
    blobs, notices = legal_notices.split(blobs)
    if 'definition.json' in blobs:
        if notices: raise Blocked('B_LICENSE_FILES_UNSUPPORTED: the closed Studio B package cannot carry these notices')
        return blobs, [], ()
    from . import facilities_profile
    if facilities_profile.claims(blobs): return blobs, [], ()  # the facilities document keeps its exact seven-file boundary
    seen = dict(blobs); notes = []; added = ()
    if 'pyproject.toml' in blobs:
        new, n = project_view(blobs['pyproject.toml'], 'flow.py' in blobs)
        if new is not None and n: seen['pyproject.toml'] = new; notes += n  # only what is read differently
    if 'langgraph.json' in blobs and 'graph.py' in blobs:
        new, n = graph_view(blobs['langgraph.json'])
        if new is not None and n: seen['langgraph.json'] = new; notes += n
    return seen, notes, added


def restore(candidate, blobs, seen, added):
    """The candidate a profile made from the view, with the original bytes of every viewed file put back."""
    out = dict(candidate)
    for name in added:
        if out.get(name) != seen[name]: raise Blocked('CANDIDATE_STRUCTURE_CHANGED: %s was changed' % name)
        del out[name]
    for name in ('pyproject.toml', 'langgraph.json'):
        if name in blobs and seen.get(name) != blobs[name]:
            if out.get(name) != seen[name]: raise Blocked('CANDIDATE_STRUCTURE_CHANGED: %s was changed' % name)
            out[name] = blobs[name]
    out.update((name, raw) for name, raw in blobs.items() if legal_notices.is_notice(name))
    return out
