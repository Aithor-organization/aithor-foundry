"""Exact AST shapes only; uploaded modules are never imported or executed."""
import ast
import copy
import difflib
import io
import tokenize
import tomllib
from . import output_rules, legal_notices, tool_profile, openai_tool_profile, crewai_flow_profile, raw_profile, input_rules, sealed_profile, compat, sdk_entry_profile

TOOL_PROFILES=tool_profile.PROFILES | {openai_tool_profile.PROFILE}
SOURCE_PROFILES=TOOL_PROFILES | {crewai_flow_profile.PROFILE, raw_profile.PROFILE, sealed_profile.PROFILE, sdk_entry_profile.PROFILE}

def source_backend(blobs):
    blobs = compat.view(blobs)[0]
    if entry_claimed(blobs): return sdk_entry_profile
    if "agent.py" in blobs: return raw_profile
    if sealed(blobs): return sealed_profile
    return crewai_flow_profile if "flow.py" in blobs else tool_backend(blobs)

def tool_backend(blobs):
    try:
        metadata=tomllib.loads(blobs["pyproject.toml"].decode())
        project=metadata.get("project")
        deps=project.get("dependencies") if type(project) is dict else None
    except (KeyError,ValueError,UnicodeError,AttributeError):
        return tool_profile  # The selected parser still reports malformed input.
    if type(deps) is list and any(type(d) is str and d.startswith("openai-agents") for d in deps):
        return openai_tool_profile
    return tool_profile
from .dependencies import Blocked, canonical, digest, json_bytes, pure
from . import intake

def bounded(entry):
    """Source that Python's own parser or AST walk cannot process is refused, not a crash. Nothing was admitted by then."""
    def call(*args, **options):
        try: return entry(*args, **options)
        except (RecursionError, MemoryError): pass
        except UnicodeEncodeError: raise Blocked('SOURCE_SURROGATE_UNSUPPORTED: a string in the source or fixtures holds a lone surrogate, which is not text') from None
        raise Blocked('SOURCE_TOO_COMPLEX: the source or JSON is nested or chained too deeply to analyze')
    call.__name__, call.__doc__ = entry.__name__, entry.__doc__
    return call

def guided(entry):
    """A refusal of detect/propose carries fix guidance (intake.explain); admission itself is unchanged."""
    entry = bounded(entry)
    def call(blobs, *rest, **options):
        try: return entry(blobs, *rest, **options)
        except Blocked as exc: raise intake.explain(blobs, exc) from None
    call.__name__, call.__doc__ = entry.__name__, entry.__doc__
    return call

PROFILE = 'langgraph-python-stategraph-static-v1-candidate'
VERSION = '1.2.14'
FILES = {'graph.py', 'langgraph.json', 'pyproject.toml', 'fixtures.json'}
PREFIX = '''from typing import TypedDict
from langgraph.graph import StateGraph, START, END

class State(TypedDict):
    input: str
    answer: str

'''
SUFFIX = '''
workflow = StateGraph(State)
workflow.add_node("transform", transform)
workflow.add_edge(START, "transform")
workflow.add_edge("transform", END)
graph = workflow.compile()
'''

# Replaces the one admitted START edge (the third SUFFIX statement).
GUARD_WIRING = '''workflow.add_node("foundry_input_guard", foundry_input_guard)
workflow.add_edge(START, "foundry_input_guard")
workflow.add_edge("foundry_input_guard", "transform")'''

def fail(reason):
    raise Blocked(reason)

# Refusals of the exact pure profile after which the sealed-node profile is tried (shape and dependencies only).
SEALED_AFTER=('PROFILE_FILES_UNSUPPORTED','VERSION_OR_DEPENDENCIES_UNSUPPORTED','GRAPH_UNSUPPORTED','NODE_UNSUPPORTED',
              'PURE_PROFILE_UNSUPPORTED','STATE_OUTPUT_UNSUPPORTED','MULTILINE_OR_INLINE_GRAPH_WIRING_UNSUPPORTED','PROJECT_FIELDS_UNSUPPORTED')

def sealed(blobs):
    """The exact pure profile's refusal when it refuses this folder for its shape and the sealed profile claims it, else None."""
    if not sealed_profile.claims(blobs): return None
    try: exact(blobs)
    except Blocked as exc: return str(exc) if str(exc).split(':')[0] in SEALED_AFTER else None
    return None

