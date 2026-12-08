"""Read-only captured-result consumer. No product/runtime imports or execution.

Trust comes from the reviewed local registry, never the bundle's own hashes.
Paths in the bundle are labels: this module never follows them on disk.
"""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat

MAX_BYTES = 1024 * 1024
HASH = re.compile(r'[a-f0-9]{64}')
JOB = re.compile(r'[a-f0-9]{32}')
SEVEN = {'graph.py','langgraph.json','pyproject.toml','requirements.lock',
         'vendor/__init__.py','vendor/declarative_workflow.py','vendor/declarative_expressions.py'}


class Rejected(ValueError):
    pass


def need(ok, code):
    if not ok:
        raise Rejected(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    # Same native serialization, including LF. No import of foundry.safety.
    return (json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,
                       separators=(',',':'))+'\n').encode('utf-8')


def unique(pairs):
    value = {}
    for k,v in pairs:
        need(k not in value, 'DUPLICATE_JSON_KEY')
        value[k] = v
    return value


def parse(raw):
    need(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, 'JSON_BUDGET')
    try:
        return json.loads(raw.decode('utf-8'),object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(Rejected('NONFINITE_JSON')))
    except (UnicodeError,RecursionError,json.JSONDecodeError) as exc:
        raise Rejected('INVALID_JSON') from exc


