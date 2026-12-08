"""Bounded AST lowering and Foundry-owned interpreter, never Python eval/import."""
import ast
import hashlib
import json
import platform
import unicodedata

PROFILE='foundry-pure-python-function/0.1-candidate'
LIMITS={'source_bytes':16384,'ast_nodes':256,'expression_depth':12,'input_chars':10000,'value_chars':20000,'output_fields':16,'fixtures':128}

class Unavailable(ValueError):
    pass

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')

def digest(raw):return hashlib.sha256(raw).hexdigest()

def require(condition,reason):
    if not condition:raise Unavailable(reason)

def lower(source):
    require(type(source) is bytes and len(source)<=LIMITS['source_bytes'],'SOURCE_BUDGET_OR_TYPE')
    try:tree=ast.parse(source.decode('utf-8'))
    except (SyntaxError,UnicodeError,RecursionError,ValueError):raise Unavailable('SOURCE_PARSE_UNAVAILABLE') from None
    require(sum(1 for _ in ast.walk(tree))<=LIMITS['ast_nodes'],'AST_BUDGET')
    require(len(tree.body)==1 and type(tree.body[0]) is ast.FunctionDef,'ONE_PURE_FUNCTION_REQUIRED')
    func=tree.body[0];args=func.args
    require(func.name=='agent' and not func.decorator_list and func.returns is None and not func.type_comment,'FUNCTION_CONTRACT_UNSUPPORTED')
    require(not args.posonlyargs and len(args.args)==1 and args.args[0].arg=='state' and args.args[0].annotation is None and not args.vararg and not args.kwarg and not args.kwonlyargs and not args.defaults and not args.kw_defaults,'ARGUMENT_CONTRACT_UNSUPPORTED')
    require(len(func.body)==1 and type(func.body[0]) is ast.Return and type(func.body[0].value) is ast.Dict,'SINGLE_DICT_RETURN_REQUIRED')
    output=func.body[0].value
    require(1<=len(output.keys)<=LIMITS['output_fields'],'OUTPUT_FIELDS_BUDGET')
    fields={}
    def expr(node,depth=0):
        require(depth<=LIMITS['expression_depth'],'EXPRESSION_DEPTH')
        if type(node) is ast.Constant and type(node.value) is str:
            require(len(node.value)<=1000,'LITERAL_BUDGET');return ['literal',node.value]
        if type(node) is ast.Subscript and type(node.value) is ast.Name and node.value.id=='state' and type(node.slice) is ast.Constant and node.slice.value=='input':
            return ['input']
        if type(node) is ast.BinOp and type(node.op) is ast.Add:
            return ['concat',expr(node.left,depth+1),expr(node.right,depth+1)]
        if type(node) is ast.Call and not node.args and not node.keywords and type(node.func) is ast.Attribute and node.func.attr in ('upper','lower'):
            return [node.func.attr,expr(node.func.value,depth+1)]
        raise Unavailable('EXPRESSION_OR_EFFECT_UNSUPPORTED')
    for key,value in zip(output.keys,output.values):
        require(type(key) is ast.Constant and type(key.value) is str and 1<=len(key.value)<=80,'OUTPUT_KEY_UNSUPPORTED')
        require(key.value not in fields,'DUPLICATE_OUTPUT_KEY')
        fields[key.value]=expr(value)
    ir={'profile':PROFILE,'fields':fields}
    return {'source_sha256':digest(source),'ir':ir,'ir_sha256':digest(canonical(ir))}

def _run_owned_ir(ir,state):
    # Caller only supplies freshly lowered source. Serialized external IR is never accepted.
    require(type(state) is dict and set(state)=={'input'} and type(state['input']) is str,'STATE_CONTRACT_UNSUPPORTED')
    require(len(state['input'])<=LIMITS['input_chars'],'INPUT_BUDGET')
    def run(node):
        op=node[0]
        if op=='literal':value=node[1]
        elif op=='input':value=state['input']
        elif op=='concat':value=run(node[1])+run(node[2])
        elif op=='upper':value=str.upper(run(node[1]))
        elif op=='lower':value=str.lower(run(node[1]))
        else:raise Unavailable('INTERNAL_IR_INVALID')
        require(len(value)<=LIMITS['value_chars'],'VALUE_BUDGET')
        return value
    result={name:run(node) for name,node in ir['fields'].items()}
    require(sum(len(v) for v in result.values())<=LIMITS['value_chars'],'TOTAL_OUTPUT_BUDGET')
    return result

