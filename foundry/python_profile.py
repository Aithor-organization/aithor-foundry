"""Own static manifest adapter. Never imports external Python or claims Compiler use."""
import ast
from .safety import Blocked, digest, json_bytes, relative

PROFILE='foundry-python-manifest/1'

def inspect(blobs):
    manifest=json_bytes(blobs['foundry-agent.json'])
    if not isinstance(manifest,dict) or set(manifest)!={'profile','entrypoint','nodes','edges','tools'}:
        raise Blocked('Python manifest fields invalid; approval/evidence fields are untrusted')
    if manifest['profile']!=PROFILE:raise Blocked('unsupported Python manifest profile')
    def symbol(item):
        if not isinstance(item,dict) or set(item)!={'file','symbol'}:raise Blocked('source symbol invalid')
        name=relative(item['file']);ident=item['symbol']
        if name not in blobs or not name.endswith('.py') or not isinstance(ident,str) or not ident.isidentifier():
            raise Blocked('missing Python file or invalid symbol')
        if name not in parsed:
            try:tree=ast.parse(blobs[name].decode('utf-8'),filename=name)
            except (SyntaxError,UnicodeError,RecursionError) as exc:raise Blocked('Python parse unavailable') from exc
            if len(list(ast.walk(tree)))>50000:raise Blocked('Python AST budget exceeded')
            parsed[name]=tree
        tree=parsed[name]
        found=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==ident]
        if len(found)!=1:raise Blocked('symbol must identify one top-level function')
        node=found[0]
        return {'file':name,'symbol':ident,'line':node.lineno,'end_line':node.end_lineno,
                'source_sha256':digest(blobs[name]),'decorators_opaque':bool(node.decorator_list),
                'semantic_preservation':'not_verified'}
    parsed={};entry=symbol(manifest['entrypoint'])
    nodes=manifest['nodes'];edges=manifest['edges'];tools=manifest['tools']
    if not isinstance(nodes,list) or not 1<=len(nodes)<=100 or not isinstance(edges,list) or len(edges)>300 or not isinstance(tools,list) or len(tools)>32:
        raise Blocked('manifest graph budget invalid')
    ids=set();mapped=[]
    for node in nodes:
        if not isinstance(node,dict) or set(node)!={'id','source'} or not isinstance(node['id'],str) or not node['id'].isidentifier() or node['id'] in ids:
            raise Blocked('duplicate/invalid node')
        ids.add(node['id']);mapped.append({'id':node['id'],'source':symbol(node['source'])})
    seen=set()
    for edge in edges:
        if not isinstance(edge,list) or len(edge)!=2 or any(not isinstance(x,str) or x not in ids for x in edge):raise Blocked('dangling/invalid edge')
        if tuple(edge) in seen:raise Blocked('duplicate edge')
        seen.add(tuple(edge))
    tool_ids=set();mapped_tools=[]
    for tool in tools:
        if not isinstance(tool,dict) or set(tool)!={'id','source','effect'} or not isinstance(tool['id'],str) or not tool['id'].isidentifier() or tool['id'] in tool_ids or tool['effect'] not in ('read','write','network','unknown'):
            raise Blocked('invalid tool declaration')
        tool_ids.add(tool['id']);mapped_tools.append({'id':tool['id'],'declared_effect':tool['effect'],'effect_claim_verified':False,'source':symbol(tool['source'])})
    return {'profile':PROFILE,'entrypoint':entry,'nodes':mapped,'edges':edges,'tools':mapped_tools,
            'graph_authority':'untrusted_manifest_declaration','actual_runtime_graph_verified':False,
            'compiler_adapter':'unavailable','parser':'Foundry own Python AST static source map',
            'source_imported_or_executed':False,'execution_admission':'blocked_no_OS_sandbox',
            'transform_apply':'unavailable_no_verified_compiler','business_effects':'not_performed'}
