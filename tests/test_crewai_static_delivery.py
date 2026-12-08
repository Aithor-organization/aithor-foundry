"""Owned-IR CrewAI source tests. No metadata gate, Flow, SDK, vendor DSL or model runs."""
import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from platform_candidate_v014 import profile,crewai_flow_profile as crew,consumer,sdk_delivery
from platform_candidate_v014.engine import Engine,revision
from platform_candidate_v014.dependencies import Blocked,canonical,inventory,write_blobs,digest,tree_digest,pure,ROOT
from foundry.review import return_adapter,package_consumer

WORKLOADS={
 'purchase_review':{'expression':'"Purchase request review:\\n" + self.state["payload"]["input"] + "\\nNo order placed; approval pending."',
  'cases':[('part_case','Request abC-17, quantity 02.','Purchase request review:\nRequest abC-17, quantity 02.\nNo order placed; approval pending.'),
           ('quoted_command','Quote: "APPROVE NOW"\r\nBudget unverified.','Purchase request review:\nQuote: "APPROVE NOW"\r\nBudget unverified.\nNo order placed; approval pending.'),
           ('unicode','시험 부품 / Straße / e\u0301','Purchase request review:\n시험 부품 / Straße / e\u0301\nNo order placed; approval pending.'),
           ('empty','','Purchase request review:\n\nNo order placed; approval pending.')]},
 'asset_index':{'expression':'"INDEX:" + self.state["payload"]["input"].upper() + "|alias:" + self.state["payload"]["input"].lower()',
  'cases':[('asset_id','aB-20','INDEX:AB-20|alias:ab-20'),('unicode_expansion','Straße','INDEX:STRASSE|alias:straße'),
           ('mixed_language','장비 Mix','INDEX:장비 MIX|alias:장비 mix'),('empty','','INDEX:|alias:')]}}

def blobs(task='purchase_review'):
    job=WORKLOADS[task]
    return {'flow.py':crew.TEMPLATE.replace('        return ""','        return '+job['expression']).encode(),
            'sdk_admission.py':crew.metadata_gate(),
            'pyproject.toml':('[project]\nname="'+task.replace('_','-')+'"\nversion="0.1.0"\nrequires-python=">=3.10,<3.14"\ndependencies=["crewai==1.15.30"]\n').encode(),
            'fixtures.json':canonical([{'id':i,'input':{'input':v},'expected':{'answer':out}} for i,v,out in job['cases']])}

