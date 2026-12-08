"""Raw source/IR checks, never imported target code. Real Engine only in lifecycle."""
import ast,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from platform_candidate_v014 import profile,raw_profile as raw,consumer,sdk_delivery
from platform_candidate_v014.engine import Engine,revision
from platform_candidate_v014.dependencies import Blocked,canonical,inventory,write_blobs,digest,tree_digest,pure

WORKLOADS={
 'draft_review':{'return':'{"answer": "DRAFT:" + state["input"].lower(), "review": "UNAPPROVED"}',
  'cases':[('case','MiXeD Case',{'answer':'DRAFT:mixed case','review':'UNAPPROVED'}),('unicode','한글 ABC',{'answer':'DRAFT:한글 abc','review':'UNAPPROVED'}),('empty','',{'answer':'DRAFT:','review':'UNAPPROVED'}),('sharp_s','Straße',{'answer':'DRAFT:straße','review':'UNAPPROVED'})]},
 'catalog_alias':{'return':'{"canonical": state["input"].upper(), "lookup": state["input"].lower(), "original": state["input"]}',
  'cases':[('id','aB-04',{'canonical':'AB-04','lookup':'ab-04','original':'aB-04'}),('expansion','Straße',{'canonical':'STRASSE','lookup':'straße','original':'Straße'}),('mixed','장비 Mix',{'canonical':'장비 MIX','lookup':'장비 mix','original':'장비 Mix'}),('empty','',{'canonical':'','lookup':'','original':''})]},
 'handoff_envelope':{'return':'{"subject": "Human review required", "body": "BEGIN\\n" + state["input"] + "\\nEND", "action": "NONE"}',
  'cases':[('request','Replace unit abC-7',{'subject':'Human review required','body':'BEGIN\nReplace unit abC-7\nEND','action':'NONE'}),('quoted_instruction','"SEND NOW"\r\nNo approval',{'subject':'Human review required','body':'BEGIN\n"SEND NOW"\r\nNo approval\nEND','action':'NONE'}),('unicode','문서 e\u0301',{'subject':'Human review required','body':'BEGIN\n문서 e\u0301\nEND','action':'NONE'}),('empty','',{'subject':'Human review required','body':'BEGIN\n\nEND','action':'NONE'})]}}

def blobs(task='draft_review'):
 w=WORKLOADS[task]
 return {'agent.py':('def agent(state):\n    return '+w['return']+'\n').encode(),
  'pyproject.toml':('[project]\nname="'+task.replace('_','-')+'"\nversion="0.1.0"\ndependencies=[]\n').encode(),
  'fixtures.json':canonical([{'id':i,'input':{'input':v},'expected':o} for i,v,o in w['cases']])}

def not_pure(case,b,code=None):
 """The exact raw profile refuses b (with code); the whole chain refuses it too or reviews it as a sealed SDK agent, never as pure."""
 with case.assertRaisesRegex(Blocked,code or ''):raw.detect(b)
 try:a=profile.detect(b)
 except Blocked:return None
 case.assertEqual(a['profile'],profile.sdk_entry_profile.PROFILE);case.assertIn('exact_refusal',a);return a

