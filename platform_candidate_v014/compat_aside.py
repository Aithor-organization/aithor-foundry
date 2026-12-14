"""What compat.collect sets aside besides documentation and tests: the parts of an agent repository a Python agent does not
run (a web front end, infrastructure, deployment scripts, notebooks, pictures, sub-projects). They are left out unread and
listed; a picture or PDF the agent's code names is kept instead, and a reference to anything else set aside is refused.
"""
import re
from foundry.safety import MAX_FILE
from .legal_notices import is_notice
from .dependencies import Blocked

# Files a Python agent does not run and that agent repositories carry anyway (a web front end, infrastructure, scripts,
# notebooks, pictures for the README): left out wherever they are, unread, and listed. If packaged code or settings name one
# of them, leaving it out could change what the agent does, so the input is refused instead (aside_used).
ASIDE_FILES = re.compile(r'^(.*\.(ts|tsx|js|jsx|mjs|cjs|map|css|scss|sass|less|vue|svelte|html?|tf|tfvars|hcl|sh|bash|zsh|ps1|bat|cmd|'
                         r'ipynb|png|jpe?g|gif|webp|svg|ico|bmp|pdf|example|sample)|Dockerfile(\..*)?|.*\.dockerfile|'
                         r'\.(git|gcloud|docker|codespell|npm|eslint|prettier)ignore|\.(gitkeep|keep|npmrc|nvmrc)|'
                         r'\.mcp\.json|(package|tsconfig|jsconfig)(\..*)?\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml|osv-scanner\.toml|'
                         r'(README|LICENSE|LICENCE|NOTICE|CHANGELOG|CONTRIBUTING)([._-].*)?|.*\.rst)$', re.I)
# Top-level folders of that kind (a front end, infrastructure): left out whole when no Python file is inside.
ASIDE_DIRS = frozenset(('frontend', 'web', 'ui', 'client', 'terraform', 'infra', 'deployment', 'deploy', 'scripts', 'notebooks',
                        'ntbk', 'static', 'assets', 'images', 'img', 'sandbox', 'extension', '.cloudbuild', '.github', '.vscode'))
# Top-level folders that hold deployment and provisioning code, left out even with Python inside: the agent does not run
# them, and if packaged code imports one, imported_left_out refuses the input.
DEPLOY_DIRS = frozenset(('scripts', 'deployment', 'deploy', 'infra', 'terraform', 'notebooks', 'ntbk', '.github', '.cloudbuild'))
# Deployment folders inside the agent package (app/deployment/deploy.py in Google's agent starter pack): left out at any depth,
# Python inside or not; packaged code that imports one is refused by imported_left_out.
NESTED_DEPLOY_DIRS = frozenset(('deployment', 'deploy'))
# Test and evaluation code at any depth (eval/, app/eval/, src/pkg/tests/; test_x.py, x_test.py, conftest.py): pytest or an
# evaluation harness runs it, never the agent. Set aside like the folders above, so a data file the agent's code names is kept
# (sealed) and a script it names is refused; imported_left_out refuses an import of one.
TEST_DIRS = frozenset(('tests', 'test', 'eval', 'evals', 'evaluation', 'evaluations'))
TEST_FILES = re.compile(r'^(test_.*|.*_test|conftest)\.py$')
# Pickles run code when they are loaded, so they are never packaged. One no packaged file names is left out and listed (CrewAI's
# `crewai train` writes trained_agents_data.pkl and reads it when present: the exported crew runs without that training data);
# one the code names is refused by aside_used.
PICKLE = re.compile(r'.*\.(pkl|pickle|joblib)$', re.I)
PICKLE_NOTE = 'pickle file (it runs code when loaded), %d bytes, never packaged; an agent that loads it at run time runs without it'
ENV_EXAMPLE = re.compile(r'^\.env\.(example|sample|template|dist)$', re.I)
FOLDER_KINDS = (({'frontend', 'web', 'ui', 'client', 'static', 'extension'}, 'web front end'),
                ({'terraform', 'infra', 'deployment', 'deploy', '.cloudbuild', '.github'}, 'infrastructure or deployment'),
                ({'scripts'}, 'scripts'), ({'notebooks', 'ntbk'}, 'notebooks'), ({'assets', 'images', 'img'}, 'pictures and assets'),
                ({'sandbox'}, 'sandbox'), ({'.vscode'}, 'editor settings'),
                ({'tests', 'test', 'eval', 'evals', 'evaluation', 'evaluations'}, 'tests or evaluation'))