def sealed_detect(blobs, why):
    """Sealed admission; when it refuses too, the exact refusal stays first and the sealed reason follows."""
    try: return sealed_profile.detect(blobs)
    except Blocked as exc: raise Blocked('%s; sealed-node profile: %s' % (why, exc)) from None

SPLITLINES_ONLY = '\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029'

def utf8_source(blobs):
    """Every profile analyzes .py files as UTF-8 text. An encoding cookie (or BOM) makes Python read other characters than
    the ones analyzed: `# coding: raw_unicode_escape` turns `\\u000a` in a comment into a real line of code. So Python's own
    reading must be plain UTF-8, before any profile looks at the source."""
    for name, raw in sorted(blobs.items()):
        if not name.endswith('.py') or type(raw) is not bytes: continue  # non-bytes values are each profile's own refusal
        try: encoding = tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
        except SyntaxError: encoding = None
        try: text = raw.decode('utf-8') if encoding == 'utf-8' else None
        except UnicodeDecodeError: text = None
        if text is None:
            fail('SOURCE_ENCODING_UNSUPPORTED: %s must be read by Python as UTF-8 without a BOM or another coding declaration' % name)
        # str.splitlines() also breaks at these; Python does not. Profiles patch by line, so the two must agree.
        if any(c in text for c in SPLITLINES_ONLY):
            fail('SOURCE_LINE_BREAK_UNSUPPORTED: %s contains a form feed, vertical tab or Unicode line/paragraph separator' % name)

def identity(project):
    """name and version travel into the JSON handoff, so a TOML date, number or list is refused before approval."""
    if not all(type(project[k]) is str and 1 <= len(project[k]) <= 100 for k in ('name', 'version')): fail('PROJECT_IDENTITY_UNSUPPORTED')

def shape(nodes):
    return ast.dump(ast.Module(body=nodes, type_ignores=[]), include_attributes=False)

def entry_claimed(blobs):
    """The refusal of the exact profiles when the SDK entry profile claims this folder after they refuse it, else None."""
    if not sdk_entry_profile.claims(blobs): return None
    try: legacy_detect(blobs)
    except Blocked as exc: return str(exc)
    return None

def entry_detect(blobs, why, entry):
    """SDK entry admission; when it refuses too, the exact refusal stays first and the SDK entry reason follows."""
    why = why.split(' — INPUT_GUIDANCE')[0]
    try: admission = sdk_entry_profile.detect(blobs, entry)
    except Blocked as exc:
        # No exact form was meant, and the SDK reading found something to start from: its reason alone is the refusal.
        # With no starting point at all, what the exact forms expect says more, so it stays first.
        if why.startswith('PROFILE_FILES_UNSUPPORTED') and 'graph.py' not in blobs and 'Found: none' not in str(exc):
            raise Blocked(str(exc)) from None
        raise Blocked('%s; SDK entry profile: %s' % (why, exc)) from None
    return dict(admission, exact_refusal=why[:300])  # shown on the review: why the stricter profile did not take it

def no_entry(entry):
    if entry is not None: fail('SDK_ENTRY_OPTION_UNSUPPORTED: --entry applies only to an SDK agent folder')

def viewed_detect(blobs, entry=None):
    utf8_source(blobs)
    why = entry_claimed(blobs)
    if why: return entry_detect(blobs, why, entry)
    no_entry(entry)
    return legacy_detect(blobs)

def legacy_detect(blobs):
    if "agent.py" in blobs: return raw_profile.detect(blobs)
    if "flow.py" in blobs: return crewai_flow_profile.detect(blobs)
    if "tool.py" in blobs: return tool_backend(blobs).detect(blobs)
    from . import facilities_profile as facilities
    if facilities.claims(blobs): return facilities.detect(blobs)
    if 'definition.json' in blobs:
        from . import studio_b
        return studio_b.detect(blobs)
    why = sealed(blobs)
    if why: return sealed_detect(blobs, why)
    return exact(blobs)

