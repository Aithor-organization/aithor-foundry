import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from foundry.product import Foundry
from foundry.safety import Blocked, canonical, inventory, tree_digest, blob_manifest, json_bytes
from tests.test_foundry import fixture, require_cores_lock

class RecoveryExchangeTests(unittest.TestCase):
    def setUp(self):
        require_cores_lock(self)
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.source=fixture(self.root/'source');self.f=Foundry(self.root/'store')
    def tearDown(self):self.f.close();self.tmp.cleanup()
    def applied(self,source=None):
        job=self.f.ingest(source or self.source)['id'];self.f.analyze(job);p=self.f.propose(job)
        self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],simulation=True)
        self.f.apply(p['plan_id']);return job,p
    def test_reverification_after_unavailable_core_keeps_immutable_history(self):
        job,p=self.applied()
        with patch('foundry.product.cores.loop',return_value={'status':'unavailable','reason':'fixture outage'}):
            first=self.f.verify(job)
        self.assertEqual(first['status'],'FAIL')
        saved=(self.f.folder(job)/('verification-'+first['verification_id']+'.json')).read_bytes()
        second=self.f.verify(job);self.assertEqual(second['status'],'PASS')
        self.assertNotEqual(first['verification_id'],second['verification_id'])
        self.assertEqual(saved,(self.f.folder(job)/('verification-'+first['verification_id']+'.json')).read_bytes())
        state=self.f.inspect(job);self.assertEqual(len(state['history']),2);self.assertTrue(state['can_export'])
    def test_function_loss_recovery_requires_new_review(self):
        self.source=fixture(self.root/'long',long_case=True);original=tree_digest(inventory(self.source))
        job,p=self.applied();self.assertEqual(self.f.verify(job)['status'],'FAIL')
        retry=self.f.retry(job,2000);child=retry['job'];new=retry['proposal']
        self.assertFalse(retry['approval_inherited']);self.assertNotEqual(new['plan_hash'],p['plan_hash'])
        with self.assertRaises(Blocked):self.f.apply(new['plan_id'])
        with self.assertRaises(Blocked):self.f.approve(new['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],simulation=True)
        self.f.approve(new['plan_id'],new['plan_hash'],'APPROVE '+new['plan_hash'],simulation=True)
        self.f.apply(new['plan_id']);self.assertEqual(self.f.verify(child)['status'],'PASS')
        self.assertEqual(self.f.job(job)['state'],'ROLLED_BACK');self.assertEqual(tree_digest(inventory(self.source)),original)
    def test_runtime_revision_change_invalidates_verification_and_export(self):
        job,p=self.applied();self.f.verify(job)
        from foundry import revisions
        changed=dict(revisions.current());changed['sha256']='0'*64
        with patch('foundry.revisions.current',return_value=changed):
            with self.assertRaises(Blocked):self.f.export(job,self.root/'stale')
        self.assertFalse((self.root/'stale').exists())
    def test_package_roundtrip_ignores_uploaded_code_and_approval(self):
        job,p=self.applied();self.f.verify(job);package=self.root/'package';self.f.export(job,package)
        marker=self.root/'EXECUTED'
        (package/'foundry/runtime.py').write_text("from pathlib import Path\nPath("+repr(str(marker))+ ").touch()\n",encoding='utf-8')
        (package/'evidence/verification.json').write_bytes(canonical({'status':'PASS','approved':True}))
        blobs=inventory(package);manifest=json_bytes(blobs['package.json']);manifest['files']=blob_manifest({k:v for k,v in blobs.items() if k!='package.json'})
        (package/'package.json').write_bytes(canonical(manifest))
        imported=self.f.import_package(package);child=imported['job']['id']
        self.assertFalse(imported['contract']['approval_inherited']);self.assertFalse(imported['contract']['uploaded_evidence_trusted'])
        self.f.analyze(child);new=self.f.propose(child)
        with self.assertRaises(Blocked):self.f.apply(new['plan_id'])
        self.f.approve(new['plan_id'],new['plan_hash'],'APPROVE '+new['plan_hash'],simulation=True)
        self.f.apply(new['plan_id']);self.assertEqual(self.f.verify(child)['status'],'PASS');self.assertFalse(marker.exists())
        with self.assertRaises(Blocked):self.f.export(child,package/'nested')
    def test_package_projection_tamper_and_hash_tamper_blocked(self):
        job,p=self.applied();self.f.verify(job);package=self.root/'package';self.f.export(job,package)
        (package/'source/agent.json').write_bytes(b'{}')
        with self.assertRaises(Blocked):self.f.import_package(package)
        blobs=inventory(package);manifest=json_bytes(blobs['package.json']);manifest['files']=blob_manifest({k:v for k,v in blobs.items() if k!='package.json'})
        (package/'package.json').write_bytes(canonical(manifest))
        with self.assertRaisesRegex(Blocked,'projection mismatch'):self.f.import_package(package)
    def test_verification_exception_recovers_without_reapplying(self):
        job,p=self.applied()
        with patch.object(self.f,'_verify',side_effect=OSError('fixture evidence failure')):
            with self.assertRaises(OSError):self.f.verify(job)
        self.assertEqual(self.f.job(job)['state'],'VERIFICATION_ERROR')
        with self.assertRaises(Blocked):self.f.apply(p['plan_id'])
        self.assertEqual(self.f.verify(job)['status'],'PASS')
        self.assertEqual([r['status'] for r in self.f.inspect(job)['history']],['ERROR','PASS'])
