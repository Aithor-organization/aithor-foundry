"""OpenAI Agents SDK: the agent graph read from the source, with only the model call sealed.

Every Agent(...) the folder builds, with its model (named, never called), tools, handoffs, guardrails and MCP servers,
and for each function tool the parameters the model fills and the file, network, SQL or code/shell calls they reach
(tool_reach). Read from the parsed source; nothing is imported, run or sent to a model. A list the code builds at run
time, a tool from outside the folder and a hosted tool are named and marked NOT_INSPECTED rather than guessed.
"""
import ast
from . import sdk_entry_shapes as shapes, tool_reach

HOSTED = {'WebSearchTool', 'FileSearchTool', 'CodeInterpreterTool', 'ImageGenerationTool', 'HostedMCPTool', 'ToolSearchTool'}
LOCAL = {'ShellTool', 'LocalShellTool', 'ApplyPatchTool', 'ComputerTool'}  # the model acts on this machine through folder code
MCP = {'MCPServerStdio', 'MCPServerSse', 'MCPServerStreamableHttp'}
LISTS = ('tools', 'handoffs', 'input_guardrails', 'output_guardrails', 'mcp_servers')
CONTEXT = ('RunContextWrapper', 'ToolContext')
AGENTS = ('Agent', 'SandboxAgent')  # SandboxAgent: the model also runs commands and edits files in a sandbox


