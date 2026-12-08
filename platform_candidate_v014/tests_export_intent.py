"""Headless export-intent transactions and presentation. No SDK/model/window."""
import json,sqlite3,unittest
from pathlib import Path
from unittest.mock import patch
from . import tests as base,engine as engine_module,workspace_lease
from .engine import Engine
from . import review_view
from .dependencies import Blocked,inventory

class Interrupted(BaseException):pass

class ExportIntent(unittest.TestCase):
    T=base.Tests;setUp=T.setUp;tearDown=T.tearDown;prepare=T.prepare;approved=T.approved;ready=T.ready;del T
    def reopen(self):
        self.engine.close();self.engine=Engine(self.root/'work')
    def stop_export(self,job,destination,partial=False):
        real=engine_module.write_blobs
        def stopped(path,blobs):
            real(path,dict([next(iter(blobs.items()))]) if partial else blobs)
            raise Interrupted('owned simulated process stop after writes')
        with patch.object(engine_module,'write_blobs',side_effect=stopped),self.assertRaises(Interrupted):self.engine.export(job,destination)
    def test_intent_is_committed_before_first_output_and_completion_is_atomic(self):
        job=self.ready()['id'];out=self.root/'output';real=engine_module.write_blobs;observed=[]
        def write(path,blobs):
            row=self.engine.get(job);history=row['exports'];observed.append(history)
            self.assertEqual(row['state'],'EXPORTING');self.assertEqual(len(history),1)
            self.assertEqual(history[0]['destination'],str(out));self.assertEqual(history[0]['events'],['INTENT'])
            self.assertEqual(history[0]['intent']['plan_hash'],row['plan_hash']);self.assertFalse(out.exists());real(path,blobs)
        with patch.object(engine_module,'write_blobs',side_effect=write):self.engine.export(job,out)
        self.assertEqual(len(observed),1);row=self.engine.get(job);item=row['exports'][0]
        self.assertEqual(item['events'],['INTENT','COMMITTED']);self.assertEqual(item['outcome'],'COMMITTED')
        self.assertEqual(item['completion']['pins'],row['export_pins']);self.assertEqual(self.engine.list()[0]['recorded_unconfirmed_exports'],0)
        history=row['exports'];self.reopen();self.assertEqual(self.engine.get(job)['exports'],history)
    def test_intent_write_failure_prevents_files_and_rolls_back_exporting(self):
        job=self.ready()['id'];out=self.root/'output'
        with patch.object(self.engine,'export_record',side_effect=sqlite3.OperationalError('injected intent failure')),patch.object(engine_module,'write_blobs') as writer:
            with self.assertRaisesRegex(sqlite3.OperationalError,'intent failure'):self.engine.export(job,out)
            writer.assert_not_called()
        self.assertEqual(self.engine.get(job)['state'],'READY_STATIC_EXPORT');self.assertEqual(self.engine.export_history(job),[]);self.assertFalse(out.exists())
    def test_partial_output_is_unconfirmed_after_reopen_and_path_visible(self):
        job=self.ready()['id'];out=self.root/'한글 residual';self.stop_export(job,out,True);self.assertEqual(len(inventory(out)),1)
        before=inventory(out);self.reopen();row=self.engine.get(job)
        self.assertEqual(row['state'],'UNKNOWN_RECOVERY_REQUIRED');self.assertIsNone(row['export_path']);self.assertIsNone(row['export_pins'])
        self.assertEqual(row['exports'][0]['outcome'],'UNCONFIRMED');self.assertEqual(row['exports'][0]['destination'],str(out))
        text=review_view.export_text(row);self.assertIn(str(out),text);self.assertIn('Effects UNCONFIRMED',text)
        with self.assertRaisesRegex(Blocked,'SDK_CHECK_NEEDS_EXPORTED_A_PACKAGE'):self.engine.sdk_pins(job)
        self.assertEqual(inventory(out),before);self.assertEqual(self.engine.list()[0]['recorded_unconfirmed_exports'],1)
    def test_complete_output_does_not_promote_uncommitted_attempt(self):
        job=self.ready()['id'];out=self.root/'output';self.stop_export(job,out);before=inventory(out);self.assertEqual(len(before),15)  # 13 + runtime-policy.json + signing-request.json
        self.reopen();row=self.engine.get(job);self.assertEqual(row['state'],'UNKNOWN_RECOVERY_REQUIRED');self.assertIsNone(row['export_pins'])
        self.assertEqual(row['exports'][0]['events'],['INTENT']);self.assertEqual(row['exports'][0]['outcome'],'UNCONFIRMED');self.assertEqual(inventory(out),before)
    def test_completion_record_failure_rolls_back_export_binding(self):
        job=self.ready()['id'];out=self.root/'output';real=self.engine.export_record
        def record(*args,**kwargs):
            if args[2]=='COMMITTED':raise sqlite3.OperationalError('injected completion failure')
            return real(*args,**kwargs)
        with patch.object(self.engine,'export_record',side_effect=record),self.assertRaisesRegex(sqlite3.OperationalError,'completion failure'):self.engine.export(job,out)
        row=self.engine.get(job);self.assertEqual(row['state'],'UNKNOWN_RECOVERY_REQUIRED');self.assertIsNone(row['export_path']);self.assertIsNone(row['export_pins'])
        self.assertEqual(row['exports'][0]['events'],['INTENT','ERROR']);self.assertEqual(row['exports'][0]['outcome'],'UNCONFIRMED');self.assertEqual(len(inventory(out)),15)
    def test_error_record_failure_retains_intent_and_original_exception(self):
        job=self.ready()['id'];out=self.root/'output';real=self.engine.export_record
        def record(*args,**kwargs):
            if args[2]=='ERROR':raise sqlite3.OperationalError('injected error log failure')
            return real(*args,**kwargs)
        with patch.object(self.engine,'export_record',side_effect=record),patch.object(engine_module,'write_blobs',side_effect=OSError('original write error')):
            with self.assertRaisesRegex(OSError,'original write error') as caught:self.engine.export(job,out)
        self.assertTrue(any('recording failed' in n for n in caught.exception.__notes__))
        self.assertEqual(self.engine.export_history(job)[0]['events'],['INTENT']);self.reopen()
        self.assertEqual(self.engine.get(job)['state'],'UNKNOWN_RECOVERY_REQUIRED');self.assertFalse(out.exists())
    def test_multiple_attempts_and_candidate_recovery_do_not_resolve_exports(self):
        job=self.ready()['id'];first=self.root/'first';second=self.root/'second';self.engine.export(job,first);self.engine.verify(job)
        self.stop_export(job,second);before={str(p):inventory(p) for p in (first,second)};self.reopen()
        history=self.engine.export_history(job);self.assertEqual([x['outcome'] for x in history],['COMMITTED','UNCONFIRMED'])
        self.assertEqual(len({x['attempt'] for x in history}),2);self.engine.recover(job)
        row=self.engine.get(job);self.assertEqual(row['state'],'RECOVERED_CANDIDATE_QUARANTINED');self.assertEqual(row['exports'],history)
        self.assertIn('Effects UNCONFIRMED',review_view.export_text(row));self.assertEqual(self.engine.list()[0]['recorded_unconfirmed_exports'],1)
        self.assertEqual({str(p):inventory(p) for p in (first,second)},before)
        other=self.prepare()['id'];self.assertEqual(self.engine.export_history(other),[])
    def test_legacy_empty_table_migration_does_not_infer_old_destination(self):
        job=self.ready()['id'];out=self.root/'legacy-unrecorded';self.stop_export(job,out)
        with self.engine.db:self.engine.db.execute('DROP TABLE export_log')
        rows=[tuple(r) for r in self.engine.db.execute('SELECT * FROM jobs')];before=inventory(out)
        self.engine.close()
        snap=workspace_lease.inspect_workspace(self.root/'work');self.assertEqual(snap['export_events'],[])
        self.engine=Engine(self.root/'work');row=self.engine.get(job)
        self.assertEqual(row['exports'],[]);self.assertIsNone(row['export_path']);self.assertEqual(row['state'],'UNKNOWN_RECOVERY_REQUIRED')
        after=[tuple(r) for r in self.engine.db.execute('SELECT * FROM jobs')]
        state_index=[c[1] for c in self.engine.db.execute('PRAGMA table_info(jobs)')].index('state')
        expected=list(rows[0]);expected[state_index]='UNKNOWN_RECOVERY_REQUIRED';self.assertEqual(after,[tuple(expected)])
        self.assertEqual(inventory(out),before);self.assertIn('Missing history does not prove',review_view.export_text(row))
    def test_read_only_inspector_reports_intent_without_acquiring_or_mutating(self):
        job=self.ready()['id'];out=self.root/'output';self.stop_export(job,out);self.engine.close()
        before={str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        snap=workspace_lease.inspect_workspace(self.root/'work');self.assertEqual(snap['export_events'][0]['destination'],str(out))
        self.assertEqual(snap['export_events'][0]['event'],'INTENT');self.assertEqual(snap['jobs'][0]['state'],'EXPORTING')
        self.assertEqual({str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()},before)
        self.engine=Engine(self.root/'work')
    def test_history_and_text_do_not_probe_destination_and_commit_not_current_integrity(self):
        job=self.ready()['id'];out=self.root/'output';self.engine.export(job,out);row=self.engine.get(job)
        with patch.object(Path,'stat',side_effect=AssertionError('destination probe forbidden')):
            self.assertEqual(self.engine.export_history(job),row['exports']);text=review_view.export_text(row)
        self.assertIn('current files not checked',text);self.assertIn(str(out),text)
    def test_preflight_destination_refusal_has_no_intent_or_output_effect(self):
        job=self.ready()['id'];out=self.root/'existing';out.mkdir();(out/'keep').write_bytes(b'preserve')
        with self.assertRaisesRegex(Blocked,'EXPORT_DESTINATION_EXISTS'):self.engine.export(job,out)
        self.assertEqual(self.engine.export_history(job),[]);self.assertEqual((out/'keep').read_bytes(),b'preserve')
    def test_missing_parent_is_refused_before_intent_and_job_stays_ready(self):
        # A missing parent folder is a preflight refusal, not an export failure that needs recovery.
        job=self.ready()['id'];out=self.root/'missing-parent'/'output'
        with self.assertRaisesRegex(Blocked,'EXPORT_PARENT_MISSING'):self.engine.export(job,out)
        self.assertEqual(self.engine.export_history(job),[]);self.assertFalse(out.parent.exists())
        self.assertEqual(self.engine.get(job)['state'],'READY_STATIC_EXPORT')
        self.assertEqual(self.engine.export(job,self.root/'output')['mode'],'A')
    def test_a_folder_made_by_someone_else_after_the_check_is_a_refusal_not_a_recovery(self):
        job=self.ready()['id'];out=self.root/'race';check=Engine.export_destination
        def late(engine,destination):
            path=check(engine,destination);path.mkdir();(path/'keep').write_bytes(b'theirs');return path
        with patch.object(Engine,'export_destination',late),self.assertRaisesRegex(Blocked,'EXPORT_DESTINATION_EXISTS: another program'):self.engine.export(job,out)
        row=self.engine.get(job);self.assertEqual((row['state'],{p.name for p in out.iterdir()},(out/'keep').read_bytes()),('READY_STATIC_EXPORT',{'keep'},b'theirs'))
        item=row['exports'][0];self.assertEqual((item['events'],item['outcome'],item['error']),(['INTENT','REFUSED'],'REFUSED','EXPORT_DESTINATION_EXISTS'))
        self.assertEqual(self.engine.list()[0]['recorded_unconfirmed_exports'],0)
        text=review_view.export_text(row);self.assertIn('No file written',text);self.assertNotIn('Effects UNCONFIRMED',text)
        self.engine.close();self.engine=Engine(self.root/'work');self.assertEqual(self.engine.get(job)['state'],'READY_STATIC_EXPORT')
        self.assertEqual(self.engine.export(job,self.root/'output')['mode'],'A');self.assertEqual([x['outcome'] for x in self.engine.get(job)['exports']],['REFUSED','COMMITTED'])
    def test_an_existing_file_deeper_in_the_output_or_an_unrecorded_refusal_stays_unconfirmed(self):
        for name,wanted in (('deep',FileExistsError),('unrecorded',FileExistsError)):
            with self.subTest(name):
                job=self.ready()['id'];out=self.root/name;record=Engine.export_record
                error=FileExistsError(17,'exists',str(out/'source' if name=='deep' else out))
                def refuse(engine,*args,**kwargs):
                    if args[2]=='REFUSED':raise sqlite3.OperationalError('injected')
                    return record(engine,*args,**kwargs)
                with patch('platform_candidate_v014.engine.write_blobs',side_effect=error),patch.object(Engine,'export_record',refuse),self.assertRaises(wanted):self.engine.export(job,out)
                row=self.engine.get(job);self.assertEqual(row['exports'][0]['outcome'],'UNCONFIRMED');self.assertEqual(row['state'],'UNKNOWN_RECOVERY_REQUIRED' if name=='deep' else 'EXPORTING')

if __name__=='__main__':unittest.main(verbosity=2)
