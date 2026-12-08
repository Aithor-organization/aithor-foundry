import json
import os
import tempfile
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from foundry.product import Foundry
from foundry.safety import Blocked, canonical, inventory, tree_digest, json_bytes
from foundry.runtime import PROFILE
from foundry import cores

def fixture(path, long_case=False):
    path.mkdir()
    config={'profile':PROFILE,'steps':[{'op':'upper','value':''}],
            'policy':{'max_input_chars':10000,'blocked_tools':[],'approval_required':False}}
    (path/'agent.json').write_bytes(canonical(config))
    cases=[{'input':'hello','expected':'HELLO'},{'input':'한글 a','expected':'한글 A'}]
    if long_case: cases.append({'input':'a'*1200,'expected':'A'*1200})
    (path/'golden.json').write_bytes(canonical(cases))
    return path

CORES_LOCK=Path(__file__).resolve().parents[1]/'cores.lock.json'
def require_cores_lock(case):
    # Private installation input, intentionally absent from the repository (docs/LOCAL_SETUP.md).
    if not CORES_LOCK.is_file():case.skipTest('PRIVATE_INSTALL_INPUT_ABSENT: cores.lock.json not installed; core-backed Foundry tests did not run (not a pass)')

class FoundryTests(unittest.TestCase):
    def setUp(self):
        require_cores_lock(self)
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.source=fixture(self.root/'source'); self.f=Foundry(self.root/'store')
    def tearDown(self): self.f.close();self.tmp.cleanup()
    def proposal(self):
        job=self.f.ingest(self.source)['id'];self.f.analyze(job)
        return job,self.f.propose(job)
    def approved(self):
        job,p=self.proposal()
        self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],actor='test_fixture',simulation=True)
        return job,p
    def test_end_to_end_real_cores_and_original_immutable(self):
        original=tree_digest(inventory(self.source));job,p=self.approved()
        self.f.apply(p['plan_id']);report=self.f.verify(job)
        self.assertEqual(report['shield']['status'],'observed',report['shield'])
        self.assertEqual(report['loop']['status'],'observed',report['loop'])
        self.assertEqual(report['status'],'PASS',report)
        self.assertEqual(report['compiler']['status'],'unavailable')
        self.f.export(job,self.root/'package')
        self.assertEqual(tree_digest(inventory(self.source)),original)
        self.assertTrue((self.root/'package/studio-exchange.json').is_file())
    def test_arbitrary_source_is_not_executed_or_exported(self):
        (self.source/'evil.py').write_text("raise RuntimeError('DO NOT IMPORT')\n")
        job,p=self.approved();self.f.apply(p['plan_id']);r=self.f.verify(job)
        self.assertIn('evil.py',r['opaque_paths']);self.assertEqual(r['status'],'FAIL')
        with self.assertRaises(Blocked):self.f.export(job,self.root/'bad')
    def test_path_traversal_zip(self):
        for name in ['../escape','/absolute','C:/escape','CON','x:ads']:
            z=self.root/'bad.zip'
            with zipfile.ZipFile(z,'w') as a:a.writestr(name,b'x')
            with self.assertRaises(Blocked):inventory(z)
        # Windows ZipInfo normalizes backslash while writing; inject actual hostile
        # filename bytes in both local and central headers, without extraction.
        with zipfile.ZipFile(z,'w') as a:a.writestr('a/b',b'x')
        z.write_bytes(z.read_bytes().replace(b'a/b',b'a\\b'))
        with self.assertRaises(Blocked):inventory(z)
    def test_loop_measured_regression(self):
        r=cores.loop(0,0)
        self.assertEqual(r['status'],'observed')
        self.assertEqual(r['raw']['report']['summary']['status'],'block')
        self.assertIn('QUALITY_REGRESSION',[f['code'] for f in r['raw']['report']['findings']])
    def test_rollback_quarantines_and_preserves_original(self):
        original=tree_digest(inventory(self.source));job,p=self.approved()
        self.f.apply(p['plan_id']);self.f.rollback(job)
        self.assertEqual(self.f.job(job)['state'],'ROLLED_BACK')
        self.assertTrue((self.f.folder(job)/'candidate.quarantined').is_dir())
        self.assertEqual(tree_digest(inventory(self.source)),original)
        with self.assertRaises(Blocked):self.f.verify(job)
    def test_real_bounded_worker_timeout(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            cores.process([sys.executable,'-I','-c','import time; time.sleep(1)'],{},deadline=.1)
    def test_post_rename_failure_can_quarantine(self):
        original=tree_digest(inventory(self.source));job,p=self.approved()
        with self.assertRaises(OSError):self.f.apply(p['plan_id'],fail_at='after_rename')
        self.assertEqual(self.f.job(job)['state'],'FAILED')
        self.f.rollback(job)
        self.assertTrue((self.f.folder(job)/'candidate.quarantined').is_dir())
        self.assertEqual(tree_digest(inventory(self.source)),original)
    def test_symlink_zip(self):
        z=self.root/'link.zip'
        entry=zipfile.ZipInfo('link');entry.create_system=3;entry.external_attr=0o120777<<16
        with zipfile.ZipFile(z,'w') as a:a.writestr(entry,'outside')
        with self.assertRaises(Blocked):inventory(z)
    def test_archive_bomb(self):
        z=self.root/'bomb.zip'
        with zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED) as a:a.writestr('repeat.txt',b'x'*200000)
        with self.assertRaises(Blocked):inventory(z)
    def test_collision_zip(self):
        z=self.root/'collision.zip'
        with zipfile.ZipFile(z,'w') as a:a.writestr('File',b'a');a.writestr('file',b'b')
        with self.assertRaises(Blocked):inventory(z)
    def test_safe_zip(self):
        z=self.root/'source.zip'
        with zipfile.ZipFile(z,'w') as a:
            for p in self.source.iterdir():a.write(p,p.name)
        self.assertEqual(tree_digest(inventory(z)),tree_digest(inventory(self.source)))
    def test_hardlink(self):
        try:os.link(self.source/'agent.json',self.source/'other.json')
        except OSError as e:self.skipTest(str(e))
        with self.assertRaises(Blocked):inventory(self.source)
    def test_reparse_detection_without_permission_creation(self):
        import stat
        info=type('Info',(),{'st_mode':stat.S_IFDIR,'st_file_attributes':0x400})()
        with patch('pathlib.Path.lstat',return_value=info):
            with self.assertRaises(Blocked):inventory(self.source)
    def test_no_approval_and_external_approval_not_trusted(self):
        (self.source/'approval.json').write_text('{"approved":true}')
        job,p=self.proposal()
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
        with self.assertRaises(Blocked):self.f.approve(p['plan_id'],'forged','APPROVE forged')
    def test_approval_replay_and_duplicate_apply(self):
        job,p=self.approved()
        with self.assertRaises(Blocked):self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'])
        self.f.apply(p['plan_id'])
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
    def test_expiry(self):
        job,p=self.approved()
        self.f.db.execute('UPDATE plans SET expires=0');self.f.db.commit()
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
    def test_source_change_after_approval(self):
        job,p=self.approved();(self.source/'agent.json').write_text('{}')
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
    def test_snapshot_tamper(self):
        job,p=self.approved();(self.f.folder(job)/'snapshot/agent.json').write_text('{}')
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
    def test_candidate_tamper(self):
        job,p=self.approved();self.f.apply(p['plan_id'])
        (self.f.folder(job)/'candidate/agent.json').write_text('{}')
        with self.assertRaises(Blocked):self.f.verify(job)
    def test_evidence_tamper(self):
        job,p=self.approved();self.f.apply(p['plan_id']);self.f.verify(job)
        (self.f.folder(job)/'verification.json').write_text('{"status":"PASS"}')
        with self.assertRaises(Blocked):self.f.export(job,self.root/'bad')
    def test_function_loss(self):
        self.f.close();self.tmp.cleanup();self.setUp()
        (self.source/'golden.json').write_bytes(canonical([{'input':'a'*1200,'expected':'A'*1200}]))
        job,p=self.approved();self.f.apply(p['plan_id']);r=self.f.verify(job)
        self.assertEqual(r['status'],'FAIL')
        with self.assertRaises(Blocked):self.f.export(job,self.root/'bad')
    def test_apply_failure_no_retry_original_preserved(self):
        before=tree_digest(inventory(self.source));job,p=self.approved()
        with self.assertRaises(OSError):self.f.apply(p['plan_id'],fail_at='after_stage')
        self.assertEqual(self.f.job(job)['state'],'FAILED')
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
        self.assertEqual(tree_digest(inventory(self.source)),before)
    def test_interrupted_apply_recovery(self):
        job,p=self.approved()
        self.f.db.execute("UPDATE jobs SET state='APPLYING' WHERE id=?",(job,));self.f.db.commit()
        self.f.close();self.f=Foundry(self.root/'store')
        self.assertEqual(self.f.job(job)['state'],'FAILED_RECOVERY_REQUIRED')
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
    def test_zero_or_manipulated_golden(self):
        (self.source/'golden.json').write_text('[]');job,p=self.approved();self.f.apply(p['plan_id'])
        with self.assertRaises(Blocked):self.f.verify(job)
    def test_duplicate_json(self):
        with self.assertRaises(Blocked):json_bytes(b'{"approved":false,"approved":true}')
    def test_core_pin_change_denied(self):
        r=self.root/'core';r.mkdir();(r/'x.js').write_text('old')
        with self.assertRaises(Blocked):cores.check_pack({'path':str(r),'extensions':['.js'],'files':{'x.js':'bad'}})

if __name__=='__main__':unittest.main()