def exact(blobs):
    """The exact pure LangGraph profile: one literal transform node whose outputs the owned IR predicts."""
    if set(blobs) != FILES:
        fail('PROFILE_FILES_UNSUPPORTED: exactly graph.py, langgraph.json, pyproject.toml, fixtures.json required; no secrets or opaque files')
    config = json_bytes(blobs['langgraph.json'])
    if config != {'dependencies': ['.'], 'graphs': {'agent': './graph.py:graph'}}:
        fail('CONFIG_UNSUPPORTED: dynamic factories, environment values, extra graphs/settings require separate review')
    try:
        project = tomllib.loads(blobs['pyproject.toml'].decode('utf-8'))
    except (ValueError, UnicodeError): fail('PROJECT_PARSE_FAILED')
    if (set(project) != {'project'} or type(project['project']) is not dict or
            set(project['project']) != {'name', 'version', 'dependencies'}):
        fail('PROJECT_FIELDS_UNSUPPORTED')
    identity(project['project'])
    if project['project']['dependencies'] != ['langgraph==' + VERSION]:
        fail('VERSION_OR_DEPENDENCIES_UNSUPPORTED: requires langgraph==' + VERSION)
    raw = blobs['graph.py']
    if len(raw) > pure.LIMITS['source_bytes']: fail('SOURCE_BUDGET')
    try: tree = ast.parse(raw.decode('utf-8'))
    except (ValueError, SyntaxError, UnicodeError, RecursionError): fail('SOURCE_PARSE_FAILED')
    prefix = ast.parse(PREFIX).body
    suffix = ast.parse(SUFFIX).body
    if len(tree.body) != len(prefix) + 1 + len(suffix) or shape(tree.body[:len(prefix)]) != shape(prefix) or shape(tree.body[-len(suffix):]) != shape(suffix):
        fail('GRAPH_UNSUPPORTED: one literal node; no branches, loops, reducers, effects, checkpointers, subgraphs or dynamic construction')
    if any(node.lineno!=node.end_lineno or node.col_offset!=0 for node in tree.body[-len(suffix):]):fail('MULTILINE_OR_INLINE_GRAPH_WIRING_UNSUPPORTED')
    function = copy.deepcopy(tree.body[len(prefix)])
    if type(function) is not ast.FunctionDef or function.name != 'transform': fail('NODE_UNSUPPORTED')
    # The pure core's exact contract performs the remaining effect/shape checks.
    function.name = 'agent'
    source = ast.unparse(function).encode('utf-8')
    try:
        lowered = pure.lower(source)
        if set(lowered['ir']['fields']) != {'answer'}: fail('STATE_OUTPUT_UNSUPPORTED')
        fixtures = pure.fixture_contract(json_bytes(blobs['fixtures.json']))
        review = pure.compare(source, source, fixtures)
    except pure.Unavailable as exc: fail('PURE_PROFILE_UNSUPPORTED: ' + str(exc))
    if review['status'] != 'FIXTURE_EQUIVALENT': fail('BASELINE_ORACLE_FAILED')
    return {'profile': PROFILE, 'platform': 'LangGraph Python', 'version': VERSION, 'pure_source': source.decode(), 'pure_ir': lowered['ir'], 'fixture_review': review}

def guard(limit, invisible=False):
    if type(limit) is not int or not 1 <= limit <= 10000: fail('INPUT_LIMIT_INVALID')
    condition = f'type(state.get("input")) is not str or len(state["input"]) > {limit}'
    if invisible: condition = '(' + condition + '\n' + input_rules.clause('state["input"]', 12, invisible) + ')'
    return f'''def foundry_input_guard(state):
    if {condition}:
        raise ValueError("Foundry input contract rejected")
    return {{}}

'''