class Graph:
    def __init__(self, modules):
        self.trees = modules
        self.mod = {shapes.module_name(p)[0]: p for p in modules}
        # every name the folder's own files could be imported as (`from utils import x` run from a subfolder), never a package
        self.tops = frozenset(part.removesuffix('.py') for p in modules for part in p.split('/'))
        self.sdk, self.sdk_mods, self.links, self.defs, self.names = {}, {}, {}, {}, {}
        self.agents, self.tools, self.lists, self.order, self.runs = {}, {}, {}, [], []
        modules = dict(sorted(modules.items()))
        for path, tree in modules.items(): self.scan_imports(path, tree)
        for path, tree in modules.items(): self.scan_defs(path, tree)
        for record in {id(r): r for r in self.tools.values()}.values():  # after every file's functions are known
            record['reaches'] = tool_reach.reach(record.pop('fn'), set(record['params']), record['path'], self.visible, self.names[record['path']], tops=self.tops)
        self.scope = {path: scopes(tree) for path, tree in modules.items()}
        for path, tree in modules.items(): self.scan_agents(path, tree)
        for path, tree in modules.items(): self.scan_mutations(path, tree, clones=False)  # a copy starts with what its base had
        for path, tree in modules.items(): self.scan_clones(path, tree)
        for path, tree in modules.items(): self.scan_mutations(path, tree, clones=True); self.scan_runs(path, tree)

    def scan_imports(self, path, tree):
        sdk, mods, links = {}, set(), {}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                where = shapes.absolute(path, node)
                if node.level == 0 and where and (where == 'agents' or where.startswith('agents.')):
                    sdk.update({a.asname or a.name: 'function_tool' if a.name == 'tool' else a.name for a in node.names})
                elif where in self.mod or (where and node.level):
                    links.update({a.asname or a.name: (where, a.name) for a in node.names})
            elif isinstance(node, ast.Import):
                mods |= {a.asname or 'agents' for a in node.names if a.name == 'agents'}
        self.sdk[path], self.sdk_mods[path], self.links[path] = sdk, mods, links
        self.names[path] = tool_reach.aliases(tree.body)

    def canon(self, path, node):
        """The SDK name a callee means ('Agent', 'handoff', 'WebSearchTool', ...), or None."""
        if isinstance(node, ast.Subscript): node = node.value  # Agent[Context](...)
        if isinstance(node, ast.Name): return self.sdk[path].get(node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in self.sdk_mods[path]: return node.attr
        return None

    def scan_defs(self, path, tree):
        self.defs[path] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.defs[path][node.name] = (path, node, self.names[path])
                for d in node.decorator_list:
                    if self.canon(path, d.func if isinstance(d, ast.Call) else d) == 'function_tool': self.add_tool(path, node, d)
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                var, value = node.targets[0].id, node.value
                if isinstance(value, (ast.List, ast.Tuple)): self.lists[(path, var)] = (path, value.elts)
                if isinstance(value, ast.Call) and self.canon(path, value.func) == 'function_tool' and value.args and isinstance(value.args[0], ast.Name):
                    fn = self.defs[path].get(value.args[0].id)
                    if fn: self.tools[(path, var)] = self.tools.get((path, fn[1].name)) or self.add_tool(path, fn[1], value, key=var)

    def add_tool(self, path, fn, decorator, key=None):
        label = fn.name
        for k in getattr(decorator, 'keywords', []):
            if k.arg == 'name_override' and isinstance(k.value, ast.Constant) and type(k.value.value) is str: label = k.value.value
        args = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
        if args and is_context(args[0].annotation, self.sdk[path], self.sdk_mods[path]): args = args[1:]
        params = [a.arg for a in args]  # module-level functions only: every parameter is the model's
        record = {'label': label, 'path': path, 'line': fn.lineno, 'params': params, 'fn': fn}
        self.tools[(path, key or fn.name)] = record
        return record

    def visible(self, path):
        """The folder's module-level functions file `path` can call by a bare name: its own and those it imports."""
        seen = dict(self.defs.get(path, {}))
        for local, (where, name) in self.links.get(path, {}).items():
            target = self.mod.get(where)
            if target and name in self.defs.get(target, {}): seen[local] = self.defs[target][name]
        return seen

    def lookup(self, path, name, table, depth=0):
        """A record named `name` in file `path`, following `from .x import name` (re-exports too) up to four files."""
        if (path, name) in table: return table[(path, name)]
        link = self.links.get(path, {}).get(name)
        if not link or depth > 3: return None
        target = self.mod.get(link[0])
        return self.lookup(target, link[1], table, depth + 1) if target else None

    def scan_agents(self, path, tree):
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or self.canon(path, node.func) not in AGENTS: continue
            var = next((t.id for parent in tree.body if isinstance(parent, ast.Assign) and parent.value is node
                        for t in parent.targets if isinstance(t, ast.Name)), None)
            top = var is not None  # only a module-level binding is found by name from elsewhere; a local one through its scope
            if var is None:
                var = next((t.id for parent in ast.walk(tree) if isinstance(parent, ast.Assign) and parent.value is node
                            for t in parent.targets if isinstance(t, ast.Name)), None)
            record = {'var': var, 'path': path, 'line': node.lineno, 'node': node, 'kw': {k.arg: k.value for k in node.keywords if k.arg},
                      'locals': self.scope[path].get(id(node), ('', {}))[1], 'sandbox': self.canon(path, node.func) == 'SandboxAgent'}
            self.agents[(path, var if top else '#%d' % node.lineno)] = record; self.order.append(record)
            record['extra'] = {f: [] for f in LISTS}

    def scan_clones(self, path, tree):
        """`writer = base.clone(tools=[...])`: the base agent's settings with the given ones replaced."""
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)): continue
            call = node.value
            if not (isinstance(call.func, ast.Attribute) and call.func.attr == 'clone' and isinstance(call.func.value, ast.Name)): continue
            local = self.scope[path].get(id(call), ('', {}))[1]
            kind, _, base = self.resolve(path, call.func.value, local)
            if kind != 'agent' or not base: continue
            given = {k.arg for k in call.keywords if k.arg}
            record = {'var': node.targets[0].id, 'path': path, 'line': node.lineno, 'node': call, 'clone_of': self.label(base), 'extra': {f: [] if f in given else list(v) for f, v in base['extra'].items()},
                      'kw': dict(base['kw'], **{k.arg: k.value for k in call.keywords if k.arg}), 'locals': local,
                      # an inherited setting is read where the base wrote it
                      'kw_from': {f: base.get('kw_from', {}).get(f, (base['path'], base['locals'])) for f in base['kw'] if f not in given}}
            if 'name' not in {k.arg for k in call.keywords}: record['kw'].pop('name', None)
            self.agents.setdefault((path, record['var'] if node in tree.body else '#%d' % node.lineno), record); self.order.append(record)

    def scan_runs(self, path, tree):
        """Where the code starts an agent: Runner.run / run_sync / run_streamed(agent, ...)."""
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ('run', 'run_sync', 'run_streamed')
                    and self.canon(path, node.func.value) == 'Runner' and (node.args or node.keywords)): continue
            target = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == 'starting_agent'), None)
            if target is None: continue
            where, local = self.scope[path].get(id(node), ('<module>', {}))
            kind, label, _ = self.resolve(path, target, local)
            self.runs.append({'function': where or '<module>', 'path': path, 'line': node.lineno, 'agent': label if kind == 'agent' else label + ' (not resolved to an Agent)'})

    def scan_mutations(self, path, tree, clones):
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ('append', 'extend', 'insert'):
                field = node.func.value
                if isinstance(field, ast.Attribute) and field.attr in LISTS and isinstance(field.value, ast.Name):
                    kind, _, agent = self.resolve(path, field.value, self.scope[path].get(id(node), ('', {}))[1])
                    agent = agent if kind == 'agent' else None
                    if agent and bool(agent.get('clone_of')) == clones:
                        items = node.args[-1:] if node.func.attr != 'extend' else node.args[0].elts if node.args and isinstance(node.args[0], (ast.List, ast.Tuple)) else node.args
                        local = self.scope[path].get(id(node), ('', {}))[1]
                        agent['extra'][field.attr] += [(path, i, local) for i in items]


    def resolve(self, path, node, local=None, depth=0):
        """One entry of an agent's list: ('agent'|'tool'|'agent_tool'|'hosted'|'local'|'mcp'|'guardrail'|'unresolved', label, record)."""
        if isinstance(node, ast.Name) and local and node.id in local:
            if local[node.id] is None or depth >= 4: return 'unresolved', node.id + ' (a parameter or a value set at run time)', None
            return self.resolve(path, local[node.id], local, depth + 1)
        if isinstance(node, ast.Name):
            for kind, table in (('agent', self.agents), ('tool', self.tools)):
                found = self.lookup(path, node.id, table)
                if found: return kind, self.label(found) if kind == 'agent' else found['label'], found
            fn = self.lookup(path, node.id, {(p, n): d for p in self.defs for n, d in self.defs[p].items()})
            if fn: return 'function', fn[1].name, None
            return 'unresolved', node.id + ' (not defined in this folder)', None
        if isinstance(node, ast.Call):
            name = self.canon(path, node.func)
            if name == 'handoff':
                target = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == 'agent'), None)
                return self.resolve(path, target, local, depth) if target is not None else ('unresolved', ast.unparse(node)[:60], None)
            if name in HOSTED or name in LOCAL or name in MCP: return ('hosted' if name in HOSTED else 'local' if name in LOCAL else 'mcp'), name, None
            if name == 'function_tool' and node.args and isinstance(node.args[0], ast.Name):
                fn = self.visible(path).get(node.args[0].id)
                if fn:
                    record = self.tools.get((fn[0], fn[1].name))
                    if record is None:  # `tools=[function_tool(save)]`: analysed like a decorated one
                        record = self.add_tool(fn[0], fn[1], node)
                        record['reaches'] = tool_reach.reach(record.pop('fn'), set(record['params']), fn[0], self.visible, self.names[fn[0]], tops=self.tops)
                    return 'tool', record['label'], record
            if name in AGENTS:  # built in place, e.g. inside the function that runs it
                built = next((r for r in self.order if r['node'] is node), None)
                if built: return 'agent', self.label(built), built
            if isinstance(node.func, ast.Attribute) and node.func.attr == 'clone':
                copy = next((r for r in self.order if r['node'] is node), None)
                if copy: return 'agent', self.label(copy), copy
            factory = self.visible(path).get(node.func.id) if isinstance(node.func, ast.Name) and depth < 4 else None
            if factory:  # `agent = build_agent()`: what the folder's function returns
                fpath, fdef, _ = factory; local = self.scope[fpath].get(id(fdef.body[0]), ('', {}))[1]
                for ret in (n for n in tool_reach.own(fdef) if isinstance(n, ast.Return) and n.value is not None):
                    found = self.resolve(fpath, ret.value, local, depth + 1)
                    if found[0] == 'agent': return found
            if isinstance(node.func, ast.Attribute) and node.func.attr == 'as_tool' and isinstance(node.func.value, ast.Name):
                kind, label, agent = self.resolve(path, node.func.value, local, depth + 1)
                if kind == 'agent': return 'agent_tool', label, agent
        return 'unresolved', ast.unparse(node)[:60], None

    def entries(self, agent, field):
        value = agent['kw'].get(field)
        path, local = agent.get('kw_from', {}).get(field, (agent['path'], agent['locals']))  # a copy reads inherited settings where the base wrote them
        def parts(node):  # `[a, b] + more_tools()`: the listed ones, then the rest as one entry
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add): return parts(node.left) + parts(node.right)
            if isinstance(node, (ast.List, ast.Tuple)): return [x for e in node.elts for x in (parts(e.value) if isinstance(e, ast.Starred) else [e])]
            if isinstance(node, ast.Name) and not (local and node.id in local) and self.lookup(path, node.id, self.lists) is not None:
                where, elts = self.lookup(path, node.id, self.lists)  # resolved in the file that defines the list
                return [(where, e, None) for e in elts]
            return [node]
        items = [] if value is None else [e if type(e) is tuple else (path, e, local) for e in parts(value)]
        return [self.resolve(p, e, l) for p, e, l in items + agent['extra'][field]]

    def label(self, agent):
        name = agent['kw'].get('name')
        return name.value if isinstance(name, ast.Constant) and type(name.value) is str else agent['var'] or 'agent at %s:%d' % (agent['path'], agent['line'])

    def model(self, agent):
        value = agent['kw'].get('model')
        if value is None: return 'SDK default model'
        return value.value if isinstance(value, ast.Constant) and type(value.value) is str else 'chosen in code: ' + ast.unparse(value)[:40]