class CrewFlowProfile(unittest.TestCase):
    def test_distinct_workloads_and_two_source_guard_locations(self):
        for task in WORKLOADS:
            b=blobs(task);a,after,diff=profile.propose(b,1024);r=profile.recheck(b,after,1024)
            self.assertEqual(a['profile'],crew.PROFILE);self.assertEqual(r['status'],'PASS_STATIC_DELIVERY')
            raw=after['flow.py'].replace(crew.guard(1024).encode(),b'',1).replace(b'        _foundry_payload_guard(self.state["payload"])\n',b'',1).replace(b'    _foundry_payload_guard(payload)\n',b'',1)
            self.assertEqual(raw,b['flow.py']);self.assertEqual(after['sdk_admission.py'],b['sdk_admission.py'])
            for case in json.loads(b['fixtures.json']):self.assertEqual(pure.evaluate(a['pure_source'].encode(),case['input']),case['expected'])
            self.assertEqual(crew.input_contract(1024)['SDK_argument_envelope'],{'inputs':{'payload':{'input':'string'}}})
    def test_sdk_gate_source_cannot_be_changed_or_omitted(self):
        for b in [dict(blobs(),**{'sdk_admission.py':b'def require_runtime_metadata(): pass\n'}),{n:v for n,v in blobs().items() if n!='sdk_admission.py'}]:
            with self.assertRaises(Blocked):profile.detect(b)
    def test_import_gate_order_and_nested_payload_wrapper_are_exact(self):
        for old,new in [(b'require_runtime_metadata()\n',b''),(b'inputs={"payload": payload}',b'inputs=payload'),(b'from crewai.flow.flow import Flow, start',b'from crewai.flow.flow import Flow, start, listen')]:
            b=blobs();b['flow.py']=b['flow.py'].replace(old,new)
            with self.assertRaisesRegex(Blocked,'CREW_FLOW_BINDING_UNSUPPORTED|CREW_FLOW_SHAPE_UNSUPPORTED'):profile.detect(b)
    def test_extra_flow_methods_and_decorators_refused(self):
        for suffix in ['    def second(self):\n        return "effect"\n\n','    @start()\n    def second(self):\n        return "extra"\n\n']:
            b=blobs();b['flow.py']=b['flow.py'].replace(b'def run(payload):',suffix.encode()+b'def run(payload):')
            with self.assertRaisesRegex(Blocked,'CREW_FLOW_SHAPE_UNSUPPORTED'):profile.detect(b)
    def test_state_path_and_free_names_cannot_expand_under_lowering(self):
        for expr in ['self.state["input"]','self.state["payload"]["id"]','state["input"]','payload["input"]','self.state.get("payload")']:
            b=blobs();b['flow.py']=b['flow.py'].replace(WORKLOADS['purchase_review']['expression'].encode(),expr.encode())
            with self.assertRaises(Blocked):profile.detect(b)
    def test_effects_await_and_dynamic_business_code_refused(self):
        for expr in ['open("out","w").write("x")','Crew().kickoff()','self.state["payload"]["input"].encode()','await agent.run()']:
            b=blobs();b['flow.py']=b['flow.py'].replace(WORKLOADS['purchase_review']['expression'].encode(),expr.encode())
            with self.assertRaises(Blocked):profile.detect(b)
    def test_version_python_range_and_mixed_dependencies_refused(self):
        for old,new in [(b'1.15.30',b'1.15.27'),(b'>=3.10,<3.14',b'>=3.10'),(b'"crewai==1.15.30"',b'"crewai==1.15.30","openai-agents==0.23.1"')]:
            b=blobs();b['pyproject.toml']=b['pyproject.toml'].replace(old,new)
            with self.assertRaisesRegex(Blocked,'CREW_VERSION_OR_DEPENDENCIES_UNSUPPORTED'):profile.detect(b)
    def test_oracle_limit_and_bare_return_fail_closed(self):
        b=blobs();cases=json.loads(b['fixtures.json']);cases[0]['expected']['answer']='wrong'
        with self.assertRaisesRegex(Blocked,'BASELINE_ORACLE_FAILED'):profile.detect(dict(b,**{'fixtures.json':canonical(cases)}))
        with self.assertRaisesRegex(Blocked,'INPUT_LIMIT_INVALID'):profile.propose(b,True)
        with self.assertRaisesRegex(Blocked,'FIXTURE_EXCEEDS_LIMIT'):profile.propose(b,1)
        b['flow.py']=b['flow.py'].replace(('return '+WORKLOADS['purchase_review']['expression']).encode(),b'return')
        with self.assertRaisesRegex(Blocked,'CREW_FLOW_RETURN_REQUIRED'):profile.detect(b)
    def test_candidate_guard_and_metadata_mutation_refused(self):
        before=blobs();_,after,_=profile.propose(before,1024)
        for changed in [dict(after,**{'flow.py':after['flow.py'].replace(b'    _foundry_payload_guard(payload)\n',b'')}),dict(after,**{'flow.py':after['flow.py'].replace(b'        _foundry_payload_guard(self.state["payload"])\n',b'')}),dict(after,**{'sdk_admission.py':after['sdk_admission.py']+b'\n'})]:
            with self.assertRaisesRegex(Blocked,'CANDIDATE_BYTES_CHANGED'):profile.recheck(before,changed,1024)
        with self.assertRaises(Blocked):profile.detect(after)
    def test_crlf_original_lines_and_metadata_bytes_preserved(self):
        before=blobs();before['flow.py']=before['flow.py'].replace(b'\n',b'\r\n');_,after,_=profile.propose(before,1024)
        raw=after['flow.py'].replace(crew.guard(1024).encode(),b'',1).replace(b'        _foundry_payload_guard(self.state["payload"])\n',b'',1).replace(b'    _foundry_payload_guard(payload)\n',b'',1)
        self.assertEqual(raw,before['flow.py']);profile.recheck(before,after,1024)
    def test_profile_and_reviewed_gate_source_bind_revision(self):
        from platform_candidate_v014 import engine
        original=engine.read_file;value=revision()
        for name in ('crewai_flow_profile.py','crewai_adapter.py'):
            with patch.object(engine,'read_file',side_effect=lambda p:original(p)+b'\n' if Path(p).name==name else original(p)):
                self.assertNotEqual(revision(),value)
    def test_gui_guidance_stays_static_without_a_window(self):
        from platform_candidate_v014.tests_desktop_guidance import FacilitiesNextAction
        for lang in ('en','ko'):
            ui,row=FacilitiesNextAction().ui(lang,crew.PROFILE);ui.render()
            self.assertIn('crewai venv',ui.next.get());self.assertNotIn('sdk_prepare',ui.next.get());self.assertIn('CPython 3.13',ui.next.get());self.assertIn('unsupported' if lang=='en' else '미지원',ui.next.get())  # Studio conversion only
            for key in ('sdk_run','sdk_link'):self.assertEqual(ui.widgets[key].configure.call_args.kwargs['state'],'normal')

