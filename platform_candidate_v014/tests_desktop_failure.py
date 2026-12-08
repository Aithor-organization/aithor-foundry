"""Headless regressions for a refused action: the strip keeps the refusal, the guide card and review text explain it.
Tcl variables and widget/Engine doubles only; no window, store, SDK or model."""
import queue,tkinter as tk,unittest
from unittest.mock import MagicMock,patch
from .desktop import Desktop,TEXT,ACTIONS
from .review_view import sealed_text
from . import step_guide as guide
from .intake import REASONS

REFUSAL='Blocked: PROFILE_FILES_UNSUPPORTED: exactly graph.py, langgraph.json, pyproject.toml, fixtures.json required'
GUIDANCE='no supported framework detected (none of graph.py, flow.py, agent.py, tool.py)'

class RefusedAction(unittest.TestCase):
    def ui(self,job=None):
        ui=Desktop.__new__(Desktop);ui.root=MagicMock();ui.root.after.return_value='poll';ui._tcl=tk.Tcl()
        ui.engine=MagicMock();ui.engine.list.return_value=[];ui.queue=queue.Queue();ui.busy=True;ui.generation=3;ui.job=job;ui.labels={};ui.text=MagicMock()
        for name,value in [('language','ko'),('persona','beginner'),('mode','A'),('status',''),('next',''),('jobs',''),('confirm',''),('source',''),('limit',''),('invisible','0'),('destination','')]:
            setattr(ui,name,tk.StringVar(master=ui._tcl,value=value))
        ui.widgets={name:MagicMock() for name in (*ACTIONS,'jobs')}
        return ui

    def refuse(self,ui,error):
        ui.queue.put((3,'inspect',None,error));ui.poll();return ui.text.insert.call_args.args[1]

    def test_strip_shows_the_refusal_and_the_review_text_holds_the_guidance_once(self):
        ui=self.ui();body=self.refuse(ui,REFUSAL+' — INPUT_GUIDANCE: '+GUIDANCE)
        self.assertEqual(ui.status.get(),TEXT['ko']['failed']+' '+REFUSAL)
        self.assertTrue(body.startswith(TEXT['ko']['reason']+'\n'+REFUSAL+'\n\nINPUT_GUIDANCE: '+GUIDANCE),body)
        self.assertEqual(body.count('INPUT_GUIDANCE'),1);self.assertIsNone(ui.job)

    def test_a_later_success_or_reopen_clears_the_refusal(self):
        ui=self.ui();self.refuse(ui,REFUSAL+' — INPUT_GUIDANCE: '+GUIDANCE)
        row={'id':'a'*32,'source':'/in','state':'REJECTED','payload':{'limit':5},'plan_hash':'b'*64}
        ui.engine.get.return_value=row;ui.jobs.set(row['id']+' | REJECTED');ui.render=MagicMock();ui.reopen()
        self.assertIsNone(ui.failure);self.assertEqual(ui.job,row['id'])

    def test_failure_guide_names_the_kind_of_refusal(self):
        for error,action in [('Blocked: FIXTURE_EXCEEDS_LIMIT — INPUT_GUIDANCE: x','최대 입력 글자 수가 예제 입력보다 작습니다'),(REFUSAL+' — INPUT_GUIDANCE: x','지원하지 않는 입력 형식입니다'),
                             ('Blocked: SOURCE_ENCODING_UNSUPPORTED: a.py — INPUT_GUIDANCE: '+REASONS['SOURCE_ENCODING_UNSUPPORTED'],'코드에서 고칠 부분이 있습니다'),('Blocked: symlink/reparse point','링크가 걸린 경로는 쓸 수 없습니다'),
                             ('Blocked: EXACT_CONFIRMATION_REQUIRED','승인한 변경이 화면의 변경과 다릅니다'),('ValueError: anything else','작업이 거부됐습니다'),
                             ('Blocked: INPUT_NOT_FOUND: there is no folder','입력 폴더가 그 자리에 없습니다'),('Blocked: SECURITY_REVIEW_BLOCKING: x','보안 심사에서 차단됐습니다'),('Blocked: PRODUCT_REVISION_CHANGED: another Foundry version','이 작업을 만든 뒤 Foundry가 바뀌었습니다'),('Blocked: INPUT_UNREADABLE: BadZipFile','입력을 읽을 수 없습니다')]:
            with self.subTest(error=error):
                (short,hint),detail=guide.failure(error,'ko');self.assertEqual(short,action);self.assertTrue(hint);self.assertEqual(len(detail),4)
                (short_en,_),_=guide.failure(error,'en');self.assertTrue(short_en.isascii())

class LimitBelowFixture(unittest.TestCase):
    def test_each_framework_names_the_minimum_limit_its_fixtures_need(self):
        import json
        from .tests_intake import ACCEPTED
        from .profile import propose
        from .dependencies import Blocked
        for name,blobs in ACCEPTED.items():
            with self.subTest(framework=name):
                longest=max(len(c['input']['input']) for c in json.loads(blobs['fixtures.json']))
                with self.assertRaises(Blocked) as caught:propose(blobs,longest-1)
                text=str(caught.exception);self.assertTrue(text.startswith('FIXTURE_EXCEEDS_LIMIT — INPUT_GUIDANCE: '),text)
                self.assertIn('set the maximum to %d or more' % longest,text);self.assertEqual(text.count('INPUT_GUIDANCE'),1)
                propose(blobs,longest)  # exactly the longest fixture is admitted

class SealedNotice(unittest.TestCase):
    def test_sealed_parts_are_named_before_the_diff_and_absent_otherwise(self):
        impact={'sealed_not_inspected':['transform','llm_client.py']}
        self.assertIn('봉인(검사하지 않음): transform, llm_client.py',sealed_text(impact,'ko'))
        self.assertIn('Sealed (not inspected): transform, llm_client.py',sealed_text(impact,'en'))
        self.assertEqual((sealed_text({},'ko'),sealed_text({'sealed_not_inspected':[]},'en')),('',''))

if __name__=='__main__':unittest.main()
