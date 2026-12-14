"""Strict authored CrewAI Flow source profile, separate from exact B6/B7 reuse.

No received code, vendor DSL, metadata gate or SDK executes. The reviewed gate is
reused as pinned source data. Its metadata check is not runtime authorization.
"""
import ast
import copy
import difflib
import tomllib
from foundry.review import crewai_adapter as reviewed
from .dependencies import Blocked,digest,json_bytes,pure
from . import input_rules

PROFILE='crewai-single-pure-flow-static-v1-candidate'
VERSION='1.15.30'
PLATFORM='CrewAI Flow Python'
PLAN_SCHEMA='foundry-crewai-flow-guard-plan/1'
PACKAGE_SCHEMA='foundry-independent-crewai-flow-source/1'
FILES=frozenset(('flow.py','sdk_admission.py','pyproject.toml','fixtures.json'))
GATE_PIN='3933bfb4aec921662374de4e180a639c0c3ccf1eb37cbcd4c9e6bb0fdf7d368d'
HEADER='from sdk_admission import require_runtime_metadata\nrequire_runtime_metadata()\nfrom crewai.flow.flow import Flow, start\n\n'
TEMPLATE=HEADER+'class ReviewFlow(Flow):\n    @start()\n    def render_review(self):\n        return ""\n\ndef run(payload):\n    return ReviewFlow().kickoff(inputs={"payload": payload})\n'

def need(ok,code):
    if not ok:raise Blocked(code)

def shape(node):return ast.dump(node,include_attributes=False)

def metadata_gate():
    raw=reviewed.SDK_ADMISSION.encode()
    need(digest(raw)==GATE_PIN,'CREW_REVIEWED_METADATA_GATE_CHANGED')
    return raw

def guard(limit,invisible=False):
    need(type(limit) is int and 1<=limit<=10000,'INPUT_LIMIT_INVALID')
    tail='\n'+input_rules.clause('payload["input"]',12, invisible) if invisible else ''
    return ('def _foundry_payload_guard(payload):\n'
            '    if (type(payload) is not dict or set(payload) != {"input"}\n'
            '            or type(payload["input"]) is not str or len(payload["input"]) > '+str(limit)+tail+'):\n'
            '        raise ValueError("Foundry input contract rejected")\n\n')

def lower(expression):
    need(isinstance(expression,ast.expr),'CREW_FLOW_RETURN_REQUIRED')
    marker=shape(ast.parse('self.state["payload"]["input"]',mode='eval').body)
    class PayloadToState(ast.NodeTransformer):
        def visit_Subscript(self,node):
            need(shape(node)==marker,'CREW_FLOW_STATE_PATH_UNSUPPORTED')
            return ast.copy_location(ast.Subscript(value=ast.Name(id='state',ctx=ast.Load()),slice=ast.Constant(value='input'),ctx=ast.Load()),node)
        def visit_Name(self,node):
            # Names introduced by visit_Subscript are returned, not visited again.
            raise Blocked('CREW_FLOW_FREE_NAME_UNSUPPORTED')
    value=PayloadToState().visit(copy.deepcopy(expression))
    function=ast.parse('def agent(state):\n    return {"answer": ""}\n').body[0]
    function.body[0].value.values[0]=value;ast.fix_missing_locations(function);raw=ast.unparse(function).encode()
    try:ir=pure.lower(raw)
    except pure.Unavailable as ex:raise Blocked('CREW_FLOW_PURE_EXPRESSION_UNSUPPORTED: '+str(ex)) from ex
    return raw,ir