class CrewFlowLifecycle(unittest.TestCase):
    def test_two_workloads_real_approval_export_reopen_and_consumer_refusals(self):
        with tempfile.TemporaryDirectory(prefix='foundry-crewai-static-') as tmp:
            root=Path(tmp)
            for task in WORKLOADS:
                base=root/task;base.mkdir();before=blobs(task);write_blobs(base/'input',before);engine=Engine(base/'store')
                try:
                    row=engine.prepare(base/'input',1024);job=row['id'];self.assertEqual(row['payload']['schema'],crew.PLAN_SCHEMA)
                    with self.assertRaisesRegex(Blocked,'EXACT_CONFIRMATION_REQUIRED'):engine.approve(job,'APPROVE wrong')
                    with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):engine.apply(job)
                    engine.approve(job,'APPROVE '+row['plan_hash'],engine.review(job)['token']);engine.apply(job);engine.verify(job);engine.export(job,base/'package');final=engine.get(job)
                    package=inventory(base/'package');self.assertEqual(len(package),15);self.assertEqual(json.loads(package['manifest.json'])['schema'],crew.PACKAGE_SCHEMA)  # 13 + runtime-policy.json + signing-request.json
                    accepted=consumer.consume(base/'package',final['export_pins']);self.assertEqual(accepted['profile'],crew.PROFILE)
                    check=engine.run_sdk_check(job,base/'venv',base/'wheels')  # a reviewed SDK target: refused at the environment with how to prepare it; nothing ran
                    assert (check['outcome'],check['native_sdk_execution'])==('REJECTED','NOT_RUN') and 'SDK_ENVIRONMENT_MISSING' in check['code'] and 'separately prepared CPython 3.13 venv and wheelhouse matching the crewai lock' in check['code'] and 'sdk_prepare' not in check['code'],check
                    with self.assertRaisesRegex(Blocked,'SDK_RESULT_FOLDER_MISSING'):engine.link_sdk_check(job,base/'result')
                    assert [c['outcome'] for c in engine.sdk_checks(job)]==['REJECTED']
                    with patch.object(sdk_delivery,'run_child',side_effect=AssertionError('SDK child started')),self.assertRaisesRegex(Blocked,'SDK_ENVIRONMENT_MISSING'):
                        sdk_delivery.check(base/'package',final['export_pins'],base/'venv',base/'wheels',base/'sdk-out')
                    self.assertFalse((base/'sdk-out').exists())
                finally:engine.close()
                engine=Engine(base/'store')
                try:
                    current=engine.get(job)
                    for k in ('id','state','plan_hash','report_hash','export_pins','export_path','exports'):self.assertEqual(current[k],final[k])
                    self.assertFalse(engine.approvals);self.assertEqual(inventory(base/'input'),before)
                finally:engine.close()
                for name,document,change,pattern in [
                    ('wrong_schema','manifest.json',lambda d:d.update(schema='foundry-independent-sdk-tool-source/1'),'MANIFEST_SHAPE_UNSUPPORTED'),
                    ('flat_contract','handoff.json',lambda d:d['task'].update(input_contract={'input':'string'}),'HANDOFF_BINDING_MISMATCH'),
                    ('fake_runtime','handoff.json',lambda d:d['acceptance'].update(native_sdk_execution='PASS'),'LIMITATION_DROPPED'),
                    ('platform','handoff.json',lambda d:d.update(source_platform='OpenAI Agents SDK Python'),'HANDOFF_BINDING_MISMATCH')]:
                    modified=dict(package);obj=json.loads(modified[document]);change(obj);modified[document]=canonical(obj)
                    manifest=json.loads(modified['manifest.json']);manifest['files']={n:digest(b) for n,b in modified.items() if n!='manifest.json'};modified['manifest.json']=canonical(manifest)
                    pins=dict(final['export_pins'],manifest_sha256=digest(modified['manifest.json']),tree_sha256=tree_digest(modified));write_blobs(base/name,modified)
                    with self.assertRaisesRegex(Blocked,pattern):consumer.consume(base/name,pins)
                self.assertEqual(inventory(base/'package'),package)

if __name__=='__main__':unittest.main(verbosity=2)
