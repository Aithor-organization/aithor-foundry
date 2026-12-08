"""Actual registered Compiler core static calls; no installs, models or source execution."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parent.parent
HERE=ROOT/'compiler-candidate-v07'
# TEST-RUNNER NOTE (OUT/optimized): user decision 3 (2026-10-31) - target source not in repo.
if not HERE.is_dir():raise unittest.SkipTest('compiler-candidate-v07 source (compiler_adapter, candidate_foundry) not found in repository')
sys.path.insert(0,str(HERE))
import compiler_adapter as adapter
from candidate_foundry import CandidateFoundry
from foundry import cores,revisions
from foundry.safety import Blocked,canonical,inventory,tree_digest

class CompilerCandidateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='compiler-test-',dir=HERE)
        self.root=Path(self.tmp.name);self.source=self.root/'한글 graph.json'
        self.source.write_bytes((HERE/'fixtures/safe-graph.json').read_bytes())
        self.before=adapter.source_state()
    def tearDown(self):
        self.assertEqual(adapter.source_state(),self.before);self.tmp.cleanup()
    def test_actual_registered_core_doctor_and_static_compile(self):
        doctor=adapter.review(operation='doctor')
        self.assertEqual(doctor['status'],'core_verified');self.assertEqual(doctor['native_response']['verified_files'],44)
        r=adapter.review(self.source,'compile');self.assertEqual(r['status'],'observed_static_review')
        a=r['artifact'];self.assertEqual(a['node_count'],2);self.assertEqual(a['edge_count'],1)
        self.assertEqual(a['measurement_status'],'NOT_MEASURED');self.assertEqual(a['claim_status'],'ESTIMATE_ONLY')
        self.assertFalse(a['execution']['dispatched']);self.assertFalse(a['approval_granted']);self.assertFalse(r['agent_execution_performed'])
        self.assertEqual(a['native_implicit_passes'],['kv_workflow'])
    def test_foundry_snapshot_sidecar_preserves_state_original_and_legacy_contract(self):
        source=self.root/'agent';source.mkdir()
        for name in ('agent.json','golden.json'):(source/name).write_bytes((ROOT/'demo/source'/name).read_bytes())
        (source/'compiler-graph.json').write_bytes(self.source.read_bytes());before=tree_digest(inventory(source))
        f=CandidateFoundry(self.root/'store')
        try:
            job=f.ingest(source)['id'];state=f.job(job)['state']
            r=f.compiler_review(job,'inspect');self.assertEqual(r['status'],'observed_static_review')
            self.assertEqual(r['foundry_source_hash'],before);self.assertEqual(f.job(job)['state'],state)
            self.assertEqual(tree_digest(inventory(source)),before);self.assertEqual(cores.compiler()['status'],'unavailable')
            self.assertEqual(revisions.current()['sha256'],'ef64c6e96721a23e4b8ea17fa9fe34349f609308bab3a0a7f5627dfc0b44e638')
        finally:f.close()
    def test_cycle_duplicate_and_forged_authority_are_not_success(self):
        base=json.loads(self.source.read_bytes())
        for graph in (dict(base,edges=[['first','second'],['second','first']]),dict(base,approved=True,evidence_level='real_gpu')):
            self.source.write_bytes(canonical(graph));r=adapter.review(self.source,'compile')
            self.assertNotEqual(r['status'],'observed_static_review');self.assertFalse(r['approval_granted'])
        self.source.write_bytes(b'{"nodes":{},"nodes":{},"edges":[]}')
        with self.assertRaises(Blocked):adapter.review(self.source,'inspect')
    def test_original_graph_not_changed_and_repeated_review_is_separate(self):
        before=self.source.read_bytes();a=adapter.review(self.source,'optimize');b=adapter.review(self.source,'optimize')
        self.assertEqual(self.source.read_bytes(),before)
        self.assertNotEqual(a['native_response']['artifact_id'],b['native_response']['artifact_id'])
        self.assertEqual(a['artifact']['graph_digest'],b['artifact']['graph_digest'])
        self.assertFalse(a['approval_granted']);self.assertFalse(b['production_apply'])
    def test_budget_block_and_quality_candidate_are_proposals_not_measurements(self):
        budget=adapter.review(self.source,'compile',options={'token_budget':1})
        self.assertEqual(budget['status'],'proposal_blocked');self.assertFalse(budget['approval_granted'])
        quality=adapter.review(self.source,'optimize',options={'passes':['quality_boost'],'quality_targets':['first'],'n_samples':2})
        self.assertEqual(quality['status'],'observed_static_review')
        record=next(p for p in quality['artifact']['passes'] if p['pass_name']=='quality_boost')
        self.assertEqual(record['status'],'PROPOSAL_ONLY');self.assertFalse(record['execution_supported'])
    def test_arbitrary_module_network_shadow_provider_options_denied_before_core(self):
        with patch.object(adapter,'source_state',side_effect=AssertionError('must not invoke core')):
            for operation in ('shadow','execute','apply','import_python'):
                with self.assertRaises(Blocked):adapter.review(self.source,operation)
        for options in ({'endpoint':'https://invalid'},{'module':'evil'},{'approved':True},{'model_id':'paid-model'},{'use_pgo':True}):
            with self.assertRaises(Blocked):adapter.review(self.source,'compile',options=options)
    def test_python_source_is_data_and_never_executed(self):
        marker=self.root/'MUST_NOT_EXIST'
        self.source.write_text("from pathlib import Path\nPath("+repr(str(marker))+").write_text('executed')\n",encoding='utf-8')
        with self.assertRaises(Blocked):adapter.review(self.source,'compile')
        self.assertFalse(marker.exists())
    def test_output_escape_and_hardlinked_input_fail_before_source_change(self):
        outside=self.root/'outputs'
        with self.assertRaises(Blocked):adapter.review(self.source,'inspect',artifact_root=outside)
        self.assertFalse(outside.exists())
        hard=self.root/'linked.json';os.link(self.source,hard)
        try:
            with self.assertRaises(Blocked):adapter.review(hard,'inspect')
        finally:hard.unlink()
    def test_interface_tamper_blocks_without_repin(self):
        path=HERE/'bridge_entry.py';before=path.read_bytes()
        try:
            path.write_bytes(before+b'\n# test tamper\n')
            with self.assertRaises(Blocked):adapter.review(self.source,'inspect')
        finally:path.write_bytes(before)
    def test_missing_dependency_and_worker_failure_are_unavailable(self):
        with patch.object(adapter,'runtime_state',side_effect=Blocked('missing dependency')):
            with self.assertRaises(Blocked):adapter.review(self.source,'inspect')
        real=adapter.subprocess.run
        def failed(args,**kwargs):
            if 'bridge_entry.py' in ' '.join(map(str,args)):
                from subprocess import CompletedProcess
                return CompletedProcess(args,2,canonical({'status':'BLOCKED','error_code':'MISSING_DEPENDENCY'}).decode(),'')
            return real(args,**kwargs)
        with patch.object(adapter.subprocess,'run',side_effect=failed):
            r=adapter.review(self.source,'compile');self.assertEqual(r['status'],'unavailable')
            self.assertFalse(r['approval_granted']);self.assertNotIn('native_core_call_completed',r)

    def test_blocked_plan_evidence_is_verified_before_classification(self):
        real=adapter.subprocess.run
        for mutation in ('hash','approval','input','measurement'):
            def tampered(args,**kwargs):
                result=real(args,**kwargs)
                if 'bridge_entry.py' not in ' '.join(map(str,args)):return result
                response=json.loads(result.stdout)
                self.assertEqual(response['status'],'PLAN_BLOCKED')
                path=Path(response['artifact_path'])
                if mutation=='hash':response['artifact_sha256']='0'*64
                else:
                    artifact=json.loads(path.read_bytes())
                    if mutation=='approval':artifact['approval_granted']=True
                    if mutation=='input':artifact['source_sha256']='0'*64
                    if mutation=='measurement':artifact['measurement_status']='MEASURED'
                    data=canonical(artifact);path.write_bytes(data)
                    response['artifact_sha256']=adapter.digest(data)
                result.stdout=canonical(response).decode();return result
            with self.subTest(mutation=mutation),patch.object(adapter.subprocess,'run',side_effect=tampered):
                with self.assertRaises(Blocked):adapter.review(self.source,'compile',options={'token_budget':1})

if __name__=='__main__':unittest.main()
