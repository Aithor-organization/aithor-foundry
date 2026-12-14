"""Child side of the installed-SDK delivery check. Runs only inside the isolated SDK venv, started by sdk_delivery.py as
`<venv>/bin/python -I -B -c <these bytes>`; it imports nothing from the product. The request on stdin carries the source
bytes that the parent re-admitted from the pinned package. The result goes to the original stdout descriptor; everything
an SDK prints (CrewAI renders console panels) is moved to stderr, which the parent keeps as raw output.

The audit hook denies every network, process and file-write attempt (a diagnostic, not an OS sandbox) and records it with
its phase and calling code: `sdk_import` (importing the installed SDK, before any package byte runs) or `graph` (loading
and invoking the package's sources). The parent judges the two phases separately; nothing is permitted through.
In the graph phase socket creation itself (`socket.__new__`, audited before the OS is asked) is denied too, so an attempt
is recorded even where an OS sandbox refuses socket() first and the later bind/connect never happens. Local AF_UNIX
socket pairs stay allowed: every asyncio event loop makes one for its self-pipe, and an AF_UNIX connect is still denied.

Only when the request names a `scratch` folder (the CrewAI target, whose SDK writes a credential key, temp, storage and
lock files) are writes tolerated, and only file writes/removals/renames of absolute paths inside that private HOME/TMPDIR
whose first non-stdlib caller is installed SDK code. Every one is recorded in `scratch_writes` (distinct entries with a
count; past SCRATCH_LIMIT entries a write is denied instead); package code and any path elsewhere stay denied.
Connectionless sends (sendto/sendmsg) are denied like connect. Frameworks: `langgraph` (request without `framework`), `openai-agents`, `pydantic-ai`, `google-adk`, `crewai`.
"""
import importlib.metadata, json, os, re, sys, sysconfig, time, types, unicodedata, hashlib

DENIED = ('socket.connect', 'socket.sendto', 'socket.sendmsg', 'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.getnameinfo', 'socket.bind', 'subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.fork', 'os.remove', 'os.rename', 'os.mkdir', 'shutil.rmtree')
GRAPH_DENIED = ('socket.__new__',)  # the SDK import phase keeps the contract above (urllib3's IPv6 probe is a bind)
FILE_EVENTS = ('os.remove', 'os.rename', 'os.mkdir', 'shutil.rmtree')
AF_UNIX = 1  # Linux; asyncio's self-pipe socketpair
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
SITE = sysconfig.get_paths()['purelib']
STDLIB = sysconfig.get_paths()['stdlib']
SOCKET_MODULE = os.path.join(STDLIB, 'socket.py')
GUARD_FILES = {'openai-agents': ('tool.py',), 'pydantic-ai': ('tool.py',), 'google-adk': ('tool.py',), 'crewai': ('sdk_admission.py', 'flow.py')}
SDK_NAMES = {'langgraph': 'langgraph', 'openai-agents': 'openai-agents', 'pydantic-ai': 'pydantic-ai-slim', 'google-adk': 'google-adk', 'crewai': 'crewai'}
phase = ['sdk_import']
active_side = [None]
events = []
scratch = [None]
scratch_writes = []
scratch_index = {}  # full (phase, event, caller, by, path) -> its scratch_writes entry, whose count says how often it happened
SCRATCH_LIMIT = 1000  # distinct entries; a tolerated write beyond it is denied instead, so nothing tolerated goes unrecorded


def caller():
    try: frame = sys._getframe(2)  # 0: caller(), 1: audit(), 2: the code performing the audited operation
    except ValueError: return '<no Python frame>'
    while frame.f_back is not None and frame.f_code.co_filename == SOCKET_MODULE: frame = frame.f_back  # socket.socket() wraps the audited creation
    code = frame.f_code; path = code.co_filename
    return (os.path.relpath(path, SITE) if path.startswith(SITE + os.sep) else path) + ':' + code.co_name


def initiator():
    """File name of the first frame outside the standard library, from the audited operation outward."""
    frame = sys._getframe(3)  # 0: initiator(), 1: tolerated(), 2: audit(), 3: the code performing the audited operation
    while frame is not None and frame.f_code.co_filename.startswith(STDLIB + os.sep): frame = frame.f_back
    return frame.f_code.co_filename if frame is not None else '<no Python frame>'


