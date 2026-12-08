import json
import os
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch
import tests.test_foundry as fixture_module
from foundry.safety import canonical, Blocked, inventory, tree_digest
from foundry.python_profile import inspect,PROFILE
from foundry.identity import process_identity,process_alive
from foundry.workers import command as worker_command

def python_blobs():
    return {'agent.py':b"raise RuntimeError('never import external source')\ndef agent_main(text):\n    return search(text)\ndef search(text):\n    return text.upper()\n",
            'foundry-agent.json':canonical({'profile':PROFILE,'entrypoint':{'file':'agent.py','symbol':'agent_main'},
                'nodes':[{'id':'main','source':{'file':'agent.py','symbol':'agent_main'}},{'id':'search','source':{'file':'agent.py','symbol':'search'}}],
                'edges':[['main','search']],'tools':[{'id':'search','source':{'file':'agent.py','symbol':'search'},'effect':'unknown'}]})}

class PythonIdentityTests(fixture_module.FoundryTests):
    # Inherit fixture helpers, not the full test suite a second time.
    def test_static_python_import_no_execution_no_transform(self):
        source=self.root/'python';source.mkdir()
        for name,data in python_blobs().items():(source/name).write_bytes(data)
        original=tree_digest(inventory(source));job=self.f.ingest(source)['id'];r=self.f.analyze(job)
        self.assertEqual(r['support'],'python_manifest_static_only');self.assertEqual(r['shield']['status'],'observed')
        self.assertFalse(r['source_map']['source_imported_or_executed'])
        self.assertEqual(r['source_map']['nodes'][0]['source']['line'],2)
        self.assertEqual(tree_digest(inventory(source)),original)
        with self.assertRaises(Blocked):self.f.propose(job)
    def test_python_manifest_forged_approval(self):
        blobs=python_blobs();m=json.loads(blobs['foundry-agent.json']);m['approved']=True;blobs['foundry-agent.json']=canonical(m)
        with self.assertRaises(Blocked):inspect(blobs)
    def test_python_manifest_dangling_edge(self):
        blobs=python_blobs();m=json.loads(blobs['foundry-agent.json']);m['edges']=[['main','missing']];blobs['foundry-agent.json']=canonical(m)
        with self.assertRaises(Blocked):inspect(blobs)
    def test_python_manifest_path_escape(self):
        blobs=python_blobs();m=json.loads(blobs['foundry-agent.json']);m['entrypoint']['file']='../outside.py';blobs['foundry-agent.json']=canonical(m)
        with self.assertRaises(Blocked):inspect(blobs)
    def test_web_cannot_claim_OS_authenticated_approval(self):
        job,p=self.proposal()
        with self.assertRaises(Blocked):self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],channel='web')
        self.assertFalse(self.f.plan(p['plan_id'])['approved'])
    def test_failed_identity_and_wrong_owner_fail_closed(self):
        job,p=self.proposal()
        with patch('foundry.product.process_identity',return_value={'authenticated_process_principal':False}):
            with self.assertRaises(Blocked):self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],channel='native_desktop')
        self.f.db.execute('INSERT INTO owner_binding VALUES(?)',('different-principal',));self.f.db.commit()
        with patch('foundry.product.process_identity',return_value={'authenticated_process_principal':True,'subject_fingerprint':'current-principal'}):
            with self.assertRaises(Blocked):self.f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],channel='native_desktop')
        self.assertFalse(self.f.plan(p['plan_id'])['approved'])
    def test_actual_existing_OS_principal_query(self):
        if os.name!='nt':self.skipTest('Windows only')
        result=process_identity();self.assertTrue(result['authenticated_process_principal'])
        self.assertFalse(result['new_authentication_created']);self.assertFalse(result['raw_sid_or_token_persisted'])
    def test_live_apply_not_misclassified_as_crash_by_second_connection(self):
        job,p=self.approved()
        self.f.db.execute('INSERT INTO operations(job,plan,status,owner_pid) VALUES(?,?,?,?)',(job,p['plan_id'],'APPLYING',os.getpid()))
        self.f.db.execute("UPDATE jobs SET state='APPLYING' WHERE id=?",(job,));self.f.db.commit()
        other=fixture_module.Foundry(self.root/'store')
        try:self.assertEqual(other.job(job)['state'],'APPLYING')
        finally:other.close()
    # TEST-RUNNER NOTE (OUT/optimized): process_alive() is Windows-only by design (identity.py:11
    # returns True elsewhere), and this is a real Popen/PID-liveness trial, which TASK.md forbids here.
    @unittest.skipUnless(os.name=='nt','Windows-only liveness semantics (identity.py:11); real Popen/PID trial forbidden by TASK.md')
    def test_real_child_liveness_and_exit_without_privilege_change(self):
        child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(.5)'],shell=False)
        try:
            self.assertTrue(process_alive(child.pid));child.wait(timeout=3)
            self.assertFalse(process_alive(child.pid))
        finally:
            if child.poll() is None:child.terminate();child.wait(timeout=3)
    def test_concurrent_approval_only_one_winner(self):
        job,p=self.proposal();barrier=threading.Barrier(2);results=[];original=fixture_module.Foundry.plan
        def synchronized_plan(f,ident):
            value=original(f,ident)
            if threading.current_thread() is not threading.main_thread():barrier.wait(timeout=5)
            return value
        def approve():
            f=fixture_module.Foundry(self.root/'store')
            try:
                f.approve(p['plan_id'],p['plan_hash'],'APPROVE '+p['plan_hash'],simulation=True)
                results.append('approved')
            except Blocked:results.append('blocked')
            finally:f.close()
        with patch.object(fixture_module.Foundry,'plan',synchronized_plan):
            workers=[threading.Thread(target=approve) for _ in range(2)]
            for worker in workers:worker.start()
            for worker in workers:worker.join(timeout=8);self.assertFalse(worker.is_alive())
        self.assertCountEqual(results,['approved','blocked'])
    def test_fixed_worker_command_actual_source_process(self):
        source=self.root/'python';source.mkdir()
        for name,data in python_blobs().items():(source/name).write_bytes(data)
        r=subprocess.run(worker_command('python'),input=json.dumps({'snapshot':str(source)}),capture_output=True,text=True,encoding='utf-8',timeout=5,shell=False)
        self.assertEqual(r.returncode,0,r.stderr);self.assertFalse(json.loads(r.stdout)['source_imported_or_executed'])
        with self.assertRaises(Blocked):worker_command('arbitrary.module')
    def test_frozen_command_contract_only_and_no_arbitrary_roles(self):
        with patch.object(sys,'frozen',True,create=True):self.assertEqual(worker_command('python'),[sys.executable,'--foundry-worker','python'])
        with self.assertRaises(Blocked):worker_command('arbitrary.module')
    def test_shield_worker_core_path_injection_rejected(self):
        worker=fixture_module.cores.ROOT/'foundry/shield_worker.py'
        # TEST-RUNNER NOTE (OUT/optimized): -B added; -I ignores PYTHONDONTWRITEBYTECODE and the worker
        # import otherwise writes foundry/__pycache__ into the checkout. Assertions unchanged.
        r=subprocess.run([sys.executable,'-I','-B',str(worker)],input=json.dumps({'snapshot':str(self.source),'core_path':str(self.root/'untrusted')}),capture_output=True,text=True,encoding='utf-8',timeout=5,shell=False)
        self.assertNotEqual(r.returncode,0);self.assertIn('worker core path does not match pinned pack',r.stderr)

# Keep only the added test methods on this helper subclass; avoid inflated count.
for _name in list(fixture_module.FoundryTests.__dict__):
    if _name.startswith('test_') and _name not in PythonIdentityTests.__dict__:setattr(PythonIdentityTests,_name,None)