DOC_DIRS = {'doc', 'docs'}


def folder_note(name, project=False):
    """Why a whole folder is left out, in a few words: its kind, or a separate project."""
    if name in DOC_DIRS: return 'directory, not read'
    if project: return 'separate project with its own pyproject.toml, not read'
    kind = next((k for names, k in FOLDER_KINDS if name.lower() in names), 'not part of the agent')
    return kind + ' folder, not read'


ASIDE_NOTE = {False: 'not part of a Python agent, %d bytes, not read'}


def aside(rel, is_dir, has_python=None):
    """Left out because a Python agent does not use it (ASIDE_FILES / ASIDE_DIRS); has_python() is only asked for a folder."""
    parts = rel.split('/')
    if is_dir: return (len(parts) == 1 and (parts[0] in DOC_DIRS or parts[0].lower() in DEPLOY_DIRS or parts[0].lower() in ASIDE_DIRS and not has_python() or has_python('project'))
                       or len(parts) > 1 and parts[-1].lower() in NESTED_DEPLOY_DIRS or parts[-1] in TEST_DIRS)
    if is_notice(rel): return False
    return bool(ASIDE_FILES.match(parts[-1]) or PICKLE.match(parts[-1]) or TEST_FILES.match(parts[-1])) and not ENV_EXAMPLE.match(parts[-1])


# Set-aside files whose name packaged code may use as data: kept, sealed and listed instead of left out (or refused):
# pictures, PDFs, and data or text files (assets/catalog.parquet inside a folder set aside whole).
KEEP_IF_NAMED = re.compile(r'.*\.(pdf|png|jpe?g|gif|webp|ico|bmp|html?|svg|json|jsonl|ya?ml|txt|csv|md|parquet|sqlite|sql|jinja2?|j2|prompt|tmpl)$', re.I)
PICTURE = re.compile(r'.*\.(pdf|png|jpe?g|gif|webp|ico|bmp|html?|svg)$', re.I)  # checked even when named like a doc (README.png)
NAME_CHECKED = re.compile(r'^(?!(README|LICENSE|LICENCE|NOTICE|CHANGELOG|CONTRIBUTING)([._-].*)?$)(?!.*\.rst$)(?!\.).*', re.I)  # not docs or dot files


