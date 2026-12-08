from unittest.mock import patch
import os
from tests import test_recovery_exchange as recovery
from foundry.product import Foundry
from foundry.safety import Blocked, canonical, inventory, tree_digest

class IndependentReviewRegressionTests(recovery.RecoveryExchangeTests):
    def package(self):
        job,p=self.applied();self.f.verify(job);path=self.root/'package';self.f.export(job,path);return path
    def approve_import(self,path):
        job=self.f.import_package(path)['job']['id'];self.f.analyze(job);p=self.f.propose(job)
        self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],simulation=True);self.f.apply(p['plan_id']);return job
    def test_import_protection_survives_two_fresh_reviews(self):
        package=self.package();original=tree_digest(inventory(package));job=self.approve_import(package)
        for _ in range(2):
            with patch('foundry.product.cores.loop',return_value={'status':'unavailable'}):self.f.verify(job)
            retry=self.f.retry(job);job=retry['job'];p=retry['proposal']
            self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],simulation=True);self.f.apply(p['plan_id']);self.f.verify(job)
            with self.assertRaises(Blocked):self.f.export(job,package/'nested')
            self.assertEqual(tree_digest(inventory(package)),original)
    def test_parent_alias_cannot_export_into_source_store_or_package(self):
        package=self.package();job=self.approve_import(package);self.f.verify(job)
        alias=self.root/'alias';alias.mkdir();original=tree_digest(inventory(package))
        for target in ('package','store'):
            with self.assertRaises(Blocked):self.f.export(job,alias/'..'/target/'nested')
            self.assertFalse((self.root/target/'nested').exists());self.f.verify(job)
        with self.assertRaises(Blocked):self.f.export(job,alias/'..'/'package'/'source'/'nested')
        self.assertEqual(tree_digest(inventory(package)),original)
        with self.assertRaises(Blocked):self.f.ingest(alias/'..'/'store')
    def test_export_claim_blocks_concurrent_rollback_and_verification(self):
        job,p=self.applied();self.f.verify(job);other=Foundry(self.root/'store');real=inventory;probes=[]
        def observe(path):
            value=real(path)
            if path==self.f.folder(job)/'candidate':
                for action in (other.rollback,other.verify):
                    with self.assertRaises(Blocked):action(job)
                    probes.append(action.__name__)
            return value
        try:
            with patch('foundry.product.inventory',side_effect=observe):self.f.export(job,self.root/'out')
            self.assertEqual(probes,['rollback','verify']);self.assertEqual(self.f.job(job)['state'],'EXPORTED')
        finally:other.close()
    def test_verification_claim_blocks_concurrent_export_and_quarantine(self):
        job,p=self.applied();self.f.verify(job);other=Foundry(self.root/'store')
        from foundry import cores
        real=cores.loop;observed=[]
        def probe(*args):
            with self.assertRaises(Blocked):other.rollback(job)
            with self.assertRaises(Blocked):other.export(job,self.root/'bad')
            observed.append(True);return real(*args)
        try:
            with patch('foundry.product.cores.loop',side_effect=probe):self.f.verify(job)
            self.assertEqual(observed,[True]);self.assertEqual(self.f.job(job)['state'],'READY_PROFILE_EXPORT')
        finally:other.close()
    def test_stale_verification_state_read_cannot_resurrect_quarantine(self):
        job,p=self.applied();other=Foundry(self.root/'store');real=self.f.job;once=[]
        def stale(ident):
            row=real(ident)
            if ident==job and not once:once.append(True);other.rollback(job)
            return row
        try:
            with patch.object(self.f,'job',side_effect=stale):
                with self.assertRaises(Blocked):self.f.verify(job)
            self.assertEqual(real(job)['state'],'ROLLED_BACK')
            self.assertEqual(self.f.db.execute('SELECT count(*) FROM verification_leases').fetchone()[0],0)
        finally:other.close()
    def test_import_rejects_aba_projection_snapshot_mismatch(self):
        package=self.package();real=self.f.ingest;source=package/'source/golden.json';saved=source.read_bytes()
        def substitute(path):
            source.write_bytes(canonical([{'input':'changed','expected':'CHANGED'}]))
            try:return real(path)
            finally:source.write_bytes(saved)
        with patch.object(self.f,'ingest',side_effect=substitute):
            with self.assertRaisesRegex(Blocked,'validated package projection'):self.f.import_package(package)
        self.assertEqual(self.f.list_jobs()[0]['state'],'IMPORT_FAILED')
    def test_partial_export_is_recorded_and_explicitly_reverified(self):
        job,p=self.applied();self.f.verify(job);partial=self.root/'partial'
        def fail(destination,blobs):destination.mkdir();(destination/'partial.txt').write_text('fixture');raise OSError('disk fixture')
        with patch('foundry.product.write_blobs',side_effect=fail):
            with self.assertRaises(OSError):self.f.export(job,partial)
        state=self.f.inspect(job);self.assertEqual(state['job']['state'],'EXPORT_FAILED');self.assertEqual(state['exports'][0]['status'],'ERROR')
        self.assertEqual(state['exports'][0]['destination'],str(partial));self.assertTrue(partial.exists())
        self.f.verify(job);self.f.export(job,self.root/'fresh');self.assertEqual(self.f.job(job)['state'],'EXPORTED')
    def test_delayed_dead_export_recovery_cannot_delete_new_live_claim(self):
        job,p=self.applied();self.f.verify(job)
        self.f.db.execute('INSERT INTO candidate_leases VALUES(?,?,?)',(job,-123,'export'))
        self.f.db.execute("UPDATE jobs SET state='EXPORTING' WHERE id=?",(job,));self.f.db.commit()
        holders=[];once=[]
        def liveness(pid):
            if pid!=-123:return True
            if not once:
                once.append(True);other=Foundry(self.root/'store');holders.append(other)
                other.verify(job)
                gate=other.candidate_operation(job,'export',('READY_PROFILE_EXPORT',));gate.__enter__();holders.append(gate)
            return False
        recovered=None
        try:
            with patch('foundry.product.process_alive',side_effect=liveness):recovered=Foundry(self.root/'store')
            self.assertEqual(recovered.job(job)['state'],'EXPORTING')
            self.assertEqual(recovered.db.execute('SELECT owner_pid FROM candidate_leases WHERE job=?',(job,)).fetchone()[0],os.getpid())
        finally:
            if len(holders)>1:holders[1].__exit__(None,None,None)
            if holders:holders[0].close()
            if recovered:recovered.close()
    def test_delayed_dead_verification_recovery_preserves_new_live_run(self):
        job,p=self.applied()
        self.f.db.execute('INSERT INTO verification_leases VALUES(?,?)',(job,-123))
        self.f.db.execute("UPDATE jobs SET state='VERIFYING' WHERE id=?",(job,));self.f.db.commit()
        holders=[];once=[]
        def liveness(pid):
            if pid!=-123:return True
            if not once:
                once.append(True);other=Foundry(self.root/'store');holders.append(other)
                # Seed the exact live in-progress state, without faking a PASS.
                with other.db:
                    other.db.execute('INSERT INTO verification_leases VALUES(?,?)',(job,os.getpid()))
                    other.db.execute("INSERT INTO verification_runs VALUES('live-review-fixture',?,'RUNNING',NULL,1,NULL)",(job,))
                    other.db.execute("UPDATE jobs SET state='VERIFYING' WHERE id=?",(job,))
            return False
        recovered=None
        try:
            with patch('foundry.product.process_alive',side_effect=liveness):recovered=Foundry(self.root/'store')
            self.assertEqual(recovered.job(job)['state'],'VERIFYING')
            self.assertEqual(recovered.db.execute("SELECT status FROM verification_runs WHERE id='live-review-fixture'").fetchone()[0],'RUNNING')
            self.assertEqual(recovered.db.execute('SELECT owner_pid FROM verification_leases WHERE job=?',(job,)).fetchone()[0],os.getpid())
        finally:
            if holders:holders[0].close()
            if recovered:recovered.close()
    def test_output_inventory_failure_never_records_export_complete(self):
        job,p=self.applied();self.f.verify(job);output=self.root/'output';real=inventory
        def fail(path):
            if path==output:raise OSError('fixture final output inspection failed')
            return real(path)
        with patch('foundry.product.inventory',side_effect=fail):
            with self.assertRaises(OSError):self.f.export(job,output)
        state=self.f.inspect(job);self.assertEqual(state['job']['state'],'EXPORT_FAILED');self.assertEqual(state['exports'][0]['status'],'ERROR')
    def test_delayed_apply_recovery_cannot_resurrect_completed_quarantine(self):
        job,p=self.applied();self.f.db.execute("UPDATE jobs SET state='APPLYING' WHERE id=?",(job,))
        self.f.db.execute('UPDATE operations SET owner_pid=? WHERE job=?',(-123,job));self.f.db.commit()
        once=[];holders=[]
        def liveness(pid):
            if pid!=-123:return True
            if not once:
                once.append(True);other=Foundry(self.root/'store');holders.append(other);other.rollback(job)
            return False
        recovered=None
        try:
            with patch('foundry.product.process_alive',side_effect=liveness):recovered=Foundry(self.root/'store')
            self.assertEqual(recovered.job(job)['state'],'ROLLED_BACK')
            self.assertEqual(recovered.db.execute('SELECT status FROM operations WHERE job=?',(job,)).fetchone()[0],'ROLLED_BACK')
        finally:
            if holders:holders[0].close()
            if recovered:recovered.close()
    def test_written_output_tamper_cannot_be_recorded_complete(self):
        job,p=self.applied();self.f.verify(job);output=self.root/'output';real=inventory
        def tamper(path):
            if path==output:(output/'agent.json').write_bytes(b'{}')
            return real(path)
        with patch('foundry.product.inventory',side_effect=tamper):
            with self.assertRaisesRegex(Blocked,'planned export bytes'):self.f.export(job,output)
        state=self.f.inspect(job);self.assertEqual(state['job']['state'],'EXPORT_FAILED');self.assertEqual(state['exports'][0]['status'],'ERROR')

for _name in recovery.RecoveryExchangeTests.__dict__:
    if _name.startswith('test_') and _name not in IndependentReviewRegressionTests.__dict__:setattr(IndependentReviewRegressionTests,_name,None)
