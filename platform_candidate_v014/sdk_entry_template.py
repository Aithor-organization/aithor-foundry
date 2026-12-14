"""The one file Foundry adds to an SDK agent folder: foundry_entry.py. One writer for the proposal and for the proof.

The file checks the input, then hands it to the entry the review named. Its text depends only on these facts:
framework, entry module and name, entry kind, whether the module sits under src/, the input keys, the limit and
whether invisible characters are refused. render() is the only place that turns facts into text.
"""
import json
from . import input_rules

CALLS = {
    ('openai-agents', 'object'): ('from agents import Runner', 'result = await Runner.run(_foundry_target, value)', 'return result.final_output'),
    ('pydantic-ai', 'object'): ('', 'result = await _foundry_target.run(value)', 'return result.output'),
    ('google-adk', 'object'): ('from google.adk.runners import InMemoryRunner\n    from google.genai import types',
                               'runner = InMemoryRunner(agent=_foundry_target, app_name="foundry")\n'
                               '    session = await runner.session_service.create_session(app_name="foundry", user_id="foundry")\n'
                               '    message = types.Content(role="user", parts=[types.Part(text=value)])\n'
                               '    reply = ""\n'
                               '    async for event in runner.run_async(user_id="foundry", session_id=session.id, new_message=message):\n'
                               '        if event.is_final_response() and event.content and event.content.parts:\n'
                               '            reply = "".join(part.text or "" for part in event.content.parts)',
                               'return reply'),
    ('crewai', 'object'): ('', 'result = await _foundry_target.kickoff_async(inputs=value)', 'return result.raw'),
    ('crewai', 'crewbase'): ('', 'result = await _foundry_target().crew().kickoff_async(inputs=value)', 'return result.raw'),
    ('crewai', 'crew_factory'): ('', 'result = await _foundry_target(value).kickoff_async()', 'return result.raw'),
    ('langgraph', 'graph_messages'): ('', 'result = await _foundry_target.ainvoke({"messages": [{"role": "user", "content": value}]}%s)',
                                      'last = result["messages"][-1]\n    return getattr(last, "content", last)'),
    ('langgraph', 'graph_keys'): ('', 'result = await _foundry_target.ainvoke(dict(value)%s)', 'return result'),
}


def text_guard(limit, invisible):
    rule = '\n' + input_rules.clause('value', 12, invisible) if invisible else ''
    return ('def foundry_input_guard(value):\n'
            '    if (type(value) is not str or len(value) > LIMIT%s):\n'
            '        raise ValueError("Foundry input contract rejected")\n'
            '    return value\n' % rule)


def keys_guard(limit, invisible):
    rule = '\n' + input_rules.clause('item', 12, invisible) if invisible else ''
    return ('def foundry_input_guard(value):\n'
            '    if type(value) is not dict or set(value) != set(KEYS):\n'
            '        raise ValueError("Foundry input contract rejected")\n'
            '    for item in value.values():\n'
            '        if (type(item) is not str or len(item) > LIMIT%s):\n'
            '            raise ValueError("Foundry input contract rejected")\n'
            '    return {key: value[key] for key in KEYS}\n' % rule.replace('\n' + ' ' * 12, '\n' + ' ' * 16))


def body(framework, kind, is_async, context=False):
    """(imports inside run, call lines, return line) of the async run(). A LangGraph graph with a context_schema gets its
    default context, as the LangGraph server passes one."""
    if kind in ('text', 'state'):
        arg = 'value' if kind == 'text' else '{"input": value}'
        if is_async: return '', 'result = await _foundry_target(%s)' % arg, 'return result'
        return 'import asyncio', 'result = await asyncio.to_thread(_foundry_target, %s)' % arg, 'return result'
    imports, call, ret = CALLS[(framework, kind)]
    if framework == 'langgraph': call %= ', context=_foundry_target.context_schema()' if context else ''
    return imports, call, ret


def output_guard(limit):
    """The entry only returns exact text when this optional contract was approved."""
    return (f'OUTPUT_LIMIT = {limit}\n\n'
            'def foundry_output_guard(value):\n'
            '    if type(value) is not str or len(value) > OUTPUT_LIMIT:\n'
            '        raise ValueError("Foundry output contract rejected")\n'
            '    return value\n')


def render(facts, limit, invisible=False, output_limit=None, max_turns=None, agent_policy=None):
    """foundry_entry.py text for these facts. facts: framework, module, name, kind, src, async, keys (a list or None)."""
    keys = facts['keys']
    guard = keys_guard(limit, invisible) if keys else text_guard(limit, invisible)
    imports, call, ret = body(facts['framework'], facts['kind'], facts['async'], facts.get('context', False))
    if max_turns is not None:
        if (facts['framework'], facts['kind']) != ('openai-agents', 'object') or type(max_turns) is not int or not 1 <= max_turns <= 10:
            raise ValueError('invalid Runner turn bound')
        call = f'result = await Runner.run(_foundry_target, value, max_turns={max_turns})'
    head = ('"""Foundry entry: checks the input, then calls %s. Generated by Foundry; every other file is unchanged."""\n'
            'import sys as _foundry_sys\n'
            'from pathlib import Path as _FoundryPath\n\n'
            '_foundry_sys.path.insert(0, str(_FoundryPath(__file__).resolve().parent%s))\n'
            'from %s import %s as _foundry_target\n\n'
            'LIMIT = %d\n' % (json.dumps(facts['module'] + ':' + facts['name']), ' / "src"' if facts['src'] else '', facts['module'], facts['name'], limit))
    if keys: head += 'KEYS = (%s)\n' % ''.join(json.dumps(k) + ', ' for k in keys)
    if output_limit is not None:
        from . import output_rules
        output_rules.describe(output_limit)
        prefix, _, expression = ret.rpartition('return ')
        ret = prefix + 'return foundry_output_guard(' + expression + ')'
        guard += '\n' + output_guard(output_limit)
    if agent_policy is not None:
        from .agent_policy import render as render_policy
        guard += render_policy(agent_policy, max_turns, output_limit is not None)
        imports, call = '', 'result = await _foundry_execute(value)'
    lines = [head, '', guard, '',
             'async def run(value):',
             '    """The reviewed way in: the input is checked before the agent sees it."""',
             '    value = foundry_input_guard(value)']
    if imports: lines.append('    ' + imports)
    lines += ['    ' + call, '    ' + ret, '', '',
              'def run_sync(value):',
              '    import asyncio',
              '    return asyncio.run(run(value))', '']
    return '\n'.join(lines)