@guided
def viewed_propose(blobs, limit, invisible=False, entry=None, output_limit=None, max_turns=None, agent_policy=None):
    utf8_source(blobs)
    why = entry_claimed(blobs)
    if why:
        guard(limit, invisible); admission = entry_detect(blobs, why, entry)
        _, candidate, diff = sdk_entry_profile.propose(blobs, limit, invisible=invisible, entry=entry, output_limit=output_limit, max_turns=max_turns, agent_policy=agent_policy)
        return admission, candidate, diff
    if agent_policy is not None: fail('AGENT_POLICY_UNSUPPORTED_PROFILE')
    if max_turns is not None: fail('MAX_TURNS_UNSUPPORTED_PROFILE')
    no_entry(entry)
    if "agent.py" in blobs: return raw_profile.propose(blobs, limit, invisible=invisible)
    if "flow.py" in blobs: return crewai_flow_profile.propose(blobs, limit, invisible=invisible)
    if "tool.py" in blobs: return tool_backend(blobs).propose(blobs, limit, invisible=invisible)
    from . import facilities_profile as facilities
    # The facilities document keeps its exact existing boundary and the closed-JSON B profile has no guard to extend.
    if invisible and (facilities.claims(blobs) or 'definition.json' in blobs): fail('INPUT_RULES_UNSUPPORTED_FOR_PROFILE')
    if facilities.claims(blobs): return facilities.propose(blobs, limit)
    if 'definition.json' in blobs:
        from . import studio_b
        return studio_b.propose(blobs,limit)
    why = sealed(blobs)
    if why: sealed_detect(blobs, why); return sealed_profile.propose(blobs, limit, invisible=invisible)
    guard_source = guard(limit, invisible)  # Validate before comparing fixture lengths.
    admission = detect(blobs)
    fixtures = json_bytes(blobs['fixtures.json'])
    if any(len(c['input']['input']) > limit for c in fixtures): fail('FIXTURE_EXCEEDS_LIMIT')
    input_rules.check_fixtures(fixtures, invisible)
    # Generate from admitted AST, avoiding textual substitution in arbitrary code.
    tree = ast.parse(blobs['graph.py'])
    # Patch only the admitted single-line edge and insert our definition. Keep
    # original business bytes, copyright/license comments and formatting intact.
    lines=blobs['graph.py'].decode('utf-8').splitlines(keepends=True)
    wiring=tree.body[-len(ast.parse(SUFFIX).body):];edge=wiring[2]
    original=lines[edge.lineno-1]
    lines[edge.lineno-1]=GUARD_WIRING+original.encode('utf-8')[edge.end_col_offset:].decode('utf-8')  # AST columns are UTF-8 bytes
    lines.insert(wiring[0].lineno-1,guard_source)
    source=''.join(lines);input_rules.parses(source)
    candidate = dict(blobs); candidate['graph.py'] = source.encode('utf-8')
    return admission, candidate, ''.join(difflib.unified_diff(blobs['graph.py'].decode().splitlines(True), source.splitlines(True), fromfile='original/graph.py', tofile='candidate/graph.py'))

def viewed_recheck(before, after, limit, invisible=False, entry=None, output_limit=None, max_turns=None, agent_policy=None):
    utf8_source(before); utf8_source(after)
    why = entry_claimed(before)
    if why: entry_detect(before, why, entry); return sdk_entry_profile.recheck(before, after, limit, invisible=invisible, entry=entry, output_limit=output_limit, max_turns=max_turns, agent_policy=agent_policy)
    no_entry(entry)
    if "agent.py" in before: return raw_profile.recheck(before, after, limit, invisible=invisible)
    if "flow.py" in before: return crewai_flow_profile.recheck(before, after, limit, invisible=invisible)
    if "tool.py" in before: return tool_backend(before).recheck(before, after, limit, invisible=invisible)
    from . import facilities_profile as facilities
    if invisible and (facilities.claims(before) or 'definition.json' in before): fail('INPUT_RULES_UNSUPPORTED_FOR_PROFILE')
    if facilities.claims(before): return facilities.recheck(before, after, limit)
    if 'definition.json' in before:
        from . import studio_b
        return studio_b.recheck(before,after,limit)
    why = sealed(before)
    if why: sealed_detect(before, why); return sealed_profile.recheck(before, after, limit, invisible=invisible)
    admission, expected, diff = propose(before, limit, invisible=invisible)
    if after != expected: fail('CANDIDATE_BYTES_CHANGED')
    # Independent of propose(): the whole candidate module in order, with only the guard and its wiring added.
    original = ast.parse(before['graph.py']).body; wiring = len(original) - len(ast.parse(SUFFIX).body)
    wanted = original[:wiring] + ast.parse(guard(limit, invisible)).body + original[wiring:wiring+2] + ast.parse(GUARD_WIRING).body + original[wiring+3:]
    input_rules.only_changed(before, after, 'graph.py')
    input_rules.parses(after['graph.py'])
    if shape(ast.parse(after['graph.py']).body) != shape(wanted): fail('CANDIDATE_STRUCTURE_CHANGED')
    # Business callback bytes are generated from exactly the same admitted AST.
    old = admission['pure_source'].encode()
    function = copy.deepcopy(ast.parse(after['graph.py']).body[3]); function.name = 'agent'
    new = ast.unparse(function).encode()
    review = pure.compare(old, new, json_bytes(before['fixtures.json']))
    if review['status'] != 'FIXTURE_EQUIVALENT': fail('FUNCTION_LOSS')
    return input_rules.mark({'status': 'PASS_STATIC_DELIVERY', 'scope': 'exact AST wiring and owned-IR authored fixtures; not LangGraph SDK execution', 'fixture_review': review, 'input_guard': {'type': 'str', 'max_chars': limit, 'wiring': 'START -> guard -> transform -> END'}, 'native_sdk_execution': 'NOT_RUN', 'os_sandbox': 'NOT_RUN', 'clean_host': 'NOT_RUN', 'optimization': 'UNAVAILABLE: no runtime measurement', 'ongoing_operation': 'Studio responsibility'}, invisible)