def detect(blobs):
    need(type(blobs) is dict and set(blobs)==FILES,'CREW_FLOW_FILES_UNSUPPORTED')
    need(all(type(v) is bytes for v in blobs.values()) and sum(map(len,blobs.values()))<=1024*1024,'CREW_FLOW_BYTES_BUDGET')
    need(blobs['sdk_admission.py']==metadata_gate(),'CREW_METADATA_GATE_BYTES_CHANGED')
    raw=blobs['flow.py'];need(len(raw)<=pure.LIMITS['source_bytes'],'SOURCE_BUDGET')
    try:meta=tomllib.loads(blobs['pyproject.toml'].decode())
    except (ValueError,UnicodeError):raise Blocked('PROJECT_PARSE_FAILED') from None
    need(set(meta)=={'project'} and type(meta['project']) is dict and set(meta['project'])=={'name','version','requires-python','dependencies'},'PROJECT_FIELDS_UNSUPPORTED')
    project=meta['project']
    need(all(type(project[k]) is str and 1<=len(project[k])<=100 for k in ('name','version')),'PROJECT_IDENTITY_UNSUPPORTED')
    need(project['dependencies']==['crewai=='+VERSION] and project['requires-python']=='>=3.10,<3.14','CREW_VERSION_OR_DEPENDENCIES_UNSUPPORTED')
    try:tree=ast.parse(raw.decode())
    except (ValueError,SyntaxError,UnicodeError,RecursionError):raise Blocked('SOURCE_PARSE_FAILED') from None
    need(sum(1 for _ in ast.walk(tree))<=pure.LIMITS['ast_nodes'],'AST_BUDGET')
    need(len(tree.body)==5 and type(tree.body[3]) is ast.ClassDef and len(tree.body[3].body)==1
         and type(tree.body[3].body[0]) is ast.FunctionDef and len(tree.body[3].body[0].body)==1
         and type(tree.body[3].body[0].body[0]) is ast.Return,'CREW_FLOW_SHAPE_UNSUPPORTED')
    returned=tree.body[3].body[0].body[0];source,ir=lower(returned.value)
    skeleton=copy.deepcopy(tree);skeleton.body[3].body[0].body[0].value=ast.Constant(value='')
    need(shape(skeleton)==shape(ast.parse(TEMPLATE)),'CREW_FLOW_BINDING_UNSUPPORTED')
    lines=raw.decode().splitlines(keepends=True)
    need(returned.lineno>tree.body[3].body[0].lineno and returned.col_offset==8 and lines[returned.lineno-1].startswith('        return '),'CREW_FLOW_LAYOUT_UNSUPPORTED')
    public_return=tree.body[4].body[0]
    need(public_return.lineno>tree.body[4].lineno and public_return.col_offset==4 and lines[public_return.lineno-1].startswith('    return '),'CREW_FLOW_LAYOUT_UNSUPPORTED')
    try:cases=pure.fixture_contract(json_bytes(blobs['fixtures.json']));check=pure.compare(source,source,cases)
    except pure.Unavailable as ex:raise Blocked('CREW_FLOW_FIXTURE_UNSUPPORTED: '+str(ex)) from ex
    need(check['status']=='FIXTURE_EQUIVALENT','BASELINE_ORACLE_FAILED')
    return {'profile':PROFILE,'platform':PLATFORM,'version':VERSION,'pure_source':source.decode(),'pure_ir':ir['ir'],'fixture_review':check,'source_imported_or_executed':False,
            'analysis':{'input_boundary':'MISSING_EXACT_PAYLOAD_TYPE_KEYS_LENGTH_GUARDS','runtime_allowed':False,'native_sdk_execution':'NOT_RUN',
                        'fixture_bridge':'logical input dict maps to self.state[payload]; string return maps to answer field in owned IR',
                        'source_contract':'single start method; public run nests payload, no reserved state key flattening',
                        'not_verified':'metadata reads, SDK import/construction/state merge/callback scheduling/effects; no B6/B7 authority inherited'}}

def propose(blobs,limit,invisible=False):
    inserted=guard(limit,invisible);admitted=detect(blobs)
    need(all(len(c['input']['input'])<=limit for c in json_bytes(blobs['fixtures.json'])),'FIXTURE_EXCEEDS_LIMIT')
    input_rules.check_fixtures(json_bytes(blobs['fixtures.json']),invisible)
    tree=ast.parse(blobs['flow.py']);lines=blobs['flow.py'].decode().splitlines(keepends=True)
    # Descending source positions preserve all original business/wrapper bytes.
    lines.insert(tree.body[4].body[0].lineno-1,'    _foundry_payload_guard(payload)\n')
    lines.insert(tree.body[3].body[0].body[0].lineno-1,'        _foundry_payload_guard(self.state["payload"])\n')
    lines.insert(tree.body[3].lineno-1,inserted);after=''.join(lines).encode();input_rules.parses(after)
    candidate=dict(blobs,**{'flow.py':after})
    return admitted,candidate,''.join(difflib.unified_diff(blobs['flow.py'].decode().splitlines(True),after.decode().splitlines(True),fromfile='original/flow.py',tofile='candidate/flow.py'))

