"""Narrow data-only old/current SDK plan reconciliation; no runnable entry.

No filesystem, metadata distribution lookup, package import or computation.
Pinned source review is not runtime support, authentication or an effect grant.
"""
import ast
import copy
import hashlib
import json

OLD_MANIFEST = 'b2f502801f895130bb230cb53542c31ba80041783d80dba30105ac8490227029'
CURRENT_MANIFEST = '10d45555f9ac0bde51ef6adcb7b24c1a31733574a75272cde7236f0cf26949de'
OLD_PLAN = '7ee06efc84327ed1414b9c3e1cfefe996d592dc551addc0c0cfe36d6cc9dbbdf'
ORACLE_RECORD = 'd4e6e2a33f5979e36ca853495ae3dd2f6004254d552cb8b71e22574279f1dd20'
FILES = frozenset(('manifest.json','provenance.json','pyproject.toml',
    'foundry_crew/__init__.py','foundry_crew/flow.py','foundry_crew/kernel.py',
    'foundry_crew/sdk_admission.py','foundry_crew/vendor/__init__.py',
    'foundry_crew/vendor/declarative_workflow.py','foundry_crew/vendor/declarative_expressions.py'))

def need(ok, code):
    if not ok: raise ValueError(code)

def sha(b): return hashlib.sha256(b).hexdigest()
def pin(b): return {'bytes':len(b),'sha256':sha(b)}
def refs(blobs): return {n:pin(b) for n,b in sorted(blobs.items())}

def parse(raw):
    def pairs(items):
        out={}
        for k,v in items:
            need(k not in out,'DUPLICATE_CONTRACT_KEY');out[k]=v
        return out
    def nonfinite(_):raise ValueError('NONFINITE_CONTRACT_JSON')
    return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=nonfinite)

def inventory(blobs, manifest_pin):
    need(type(blobs) is dict and set(blobs)==FILES and all(type(b) is bytes for b in blobs.values()),'EXACT_TEN_SOURCE_BYTES_REQUIRED')
    blobs=dict(blobs)
    need(sha(blobs['manifest.json'])==manifest_pin,'REVIEWED_MANIFEST_BYTES_CHANGED')
    m=parse(blobs['manifest.json'])
    need(m['files']==refs({n:b for n,b in blobs.items() if n!='manifest.json'}),'INVENTORY_BYTES_CHANGED')
    need(m['schema']=='foundry-crewai-source-inventory/v1'
         and m['target']=='crewai-single-deterministic-flow/1.15.30-candidate'
         and m['runtime_admission']=='NOT_RUN' and m['export_authorized'] is False,'SOURCE_AUTHORITY_CHANGED')
    return blobs

