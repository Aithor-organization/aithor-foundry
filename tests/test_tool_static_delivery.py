"""SDK-free exact source-profile regressions reused from the reviewed tool candidate.
The delivery tests below use real local process identity and unavailable cores; no SDK or GUI runs.
"""
import contextlib
import hashlib
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from foundry.safety import Blocked, canonical, inventory, tree_digest, write_blobs
from platform_candidate_v014 import profile, tool_profile
from platform_candidate_v014.engine import Engine
from platform_candidate_v014.dependencies import cores, pure
from tests.test_cloud_pure_logic import graph_blobs


def tool_blobs(target='pydantic-ai', expression='"TAG:" + state["input"].upper()'):
    spec = tool_profile.TARGETS[target]
    values = ['', 'hello', '한글 Mix', 'Straße']
    return {
        'tool.py': (spec['import'] + '\n\nasync def transform(state: dict) -> dict:\n'
                    '    return {"answer": ' + expression + '}\n\n' + spec['binding'] + '\n').encode(),
        'pyproject.toml': ('[project]\nname="authored-tool"\nversion="0.1.0"\n'
                           'dependencies=["' + spec['dependency'] + '"]\n').encode(),
        'fixtures.json': canonical([{'id': str(i), 'input': {'input': v},
                                    'expected': {'answer': 'TAG:' + v.upper()}}
                                   for i, v in enumerate(values)]),
    }


