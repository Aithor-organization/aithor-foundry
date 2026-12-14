"""Optional limits on the OpenAI Agents entry. Applies to direct SDK dispatch, never a sandbox."""
import json
import re
from pathlib import Path

from .dependencies import Blocked, json_bytes, read_file


def require(ok):
    if not ok:
        raise Blocked('AGENT_POLICY_INVALID')


def validate(value):
    require(type(value) is dict and set(value) == {'max_output_tokens', 'max_tool_calls', 'tools', 'handoffs'})
    for key, lo, hi in [('max_output_tokens', 1, 128000), ('max_tool_calls', 0, 100)]:
        require(type(value[key]) is int and lo <= value[key] <= hi)

    def names(items, kind):
        require(type(items) is kind and len(items) <= 32)
        require(all(type(k) is str and re.fullmatch('[a-zA-Z_][a-zA-Z_0-9]{0,63}', k) for k in items))
        require(len(items) == len(set(items)))

    names(value['handoffs'], list)
    names(value['tools'], dict)
    for args in value['tools'].values():
        names(args, dict)
        require(all(type(n) is int and 1 <= n <= 10000 for n in args.values()))
    from .runtime_policy import AUTHORITY_KEYS
    for obj in (value['tools'], *value['tools'].values()):
        require(not set(obj).intersection(AUTHORITY_KEYS))
    require(len(json.dumps(value)) <= 8192)
    return json.loads(json.dumps(value, sort_keys=True))


def read(path):
    raw = read_file(Path(path).expanduser())
    require(len(raw) <= 16384)
    return validate(json_bytes(raw))


def check(admission, value):
    facts = admission.get('entry_facts', {})
    if (facts.get('framework'), facts.get('kind')) != ('openai-agents', 'object'):
        raise Blocked('AGENT_POLICY_UNSUPPORTED_PROFILE')
    policy = validate(value)
    graph = admission.get('agent_graph') or {}
    for name, args in policy['tools'].items():
        matches = [t for t in graph.get('tools', []) if t['label'] == name and t['attached']]
        require(len(matches) == 1 and set(matches[0]['params']) == set(args))
    for child in policy['handoffs']:
        require(sum(a['name'] == child for a in graph.get('agents', [])) == 1)
    return policy


def render(value, turns, output_guard):
    policy = repr(validate(value))
    options = '' if turns is None else ', max_turns=' + str(turns)
    output = 'foundry_output_guard(result.final_output)' if output_guard else 'result.final_output'
    return _CODE.replace('@POLICY@', policy).replace('@OPTIONS@', options).replace('@OUTPUT@', output)


_CODE = '''
async def _foundry_execute(value, measurements=None):
    import json
    from dataclasses import replace
    from agents import Agent, FunctionTool, Runner

    policy = @POLICY@
    used = 0
    agents, allowed, routes = {}, {}, {}

    def require(ok):
        if not ok:
            raise ValueError("Foundry agent policy rejected")

    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs))
        return obj

    def wrap(tool):
        require(type(tool) is FunctionTool)
        limits = policy["tools"][tool.name]
        schema = tool.params_json_schema
        require(schema.get("type") == "object" and set(schema["properties"]) == set(limits))
        require(all(p.get("type") == "string" for p in schema["properties"].values()))
        require(allowed.setdefault(tool.name, tool) is tool)

        async def invoke(context, raw):
            nonlocal used
            require(type(raw) is str and len(raw) <= 1048576)
            data = json.loads(raw, object_pairs_hook=unique)
            require(type(data) is dict and set(data) == set(limits))
            for key, limit in limits.items():
                text = data[key]
                require(type(text) is str and 0 < len(text) <= limit and text.strip())
                text.encode("utf-8")
            # No await between the shared budget check and reservation.
            require(used < policy["max_tool_calls"])
            used += 1
            return await tool.on_invoke_tool(context, raw)

        return replace(tool, on_invoke_tool=invoke)

    def scope(agent):
        require(type(agent) is Agent and not agent.mcp_servers)
        if id(agent) in agents:
            return agents[id(agent)]
        cap = policy["max_output_tokens"]
        require(not agent.model_settings.extra_args and not agent.model_settings.extra_body)
        current = agent.model_settings.max_tokens
        if current is not None:
            require(type(current) is int and current > 0)
            cap = min(current, cap)
        settings = replace(agent.model_settings, max_tokens=cap)
        clone = agent.clone(model_settings=settings, tools=[], handoffs=[])
        agents[id(agent)] = clone
        for tool in agent.tools:
            if type(tool) is FunctionTool and tool.name in policy["tools"]:
                clone.tools.append(wrap(tool))
        for child in agent.handoffs:
            if type(child) is Agent and child.name in policy["handoffs"]:
                require(routes.setdefault(child.name, child) is child)
                clone.handoffs.append(scope(child))
        return clone

    scoped = scope(_foundry_target)
    require(set(allowed) == set(policy["tools"]) and set(routes) == set(policy["handoffs"]))
    result = await Runner.run(scoped, value@OPTIONS@)
    if measurements is not None:
        usage = result.context_wrapper.usage
        counts = dict(requests=usage.requests, input_tokens=usage.input_tokens,
                      output_tokens=usage.output_tokens, total_tokens=usage.total_tokens)
        require(all(type(count) is int and count >= 0 for count in counts.values()))
        measurements.update(counts)
        measurements["tool_calls"] = used
    return result


async def run_measured(value):
    """One guarded run, returning the output and SDK counters separately."""
    measurements = {}
    result = await _foundry_execute(foundry_input_guard(value), measurements)
    return @OUTPUT@, measurements
'''
