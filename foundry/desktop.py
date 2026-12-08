"""Native stdlib Tk development app. No account auth/install/source execution."""
import argparse
import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk
from pathlib import Path
import json
from .product import Foundry

class Desktop:
    def __init__(self,root,store,qa=False):
        self.root=root;self.store=store;self.qa=qa;self.job=None;self.plan=None;self.pending=False;self.events=queue.Queue()
        root.title('AITHOR Agent Foundry · 로컬 데스크톱 개발판');root.geometry('1080x860');root.configure(bg='#f3f6f5')
        root.option_add('*Font',('Malgun Gothic',10))
        style=ttk.Style();style.theme_use('clam')
        style.configure('TButton',padding=9,background='#1b7569',foreground='white',borderwidth=0)
        style.map('TButton',background=[('active','#185e55'),('disabled','#c8d6d2')])
        style.configure('TEntry',padding=8)
        top=tk.Frame(root,bg='#173541',height=65);top.pack(fill='x')
        tk.Label(top,text='AITHOR  Agent Foundry',bg='#173541',fg='white',font=('Segoe UI',20,'bold')).pack(side='left',padx=25,pady=17)
        tk.Label(top,text='QA 승인 시뮬레이션' if qa else '기존 Windows 프로세스 신원 · 신규 인증 없음',bg='#173541',fg='#d3e4df').pack(side='right',padx=25)
        body=tk.Frame(root,bg='#f3f6f5');body.pack(fill='both',expand=True,padx=26,pady=20)
        tk.Label(body,text='원본을 보존하고, 근거를 확인한 뒤 승인하세요.',bg='#f3f6f5',fg='#19343f',font=('Malgun Gothic',19,'bold')).pack(anchor='w')
        tk.Label(body,text='가져오기  →  정적 검사  →  변경 검토  →  후보 재검증  →  내보내기',bg='#f3f6f5',fg='#267466').pack(anchor='w',pady=10)
        self.message=tk.StringVar(value='폴더를 선택하세요. Python manifest는 실행하지 않고 정적 source map을 확인합니다.')
        tk.Label(body,textvariable=self.message,bg='#e8f1ed',fg='#244e44',wraplength=1000,justify='left',padx=12,pady=10).pack(fill='x',pady=(0,12))
        intake=tk.Frame(body,bg='white',padx=16,pady=12);intake.pack(fill='x')
        tk.Label(intake,text='이 컴퓨터의 Agent 폴더 / ZIP',bg='white',fg='#19343f').pack(anchor='w')
        row=tk.Frame(intake,bg='white');row.pack(fill='x',pady=8)
        self.source=ttk.Entry(row);self.source.pack(side='left',fill='x',expand=True,padx=(0,10))
        ttk.Button(row,text='폴더 선택',command=self.choose).pack(side='left',padx=4)
        self.import_button=ttk.Button(row,text='가져오기 · 검사',command=self.import_agent);self.import_button.pack(side='left')
        tk.Label(intake,text='Shield·Loop 실제 코어 소비 / Compiler 사용 불가 / OS sandbox 미검증 / Studio 계약만 제공',bg='white',fg='#657b80').pack(anchor='w')
        panel=tk.Frame(body,bg='white',padx=16,pady=12);panel.pack(fill='both',expand=True,pady=12)
        tk.Label(panel,text='변경 차이 / Python 정적 구조',bg='white',fg='#19343f',font=('Malgun Gothic',12,'bold')).pack(anchor='w')
        viewer=tk.Frame(panel,bg='white');viewer.pack(fill='both',expand=True,pady=8)
        self.diff=tk.Text(viewer,height=12,bg='#173541',fg='#dbe9e4',insertbackground='white',font=('Consolas',10),wrap='word',relief='flat',padx=10,pady=10)
        self.diff.pack(fill='both',expand=True);self.diff.configure(state='disabled')
        self.hash=tk.StringVar(value='아직 변경 제안이 없습니다.')
        tk.Label(panel,textvariable=self.hash,bg='white',fg='#496661',font=('Consolas',9),wraplength=970,justify='left').pack(anchor='w')
        tk.Label(panel,text='정확한 승인 문구: APPROVE [전체 해시]  ·  실제 원본/운영 변경 승인은 별도이며 제공하지 않습니다.',bg='white',fg='#566c72').pack(anchor='w',pady=(8,3))
        self.confirmation=ttk.Entry(panel);self.confirmation.pack(fill='x')
        actions=tk.Frame(panel,bg='white');actions.pack(fill='x',pady=8)
        self.approve_button=ttk.Button(actions,text='승인 · 별도 후보 적용 · 재검증',command=self.approve,state='disabled');self.approve_button.pack(side='left',padx=(0,8))
        self.export_button=ttk.Button(actions,text='독립 패키지 내보내기',command=self.export,state='disabled');self.export_button.pack(side='left',padx=4)
        self.rollback_button=ttk.Button(actions,text='후보 격리',command=self.rollback,state='disabled');self.rollback_button.pack(side='left',padx=4)
        ttk.Button(actions,text='전문가 근거 펼치기',command=self.toggle_evidence).pack(side='right')
        self.evidence=tk.Text(viewer,height=12,font=('Consolas',9),wrap='word',bg='#f0f4f2',relief='flat');self.evidence_visible=False
        recovery=tk.Frame(body,bg='white',padx=12,pady=6);recovery.pack(fill='x')
        self.job_selector=ttk.Combobox(recovery,state='readonly',width=36);self.job_selector.pack(side='left')
        ttk.Button(recovery,text='작업 다시 열기',command=self.resume).pack(side='left',padx=4)
        self.reverify_button=ttk.Button(recovery,text='동일 후보 재검증',command=self.reverify,state='disabled');self.reverify_button.pack(side='left',padx=4)
        self.retry_button=ttk.Button(recovery,text='격리 후 새 검토',command=self.retry,state='disabled');self.retry_button.pack(side='left',padx=4)
        self.budget=ttk.Entry(recovery,width=8);self.budget.pack(side='right')
        tk.Label(recovery,text='새 검토 입력 한도 (빈칸: 추천)',bg='white').pack(side='right')
        self.revision=tk.StringVar(value='검증 revision 없음')
        tk.Label(body,textvariable=self.revision,bg='#f3f6f5',fg='#496661',wraplength=1000,justify='left').pack(fill='x')
        self.refresh_jobs()
        self.root.after(60,self.poll)
    def refresh_jobs(self):
        f=Foundry(self.store)
        try:self.job_selector['values']=[r['id'] for r in f.list_jobs()]
        finally:f.close()
    def refresh_state(self):
        self.refresh_jobs()
        if not self.job:return
        f=Foundry(self.store)
        try:state=f.inspect(self.job)
        finally:f.close()
        self.plan=state['plan'];status=state['job']['state']
        if self.plan:self.plan={**self.plan,'plan_id':self.plan['id'],'plan_hash':self.plan['hash']}
        self.revision.set('상태: '+status+' | 후보: '+str(state['candidate_revision'] or '없음')[:16]+' | 승인 대상: '+str(state['approved_preview_revision'] or '없음')[:16]+' | 검증 현재성: '+('일치' if state['verification_fresh'] else '없음/불일치')+' | 검증 기록: '+str(len(state['history'])))
        self.export_button.configure(state='normal' if state['can_export'] else 'disabled')
        self.rollback_button.configure(state='normal' if state['can_rollback'] else 'disabled')
        self.reverify_button.configure(state='normal' if state['can_reverify'] else 'disabled')
        self.retry_button.configure(state='normal' if status in ('VERIFICATION_FAILED','VERIFICATION_ERROR','FAILED','FAILED_RECOVERY_REQUIRED','ROLLED_BACK') else 'disabled')
        self.approve_button.configure(state='normal' if self.plan and status=='APPROVAL_PENDING' else 'disabled')
        self.refresh_jobs()
        return state
    def resume(self):
        if self.pending or not self.job_selector.get():return
        self.job=self.job_selector.get();state=self.refresh_state();self.confirmation.delete(0,'end')
        self.text(self.evidence,json.dumps(state,indent=2,ensure_ascii=False))
        self.text(self.diff,self.plan['payload']['diff'] if self.plan else '승인 가능한 제안 없음. 상세 근거를 확인하세요.')
        self.hash.set(self.plan['plan_hash'] if self.plan else '제안 없음');self.message.set('저장된 작업을 다시 열었습니다. 검증 현재성과 승인 대상을 확인하세요.')
    def reverify(self):
        if self.pending:return
        self.message.set('승인된 동일 후보를 다시 검사합니다. 이전 검증 기록은 보존됩니다.')
        self.submit(lambda f:f.verify(self.job),lambda v:self.text(self.evidence,json.dumps(v,indent=2,ensure_ascii=False)))
    def retry(self):
        if self.pending:return
        try:bound=int(self.budget.get()) if self.budget.get().strip() else None
        except ValueError:self.message.set('입력 한도는 정수여야 합니다.');return
        def complete(value):
            self.job=value['job'];self.plan=value['proposal'];self.confirmation.delete(0,'end')
            self.text(self.diff,self.plan['payload']['diff']);self.hash.set(self.plan['plan_hash'])
            self.message.set('이전 후보를 격리했습니다. 새 작업은 별도 diff 검토와 새로운 명시적 승인이 필요합니다.')
        self.submit(lambda f:f.retry(self.job,bound),complete)
    def choose(self):
        selected=filedialog.askdirectory(parent=self.root)
        if selected:self.source.delete(0,'end');self.source.insert(0,selected)
    def text(self,widget,value):
        widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',value);widget.configure(state='disabled')
    def toggle_evidence(self):
        if self.evidence_visible:self.evidence.pack_forget();self.diff.pack(fill='both',expand=True)
        else:self.diff.pack_forget();self.evidence.pack(fill='both',expand=True)
        self.evidence_visible=not self.evidence_visible
    def submit(self,operation,complete):
        if self.pending:return
        self.pending=True
        for button in (self.import_button,self.approve_button,self.export_button,self.rollback_button,self.reverify_button,self.retry_button):button.configure(state='disabled')
        def worker():
            f=None
            try:
                f=Foundry(self.store);value=operation(f);self.events.put((True,value,complete))
            except Exception as exc:self.events.put((False,str(exc),complete))
            finally:
                if f:f.close()
        threading.Thread(target=worker,daemon=True).start()
    def poll(self):
        try:
            ok,value,complete=self.events.get_nowait();self.pending=False;self.import_button.configure(state='normal')
            if ok:complete(value)
            else:self.message.set('차단: '+value)
            try:self.refresh_state()
            except Exception as exc:self.message.set('상태 확인 실패: '+str(exc))
        except queue.Empty:pass
        self.root.after(60,self.poll)
    def import_agent(self):
        if self.pending:return
        self.job=None;self.plan=None;self.confirmation.delete(0,'end')
        source=self.source.get();self.message.set('원본 snapshot과 고정 Shield 정적 검사 중…')
        def operation(f):
            source_path=Path(source)
            job=f.import_package(source)['job']['id'] if source_path.is_dir() and (source_path/'package.json').exists() else f.ingest(source)['id'];analysis=f.analyze(job)
            plan=f.propose(job) if analysis['support']=='declarative_supported' else None
            return job,analysis,plan
        def complete(value):
            self.job,analysis,self.plan=value;self.text(self.evidence,json.dumps(analysis,indent=2,ensure_ascii=False))
            if self.plan:
                self.text(self.diff,self.plan['payload']['diff']);self.hash.set(self.plan['plan_hash']);self.approve_button.configure(state='normal')
                self.message.set('변경 차이를 확인하세요. 승인 범위는 이 별도 후보뿐입니다. 원본/운영 서비스는 변경하지 않습니다.')
            else:
                mapped=analysis.get('source_map')
                if mapped:
                    lines=['Python Agent 정적 구조 확인','', '진입 함수: '+mapped['entrypoint']['file']+' : '+mapped['entrypoint']['symbol'],'','선언된 단계:']
                    lines += ['  '+n['id']+' → '+n['source']['file']+':'+str(n['source']['line'])+' ('+n['source']['symbol']+')' for n in mapped['nodes']]
                    lines += ['', '선언된 연결: '+', '.join(' → '.join(e) for e in mapped['edges']), '도구: '+', '.join(t['id']+' (효과 미검증)' for t in mapped['tools']), '', '소스는 실행하지 않았습니다. 선언과 실제 런타임 의미의 일치는 미검증입니다.', 'Compiler 변환과 OS sandbox 준비 전에는 소스 변경·실행·내보내기를 승인할 수 없습니다.', '정확한 파일 해시·위치는 전문가 근거에서 확인하세요.']
                    display='\n'.join(lines)
                else:display='실행 지원 불가\n'+str(analysis.get('profile_error'))+'\n전문가 근거에서 정적 Shield 검사 결과를 확인하세요.'
                self.text(self.diff,display);self.approve_button.configure(state='disabled');self.hash.set('실행·소스 변환 승인 대상 없음')
                self.message.set('Python manifest 정적 가져오기 완료. 실제 실행/변환은 OS 격리·Compiler 준비 전까지 차단합니다.' if analysis['support']=='python_manifest_static_only' else '지원되지 않는 입력: 정적 검사 근거만 제공합니다.')
            self.export_button.configure(state='disabled');self.rollback_button.configure(state='disabled')
        self.submit(operation,complete)
    def approve(self):
        if not self.plan:return
        confirmation=self.confirmation.get();plan=self.plan;job=self.job
        def operation(f):
            if not f.plan(plan['plan_id'])['approved']:
                f.approve(plan['plan_id'],plan['plan_hash'],confirmation,simulation=self.qa,channel='native_desktop')
            f.apply(plan['plan_id']);return f.verify(job)
        def complete(value):
            self.text(self.evidence,json.dumps(value,indent=2,ensure_ascii=False));self.approve_button.configure(state='disabled');self.rollback_button.configure(state='normal')
            self.export_button.configure(state='normal' if value['status']=='PASS' else 'disabled')
            self.message.set('고정 프로필 재검증 통과. 새 폴더로 내보낼 수 있습니다.' if value['status']=='PASS' else '재검증 실패: 내보내기 차단. 후보 격리가 가능합니다.')
        self.message.set('승인 경계 확인 → 별도 후보 적용 → 기능 보존 재검증 중…');self.submit(operation,complete)
    def export_to(self,destination):
        def complete(value):
            self.message.set('내보내기 완료: '+value['path']);self.export_button.configure(state='disabled');self.rollback_button.configure(state='disabled')
        self.submit(lambda f:f.export(self.job,destination),complete)
    def export(self):
        destination=filedialog.asksaveasfilename(parent=self.root,title='존재하지 않는 새 패키지 폴더 이름')
        if destination:self.export_to(destination)
    def rollback(self):
        def complete(value):
            self.message.set('후보 격리 완료. 원본은 유지됩니다.');self.export_button.configure(state='disabled');self.rollback_button.configure(state='disabled')
        self.submit(lambda f:f.rollback(self.job),complete)

def main():
    p=argparse.ArgumentParser();p.add_argument('--store',default='.foundry-desktop-store');p.add_argument('--qa',action='store_true');a=p.parse_args()
    root=tk.Tk();Desktop(root,Path(a.store),a.qa);root.mainloop()

if __name__=='__main__':main()
