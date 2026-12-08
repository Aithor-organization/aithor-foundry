"""Only exact first-party authored modules; never arbitrary user/project code."""
import argparse,hashlib,importlib.metadata,json,sys,time,types
from pathlib import Path

BEFORE='''from typing import TypedDict
from langgraph.graph import StateGraph, START, END

class State(TypedDict):
    input: str
    answer: str

def transform(state):
    return {"answer": "OK:" + state["input"].upper()}

workflow = StateGraph(State)
workflow.add_node("transform", transform)
workflow.add_edge(START, "transform")
workflow.add_edge("transform", END)
graph = workflow.compile()
'''
GUARD='''def foundry_input_guard(state):
    if type(state.get("input")) is not str or len(state["input"]) > 1000:
        raise ValueError("Foundry input contract rejected")
    return {}

'''
AFTER=BEFORE.replace('workflow = StateGraph(State)',GUARD+'workflow = StateGraph(State)').replace('workflow.add_edge(START, "transform")','workflow.add_node("foundry_input_guard", foundry_input_guard)\nworkflow.add_edge(START, "foundry_input_guard")\nworkflow.add_edge("foundry_input_guard", "transform")')
REGISTRY={'normal-before':BEFORE.encode(),'normal-after':AFTER.encode(),'function-loss':AFTER.replace('.upper()', '.lower()').encode()}

def main():
    parser=argparse.ArgumentParser(allow_abbrev=False);parser.add_argument('--source',required=True);parser.add_argument('--fixture',choices=REGISTRY,required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
    raw=Path(args.source).read_bytes()
    if raw!=REGISTRY[args.fixture]:raise ValueError('not exact first-party authored fixture: source execution refused')
    if importlib.metadata.version('langgraph')!='1.2.14':raise ValueError('SDK version mismatch')
    events=[]
    def audit(event,arguments):
        if event in ('socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'):
            events.append(event);raise PermissionError('fixture application audit denies network/subprocess; not OS isolation')
    sys.addaudithook(audit);started=time.monotonic()
    # Execute only the trusted constant, never a loader's second read of a path
    # that could change between admission and execution.
    module=types.ModuleType('authored_delivery_fixture');sys.modules[module.__name__]=module
    exec(compile(REGISTRY[args.fixture],'<first-party-authored-fixture>','exec'),module.__dict__)
    cases=[]
    for value in ('hello','','한글','Straße'):
        result=module.graph.invoke({'input':value});expected={'input':value,'answer':'OK:'+value.upper()};cases.append({'input':value,'result':result,'expected':expected,'pass':result==expected})
    blocked=[]
    if args.fixture!='normal-before':
        for value in (17,'x'*1001):
            try:module.graph.invoke({'input':value});blocked.append(False)
            except ValueError:blocked.append(True)
    status='FUNCTION_LOSS_OBSERVED' if not all(c['pass'] for c in cases) else 'PASS_AUTHORED_NATIVE_FIXTURE'
    if blocked and not all(blocked):status='GUARD_FAILURE'
    if Path(args.source).read_bytes()!=raw:raise ValueError('fixture path changed during observation')
    record={'schema':'foundry-authored-sdk-delivery-test/1','fixture':args.fixture,'source_sha256':hashlib.sha256(raw).hexdigest(),'langgraph':importlib.metadata.version('langgraph'),'python':sys.version.split()[0],'pointer_bits':64 if sys.maxsize>2**32 else 32,'cases':cases,'guard_cases_blocked':blocked,'status':status,'actual_duration_seconds':time.monotonic()-started,'target_scope':'exact authored fixture bytes only; not generic LangGraph support','user_project_executed':False,'authored_module_executed':True,'network_or_subprocess_attempts':events,'os_sandbox':'NOT_RUN','clean_host':'NOT_RUN','models':[],'tools':[],'cost':'NOT_MEASURED'}
    with Path(args.output).open('xb') as handle:handle.write(json.dumps(record,ensure_ascii=False,indent=2).encode())
    print(json.dumps({'status':status,'fixture':args.fixture,'cases':len(cases),'guard_cases':len(blocked),'os_sandbox':'NOT_RUN'}));return 0 if status=='PASS_AUTHORED_NATIVE_FIXTURE' else 2
if __name__=='__main__':raise SystemExit(main())