def noted(admission, notes):
    """The view's notes travel with the admission, so the review shows what was read differently and the plan hash covers it."""
    if notes and type(admission) is dict: admission = dict(admission, input_compat=list(notes))
    return admission


@guided
def detect(blobs, entry=None):
    seen, notes, _ = compat.view(blobs)
    return noted(viewed_detect(seen, entry), notes)


def propose(blobs, limit, invisible=False, entry=None, output_limit=None, max_turns=None, agent_policy=None):
    seen, notes, added = compat.view(blobs)
    admission, candidate, diff = viewed_propose(seen, limit, invisible=invisible, entry=entry, output_limit=output_limit, max_turns=max_turns, agent_policy=agent_policy)
    if output_limit is not None and admission['profile'] != sdk_entry_profile.PROFILE:
        candidate, diff = output_rules.apply(admission, seen, candidate, output_limit)
    notice_names = sorted(name for name in blobs if legal_notices.is_notice(name))
    if notice_names:
        notes = [*notes, 'Redistribution notices preserved byte for byte: ' + ', '.join(notice_names)]
    return noted(admission, notes), compat.restore(candidate, blobs, seen, added), diff


@bounded
def recheck(before, after, limit, invisible=False, entry=None, output_limit=None, max_turns=None, agent_policy=None):
    seen, notes, added = compat.view(before)
    _, original_notices = legal_notices.split(before)
    after, candidate_notices = legal_notices.split(after)
    if candidate_notices != original_notices:
        fail('REDISTRIBUTION_NOTICE_CHANGED')
    for name in ('pyproject.toml', 'langgraph.json'):  # Foundry never changes these: the candidate holds the original bytes
        if name in before and after.get(name) != before[name]: fail('CANDIDATE_BYTES_CHANGED')
    if any(name in after for name in added): fail('CANDIDATE_BYTES_CHANGED')
    shown = dict(after, **{name: seen[name] for name in seen if name in added or (name in before and seen[name] != before[name])})
    if agent_policy is not None and not entry_claimed(seen): fail('AGENT_POLICY_UNSUPPORTED_PROFILE')
    if max_turns is not None and not entry_claimed(seen): fail('MAX_TURNS_UNSUPPORTED_PROFILE')
    if output_limit is None or entry_claimed(seen):
        return viewed_recheck(seen, shown, limit, invisible=invisible, entry=entry, output_limit=output_limit, max_turns=max_turns, agent_policy=agent_policy)
    admission, base, _ = viewed_propose(seen, limit, invisible=invisible, entry=entry)
    guarded, _ = output_rules.apply(admission, seen, base, output_limit)
    if shown != guarded: fail('CANDIDATE_BYTES_CHANGED')
    checked = viewed_recheck(seen, base, limit, invisible=invisible, entry=entry)
    return dict(checked, output_guard=output_rules.describe(output_limit))