def aside_used(blobs, names, inside=None):
    """Files set aside that packaged Python or a text settings file names, also the files inside a folder set aside whole
    (inside: {folder/: [its files]}). A picture, PDF, HTML page or data file is returned to be kept (sealed, not inspected); a script,
    front-end source or anything else is refused: leaving it out could change what the agent does. A folder that is named
    is only noted (a web front end a server can serve is not what the entry runs).
    Returns (names to keep, {folder: first file naming it})."""
    keep, noted = set(), {}
    names = set(names) | {f for files in (inside or {}).values() for f in files}
    code = [(path, strings(raw)) for path, raw in sorted(blobs.items()) if path.endswith('.py')]  # string literals, not comments
    data = [(path, raw.decode('utf-8', 'replace')) for path, raw in sorted(blobs.items())
            if not is_notice(path) and re.search(r'\.(ya?ml|json|toml|txt|cfg|ini|jinja2?|j2|prompt|tmpl)$', path, re.I)]
    for name in sorted(names):
        base = name.rstrip('/').rsplit('/', 1)[-1]
        if not NAME_CHECKED.match(base) and not PICTURE.match(base) and not base.endswith('.py'): continue  # README.py is still code
        # a test file's bare name (`name == "conftest.py"`, `*/conftest.py` in a coverage omit list) is how a tool skips tests,
        # so a test file counts as named only with its folder (tests/conftest.py)
        parts = name.rstrip('/').split('/')
        token = '/'.join(parts[-2:]) if TEST_FILES.match(base) and len(parts) > 1 else base
        pattern = re.compile(r'(?<![A-Za-z0-9_.-])' + re.escape(token) + r'(?![A-Za-z0-9_-])')
        user = next((path for path, text in code if pattern.search(text)), None)
        if KEEP_IF_NAMED.match(base) and not name.endswith('/'):  # a picture or a PDF may also be named by a settings file
            user = user or next((path for path, text in data if pattern.search(text)), None)
        if not user: continue
        if name.endswith('/'): noted[name] = user
        elif KEEP_IF_NAMED.match(base): keep.add(name)
        elif PICKLE.match(base): raise Blocked('LEFT_OUT_FILE_USED: %s names %s, a pickle; loading a pickle runs code, so Foundry never packages one. '
                                       'Save that data as JSON or another text format the agent reads' % (user, name))
        else: raise Blocked('LEFT_OUT_FILE_USED: %s names %s, a file Foundry does not package (scripts, front-end source, '
                            'infrastructure); the agent may use it at run time. Remove the reference, or move what the agent needs '
                            'into a Python or text file' % (user, name))
    return keep, noted


def strings(raw):
    """The string constants of a Python file joined by newlines; the whole text when it does not parse (the profile refuses it)."""
    import ast
    try: tree = ast.parse(raw.decode('utf-8'))
    except (ValueError, SyntaxError, UnicodeError, RecursionError, MemoryError): return raw.decode('utf-8', 'replace')
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}  # docstrings describe, they do not use
    return '\n'.join(n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and type(n.value) is str and id(n) not in docs)


def settle(left, keep, noted):
    """The left-out list after aside_used: kept files leave it (a folder they were in says which were kept); a named folder
    says who names it."""
    for name in sorted(keep):
        if name in left: del left[name]
        else:
            folder = next(d for d in left if d.endswith('/') and name.startswith(d))
            left[folder] += '; kept: %s' % name
    for name, user in noted.items(): left[name] += '; named by %s' % user


def resolve(read, names, inside, size_of):
    """(blobs, keep, noted) once nothing more is kept: a kept settings file may name a further file (config.json naming
    logo.png), so the files read are searched again until the kept set stops growing. read(keep) inventories the input."""
    blobs, keep = read(set()), set()
    asset_dirs = {d: files for d, files in inside.items() if d.rstrip('/') not in DOC_DIRS}
    for _ in range(20):
        found, noted = aside_used(blobs, {n for n in names if n.rstrip('/') not in DOC_DIRS}, asset_dirs)
        for folder, files in inside.items():
            if folder.rstrip('/') in DOC_DIRS or found.intersection(files):
                found.update(name for name in files if is_notice(name))
        found |= keep
        if found == keep: return blobs, keep, noted
        kept_sizes(found, size_of)
        keep = found; blobs = read(keep)
    raise Blocked('LEFT_OUT_FILE_USED: kept files keep naming further left-out files; move what the agent reads out of the left-out folders')


def kept_sizes(keep, size_of):
    """A kept file over the per-file limit is refused by name, before inventory reads it."""
    for name in sorted(keep):
        size = size_of(name)
        if size > MAX_FILE: raise Blocked('LEFT_OUT_FILE_TOO_LARGE: the agent\'s code names %s, %d bytes; Foundry packages files up to %d bytes. '
                                          'Load it from outside the input folder at run time, or make it smaller' % (name, size, MAX_FILE))


def unpruned(skip, keep, inside, inside_dirs):
    """The skip set once kept files are read: a folder holding one is walked again, with everything else in it skipped."""
    skip = set(skip)
    for folder, files in inside.items():
        if keep & set(files):
            skip.discard(folder.rstrip('/'))
            skip |= set(files) - keep | inside_dirs.get(folder, set())
    return frozenset(skip - keep)