def inside_scratch(path):
    # Absolute paths only: the `open` audit event carries no dir_fd, so a relative name may be relative to any descriptor.
    if type(path) not in (str, bytes) or not os.path.isabs(os.fsdecode(path)): return False
    real = os.path.realpath(os.fsdecode(path))
    return real == scratch[0] or real.startswith(scratch[0] + os.sep)


def tolerated(event, args, write):
    """The installed SDK file behind a write inside the private scratch folder (scratch targets only), else None."""
    if scratch[0] is None or not (write or event in FILE_EVENTS): return None
    # Audit arguments: os.rename (src, dst, src_dir_fd, dst_dir_fd); os.remove/shutil.rmtree (path, dir_fd); os.mkdir (path, mode, dir_fd).
    # CPython passes -1 for an os.* call without dir_fd (shutil.rmtree passes None); any real descriptor makes the target unplaceable.
    no_fd = lambda value: value is None or value == -1
    if event == 'os.rename': paths = [args[0], args[1]] if len(args) > 3 and no_fd(args[2]) and no_fd(args[3]) else [None]
    elif event in FILE_EVENTS:
        fd_at = 2 if event == 'os.mkdir' else 1
        paths = [args[0]] if len(args) <= fd_at or no_fd(args[fd_at]) else [None]
    else: paths = [args[0]]
    by = initiator()
    return os.path.relpath(by, SITE) if all(inside_scratch(p) for p in paths) and by.startswith(SITE + os.sep) else None


def audit(event, args):
    write = event == 'open' and len(args) > 2 and ((type(args[1]) is str and any(c in args[1] for c in 'wax+')) or (type(args[2]) is int and args[2] & WRITE_FLAGS))
    network_socket = event in GRAPH_DENIED and phase[0] == 'graph' and not (len(args) > 1 and args[1] == AF_UNIX)
    if event in DENIED or write or network_socket:
        record = {'phase': phase[0], 'event': 'open-for-write' if write else event, 'caller': caller()}
        if active_side[0]: record['side'] = active_side[0]
        if event in ('socket.bind', 'socket.connect', 'socket.sendto', 'socket.sendmsg') and len(args) > 1: record['address'] = repr(args[1])[:80]
        if event == 'socket.__new__' and len(args) > 1: record['family'] = repr(args[1])[:20]
        if write or event in FILE_EVENTS: record['path'] = str(args[0])[:120]
        by = tolerated(event, args, write)
        if by is not None:  # `by`: the installed SDK file that started the write; `caller` may be the stdlib helper doing it
            path = os.path.relpath(os.path.realpath(os.fsdecode(args[0])), scratch[0])
            key = (record.get('side'), record['phase'], record['event'], record['caller'], by, path)  # full identity: only the shown by/path are shortened
            if key in scratch_index: scratch_index[key]['count'] += 1; return
            if len(scratch_writes) < SCRATCH_LIMIT:
                entry = dict(record, by=by[:120], path=path[:120], count=1)
                if len(by) > 120 or len(path) > 120: entry['identity_sha256'] = hashlib.sha256(json.dumps(key).encode()).hexdigest()  # tells shortened records apart
                scratch_index[key] = entry; scratch_writes.append(entry); return
            record['reason'] = 'scratch write record limit reached'
        events.append(record)
        raise PermissionError('Foundry SDK check denies network/process/file-write (%s); diagnostic, not OS isolation' % event)


def failure(exc):
    return {'completed': False, 'error_type': type(exc).__name__, 'error': str(exc)[:300]}


def emit(result_fd, obj):
    data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
    while data: data = data[os.write(result_fd, data):]


