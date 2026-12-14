"""Closed JSON producer profile; no agent Python, tools, inherited approvals or I/O.

The optional consumer core is separately reviewed product code, read-only and
hash-pinned. No installation means unavailable, never a fabricated conformance.
"""
import difflib,importlib.util,json,os,sys,types,time
from pathlib import Path
from .dependencies import Blocked,canonical,digest,json_bytes,read_file,no_link,tree_digest
product_canonical=canonical
def canonical(value):
    """Studio B canonical UTF-8: sorted compact JSON, no trailing newline."""
    return json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode('utf-8')

PROFILE='foundry-closed-string-expression/v1'
VERSION='0.15-b-candidate'
FILES={'definition.json','fixtures.json','agent.json'}
PINS={'declarative_workflow.py':'796d9d03f2aebf524d0500d4f09dae5ff770021a0a286b8536d8d4963b8c93f9','declarative_expressions.py':'83e3598c49d8edd4dd97bb2ccb37677562cf0955c5e0496e329ffa521e7b0c21'}

def fail(reason):raise Blocked('B_'+reason)
def core():
    directory=os.environ.get('FOUNDRY_STUDIO_B_CORE_DIRECTORY')
    if not directory:fail('CORE_UNAVAILABLE: explicit reviewed read-only consumer core required')
    path=Path(directory);no_link(path)
    sources={name:read_file(path/name) for name in PINS}
    for name,hashed in PINS.items():
        if digest(sources[name])!=hashed:fail('CORE_PIN_CHANGED')
    namespace='_foundry_reviewed_studio_b'
    if namespace not in sys.modules:
        package=types.ModuleType(namespace);package.__path__=[];sys.modules[namespace]=package
        for name in PINS:
            qualified=namespace+'.'+name[:-3];module=types.ModuleType(qualified);module.__package__=namespace;sys.modules[qualified]=module
            # Execute only captured, reviewed product core bytes after exact pin.
            exec(compile(sources[name],str(path/name),'exec'),module.__dict__)
    return sys.modules[namespace+'.declarative_workflow']

def validate(definition):
    if type(definition) is not dict or set(definition)!={'version','inputs','steps','outputStep'} or type(definition['version']) is not int or definition['version']!=1:fail('DEFINITION_FIELDS')
    if definition['inputs']!=[{'name':'input','type':'string','required':True}]:fail('INPUT_CONTRACT_UNSUPPORTED')
    if type(definition['steps']) is not list or len(definition['steps'])!=1:fail('CONTROL_UNSUPPORTED')
    step=definition['steps'][0]
    if type(step) is not dict or set(step)!={'id','kind','dependsOn','config','title'} or step['id']!='transform' or step['title']!='transform' or step['kind']!='compute' or step['dependsOn']!=[] or definition['outputStep']!='transform' or type(step['config']) is not dict or set(step['config'])!={'expression'}:fail('STEP_UNSUPPORTED')
    count=0
    def visit(node,depth=1):
        nonlocal count
        count+=1
        if count>64 or depth>8 or type(node) is not dict:fail('EXPRESSION_BUDGET_OR_SHAPE')
        op=node.get('op')
        if op=='literal':
            if set(node)!={'op','value'} or type(node['value']) is not str or len(node['value'])>256:fail('LITERAL_UNSUPPORTED')
        elif op=='path':
            if node!={'op':'path','path':'input.input'}:fail('PATH_UNSUPPORTED')
        elif op=='concat':
            if set(node)!={'op','args'} or type(node['args']) is not list or not 1<=len(node['args'])<=8:fail('CONCAT_UNSUPPORTED')
            for child in node['args']:visit(child,depth+1)
        else:fail('OPERATOR_UNSUPPORTED: '+str(op)+'; upper/lower, length guard, coercion and ambient paths are unsupported')
    visit(step['config']['expression'])
    return definition

