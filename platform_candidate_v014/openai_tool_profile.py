"""Exact OpenAI Agents function_tool authoring profile; SDK/source never executed.

A flat string argument and string result differ from the nested-state dict tools.
The owned IR bridge normalizes only authored fixture I/O; no SDK validation claim.
"""
import ast
import copy
import difflib
import tomllib
from .dependencies import Blocked, json_bytes, pure
from . import input_rules

PROFILE='openai-agents-flat-string-tool-static-v1-candidate'
VERSION='0.23.1'
PLATFORM='OpenAI Agents SDK Python'
DEPENDENCY='openai-agents=='+VERSION
FILES=frozenset(('tool.py','pyproject.toml','fixtures.json'))
IMPORT='from agents import function_tool'
BINDING='tool = function_tool(transform, strict_mode=True, use_docstring_info=False, failure_error_function=None)'

def need(ok,code):
    if not ok:raise Blocked(code)

def shape(node):return ast.dump(node,include_attributes=False)

def guard(limit,invisible=False):
    need(type(limit) is int and 1<=limit<=10000,'INPUT_LIMIT_INVALID')
    condition='type(input) is not str or len(input) > '+str(limit)
    if invisible:condition='('+condition+'\n'+input_rules.clause('input',12, invisible)+')'
    return ('    if '+condition+':\n'
            '        raise ValueError("Foundry input contract rejected")\n')

def lower(function):
    expected=ast.parse('async def transform(input: str) -> str:\n    pass\n').body[0]
    need(type(function) is ast.AsyncFunctionDef and function.name=='transform'
         and not function.decorator_list and not function.type_comment
         and not getattr(function,'type_params',[])
         and shape(function.args)==shape(expected.args)
         and shape(function.returns)==shape(expected.returns),'OPENAI_TOOL_SIGNATURE_UNSUPPORTED')
    need(len(function.body)==1 and type(function.body[0]) is ast.Return,'OPENAI_TOOL_BODY_UNSUPPORTED')
    expression=copy.deepcopy(function.body[0].value)
    need(isinstance(expression,ast.expr),'OPENAI_TOOL_RETURN_REQUIRED')
    # Reject every free name before mapping input into the owned fixture state.
    # In particular an undeclared `state` must not become valid through lowering.
    need(all(n.id=='input' and isinstance(n.ctx,ast.Load) for n in ast.walk(expression) if isinstance(n,ast.Name)),
         'OPENAI_TOOL_FREE_NAME_UNSUPPORTED')
    class InputToState(ast.NodeTransformer):
        def visit_Name(self,node):
            return ast.copy_location(ast.Subscript(value=ast.Name(id='state',ctx=ast.Load()),slice=ast.Constant(value='input'),ctx=ast.Load()),node)
    value=InputToState().visit(expression)
    owned=ast.parse('def agent(state):\n    return {"answer": ""}\n').body[0]
    owned.body[0].value.values[0]=value;ast.fix_missing_locations(owned)
    raw=ast.unparse(owned).encode()
    try:ir=pure.lower(raw)
    except pure.Unavailable as exc:raise Blocked('OPENAI_PURE_TOOL_UNSUPPORTED: '+str(exc)) from exc
    return raw,ir

def detect(blobs):
    need(type(blobs) is dict and set(blobs)==FILES,'OPENAI_TOOL_FILES_UNSUPPORTED')
    need(all(type(v) is bytes for v in blobs.values()) and sum(map(len,blobs.values()))<=1024*1024,'TOOL_PACKAGE_BYTES_BUDGET')
    raw=blobs['tool.py'];need(len(raw)<=pure.LIMITS['source_bytes'],'SOURCE_BUDGET')
    try:project=tomllib.loads(blobs['pyproject.toml'].decode())
    except (ValueError,UnicodeError):raise Blocked('PROJECT_PARSE_FAILED') from None
    need(set(project)=={'project'} and type(project['project']) is dict and set(project['project'])=={'name','version','dependencies'},'PROJECT_FIELDS_UNSUPPORTED')
    meta=project['project']
    need(all(type(meta[k]) is str and 1<=len(meta[k])<=100 for k in ('name','version')),'PROJECT_IDENTITY_UNSUPPORTED')
    need(meta['dependencies']==[DEPENDENCY],'OPENAI_TOOL_VERSION_OR_DEPENDENCIES_UNSUPPORTED')
    try:tree=ast.parse(raw.decode())
    except (ValueError,SyntaxError,UnicodeError,RecursionError):raise Blocked('SOURCE_PARSE_FAILED') from None
    need(sum(1 for _ in ast.walk(tree))<=pure.LIMITS['ast_nodes'],'AST_BUDGET')
    need(len(tree.body)==3 and shape(tree.body[0])==shape(ast.parse(IMPORT).body[0]) and shape(tree.body[2])==shape(ast.parse(BINDING).body[0]),'OPENAI_TOOL_BINDING_UNSUPPORTED')
    function=tree.body[1];source,ir=lower(function)
    lines=raw.decode().splitlines(keepends=True)
    need(function.body[0].lineno>function.lineno and function.body[0].col_offset==4 and lines[function.body[0].lineno-1].startswith('    return '),'OPENAI_TOOL_LAYOUT_UNSUPPORTED')
    try:
        cases=pure.fixture_contract(json_bytes(blobs['fixtures.json']));review=pure.compare(source,source,cases)
    except pure.Unavailable as exc:raise Blocked('OPENAI_TOOL_FIXTURE_UNSUPPORTED: '+str(exc)) from exc
    need(review['status']=='FIXTURE_EQUIVALENT','BASELINE_ORACLE_FAILED')
    return {'profile':PROFILE,'platform':PLATFORM,'version':VERSION,'pure_source':source.decode(),'pure_ir':ir['ir'],
            'fixture_review':review,'source_imported_or_executed':False,
            'analysis':{'input_boundary':'MISSING_CALLBACK_EXACT_STRING_LENGTH_GUARD',
                        'applicable_change':'guard flat input before original string return',
                        'SDK_argument_envelope':'framework-owned JSON input field; SDK parsing/coercion/extra-key behavior NOT_RUN',
                        'fixture_bridge':'owned {input:string} maps to callback input; callback string maps to oracle {answer:string}',
                        'effects':'none in admitted expression grammar','native_sdk_execution':'NOT_RUN','runtime_allowed':False}}