def run_langgraph(request):
    from langgraph.graph import StateGraph, START, END  # noqa: F401 -- the SDK import phase, before any package byte runs
    from langgraph.graph.state import CompiledStateGraph
    yield
    artifacts = {}
    for side, source in request['artifacts'].items():
        active_side[0] = side
        raw = source.encode('utf-8'); module = types.ModuleType('foundry_admitted_' + side)
        record = {'source_sha256': hashlib.sha256(raw).hexdigest()}
        try:
            exec(compile(raw, '<admitted %s graph.py>' % side, 'exec'), module.__dict__)
            graph = module.graph; drawn = graph.get_graph()
            record.update(compiled_type=type(graph).__module__ + '.' + type(graph).__qualname__, is_compiled_state_graph=isinstance(graph, CompiledStateGraph),
                          nodes=sorted(drawn.nodes), edges=sorted([edge.source, edge.target] for edge in drawn.edges))
        except Exception as exc:
            record.update(load=failure(exc)); artifacts[side] = record; continue
        cases = []
        for case in request['fixtures']:
            try:
                started = time.perf_counter_ns()
                output = graph.invoke(case['input'])
                elapsed = time.perf_counter_ns() - started
                order = [name for chunk in graph.stream(case['input'], stream_mode='updates') for name in chunk]
                cases.append({'id': case['id'], 'completed': True, 'output': output, 'node_order': order, 'elapsed_ns': elapsed})
            except Exception as exc:
                cases.append(dict(failure(exc), id=case['id']))
        probes = []
        for probe in request['probes']:
            try: probes.append({'id': probe['id'], 'completed': True, 'output': graph.invoke({'input': probe['input']})})
            except Exception as exc: probes.append(dict(failure(exc), id=probe['id']))
        record.update(cases=cases, probes=probes); artifacts[side] = record
    active_side[0] = None
    yield artifacts


def type_name(obj):
    return type(obj).__module__ + '.' + type(obj).__qualname__


def run_sources(request):
    """The tool and Flow profiles: load the admitted files as modules, then call them through the SDK's own entry point."""
    import asyncio
    framework = request['framework']
    if framework == 'openai-agents':
        from agents import FunctionTool
        from agents.tool_context import ToolContext
        def structure(m):
            t = m.tool
            return {'type': type_name(t), 'is_function_tool': isinstance(t, FunctionTool), 'name': t.name, 'strict_json_schema': t.strict_json_schema,
                    'parameters': sorted(t.params_json_schema.get('properties', {})), 'required': sorted(t.params_json_schema.get('required', []))}
        def call(m, value):  # FunctionTool.on_invoke_tool: the SDK's JSON parsing, argument validation and callback invocation
            arguments = json.dumps({'input': value})
            return asyncio.run(m.tool.on_invoke_tool(ToolContext(context=None, tool_name=m.tool.name, tool_call_id='foundry-check', tool_arguments=arguments), arguments))
    elif framework == 'pydantic-ai':
        from pydantic_ai import Agent, FunctionToolset
        from pydantic_ai.models.function import FunctionModel
        from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
        def structure(m):
            return {'type': type_name(m.toolset), 'is_function_toolset': isinstance(m.toolset, FunctionToolset), 'tools': sorted(m.toolset.tools)}
        def call(m, value):  # Agent run with the SDK's local FunctionModel: one scripted tool call, no provider model
            def script(messages, info):
                if any(isinstance(p, ToolReturnPart) for message in messages for p in message.parts): return ModelResponse(parts=[TextPart('done')])
                return ModelResponse(parts=[ToolCallPart(tool_name='transform', args={'state': value}, tool_call_id='foundry-check')])
            run = Agent(FunctionModel(script), toolsets=[m.toolset]).run_sync('foundry installed-SDK check')
            returned = [p.content for message in run.all_messages() for p in message.parts if isinstance(p, ToolReturnPart)]
            if len(returned) != 1: raise RuntimeError('expected exactly one tool return, got %d' % len(returned))
            return returned[0]
    elif framework == 'google-adk':
        from google.adk.tools import FunctionTool
        def structure(m):
            return {'type': type_name(m.tool), 'is_function_tool': isinstance(m.tool, FunctionTool), 'name': m.tool.name}
        def call(m, value):  # FunctionTool.run_async: the SDK's argument mapping and callback invocation, without a model
            return asyncio.run(m.tool.run_async(args={'state': value}, tool_context=None))
    elif framework == 'crewai':
        from crewai.flow.flow import Flow
        def structure(m):
            return {'flow_subclass': isinstance(m.ReviewFlow, type) and issubclass(m.ReviewFlow, Flow), 'start_method_defined': 'render_review' in vars(m.ReviewFlow),
                    'run_callable': callable(m.run)}
        def call(m, value):  # the admitted public run(), which constructs the Flow and calls kickoff()
            return m.run(value)
    else:
        raise ValueError('unknown framework')
    yield
    flat = framework == 'openai-agents'
    shaped = lambda value: value if type(value) is dict else ({'answer': value} if type(value) is str else {'non_dict_or_string_result': repr(value)[:200]})
    artifacts = {}
    for side, files in request['artifacts'].items():
        active_side[0] = side
        main_file = GUARD_FILES[framework][-1]
        record = {'source_sha256': hashlib.sha256(files[main_file].encode('utf-8')).hexdigest(),
                  'files_sha256': {name: hashlib.sha256(text.encode('utf-8')).hexdigest() for name, text in sorted(files.items())}}
        loaded = {}
        try:
            for name in GUARD_FILES[framework]:
                module = types.ModuleType(name[:-3]); loaded[name] = module
                if name != main_file: sys.modules[name[:-3]] = module  # flow.py imports the admitted sdk_admission module by name
                exec(compile(files[name].encode('utf-8'), '<admitted %s %s>' % (side, name), 'exec'), module.__dict__)
            module = loaded[main_file]; record['structure'] = structure(module)
        except Exception as exc:
            record.update(load=failure(exc)); artifacts[side] = record; continue
        finally:
            for name in GUARD_FILES[framework][:-1]: sys.modules.pop(name[:-3], None)
        cases = []
        for case in request['fixtures']:
            try:
                value = case['input']['input'] if flat else case['input']
                started = time.perf_counter_ns()
                output = call(module, value)
                elapsed = time.perf_counter_ns() - started
                cases.append({'id': case['id'], 'completed': True, 'output': shaped(output), 'elapsed_ns': elapsed})
            except Exception as exc: cases.append(dict(failure(exc), id=case['id']))
        probes = []
        for probe in request['probes']:
            try: probes.append({'id': probe['id'], 'completed': True, 'output': shaped(call(module, probe['input'] if flat else {'input': probe['input']}))})
            except Exception as exc: probes.append(dict(failure(exc), id=probe['id']))
        record.update(cases=cases, probes=probes); artifacts[side] = record
    active_side[0] = None
    yield artifacts