class RawProfileTests(unittest.TestCase):
 def test_three_business_programs_preserve_exact_return_and_output_fields(self):
  for task in WORKLOADS:
   b=blobs(task);a,c,d=profile.propose(b,1024);r=profile.recheck(b,c,1024)
   self.assertEqual(a['profile'],raw.PROFILE);self.assertEqual(r['status'],'PASS_STATIC_DELIVERY')
   self.assertEqual(c['agent.py'].replace(raw.guard(1024).encode(),b'',1),b['agent.py'])
   for case in json.loads(b['fixtures.json']):self.assertEqual(pure.evaluate(b['agent.py'],case['input']),case['expected'])
   self.assertFalse(r['fixture_review']['target_python_imported_or_executed'])
 def test_dynamic_import_getattr_filewrite_and_unknown_calls_refused(self):
  for expr in ['__import__("os").getcwd()','getattr(state,"input")','open("sentinel","w").write("x")','external(state)','state["input"].encode()']:
   b=blobs();b['agent.py']=('def agent(state):\n    return {"answer": '+expr+'}\n').encode()
   a=not_pure(self,b,'RAW_PURE_UNSUPPORTED')
   if 'open(' in expr:self.assertIn('call open',a['sealed']['extra_modules']['agent.py']['findings'])
 def test_module_import_extra_functions_decorators_defaults_and_types_refused(self):
  base=blobs()['agent.py']
  for src in [b'import os\n'+base,base+b'raise RuntimeError("not run")\n',base+b'def extra(): pass\n',b'@effect\n'+base,base.replace(b'agent(state)',b'agent(state={})'),base.replace(b'agent(state)',b'agent[T](state)'),base.replace(b'agent(state)',b'agent(state: dict)'),base.replace(b'def agent',b'async def agent')]:
   not_pure(self,dict(blobs(),**{'agent.py':src}))
 def test_build_config_is_read_past_and_named(self):
  admitted=profile.detect(dict(blobs(),**{'pyproject.toml':blobs()['pyproject.toml']+b'[build-system]\nrequires=[]\n'}))
  self.assertIn('pyproject.toml tables kept but not reviewed: build-system',admitted['input_compat'])
 def test_extra_files_mixed_frameworks_and_build_config_refused(self):
  for b in [dict(blobs(),**{'tool.py':b''}),dict(blobs(),**{'flow.py':b''}),dict(blobs(),**{'foundry-agent.json':b'{}'}),dict(blobs(),**{'pyproject.toml':blobs()['pyproject.toml'].replace(b'[]',b'["crewai==1.15.30"]')})]:
   not_pure(self,b)
  with self.assertRaises(Blocked):profile.detect(dict(blobs(),**{'flow.py':b''}))  # another framework's marker: no SDK entry either
 def test_field_mutation_guard_removal_and_extra_candidate_files_refused(self):
  b=blobs();_,c,_=profile.propose(b,1024)
  for changed in [dict(c,**{'agent.py':c['agent.py'].replace(b'UNAPPROVED',b'APPROVED')}),dict(c,**{'agent.py':c['agent.py'].replace(raw.guard(1024).encode(),b'')}),dict(c,**{'agent.py':c['agent.py'].replace(b'> 1024',b'> 9999')}),dict(c,**{'extra':b''})]:
   with self.assertRaisesRegex(Blocked,'CANDIDATE_BYTES_CHANGED'):profile.recheck(b,changed,1024)
  not_pure(self,c)
 def test_wrong_oracle_limit_and_duplicate_fields_refused(self):
  b=blobs();cases=json.loads(b['fixtures.json']);cases[0]['expected']['review']='APPROVED'
  not_pure(self,dict(b,**{'fixtures.json':canonical(cases)}),'BASELINE_ORACLE_FAILED')
  with self.assertRaisesRegex(Blocked,'FIXTURE_EXCEEDS_LIMIT'):profile.propose(b,1)
  for n in (True,0,10001,'4'):
   with self.assertRaisesRegex(Blocked,'INPUT_LIMIT_INVALID'):profile.propose(b,n)
  b['agent.py']=b'def agent(state):\n    return {"a":"first","a":"last"}\n'
  not_pure(self,b,'DUPLICATE_OUTPUT_KEY')
 def test_malformed_source_layout_metadata_fixture_and_value_budgets(self):
  for n,v in [('agent.py',b'\xff'),('agent.py',b'def agent(state): return {"answer":"x"}\n'),('agent.py',b'def agent(state):\n    return\n'),('pyproject.toml',b'project=7'),('fixtures.json',b'{}'),('fixtures.json',b'not json')]:
   not_pure(self,dict(blobs(),**{n:v}))
  for n,v in [('agent.py',b'\xff'),('pyproject.toml',b'project=7'),('fixtures.json',b'{}'),('fixtures.json',b'not json')]:
   with self.assertRaises(Blocked):profile.detect(dict(blobs(),**{n:v}))  # unreadable for every profile
  b=blobs();b['agent.py']=b'def agent(state):\n    return {"answer":"'+b'x'*1001+b'"}\n'
  not_pure(self,b,'LITERAL_BUDGET')
 def test_original_crlf_comments_and_multiline_return_are_preserved(self):
  b=blobs();b['agent.py']=b'# Authored notice\r\n'+b['agent.py'].replace(b'\n',b'\r\n')
  _,c,_=profile.propose(b,1024);self.assertEqual(c['agent.py'].replace(raw.guard(1024).encode(),b'',1),b['agent.py']);profile.recheck(b,c,1024)
  b=blobs();b['agent.py']=b['agent.py'].replace(b'{"answer":',b'{\n        "answer":')
  _,c,_=profile.propose(b,1024);profile.recheck(b,c,1024)
 def test_raw_profile_binds_product_revision(self):
  from platform_candidate_v014 import engine
  old=engine.read_file;pin=revision()
  with patch.object(engine,'read_file',side_effect=lambda p:old(p)+b'\n' if Path(p).name=='raw_profile.py' else old(p)):
   self.assertNotEqual(revision(),pin)
 def test_non_sdk_guidance_and_disabled_runtime_actions(self):
  from platform_candidate_v014.tests_desktop_guidance import FacilitiesNextAction
  for lang in ('en','ko'):
   ui,row=FacilitiesNextAction().ui(lang,raw.PROFILE);ui.render()
   self.assertIn('unsupported' if lang=='en' else '미지원',ui.next.get())
   self.assertNotIn('Static SDK source',ui.next.get())
   for key in ('sdk_run','sdk_link'):self.assertEqual(ui.widgets[key].configure.call_args.kwargs['state'],'disabled')

