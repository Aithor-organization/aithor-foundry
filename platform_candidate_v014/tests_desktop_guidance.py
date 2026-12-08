"""Headless presentation regressions: synthetic rows, Tcl, widget/Engine doubles.
No store, product worker, window, SDK, model, capture or user input.
"""
import queue
import tkinter as tk
import unittest
from unittest.mock import MagicMock
from platform_candidate_v014.desktop import Desktop, ACTIONS, STATES, TEXT
from platform_candidate_v014 import facilities_profile as facilities, profile, review_view

class FacilitiesNextAction(unittest.TestCase):
    def ui(self, language='ko', selected_profile=facilities.PROFILE, state='EXPORTED'):
        row={'id':'a'*32, 'source':'/synthetic/input', 'state':state, 'ledger_state':state,
             'payload':{'profile':selected_profile, 'limit':1024, 'diff':'synthetic diff', 'impact':{}},
             'plan_hash':'b'*64, 'export_path':'/synthetic/package', 'export_pins':{},
             'recovery':{'certainty':'CONFIRMED', 'reasons':[]}, 'exports':[]}
        ui=Desktop.__new__(Desktop);ui.root=MagicMock();ui._tcl=tk.Tcl();ui.busy=False
        ui.job=row['id'];ui.generation=7;ui.queue=queue.Queue();ui.labels={};ui.text=MagicMock()
        for name,value in [('language',language),('persona','beginner'),('mode','A'),('jobs',row['id']+' | '+state),('status',''),('next',''),('source',''),('limit',''),('invisible','0'),('confirm',''),('destination','')]:
            setattr(ui,name,tk.StringVar(master=ui._tcl,value=value))
        ui.widgets={name:MagicMock() for name in (*ACTIONS,'jobs')}
        ui.engine=MagicMock();del ui.engine.pack_inputs  # plain Engine: MagicMock would otherwise answer hasattr(pack_inputs) and select the managed-pack branch
        ui.engine.get.return_value=row;ui.engine.list.return_value=[row]
        ui.engine.sdk_checks.return_value=[];ui.engine.recovery_history.return_value=[]
        ui.engine.actions.return_value=[];ui.engine.stopped.return_value=None;engine=ui.engine;engine.review.side_effect=lambda *args:review_view.build(engine,*args)  # not through ui: a cycle would keep its Tcl variables for a later thread to collect
        return ui,row

    def assert_facilities_advice(self,ui,language):
        text=ui.next.get()
        if language=='ko':
            self.assertIn('내보내기 기록',text);self.assertIn('지원하지 않습니다',text)
            self.assertNotIn('설치 SDK 검사를 실행할 수',text)
        else:
            self.assertIn('export record',text);self.assertIn('unsupported',text)
            self.assertNotIn('you can run the installed-SDK check',text)
        self.assertEqual(ui.widgets['sdk_run'].configure.call_args.kwargs['state'],'disabled')
        self.assertEqual(ui.widgets['sdk_link'].configure.call_args.kwargs['state'],'disabled')

    def test_facilities_exported_guidance_in_both_languages(self):
        for lang in ('ko','en'):
            with self.subTest(language=lang):
                ui,row=self.ui(lang);ui.render();self.assert_facilities_advice(ui,lang)
                self.assertIn(row['export_path'],ui.text.insert.call_args.args[1])

    def test_export_completion_poll_preserves_success_path_and_scoped_advice(self):
        ui,row=self.ui();ui.busy=True
        ui.queue.put((7,'export',{'path':row['export_path']},None));ui.poll()
        self.assertEqual(ui.status.get(),TEXT['ko']['done']+' '+row['export_path'])
        self.assert_facilities_advice(ui,'ko');self.assertFalse(ui.busy)

    def test_reopen_and_language_switch_keep_scoped_advice(self):
        ui,row=self.ui();ui.job=None;ui.reopen()
        self.assertEqual(ui.job,row['id']);self.assert_facilities_advice(ui,'ko')
        ui.language.set('en');ui.render();self.assert_facilities_advice(ui,'en')
        ui.engine.run_sdk_check.assert_not_called();ui.engine.link_sdk_check.assert_not_called()

    def test_existing_profile_and_other_states_keep_original_guidance(self):
        for lang in ('ko','en'):
            ui,row=self.ui(lang,profile.PROFILE);ui.render()
            self.assertEqual(ui.next.get(),TEXT[lang]['next']+': '+STATES['EXPORTED'][0 if lang=='en' else 1])
            self.assertEqual(ui.widgets['sdk_run'].configure.call_args.kwargs['state'],'normal')
            row['payload']['profile']=facilities.PROFILE;row['state']='SAVED_PENDING_RECHECK';ui.render()
            self.assertEqual(ui.next.get(),TEXT[lang]['next']+': '+STATES['SAVED_PENDING_RECHECK'][0 if lang=='en' else 1])

    def test_unconfirmed_export_warning_is_not_overwritten(self):
        ui,row=self.ui()
        row['exports']=[{'attempt':'synthetic-unconfirmed','mode':'A','outcome':'UNCONFIRMED','destination':'/synthetic/residual','error':None}]
        ui.render();self.assert_facilities_advice(ui,'ko')
        self.assertIn('EXPORT EFFECTS UNCONFIRMED',ui.status.get())
        self.assertIn('자동 재시도 없음',ui.next.get())
        self.assertIn('/synthetic/residual',ui.text.insert.call_args.args[1])

if __name__=='__main__':unittest.main(verbosity=2)
