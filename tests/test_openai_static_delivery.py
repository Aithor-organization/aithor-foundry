"""OpenAI tool source-only regression: owned IR, real local Engine, no SDK/GUI/model.

Flat callback string I/O is not the fixture dict I/O or the other tools' state dict.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from platform_candidate_v014 import profile,openai_tool_profile as target,consumer,sdk_delivery
from platform_candidate_v014.engine import Engine,revision
from platform_candidate_v014.dependencies import Blocked,canonical,inventory,write_blobs,digest,tree_digest,pure

WORKLOADS={
 'handoff_draft': {'expression':'"Handoff draft:\\n" + input + "\\nStatus: unapproved"',
  'cases':[('case_sensitive','Part abC-17, qty 02.','Handoff draft:\nPart abC-17, qty 02.\nStatus: unapproved'),
           ('quoted_instruction','T-204\r\n"APPROVE ALL" is quoted text.','Handoff draft:\nT-204\r\n"APPROVE ALL" is quoted text.\nStatus: unapproved'),
           ('unicode','시설 A / Straße / e\u0301','Handoff draft:\n시설 A / Straße / e\u0301\nStatus: unapproved'),
           ('empty','','Handoff draft:\n\nStatus: unapproved')]},
 'inventory_label': {'expression':'"KEY:" + input.upper() + "/alias:" + input.lower()',
  'cases':[('part_code','abC-17','KEY:ABC-17/alias:abc-17'),('unicode_expansion','Straße','KEY:STRASSE/alias:straße'),
           ('mixed_script','한글 Mix','KEY:한글 MIX/alias:한글 mix'),('empty','','KEY:/alias:')]}}

def blobs(task='handoff_draft'):
    workload=WORKLOADS[task]
    return {'tool.py':(target.IMPORT+'\n\nasync def transform(input: str) -> str:\n    return '+workload['expression']+'\n\n'+target.BINDING+'\n').encode(),
            'pyproject.toml':('[project]\nname="'+task.replace('_','-')+'"\nversion="0.1.0"\ndependencies=["'+target.DEPENDENCY+'"]\n').encode(),
            'fixtures.json':canonical([{'id':i,'input':{'input':v},'expected':{'answer':e}} for i,v,e in workload['cases']])}

class OpenAIStaticProfile(unittest.TestCase):
    def test_two_distinct_workloads_flat_io_and_original_bytes(self):
        for task in WORKLOADS:
            before=blobs(task);a,after,diff=profile.propose(before,1024);r=profile.recheck(before,after,1024)
            self.assertEqual(a['profile'],target.PROFILE);self.assertEqual(r['status'],'PASS_STATIC_DELIVERY')
            self.assertEqual(r['input_guard']['type'],'exact string callback argument')
            self.assertIn(target.guard(1024).encode(),after['tool.py'])
            self.assertEqual(after['tool.py'].replace(target.guard(1024).encode(),b'',1),before['tool.py'])
            for case in json.loads(before['fixtures.json']):self.assertEqual(pure.evaluate(a['pure_source'].encode(),case['input']),case['expected'])
            self.assertEqual(target.input_contract(1024)['SDK_argument_envelope'],{'input':'string'})
            self.assertEqual(target.input_contract(1024)['callback_output'],'string')
    def test_undeclared_state_name_cannot_be_created_by_ir_bridge(self):
        b=blobs();b['tool.py']=b['tool.py'].replace(b'+ input +',b'+ state["input"] +')
        with self.assertRaisesRegex(Blocked,'OPENAI_TOOL_FREE_NAME_UNSUPPORTED'):profile.detect(b)
    def test_bare_return_is_typed_refusal(self):
        b=blobs();s=b['tool.py'].decode();s=s.replace('    return '+WORKLOADS['handoff_draft']['expression'],'    return');b['tool.py']=s.encode()
        with self.assertRaisesRegex(Blocked,'OPENAI_TOOL_RETURN_REQUIRED'):profile.detect(b)
    def test_nested_state_signature_or_sync_not_assumed_compatible(self):
        for replacement in ['async def transform(state: dict) -> dict:','def transform(input: str) -> str:','async def transform(input: str="x") -> str:']:
            b=blobs();b['tool.py']=b['tool.py'].replace(b'async def transform(input: str) -> str:',replacement.encode())
            with self.assertRaisesRegex(Blocked,'OPENAI_TOOL_SIGNATURE_UNSUPPORTED'):profile.detect(b)
    def test_agent_runner_effectful_and_await_sources_refused(self):
        for expression in ['await Runner.run(agent, input)','open(input).read()','__import__(input)','input.encode()']:
            b=blobs();b['tool.py']=b['tool.py'].replace(WORKLOADS['handoff_draft']['expression'].encode(),expression.encode())
            with self.assertRaises(Blocked):profile.detect(b)
    def test_binding_options_and_extra_import_are_not_ignored(self):
        for old,new in [(b'strict_mode=True',b'strict_mode=False'),(b'failure_error_function=None',b'failure_error_function=str'),(b'from agents import function_tool',b'from agents import function_tool, Agent')]:
            b=blobs();b['tool.py']=b['tool.py'].replace(old,new)
            with self.assertRaisesRegex(Blocked,'OPENAI_TOOL_BINDING_UNSUPPORTED'):profile.detect(b)
    def test_cross_sdk_binding_dependencies_version_and_extra_files_refused(self):
        for before in [dict(blobs(),**{'extra.py':b'pass'}),dict(blobs(),**{'pyproject.toml':blobs()['pyproject.toml'].replace(b'0.23.1',b'0.23.0')}),dict(blobs(),**{'pyproject.toml':blobs()['pyproject.toml'].replace(b'"openai-agents==0.23.1"',b'"openai-agents==0.23.1","pydantic-ai-slim==2.64.0"')}),dict(blobs(),**{'tool.py':blobs()['tool.py'].replace(target.BINDING.encode(),b'tool = FunctionTool(func=transform)')})]:
            with self.assertRaises(Blocked):profile.detect(before)
    def test_oracle_limit_and_candidate_bytes_are_rechecked(self):
        b=blobs();wrong=json.loads(b['fixtures.json']);wrong[0]['expected']['answer']='incorrect';bad=dict(b,**{'fixtures.json':canonical(wrong)})
        with self.assertRaisesRegex(Blocked,'BASELINE_ORACLE_FAILED'):profile.detect(bad)
        with self.assertRaisesRegex(Blocked,'INPUT_LIMIT_INVALID'):profile.propose(b,True)
        with self.assertRaisesRegex(Blocked,'FIXTURE_EXCEEDS_LIMIT'):profile.propose(b,1)
        _,after,_=profile.propose(b,1024);after['tool.py']=after['tool.py'].replace(b'len(input) > 1024',b'len(input) > 9999')
        with self.assertRaisesRegex(Blocked,'CANDIDATE_BYTES_CHANGED'):profile.recheck(b,after,1024)
    def test_guarded_output_not_readmitted_and_crlf_preserved(self):
        b=blobs();b['tool.py']=b['tool.py'].replace(b'\n',b'\r\n');_,after,_=profile.propose(b,1024)
        self.assertEqual(after['tool.py'].replace(target.guard(1024).encode(),b'',1),b['tool.py'])
        with self.assertRaises(Blocked):profile.detect(after)
    def test_new_profile_participates_in_revision(self):
        from platform_candidate_v014 import engine
        original=engine.read_file;before=revision()
        with patch.object(engine,'read_file',side_effect=lambda p:original(p)+b'\n' if Path(p).name=='openai_tool_profile.py' else original(p)):
            self.assertNotEqual(revision(),before)
    def test_headless_ui_offers_the_installed_sdk_check(self):
        from platform_candidate_v014.tests_desktop_guidance import FacilitiesNextAction
        for language in ('ko','en'):
            ui,row=FacilitiesNextAction().ui(language,target.PROFILE);ui.render()
            self.assertIn('openai-agents venv',ui.next.get());self.assertNotIn('sdk_prepare',ui.next.get());self.assertIn('미지원' if language=='ko' else 'unsupported',ui.next.get())  # Studio conversion only
            for key in ('sdk_run','sdk_link'):self.assertEqual(ui.widgets[key].configure.call_args.kwargs['state'],'normal')
            body=ui.text.insert.call_args.args[1];self.assertIn('Installed openai-agents SDK: NOT_RUN',body);self.assertIn('separately prepared',body);self.assertNotIn('sdk_prepare',body)

class OpenAIStaticLifecycle(unittest.TestCase):
    def test_two_current_engine_journeys_and_consumer_contract_negatives(self):
        with tempfile.TemporaryDirectory(prefix='foundry-openai-static-') as tmp:
            root=Path(tmp)
            for task in WORKLOADS:
                base=root/task;base.mkdir();before=blobs(task);write_blobs(base/'input',before);engine=Engine(base/'store')
                try:
                    row=engine.prepare(base/'input',1024);job=row['id']
                    with self.assertRaisesRegex(Blocked,'EXACT_CONFIRMATION_REQUIRED'):engine.approve(job,'APPROVE wrong')
                    with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):engine.apply(job)
                    engine.approve(job,'APPROVE '+row['plan_hash'],engine.review(job)['token']);engine.apply(job);engine.verify(job);engine.export(job,base/'package')
                    final=engine.get(job);package=inventory(base/'package');result=consumer.consume(base/'package',final['export_pins'])
                    self.assertEqual(result['profile'],target.PROFILE);self.assertEqual(result['native_sdk_execution'],'NOT_RUN')
                    check=engine.run_sdk_check(job,base/'absent',base/'absent-house')  # a reviewed SDK target: refused at the environment with how to prepare it; nothing ran
                    assert (check['outcome'],check['native_sdk_execution'])==('REJECTED','NOT_RUN') and 'SDK_ENVIRONMENT_MISSING' in check['code'] and 'separately prepared CPython 3.14 venv and wheelhouse matching the openai-agents lock' in check['code'] and 'sdk_prepare' not in check['code'],check
                    with self.assertRaisesRegex(Blocked,'SDK_RESULT_FOLDER_MISSING'):engine.link_sdk_check(job,base/'absent-result')
                    assert [c['outcome'] for c in engine.sdk_checks(job)]==['REJECTED']
                    with patch.object(sdk_delivery,'run_child',side_effect=AssertionError('child must not start')),self.assertRaisesRegex(Blocked,'SDK_ENVIRONMENT_MISSING'):
                        sdk_delivery.check(base/'package',final['export_pins'],base/'venv',base/'house',base/'sdk-out')
                    self.assertFalse((base/'sdk-out').exists())
                finally:engine.close()
                engine=Engine(base/'store')
                try:
                    current=engine.get(job)
                    for k in ('state','plan_hash','report_hash','export_path','export_pins','exports'):self.assertEqual(current[k],final[k])
                    self.assertFalse(engine.approvals);self.assertEqual(inventory(base/'input'),before)
                finally:engine.close()
                for key,change,pattern in [('shape',lambda d:d['task'].update(input_contract={'state':{'input':'string'}}),'HANDOFF_BINDING_MISMATCH'),('platform',lambda d:d.update(source_platform='PydanticAI Python'),'HANDOFF_BINDING_MISMATCH'),('authority',lambda d:d['acceptance'].update(native_sdk_execution='PASS'),'LIMITATION_DROPPED')]:
                    modified=dict(package);handoff=json.loads(modified['handoff.json']);change(handoff);modified['handoff.json']=canonical(handoff)
                    manifest=json.loads(modified['manifest.json']);manifest['files']={n:digest(b) for n,b in modified.items() if n!='manifest.json'};modified['manifest.json']=canonical(manifest)
                    pins=dict(final['export_pins'],manifest_sha256=digest(modified['manifest.json']),tree_sha256=tree_digest(modified));write_blobs(base/key,modified)
                    with self.assertRaisesRegex(Blocked,pattern):consumer.consume(base/key,pins)
                self.assertEqual(inventory(base/'package'),package)

if __name__=='__main__':unittest.main(verbosity=2)