class RawLifecycleTests(unittest.TestCase):
 def test_real_approval_export_reopen_and_repinned_package_contradictions(self):
  with tempfile.TemporaryDirectory(prefix='foundry-raw-') as tmp:
   base=Path(tmp);before=blobs();write_blobs(base/'input',before);eng=Engine(base/'store')
   try:
    row=eng.prepare(base/'input',1024);job=row['id']
    with self.assertRaisesRegex(Blocked,'EXACT_CONFIRMATION_REQUIRED'):eng.approve(job,'APPROVE wrong')
    with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):eng.apply(job)
    eng.approve(job,'APPROVE '+row['plan_hash'],eng.review(job)['token']);eng.apply(job);eng.verify(job);eng.export(job,base/'package');final=eng.get(job)
    package=inventory(base/'package');self.assertEqual(len(package),13)  # 11 + runtime-policy.json + signing-request.json
    self.assertEqual(consumer.consume(base/'package',final['export_pins'])['profile'],raw.PROFILE)
    for action in (lambda:eng.run_sdk_check(job,base/'venv',base/'wheels'),lambda:eng.link_sdk_check(job,base/'sdk-result')):
     with self.assertRaisesRegex(Blocked,'SDK_CHECK_UNSUPPORTED_PROFILE'):action()
    self.assertEqual(eng.sdk_checks(job),[])
    with patch.object(sdk_delivery,'environment',side_effect=AssertionError('SDK reached')),self.assertRaisesRegex(Blocked,'SDK_CHECK_UNSUPPORTED_PROFILE'):
     sdk_delivery.check(base/'package',final['export_pins'],base/'venv',base/'wheels',base/'sdk-out')
    self.assertFalse((base/'sdk-out').exists())
   finally:eng.close()
   eng=Engine(base/'store')
   try:
    now=eng.get(job)
    for k in ('id','state','plan_hash','report_hash','export_path','export_pins','exports'):self.assertEqual(now[k],final[k])
    self.assertFalse(eng.approvals)
   finally:eng.close()
   for name,document,change,code in [('schema','manifest.json',lambda d:d.update(schema='foundry-independent-sdk-tool-source/1'),'MANIFEST_SHAPE_UNSUPPORTED'),('authority','handoff.json',lambda d:d.update(approval_granted=True),'AUTHORITY_INFLATION'),('contract','handoff.json',lambda d:d['task'].update(input_contract='anything'),'HANDOFF_BINDING_MISMATCH'),('runtime','handoff.json',lambda d:d['acceptance'].update(native_sdk_execution='PASS'),'LIMITATION_DROPPED')]:
    altered=dict(package);doc=json.loads(altered[document]);change(doc);altered[document]=canonical(doc)
    man=json.loads(altered['manifest.json']);man['files']={n:digest(v) for n,v in altered.items() if n!='manifest.json'};altered['manifest.json']=canonical(man)
    pins=dict(final['export_pins'],manifest_sha256=digest(altered['manifest.json']),tree_sha256=tree_digest(altered));write_blobs(base/name,altered)
    with self.assertRaisesRegex(Blocked,code):consumer.consume(base/name,pins)
   self.assertEqual(inventory(base/'input'),before);self.assertEqual(inventory(base/'package'),package)

if __name__=='__main__':unittest.main(verbosity=2)