class ToolSourceProfileTests(unittest.TestCase):
    def test_supported_platform_actual_dispatch_and_unchanged_expression(self):
        for target, spec in tool_profile.TARGETS.items():
            with self.subTest(target=target):
                before = tool_blobs(target); snapshot = copy.deepcopy(before)
                admitted, after, diff = profile.propose(before, 1024)
                checked = profile.recheck(before, after, 1024)
                self.assertEqual(before, snapshot)
                self.assertEqual(admitted['profile'], spec['profile'])
                self.assertEqual(admitted['version'], spec['version'])
                self.assertFalse(admitted['source_imported_or_executed'])
                self.assertEqual(admitted['analysis']['input_boundary'], 'MISSING_EXACT_STATE_TYPE_KEYS_AND_LENGTH_GUARD')
                self.assertEqual(checked['status'], 'PASS_STATIC_DELIVERY')
                self.assertEqual(checked['native_sdk_execution'], 'NOT_RUN')
                self.assertEqual({k for k in before if before[k] != after[k]}, {'tool.py'})
                self.assertIn('Foundry input contract rejected', diff)
                self.assertIn(before['tool.py'].splitlines()[3], after['tool.py'])

    def test_new_guard_and_business_tampering_are_rejected(self):
        before = tool_blobs(); _, after, _ = profile.propose(before, 1024)
        for old, new in [(b'.upper()', b'.lower()'), (b'> 1024', b'> 9999'),
                         (b'type(state) is not dict', b'False')]:
            bad = dict(after, **{'tool.py': after['tool.py'].replace(old, new)})
            with self.subTest(old=old), self.assertRaisesRegex(Blocked, 'CANDIDATE_BYTES_CHANGED'):
                profile.recheck(before, bad, 1024)

    def test_function_loss_control_is_detected(self):
        admitted = profile.detect(tool_blobs())
        old = admitted['pure_source'].encode()
        result = pure.compare(old, old.replace(b'.upper()', b'.lower()'),
                              json.loads(tool_blobs()['fixtures.json']))
        self.assertEqual(result['status'], 'FUNCTION_LOSS')

    def test_misleading_platform_and_version_or_extra_dependencies_refused(self):
        before = tool_blobs()
        wrong = tool_blobs()
        wrong['tool.py'] = b'from google.adk.tools import FunctionTool\n\nasync def transform(state: dict) -> dict:\n    return {"answer": "TAG:" + state["input"].upper()}\n\ntool = FunctionTool(func=transform)\n' 
        wrong['pyproject.toml'] = before['pyproject.toml']
        with self.assertRaisesRegex(Blocked, 'TOOL_BINDING_UNSUPPORTED'):
            profile.detect(wrong)
        for deps in ['pydantic-ai-slim==2.63.0', 'pydantic-ai==2.64.0', 'google-adk==2.9.2']:
            bad = dict(before, **{'pyproject.toml': before['pyproject.toml'].replace(b'pydantic-ai-slim==2.64.0', deps.encode())})
            with self.subTest(deps=deps), self.assertRaisesRegex(Blocked, 'TOOL_VERSION_OR_DEPENDENCIES_UNSUPPORTED'):
                profile.detect(bad)

    def test_general_agents_effects_and_dynamic_binding_are_not_supported(self):
        before = tool_blobs()
        sources = [b'from pydantic_ai import Agent\nagent = Agent("provider:model")\n',
                   before['tool.py'] + b'raise RuntimeError("MUST_NOT_EXECUTE")\n',
                   before['tool.py'].replace(b'state["input"].upper()', b'__import__("os").getcwd()'),
                   before['tool.py'].replace(b'FunctionToolset([transform])', b'FunctionToolset([transform], retries=4)'),
                   before['tool.py'].replace(b'async def transform', b'@external\nasync def transform'),
                   before['tool.py'].replace(b'return {"answer":', b'await external()\n    return {"answer":')]
        for source in sources:
            changed = dict(before, **{'tool.py': source})
            with self.subTest(source=source[:60]):
                with self.assertRaises(Blocked): profile.tool_backend(changed).detect(changed)  # never the exact tool profile
                try: admitted = profile.detect(changed)
                except Blocked: continue
                # A whole agent object is what the sealed SDK entry profile takes; it is never reviewed as a pure tool.
                self.assertEqual((admitted['profile'], admitted['entry_facts']['name']), (profile.sdk_entry_profile.PROFILE, 'agent'))

    def test_unsupported_file_sets_and_opaque_values_refused(self):
        for change in [{'extra.py': b''}, {'graph.py': b''}, {'tool.py': 'not bytes'}, {'tool.py': b'please improve my agent'}]:
            with self.subTest(change=change), self.assertRaises(Blocked):
                profile.detect(dict(tool_blobs(), **change))

    def test_input_limit_and_fixture_oracle_checked(self):
        for value in [True, None, '1000', [], 0, 10001]:
            with self.subTest(limit=value), self.assertRaisesRegex(Blocked, 'INPUT_LIMIT_INVALID'):
                profile.propose(tool_blobs(), value)
        with self.assertRaisesRegex(Blocked, 'FIXTURE_EXCEEDS_LIMIT'):
            profile.propose(tool_blobs(), 1)
        bad = tool_blobs(); rows = json.loads(bad['fixtures.json']); rows[0]['expected']['answer'] = 'WRONG'
        bad['fixtures.json'] = canonical(rows)
        with self.assertRaisesRegex(Blocked, 'BASELINE_ORACLE_FAILED'):
            profile.detect(bad)

    def test_malformed_metadata_is_typed_refusal(self):
        for value in [b'project=7', b'project=true', b'[project]\nname=7\nversion="0.1"\ndependencies=["pydantic-ai-slim==2.64.0"]', b'not toml']:
            with self.subTest(value=value), self.assertRaises(Blocked):
                profile.detect(dict(tool_blobs(), **{'pyproject.toml': value}))

    def test_existing_langgraph_dispatch_not_relabelled(self):
        old = graph_blobs(); admission, after, _ = profile.propose(old, 1024)
        self.assertEqual(admission['profile'], profile.PROFILE)
        self.assertEqual(admission['platform'], 'LangGraph Python')
        self.assertEqual(profile.recheck(old, after, 1024)['status'], 'PASS_STATIC_DELIVERY')


    def test_exact_supported_targets_and_unknown_versions_refused(self):
        self.assertEqual(set(tool_profile.TARGETS), {'pydantic-ai', 'google-adk'})
        bad = tool_blobs()
        bad['pyproject.toml'] = bad['pyproject.toml'].replace(b'pydantic-ai-slim==2.64.0', b'google-adk==2.13.1')
        with self.assertRaisesRegex(Blocked, 'TOOL_VERSION_OR_DEPENDENCIES_UNSUPPORTED'):
            profile.detect(bad)

    def test_line_endings_preserve_original_return_and_other_files(self):
        for ending in (b'\n', b'\r\n'):
            before = tool_blobs(); before['tool.py'] = before['tool.py'].replace(b'\n', ending)
            original = copy.deepcopy(before); _, after, _ = profile.propose(before, 1024)
            self.assertEqual(before, original)
            self.assertIn(b'    return {"answer": "TAG:" + state["input"].upper()}' + ending, after['tool.py'])
            self.assertEqual(after['pyproject.toml'], before['pyproject.toml'])
            self.assertEqual(after['fixtures.json'], before['fixtures.json'])
            self.assertEqual(profile.recheck(before, after, 1024)['status'], 'PASS_STATIC_DELIVERY')

    def test_malformed_utf8_json_and_layout_are_typed_refusals(self):
        base = tool_blobs()
        variants = [dict(base, **{'tool.py': b'\xff'}), dict(base, **{'fixtures.json': b'not json'}),
                    dict(base, **{'fixtures.json': b'{}'}),
                    dict(base, **{'tool.py': base['tool.py'].replace(b'\n    return ', b' return ')}),
                    dict(base, **{'tool.py': base['tool.py'].replace(b'    return ', b'\treturn ')})]
        for bad in variants:
            with self.subTest(keys=list(bad)), self.assertRaises(Blocked):
                profile.detect(bad)

    def test_guarded_candidate_cannot_be_readmitted_as_original(self):
        _, after, _ = profile.propose(tool_blobs(), 1024)
        with self.assertRaises(Blocked): profile.detect(after)

    def test_other_file_and_extra_file_candidate_tamper_refused(self):
        before = tool_blobs(); _, after, _ = profile.propose(before, 1024)
        for bad in [dict(after, **{'pyproject.toml': after['pyproject.toml'] + b'\n'}),
                    dict(after, **{'extra.py': b'pass'})]:
            with self.assertRaisesRegex(Blocked, 'CANDIDATE_BYTES_CHANGED'):
                profile.recheck(before, bad, 1024)

    def test_exact_fixture_bound_and_second_expression(self):
        before = tool_blobs(expression='"prefix:" + state["input"].lower()')
        rows = json.loads(before['fixtures.json'])
        for row in rows: row['expected']['answer'] = 'prefix:' + row['input']['input'].lower()
        before['fixtures.json'] = canonical(rows); bound=max(len(row['input']['input']) for row in rows)
        _, after, _ = profile.propose(before, bound)
        self.assertEqual(profile.recheck(before, after, bound)['input_guard']['max_chars'], bound)
        with self.assertRaisesRegex(Blocked, 'FIXTURE_EXCEEDS_LIMIT'): profile.propose(before, bound-1)