def run(definition,value):
    """Independent narrow reference; exact declared input and resource errors."""
    validate(definition)
    if type(value) is not dict:raise ValueError('declarative_workflow:inputs_must_be_object')
    if set(value)-{'input'}:raise ValueError('declarative_workflow:undeclared_runtime_input')
    if 'input' not in value:raise ValueError('declarative_workflow:required_input:input')
    if type(value['input']) is not str:raise ValueError('declarative_workflow:input_type:input')
    if len(value['input'])>65536:raise ValueError('declarative_workflow:string_limit')
    def ev(node):
        op=node['op']
        result=node['value'] if op=='literal' else value['input'] if op=='path' else ''.join(ev(c) for c in node['args'])
        if len(result)>65536:raise ValueError('declarative_expression:string_output_limit')
        return result
    output={'value':ev(definition['steps'][0]['config']['expression'])}
    # Consumer exposes a canonical JSON content string in addition to output.
    # Its existing native string budget also applies to that wrapper.
    if len(canonical(output).decode('utf-8'))>65536:raise ValueError('declarative_workflow:string_limit')
    return output

def required_cases(definition):
    good=['','hello','한글','Straße','e\u0301','😀','x'*1000]
    rows=[{'id':'normal-'+str(i),'input':{'input':s},'expected':run(definition,{'input':s})} for i,s in enumerate(good)]
    for name,value in [('missing',{}),('number',{'input':1}),('null',{'input':None}),('bool',{'input':True}),('extra',{'input':'x','other':'x'}),('not-object',[]),('runtime-limit',{'input':'x'*65537})]:
        try:run(definition,value)
        except ValueError as exc:rows.append({'id':name,'input':value,'error':str(exc)})
    # Probe near native resource boundary without pretending a 1000-char guard.
    for size in (65533,65534,65536):
        value={'input':'x'*size}
        try:rows.append({'id':'boundary-'+str(size),'input':value,'expected':run(definition,value)})
        except ValueError as exc:rows.append({'id':'boundary-'+str(size),'input':value,'error':str(exc)})
    return rows

def conformance(definition,cases):
    consumer=core();target=consumer.validate_definition(definition)
    if target!=definition:fail('CONSUMER_NORMALIZATION_CHANGED')
    results=[];started=time.monotonic()
    for row in cases:
        expected={k:row[k] for k in ('expected','error') if k in row}
        def observe(call):
            try:return {'expected':call()}
            except ValueError as exc:return {'error':str(exc)}
        reference=observe(lambda:run(definition,row['input']))
        actual=observe(lambda:consumer.execute_definition(target,row['input'])['final_report']['output'])
        if reference!=expected or actual!=expected:fail('SEMANTIC_OR_REJECTION_LOSS: '+row['id'])
        results.append({'id':row['id'],'outcome':'rejected' if 'error' in actual else 'completed','result_sha256':digest(canonical(actual))})
    return {'status':'PASS_PINNED_CONSUMER_CORE_FIXTURES','scope':'read-only Studio definition/expression core; not Studio UI/import/graph guards or business quality','consumer_pins':PINS,'cases':results,'duration_seconds':time.monotonic()-started,'python_agent_execution':False,'Studio_import':'NOT_RUN'}

def detect(blobs):
    if set(blobs)!=FILES:fail('PROFILE_FILES_UNSUPPORTED')
    metadata=json_bytes(blobs['agent.json'])
    if metadata!={'profile':PROFILE,'version':'1.0.0'}:fail('METADATA_UNSUPPORTED')
    definition=validate(json_bytes(blobs['definition.json']));cases=json_bytes(blobs['fixtures.json'])
    if cases!=required_cases(definition):fail('FIXTURES_REQUIRED: normal Unicode, missing/type/extra and native budget rejection exact cases required')
    return {'profile':PROFILE,'platform':'closed JSON string expressions','version':'1','definition':definition,'fixture_review':{'status':'REFERENCE_FIXTURES_CHECKED'},'cases':cases}

def impact():return {'preserved':['literal/path/string concat, typed input, exact output value and native resource rejection'], 'changed':['canonical JSON formatting and explicit module/edge mapping only; no function/guard change'], 'behavior_changes':[], 'unsupported':['upper/lower/casefold substitution','new length guard','coercion','optional inputs','extra state','nested/ambient paths','tools/models/code','inherited approval'], 'A':'UNSUPPORTED for this closed JSON B profile', 'B':'candidate preview package; independent consumer approval required; Studio UI import NOT_RUN'}
def propose(blobs,limit):
    admitted=detect(blobs);candidate={name:canonical(json_bytes(raw)) for name,raw in blobs.items()}
    diff=''.join(''.join(difflib.unified_diff(blobs[name].decode().splitlines(True),candidate[name].decode().splitlines(True),fromfile='original/'+name,tofile='candidate/'+name)) for name in sorted(blobs))
    return admitted,candidate,diff