def hash_string(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def pin(raw):
    return {'bytes':len(raw),'sha256':digest(raw)}


def label(path):
    need(type(path) is str and 0 < len(path) < 2048 and '\x00' not in path,
         'ARTIFACT_PATH_LABEL')
    p = PureWindowsPath(path)
    need(p.is_absolute() and not p.drive.startswith('\\\\') and '..' not in p.parts,
         'ARTIFACT_PATH_LABEL')
    return p


def bound_pin_map(pins):
    need(type(pins) is dict and set(pins) == SEVEN, 'SEVEN_FILE_INVENTORY')
    for v in pins.values():
        need(type(v) is dict and set(v) == {'bytes','sha256'}
             and type(v['bytes']) is int and 0 <= v['bytes'] <= MAX_BYTES
             and hash_string(v['sha256']), 'SOURCE_PIN_SHAPE')
    # Exact native blob_manifest includes both byte counts and SHA.
    return digest(canonical({n:v for n,v in sorted(pins.items())}))


def inspect_captured(raw, trusted_pin):
    """Pure contract; trusted_pin must be supplied by the reviewed registry."""
    try:
        return _inspect(raw,trusted_pin)
    except Rejected:
        raise
    except (KeyError,TypeError,IndexError,AttributeError,ValueError,OverflowError) as exc:
        raise Rejected('RESULT_CONTRACT_MALFORMED') from exc


def _inspect(raw, trusted_pin):
    need(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, 'BUNDLE_BUDGET')
    need(type(trusted_pin) is dict and set(trusted_pin)=={'bytes','sha256'}
         and type(trusted_pin['bytes']) is int and hash_string(trusted_pin['sha256']),
         'EXTERNAL_TRUST_PIN_REQUIRED')
    need(pin(raw) == trusted_pin, 'UNTRUSTED_BUNDLE_BYTES')
    b = parse(raw)
    need(type(b) is dict and set(b)=={'schema','files','manifest_sha256','scope','source_review_library'}
         and b['schema']=='foundry-renewal-native-result-handoff/v1'
         and hash_string(b['manifest_sha256']), 'BUNDLE_SCHEMA_UNSUPPORTED')
    need(type(b['files']) is list and len(b['files'])==8, 'EXACT_ARTIFACT_SET_REQUIRED')
    items, names = {}, set()
    for f in b['files']:
        need(type(f) is dict and set(f)=={'path','bytes','sha256','utf8'}
             and type(f['utf8']) is str, 'ARTIFACT_SHAPE')
        p=label(f['path']);key=str(p).casefold()
        need(key not in names, 'DUPLICATE_ARTIFACT_PATH')
        names.add(key)
        data=f['utf8'].encode('utf-8')
        need(type(f['bytes']) is int and pin(data)=={'bytes':f['bytes'],'sha256':f['sha256']},
             'ARTIFACT_BYTES_CHANGED')
        need(p.name not in items, 'DUPLICATE_ARTIFACT_ROLE')
        items[p.name]=(f,data)
    def get(name):
        need(name in items, 'REQUIRED_ARTIFACT_MISSING')
        f,data=items[name]
        return f,parse(data)
    rf,r=get('same-job-renewal-runtime-receipt.json')
    of,o=get('NATIVE_CYCLE_OBSERVATION.json')
    need(r['schema']=='foundry-same-job-review-transition/runtime-receipt-v1'
         and o['schema']=='foundry-renewal-native-cycle-observation/v1','RECEIPT_SCHEMA')
    row=r['durable_row'];job=row['id'];ph=row['plan_hash']
    need(type(job) is str and JOB.fullmatch(job) and hash_string(ph), 'JOB_PLAN_IDENTITY')
    pf,p=get('plan-'+ph+'.json');hf,h=get('transition-'+ph+'.json')
    report_names=[n for n in items if re.fullmatch(r'report-[a-f0-9]{32}\.json',n)]
    worker_names=[n for n in items if re.fullmatch(r'worker-launch-[a-f0-9]{32}\.json',n)]
    need(len(report_names)==len(worker_names)==1,'REPORT_WORKER_ARTIFACT_SET')
    qf,q=get(report_names[0]);wf,w=get(worker_names[0])
    store=label(rf['path']).parent
    review=store/'jobs'/job/'review'
    need(label(pf['path'])==review/('plan-'+ph+'.json')
         and label(hf['path'])==review/('transition-'+ph+'.json')
         and label(qf['path']).parent==store/'jobs'/job
         and label(wf['path']).parent==store, 'ARTIFACT_JOB_PATH_BINDING')
    get('NATIVE_CYCLE_LEDGER_READBACK.json')
    need('NATIVE_CYCLE_REPORT.md' in items,'REPORT_NOTE_MISSING')
    expected_names={'same-job-renewal-runtime-receipt.json','NATIVE_CYCLE_OBSERVATION.json',
        'NATIVE_CYCLE_LEDGER_READBACK.json','NATIVE_CYCLE_REPORT.md','plan-'+ph+'.json',
        'transition-'+ph+'.json',report_names[0],worker_names[0]}
    need(set(items)==expected_names,'UNEXPECTED_ARTIFACT')
    # Compare in-bundle references without opening any referenced paths.
    for k,f in [('receipt',rf),('plan',pf),('history',hf),('report',qf)]:
        need(o[k]=={'path':f['path'],'bytes':f['bytes'],'sha256':f['sha256']},'OBSERVATION_ARTIFACT_BINDING')
    need(r['job']==p['job']==o['job']==h['job']==job
         and row['payload']==p and pf['sha256']==ph==r['new_plan_hash']
         and canonical(p)==items[label(pf['path']).name][1]
         and r['saved_plan_bytes']==pf['bytes']
         and qf['sha256']==row['report_hash'] and q==r['verify'], 'PLAN_REPORT_BINDING')
    source=p['source_hash'];rev=p['revision'];transition=p['review_transition']
    need(hash_string(source) and hash_string(rev) and rev==r['producer_revision']==q['revision']
         and transition['new_revision']==rev==h['new_revision']
         and transition['old_revision']==h['old_revision'] and rev!=h['old_revision']
         and r['old_plan_hash']==h['old_plan_hash']==transition['old_plan_hash']
         and h['new_plan_hash']==ph, 'REVISION_HISTORY_BINDING')
    need(r['original_expires']==p['authorized_review_window']['original_expires']==o['original_expires']
         ==h['original_expires']==transition['original_expires'], 'ORIGINAL_EXPIRY_BINDING')
    window=p['authorized_review_window']
    need(window==o['actual_window']==h['authorized_review_window']==transition['authorized_review_window']
         and window['job']==job and window['manifest_sha256']==b['manifest_sha256']
         and window['expires']==p['expires']==window['started_utc']+1800
         and window['pid']==o['coordinator_pid'], 'REVIEW_WINDOW_BINDING')
    need(row['source_hash']==p['candidate_hash']==q['candidate_hash']==source
         and p['profile']==q['profile']=='authored-seven-file-preserve-only/v1-candidate'
         and p['change_kind']==q['change_kind']=='NO_CHANGE_NEEDED'
         and p['diff']==q['diff']==o['diff']==''
         and p['limit']==q['input_limit']==o['limit']==1024
         and q['bytes_preserved'] is True and q['business_defect_fixed'] is False,
         'PRESERVE_PROFILE_BINDING')
    pins=o['original_snapshot_candidate_pins']
    need(set(pins)=={'original','snapshot','candidate'} and pins['original']==pins['snapshot']==pins['candidate']
         and bound_pin_map(pins['original'])==source, 'SOURCE_MEASUREMENT_BINDING')
    need(p['preserve_contract']['input_limit']==1024
         and p['preserve_contract']['oracle_binding']==q['oracle_binding']
         and q['oracle_binding']['sha256']==o['oracle']['sha256']
         and hash_string(o['oracle']['sha256']) and q['oracle_binding']['approval_authority'] is False,
         'ORACLE_BINDING')
    need(r['status']=='ONE_NATIVE_CYCLE_RETURNED_LIMITED_SCOPE'
         and r['close']==o['close']=='RETURNED' and not r['cleanup_errors'] and not r['receipt_errors']
         and row['state']==o['last_native_get_state']=='READY_STATIC_EXPORT' and row['export_path'] is None
         and o['process_ended'] is True and o['exit_code']==0 and o['lease_exists'] is False
         and o['DB_sidecars']==[] and o['staging_exists'] is False
         and type(o['original_artifacts_unchanged']) is dict
         and ('jobs/'+job+'/review/plan.json') in o['original_artifacts_unchanged']
         and 'continuation-receipt-0005.json' in o['original_artifacts_unchanged']
         and all(v is True for v in o['original_artifacts_unchanged'].values()), 'LIFECYCLE_NOT_SETTLED')
    need(r['events']==['OPEN_EXISTING_REVIEW_RETURNED','PUBLISHED_SAME_JOB_REVIEW_HEAD',
         'NATIVE_EXACT_APPROVAL_RETURNED','ISOLATED_CANDIDATE_APPLY_RETURNED','DURABLE_RESULT_READBACK_RETURNED']
         and r['apply']['state']==o['apply']['state']=='SAVED_PENDING_RECHECK'
         and r['apply']['plan_hash']==o['apply']['plan_hash']==ph,'LIFECYCLE_STAGE_BINDING')
    need(o['approval_provenance']['human_typed_input'] is False
         and o['approval_provenance']['inherited_approval'] is False
         and transition['approval_transferred'] is False and h['approval_transferred'] is False,
         'APPROVAL_PROVENANCE_CHANGED')
    need(q['security']==o['security']==r['security']=='unavailable'
         and q['graph_guards']==o['graph_guards']==r['graph_guards']=='NOT_VERIFIED'
         and q['promotion_allowed'] is o['promotion_allowed'] is r['promotion_allowed'] is p['promotion_allowed'] is False
         and r['export_permission'] is False and q['native_sdk_execution']=='NOT_RUN'
         and q['Engine_execution']=='NOT_RUN'
         and o['legacy_inner_Engine_execution_field']['value']==q['Engine_execution'],
         'LIMITS_OR_AUTHORITY_CHANGED')
    need(r['prepare_or_first_scan']==o['prepare_or_first_scan']=='NOT_RUN'
         and transition['static_scan_reuse']['new_scan_performed'] is False,
         'FIRST_SCAN_REPLAY_CLAIM')
    workers=r['launch_provenance']['workers']
    need([x['role'] for x in workers]==['shield','loop']
         and all(x['returncode']==0 and x['status']=='RETURNED' for x in workers), 'WORKER_RESULTS_UNSETTLED')
    child=workers[0]['child_launch_provenance']
    need(child['path']==wf['path'] and child['sha256']==wf['sha256']
         and child['evidence']==w and w['manifest_sha256']==b['manifest_sha256']
         and w['role']=='shield' and w['exception_type'] is None, 'SHIELD_PROVENANCE_BINDING')
    need(q['shield_candidate']['status']=='observed' and q['shield_candidate']['raw']['status']=='PASS'
         and q['loop']['status']=='observed' and q['loop']['raw']['executionPerformed'] is False,
         'CORE_OBSERVATION_SCOPE')
    cases=q['fixture_review']['cases']
    need(q['status']=='PASS_PRESERVE_ONLY_CONTRACT'
         and q['fixture_review']['status']=='PASS_CURRENT_DSL_AUTHORED_ORACLE'
         and type(cases) is list and 0 < len(cases) <= 16, 'CASESET_CONTRACT')
    drafts=[];seen=set()
    for case in cases:
        cr=case['current_DSL_report'];output=cr['output'];trace=cr['trace']
        need(type(case['id']) is str and case['id'] not in seen and len(case['id'])<=100,
             'DUPLICATE_CASE_ID')
        seen.add(case['id'])
        need(case['matches'] is True and output==case['expected'] and set(output)=={'value'}
             and type(output['value']) is str and len(output['value'])<=16000
             and cr['model_calls']==0 and cr['execution_mode']=='deterministic_rules'
             and cr['human_approval_granted'] is False and type(trace) is list and 0<len(trace)<=32
             and all(t['status']=='completed' for t in trace), 'DRAFT_TRACE_BINDING')
        drafts.append({'case_id':case['id'],'draft':output['value'],'trace':trace,
                       'scope':'existing authored test input; not a new user report execution'})
    need(o['cases']==[{'id':v['id'],'matches':v['matches'],'output':v['current_DSL_report']['output'],
                      'trace':v['current_DSL_report']['trace']} for v in cases], 'OBSERVATION_CASE_BINDING')
    return {'schema':'foundry-read-only-result-view/1-candidate','status':'VERIFIED_EVIDENCE_READ_ONLY',
        'job':job,'plan_sha256':ph,'report_sha256':qf['sha256'],'receipt_sha256':rf['sha256'],
        'trusted_bundle':trusted_pin,'source_sha256':source,'producer_revision':rev,
        'oracle_sha256':o['oracle']['sha256'],'limit':1024,'change_kind':'NO_CHANGE_NEEDED',
        'drafts':drafts,'historical_window':window,'approval_provenance':o['approval_provenance'],
        'historical_native_state':row['state'],'historical_close':'RETURNED',
        'limits':{'security':'unavailable','graph_guards':'NOT_VERIFIED','promotion_allowed':False,
          'export_authorized':False,'Studio_C':'NOT_RUN','native_sdk_execution':'NOT_RUN',
          'OS_sandbox':'NOT_VERIFIED','outside_store_writes_observed':'NOT_MEASURED'},
        'raw_legacy_Engine_execution':q['Engine_execution'],
        'outer_native_lifecycle':'completed according to pinned historical native receipt; not executed by this reader',
        'shield':{'status':'PASS','findings':q['shield_candidate']['raw']['finding_count']},
        'loop':{'analysis_status':q['loop']['raw']['report']['summary']['status'],
                'raw_action':q['loop']['raw']['runtimePlan']['action'],'grants_promotion':False},
        'verification_scope':'captured historical evidence relationships; no live store/source/oracle read or execution'}


def local_drive_path(path):
    # Lexical only: no Path construction, lstat, open, resolve or OS lookup here.
    # Restrict before all file APIs; hashes cannot protect against remote reads.
    text=os.fspath(path)
    need(type(text) is str and re.fullmatch(r'[A-Za-z]:[\\/].+',text) is not None,
         'LOCAL_DRIVE_PATH_REQUIRED')
    parts=re.split(r'[\\/]',text[3:])
    for part in parts:
        need(part not in ('','.','..') and not any(c in part for c in '<>:"|?*\x00')
             and not any(ord(c)<32 for c in part) and not part.endswith((' ','.')),
             'LOCAL_PATH_COMPONENT_REJECTED')
        # Win32 DOS devices also exist under drive-qualified paths.
        stem=part.split('.')[0].upper()
        need(stem not in {'CON','PRN','AUX','NUL','CONIN$','CONOUT$'}
             and re.fullmatch(r'(?:COM|LPT)[1-9¹²³]',stem) is None,
             'LOCAL_DEVICE_NAME_REJECTED')
    return text


def read_regular(path,*,allow_empty=False,max_bytes=MAX_BYTES):
    need(type(allow_empty) is bool and type(max_bytes) is int and 1<=max_bytes<=MAX_BYTES,'CAPTURE_OPTIONS_INVALID')
    text=local_drive_path(path)
    p=Path(text)
    need(p.is_absolute(),'ABSOLUTE_INPUT_PATH_REQUIRED')
    for a in (p,)+tuple(p.parents):
        st=a.lstat()
        need(not getattr(st,'st_file_attributes',0)&0x400 and not stat.S_ISLNK(st.st_mode),'REPARSE_INPUT_REJECTED')
    with p.open('rb') as f:
        first=os.fstat(f.fileno())
        need(stat.S_ISREG(first.st_mode) and first.st_nlink==1 and (0 if allow_empty else 1)<=first.st_size<=max_bytes,'INPUT_FILE_BUDGET_OR_TYPE')
        data=f.read(max_bytes+1)
        last=os.fstat(f.fileno())
        need((first.st_dev,first.st_ino,first.st_size,first.st_mtime_ns)==
             (last.st_dev,last.st_ino,last.st_size,last.st_mtime_ns),'INPUT_CHANGED_DURING_CAPTURE')
    need(len(data)==first.st_size,'INPUT_CAPTURE_CHANGED')
    return data


def select_trust(policy, raw):
    need(type(policy) is dict and set(policy)=={'schema','artifacts'}
         and policy['schema']=='foundry-reviewed-result-roots/1'
         and type(policy['artifacts']) is list and 0<len(policy['artifacts'])<=16,'TRUST_REGISTRY_SCHEMA')
    matches=[a for a in policy['artifacts'] if type(a) is dict and a==pin(raw)]
    need(len(matches)==1,'RESULT_NOT_IN_REVIEWED_REGISTRY')
    return matches[0]


def main(argv):
    # Caller is the existing entry AFTER real preflight + compiled/source witness.
    if type(argv) is list and len(argv)>1 and argv[0]=='--profile':
        from .source_result import main as source_result_main
        return source_result_main(argv)
    need(type(argv) is list and len(argv)==1,'ONE_EXPLICIT_RESULT_PATH_REQUIRED')
    policy=parse(read_regular(Path(__file__).absolute().with_name('TRUSTED_RESULTS.json')))
    raw=read_regular(argv[0])
    view=inspect_captured(raw,select_trust(policy,raw))
    print(json.dumps(view,ensure_ascii=False,allow_nan=False))
    return 0