def recheck(before,after,limit,invisible=False):
    admitted,expected,_=propose(before,limit,invisible);need(after==expected,'CANDIDATE_BYTES_CHANGED')
    # Independent of propose(): the original module with only the three inserted parts, compared whole (header, gate and wrapper too).
    wanted=ast.parse(before['flow.py'])
    wanted.body[4].body[:0]=ast.parse('_foundry_payload_guard(payload)').body
    wanted.body[3].body[0].body[:0]=ast.parse('_foundry_payload_guard(self.state["payload"])').body
    wanted.body[3:3]=ast.parse(guard(limit,invisible)).body
    input_rules.only_changed(before, after, 'flow.py')
    input_rules.parses(after['flow.py']);tree=ast.parse(after['flow.py'])
    need(shape(tree)==shape(wanted),'CREW_FLOW_MODULE_CHANGED')
    new,_=lower(tree.body[4].body[0].body[1].value)
    old=admitted['pure_source'].encode();need(new==old,'CREW_FLOW_BUSINESS_CHANGED')
    check=pure.compare(old,new,json_bytes(before['fixtures.json']));need(check['status']=='FIXTURE_EQUIVALENT','FUNCTION_LOSS')
    return input_rules.mark({'status':'PASS_STATIC_DELIVERY','profile':PROFILE,'platform':PLATFORM,'version':VERSION,
            'scope':'fixed CrewAI start Flow and nested public payload; owned IR static analysis, not Flow/SDK execution',
            'fixture_review':check,'input_guard':{'type':'exact dict containing only input:string','max_chars':limit,'wiring':'public run before Flow construction and start callback before original return'},
            'intended_behavior_change':'reject malformed/extra-key/non-string/over-bound payload; SDK/module initialization effects not prevented or verified',
            'native_sdk_execution':'NOT_RUN','os_sandbox':'NOT_RUN','clean_host':'NOT_RUN','optimization':'UNAVAILABLE: no runtime measurement','ongoing_operation':'host responsibility'},invisible)

def input_contract(limit):
    return {'logical_input':'payload: exact dict with only input:string','max_input_chars':limit,'SDK_argument_envelope':{'inputs':{'payload':{'input':'string'}}},
            'callback_input':'self.state[payload][input]','callback_output':'string','fixture_output':'answer:string in owned IR only',
            'envelope_policy':'exact public source wrapper; SDK state merge/scheduling/native effects NOT_RUN'}

def impact(admitted):
    return {'preserved':['original pure return bytes','single start Flow and nested kickoff wrapper','reviewed metadata gate bytes','dependency/Python range','other files'],
            'changed':['exact payload guards in public run and start callback'], 'omitted':[],
            'A':'CrewAI Flow static source only; no SDK/runtime approval', 'B':'UNAVAILABLE: no Studio conversion', 'analysis':admitted['analysis']}

EXPORT_README='# Bounded CrewAI Flow static source\n\nOne fixed start Flow and nested payload wrapper. Public run and the callback gain\nexact payload type/key/string/length guards; original pure expression is retained.\nMetadata gate source is preserved, not executed or treated as full dependency\nadmission. Importing flow.py would query metadata and import the SDK before run;\nthe payload guards do not prevent those initialization effects. No received\nPython, SDK, metadata gate or vendor DSL was run by this static delivery.\nFixtures use an owned IR input/answer bridge, not observed Flow runtime results.\nThis is not the historical B6/B7-derived ten-file package and conveys none of\nits pins or review authority. No Agent/Task/Crew/delegation, general Flow,\nStudio integration, SDK result linkage or operating security is admitted.\n'