def recheck(before,after,limit):
    admitted,expected,_=propose(before,limit)
    if after!=expected:fail('CANDIDATE_BYTES_CHANGED')
    evidence=conformance(admitted['definition'],admitted['cases'])
    return {'status':'PASS_STATIC_DELIVERY','scope':'closed JSON reference and actual pinned consumer DSL fixture/rejection agreement; consumer UI NOT_RUN','B_conformance':evidence,'native_sdk_execution':'NOT_RUN','os_sandbox':'NOT_RUN','clean_host':'NOT_RUN'}

def package(before,expected,row,report,revision):
    admitted=detect(before);definition=admitted['definition'];definition_hash=digest(canonical(definition))
    nodes=[{'id':name,'type':name if name!='transform' else 'state_graph_node','config':({'operation':'declarative_workflow','definition':definition} if name=='transform' else {})} for name in ('trigger','input_guard','transform','output_guard','audit_logger')]
    mapping={'schema':'foundry-studio-module-map/v1','snapshot_schema':'aithor-system-snapshot/v1','definition_version':1,'definition_sha256':definition_hash,'consumer_pins':PINS,'nodes':nodes,'edges':[{'from':a,'to':b} for a,b in zip([n['id'] for n in nodes],[n['id'] for n in nodes][1:])],'input':{'input':'required string; no coercion; extra fields rejected'},'output':{'from':'steps.transform.value','to':'output.value'},'guard_config':'existing consumer guards, not a translated length guard; graph integration still NOT_RUN','approval_transferred':False,'mapping_is_snapshot_import':'NO: consumer adapter must construct/validate fresh scoped draft'}
    receipt={'schema':'foundry-b-provenance/v1','producer_version':VERSION,'producer_revision':revision,'source_tree_sha256':tree_digest(before),'candidate_tree_sha256':tree_digest(expected),'plan_sha256':row['plan_hash'],'verification_sha256':row['report_hash'],'approval_authority':'producer session only; never consumer authorization','consumer_import':'NOT_RUN','rollback':'quarantine owned candidate only; exported copy retained','evaluation_record':{'input_task':'closed JSON authored string fixtures','success_criteria':'exact output and exact error-class/message agreement on mandatory fixtures','model':None,'config':{'hash':definition_hash,'artifact_revision':row['plan_hash']},'tools':[],'code_agent_version':'1.0.0','result':{'artifact_refs':['evidence/verification.json'],'sha256':row['report_hash']},'time':{'actual_duration_seconds':report['delivery_duration_seconds'],'scope':'Foundry reference and pinned Studio DSL core fixture checks','human_edit_time':'NOT_MEASURED'},'cost':'NOT_MEASURED','source':{'platform':PROFILE,'execution_id':report['verification_id'],'revision':tree_digest(before)},'actual_vs_simulation':'authored inputs executed through pinned DSL core; graph/UI not run','verification_level':'AUTHORED_PINNED_CONSUMER_DSL_CORE','provenance':{'production_user_environment':'NOT_RUN','approval_transferred':False}}}
    files={'source/definition.json':expected['definition.json'],'mapping.json':canonical(mapping),'evidence/verification.json':product_canonical(report),'receipt.json':canonical(receipt),'fixtures.json':expected['fixtures.json']}
    manifest={'schema':'foundry-studio-b-envelope/v1','version':VERSION,'mode':'B','files':{name:{'sha256':digest(raw),'bytes':len(raw)} for name,raw in files.items()},'producer_revision':revision,'source_tree_sha256':tree_digest(before),'candidate_tree_sha256':tree_digest(expected),'limitations':impact(),'consumer_import':'NOT_RUN'}
    envelope={'manifest':manifest,'sha256':digest(canonical(manifest))};files['manifest.json']=canonical(envelope)
    return files,envelope['sha256']