def scopes(tree):
    """{id(node): (enclosing function name, {local name: assigned value})} for every node in a function's own body.
    A nested function sees the enclosing function's names under its own (closures)."""
    out = {}
    def visit(fn, outer):
        body = list(tool_reach.own(fn)); bound = list(tool_reach.own(fn, classes=False))  # a class body binds in the class
        a = fn.args
        params = {p.arg for p in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]}
        local = dict(outer, **dict.fromkeys(params))  # None: a parameter, which hides any outer or module-level name
        for n in bound:  # source order: the last binding of a name wins (not a control-flow analysis)
            if isinstance(n, ast.Assign): local.update({t.id: n.value for t in n.targets if isinstance(t, ast.Name)})
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None: local[n.target.id] = n.value
            elif isinstance(n, (ast.With, ast.AsyncWith)):  # `async with MCPServerStdio(...) as server`
                local.update({i.optional_vars.id: i.context_expr for i in n.items if isinstance(i.optional_vars, ast.Name)})
        for n in body: out[id(n)] = (fn.name, local)
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)): visit(n, local)
    def top(node):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)): visit(n, {})
            elif not isinstance(n, ast.Lambda): top(n)  # functions inside classes and blocks
    top(tree)
    return out


def is_context(annotation, sdk=None, sdk_mods=()):
    """The SDK-injected first parameter: RunContextWrapper[...] / ToolContext[...] (also dotted or as a string), not a value the model fills."""
    if isinstance(annotation, ast.Constant) and type(annotation.value) is str:
        try: annotation = ast.parse(annotation.value, mode='eval').body
        except SyntaxError: return False
    if isinstance(annotation, ast.Subscript): annotation = annotation.value
    if isinstance(annotation, ast.Attribute): return annotation.attr in CONTEXT
    return isinstance(annotation, ast.Name) and (sdk or {}).get(annotation.id, annotation.id) in CONTEXT  # `RunContextWrapper as RC`


