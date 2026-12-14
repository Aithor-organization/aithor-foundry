"""Opt-in output bound for the pure callback grammars, after the existing input guard."""
import ast
import difflib

from . import input_rules, openai_tool_profile, raw_profile, tool_profile
from .dependencies import Blocked, json_bytes

ERROR = 'Foundry output contract rejected'


def describe(limit):
    if type(limit) is not int or not 1 <= limit <= 20000:
        raise Blocked('OUTPUT_LIMIT_INVALID')
    return {'max_chars_per_value': limit, 'action': 'reject'}


def selected(plan):
    if 'output_guard' not in plan:
        return None
    item = plan['output_guard']
    if type(item) is not dict or item != describe(item.get('max_chars_per_value')):
        raise Blocked('OUTPUT_GUARD_INVALID')
    return item['max_chars_per_value']


def apply(admission, before, candidate, limit):
    """Rewrite just the single admitted return. Never interpret an uploaded module."""
    describe(limit)
    profile = admission['profile']
    flat = profile == openai_tool_profile.PROFILE
    raw = profile == raw_profile.PROFILE
    if not (flat or raw or profile in tool_profile.PROFILES):
        raise Blocked('OUTPUT_GUARD_UNSUPPORTED_PROFILE')
    if any(len(text) > limit for case in json_bytes(before['fixtures.json']) for text in case['expected'].values()):
        raise Blocked('FIXTURE_REJECTED_BY_OUTPUT_GUARD')
    name = 'agent.py' if raw else 'tool.py'
    source = candidate[name].decode('utf-8')
    module = ast.parse(source)
    function = module.body[0 if raw else 1]
    ret = function.body[-1]
    lines = source.splitlines(True)
    if not isinstance(ret, ast.Return) or not lines[ret.lineno - 1].startswith('    return '):
        raise Blocked('OUTPUT_GUARD_LAYOUT_UNSUPPORTED')
    lines[ret.lineno - 1] = lines[ret.lineno - 1].replace('    return ', '    _foundry_result = ', 1)
    condition = (f'type(_foundry_result) is not str or len(_foundry_result) > {limit}' if flat else
                 f'type(_foundry_result) is not dict or any(type(v) is not str or len(v) > {limit} for v in _foundry_result.values())')
    tail = f'    if {condition}:\n        raise ValueError("{ERROR}")\n    return _foundry_result\n'
    lines.insert(ret.end_lineno, '\n' + tail)
    changed = ''.join(lines)
    input_rules.parses(changed)
    # Verify the whole module including binding, indentation and the unchanged expression.
    assignment = ast.parse('_foundry_result = None').body[0]
    assignment.value = ret.value
    function.body[-1:] = [assignment, *ast.parse('def check():\n' + tail).body[0].body]
    if ast.dump(module) != ast.dump(ast.parse(changed)):
        raise Blocked('OUTPUT_GUARD_LAYOUT_UNSUPPORTED')
    diff = ''.join(difflib.unified_diff(before[name].decode().splitlines(True), changed.splitlines(True),
                                        fromfile='original/' + name, tofile='candidate/' + name))
    return dict(candidate, **{name: changed.encode()}), diff
