"""Focused Tk checks of the saved-job selector and recovery record; need a usable display and are NOT part of `platform_candidate_v014.tests`.

Unit double: real Engine on a temp store, Shield/Loop unavailable, Desktop methods called directly. It is not
evidence of actual keyboard/mouse input. Without a display it FAILS with GUI_NOT_RUN (never skips), so a missing
display cannot be read as a GUI pass.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from .dependencies import cores
from .tests import fixtures

class DesktopSelection(unittest.TestCase):
    def test_selector_keeps_job_id_and_shows_its_latest_state(self):
        import tkinter as tk
        from .desktop import Desktop,STATES
        try:root=tk.Tk()
        except tk.TclError as exc:self.fail('GUI_NOT_RUN: no usable display ('+str(exc)+'); this focused Tk check did not run and is not a pass')
        root.withdraw()
        with tempfile.TemporaryDirectory() as name,patch.object(cores,'shield',return_value=cores.unavailable('Shield','unit test')),patch.object(cores,'loop',return_value=cores.unavailable('Loop','unit test')):
            ui=Desktop(root,Path(name)/'work');ui.language.set('ko');source=fixtures(Path(name))
            try:
                first=ui.engine.prepare(source)['id'];ui.refresh();ui.jobs.set(first+' | REVIEW_REQUIRED');ui.reopen()
                second=ui.engine.prepare(source)['id'];ui.engine.reject(first) # the newer job now sorts first in the list
                ui.busy=True;ui.generation+=1;ui.queue.put((ui.generation,'reject',None,None));ui.poll()
                self.assertEqual((ui.job,ui.jobs.get()),(first,first+' | REJECTED'));self.assertTrue(ui.status.get().startswith('REJECTED'));self.assertIn(STATES['REJECTED'][1],ui.next.get())
                ui.reopen();ui.refresh();ui.reopen();ui.refresh();self.assertEqual((ui.job,ui.jobs.get()),(first,first+' | REJECTED'))
                # A late result after cancellation must not switch the job or the selector.
                ui.busy=True;ui.queue.put((ui.generation-1,'inspect',ui.engine.get(second),None));ui.poll();self.assertEqual((ui.job,ui.jobs.get()),(first,first+' | REJECTED'))
                # A completed inspect makes its new job current, and the selector names that same job.
                ui.busy=True;ui.generation+=1;ui.queue.put((ui.generation,'inspect',ui.engine.get(second),None));ui.poll();self.assertEqual((ui.job,ui.jobs.get()),(second,second+' | REVIEW_REQUIRED'))
            finally:ui.close()
    def test_reopen_shows_ledger_recovery_record_and_marks_legacy_unverified(self):
        import tkinter as tk
        from .desktop import Desktop
        try:root=tk.Tk()
        except tk.TclError as exc:self.fail('GUI_NOT_RUN: no usable display ('+str(exc)+'); this focused Tk check did not run and is not a pass')
        root.withdraw()
        with tempfile.TemporaryDirectory() as name,patch.object(cores,'shield',return_value=cores.unavailable('Shield','unit test')),patch.object(cores,'loop',return_value=cores.unavailable('Loop','unit test')):
            ui=Desktop(root,Path(name)/'work');ui.language.set('ko');source=fixtures(Path(name))
            try:
                job=ui.engine.prepare(source)['id'];ui.engine.approve(job,'APPROVE '+ui.engine.get(job)['plan_hash'],ui.engine.review(job)['token']);ui.engine.apply(job)
                with self.assertRaises(OSError):ui.engine.recover(job,fail_at='before_move')
                ui.engine.recover(job);history=ui.engine.recovery_history(job)
                ui.refresh();ui.jobs.set(job+' | RECOVERED_CANDIDATE_QUARANTINED');ui.reopen();body=ui.text.get('1.0','end')
                self.assertIn('Recovery record / 복구 기록',body);self.assertIn('only attempts recorded in this ledger',body);self.assertIn('not a current byte check',body);self.assertIn('#1 '+history[0]['attempt'],body);self.assertIn('FAILED',body);self.assertIn('#2 '+history[1]['attempt'],body);self.assertIn('candidate MOVED',body);self.assertIn(history[1]['moves'][0]['target'],body)
                # Unit double for a legacy job: a recovery state with no recorded attempt.
                legacy=ui.engine.prepare(source)['id'];ui.engine.state(legacy,'RECOVERED_CANDIDATE_QUARANTINED')
                ui.refresh();ui.jobs.set(legacy+' | RECOVERED_UNCONFIRMED');ui.reopen();self.assertIn('no recovery attempt recorded',ui.text.get('1.0','end'))
                fresh=ui.engine.prepare(source)['id'];ui.refresh();ui.jobs.set(fresh+' | REVIEW_REQUIRED');ui.reopen();self.assertNotIn('복구 기록',ui.text.get('1.0','end'))
            finally:ui.close()

    def test_unconfirmed_recovery_is_visible_in_selector_status_next_action_and_reopen(self):
        import tkinter as tk
        from .desktop import Desktop,STATES
        try:root=tk.Tk()
        except tk.TclError as exc:self.fail('GUI_NOT_RUN: no usable display ('+str(exc)+'); this focused Tk check did not run and is not a pass')
        root.withdraw()
        class Stop(BaseException):pass # in-process interruption stand-in, not a signal or process kill
        real=Path.rename
        with tempfile.TemporaryDirectory() as name,patch.object(cores,'shield',return_value=cores.unavailable('Shield','unit test')),patch.object(cores,'loop',return_value=cores.unavailable('Loop','unit test')):
            ui=Desktop(root,Path(name)/'work');ui.language.set('ko');source=fixtures(Path(name))
            try:
                def saved_with_both_dirs():
                    job=ui.engine.prepare(source)['id'];ui.engine.approve(job,'APPROVE '+ui.engine.get(job)['plan_hash'],ui.engine.review(job)['token']);folder=ui.engine.folder(job);(folder/'candidate').mkdir();(folder/'candidate/marker.txt').write_bytes(b'marker')
                    with self.assertRaises(OSError):ui.engine.apply(job)
                    return job,folder
                unresolved,folder=saved_with_both_dirs()
                def stop(path,target):
                    if Path(path)==folder/'staging':raise Stop()
                    return real(path,target)
                with patch.object(Path,'rename',stop),self.assertRaises(Stop):ui.engine.recover(unresolved)
                ui.engine.state(unresolved,'UNKNOWN_RECOVERY_REQUIRED') # injected-state double: the transition Engine.__init__ applies at boot to an interrupted RECOVERING job (no real restart here)
                result=ui.engine.recover(unresolved);planned=ui.engine.recovery_history(unresolved)[0]['moves'][1]['target']
                complete,_=saved_with_both_dirs();ui.engine.recover(complete)
                ui.busy=True;ui.generation+=1;ui.job=unresolved;ui.queue.put((ui.generation,'recover',result,None));ui.poll() # the status the user sees right after pressing Recover
                self.assertTrue(ui.status.get().startswith('RECOVERED_UNCONFIRMED'));self.assertIn('UNCONFIRMED_MOVES',ui.status.get());self.assertIn(STATES['RECOVERED_UNCONFIRMED'][1],ui.next.get())
                tree=ui.widgets['jobs'];self.assertEqual([tree.item(job,'values')[1] for job in (unresolved,complete)],['복구 확인 필요','후보 격리됨']);self.assertEqual(tree.item(complete,'values')[0],source.name)
                ui.jobs.set(unresolved+' | RECOVERED_UNCONFIRMED');ui.reopen();body=ui.text.get('1.0','end')
                self.assertTrue(ui.status.get().startswith('RECOVERED_UNCONFIRMED'));self.assertIn('Recovery NOT fully confirmed',body.split('Recovery record')[0]);self.assertIn(planned,body.split('Recovery record')[0])
                ui.jobs.set(complete+' | RECOVERED_CANDIDATE_QUARANTINED');ui.reopen();body=ui.text.get('1.0','end')
                self.assertTrue(ui.status.get().startswith('RECOVERED_CANDIDATE_QUARANTINED'));self.assertNotIn('UNCONFIRMED',ui.status.get());self.assertNotIn('NOT fully confirmed',body);self.assertIn(STATES['RECOVERED_CANDIDATE_QUARANTINED'][1],ui.next.get())
            finally:ui.close()

    def test_rename_error_effect_unknown_is_visible_after_failure_and_after_recovery(self):
        import tkinter as tk
        from .desktop import Desktop,STATES
        try:root=tk.Tk()
        except tk.TclError as exc:self.fail('GUI_NOT_RUN: no usable display ('+str(exc)+'); this focused Tk check did not run and is not a pass')
        root.withdraw()
        real=Path.rename
        with tempfile.TemporaryDirectory() as name,patch.object(cores,'shield',return_value=cores.unavailable('Shield','unit test')),patch.object(cores,'loop',return_value=cores.unavailable('Loop','unit test')):
            ui=Desktop(root,Path(name)/'work');ui.language.set('ko');source=fixtures(Path(name))
            try:
                job=ui.engine.prepare(source)['id'];ui.engine.approve(job,'APPROVE '+ui.engine.get(job)['plan_hash'],ui.engine.review(job)['token']);folder=ui.engine.folder(job);(folder/'candidate').mkdir();(folder/'candidate/marker.txt').write_bytes(b'marker')
                with self.assertRaises(OSError):ui.engine.apply(job)
                def moved_then_raised(path,target): # injected: the real rename happens, then an OSError is raised
                    if Path(path)!=folder/'candidate':return real(path,target)
                    real(path,target);raise OSError(5,'injected error after the real rename')
                with patch.object(Path,'rename',moved_then_raised),self.assertRaises(OSError):ui.engine.recover(job)
                target=ui.engine.recovery_history(job)[0]['moves'][0]['target']
                ui.refresh();ui.jobs.set(job+' | RECOVERY_FAILED');ui.reopen();body=ui.text.get('1.0','end')
                self.assertIn(STATES['RECOVERY_FAILED'][1],ui.next.get());self.assertIn('candidate RENAME_FAILED (effect unknown',body)
                result=ui.engine.recover(job)
                ui.busy=True;ui.generation+=1;ui.job=job;ui.queue.put((ui.generation,'recover',result,None));ui.poll()
                self.assertTrue(ui.status.get().startswith('RECOVERED_UNCONFIRMED'));self.assertIn('RENAME_ERROR_EFFECT_UNKNOWN',ui.status.get());self.assertEqual(ui.widgets['jobs'].item(job,'values')[1],'복구 확인 필요')
                ui.jobs.set(job+' | RECOVERED_UNCONFIRMED');ui.reopen();notice=ui.text.get('1.0','end').split('Recovery record')[0]
                self.assertIn('RENAME_FAILED candidate',notice);self.assertIn('OSError: [Errno 5] injected error after the real rename',notice);self.assertIn(str(folder/'candidate')+' -> '+target,notice);self.assertIn('RENAME_ERROR_EFFECT_UNKNOWN:',notice)
            finally:ui.close()

    def test_installed_sdk_check_is_run_and_shown_with_its_job(self):
        import time
        import tkinter as tk
        from . import sdk_delivery
        from .desktop import Desktop
        from .tests_sdk_record import doubles
        try:root=tk.Tk()
        except tk.TclError as exc:self.fail('GUI_NOT_RUN: no usable display ('+str(exc)+'); this focused Tk check did not run and is not a pass')
        root.withdraw()
        def settle(ui): # the GUI's own worker thread and 50 ms poll; buttons are pressed with .invoke(), not actual input
            limit=time.monotonic()+30
            while ui.busy and time.monotonic()<limit:root.update();time.sleep(0.01)
            self.assertFalse(ui.busy)
        with tempfile.TemporaryDirectory() as name,patch.object(cores,'shield',return_value=cores.unavailable('Shield','unit test')),patch.object(cores,'loop',return_value=cores.unavailable('Loop','unit test')):
            ui=Desktop(root,Path(name)/'work');ui.language.set('ko');source=fixtures(Path(name))
            try:
                def exported(folder):
                    job=ui.engine.prepare(source)['id'];ui.engine.approve(job,'APPROVE '+ui.engine.get(job)['plan_hash'],ui.engine.review(job)['token']);ui.engine.apply(job);ui.engine.verify(job);ui.engine.export(job,Path(name)/folder);return job
                job=exported('pkg');plain=exported('pkg2');unexported=ui.engine.prepare(source)['id'];ui.refresh()
                ui.widgets['sdk_run'].invoke();settle(ui);self.assertIn('Select a saved job',ui.status.get())
                ui.jobs.set(job+' | EXPORTED');ui.reopen();self.assertIn('Installed langgraph SDK: NOT_RUN',ui.text.get('1.0','end'))
                ui.sdk_venv.set('');ui.widgets['sdk_run'].invoke();settle(ui);self.assertIn('SDK_ENVIRONMENT_NOT_CHOSEN',ui.status.get())
                # Run from the button: the venv verification and the child are doubles; check() writes the real receipt.
                (Path(name)/'venv').mkdir();(Path(name)/'house').mkdir();ui.sdk_venv.set(str(Path(name)/'venv'));ui.sdk_wheelhouse.set(str(Path(name)/'house'))
                env,child=doubles(source)
                with env,child:ui.widgets['sdk_run'].invoke();settle(ui)
                check=ui.engine.sdk_checks(job)[0];body=ui.text.get('1.0','end')
                self.assertTrue(ui.status.get().startswith('EXPORTED · SDK PASS_INSTALLED_SDK_FIXTURES'),ui.status.get())
                self.assertIn('Installed-SDK check / 설치 SDK 검사 —',body);self.assertIn('#1 PASS_INSTALLED_SDK_FIXTURES (RUN_COMPLETED) — run here',body);self.assertIn(check['file']+' (now: UNCHANGED)',body)
                self.assertIn('qualification / 단서: SDK_IMPORT_PROBE_DENIED',body);self.assertIn(ui.engine.get(job)['export_pins']['tree_sha256'],body);self.assertIn('findings / 발견: none',body)
                # Another job does not show it; an unexported job has no SDK section; reopening the job shows it again.
                ui.jobs.set(plain+' | EXPORTED');ui.reopen();body=ui.text.get('1.0','end');self.assertIn('Installed langgraph SDK: NOT_RUN',body);self.assertNotIn(check['file'],body);self.assertNotIn('SDK',ui.status.get().split(' — ')[0])
                ui.jobs.set(unexported+' | REVIEW_REQUIRED');ui.reopen();self.assertNotIn('Installed-SDK check / 설치 SDK 검사',ui.text.get('1.0','end'))
                ui.jobs.set(job+' | EXPORTED');ui.reopen();self.assertIn(check['file'],ui.text.get('1.0','end'));self.assertIn('SDK PASS_INSTALLED_SDK_FIXTURES',ui.status.get())
                # Link from the field: the folder names another job's package, so it is refused for this one and nothing is recorded.
                ui.sdk_folder.set(str(Path(check['file']).parent));ui.jobs.set(plain+' | EXPORTED');ui.reopen();ui.widgets['sdk_link'].invoke();settle(ui)
                self.assertIn('SDK_RESULT_FOR_OTHER_PACKAGE',ui.status.get());self.assertEqual(ui.engine.sdk_checks(plain),[])
                # A refused run (real venv check) is shown as REJECTED/NOT_RUN for that job.
                ui.sdk_venv.set(str(Path(name)/'absent'));ui.widgets['sdk_run'].invoke();settle(ui);body=ui.text.get('1.0','end')
                self.assertTrue(ui.status.get().startswith('EXPORTED · SDK REJECTED'),ui.status.get());self.assertIn('#1 REJECTED (NOT_RUN)',body);self.assertRegex(body,r'SDK_ENVIRONMENT_MISSING: no venv at \S+absent \(select a separately prepared CPython 3\.14 venv and wheelhouse matching the langgraph lock\) — refused before the SDK interpreter started')
            finally:ui.close()

if __name__=='__main__':unittest.main(verbosity=2)