def extract(modules):
    """The graph as plain data (stored in the plan, so the approval covers it)."""
    g = Graph(modules); agents, used = [], set()
    for agent in sorted(g.order, key=lambda a: (a['path'], a['line'])):
        lists = {f: g.entries(agent, f) for f in LISTS}
        used |= {id(r) for f in lists for k, _, r in lists[f] if k == 'tool' and r}
        agents.append({'name': g.label(agent), 'path': agent['path'], 'line': agent['line'], 'model': g.model(agent), 'clone_of': agent.get('clone_of'), 'sandbox': agent.get('sandbox', False),
                       **{f: [(k, label) for k, label, _ in lists[f]] for f in LISTS}})
    tools = sorted({id(r): r for r in g.tools.values()}.values(), key=lambda r: (r['path'], r['line']))
    return {'agents': agents, 'tools': [{'label': r['label'], 'path': r['path'], 'line': r['line'], 'params': r['params'], 'attached': id(r) in used,
                                         'reaches': [list(x) for x in r['reaches']]} for r in tools],
            'runs': sorted(g.runs, key=lambda r: (r['path'], r['line']))}


def lines(graph):
    """One English statement per agent, tool and uninspected part, for the impact section (Korean wording in review_ko)."""
    out = []
    if not graph['agents']: out.append('no Agent(...) call found in the source; agent graph NOT_INSPECTED')
    for a in graph['agents']:
        tools = ', '.join(label + {'agent_tool': ' (agent as tool)', 'hosted': ' (hosted)', 'local': ' (acts locally)', 'mcp': ' (MCP)'}.get(k, '')
                          for f in ('tools', 'mcp_servers') for k, label in a[f] if k in ('tool', 'agent_tool', 'hosted', 'local', 'mcp')) or 'none'
        handoffs = ', '.join(label for k, label in a['handoffs'] if k == 'agent') or 'none'
        out.append('agent %s (%s:%d%s): model call SEALED (%s); tools %s; handoffs %s; guardrails %s'
                   % (a['name'], a['path'], a['line'], ', copy of ' + a['clone_of'] if a.get('clone_of') else '', a['model'], tools, handoffs,
                      ', '.join(label for f in ('input_guardrails', 'output_guardrails') for k, label in a[f] if k == 'function') or 'none'))
        if a.get('sandbox'): out.append('SandboxAgent %s: the model also runs commands and edits files in the sandbox the code sets up; review that setup' % a['name'])
        for f in LISTS:
            for k, label in a[f]:
                if k == 'hosted': out.append('hosted tool %s on %s: runs at the model provider, NOT_INSPECTED' % (label, a['name']))
                elif k == 'local': out.append('%s on %s: the model acts on this machine through code the folder supplies; review that code' % (label, a['name']))
                elif k == 'mcp': out.append('MCP server %s on %s: its tools are listed at run time, NOT_INSPECTED' % (label, a['name']))
                elif k == 'unresolved': out.append('%s of %s built at run time or outside the folder: %s, NOT_INSPECTED' % (f, a['name'], label))
                elif k == 'function' and 'guardrails' not in f: out.append('%s of %s names the function %s, not a recognised tool or agent, NOT_INSPECTED' % (f, a['name'], label))
    for r in graph.get('runs', []):
        out.append('orchestration: %s (%s:%d) runs %s' % (r['function'], r['path'], r['line'], r['agent']))
    for t in graph['tools']:
        where = '%s (%s:%d)' % (t['label'], t['path'], t['line'])
        if not t['params']: out.append('tool %s: takes no model input' % where); continue
        reach = '; '.join('reaches %s call %s at %s:%d' % (kind, call, path, line) for kind, call, path, line in t['reaches'])
        out.append('tool %s: the model fills %s; %s%s' % (where, ', '.join(t['params']), reach or 'no file, network, SQL or code call found from them',
                                                         '' if t['attached'] else ' (not attached to an Agent in the source)'))
    return out