def verify_package(blobs):
    if set(blobs)!={'manifest.json','source/definition.json','mapping.json','evidence/verification.json','receipt.json','fixtures.json'} or sum(map(len,blobs.values()))>2*1024*1024:fail('PACKAGE_FILES_OR_BUDGET')
    envelope=json_bytes(blobs['manifest.json']);manifest=envelope.get('manifest',{})
    if set(envelope)!={'manifest','sha256'} or manifest.get('schema')!='foundry-studio-b-envelope/v1' or digest(canonical(manifest))!=envelope['sha256']:fail('MANIFEST_CHANGED')
    if manifest['files']!={name:{'sha256':digest(raw),'bytes':len(raw)} for name,raw in blobs.items() if name!='manifest.json'}:fail('FILE_BINDING_CHANGED')
    definition=validate(json_bytes(blobs['source/definition.json']));cases=json_bytes(blobs['fixtures.json'])
    if cases!=required_cases(definition):fail('FIXTURES_CHANGED')
    mapping=json_bytes(blobs['mapping.json']);receipt=json_bytes(blobs['receipt.json']);evidence=json_bytes(blobs['evidence/verification.json'])
    ids=['trigger','input_guard','transform','output_guard','audit_logger']
    nodes=[{'id':name,'type':name if name!='transform' else 'state_graph_node','config':({'operation':'declarative_workflow','definition':definition} if name=='transform' else {})} for name in ids]
    if set(mapping)!={'schema','snapshot_schema','definition_version','definition_sha256','consumer_pins','nodes','edges','input','output','guard_config','approval_transferred','mapping_is_snapshot_import'} or mapping['schema']!='foundry-studio-module-map/v1' or mapping['snapshot_schema']!='aithor-system-snapshot/v1' or mapping['definition_version']!=1 or mapping['consumer_pins']!=PINS or mapping['nodes']!=nodes or mapping['edges']!=[{'from':a,'to':z} for a,z in zip(ids,ids[1:])] or mapping['input']!={'input':'required string; no coercion; extra fields rejected'} or mapping['output']!={'from':'steps.transform.value','to':'output.value'}:fail('MODULE_MAPPING_UNSUPPORTED')
    if set(receipt)!={'schema','producer_version','producer_revision','source_tree_sha256','candidate_tree_sha256','plan_sha256','verification_sha256','approval_authority','consumer_import','rollback','evaluation_record'} or receipt['schema']!='foundry-b-provenance/v1' or receipt['producer_version']!=VERSION or receipt['approval_authority']!='producer session only; never consumer authorization':fail('RECEIPT_FIELDS_OR_AUTHORITY')
    if mapping['definition_sha256']!=digest(canonical(definition)) or mapping['nodes'][2]['config']['definition']!=definition or receipt['verification_sha256']!=digest(blobs['evidence/verification.json']) or receipt['producer_revision']!=manifest['producer_revision'] or receipt['source_tree_sha256']!=manifest['source_tree_sha256'] or receipt['candidate_tree_sha256']!=manifest['candidate_tree_sha256'] or receipt['consumer_import']!='NOT_RUN' or mapping['approval_transferred'] is not False:fail('PROVENANCE_OR_MAPPING_CHANGED')
    # Evidence is reference-only: perform fresh conformance, never trust a PASS field.
    return conformance(definition,cases)