class ToolRecoveredEngineGuardTests(unittest.TestCase):
    """Recovered lifecycle coverage with real process identity and isolated stores."""

    @contextlib.contextmanager
    def owned_engine(self, target='google-adk'):
        with tempfile.TemporaryDirectory(prefix='foundry-recovered-tool-guard-') as temporary:
            root = Path(temporary)
            source = root / 'input'
            original = tool_blobs(target)
            write_blobs(source, original)
            engine = Engine(root / 'store')
            try:
                yield engine, root, source
            finally:
                engine.close()
                self.assertEqual(inventory(source), original)

    def test_google_adk_expired_approval_refuses_apply(self):
        with self.owned_engine() as (engine, root, source):
            row = engine.prepare(source, 1024)
            job = row['id']
            self.assertEqual(row['payload']['profile'], tool_profile.TARGETS['google-adk']['profile'])
            principal = engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token'])
            self.assertEqual(engine.approvals[job], (row['plan_hash'], principal['subject_fingerprint']))
            with patch('platform_candidate_v014.engine.time.time', return_value=row['payload']['expires'] + 1):
                with self.assertRaisesRegex(Blocked, 'APPROVAL_UNAVAILABLE_OR_EXPIRED'):
                    engine.apply(job)
            self.assertEqual(engine.get(job)['state'], 'APPROVED')
            self.assertFalse((engine.folder(job) / 'candidate').exists())
            self.assertFalse((engine.folder(job) / 'staging').exists())

    def test_google_adk_guard_tamper_fails_recheck(self):
        with self.owned_engine() as (engine, root, source):
            row = engine.prepare(source, 1024)
            job = row['id']
            self.assertEqual(row['payload']['profile'], tool_profile.TARGETS['google-adk']['profile'])
            engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token'])
            engine.apply(job)
            candidate = engine.folder(job) / 'candidate/tool.py'
            original = candidate.read_bytes()
            self.assertIn(b'> 1024', original)
            altered = original.replace(b'> 1024', b'> 9999')
            self.assertNotEqual(altered, original)
            candidate.write_bytes(altered)
            with self.assertRaisesRegex(Blocked, 'CANDIDATE_BYTES_CHANGED'):
                engine.verify(job)
            self.assertEqual(engine.get(job)['state'], 'RECHECK_FAILED')
            self.assertIsNone(engine.get(job)['report_hash'])
            with self.assertRaisesRegex(Blocked, 'REPORT_UNAVAILABLE_OR_CHANGED'):
                engine.export(job, root / 'export')
            self.assertFalse((root / 'export').exists())

    def test_tool_profile_byte_drift_refuses_approval_creation(self):
        from platform_candidate_v014 import engine as implementation
        for target in tool_profile.TARGETS:
            with self.subTest(target=target), self.owned_engine(target) as (engine, root, source):
                row = engine.prepare(source, 1024)
                job = row['id']
                read = implementation.read_file
                seen = []

                def changed_read(path):
                    raw = read(path)
                    if Path(path) == Path(tool_profile.__file__):
                        seen.append(str(path))
                        return raw + b'\n'
                    return raw

                # Model source-byte drift at the read boundary, without editing runtime code.
                with patch.object(implementation, 'read_file', side_effect=changed_read):
                    with self.assertRaisesRegex(Blocked, 'PRODUCT_REVISION_CHANGED'):
                        engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token'])
                self.assertTrue(seen)
                self.assertNotIn(job, engine.approvals)
                self.assertEqual(engine.get(job)['state'], 'REVIEW_REQUIRED')
                self.assertFalse((engine.folder(job) / 'candidate').exists())


class ToolStaticDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from platform_candidate_v014 import consumer
        cls.temp=tempfile.TemporaryDirectory(prefix='foundry-tool-delivery-')
        cls.root=Path(cls.temp.name); cls.packages={}
        try:
            for target in tool_profile.TARGETS:
                for task in ('review','case_tags'):
                    name=target+'-'+task; base=cls.root/name; base.mkdir()
                    expr='"Review draft:" + state["input"]' if task=='review' else '"TAG:" + state["input"].upper() + "/" + state["input"].lower()'
                    blobs=tool_blobs(target,expr);cases=json.loads(blobs['fixtures.json'])
                    for c in cases:
                        v=c['input']['input'];c['expected']={'answer':'Review draft:'+v if task=='review' else 'TAG:'+v.upper()+'/'+v.lower()}
                    blobs['fixtures.json']=canonical(cases);write_blobs(base/'input',blobs)
                    engine=Engine(base/'store')
                    try:
                        row=engine.prepare(base/'input',1024);job=row['id']
                        with cls._refuses('EXACT_CONFIRMATION_REQUIRED'):engine.approve(job,'APPROVE wrong')
                        with cls._refuses('APPROVAL_UNAVAILABLE'):engine.apply(job)
                        engine.approve(job,'APPROVE '+row['plan_hash'],engine.review(job)['token']);engine.apply(job);engine.verify(job)
                        engine.export(job,base/'package');final=engine.get(job)
                        check=engine.run_sdk_check(job,base/'absent-venv',base/'absent-wheels')  # a reviewed SDK target: refused at the environment with how to prepare it; nothing ran
                        assert (check['outcome'],check['native_sdk_execution'])==('REJECTED','NOT_RUN') and 'SDK_ENVIRONMENT_MISSING' in check['code'] and 'separately prepared CPython 3.14 venv and wheelhouse matching the '+target+' lock' in check['code'] and 'sdk_prepare' not in check['code'],check
                        with cls._refuses('SDK_RESULT_FOLDER_MISSING'):engine.link_sdk_check(job,base/'absent-result')
                        assert [c['outcome'] for c in engine.sdk_checks(job)]==['REJECTED']
                        assert consumer.consume(base/'package',final['export_pins'])['profile']==tool_profile.TARGETS[target]['profile']
                    finally:engine.close()
                    engine=Engine(base/'store')
                    try:
                        current=engine.get(job)
                        assert all(current[k]==final[k] for k in ('id','state','plan_hash','report_hash','export_path','export_pins','exports'))
                        assert not engine.approvals and inventory(base/'input')==blobs
                    finally:engine.close()
                    cls.packages[name]=(base/'package',final['export_pins'],inventory(base/'package'))
        except BaseException:
            cls.temp.cleanup();raise
    @staticmethod
    @contextlib.contextmanager
    def _refuses(code):
        try:yield
        except Blocked as e:
            if code not in str(e):raise
        else:raise AssertionError('expected refusal: '+code)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def altered(self,name,document,change,pattern):
        from platform_candidate_v014 import consumer
        from platform_candidate_v014.dependencies import digest
        directory,pins,original=self.packages[name];blobs=dict(original)
        value=json.loads(blobs[document]);change(value);blobs[document]=canonical(value)
        manifest=json.loads(blobs['manifest.json']);manifest['files']={n:digest(b) for n,b in blobs.items() if n!='manifest.json'};blobs['manifest.json']=canonical(manifest)
        newpins=dict(pins,manifest_sha256=digest(blobs['manifest.json']),tree_sha256=tree_digest(blobs))
        if document=='verification.json':newpins['report_sha256']=digest(blobs[document])
        if document=='plan.json':newpins['plan_sha256']=digest(blobs[document])
        dest=self.root/(self._testMethodName+'-'+name);write_blobs(dest,blobs)
        with self.assertRaisesRegex(Blocked,pattern):consumer.consume(dest,newpins)
    def test_four_workloads_reopen_and_static_consume(self):
        self.assertEqual(len(self.packages),4)
    def test_cross_platform_handoff_relabel_refused(self):
        for name in self.packages:self.altered(name,'handoff.json',lambda d:d.update(source_platform='LangGraph Python'),'HANDOFF_BINDING_MISMATCH')
    def test_profile_plan_relabel_refused(self):
        self.altered('pydantic-ai-review','plan.json',lambda d:d.update(profile=tool_profile.TARGETS['google-adk']['profile']),'PLAN_BINDING_MISMATCH')
    def test_sdk_completion_cannot_be_inflated(self):
        self.altered('pydantic-ai-review','handoff.json',lambda d:d['acceptance'].update(native_sdk_execution='PASS'),'LIMITATION_DROPPED')
    def test_tool_report_metadata_cannot_be_relabelled(self):
        self.altered('google-adk-review','verification.json',lambda d:d.update(platform='PydanticAI Python'),'REPORT_RECHECK_MISMATCH')
    def test_tool_revision_is_bound(self):
        from platform_candidate_v014 import engine
        real=engine.read_file;before=engine.revision()
        with patch.object(engine,'read_file',side_effect=lambda p:real(p)+b'\n' if Path(p).name=='tool_profile.py' else real(p)):
            self.assertNotEqual(engine.revision(),before)
    def test_sdk_checker_refuses_a_missing_environment_before_the_child(self):
        from platform_candidate_v014 import sdk_delivery
        for name,(directory,pins,_) in self.packages.items():
            output=self.root/('sdk-must-not-exist-'+name)
            with patch.object(sdk_delivery,'run_child',side_effect=AssertionError('child started')),self.assertRaisesRegex(Blocked,'SDK_ENVIRONMENT_MISSING'):
                sdk_delivery.check(directory,pins,self.root/'absent-venv',self.root/'absent-wheels',output)
            self.assertFalse(output.exists())
    def test_gui_guidance_offers_the_installed_sdk_check_without_opening_a_window(self):
        from platform_candidate_v014.tests_desktop_guidance import FacilitiesNextAction
        for key_name,target in tool_profile.TARGETS.items():
            for lang in ('ko','en'):
                ui,row=FacilitiesNextAction().ui(lang,target['profile']);ui.render()
                self.assertIn(key_name+' venv',ui.next.get());self.assertNotIn('sdk_prepare',ui.next.get());self.assertIn('미지원' if lang=='ko' else 'unsupported',ui.next.get())  # Studio conversion only
                for key in ('sdk_run','sdk_link'):self.assertEqual(ui.widgets[key].configure.call_args.kwargs['state'],'normal')
                body=ui.text.insert.call_args.args[1];self.assertIn('Installed '+key_name+' SDK: NOT_RUN',body);self.assertNotIn('sdk_prepare',body)

if __name__=='__main__':unittest.main(verbosity=2)