def main():
    request = json.loads(sys.stdin.buffer.read())
    result_fd = os.dup(1); os.dup2(2, 1)  # SDK console output goes to stderr; only this child writes the result descriptor
    framework = request.get('framework', 'langgraph')
    normalize = lambda name: re.sub(r'[-_.]+', '-', name).lower()
    installed = {normalize(d.metadata['Name']): d.version for d in importlib.metadata.distributions()}
    stray = [p for p in sys.path if 'site-packages' in p and not p.startswith(sys.prefix)]
    runtime = {'python': sys.version.split()[0], 'implementation': sys.implementation.name, 'executable': sys.executable, 'prefix': sys.prefix, 'base_prefix': sys.base_prefix,
               'isolated_flag': sys.flags.isolated, 'no_bytecode': sys.flags.dont_write_bytecode, 'unicode_tables': unicodedata.unidata_version, 'sys_path': sys.path,
               'langgraph': installed.get('langgraph'), 'distributions': len(installed)}
    if framework != 'langgraph': runtime.update(framework=framework, sdk=SDK_NAMES.get(framework), sdk_version=installed.get(SDK_NAMES.get(framework)))
    if sys.prefix == sys.base_prefix or stray or not sys.flags.isolated or installed != request['lock'] or framework not in SDK_NAMES:
        emit(result_fd, {'schema': 'foundry-sdk-delivery-child/1', 'refused': 'CHILD_ENVIRONMENT_MISMATCH', 'runtime': runtime, 'stray_site_paths': stray,
                         'lock_difference': sorted(set(installed.items()) ^ set(request['lock'].items()))}); return 3
    if request.get('scratch') is not None: scratch[0] = os.path.realpath(request['scratch'])
    sys.addaudithook(audit)
    started = time.monotonic(); before = len(sys.modules)
    steps = run_langgraph(request) if framework == 'langgraph' else run_sources(request)
    next(steps)  # the SDK import phase, before any package byte runs
    phases = {'sdk_import': {'duration_seconds': time.monotonic() - started, 'modules_loaded': len(sys.modules) - before}}
    phase[0] = 'graph'; started = time.monotonic()
    artifacts = next(steps)
    phases['graph'] = {'duration_seconds': time.monotonic() - started, 'modules_loaded': len(sys.modules) - before - phases['sdk_import']['modules_loaded']}
    result = {'schema': 'foundry-sdk-delivery-child/1', 'runtime': runtime, 'phases': phases, 'artifacts': artifacts, 'denied_events': events, 'models': [], 'tools': []}
    if framework != 'langgraph': result.update(framework=framework, scratch_writes=scratch_writes)
    emit(result_fd, result)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