def propose(blobs,limit,invisible=False):
    inserted=guard(limit,invisible);admission=detect(blobs)
    need(all(len(c['input']['input'])<=limit for c in json_bytes(blobs['fixtures.json'])),'FIXTURE_EXCEEDS_LIMIT')
    input_rules.check_fixtures(json_bytes(blobs['fixtures.json']),invisible)
    lines=blobs['tool.py'].decode().splitlines(keepends=True);function=ast.parse(blobs['tool.py']).body[1]
    lines.insert(function.body[0].lineno-1,inserted);raw=''.join(lines).encode();input_rules.parses(raw)
    candidate=dict(blobs,**{'tool.py':raw})
    diff=''.join(difflib.unified_diff(blobs['tool.py'].decode().splitlines(True),raw.decode().splitlines(True),fromfile='original/tool.py',tofile='candidate/tool.py'))
    return admission,candidate,diff

def recheck(before,after,limit,invisible=False):
    admitted,expected,_=propose(before,limit,invisible);need(after==expected,'CANDIDATE_BYTES_CHANGED')
    # Independent of propose(): the original module with only the guard added, compared whole (import, binding and all).
    wanted=ast.parse(before['tool.py'])
    wanted.body[1].body[:0]=ast.parse('async def f(input):\n'+guard(limit,invisible)).body[0].body
    input_rules.only_changed(before, after, 'tool.py')
    input_rules.parses(after['tool.py']);module=ast.parse(after['tool.py'])
    need(shape(module)==shape(wanted),'OPENAI_TOOL_MODULE_CHANGED')
    function=module.body[1];function.body=function.body[1:]
    new,_=lower(function);old=admitted['pure_source'].encode()
    need(new==old,'OPENAI_TOOL_BUSINESS_CHANGED');review=pure.compare(old,new,json_bytes(before['fixtures.json']))
    need(review['status']=='FIXTURE_EQUIVALENT','FUNCTION_LOSS')
    return input_rules.mark({'status':'PASS_STATIC_DELIVERY','profile':PROFILE,'platform':PLATFORM,'version':VERSION,
            'scope':'exact function_tool binding and flat string callback; owned IR fixture bridge, not SDK execution',
            'fixture_review':review,'input_guard':{'type':'exact string callback argument','max_chars':limit,'wiring':'callback entry before original string return'},
            'intended_behavior_change':'reject non-string or over-bound callback input; SDK envelope not verified',
            'native_sdk_execution':'NOT_RUN','os_sandbox':'NOT_RUN','clean_host':'NOT_RUN','optimization':'UNAVAILABLE: no runtime measurement','ongoing_operation':'host responsibility'},invisible)

def impact(admission):
    return {'preserved':['original string expression bytes','exact function_tool options','dependency pin','other files'],
            'changed':['flat callback input exact-string/length guard'], 'omitted':[],
            'A':'OpenAI Agents SDK tool source only; native SDK NOT_RUN',
            'B':'UNAVAILABLE: no Studio conversion', 'analysis':admission['analysis']}

def input_contract(limit):
    return {'logical_input':'input: string','max_input_chars':limit,'SDK_argument_envelope':{'input':'string'},
            'callback_output':'string','fixture_output':'answer:string wrapper in owned IR only',
            'envelope_policy':'framework-owned JSON parsing; no SDK validation or coercion claim'}

EXPORT_README='# Bounded OpenAI Agents SDK tool source\n\nThis static source package exposes one function_tool with a flat input:string\nand string return, not an Agent or Runner. The exact callback type/length guard\npreserves the original bounded expression. Authored fixtures use {input:string}\nand {answer:string} only as an owned-IR bridge, not the SDK argument/result shape.\nNo package source, SDK, provider or model was executed. strict_mode is a bound\nsource option, not proof of SDK validation or security. SDK result linking,\ninstalled checking and Studio conversion are unsupported. No approval transfers.\n'