def reconcile(old, current, old_plan_raw, input_expected_raw, *, old_root, current_root):
    """Return a non-executable current plan plus exact change/compatibility facts.

    Roots are metadata strings supplied by the reviewed host, never opened or
    executed here. Original future effect root stays unchanged and uncreated.
    No earlier execution/effect reference or user approval is inherited.
    """
    old=inventory(old,OLD_MANIFEST);current=inventory(current,CURRENT_MANIFEST)
    need(type(old_plan_raw) is bytes and sha(old_plan_raw)==OLD_PLAN,'OLD_PLAN_BYTES_CHANGED')
    need(type(input_expected_raw) is bytes and sha(input_expected_raw)==ORACLE_RECORD,'INPUT_ORACLE_RECORD_CHANGED')
    plan=parse(old_plan_raw);expected=parse(input_expected_raw)
    need(plan['schema']=='foundry-native-flow-effect-plan/v1'
         and plan['status']=='PREPARED_RUNTIME_BLOCKED_BOUNDARY_NOT_ESTABLISHED','OLD_PLAN_STATUS_CHANGED')
    need(type(old_root) is str and type(current_root) is str and old_root!=current_root,'DISTINCT_REVIEWED_ROOTS_REQUIRED')
    path=lambda root,n:root.rstrip('\\')+'\\'+n.replace('/','\\')
    old_rows={path(old_root,n):pin(b) for n,b in old.items()}
    need(len(plan['pinned_inputs'])==10 and {r['path']:{'bytes':r['bytes'],'sha256':r['sha256']} for r in plan['pinned_inputs']}==old_rows,'OLD_PLAN_SOURCE_ROOT_BINDING')
    need(plan['input_and_oracle']['bytes']==len(input_expected_raw)
         and plan['input_and_oracle']['sha256']==ORACLE_RECORD
         and expected['origin_level']=='NOT_CREWAI_FLOW_EXECUTION'
         and expected['current_runtime_result']=='NOT_RUN','ORACLE_LEVEL_CHANGED')
    changed={n for n in FILES if old[n]!=current[n]}
    need(changed=={'manifest.json','provenance.json','foundry_crew/__init__.py'},'UNREVIEWED_PAYLOAD_CHANGE')
    before=parse(old['provenance.json']);after=parse(current['provenance.json'])
    diagnostics=after.pop('pre_execution_diagnostics')
    need(after==before,'PROVENANCE_SEMANTIC_BINDING_CHANGED')
    need(diagnostics['order']=='existing validate_payload, then limited metadata; no Flow/SDK call','DIAGNOSTIC_ORDER_CHANGED')
    root_ast=ast.parse(current['foundry_crew/__init__.py'])
    need(len(root_ast.body)==2 and isinstance(root_ast.body[0],ast.Expr)
         and isinstance(root_ast.body[0].value,ast.Constant)
         and type(root_ast.body[0].value.value) is str,'CURRENT_ROOT_NOT_DEFINITION_ONLY')
    fn=root_ast.body[1]
    need(isinstance(fn,ast.FunctionDef) and fn.name=='preflight'
         and not fn.decorator_list and not fn.args.defaults and not fn.args.kw_defaults
         and fn.returns is None and [a.arg for a in fn.args.args]==['payload']
         and all(a.annotation is None for a in fn.args.args),'CURRENT_ROOT_HAS_IMPORT_TIME_EFFECT')
    # Syntax parsing does not load the module or call preflight/kernel/Flow.
    flow_ast=ast.parse(current['foundry_crew/flow.py'])
    need(any(isinstance(n,ast.FunctionDef) and n.name=='run' for n in flow_ast.body),'FLOW_ENTRY_REMOVED')
    p=copy.deepcopy(plan)
    p['schema']='foundry-sdk-current-source-readiness/v2-candidate'
    p['status']='SOURCE_RECONCILED_RUNTIME_BLOCKED_OWNER_UNIDENTIFIED'
    p['utc']=plan['utc']  # Original historical timestamp, not a new execution time.
    p['timestamp_scope']='utc is original plan history; candidate document prepared20261029, no runtime observation'
    p['request_scope']='Source-only reconciliation for current delivered10 bytes. No SDK/Flow invocation or effect authorization.'
    p['pinned_inputs']=[{'path':path(current_root,n),**pin(current[n])} for n in sorted(FILES)]
    p['historical_plan']={'raw_pin':pin(old_plan_raw),'original_schema':plan['schema'],'original_status':plan['status'],
        'approval_or_effect_reference_transferred':False,'original_package_root':old_root,'original_manifest_sha256':OLD_MANIFEST}
    p['future_child']['argv_ready']=False
    p['future_child']['argv']=None
    p['future_child']['normal_import_setup']='NOT_IMPLEMENTED: current source root must be explicitly admitted with installed dependency paths and any required normal DLL bootstrap only after actual supported isolation/lifetime contract. No normal Popen fallback.'
    p['future_child']['reason_no_runnable_entry']='OWNER_UNIDENTIFIED; existing-account/native egress deny and original-supervisor lifetime policy not supplied. Static current-source compatibility is not runtime preparation completion.'
    p['future_child']['SDK_call_after_boundary_review']='Prospective call shape remains foundry_crew.flow.run(payload); NOT an executable argv or current execution instruction. Package root now defines preflight before module import; no implicit preflight call is inserted.'
    p['potential_future_effects_requiring_current_review']=p.pop('permitted_future_effects')
    p['installed_environment_evidence_status']='Historical installed record/pins preserved; not freshly reattested or imported'
    p['minimum_resolution']['owner_identifier']='OWNER_UNIDENTIFIED'
    p['minimum_resolution']['provider_document_or_task_id']=None
    p['minimum_resolution']['historical_owner_role_only']=plan['minimum_resolution']['owner']
    p['minimum_resolution']['owner']='OWNER_UNIDENTIFIED'
    p['execution_gate']={'runnable':False,'authorization':'NOT_GRANTED_BY_THIS_SOURCE_CANDIDATE',
        'isolation_policy':'NOT_SUPPLIED','supervisor_lifetime':'NOT_VERIFIED','normal_import_setup':'NOT_IMPLEMENTED',
        'fresh_environment_and_exclusive_effect_path_checks':'NOT_PERFORMED',
        'current_owner_deadline_budget':'NOT_ESTABLISHED','SDK':'NOT_RUN','approval_granted':False,
        'export_authorized':False,'promotion_allowed':False,'original_UNKNOWN':'PRESERVED_NOT_ACCESSED'}
    impact={
        'changed_files':sorted(changed),'unchanged_seven_payload_files':sorted(FILES-changed),
        'old_source_refs':refs(old),'current_source_refs':refs(current),
        'root_import':'Old root empty; new exact reviewed root defines preflight only. Definition-before-flow import changes, no added call/default/decorator/import-time SDK work in its AST.',
        'public_input':'Existing run/validate_payload/kernel bytes identical; explicit input dict/string/1024 unchanged. New preflight is optional API, not invoked by prospective run.',
        'consumer':'Same narrow source inventory/target, new externally reviewed raw manifest needed. Old digest must fail for current bytes.',
        'SDK_command':'No old runnable argv exists. Prospective flow.run symbol unchanged; exact supported thin runner remains unimplemented, not fabricated.',
        'dependencies':'pyproject and SDK metadata helper exact same bytes; this does not revalidate installed/native dependencies.',
        'output':'Same existing prospective expected-output record and unchanged flow/kernel/vendor source. No actual current SDK output is inferred.',
        'effects':'Potential SDK key/settings/Memory/DB/tracing/thread/atexit effects retained without granting them. Environment/cwd/future output root unchanged; no new runtime paths created.',
        'authority':'source_status, security/guards, originalB/oracle/evidence/1024 retained. No inherited approval/export/runtime/promotion.',
        'compatibility_level':'STATIC_SOURCE_AND_DATA_ONLY_NOT_IMPORT_OR_RUNTIME_COMPATIBILITY'}
    p['source_compatibility']=impact
    return p,impact
