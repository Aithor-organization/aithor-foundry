"""Headless poll/render logic with real Engine/Tcl variables and mocked widgets.
No Tk display, window, capture, input, worker thread, SDK or model execution. This is not
native GUI acceptance. Queue messages simulate worker completion/cancellation.
"""
import queue,tkinter as tk,unittest
from unittest.mock import MagicMock,patch
from . import tests as base,engine as engine_module
from .desktop import Desktop,TEXT,ACTIONS
WARNING='EXPORT EFFECTS UNCONFIRMED'
class PollExportWarning(unittest.TestCase):
    T=base.Tests;setUp=T.setUp;tearDown=T.tearDown;prepare=T.prepare;approved=T.approved;ready=T.ready;del T
    def ui(self,job):
        ui=Desktop.__new__(Desktop);ui.root=MagicMock();ui.root.after.return_value='owned-test-poll'
        ui.engine=self.engine;ui.queue=queue.Queue();ui.busy=True;ui.generation=7;ui.job=job;ui.labels={}
        # Tcl() sets useTk=False: no display connection and no mapped/hidden Tk window.
        ui._test_tcl=tk.Tcl()
        for name,value in [('language','ko'),('persona','beginner'),('mode','A'),('status',''),('next',''),('jobs',job or ''),('confirm',''),('destination','')]:
            setattr(ui,name,tk.StringVar(master=ui._test_tcl,value=value))
        ui.widgets={name:MagicMock() for name in (*ACTIONS,'jobs')};ui.text=MagicMock()
        return ui
    def unknown(self):
        job=self.ready()['id'];out=self.root/'residual'
        real=engine_module.write_blobs
        def write(path,blobs):
            real(path,dict([next(iter(blobs.items()))]));raise OSError('owned injected export failure')
        with patch.object(engine_module,'write_blobs',side_effect=write),self.assertRaises(OSError):self.engine.export(job,out)
        return job,out
    def committed(self):
        job=self.ready()['id'];out=self.root/'committed';self.engine.export(job,out);return job,out
    def assert_warning(self,ui,out):
        self.assertEqual(ui.status.get().count(WARNING),1)
        self.assertIn('기록된 내보내기 목적지',ui.next.get());self.assertIn(str(out),ui.text.insert.call_args.args[1])
        self.assertIn('Effects UNCONFIRMED',ui.text.insert.call_args.args[1])
    def test_error_poll_keeps_action_reason_and_persisted_export_warning(self):
        job,out=self.unknown();before=self.engine.get(job);ui=self.ui(job)
        ui.queue.put((7,'export',None,'OSError: owned injected export failure'));ui.poll()
        self.assertTrue(ui.status.get().startswith(TEXT['ko']['failed']));self.assertIn('OSError:',ui.status.get());self.assert_warning(ui,out)
        status=ui.status.get();ui.poll();self.assertEqual(ui.status.get(),status)
        self.assertEqual(self.engine.get(job),before);self.assertFalse(ui.busy);self.assertEqual(ui.poll_id,'owned-test-poll')
        ui.render();self.assertTrue(ui.status.get().startswith('UNKNOWN_RECOVERY_REQUIRED'));self.assert_warning(ui,out)
    def test_late_cancelled_poll_keeps_warning_and_cannot_switch_to_result_job(self):
        job,out=self.unknown();other=self.prepare();ui=self.ui(job);before=self.engine.export_history(job)
        ui.queue.put((6,'inspect',other,None));ui.poll()
        self.assertEqual(ui.job,job);self.assertTrue(ui.status.get().startswith(TEXT['ko']['cancelled']));self.assert_warning(ui,out)
        self.assertEqual(self.engine.export_history(job),before);self.assertEqual(ui.jobs.get().split(' | ')[0],job)
    def test_committed_job_error_has_no_unconfirmed_warning(self):
        job,out=self.committed();ui=self.ui(job);ui.queue.put((7,'verify',None,'Blocked: test failure'));ui.poll()
        self.assertTrue(ui.status.get().startswith(TEXT['ko']['failed']));self.assertNotIn(WARNING,ui.status.get())
        self.assertIn(str(out),ui.text.insert.call_args.args[1]);self.assertEqual(self.engine.get(job)['state'],'EXPORTED')
    def test_successful_export_keeps_result_path_without_false_warning(self):
        job,out=self.committed();ui=self.ui(job);ui.queue.put((7,'export',{'path':str(out)},None));ui.poll()
        self.assertEqual(ui.status.get(),TEXT['ko']['done']+' '+str(out));self.assertNotIn(WARNING,ui.status.get())
    def test_new_inspect_result_clears_previous_jobs_warning(self):
        job,out=self.unknown();other=self.prepare();ui=self.ui(job);ui.busy=False;ui.render();self.assert_warning(ui,out)
        ui.busy=True;ui.queue.put((7,'inspect',other,None));ui.poll()
        self.assertEqual(ui.job,other['id']);self.assertNotIn(WARNING,ui.status.get());self.assertNotIn(str(out),ui.text.insert.call_args.args[1])
    def test_error_without_selected_job_is_not_overwritten_by_ready_text(self):
        ui=self.ui(None);ui.queue.put((7,'inspect',None,'ValueError: invalid input'));ui.poll()
        self.assertEqual(ui.status.get(),TEXT['ko']['failed']+' ValueError: invalid input');self.assertNotIn(WARNING,ui.status.get())

if __name__=='__main__':unittest.main(verbosity=2)
