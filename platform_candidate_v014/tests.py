"""Authored inert fixtures. No uploaded Python import or LangGraph execution."""
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from .dependencies import Blocked, canonical, inventory, tree_digest, write_blobs, cores
from .profile import PREFIX, SUFFIX, detect, propose, recheck
from .engine import Engine, Cancelled

def fixtures(root):
    source=root/'input';source.mkdir()
    blobs={'graph.py':(PREFIX+'def transform(state):\n    return {"answer": "OK:" + state["input"].upper()}\n'+SUFFIX).encode(),'langgraph.json':canonical({'dependencies':['.'],'graphs':{'agent':'./graph.py:graph'}}),'pyproject.toml':b'[project]\nname="authored-fixture"\nversion="0.1.0"\ndependencies=["langgraph==1.2.14"]\n','fixtures.json':canonical([{'id':str(i),'input':{'input':v},'expected':{'answer':'OK:'+v.upper()}} for i,v in enumerate(['hello','','한글','Straße'])])}
    for name,data in blobs.items():(source/name).write_bytes(data)
    return source

def need_links(test):
    """Symbolic-link fixtures need a privilege Windows withholds by default. The skip names what did not run; it is not a pass."""
    probe=test.root/'link-probe'
    try:probe.symlink_to(test.root,target_is_directory=True)
    except OSError as exc:test.skipTest('SYMLINK_UNAVAILABLE: this host cannot create symbolic links ('+type(exc).__name__+'); the link-refusal and fake-venv checks of this test did not run')
    probe.unlink()

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=fixtures(self.root);self.original=tree_digest(inventory(self.source));self.engine=Engine(self.root/'work')
        self.patch=patch.object(cores,'shield',return_value=cores.unavailable('Shield','unit test: real adapter not invoked'));self.patch.start()
        self.loop=patch.object(cores,'loop',return_value=cores.unavailable('Loop','unit test: real adapter not invoked'));self.loop.start()
    def tearDown(self):
        self.assertEqual(tree_digest(inventory(self.source)),self.original);self.engine.close();self.patch.stop();self.loop.stop();self.temp.cleanup()
    def prepare(self):return self.engine.prepare(self.source)
    def approved(self):
        row=self.prepare();self.engine.approve(row['id'],'APPROVE '+row['plan_hash'],self.engine.review(row['id'])['token']);return row
    def ready(self):
        row=self.approved();self.engine.apply(row['id']);self.engine.verify(row['id']);return row
    def test_full_A_flow(self):
        row=self.ready();result=self.engine.export(row['id'],self.root/'out');self.assertEqual(result['mode'],'A');self.assertTrue((self.root/'out/source/graph.py').is_file());self.assertEqual(self.engine.get(row['id'])['state'],'EXPORTED')
    def test_B_blocked(self):
        row=self.ready()
        with self.assertRaisesRegex(Blocked,'B_UNAVAILABLE'):self.engine.export(row['id'],self.root/'out','B')
    def test_missing_approval(self):
        row=self.prepare()
        with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):self.engine.apply(row['id'])
    def test_wrong_confirmation(self):
        row=self.prepare()
        with self.assertRaises(Blocked):self.engine.approve(row['id'],'APPROVE fake')
    def test_forged_persisted_approval(self):
        row=self.prepare();self.engine.state(row['id'],'APPROVED')
        with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):self.engine.apply(row['id'])
    def test_restart_revokes_approval(self):
        row=self.approved();self.engine.close();self.engine=Engine(self.root/'work')
        with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):self.engine.apply(row['id'])
    def test_expiry(self):
        row=self.approved()
        with patch('platform_candidate_v014.engine.time.time',return_value=row['payload']['expires']+1):
            with self.assertRaises(Blocked):self.engine.apply(row['id'])
    def test_evidence_tamper(self):
        row=self.approved();(self.engine.folder(row['id'])/'review/plan.json').write_bytes(b'{}')
        with self.assertRaisesRegex(Blocked,'EVIDENCE_CHANGED'):self.engine.apply(row['id'])
    def test_revision_stale(self):
        row=self.approved()
        with patch('platform_candidate_v014.engine.revision',return_value='changed'):
            with self.assertRaisesRegex(Blocked,'REVISION_CHANGED'):self.engine.apply(row['id'])
    def test_original_stale(self):
        row=self.approved();file=self.source/'graph.py';old=file.read_bytes();file.write_bytes(old+b'\n')
        try:
            with self.assertRaisesRegex(Blocked,'ORIGINAL_CHANGED'):self.engine.apply(row['id'])
        finally:file.write_bytes(old)
    def test_duplicate_apply(self):
        row=self.approved();self.engine.apply(row['id'])
        with self.assertRaisesRegex(Blocked,'STATE_CONFLICT'):self.engine.apply(row['id'])
    def test_cancel_before_apply(self):
        row=self.approved();cancel=threading.Event();cancel.set()
        with self.assertRaises(Cancelled):self.engine.apply(row['id'],cancel)
        self.assertFalse((self.engine.folder(row['id'])/'candidate').exists())
    def test_failure_after_rename_and_recover(self):
        row=self.approved()
        with self.assertRaises(OSError):self.engine.apply(row['id'],fail_at='after_rename')
        self.assertEqual(self.engine.get(row['id'])['state'],'UNKNOWN_RECOVERY_REQUIRED');self.engine.recover(row['id']);self.assertFalse((self.engine.folder(row['id'])/'candidate').exists())
    def test_recovery_failure_retains_candidate(self):
        row=self.ready()
        with self.assertRaises(OSError):self.engine.recover(row['id'],fail_at='before_move')
        self.assertEqual(self.engine.get(row['id'])['state'],'RECOVERY_FAILED');self.assertTrue((self.engine.folder(row['id'])/'candidate').exists())
    def test_function_loss(self):
        row=self.approved();self.engine.apply(row['id']);file=self.engine.folder(row['id'])/'candidate/graph.py';file.write_bytes(file.read_bytes().replace(b'.upper()',b'.lower()'))
        with self.assertRaisesRegex(Blocked,'CANDIDATE_BYTES_CHANGED'):self.engine.verify(row['id'])
        self.assertEqual(self.engine.get(row['id'])['state'],'RECHECK_FAILED')
    def test_export_before_recheck(self):
        row=self.approved();self.engine.apply(row['id'])
        with self.assertRaises(Blocked):self.engine.export(row['id'],self.root/'out')
    def test_export_no_overwrite(self):
        row=self.ready();self.engine.export(row['id'],self.root/'out')
        with self.assertRaises(Blocked):self.engine.export(row['id'],self.root/'out')
    def test_restart_candidate_recheck_recovery(self):
        row=self.ready();self.engine.close();self.engine=Engine(self.root/'work');self.engine.verify(row['id']);self.engine.recover(row['id'])
    def test_restart_interrupted_state(self):
        row=self.approved();self.engine.state(row['id'],'APPLYING');self.engine.close();self.engine=Engine(self.root/'work');self.assertEqual(self.engine.get(row['id'])['state'],'UNKNOWN_RECOVERY_REQUIRED')
    def test_cancel_recheck(self):
        row=self.approved();self.engine.apply(row['id']);cancel=threading.Event();cancel.set()
        with self.assertRaises(Cancelled):self.engine.verify(row['id'],cancel)
        self.assertEqual(self.engine.get(row['id'])['state'],'SAVED_PENDING_RECHECK')
    def test_version_mismatch(self):
        blobs=inventory(self.source);blobs['pyproject.toml']=blobs['pyproject.toml'].replace(b'1.2.14',b'1.0.0')
        with self.assertRaisesRegex(Blocked,'VERSION_OR_DEPENDENCIES'):detect(blobs)
    def test_dynamic_graph_unsupported(self):
        blobs=inventory(self.source);blobs['graph.py']+=b'graph.invoke({"input":"x"})\n'
        with self.assertRaisesRegex(Blocked,'GRAPH_UNSUPPORTED'):detect(blobs)
    def test_effect_callback_unsupported(self):
        blobs=inventory(self.source);blobs['graph.py']=blobs['graph.py'].replace(b'"OK:" + state["input"].upper()',b'open("secret").read()')
        # The exact pure profile still refuses it; the folder is now admitted only as a sealed, NOT_INSPECTED node with its finding listed.
        from .profile import exact
        with self.assertRaisesRegex(Blocked,'PURE_PROFILE_UNSUPPORTED'):exact(blobs)
        admitted=detect(blobs);node=admitted['sealed']['nodes']['transform']
        self.assertEqual((admitted['profile'],node['kind'],node['behavior']),('langgraph-python-sealed-nodes-static-v1-candidate','sealed','NOT_INSPECTED'))
        self.assertTrue(any(f.startswith('call open') for f in node['findings']),node['findings'])
    def test_wrong_fixture_oracle(self):
        blobs=inventory(self.source);cases=json.loads(blobs['fixtures.json']);cases[0]['expected']['answer']='bad';blobs['fixtures.json']=canonical(cases)
        with self.assertRaisesRegex(Blocked,'BASELINE_ORACLE_FAILED'):detect(blobs)
    def test_env_inline_blocked(self):
        blobs=inventory(self.source);config=json.loads(blobs['langgraph.json']);config['env']={'TOKEN':'authored-not-a-real-secret'};blobs['langgraph.json']=canonical(config)
        with self.assertRaisesRegex(Blocked,'CONFIG_UNSUPPORTED'):detect(blobs)
    def test_source_overlap(self):
        with self.assertRaisesRegex(Blocked,'WORK_ROOT_OVERLAP'):self.engine.prepare(self.root/'work')
    def test_original_export_overlap(self):
        row=self.ready()
        with self.assertRaisesRegex(Blocked,'ORIGINAL_SOURCE_OVERLAP'):self.engine.export(row['id'],self.source/'out')
    def test_path_escape_zip(self):
        path=self.root/'unsafe.zip'
        with zipfile.ZipFile(path,'w') as archive:archive.writestr('../escape',b'x')
        with self.assertRaises(Blocked):self.engine.prepare(path)
    def test_archive_symlink(self):
        path=self.root/'link.zip';info=zipfile.ZipInfo('link');info.create_system=3;info.external_attr=0o120777<<16
        with zipfile.ZipFile(path,'w') as archive:archive.writestr(info,b'outside')
        with self.assertRaises(Blocked):self.engine.prepare(path)
    def test_zip_bomb(self):
        path=self.root/'bomb.zip'
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:archive.writestr('large.txt',b'0'*(3*1024*1024))
        with self.assertRaises(Blocked):self.engine.prepare(path)
    def test_unsafe_id(self):
        with self.assertRaises(Blocked):self.engine.recover('../escape')
    def test_missing_dependencies_explicit(self):
        row=self.prepare();self.assertEqual(row['payload']['checks']['shield']['status'],'unavailable');self.assertEqual(row['payload']['checks']['compiler']['status'],'unavailable')
    def test_second_process_store_owner_blocked(self):
        with self.assertRaisesRegex(Blocked,'WORKSPACE_BUSY_OR_OWNER_UNKNOWN'):Engine(self.root/'work')
    def test_existing_projection_core_reused(self):
        row=self.approved();self.engine.apply(row['id']);report=self.engine.verify(row['id']);self.assertEqual(report['v013_projection_crosscheck']['status'],'PASS_AUTHORED_FIXTURES')
    def test_package_manifest_binds_evidence(self):
        row=self.ready();self.engine.export(row['id'],self.root/'out');blobs=inventory(self.root/'out');manifest=json.loads(blobs.pop('manifest.json'))
        from .dependencies import digest
        self.assertEqual(manifest['files'],{k:digest(v) for k,v in blobs.items()});self.assertIn('verification.json',manifest['files']);self.assertIn('handoff.json',manifest['files'])
    def test_studio_receipt_honest_contract(self):
        row=self.ready();self.engine.export(row['id'],self.root/'out');record=json.loads((self.root/'out/handoff.json').read_bytes())['evaluation_record']
        self.assertEqual(record['cost']['actual_observation'],'NOT_MEASURED');self.assertEqual(record['provenance']['studio_import'],'NOT_RUN');self.assertEqual(record['verification_level'],'STATIC_DELIVERY_AND_AUTHORED_OWNED_IR');self.assertGreater(record['time']['actual_duration_seconds'],0);self.assertNotIn('manifest',record)
    def test_source_license_comments_preserved(self):
        blobs=inventory(self.source);blobs['graph.py']=b'# Authored license notice\n'+blobs['graph.py'].replace(b'workflow.add_edge(START, "transform")',b'workflow.add_edge(START, "transform") # original wiring note')+b'# original footer\n'
        _,candidate,_=propose(blobs,1000);self.assertTrue(candidate['graph.py'].startswith(b'# Authored license notice\n'));self.assertIn(b'# original wiring note',candidate['graph.py']);self.assertTrue(candidate['graph.py'].endswith(b'# original footer\n'));recheck(blobs,candidate,1000)
    def test_semicolon_graph_wiring_rejected(self):
        blobs=inventory(self.source);blobs['graph.py']=blobs['graph.py'].replace(b'workflow.add_node("transform", transform)\nworkflow.add_edge',b'workflow.add_node("transform", transform); workflow.add_edge')
        with self.assertRaisesRegex(Blocked,'INLINE_GRAPH_WIRING_UNSUPPORTED'):detect(blobs)
    def test_fresh_review_same_original_no_approval_inheritance(self):
        first=self.approved();second=self.prepare();self.assertNotEqual(first['id'],second['id']);self.assertNotEqual(first['plan_hash'],second['plan_hash'])
        with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):self.engine.apply(second['id'])
    # Recovery record: direct Engine calls with injected faults; not a GUI run and not a real crash/restart.
    def both_dirs(self):
        # Owned collision: a non-empty candidate makes apply's real staging->candidate rename fail, leaving
        # distinguishable candidate (marker) and staging (generated candidate) directories.
        row=self.approved();folder=self.engine.folder(row['id']);(folder/'candidate').mkdir();(folder/'candidate/marker.txt').write_bytes(b'owned collision marker')
        with self.assertRaises(OSError):self.engine.apply(row['id'])
        return row['id'],folder,{name:inventory(folder/name) for name in ('candidate','staging')}
    def rename_fault(self,folder,name,error,after=False):
        real=Path.rename
        def rename(path,target):
            if Path(path)!=folder/name:return real(path,target)
            if after:real(path,target)
            raise error
        return patch.object(Path,'rename',rename)
    def reopen(self):self.engine.close();self.engine=Engine(self.root/'work')
    def record(self,job):return [(a['outcome'],{m['name']:m['status'] for m in a['moves']}) for a in self.engine.recovery_history(job)]
    def test_recovery_record_partial_failure_then_resume(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',OSError(13,'injected staging denial')),self.assertRaises(OSError):self.engine.recover(job)
        self.assertEqual(self.engine.get(job)['state'],'RECOVERY_FAILED');self.assertEqual(self.record(job),[('FAILED',{'candidate':'MOVED','staging':'RENAME_FAILED'})])
        moved=self.engine.recovery_history(job)[0]['moves'][0];self.assertEqual(inventory(Path(moved['target'])),before['candidate']);self.assertEqual(inventory(folder/'staging'),before['staging'])
        self.reopen();result=self.engine.recover(job);history=self.engine.recovery_history(job)
        self.assertEqual(self.record(job),[('FAILED',{'candidate':'MOVED','staging':'RENAME_FAILED'}),('COMPLETED',{'staging':'MOVED'})])
        self.assertEqual(result['paths'],[history[1]['moves'][0]['target']]);self.assertEqual(result['history'],history);self.assertEqual(result['attempt'],history[1]['attempt']);self.assertNotEqual(history[0]['attempt'],history[1]['attempt'])
        self.assertEqual([inventory(Path(m['target'])) for a in history for m in a['moves'] if m['status']=='MOVED'],[before['candidate'],before['staging']])
    def test_recovery_record_stop_between_moves(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',Interrupted()),self.assertRaises(Interrupted):self.engine.recover(job)
        self.reopen();self.assertEqual(self.engine.get(job)['state'],'UNKNOWN_RECOVERY_REQUIRED');self.assertEqual(self.record(job),[('NO_END_RECORD',{'candidate':'MOVED','staging':'UNCONFIRMED'})])
        self.assertEqual(self.engine.recovery_history(job)[0]['moves'][1]['observed_now'],{'source_exists':True,'target_exists':False})
        self.engine.recover(job);self.assertEqual(self.record(job),[('NO_END_RECORD',{'candidate':'MOVED','staging':'UNCONFIRMED'}),('COMPLETED',{'staging':'MOVED'})])
    def test_recovery_record_stop_after_moves_before_final_record(self):
        job,folder,before=self.both_dirs();real=Engine.state
        def state(engine,job_id,value,allowed=None,log=()):
            if value=='RECOVERED_CANDIDATE_QUARANTINED':raise Interrupted()
            return real(engine,job_id,value,allowed,log)
        with patch.object(Engine,'state',state),self.assertRaises(Interrupted):self.engine.recover(job)
        self.reopen();self.assertEqual(self.engine.get(job)['state'],'UNKNOWN_RECOVERY_REQUIRED');self.assertEqual(self.record(job),[('NO_END_RECORD',{'candidate':'MOVED','staging':'MOVED'})])
        result=self.engine.recover(job);self.assertEqual(result['paths'],[]);self.assertEqual(self.record(job),[('NO_END_RECORD',{'candidate':'MOVED','staging':'MOVED'}),('COMPLETED',{})])
        self.assertEqual([inventory(Path(m['target'])) for m in result['history'][0]['moves']],[before['candidate'],before['staging']])
    def test_recovery_record_move_without_record_is_not_promoted(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'candidate',Interrupted(),after=True),self.assertRaises(Interrupted):self.engine.recover(job)
        self.reopen();candidate=self.engine.recovery_history(job)[0]['moves'][0]
        self.assertEqual((self.record(job),candidate['observed_now']),([('NO_END_RECORD',{'candidate':'UNCONFIRMED'})],{'source_exists':False,'target_exists':True}))
        self.engine.recover(job);self.assertEqual(self.record(job),[('NO_END_RECORD',{'candidate':'UNCONFIRMED'}),('COMPLETED',{'staging':'MOVED'})]);self.assertEqual(inventory(Path(candidate['target'])),before['candidate'])
    def test_recovery_record_absent_in_legacy_store_is_not_attributed(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',OSError(13,'injected staging denial')),self.assertRaises(OSError):self.engine.recover(job)
        earlier=self.engine.recovery_history(job)[0]['moves'][0]['target']
        with self.engine.db:self.engine.db.execute('DROP TABLE recovery_log') # a store written before the record existed
        self.reopen();self.assertEqual(self.engine.recovery_history(job),[])
        result=self.engine.recover(job);self.assertEqual(self.record(job),[('COMPLETED',{'staging':'MOVED'})])
        self.assertNotIn(earlier,[m['target'] for a in result['history'] for m in a['moves']]);self.assertEqual(inventory(Path(earlier)),before['candidate'])
    def test_recovery_record_planned_write_failure_is_not_a_rename_failure(self):
        import sqlite3
        job,folder,before=self.both_dirs();real=Engine.record;rename=Path.rename;calls=[]
        def record(engine,*entries,commit=True):
            if commit and entries and entries[0][2]=='PLANNED':
                # The insert stays pending and is committed later with FAILED; rename is never called.
                engine.db.execute('INSERT INTO recovery_log(job,attempt,event,name,source,target,detail,at) VALUES(?,?,?,?,?,?,?,?)',entries[0])
                raise sqlite3.OperationalError('injected commit failure after PLANNED insert')
            return real(engine,*entries,commit=commit)
        def counting(path,target):calls.append(str(path));return rename(path,target)
        with patch.object(Engine,'record',record),patch.object(Path,'rename',counting),self.assertRaises(sqlite3.OperationalError):self.engine.recover(job)
        self.assertEqual((calls,self.engine.get(job)['state']),([],'RECOVERY_FAILED'));self.assertEqual(self.record(job),[('FAILED',{'candidate':'UNCONFIRMED'})])
        self.assertEqual(self.engine.recovery_history(job)[0]['moves'][0]['observed_now'],{'source_exists':True,'target_exists':False})

    # Recovery certainty: the top-level state consumers read must not claim a confirmed recovery while the record
    # holds a move with no recorded result. Direct Engine calls with injected faults; not a GUI run, not a real crash.
    def log_rows(self,job):return [tuple(r) for r in self.engine.db.execute('SELECT seq,attempt,event,name,source,target,detail,at FROM recovery_log WHERE job=? ORDER BY seq',(job,))]
    def persisted(self,job):return self.engine.db.execute('SELECT state FROM jobs WHERE id=?',(job,)).fetchone()[0]
    def listed(self,job):return next(r for r in self.engine.list() if r['id']==job)
    def drop_record_table(self):
        with self.engine.db:self.engine.db.execute('DROP TABLE recovery_log') # models a store written before the record existed
    def test_recovered_state_names_unconfirmed_moves_at_every_consumer(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',Interrupted()),self.assertRaises(Interrupted):self.engine.recover(job)
        self.reopen();rows=self.log_rows(job);planned=self.engine.recovery_history(job)[0]['moves'][1]['target']
        result=self.engine.recover(job);got=self.engine.get(job);row=self.listed(job)
        for state in (result['state'],got['state'],row['state'],self.persisted(job)):self.assertEqual(state,'RECOVERED_UNCONFIRMED')
        for summary in (result['recovery'],got['recovery']):
            self.assertEqual((summary['certainty'],summary['reasons']),('UNCONFIRMED',['UNCONFIRMED_MOVES']))
            self.assertEqual([(m['name'],m['source'],m['target']) for m in summary['unconfirmed_moves']],[('staging',str(folder/'staging'),planned)])
        self.assertEqual((row['recovery_certainty'],row['recovery_reasons']),('UNCONFIRMED',['UNCONFIRMED_MOVES']))
        self.assertEqual(self.log_rows(job)[:len(rows)],rows) # every earlier row, target and uncertainty is preserved
        self.assertEqual([m['status'] for m in self.engine.recovery_history(job)[0]['moves']],['MOVED','UNCONFIRMED'])
    def test_unconfirmed_move_is_not_resolved_by_target_presence(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'candidate',Interrupted(),after=True),self.assertRaises(Interrupted):self.engine.recover(job)
        self.reopen();self.engine.recover(job);move=self.engine.recovery_history(job)[0]['moves'][0]
        self.assertEqual((move['status'],move['observed_now']['target_exists']),('UNCONFIRMED',True)) # present on disk, still unconfirmed
        self.assertEqual((self.engine.get(job)['state'],self.listed(job)['state']),('RECOVERED_UNCONFIRMED','RECOVERED_UNCONFIRMED'))
    def test_recorded_complete_recovery_keeps_the_plain_recovered_state(self):
        job,folder,before=self.both_dirs()
        # A failure before any rename call is known not to have moved anything (a raised rename is not: see the run8 tests).
        with self.assertRaises(OSError):self.engine.recover(job,fail_at='before_move')
        self.assertEqual((self.engine.get(job)['state'],self.record(job)),('RECOVERY_FAILED',[('FAILED',{})]));self.reopen();result=self.engine.recover(job)
        for state in (result['state'],self.engine.get(job)['state'],self.listed(job)['state'],self.persisted(job)):self.assertEqual(state,'RECOVERED_CANDIDATE_QUARANTINED')
        self.assertEqual((result['recovery']['certainty'],result['recovery']['reasons'],result['recovery']['unconfirmed_moves']),('RECORDED_COMPLETE',[],[]))
        other,folder2,_=self.both_dirs2()
        with patch.object(Engine,'state',self.stop_before_final(Engine.state)),self.assertRaises(Interrupted):self.engine.recover(other)
        self.reopen();self.engine.recover(other) # every move recorded MOVED, only the end record was missing
        self.assertEqual((self.engine.get(other)['state'],self.engine.get(other)['recovery']['certainty']),('RECOVERED_CANDIDATE_QUARANTINED','RECORDED_COMPLETE'))
    def both_dirs2(self):
        second=self.prepare();self.engine.approve(second['id'],'APPROVE '+second['plan_hash'],self.engine.review(second['id'])['token']);folder=self.engine.folder(second['id']);(folder/'candidate').mkdir();(folder/'candidate/marker.txt').write_bytes(b'second job marker')
        with self.assertRaises(OSError):self.engine.apply(second['id'])
        return second['id'],folder,None
    def stop_before_final(self,real):
        def state(engine,job_id,value,allowed=None,log=()):
            if value.startswith('RECOVERED_'):raise Interrupted()
            return real(engine,job_id,value,allowed,log)
        return state
    def test_legacy_recovered_job_without_record_is_unconfirmed_not_plain_recovered(self):
        job,folder,before=self.both_dirs();self.engine.recover(job);self.assertEqual(self.engine.get(job)['state'],'RECOVERED_CANDIDATE_QUARANTINED')
        self.drop_record_table();self.reopen();got=self.engine.get(job)
        self.assertEqual((got['state'],got['ledger_state'],got['recovery']['reasons'],got['recovery']['certainty']),('RECOVERED_UNCONFIRMED','RECOVERED_CANDIDATE_QUARANTINED',['NO_RECORD'],'UNCONFIRMED'))
        self.assertEqual((self.listed(job)['state'],self.persisted(job)),('RECOVERED_UNCONFIRMED','RECOVERED_CANDIDATE_QUARANTINED')) # derived at read time, the stored row is untouched
        self.assertEqual(self.engine.recovery_history(job),[])
    def test_prior_unrecorded_recovery_attempt_survives_a_later_recorded_one(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',OSError(13,'injected staging denial')),self.assertRaises(OSError):self.engine.recover(job)
        self.drop_record_table();self.reopen();self.assertEqual(self.engine.get(job)['state'],'RECOVERY_FAILED');result=self.engine.recover(job)
        self.assertEqual(self.record(job),[('COMPLETED',{'staging':'MOVED'})]) # the new record alone looks complete ...
        self.assertEqual((result['state'],result['recovery']['reasons']),('RECOVERED_UNCONFIRMED',['PRIOR_ATTEMPT_UNRECORDED'])) # ... but an earlier attempt has no record
        self.assertEqual((self.engine.get(job)['state'],self.listed(job)['state']),('RECOVERED_UNCONFIRMED','RECOVERED_UNCONFIRMED'))
    def test_fresh_review_does_not_resolve_unconfirmed_recovery(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',Interrupted()),self.assertRaises(Interrupted):self.engine.recover(job)
        self.reopen();self.engine.recover(job);rows=self.log_rows(job);fresh=self.prepare()
        self.assertEqual((self.engine.get(job)['state'],self.log_rows(job)),('RECOVERED_UNCONFIRMED',rows))
        self.assertEqual((fresh['state'],self.engine.get(fresh['id'])['recovery']['certainty']),('REVIEW_REQUIRED','NOT_RECOVERED'))
        self.assertEqual([(r['id']==job,r['state']) for r in self.engine.list()],[(False,'REVIEW_REQUIRED'),(True,'RECOVERED_UNCONFIRMED')])
    def strip(self,job,where,args=()):
        with self.engine.db:self.engine.db.execute('DELETE FROM recovery_log WHERE job=? AND '+where,(job,*args)) # fixture: removes rows a legacy store never had
    def assess(self,job):got=self.engine.get(job);return got['state'],got['recovery']['certainty'],got['recovery']['reasons']
    def test_legacy_unknown_state_with_unrecorded_origin_is_not_recorded_complete(self):
        job,folder,before=self.both_dirs();self.strip(job,"event='ORIGIN'") # a legacy store: UNKNOWN_RECOVERY_REQUIRED with no recorded cause
        self.reopen();self.engine.recover(job);self.assertEqual(self.assess(job),('RECOVERED_UNCONFIRMED','UNCONFIRMED',['PRIOR_ORIGIN_UNRECORDED']))
    def test_legacy_interrupted_recovery_without_attempt_record_is_not_recorded_complete(self):
        job,folder,before=self.both_dirs();self.strip(job,'1=1');self.engine.state(job,'RECOVERING') # legacy: recovery interrupted, nothing recorded
        self.reopen();self.assertEqual(self.engine.get(job)['state'],'UNKNOWN_RECOVERY_REQUIRED');self.engine.recover(job)
        self.assertEqual(self.assess(job),('RECOVERED_UNCONFIRMED','UNCONFIRMED',['PRIOR_ATTEMPT_UNRECORDED']))
    def test_recorded_unknown_origins_stay_recorded_complete(self):
        job,folder,before=self.both_dirs();self.reopen();self.engine.recover(job);self.assertEqual(self.assess(job),('RECOVERED_CANDIDATE_QUARANTINED','RECORDED_COMPLETE',[])) # apply failure
        second=self.approved();self.engine.state(second['id'],'APPLYING');self.reopen();self.assertEqual(self.engine.get(second['id'])['state'],'UNKNOWN_RECOVERY_REQUIRED') # boot reset of an interrupted apply
        self.engine.recover(second['id']);self.assertEqual(self.assess(second['id']),('RECOVERED_CANDIDATE_QUARANTINED','RECORDED_COMPLETE',[]))
    def test_record_without_prior_metadata_is_not_recorded_complete(self):
        job,folder,before=self.both_dirs();self.engine.recover(job);self.strip(job,"event='ORIGIN'")
        with self.engine.db:self.engine.db.execute("UPDATE recovery_log SET detail=NULL WHERE job=? AND event IN ('STARTED','COMPLETED')",(job,)) # rows written by a version without prior_* metadata
        self.assertEqual(self.assess(job),('RECOVERED_UNCONFIRMED','UNCONFIRMED',['PRIOR_STATE_UNRECORDED']));self.assertEqual(self.persisted(job),'RECOVERED_CANDIDATE_QUARANTINED')
    def test_stored_unconfirmed_state_is_never_downgraded_when_reasons_are_not_derivable(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',Interrupted()),self.assertRaises(Interrupted):self.engine.recover(job)
        self.reopen();self.engine.recover(job);self.assertEqual(self.persisted(job),'RECOVERED_UNCONFIRMED')
        self.strip(job,"event IN ('PLANNED','MOVED')");self.assertEqual(self.assess(job),('RECOVERED_UNCONFIRMED','UNCONFIRMED',['UNCONFIRMED_MOVES'])) # carried by the reasons recorded at completion
        with self.engine.db:self.engine.db.execute("UPDATE recovery_log SET detail=NULL WHERE job=? AND event='COMPLETED'",(job,))
        self.assertEqual(self.assess(job),('RECOVERED_UNCONFIRMED','UNCONFIRMED',['UNCONFIRMED_REASON_NOT_DERIVABLE']));self.assertEqual(self.listed(job)['state'],'RECOVERED_UNCONFIRMED')
    def test_recovered_state_without_a_completed_record_is_not_recorded_complete(self):
        job,folder,before=self.both_dirs();self.engine.recover(job);self.strip(job,"event IN ('COMPLETED')")
        self.assertEqual(self.assess(job),('RECOVERED_UNCONFIRMED','UNCONFIRMED',['NO_COMPLETED_RECORD']))
    def test_legacy_store_open_adds_only_the_empty_record_table_and_keeps_guards(self):
        import sqlite3
        from . import engine as engine_module
        work=self.root/'legacy';old='0'*64
        with patch.object(engine_module,'revision',return_value=old):
            legacy=Engine(work);stale=legacy.prepare(self.source);legacy.approve(stale['id'],'APPROVE '+stale['plan_hash'],legacy.review(stale['id'])['token']);legacy.close() # approved under an earlier product revision
        engine=Engine(work);same=engine.prepare(self.source);engine.approve(same['id'],'APPROVE '+same['plan_hash'],engine.review(same['id'])['token']);engine.close()
        db=sqlite3.connect(work/'platform-ledger.sqlite')
        with db:db.execute('DROP TABLE recovery_log') # legacy model: written before the record existed
        before=[tuple(r) for r in db.execute('SELECT * FROM jobs ORDER BY rowid')];tables=sorted(r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'"));db.close()
        self.assertNotIn('recovery_log',tables);engine=Engine(work)
        try:
            db=sqlite3.connect(work/'platform-ledger.sqlite');after=[tuple(r) for r in db.execute('SELECT * FROM jobs ORDER BY rowid')];opened=sorted(r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'"));rows=db.execute('SELECT COUNT(*) FROM recovery_log').fetchone()[0];db.close()
            self.assertEqual((after,opened,rows),(before,tables+['recovery_log'],0))
            with self.assertRaisesRegex(Blocked,'PRODUCT_REVISION_CHANGED'):engine.apply(stale['id']) # the revision guard still holds
            with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):engine.apply(same['id']) # session approval is not restored
        finally:engine.close()

    # Rename error ambiguity (run8): the store root is any non-link path (no filesystem allowlist), and rename(2) can
    # report an error after the rename took effect (Linux names NFS). A raised rename is RENAME_FAILED (diagnostic kept)
    # but its effect is unknown: neither errno, path presence, folder names nor a later retry resolve it. Direct Engine
    # calls with an injected OSError after a real owned-directory rename; no network filesystem, crash or restart.
    def test_rename_that_took_effect_then_raised_is_not_recorded_complete(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'candidate',OSError(5,'injected error after the real rename'),after=True),self.assertRaises(OSError):self.engine.recover(job)
        rows=self.log_rows(job);failed=self.engine.recovery_history(job)[0]['moves'][0]
        self.assertEqual((failed['status'],failed['observed_now']),('RENAME_FAILED',{'source_exists':False,'target_exists':True})) # it did move
        self.reopen();result=self.engine.recover(job);got=self.engine.get(job);row=self.listed(job)
        self.assertEqual(self.record(job),[('FAILED',{'candidate':'RENAME_FAILED'}),('COMPLETED',{'staging':'MOVED'})])
        for state in (result['state'],got['state'],row['state'],self.persisted(job)):self.assertEqual(state,'RECOVERED_UNCONFIRMED')
        for summary in (result['recovery'],got['recovery']):
            self.assertEqual((summary['certainty'],summary['reasons']),('UNCONFIRMED',['RENAME_ERROR_EFFECT_UNKNOWN']))
            self.assertEqual([(m['name'],m['status'],m['source'],m['target'],m['error']) for m in summary['unconfirmed_moves']],[('candidate','RENAME_FAILED',str(folder/'candidate'),failed['target'],'OSError: [Errno 5] injected error after the real rename')])
        self.assertEqual((row['recovery_certainty'],row['recovery_reasons']),('UNCONFIRMED',['RENAME_ERROR_EFFECT_UNKNOWN']))
        self.assertEqual(self.log_rows(job)[:len(rows)],rows);self.assertEqual(inventory(Path(failed['target'])),before['candidate'])
    def test_rename_error_without_effect_is_not_resolved_by_errno_retry_or_presence(self):
        job,folder,before=self.both_dirs();quarantine=self.root/'work'/'quarantine';offline=self.root/'work'/'quarantine-offline'
        quarantine.rename(offline) # real ENOENT from the rename itself, nothing moved
        try:
            with self.assertRaises(FileNotFoundError):self.engine.recover(job)
        finally:offline.rename(quarantine)
        self.assertEqual((self.record(job),self.engine.recovery_history(job)[0]['moves'][0]['observed_now']),([('FAILED',{'candidate':'RENAME_FAILED'})],{'source_exists':True,'target_exists':False}))
        result=self.engine.recover(job);self.assertEqual(self.record(job),[('FAILED',{'candidate':'RENAME_FAILED'}),('COMPLETED',{'candidate':'MOVED','staging':'MOVED'})])
        # Conservative false uncertainty: here nothing moved, but the record cannot prove that.
        for state in (result['state'],self.engine.get(job)['state'],self.listed(job)['state'],self.persisted(job)):self.assertEqual(state,'RECOVERED_UNCONFIRMED')
        self.assertEqual(result['recovery']['reasons'],['RENAME_ERROR_EFFECT_UNKNOWN']);self.assertIn('FileNotFoundError',result['recovery']['unconfirmed_moves'][0]['error'])
    def test_old_rename_failed_completion_is_read_conservatively_without_rewriting(self):
        job,folder,before=self.both_dirs()
        with self.rename_fault(folder,'staging',OSError(13,'injected staging denial')),self.assertRaises(OSError):self.engine.recover(job)
        self.engine.recover(job)
        with self.engine.db: # legacy model: what the run6/run7 engine stored for this history
            self.engine.db.execute("UPDATE jobs SET state='RECOVERED_CANDIDATE_QUARANTINED' WHERE id=?",(job,))
            self.engine.db.execute("UPDATE recovery_log SET detail=? WHERE job=? AND event='COMPLETED'",(json.dumps({'recorded_state':'RECOVERED_CANDIDATE_QUARANTINED','reasons':[]}),job))
        self.reopen();rows=self.log_rows(job);got=self.engine.get(job);row=self.listed(job)
        self.assertEqual((got['state'],got['ledger_state'],got['recovery']['reasons']),('RECOVERED_UNCONFIRMED','RECOVERED_CANDIDATE_QUARANTINED',['RENAME_ERROR_EFFECT_UNKNOWN']))
        self.assertEqual((row['state'],row['ledger_state'],row['recovery_reasons']),('RECOVERED_UNCONFIRMED','RECOVERED_CANDIDATE_QUARANTINED',['RENAME_ERROR_EFFECT_UNKNOWN']))
        self.assertEqual((self.log_rows(job),self.persisted(job)),(rows,'RECOVERED_CANDIDATE_QUARANTINED')) # reading rewrites nothing

    # Static A package consumption (run9): a captured-byte admission of an exported A package against pins that come from
    # separate evidence, never from the package. It reads the bytes only: no package Python is imported or executed, no
    # LangGraph SDK runs, nothing is written. Pins here are taken from the producer's ledger/export result, not the package.
    def package(self,engine=None):
        from .dependencies import digest
        engine=engine or self.engine;row=engine.prepare(self.source);engine.approve(row['id'],'APPROVE '+row['plan_hash'],engine.review(row['id'])['token']);engine.apply(row['id']);engine.verify(row['id'])
        out=self.root/('pkg-'+row['id']);result=engine.export(row['id'],out);report=engine.db.execute('SELECT report_hash FROM jobs WHERE id=?',(row['id'],)).fetchone()[0]
        pins={'manifest_sha256':digest((out/'manifest.json').read_bytes()),'tree_sha256':result['tree_sha256'],'producer_revision':engine.boot,'original_tree':self.original,'candidate_tree':tree_digest(inventory(engine.folder(row['id'])/'candidate')),'plan_sha256':row['plan_hash'],'report_sha256':report}
        return out,pins
    def copy_package(self,out,name):
        import shutil
        target=self.root/name;shutil.copytree(out,target);return target
    def resign(self,pkg,pins,name,change):
        # Models a producer that rewrites a file and its manifest consistently: only the pins' manifest/tree/file digests follow.
        from .dependencies import digest
        blobs=inventory(pkg);data=json.loads(blobs[name]);change(data);(pkg/name).write_bytes(canonical(data));blobs=inventory(pkg)
        manifest=json.loads(blobs['manifest.json']);manifest['files']={k:digest(v) for k,v in blobs.items() if k!='manifest.json'};(pkg/'manifest.json').write_bytes(canonical(manifest));blobs=inventory(pkg)
        new=dict(pins,manifest_sha256=digest(blobs['manifest.json']),tree_sha256=tree_digest(blobs))
        if name=='plan.json':new['plan_sha256']=digest(blobs[name])
        if name=='verification.json':new['report_sha256']=digest(blobs[name])
        return new
    def test_static_a_package_is_admitted_read_only_with_limits_preserved(self):
        from . import consumer
        out,pins=self.package();before=inventory(out);result=consumer.consume(out,pins)
        self.assertEqual((result['status'],result['native_sdk_execution'],result['package_python_imported_or_executed']),('STATIC_A_PACKAGE_ADMITTED','NOT_RUN',False))
        self.assertEqual((result['producer_revision'],result['trees']['whole'],result['trees']['candidate'],result['trees']['original']),(self.engine.boot,pins['tree_sha256'],pins['candidate_tree'],pins['original_tree']))
        self.assertEqual({k:result['limitations'][k] for k in ('native_sdk_execution','consumer_import_status','studio_import','os_sandbox','clean_host')},{k:'NOT_RUN' for k in ('native_sdk_execution','consumer_import_status','studio_import','os_sandbox','clean_host')})
        self.assertIn('not native SDK execution',result['scope']);self.assertEqual(inventory(out),before) # nothing written
        for expected in ('manifest_files','plan_derivation','report_recheck','handoff_bindings','authority_not_inflated'):self.assertIn(expected,result['bindings'])
    def test_any_byte_change_is_refused_against_the_separate_pins(self):
        from . import consumer
        out,pins=self.package()
        for name in sorted(inventory(out)):
            with self.subTest(name):
                pkg=self.copy_package(out,'t-'+name.replace('/','_'));(pkg/name).write_bytes((pkg/name).read_bytes()+b' ')
                with self.assertRaisesRegex(Blocked,'MANIFEST_PIN_MISMATCH' if name=='manifest.json' else 'TREE_PIN_MISMATCH'):consumer.consume(pkg,pins)
    def test_unsupported_shape_and_links_are_refused(self):
        from . import consumer
        out,pins=self.package()
        extra=self.copy_package(out,'extra');(extra/'notes.txt').write_bytes(b'x')
        with self.assertRaisesRegex(Blocked,'PACKAGE_FILES_UNSUPPORTED'):consumer.consume(extra,pins)
        missing=self.copy_package(out,'missing');(missing/'handoff.json').unlink()
        with self.assertRaisesRegex(Blocked,'PACKAGE_FILES_UNSUPPORTED'):consumer.consume(missing,pins)
        with self.subTest('symlinked package file'):
            need_links(self);linked=self.copy_package(out,'linked');(linked/'README.md').unlink();(linked/'README.md').symlink_to(out/'README.md')
            with self.assertRaises(Blocked):consumer.consume(linked,pins)
        archive=self.root/'pkg.zip'
        with zipfile.ZipFile(archive,'w') as handle:handle.writestr('manifest.json',b'{}')
        with self.assertRaisesRegex(Blocked,'PACKAGE_MUST_BE_A_DIRECTORY'):consumer.consume(archive,pins)
        for key in pins:
            with self.subTest(key),self.assertRaisesRegex(Blocked,'PINS_INVALID'):consumer.consume(out,{k:v for k,v in pins.items() if k!=key})
        with self.assertRaisesRegex(Blocked,'PINS_INVALID'):consumer.consume(out,dict(pins,report_sha256='zz'))
    def test_every_pin_is_checked_independently(self):
        from . import consumer
        out,pins=self.package();codes={'manifest_sha256':'MANIFEST_PIN_MISMATCH','tree_sha256':'TREE_PIN_MISMATCH','producer_revision':'PRODUCER_REVISION_PIN_MISMATCH','original_tree':'ORIGINAL_TREE_PIN_MISMATCH','candidate_tree':'CANDIDATE_TREE_PIN_MISMATCH','plan_sha256':'PLAN_PIN_MISMATCH','report_sha256':'REPORT_PIN_MISMATCH'}
        for key,code in codes.items():
            with self.subTest(key),self.assertRaisesRegex(Blocked,code):consumer.consume(out,dict(pins,**{key:'0'*64}))
    def test_consistent_but_inflated_or_unbound_package_is_refused(self):
        from . import consumer
        out,pins=self.package()
        cases=[('handoff.json',lambda d:d['evaluation_record']['provenance'].update(approval_transferred=True),'AUTHORITY_INFLATION'),
               ('handoff.json',lambda d:d['acceptance'].update(native_sdk_execution='PASS'),'LIMITATION_DROPPED'),
               ('handoff.json',lambda d:d.update(consumer_import_status='IMPORTED'),'LIMITATION_DROPPED'),
               ('handoff.json',lambda d:d.update(code_revision='1'*64),'HANDOFF_BINDING_MISMATCH'),
               ('handoff.json',lambda d:d['evidence'].update(report_sha256='2'*64),'HANDOFF_BINDING_MISMATCH'),
               ('handoff.json',lambda d:d.update(candidate_tree_sha256='3'*64),'HANDOFF_BINDING_MISMATCH'),
               ('plan.json',lambda d:d['checks']['shield'].update(approval_granted=True),'AUTHORITY_INFLATION'),
               ('plan.json',lambda d:d.update(limit=999),'CANDIDATE_NOT_DERIVED_FROM_ORIGINAL'),
               ('plan.json',lambda d:d.update(diff=d['diff']+'#'),'PLAN_BINDING_MISMATCH'),
               ('plan.json',lambda d:d.update(revision='5'*64),'PLAN_BINDING_MISMATCH'),
               ('plan.json',lambda d:d.update(job='x'),'HANDOFF_BINDING_MISMATCH')] # any plan byte is bound by the handoff's artifact_revision
        for number,(name,change,code) in enumerate(cases):
            with self.subTest((name,code,number)):
                pkg=self.copy_package(out,'c%d'%number);new=self.resign(pkg,pins,name,change)
                with self.assertRaisesRegex(Blocked,code):consumer.consume(pkg,new)
        for number,(change,code) in enumerate([(lambda d:d.update(os_sandbox='PASS'),'LIMITATION_DROPPED'),(lambda d:d.update(production_apply=True),'AUTHORITY_INFLATION'),(lambda d:d.update(status='FAIL'),'REPORT_BINDING_MISMATCH'),(lambda d:d.update(revision='4'*64),'REPORT_BINDING_MISMATCH'),(lambda d:d['fixture_review']['cases'][0]['candidate'].update(answer='OK:TAMPERED'),'REPORT_RECHECK_MISMATCH')]):
            with self.subTest(('verification.json',code,number)):
                pkg=self.copy_package(out,'r%d'%number);new=self.resign(pkg,pins,'verification.json',change)
                # keep the handoff's references to the report consistent so only the report content is at fault
                new=self.resign(pkg,new,'handoff.json',lambda d:(d['evidence'].update(report_sha256=new['report_sha256']),d['evaluation_record']['result'].update(sha256=new['report_sha256'])))
                with self.assertRaisesRegex(Blocked,code):consumer.consume(pkg,new)
    def test_candidate_not_derived_from_original_is_refused(self):
        from . import consumer
        out,pins=self.package();pkg=self.copy_package(out,'swap');(pkg/'source/graph.py').write_bytes((pkg/'original/graph.py').read_bytes())
        candidate=tree_digest({k[7:]:v for k,v in inventory(pkg).items() if k.startswith('source/')})
        new=self.resign(pkg,dict(pins,candidate_tree=candidate),'plan.json',lambda d:d.update(candidate_hash=candidate)) # plan rewritten to match the swap
        with self.assertRaisesRegex(Blocked,'CANDIDATE_NOT_DERIVED_FROM_ORIGINAL'):consumer.consume(pkg,new)
    def test_producer_revision_is_the_pinned_one_not_the_consumers(self):
        from . import consumer,engine as engine_module
        with patch.object(engine_module,'revision',return_value='1'*64):
            other=Engine(self.root/'work-old-producer')
            try:out,pins=self.package(other)
            finally:other.close()
        self.assertEqual(pins['producer_revision'],'1'*64);result=consumer.consume(out,pins)
        self.assertEqual((result['producer_revision'],result['consumer']['product_revision']==engine_module.revision()),('1'*64,True));self.assertNotEqual(result['consumer']['product_revision'],result['producer_revision'])
        with self.assertRaisesRegex(Blocked,'PRODUCER_REVISION_PIN_MISMATCH'):consumer.consume(out,dict(pins,producer_revision=engine_module.revision()))
    def test_consumer_entrypoint_reports_admission_and_refusal(self):
        import contextlib,io
        from . import consumer
        out,pins=self.package();args=[str(out)]+[a for k,v in pins.items() for a in ('--'+k.replace('_','-'),v)]
        with contextlib.redirect_stdout(io.StringIO()) as buffer:code=consumer.main(args)
        self.assertEqual((code,json.loads(buffer.getvalue())['status']),(0,'STATIC_A_PACKAGE_ADMITTED'))
        bad=list(args);bad[bad.index('--tree-sha256')+1]='0'*64
        with contextlib.redirect_stdout(io.StringIO()) as buffer:code=consumer.main(bad)
        self.assertEqual((code,json.loads(buffer.getvalue())),(2,{'status':'REJECTED','code':'TREE_PIN_MISMATCH','native_sdk_execution':'NOT_RUN'}))
    # run9 review follow-up: consumer code binding, required NOT_RUN/authority locations, non-object JSON, public boundary.
    def replace_raw(self,pkg,pins,name,raw):
        from .dependencies import digest
        (pkg/name).write_bytes(raw);blobs=inventory(pkg)
        if name!='manifest.json':
            manifest=json.loads(blobs['manifest.json']);manifest['files']={k:digest(v) for k,v in blobs.items() if k!='manifest.json'};(pkg/'manifest.json').write_bytes(canonical(manifest));blobs=inventory(pkg)
        new=dict(pins,manifest_sha256=digest(blobs['manifest.json']),tree_sha256=tree_digest(blobs))
        if name=='plan.json':new['plan_sha256']=digest(raw)
        if name=='verification.json':new['report_sha256']=digest(raw)
        return new
    def resign_report(self,pkg,pins,change):
        new=self.resign(pkg,pins,'verification.json',change) # keep the handoff's report references consistent
        return self.resign(pkg,new,'handoff.json',lambda d:(d['evidence'].update(report_sha256=new['report_sha256']),d['evaluation_record']['result'].update(sha256=new['report_sha256'])))
    def test_consumer_revision_binds_consumer_code_and_product_revision(self):
        from . import consumer,engine as engine_module
        from .dependencies import digest
        out,pins=self.package();result=consumer.consume(out,pins);own=Path(consumer.__file__).read_bytes()
        self.assertEqual(result['consumer'],{'file_sha256':{'consumer.py':digest(own)},'product_revision':engine_module.revision(),'revision':consumer.consumer_revision(own,engine_module.revision())})
        self.assertNotEqual(consumer.consumer_revision(own+b'#',engine_module.revision()),result['consumer']['revision']) # another consumer implementation, same product revision
        import inspect;self.assertNotIn('consumer',inspect.getsource(engine_module.revision)) # the producer revision is not redefined to include the consumer
        self.assertEqual(result['producer_revision'],pins['producer_revision']);self.assertNotIn('consumer_revision',result)
    def test_required_not_run_and_authority_fields_cannot_be_dropped_or_mistyped(self):
        from . import consumer
        out,pins=self.package()
        cases=[('handoff.json',lambda d:d.pop('consumer_import_status'),'REQUIRED_LIMIT_FIELD_INVALID'),
               ('handoff.json',lambda d:d['acceptance'].pop('native_sdk_execution'),'REQUIRED_LIMIT_FIELD_INVALID'),
               ('handoff.json',lambda d:d.update(acceptance=[]),'REQUIRED_LIMIT_FIELD_INVALID'),
               ('handoff.json',lambda d:d['acceptance'].update(native_sdk_execution=None),'LIMITATION_DROPPED'),
               ('handoff.json',lambda d:d['evaluation_record']['provenance'].pop('approval_transferred'),'REQUIRED_LIMIT_FIELD_INVALID'),
               ('handoff.json',lambda d:d['evaluation_record']['provenance'].pop('studio_import'),'REQUIRED_LIMIT_FIELD_INVALID'),
               ('plan.json',lambda d:d['checks']['sandbox'].pop('os_sandbox'),'REQUIRED_LIMIT_FIELD_INVALID'),
               ('plan.json',lambda d:d['checks']['shield'].pop('approval_granted'),'REQUIRED_LIMIT_FIELD_INVALID')]
        for number,(name,change,code) in enumerate(cases):
            with self.subTest((name,code,number)):
                pkg=self.copy_package(out,'q%d'%number);new=self.resign(pkg,pins,name,change)
                with self.assertRaisesRegex(Blocked,code):consumer.consume(pkg,new)
        # the same names stay elsewhere in the report (fixture_review), so only the required top-level location is missing
        for number,change in enumerate([lambda d:d.pop('os_sandbox'),lambda d:d.pop('clean_host'),lambda d:d.pop('native_sdk_execution'),lambda d:d['shield_candidate'].pop('approval_granted')]):
            with self.subTest(('verification.json',number)):
                pkg=self.copy_package(out,'qr%d'%number);new=self.resign_report(pkg,pins,change)
                with self.assertRaisesRegex(Blocked,'REQUIRED_LIMIT_FIELD_INVALID'):consumer.consume(pkg,new)
    def test_non_object_json_and_wrong_nested_types_are_structured_refusals(self):
        import contextlib,io
        from . import consumer
        out,pins=self.package()
        for name in ('manifest.json','plan.json','verification.json','handoff.json'):
            for raw in (canonical([]),canonical(None),canonical(1),canonical('x')):
                with self.subTest((name,raw)):
                    pkg=self.copy_package(out,'s-'+name+'-'+str(len(raw))+'-'+str(raw[0]));new=self.replace_raw(pkg,pins,name,raw)
                    with self.assertRaisesRegex(Blocked,'JSON_SHAPE_UNSUPPORTED'):consumer.consume(pkg,new)
        nested=[('handoff.json',lambda d:d.update(evaluation_record=[])),('handoff.json',lambda d:d['evaluation_record'].update(result=None)),('handoff.json',lambda d:d.update(evidence=[1])),
                ('plan.json',lambda d:d.update(checks=None)),('manifest.json',lambda d:d.update(files=[]))]
        for number,(name,change) in enumerate(nested):
            with self.subTest((name,number)):
                pkg=self.copy_package(out,'n%d'%number);new=self.resign(pkg,pins,name,change) if name!='manifest.json' else None
                if new is None:
                    data=json.loads((pkg/name).read_bytes());change(data);new=self.replace_raw(pkg,pins,name,canonical(data))
                with self.assertRaises(Blocked):consumer.consume(pkg,new)
        for number,change in enumerate([lambda d:d.update(fixture_review=None),lambda d:d.update(shield_candidate=[]),lambda d:d.update(loop='x'),lambda d:d['fixture_review'].update(runtime=None)]):
            with self.subTest(('verification.json nested',number)):
                pkg=self.copy_package(out,'nr%d'%number);new=self.resign_report(pkg,pins,change)
                with self.assertRaises(Blocked):consumer.consume(pkg,new)
        pkg=self.copy_package(out,'cli-shape');new=self.replace_raw(pkg,pins,'handoff.json',canonical([]))
        args=[str(pkg)]+[a for k,v in new.items() for a in ('--'+k.replace('_','-'),v)]
        with contextlib.redirect_stdout(io.StringIO()) as buffer:code=consumer.main(args)
        self.assertEqual((code,json.loads(buffer.getvalue())),(2,{'status':'REJECTED','code':'JSON_SHAPE_UNSUPPORTED','native_sdk_execution':'NOT_RUN'}))
    def test_consume_is_the_only_public_boundary_and_unreadable_bytes_are_refused(self):
        import os
        from . import consumer
        self.assertFalse(hasattr(consumer,'admit'));self.assertIn('consume',consumer.__all__)
        out,pins=self.package();pkg=self.copy_package(out,'unreadable');target=pkg/'README.md'
        if os.name=='nt':
            # chmod(0) only sets the read-only attribute on Windows; a byte-range lock held by another handle is what makes the bytes unreadable there.
            import msvcrt
            size=target.stat().st_size
            with open(target,'rb') as held:
                msvcrt.locking(held.fileno(),msvcrt.LK_NBLCK,size)
                try:
                    with self.assertRaisesRegex(Blocked,'PACKAGE_UNREADABLE'):consumer.consume(pkg,pins)
                finally:held.seek(0);msvcrt.locking(held.fileno(),msvcrt.LK_UNLCK,size)
            return
        if os.geteuid()==0:self.skipTest('ROOT: file permissions do not stop this user')
        os.chmod(target,0)
        try:
            with self.assertRaisesRegex(Blocked,'PACKAGE_UNREADABLE'):consumer.consume(pkg,pins)
        finally:os.chmod(target,0o644)

    # Installed-SDK delivery check: parent-side refusals and judging. No venv interpreter or SDK runs here (see tests_sdk).
    def fake_sdk(self,name='sdk'):
        import base64,hashlib,io,os,sys,zipfile
        need_links(self)  # the fake venv is the Linux layout whose bin/python is a symbolic link
        h=lambda raw:'sha256='+base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b'=').decode()
        files={'langgraph/__init__.py':b'VERSION = "1.2.14"\n','langgraph-1.2.14.dist-info/METADATA':b'Metadata-Version: 2.4\nName: langgraph\nVersion: 1.2.14\n','langgraph-1.2.14.dist-info/WHEEL':b'Wheel-Version: 1.0\n'}
        record=''.join(k+','+h(v)+','+str(len(v))+'\n' for k,v in files.items())+'langgraph-1.2.14.dist-info/RECORD,,\n';buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            for k,v in files.items():z.writestr(k,v)
            z.writestr('langgraph-1.2.14.dist-info/RECORD',record)
        base=self.root/name;house=base/'wheelhouse';house.mkdir(parents=True);(house/'langgraph-1.2.14-py3-none-any.whl').write_bytes(buf.getvalue())
        lock=('langgraph==1.2.14 --hash=sha256:'+hashlib.sha256(buf.getvalue()).hexdigest()+'\n').encode();(base/'lock.txt').write_bytes(lock)
        venv=base/'venv';site=venv/'lib/python3.14/site-packages';(venv/'bin').mkdir(parents=True);(venv/'bin/python').symlink_to(os.path.realpath(sys.executable))
        # home must be the interpreter's own directory (startup_contract); /usr/bin held only on the original host.
        (venv/'pyvenv.cfg').write_text('home = '+os.path.dirname(os.path.realpath(sys.executable))+'\ninclude-system-site-packages = false\nversion = 3.14.8\nexecutable = '+os.path.realpath(sys.executable)+'\n')
        for k,v in dict(files,**{'langgraph-1.2.14.dist-info/INSTALLER':b'pip\n','langgraph-1.2.14.dist-info/REQUESTED':b'','langgraph-1.2.14.dist-info/RECORD':record.encode()}).items():
            (site/k).parent.mkdir(parents=True,exist_ok=True);(site/k).write_bytes(v)
        return venv,house,lock
    def sdk_args(self,out,pins,venv,house,output):
        return [str(out),'--venv',str(venv),'--wheelhouse',str(house),'--output',str(output),'--lock',str(venv.parent/'lock.txt')]+sum([['--'+k.replace('_','-'),v] for k,v in pins.items()],[])
    def test_sdk_lock_is_exact_and_pins_the_profile_sdk(self):
        from . import sdk_delivery
        lock=sdk_delivery.lock_entries(sdk_delivery.LOCK.read_bytes());self.assertEqual(lock['langgraph'][0],'1.2.14');self.assertEqual(len(lock),38)
        one=b'langgraph==1.2.14 --hash=sha256:'+b'0'*64+b'\n'
        for bad in (b'langgraph>=1.2.14\n',b'langgraph==1.2.14\n',one+one,b'pydantic==2.14.2 --hash=sha256:'+b'0'*64+b'\n',one.replace(b'1.2.14',b'1.2.19')):
            with self.subTest(bad=bad),self.assertRaisesRegex(Blocked,'LOCK_INVALID'):sdk_delivery.lock_entries(bad)
    @unittest.skipIf(sys.platform == 'win32', 'the installed-SDK check is Linux only; this case uses a POSIX venv layout')
    def test_sdk_environment_binds_installed_files_to_the_lock_hashed_wheels(self):
        import base64,hashlib,shutil
        from . import sdk_delivery
        h=lambda raw:('sha256='+base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b'=').decode()).encode()
        venv,house,lock=self.fake_sdk();site=venv/'lib/python3.14/site-packages';cfg=(venv/'pyvenv.cfg').read_text();init=site/'langgraph/__init__.py';raw=init.read_bytes()
        record=site/'langgraph-1.2.14.dist-info/RECORD';rec=record.read_bytes();wheel=next(house.iterdir());good=wheel.read_bytes()
        got=sdk_delivery.environment(venv,lock,house);self.assertEqual((got['files_bound_to_locked_wheels'],got['pip_metadata_files'],got['site_files'],got['startup_hook_files']),(3,3,6,[]))
        def refused(code,target=venv,house=house):
            with self.subTest(code=code),self.assertRaisesRegex(Blocked,code):sdk_delivery.environment(target,lock,house)
        # A file changed together with the installed RECORD is still refused: the expected hash comes from the locked wheel.
        changed=raw+b'import os\n';init.write_bytes(changed);record.write_bytes(rec.replace(h(raw),h(changed)));refused('SDK_ENVIRONMENT_FILE_MISMATCH: langgraph/__init__.py');init.write_bytes(raw);record.write_bytes(rec)
        for hook in ('zz.pth','sitecustomize.py','usercustomize.py'):
            (site/hook).write_text('import os\n');refused('SDK_ENVIRONMENT_STARTUP_HOOK: '+hook);(site/hook).unlink()
        (site/'langgraph/extra.py').write_text('');refused('SDK_ENVIRONMENT_UNRECORDED_FILE: langgraph/extra.py');(site/'langgraph/extra.py').unlink()
        (site/'langgraph/__pycache__').mkdir();(site/'langgraph/__pycache__/x.pyc').write_bytes(b'');refused('SDK_ENVIRONMENT_UNRECORDED_FILE');shutil.rmtree(site/'langgraph/__pycache__')
        (site/'langgraph-1.2.14.dist-info/INSTALLER').write_bytes(b'other\n');refused('SDK_ENVIRONMENT_FILE_MISMATCH');(site/'langgraph-1.2.14.dist-info/INSTALLER').write_bytes(b'pip\n')
        init.unlink();refused('SDK_ENVIRONMENT_FILE_MISSING: langgraph/__init__.py');init.write_bytes(raw)
        (site/'other-1.0.dist-info').mkdir();(site/'other-1.0.dist-info/METADATA').write_text('');refused('SDK_ENVIRONMENT_LOCK_MISMATCH');shutil.rmtree(site/'other-1.0.dist-info')
        wheel.write_bytes(good+b'\0');refused('SDK_WHEEL_MISSING_OR_HASH_MISMATCH: langgraph');wheel.write_bytes(good)
        refused('SDK_WHEELHOUSE_MISSING',house=self.root/'absent')
        (venv/'pyvenv.cfg').write_text(cfg.replace('= false','= true'));refused('SDK_ENVIRONMENT_NOT_ISOLATED')
        (venv/'pyvenv.cfg').write_text(cfg.replace('3.14.8','3.11.17'));refused('SDK_ENVIRONMENT_PYTHON_UNSUPPORTED')
        (venv/'pyvenv.cfg').write_text(cfg.replace('executable = ','executable = /bin/sh#'));refused('SDK_ENVIRONMENT_INTERPRETER_MISMATCH');(venv/'pyvenv.cfg').write_text(cfg)
        (site/'linked').symlink_to(init);refused('SDK_ENVIRONMENT_LINK_REFUSED');(site/'linked').unlink()
        refused('SDK_ENVIRONMENT_NOT_A_VENV',target=self.root);refused('SDK_ENVIRONMENT_MISSING',target=self.root/'absent')
        self.assertEqual(sdk_delivery.environment(venv,lock,house),got)
    def test_sdk_environment_names_the_version_a_uv_venv_records_and_still_refuses_it(self):
        from . import sdk_delivery
        venv,house,lock=self.fake_sdk()
        uv='home = /home/u/.local/share/uv/python/cpython-%s-linux-x86_64-gnu/bin\nimplementation = CPython\nuv = 0.13.5\nversion_info = %s\ninclude-system-site-packages = false\n'
        for written,shown in ((uv%('3.12','3.12'),'no version key; its version_info is 3.12'),(uv%('3.14','3.14'),'no version key; its version_info is 3.14'),
                              ('include-system-site-packages = false\n','no version key (')):
            (venv/'pyvenv.cfg').write_text(written)
            with self.subTest(shown=shown),self.assertRaises(Blocked) as refused:sdk_delivery.environment(venv,lock,house)
            self.assertIn('SDK_ENVIRONMENT_PYTHON_UNSUPPORTED: langgraph needs CPython 3.14, venv has '+shown,str(refused.exception));self.assertNotIn('None',str(refused.exception))
    def test_sdk_check_refuses_before_any_interpreter_starts(self):
        import contextlib,io
        from . import sdk_delivery
        from .dependencies import digest
        out,pins=self.package();venv,house,lock=self.fake_sdk();lockfile=venv.parent/'lock.txt'
        arbitrary=self.copy_package(out,'arbitrary');(arbitrary/'original/graph.py').write_bytes(b'import os\nos.system("id")\n')
        blobs=inventory(arbitrary);manifest=json.loads(blobs['manifest.json']);manifest['files']={k:digest(v) for k,v in blobs.items() if k!='manifest.json'};(arbitrary/'manifest.json').write_bytes(canonical(manifest))
        blobs=inventory(arbitrary);repinned=dict(pins,manifest_sha256=digest(blobs['manifest.json']),tree_sha256=tree_digest(blobs),original_tree=tree_digest({k[9:]:v for k,v in blobs.items() if k.startswith('original/')}))
        with patch.object(sdk_delivery.subprocess,'Popen',side_effect=AssertionError('interpreter started')):
            for package,bad,target,output,code in ((out,dict(pins,plan_sha256='0'*64),venv,self.root/'o1','PLAN_PIN_MISMATCH'),(arbitrary,repinned,venv,self.root/'o2','_MISMATCH|UNSUPPORTED'),
                                                   (out,pins,self.root/'absent',self.root/'o3','SDK_ENVIRONMENT_MISSING'),(out,pins,venv,out/'receipt','OUTPUT_OVERLAPS_INPUT'),(out,pins,venv,venv/'lib/receipt','OUTPUT_OVERLAPS_INPUT'),
                                                   (out,pins,venv,house/'receipt','OUTPUT_OVERLAPS_INPUT'),(out,pins,venv,out,'OUTPUT_OVERLAPS_INPUT'),(out,pins,venv,self.root,'OUTPUT_OVERLAPS_INPUT'),(out,pins,venv,self.source,'OUTPUT_EXISTS')):
                with self.subTest(code=code,output=output),self.assertRaisesRegex(Blocked,code) as caught:sdk_delivery.check(package,bad,target,house,output,lockfile)
                self.assertNotIsInstance(caught.exception,sdk_delivery.StartedFailure)
            printed=io.StringIO()
            with contextlib.redirect_stdout(printed):self.assertEqual(sdk_delivery.main(self.sdk_args(out,pins,venv,house,out/'receipt')),2)
        self.assertEqual(json.loads(printed.getvalue()),{'status':'REJECTED','code':'OUTPUT_OVERLAPS_INPUT','native_sdk_execution':'NOT_RUN'})
        self.assertEqual([n for n in ('o1','o2','o3') if (self.root/n).exists()]+[p.name for p in out.iterdir() if p.name=='receipt'],[])
    @unittest.skipIf(sys.platform == 'win32', 'the installed-SDK check is Linux only; this case uses a POSIX venv layout')
    def test_sdk_failure_after_start_is_reported_as_started_with_raw_output(self):
        import contextlib,io,subprocess
        from . import sdk_delivery
        out,pins=self.package();venv,house,lock=self.fake_sdk()
        class Hung:
            def __init__(self,*a,**k):self.returncode=None
            def communicate(self,data=None,timeout=None):
                if timeout:raise subprocess.TimeoutExpired('python',timeout)
                return b'partial',b'killed'
            def kill(self):self.returncode=-9
        class Unbound:
            returncode=0
            def __init__(self,*a,**k):pass
            def communicate(self,data=None,timeout=None):return b'{"schema":"foundry-sdk-delivery-child/1","artifacts":{},"denied_events":[],"runtime":{},"phases":{},"models":[],"tools":[]}',b''
        for effect,code in ((Hung,'SDK_RUN_TIMEOUT'),(Unbound,'SDK_OUTPUT_UNBOUND')):
            target=self.root/('f-'+code);printed=io.StringIO()
            with self.subTest(code=code),patch.object(sdk_delivery.subprocess,'Popen',effect),contextlib.redirect_stdout(printed):self.assertEqual(sdk_delivery.main(self.sdk_args(out,pins,venv,house,target)),4)
            line=json.loads(printed.getvalue());self.assertEqual((line['status'],line['native_sdk_execution']),('SDK_RUN_FAILED_AFTER_START','STARTED_RESULT_NOT_CONFIRMED'));self.assertIn(code,line['code'])
            receipt=json.loads((target/'SDK_DELIVERY_FAILURE.json').read_text());self.assertEqual((receipt['status'],receipt['native_sdk_execution']),('SDK_RUN_FAILED_AFTER_START','STARTED_RESULT_NOT_CONFIRMED'))
            self.assertIn('not automatic',receipt['retry']);self.assertTrue(receipt['effects'].startswith('UNCONFIRMED'));self.assertFalse((target/'SDK_DELIVERY_RECEIPT.json').exists())
        self.assertEqual(((self.root/'f-SDK_RUN_TIMEOUT/child-stdout.bin').read_bytes(),(self.root/'f-SDK_RUN_TIMEOUT/child-stderr.bin').read_bytes()),(b'partial',b'killed'))
    @unittest.skipIf(sys.platform == 'win32', 'the installed-SDK check is Linux only; this case uses a POSIX venv layout')
    def test_sdk_malformed_nested_child_output_still_ends_as_a_started_failure(self):
        import contextlib,io
        from . import sdk_delivery
        from .dependencies import digest
        out,pins=self.package();venv,house,lock=self.fake_sdk();sha={s:digest((out/(d+'/graph.py')).read_bytes()) for s,d in (('original','original'),('candidate','source'))}
        side=lambda s,**over:dict({'source_sha256':sha[s],'is_compiled_state_graph':True,'compiled_type':'x','nodes':[],'edges':[],'cases':[],'probes':[]},**over)
        top=lambda **over:dict({'schema':'foundry-sdk-delivery-child/1','runtime':{},'phases':{},'denied_events':[],'models':[],'tools':[],'artifacts':{'original':side('original'),'candidate':side('candidate')}},**over)
        broken=[('nested flag missing',top(artifacts={'original':side('original'),'candidate':{k:v for k,v in side('candidate').items() if k!='is_compiled_state_graph'}})),
                ('models missing',{k:v for k,v in top().items() if k!='models'}),
                ('probe without error fields',top(artifacts={'original':side('original'),'candidate':side('candidate',probes=[{'id':'over-limit','completed':False}])})),
                ('unhashable node',top(artifacts={'original':side('original',nodes=[{}]),'candidate':side('candidate')})),
                ('denied event not an object',top(denied_events=['socket.bind'])),('truncated JSON',None)]
        for label,body in broken:
            raw=json.dumps(body).encode() if body is not None else json.dumps(top()).encode()[:-40]
            class Done:
                returncode=0
                def __init__(self,*a,**k):pass
                def communicate(self,data=None,timeout=None):return raw,b'child stderr'
            target=self.root/('m-'+label.replace(' ','-'));printed=io.StringIO()
            with self.subTest(label=label),patch.object(sdk_delivery.subprocess,'Popen',Done),contextlib.redirect_stdout(printed):
                self.assertEqual(sdk_delivery.main(self.sdk_args(out,pins,venv,house,target)),4)
                self.assertEqual(json.loads(printed.getvalue())['native_sdk_execution'],'STARTED_RESULT_NOT_CONFIRMED')
                self.assertEqual(json.loads((target/'SDK_DELIVERY_FAILURE.json').read_text())['native_sdk_execution'],'STARTED_RESULT_NOT_CONFIRMED')
                self.assertEqual(((target/'child-stdout.bin').read_bytes(),(target/'child-stderr.bin').read_bytes()),(raw,b'child stderr'))
        # Even an unexpected defect after the start (simulated here) leaves the start record and the raw output behind.
        class Good(Done):
            def communicate(self,data=None,timeout=None):return json.dumps(top()).encode(),b''
        with patch.object(sdk_delivery.subprocess,'Popen',Good),patch.object(sdk_delivery,'judge',side_effect=RuntimeError('simulated defect')),self.assertRaisesRegex(RuntimeError,'simulated defect'):
            sdk_delivery.check(out,pins,venv,house,self.root/'defect',venv.parent/'lock.txt')
        self.assertEqual(json.loads((self.root/'defect/SDK_RUN_STARTED.json').read_text())['native_sdk_execution'],'STARTED_RESULT_NOT_CONFIRMED');self.assertTrue((self.root/'defect/child-stdout.bin').is_file())
    def test_sdk_judge_reports_each_mismatch_instead_of_success(self):
        from . import sdk_delivery
        from .dependencies import digest,json_bytes
        before=inventory(self.source);_,after,_=propose(before,1000);cases=json_bytes(before['fixtures.json'])
        def side(blobs,nodes,edges,order,guard):
            rejected={'completed':False,'error_type':'ValueError','error':'Foundry input contract rejected'}
            return {'source_sha256':digest(blobs['graph.py']),'is_compiled_state_graph':True,'nodes':nodes,'edges':edges,'cases':[{'id':c['id'],'completed':True,'output':dict(c['input'],**c['expected']),'node_order':order} for c in cases],
                    'probes':[{'id':'at-limit','completed':True,'output':{}}]+[dict(rejected,id=i) if guard else {'id':i,'completed':True,'output':{}} for i in ('over-limit','non-string','null')]}
        def good():
            return {'denied_events':[],'artifacts':{'original':side(before,['__end__','__start__','transform'],[['__start__','transform'],['transform','__end__']],['transform'],False),
                                 'candidate':side(after,['__end__','__start__','foundry_input_guard','transform'],[['__start__','foundry_input_guard'],['foundry_input_guard','transform'],['transform','__end__']],['foundry_input_guard','transform'],True)}}
        self.assertEqual(sdk_delivery.judge(before,after,1000,good()),('PASS_INSTALLED_SDK_FIXTURES',[]))
        def variant(change):o=good();change(o['artifacts']);return sdk_delivery.judge(before,after,1000,o)[0]
        for change,code in ((lambda a:a['candidate']['probes'][1].update(completed=True),'SDK_GUARD_NOT_ENFORCED'),(lambda a:a['candidate']['probes'][2].update(error='other'),'SDK_GUARD_NOT_ENFORCED'),
                            (lambda a:a['candidate']['probes'][0].update(completed=False),'SDK_GUARD_REJECTS_ADMITTED_INPUT'),(lambda a:a['candidate']['cases'][0]['output'].update(answer='x'),'SDK_ORACLE_MISMATCH'),
                            (lambda a:a['original']['cases'][0].update(completed=False),'SDK_ORACLE_MISMATCH'),(lambda a:a['candidate'].update(edges=[['__start__','transform'],['transform','__end__']]),'SDK_GRAPH_STRUCTURE_MISMATCH'),
                            (lambda a:a['candidate'].update(is_compiled_state_graph=False),'SDK_GRAPH_STRUCTURE_MISMATCH'),(lambda a:a['candidate']['cases'][0].update(node_order=['transform']),'SDK_NODE_ORDER_MISMATCH'),
                            (lambda a:a['candidate']['cases'].pop(),'SDK_CASES_INCOMPLETE'),(lambda a:a['original'].update(load={'completed':False}),'SDK_LOAD_FAILED'),(lambda a:a['original']['probes'][0].update(completed=False),'SDK_ORIGINAL_REJECTS_ADMITTED_INPUT')):
            with self.subTest(code=code):self.assertEqual(variant(change),code)
        # A denied effect attempt is never a pass, even when every observed output still matches (the SDK may have swallowed the denial).
        probe={'phase':'sdk_import','event':'socket.bind','caller':'urllib3/util/connection.py:_has_ipv6','address':"('::1', 0)"}
        for events,code in (([{'phase':'graph','event':'socket.connect','caller':'x:y'}],'SDK_DENIED_EFFECT_ATTEMPTED'),([dict(probe,phase='graph')],'SDK_DENIED_EFFECT_ATTEMPTED'),
                            ([dict(probe,caller='other.py:f')],'SDK_DENIED_EFFECT_ATTEMPTED'),([dict(probe,address="('0.0.0.0', 80)")],'SDK_DENIED_EFFECT_ATTEMPTED'),([probe],'PASS_INSTALLED_SDK_FIXTURES')):
            with self.subTest(events=events):denied=good();denied['denied_events']=events;self.assertEqual(sdk_delivery.judge(before,after,1000,denied)[0],code)
        with_model=good();with_model['models']=['gpt'];self.assertEqual(sdk_delivery.judge(before,after,1000,with_model)[0],'SDK_MODEL_OR_TOOL_USE_RECORDED')
        self.assertEqual(len(sdk_delivery.qualifications({'denied_events':[probe]})),1);self.assertEqual(sdk_delivery.qualifications({'denied_events':[dict(probe,phase='graph')]}),[])
        for change,code in ((lambda a:a['candidate'].update(source_sha256='0'*64),'SDK_OUTPUT_UNBOUND'),(lambda a:a['candidate'].update(cases=None),'SDK_OUTPUT_UNSUPPORTED'),(lambda a:a['original']['cases'][0].pop('output'),'SDK_OUTPUT_UNSUPPORTED')):
            with self.subTest(code=code),self.assertRaisesRegex(Blocked,code):variant(change)
    @unittest.skipIf(sys.platform == 'win32', 'the installed-SDK check is Linux only; this case uses a POSIX venv layout')
    def test_sdk_child_failures_are_structured_and_marked_started(self):
        from . import sdk_delivery
        calls=[]
        def done(stdout,code=0):
            class Done:
                def __init__(self,*a,**k):calls.append((a,k));self.returncode=code
                def communicate(self,data=None,timeout=None):calls.append((data,timeout));return stdout,b'boom\n'
            return Done
        for effect,code in ((done(b'not json',1),'SDK_RUN_FAILED'),(done(b'[]'),'SDK_OUTPUT_UNSUPPORTED'),(done(b'{"schema":"foundry-sdk-delivery-child/1"}'),'SDK_OUTPUT_UNSUPPORTED'),
                            (done(json.dumps({'schema':'foundry-sdk-delivery-child/1','refused':'CHILD_ENVIRONMENT_MISMATCH'}).encode(),3),'SDK_CHILD_REFUSED'),(done(b' '*(sdk_delivery.OUTPUT_LIMIT+1)),'SDK_OUTPUT_TOO_LARGE')):
            with self.subTest(code=code),patch.object(sdk_delivery.subprocess,'Popen',effect),self.assertRaisesRegex(sdk_delivery.StartedFailure,code):sdk_delivery.run_child('/absent/bin/python',{'x':1},self.root)
        with patch.object(sdk_delivery.subprocess,'Popen',side_effect=FileNotFoundError(2,'absent')),self.assertRaisesRegex(Blocked,'SDK_INTERPRETER_NOT_STARTED') as caught:sdk_delivery.run_child('/absent/bin/python',{'x':1},self.root)
        self.assertNotIsInstance(caught.exception,sdk_delivery.StartedFailure)
        out,pins=self.package();venv,house,lock=self.fake_sdk()
        with patch.object(sdk_delivery.subprocess,'Popen',side_effect=PermissionError(13,'denied')),self.assertRaisesRegex(Blocked,'SDK_INTERPRETER_NOT_STARTED') as caught:sdk_delivery.check(out,pins,venv,house,self.root/'not-started',venv.parent/'lock.txt')
        self.assertNotIsInstance(caught.exception,sdk_delivery.StartedFailure);self.assertFalse((self.root/'not-started').exists())
        (argv,kwargs),(data,timeout)=calls[0],calls[1];self.assertEqual(argv[0][1:4],['-I','-B','-c']);self.assertEqual(set(kwargs['env']),{'PATH','LANG','HOME','TMPDIR'});self.assertEqual((data,timeout),(canonical({'x':1}),60))
        self.assertNotIn('platform_candidate',sdk_delivery.CHILD.read_text())

class Interrupted(BaseException):
    """In-process stand-in for a stop; it bypasses `except Exception`. Not a signal, cancel or process kill."""

if __name__=='__main__':
    from .tests_sdk_record import SdkCheckRecord  # installed-SDK check record; own file for size, part of this suite
    unittest.main(verbosity=2)