def evaluate(source,state):
    """Interpret only the bounded language; supplied Python is never executed."""
    compiled=lower(source)
    return _run_owned_ir(compiled['ir'],state)

def fixture_contract(fixtures):
    require(type(fixtures) is list and 4<=len(fixtures)<=LIMITS['fixtures'],'FIXTURE_COUNT')
    ids=set()
    for case in fixtures:
        require(type(case) is dict and set(case)=={'id','input','expected'},'FIXTURE_FIELDS_UNTRUSTED')
        require(type(case['id']) is str and 1<=len(case['id'])<=80 and case['id'] not in ids,'FIXTURE_ID_INVALID')
        ids.add(case['id'])
        state=case['input'];expected=case['expected']
        require(type(state) is dict and set(state)=={'input'} and type(state['input']) is str and len(state['input'])<=LIMITS['input_chars'],'FIXTURE_INPUT_INVALID')
        require(type(expected) is dict and 1<=len(expected)<=LIMITS['output_fields'] and all(type(k) is str and 1<=len(k)<=80 and type(v) is str for k,v in expected.items()),'FIXTURE_ORACLE_INVALID')
        require(sum(len(v) for v in expected.values())<=LIMITS['value_chars'],'FIXTURE_ORACLE_BUDGET')
    return fixtures

def compare(baseline,candidate,fixtures):
    fixture_contract(fixtures)
    result={'schema':'foundry-pure-fixture-review/1','profile':PROFILE,'baseline_sha256':digest(baseline),'candidate_sha256':digest(candidate),'fixtures_sha256':digest(canonical(fixtures)),'approval_granted':False,'production_apply':False,'legacy_export_gate':'UNCHANGED','os_sandbox':'NOT_RUN','clean_host':'NOT_RUN','target_python_imported_or_executed':False,'measurement_scope':'actual deterministic owned-IR fixture evaluation only','oracle_authority':'supplied authored fixtures, not authenticated production approval','limits':LIMITS.copy()}
    result['runtime']={'python':platform.python_version(),'implementation':platform.python_implementation(),'unicode_tables':unicodedata.unidata_version,'admission':'observed only; not an automatically trusted runtime'}
    try:
        old=lower(baseline);new=lower(candidate)
    except Unavailable as exc:
        return dict(result,status='UNAVAILABLE',reason=str(exc),cases=[],fixture_execution_performed=False)
    result.update(baseline_ir_sha256=old['ir_sha256'],candidate_ir_sha256=new['ir_sha256'])
    cases=[]
    for case in fixtures:
        try:
            a=_run_owned_ir(old['ir'],case['input']);b=_run_owned_ir(new['ir'],case['input'])
            cases.append({'id':case['id'],'input_sha256':digest(canonical(case['input'])),'baseline':a,'candidate':b,'expected':case['expected'],'baseline_matches_oracle':a==case['expected'],'candidate_matches_oracle':b==case['expected'],'preserved_on_fixture':a==b})
        except Unavailable as exc:
            cases.append({'id':case['id'],'error':str(exc),'baseline_matches_oracle':False,'candidate_matches_oracle':False,'preserved_on_fixture':False})
    baseline_ok=all(c['baseline_matches_oracle'] for c in cases)
    candidate_ok=all(c['candidate_matches_oracle'] and c['preserved_on_fixture'] for c in cases)
    return dict(result,cases=cases,fixture_execution_performed=True,status='BASELINE_ORACLE_FAILED' if not baseline_ok else 'FIXTURE_EQUIVALENT' if candidate_ok else 'FUNCTION_LOSS',general_semantic_equivalence='NOT_PROVEN',effect_preservation='no tool/state mutation effects admitted by this language')
