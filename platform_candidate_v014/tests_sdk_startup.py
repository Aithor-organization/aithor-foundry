"""Inert startup/path mutations; no fixture interpreter or marker is executed."""
import copy,json,os,re,shutil,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
from . import sdk_delivery as sdk, tests as helpers
from .dependencies import Blocked,canonical,digest
from .engine import Engine
from . import review_view

EVIDENCE=None  # set to a folder to keep each test's rejection evidence; None = system temp, removed after the test
@unittest.skipIf(sys.platform == 'win32', 'the installed-SDK check is Linux only; these cases use a POSIX venv layout')
class StartupTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.mkdtemp(prefix=self._testMethodName+'-',dir=EVIDENCE))
        if EVIDENCE is None:self.addCleanup(shutil.rmtree,self.root,ignore_errors=True)
        self.venv,self.house,self.lock=helpers.Tests.fake_sdk(self)
        self.cfg=self.venv/'pyvenv.cfg';self.site=self.venv/'lib/python3.14/site-packages'
    def view(self):return sdk.environment(self.venv,self.lock,self.house)
    def reject(self, mutate, expected):
        before=self.view();mutate()
        with patch.object(sdk.subprocess,'Popen',side_effect=AssertionError('NO_EXEC')) as child:
            with self.assertRaisesRegex(Blocked,expected) as caught:self.view()
        child.assert_not_called()
        (self.root/'rejection.json').write_text(json.dumps({'error':str(caught.exception),'SDK_child_calls':0,'marker_executed':False,'before':before},indent=2))
    def test_external_home(self):self.reject(lambda:self.cfg.write_text(re.sub(r'(?m)^home = .*$','home = /unapproved/runtime',self.cfg.read_text())),'HOME_MISMATCH')  # the base home differs by OS
    def test_bin_shadow_cfg(self):self.reject(lambda:(self.venv/'bin/pyvenv.cfg').write_text('home = /unapproved\n'),'SHADOW_CONFIG')
    def test_shadow_site_without_cfg(self):
        def change():
            p=self.venv/'bin/lib/python3.14/site-packages';p.mkdir(parents=True);(p/'sitecustomize.py').write_text('# inert\n')
        self.reject(change,'SHADOW_SITE')
    def test_pth(self):self.reject(lambda:(self.site/'extra.pth').write_text('# inert\n'),'STARTUP_HOOK')
    def test_package_sitecustomize(self):self.reject(lambda:(self.site/'sitecustomize').mkdir(),'STARTUP_HOOK')
    def test_usercustomize(self):self.reject(lambda:(self.site/'usercustomize.py').write_text('# inert\n'),'STARTUP_HOOK')
    def test_missing_home(self):self.reject(lambda:self.cfg.write_text('\n'.join(l for l in self.cfg.read_text().splitlines() if not l.startswith('home = '))+'\n'),'HOME_MISMATCH')
    def test_duplicate_home(self):self.reject(lambda:self.cfg.write_text(self.cfg.read_text()+'home = /usr/bin\n'),'NOT_A_VENV')
    def test_cfg_symlink(self):
        def change():self.cfg.rename(self.root/'oldcfg');self.cfg.symlink_to(self.root/'oldcfg')
        self.reject(change,'NOT_A_VENV')
    def test_site_parent_symlink(self):
        def change():
            lib=self.venv/'lib/python3.14';lib.rename(self.root/'otherlib');lib.symlink_to(self.root/'otherlib')
        self.reject(change,'PATH_LINK')
    def test_python_external_intermediate_link(self):
        def change():
            p=self.venv/'bin/python';target=p.resolve();p.unlink();middle=self.root/'middle';middle.symlink_to(target);p.symlink_to(middle)
        self.reject(change,'INTERPRETER_LINK')
    def test_python_target_changed(self):
        def change():
            p=self.venv/'bin/python';p.unlink();p.symlink_to('/bin/false')
        self.reject(change,'INTERPRETER_MISMATCH')
    def test_pth_path_override(self):self.reject(lambda:(self.venv/'bin/python._pth').write_text('# inert\n'),'PATH_OVERRIDE')
    def test_lib64_retarget(self):
        def change():(self.venv/'lib64').symlink_to(self.root)
        self.reject(change,'LIB64')
    def test_cfg_bytes_recorded_without_inventing_old_evidence(self):
        a=self.view();self.cfg.write_text(self.cfg.read_text()+'prompt = harmless\n');b=self.view()
        self.assertNotEqual(a['startup']['cfg_sha256'],b['startup']['cfg_sha256'])
        self.assertEqual(b['startup']['site'],str(self.site));self.assertEqual(b['startup']['cfg_sha256'],digest(self.cfg.read_bytes()))
    def test_python313_normal_shape_and_runtime_overrides_without_execution(self):
        v=self.root/'cp313';binary=self.root/'runtime/bin/python3.13';binary.parent.mkdir(parents=True);binary.write_bytes(b'not executable')
        (v/'bin').mkdir(parents=True);(v/'bin/python3.13').symlink_to(binary);(v/'bin/python').symlink_to('python3.13');(v/'lib/python3.13/site-packages').mkdir(parents=True)
        cfg={'home':str(binary.parent),'executable':str(binary),'version':'3.13.16','include-system-site-packages':'false'};raw=canonical(cfg)
        self.assertEqual(sdk.startup_contract(v,'3.13',cfg,raw)['site'],str(v/'lib/python3.13/site-packages'))
        for p,reason in [(binary.parent/'python3.13._pth','PATH_OVERRIDE'),(binary.parent/'pyvenv.cfg','BASE_VENV_CONFIG')]:
            p.write_text('# inert\n')
            try:
                with self.assertRaisesRegex(Blocked,reason):sdk.startup_contract(v,'3.13',cfg,raw)
            finally:p.unlink()
    def test_engine_rejection_is_not_run_and_reopen_preserves_attempt(self):
        source=helpers.fixtures(self.root);engine=Engine(self.root/'store')
        try:
            r=engine.prepare(source);job=r['id'];engine.approve(job,'APPROVE '+r['plan_hash'],engine.review(job)['token']);engine.apply(job);engine.verify(job);engine.export(job,self.root/'package')
            (self.venv/'bin/pyvenv.cfg').write_text('home = /unapproved\n')
            with patch.object(sdk,'LOCK',self.root/'unused'),patch.object(sdk.sdk_targets,'lock_path',return_value=self.root/'lock'),patch.object(sdk.subprocess,'Popen',side_effect=AssertionError('NO_EXEC')):
                (self.root/'lock').write_bytes(self.lock);result=engine.run_sdk_check(job,self.venv,self.house)
            self.assertEqual(result['outcome'],'REJECTED');self.assertEqual(result['native_sdk_execution'],'NOT_RUN');self.assertEqual(result['events'],['STARTED','RESULT']);self.assertFalse(Path(result['folder']).exists())
            old=engine.sdk_checks(job);engine.close();engine=Engine(self.root/'store');self.assertEqual(engine.sdk_checks(job),old)
            (self.root/'engine-rejected.json').write_text(json.dumps(result,indent=2))
        finally:engine.close()
    def test_manual_help_has_no_unsupported_preparation_command(self):
        row={'payload':{'profile':sdk.profile.PROFILE},'export_path':'/fixture','export_pins':{'tree_sha256':'a'*64}}
        text=review_view.sdk_text(None,row,[])
        self.assertIn('separately prepared',text);self.assertNotIn('sdk_prepare',text)
    def test_managed_help_refers_to_job_pack_binding(self):
        row={'payload':{'profile':sdk.profile.PROFILE},'export_path':'/fixture','export_pins':{'tree_sha256':'a'*64}}
        text=review_view.sdk_text(types.SimpleNamespace(pack_inputs=lambda:None),row,[])
        self.assertIn('current-job environment binding',text);self.assertNotIn('sdk_prepare',text)
    def test_other_sdk_help_reports_missing_integration_resources(self):
        target=sdk.sdk_targets.get('openai-agents');row={'payload':{'profile':target['profile']},'export_path':'/fixture','export_pins':{'tree_sha256':'a'*64}}
        text=review_view.sdk_text(types.SimpleNamespace(pack_inputs=lambda:None),row,[])
        self.assertIn('not included',text);self.assertNotIn('sdk_prepare',text)

    def test_pre_spawn_revalidation_changed_and_missing_config(self):
        env=self.view();sdk.revalidate_startup(env,'3.14')
        self.cfg.write_text(self.cfg.read_text()+'prompt = changed\n')
        with self.assertRaisesRegex(Blocked,'CHANGED_AFTER_CHECK'):sdk.revalidate_startup(env,'3.14')
        self.cfg.unlink()
        with self.assertRaisesRegex(Blocked,'UNAVAILABLE_BEFORE_START'):sdk.revalidate_startup(env,'3.14')
    def test_pre_spawn_revalidation_shadow_hook(self):
        env=self.view();(self.site/'sitecustomize.py').write_text('# inert\n')
        with self.assertRaisesRegex(Blocked,'STARTUP_HOOK'):sdk.revalidate_startup(env,'3.14')

    def test_new_receipt_startup_hash_and_legacy_without_invented_evidence(self):
        from .tests_sdk_record import child_out
        from .profile import propose
        from .dependencies import inventory
        source=helpers.fixtures(self.root);engine=Engine(self.root/'store')
        try:
            row=engine.prepare(source);job=row['id'];engine.approve(job,'APPROVE '+row['plan_hash'],engine.review(job)['token']);engine.apply(job);engine.verify(job);engine.export(job,self.root/'package')
            before=inventory(source);out=child_out(before,propose(before,1000)[1]);lock=self.root/'lock';lock.write_bytes(self.lock)
            meta={'exit_code':0,'duration_seconds':0,'stdout':b'{}','stderr':b''}
            with patch.object(sdk.sdk_targets,'lock_path',return_value=lock),patch.object(sdk,'run_child',return_value=(out,meta)) as child:
                result=engine.run_sdk_check(job,self.venv,self.house)
            child.assert_called_once();receipt=json.loads(Path(result['file']).read_text(encoding='utf-8'))
            self.assertEqual(result['outcome'],'PASS_INSTALLED_SDK_FIXTURES')
            self.assertEqual(receipt['child']['startup_sha256'],digest(canonical(receipt['environment']['startup'])))
            self.assertIsNone(sdk.receipt_contradiction(receipt))
            changed=copy.deepcopy(receipt);changed['environment']['startup']['cfg_sha256']='0'*64
            self.assertEqual(sdk.receipt_contradiction(changed),'startup evidence mismatch')
            missing=copy.deepcopy(receipt);del missing['child']['startup_sha256']
            self.assertEqual(sdk.receipt_contradiction(missing),'startup evidence mismatch')
            legacy=copy.deepcopy(receipt);del legacy['child']['startup_sha256'];del legacy['environment']['startup']
            self.assertIsNone(sdk.receipt_contradiction(legacy))
        finally:engine.close()