def _normalize_strings(blobs):
    """Translate only immutable local strings. Recheck the whole normalized function via the pure profile."""
    import ast
    from .dependencies import pure
    from . import raw_profile
    if (type(blobs) is not dict or set(blobs) != raw_profile.FILES or
            any(type(v) is not bytes for v in blobs.values()) or
            sum(map(len, blobs.values())) > 1024 * 1024 or len(blobs['agent.py']) > pure.LIMITS['source_bytes']):
        fail('DRAFT_SOURCE_INVALID')
    try:
        tree = ast.parse(blobs['agent.py'].decode('utf-8'))
        if sum(1 for _ in ast.walk(tree)) > pure.LIMITS['ast_nodes']:
            fail('DRAFT_SOURCE_BUDGET')
        if len(tree.body) != 1 or type(tree.body[0]) is not ast.FunctionDef:
            fail('DRAFT_FUNCTION_REQUIRED')
        fn = tree.body[0]
        aliases = {}
        used = set()

        def pieces(node):
            if isinstance(node, ast.Constant) and type(node.value) is str:
                return [node]
            if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == 'state'
                    and isinstance(node.slice, ast.Constant) and node.slice.value == 'input'):
                return [node]
            if isinstance(node, ast.Name) and node.id in aliases:
                used.add(node.id)
                return aliases[node.id]
            if isinstance(node, ast.FormattedValue) and node.conversion == -1 and node.format_spec is None:
                return pieces(node.value)
            if isinstance(node, ast.JoinedStr):
                children = node.values
            elif isinstance(node, ast.BinOp) and type(node.op) is ast.Add:
                children = (node.left, node.right)
            else:
                fail('DRAFT_OPERATOR_UNSUPPORTED')
            flat = []
            for child in children:
                flat.extend(pieces(child))
                if len(flat) > 32:
                    fail('DRAFT_EXPRESSION_BUDGET')
            return flat or [ast.Constant('')]

        for stmt in fn.body[:-1]:
            if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)):
                fail('DRAFT_ASSIGNMENT_REQUIRED')
            key = stmt.targets[0].id
            if key == 'state' or key in aliases:
                fail('DRAFT_REBIND')
            aliases[key] = pieces(stmt.value)
        ret = fn.body[-1]
        if not (isinstance(ret, ast.Return) and isinstance(ret.value, ast.Dict) and len(ret.value.keys) == 1):
            fail('DRAFT_SINGLE_ANSWER_REQUIRED')
        parts = pieces(ret.value.values[0])
        if used != set(aliases):
            fail('DRAFT_UNUSED_ASSIGNMENT')
        while len(parts) > 1:
            parts = [ast.BinOp(parts[i], ast.Add(), parts[i+1]) if i+1 < len(parts) else parts[i]
                     for i in range(0, len(parts), 2)]
        ret.value.values[0] = parts[0]
        fn.body = [ret]
        normalized = (ast.unparse(tree) + '\n').encode('utf-8')
    except (SyntaxError, ValueError, UnicodeError, RecursionError, OverflowError):
        fail('DRAFT_PARSE_FAILED')
    return raw_profile.detect(dict(blobs, **{'agent.py': normalized}))


def from_raw(blobs):
    """Draft input only. Keep the normal B review, core checks and approval separate."""
    from . import raw_profile
    try:
        admitted = raw_profile.detect(blobs)
    except Blocked as exc:
        if not str(exc).startswith('RAW_PURE_UNSUPPORTED:'):
            raise
        admitted = _normalize_strings(blobs)
    fields = admitted['pure_ir']['fields']
    if set(fields) != {'answer'}:
        fail('DRAFT_SINGLE_ANSWER_REQUIRED')

    def convert(expr):
        op, *args = expr
        if op == 'input':
            return {'op': 'path', 'path': 'input.input'}
        if op == 'literal':
            return {'op': 'literal', 'value': args[0]}
        if op == 'concat':
            return {'op': 'concat', 'args': [convert(a) for a in args]}
        fail('DRAFT_OPERATOR_UNSUPPORTED')

    definition = validate({'version': 1, 'inputs': [{'name': 'input', 'type': 'string', 'required': True}],
                           'steps': [{'id': 'transform', 'kind': 'compute', 'title': 'transform', 'dependsOn': [],
                                      'config': {'expression': convert(fields['answer'])}}], 'outputStep': 'transform'})
    fixtures = json_bytes(blobs['fixtures.json'])
    for case in fixtures:
        if run(definition, case['input']) != {'value': case['expected']['answer']}:
            fail('DRAFT_EXAMPLE_MISMATCH')
    draft = {'definition.json': canonical(definition), 'agent.json': canonical({'profile': PROFILE, 'version': '1.0.0'}),
             'fixtures.json': canonical(required_cases(definition))}
    detect(draft)
    return draft, {'status': 'DRAFT_REVIEW_REQUIRED', 'source_tree': tree_digest(blobs), 'draft_tree': tree_digest(draft),
                   'examples_checked': len(fixtures), 'mapping': 'answer -> value', 'limits': 'native B string and JSON limits',
                   'approval_transferred': False, 'source_executed': False}
