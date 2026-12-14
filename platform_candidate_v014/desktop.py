"""Native candidate UI; all workflow actions are reachable without a terminal."""
import json
import os
import queue
import re
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog
from pathlib import Path
from .engine import Engine
from . import profile, input_rules, review_view
from . import dashboard_theme as theme
from . import step_guide as guide
from . import usage_guide
from .dependencies import Blocked,read_file,json_bytes,canonical

TEXT={
'en':{'title':'Foundry — Static source delivery candidate','source':'Input folder or ZIP (the original is never changed)','store':'Workspace','choose':'Browse','inspect':'Inspect','limit':'Maximum input characters','approve':'Approve and save','reject':'Reject','apply':'Save candidate and recheck','verify':'Recheck','recover':'Recover candidate','destination':'New folder to save','export':'Export','cancel':'Cancel','beginner':'Beginner','expert':'Expert','ready':'Ready. Select an input and inspect it.','next':'Next action','waiting':'Waiting; cancellation is available.','cancelled':'Cancellation requested. Saved files may require recovery.','failed':'Action failed:','a':'A — Independent original-platform source','b':'B — Studio native conversion (unavailable)','confirm':'I have read the security review and the change','done':'Saved','language':'한국어','persona':'Expert view'},
'ko':{'title':'Foundry — 정적 소스 전달 후보','source':'입력 폴더 또는 ZIP (원본은 바뀌지 않습니다)','store':'작업 공간','choose':'찾아보기','inspect':'검사','limit':'최대 입력 글자 수','approve':'승인하고 저장','reject':'거절','apply':'후보 저장하고 재검사','verify':'다시 확인','recover':'후보 복구','destination':'저장할 새 폴더','export':'내보내기','cancel':'취소','beginner':'초보자','expert':'전문가','ready':'준비됨. 입력을 선택하고 검사하세요.','next':'다음 작업','waiting':'처리 중입니다. 취소할 수 있습니다.','cancelled':'취소를 요청했습니다. 저장된 파일은 복구가 필요할 수 있습니다.','failed':'작업 실패:','a':'A — 원래 플랫폼의 독립 소스','b':'B — Studio 네이티브 변환 (사용 불가)','confirm':'보안 심사와 변경 내용을 확인했습니다','done':'저장됨','language':'English','persona':'전문가 보기'}}
TEXT['en']['agent_policy']='OpenAI tool policy (JSON or file path)'
TEXT['ko']['agent_policy']='OpenAI 도구 정책 (JSON 또는 파일 경로)'
TEXT['en']['max_turns']='OpenAI turns (1–10)'
TEXT['ko']['max_turns']='OpenAI 최대 턴 (1~10)'
TEXT['en']['output_limit']='Output limit per field (optional)'
TEXT['ko']['output_limit']='출력 필드별 글자 수 제한 (선택)'
TEXT['en']['blank']='Refuse blank text'
TEXT['ko']['blank']='빈칸만 있는 입력 거부'
TEXT['en']['invisible']='Also refuse invisible and control characters'
TEXT['ko']['invisible']='보이지 않는 문자·제어 문자도 거부'
TEXT['en'].update(card_input='Input',card_guide='What to do now',more='Details',less='Hide details',card_jobs='Saved jobs',card_review='Review',card_sdk='Checks that run agent code (optional)',sdk_show='Show options',sdk_hide='Hide options',refused='Refused',reason='Why it was refused',
                  browse='Choose folder',options='Options',limit_unit='up to %s characters',inspect_again='Inspect again',simple='Simple view',limit_raised='The maximum is now %s, the longest example input. Press Inspect.')
TEXT['ko'].update(card_input='입력',card_guide='지금 할 일',more='자세히',less='접기',card_jobs='저장된 작업',card_review='검토 내용',card_sdk='에이전트 코드를 실행하는 확인 (선택)',sdk_show='옵션 펼치기',sdk_hide='옵션 접기',refused='거부됨',reason='거부 이유',
                  browse='폴더 고르기',options='옵션',limit_unit='최대 %s자',inspect_again='다시 검사',simple='간단히 보기',limit_raised='최대 글자 수를 예제 입력에 맞춰 %s자로 바꿨습니다. 검사를 누르세요.')
TEXT['en'].update(entry_pick='This folder has more than one possible starting point. Pick the agent to deliver:',entry_inspect='Inspect with this one')
TEXT['ko'].update(entry_pick='이 폴더에는 시작점이 여러 개 있습니다. 전달할 에이전트를 고르세요:',entry_inspect='이것으로 검사')
ACTIONS=('inspect','approve','reject','apply','verify','recover','export','sdk_run','sdk_link','container_run')
STATES={'REVIEW_REQUIRED':('Read the review, tick the box, then approve or reject.','검토 내용을 읽고 확인란을 표시한 뒤 승인하거나 거절하세요.'),'APPROVED':('Save the separate candidate in this session; it is rechecked at once.','이 세션에서 별도 후보를 저장하세요. 저장하면 바로 재검사합니다.'),'SAVED_PENDING_RECHECK':('Recheck before export.','내보내기 전에 재검사하세요.'),'READY_STATIC_EXPORT':('Check the new folder, then export.','저장할 새 폴더를 확인하고 내보내세요.'),'EXPORTED':('Package saved. On Linux you can run the installed-SDK check of this package below; its result stays with this job. Recovery quarantines candidate only.','패키지 저장됨. Linux에서는 아래에서 이 패키지의 설치 SDK 검사를 실행할 수 있고 결과는 이 작업에 남습니다. 복구는 후보만 격리합니다.'),'UNKNOWN_RECOVERY_REQUIRED':('Inspect saved files and recover; do not retry apply.','저장 파일을 확인하고 복구하세요. 적용을 반복하지 마세요.'),'RECOVERY_FAILED':('Recovery failed. Nothing is deleted, but a move whose rename raised may still have taken effect (see Recovery record); resolve the cause before recovery.','복구 실패. 삭제된 것은 없지만 이동 호출이 오류를 낸 항목은 실제로 이동했을 수 있습니다(복구 기록 참조). 원인을 해결한 뒤 복구하세요.'),'RECOVERED_CANDIDATE_QUARANTINED':('Candidate quarantined and every move is recorded. Start a fresh review for another change.','후보 격리됨, 모든 이동이 기록됨. 다음 변경은 새 검토로 시작하세요.'),'RECOVERED_UNCONFIRMED':('Recovery finished, but its movement history is NOT fully confirmed (see the notice and Recovery record). Do not treat the candidate as cleanly quarantined; inspect the listed paths yourself. A fresh review does not resolve this.','복구는 끝났지만 이동 이력이 완전히 확인되지 않았습니다(알림과 복구 기록 참조). 후보가 깨끗이 격리되었다고 보지 말고 표시된 경로를 직접 확인하세요. 새 검토는 이를 해소하지 않습니다.'),'RECHECK_FAILED':('Recheck failed/cancelled. Recover or recheck.','재검사 실패 또는 취소. 복구하거나 재검사하세요.'),'REJECTED':('Changes rejected. Start another review if needed.','변경 거절됨. 필요하면 새 검토를 시작하세요.')}

class Desktop:
    review=None  # Engine.review of the job on screen
    failure=None  # error text of the last refused action; cleared by success, reopen or copy
    def __init__(self,root,workspace):
        TEXT['en'].update(b='B — Closed JSON Studio candidate package')
        TEXT['en'].update(sdk_venv='Installed-SDK venv (Linux)',sdk_wheelhouse='SDK wheelhouse',sdk_run='Run installed-SDK check (runs agent code)',sdk_folder='Existing SDK check folder',sdk_link='Link SDK check result',container_run='Run container check (Docker, runs agent code)')
        TEXT['ko'].update(b='B — 폐쇄형 JSON Studio 후보 패키지')
        TEXT['ko'].update(sdk_venv='설치 SDK venv (Linux)',sdk_wheelhouse='SDK wheelhouse 폴더',sdk_run='설치 SDK 검사 실행 (에이전트 코드 실행)',sdk_folder='기존 SDK 검사 결과 폴더',sdk_link='SDK 검사 결과 연결',container_run='격리 실행 확인 (Docker, 에이전트 코드 실행)')
        self.root=root; self.failure=None; self.engine=Engine(workspace); self.queue=queue.Queue(); self.busy=False; self.generation=0; self.cancel_event=None; self.job=None
        self.language=tk.StringVar(root,value='en'); self.persona=tk.StringVar(root,value='beginner'); self.mode=tk.StringVar(root,value='A'); self.source=tk.StringVar(root); self.destination=tk.StringVar(root); self.limit=tk.StringVar(root,value='1000');self.invisible=tk.StringVar(root,value='0'); self.confirm=tk.StringVar(root); self.status=tk.StringVar(root); self.next=tk.StringVar(root); self.jobs=tk.StringVar(root); self.widgets={}; self.labels={}; self.job_rows=[]; self.auto_destination=''
        # Prefilled from the variables tests_sdk uses; nothing is chosen or built automatically.
        self.sdk_venv=tk.StringVar(root,value=os.environ.get('FOUNDRY_SDK_VENV','')); self.sdk_wheelhouse=tk.StringVar(root,value=os.environ.get('FOUNDRY_SDK_WHEELHOUSE','')); self.sdk_folder=tk.StringVar(root)
        preferences=self.engine.root/'ui-preferences.json'
        self._preferences_raw=read_file(preferences) if preferences.exists() else None
        self._preferences=json_bytes(self._preferences_raw) if self._preferences_raw is not None else {}
        if type(self._preferences) is not dict:raise ValueError('UI_PREFERENCES_OBJECT_REQUIRED')
        if self._preferences.get('language') in TEXT:self.language.set(self._preferences['language'])
        if self._preferences.get('persona') in ('beginner','expert'):self.persona.set(self._preferences['persona'])
        self._initial_preferences={'language':self.language.get(),'persona':self.persona.get()}
        root.geometry('1280x840'); root.minsize(1000,760)
        self.fonts=theme.apply(root);self.help_window=None
        self.frame=ttk.Frame(root);self.frame.pack(fill='both',expand=True);self.frame.columnconfigure(0,weight=1);self.frame.rowconfigure(2,weight=1)
        self.build_header()
        self.stepper=theme.Stepper(self.frame,self.fonts);self.stepper.frame.grid(row=1,column=0,columnspan=3,sticky='ew',padx=22,pady=(16,0))
        body=ttk.Frame(self.frame);body.grid(row=2,column=0,columnspan=3,sticky='nsew',padx=22,pady=14);body.columnconfigure(1,weight=1);body.rowconfigure(0,weight=1)
        left=ttk.Frame(body);left.grid(row=0,column=0,sticky='nsw',padx=(0,14));left.columnconfigure(0,minsize=420);left.rowconfigure(2,weight=1)
        right=ttk.Frame(body);right.grid(row=0,column=1,sticky='nsew');right.columnconfigure(0,weight=1);right.rowconfigure(1,weight=1)
        self.build_input(left);self.build_step(left);self.build_jobs(left);self.build_review(right)
        self.language.trace_add('write',lambda *_:self.render());self.persona.trace_add('write',lambda *_:self.render());self.confirm.trace_add('write',lambda *_:self.paint_approve());self.limit.trace_add('write',lambda *_:self.paint_options());self.mode.trace_add('write',lambda *_:self.paint_mode())
        self.refresh();self.render();self.poll_id=root.after(50,self.poll);root.protocol('WM_DELETE_WINDOW',self.close)
    def build_header(self):
        """Top bar: product mark, workspace path, guide, detail level and language."""
        header=tk.Frame(self.frame,background=theme.HEADER);header.grid(row=0,column=0,columnspan=3,sticky='ew')
        tk.Frame(header,background=theme.BORDER,height=1).pack(side='bottom',fill='x')
        brand=tk.Frame(header,background=theme.HEADER);brand.pack(side='left',padx=22,pady=11)
        tk.Label(brand,image=self.fonts['tiles']['mark'],text='F',compound='center',font=self.fonts['title'],background=theme.HEADER,foreground=theme.ON_ACCENT,borderwidth=0).pack(side='left')
        tk.Label(brand,text='Foundry',font=self.fonts['brand'],background=theme.HEADER,foreground=theme.INK,padx=10).pack(side='left')
        settings=tk.Frame(header,background=theme.HEADER);settings.pack(side='right',padx=22)
        for key,command in (('language',lambda:self.language.set('en' if self.language.get()=='ko' else 'ko')),('persona',lambda:self.persona.set('expert' if self.persona.get()=='beginner' else 'beginner')),('help',self.show_help)):
            self.widgets[key]=ttk.Button(settings,command=command,takefocus=True,style='Header.Link.TButton');self.widgets[key].pack(side='right',padx=(16,0))
        for key in ('language','persona'):self.labels[key]=self.widgets[key]
        tk.Label(settings,text=home_path(self.engine.root),font=self.fonts['index'],background=theme.HEADER,foreground=theme.SOFT).pack(side='right',padx=(6,8))
        self.labels['store']=tk.Label(settings,font=self.fonts['small'],background=theme.HEADER,foreground=theme.MUTED);self.labels['store'].pack(side='right')
    def build_input(self,left):
        """Folder and Inspect; the limit and the character rule keep their defaults behind Options."""
        outer,card=theme.card(left,'card_input',self.labels);self.input_card=outer;outer.grid(row=0,column=0,sticky='ew',pady=(0,12))
        self.label('source',card,380,'Muted.Card.TLabel').pack(anchor='w',pady=(8,5))
        row=ttk.Frame(card,style='Card.TFrame');row.pack(fill='x')
        self.widgets['source']=ttk.Entry(row,textvariable=self.source);self.widgets['source'].pack(side='left',fill='x',expand=True);self.widgets['source'].bind('<Return>',lambda event:self.widgets['inspect'].invoke())
        self.button('browse',row,lambda:self.pick(self.source)).pack(side='left',padx=(6,0))
        actions=ttk.Frame(card,style='Card.TFrame');actions.pack(fill='x',pady=(12,0))
        self.button('inspect',actions,lambda:self.submit('inspect',None),'Primary.TButton').pack(side='left')
        self.options_toggle=self.widgets['options']=ttk.Button(actions,style='Link.TButton',command=self.toggle_options);self.options_toggle.pack(side='left',padx=(14,0));self.options_open=False
        self.options=ttk.Frame(card,style='Card.TFrame')
        limits=self.field(self.options,'limit',self.limit,width=8)
        widget=ttk.Checkbutton(limits,text='',variable=self.invisible,onvalue='1',offvalue='0',style='Card.TCheckbutton');widget.pack(side='left',padx=(14,0));self.labels['invisible']=widget;self.widgets['invisible']=widget
        self.output_limit = tk.StringVar(self.root)
        output_row = self.field(self.options, 'output_limit', self.output_limit, width=8)
        self.max_turns = tk.StringVar(self.root)
        self.label('max_turns', output_row, 215, 'Muted.Card.TLabel').pack(side='left', padx=(12, 6))
        self.widgets['max_turns'] = ttk.Entry(output_row, textvariable=self.max_turns, width=4)
        self.widgets['max_turns'].pack(side='left')
        self.max_turns.trace_add('write', lambda *_: self.paint_options())
        self.output_limit.trace_add('write', lambda *_: self.paint_options())
        self.agent_policy = tk.StringVar(self.root)
        self.field(self.options, 'agent_policy', self.agent_policy, self.pick_policy)
        self.agent_policy.trace_add('write', lambda *_: self.paint_options())
        self.blank = tk.StringVar(self.root, value='0')
        widget = ttk.Checkbutton(self.options, variable=self.blank, onvalue='1', offvalue='0', style='Card.TCheckbutton')
        widget.pack(anchor='w', pady=(4, 0))
        self.labels['blank'] = self.widgets['blank'] = widget
        # Shown only when an inspection found several starting points: the choice is passed as --entry and is part of the plan.
        self.entry=tk.StringVar(self.root);self.entry_box=ttk.Frame(card,style='Card.TFrame')
        self.label('entry_pick',self.entry_box,380,'Muted.Card.TLabel').pack(anchor='w',pady=(10,5))
        pick=ttk.Frame(self.entry_box,style='Card.TFrame');pick.pack(fill='x')
        self.widgets['entry']=ttk.Combobox(pick,textvariable=self.entry,state='readonly');self.widgets['entry'].pack(side='left',fill='x',expand=True)
        self.button('entry_inspect',pick,lambda:self.submit('inspect',None)).pack(side='left',padx=(6,0))
        self.source.trace_add('write',lambda *_:(self.entry.set(''),self.paint_entry()))  # another folder: an old choice does not carry over
    def build_step(self,left):
        """The current step only: one action line, its one input (a tick or a folder) and its buttons. The long text opens on demand."""
        outer,card=theme.card(left,'card_guide',self.labels);self.step_card=outer;outer.grid(row=1,column=0,sticky='ew',pady=(0,12))
        self.state_badge=ttk.Label(outer.head,style='idle.Badge.TLabel');self.state_badge.pack(side='right')
        self.guide_action=ttk.Label(card,style='Action.Card.TLabel',wraplength=376,justify='left');self.guide_action.pack(anchor='w',pady=(6,3))
        self.guide_hint=ttk.Label(card,style='Muted.Card.TLabel',wraplength=376,justify='left');self.guide_hint.pack(anchor='w')
        # Ticking stores the hash of the plan that is on screen; Approve sends exactly that hash, and the Engine refuses any other plan.
        self.confirm_row=ttk.Frame(card,style='Card.TFrame')
        widget=ttk.Checkbutton(self.confirm_row,variable=self.confirm,onvalue='-',offvalue='',style='Card.TCheckbutton');widget.pack(anchor='w',pady=(12,0));self.labels['confirm']=widget;self.widgets['confirm']=widget
        self.export_row=ttk.Frame(card,style='Card.TFrame')
        self.field(self.export_row,'destination',self.destination,lambda:self.pick(self.destination,new=True))
        self.mode_note=ttk.Label(self.export_row,style='Muted.Card.TLabel');self.mode_note.pack(anchor='w',pady=(6,0))
        self.step_actions=ttk.Frame(card,style='Card.TFrame')
        for key,style in (('approve','Primary.TButton'),('apply',None),('verify',None),('export','Primary.TButton'),('recover',None),('reject','Danger.TButton')):
            self.button(key,self.step_actions,lambda k=key:self.submit(k,None),style)
        self.guide_more=self.widgets['more']=ttk.Button(card,style='Link.TButton',command=self.toggle_guide);self.guide_open=False
        self.guide_detail=ttk.Frame(card,style='Card.TFrame');self.guide_rows=[]
        for row in range(3):
            caption=ttk.Label(self.guide_detail,style='Caps.Card.TLabel');caption.pack(anchor='w',pady=(6,0))
            text=ttk.Label(self.guide_detail,style='Card.TLabel',wraplength=376,justify='left');text.pack(anchor='w');self.guide_rows.append((caption,text))
        ttk.Label(self.guide_detail,textvariable=self.next,style='Muted.Card.TLabel',wraplength=376,justify='left').pack(anchor='w',pady=(8,0))
    def build_jobs(self,left):
        """Saved jobs: selecting a row opens it. Rows are keyed by the full job ID, never by position."""
        outer,card=theme.card(left,'card_jobs',self.labels);self.jobs_card=outer;outer.grid(row=2,column=0,sticky='nsew')
        holder=ttk.Frame(card,style='Card.TFrame');holder.pack(fill='both',expand=True,pady=(8,0))
        tree=ttk.Treeview(holder,style='Jobs.Treeview',columns=('name','state','id'),show='',selectmode='browse',height=3)
        for column,width,stretch in (('name',150,True),('state',120,False),('id',80,False)):tree.column(column,width=width,minwidth=60,stretch=stretch)
        scroll=ttk.Scrollbar(holder,command=tree.yview);holder.columnconfigure(0,weight=1);holder.rowconfigure(0,weight=1);tree.grid(row=0,column=0,sticky='nsew');scroll.grid(row=0,column=1,sticky='ns');tree.configure(yscrollcommand=autohide(scroll))
        tree.bind('<<TreeviewSelect>>',lambda event:self.open_selected());self.widgets['jobs']=tree
    def build_review(self,right):
        """Status line with Cancel (only while there is something to say), then the review console and the optional SDK panel."""
        fonts=self.fonts
        self.status_row=ttk.Frame(right);self.status_row.grid(row=0,column=0,sticky='ew',pady=(0,12));self.status_row.columnconfigure(0,weight=1)
        self.status_strip=ttk.Label(self.status_row,textvariable=self.status,style='idle.Strip.TLabel',anchor='w',justify='left',wraplength=700);self.status_strip.grid(row=0,column=0,sticky='ew')
        self.button('cancel',self.status_row,self.cancel)
        right.bind('<Configure>',lambda event:self.status_strip.configure(wraplength=max(event.width-140,300)),add='+')
        outer,card=theme.card(right,'card_review',self.labels);outer.grid(row=1,column=0,sticky='nsew');card.columnconfigure(0,weight=1);card.columnconfigure(1,minsize=16);card.rowconfigure(1,weight=1)
        tk.Frame(card,background=theme.BORDER,height=1).grid(row=0,column=0,columnspan=2,sticky='ew',pady=(2,6))
        self.text=tk.Text(card,wrap='word',height=13,takefocus=True,font=fonts['mono'],background=theme.CARD,foreground=theme.SOFT,insertbackground=theme.INK,selectbackground=theme.TONES['accent'][2],selectforeground=theme.INK,inactiveselectbackground=theme.BORDER,relief='flat',borderwidth=0,highlightthickness=1,highlightbackground=theme.CARD,highlightcolor=theme.ACCENT,padx=2,pady=4,spacing1=2,spacing3=2);self.text.grid(row=1,column=0,sticky='nsew')
        scroll=ttk.Scrollbar(card,command=self.text.yview);scroll.grid(row=1,column=1,sticky='nse')
        self.text.configure(yscrollcommand=autohide(scroll));theme.review_tags(self.text,fonts)
        # Installed-SDK options (Linux only) fold into the bottom of the review card.
        self.sdk_toggle=ttk.Button(card,style='Link.TButton',command=self.toggle_sdk)
        self.sdk_panel=ttk.Frame(card,style='Card.TFrame');self.sdk_open=False
        self.field(self.sdk_panel,'sdk_venv',self.sdk_venv,lambda:self.pick(self.sdk_venv)); self.field(self.sdk_panel,'sdk_wheelhouse',self.sdk_wheelhouse,lambda:self.pick(self.sdk_wheelhouse))
        sdk=ttk.Frame(self.sdk_panel,style='Card.TFrame');sdk.pack(fill='x',pady=(10,0));sdk.columnconfigure(2,weight=1)
        self.button('container_run',sdk,lambda:self.submit('container_run',None)).grid(row=1,column=0,sticky='w',pady=(8,0))
        self.button('sdk_run',sdk,lambda:self.submit('sdk_run',None)).grid(row=0,column=0,sticky='w');self.label('sdk_folder',sdk,240,'Muted.Card.TLabel').grid(row=0,column=1,padx=8)
        self.widgets['sdk_folder']=ttk.Entry(sdk,textvariable=self.sdk_folder);self.widgets['sdk_folder'].grid(row=0,column=2,sticky='ew')
        self.widgets['sdk_folder_browse']=ttk.Button(sdk,text='…',command=lambda:self.pick(self.sdk_folder),style='Icon.TButton');self.widgets['sdk_folder_browse'].grid(row=0,column=3,padx=(6,0))
        self.button('sdk_link',sdk,lambda:self.submit('sdk_link',None)).grid(row=0,column=4,padx=(6,0))
    def label(self,key,parent,wrap=970,style=None):
        widget=ttk.Label(parent,wraplength=wrap,**({'style':style} if style else {}));self.labels[key]=widget;return widget
    def button(self,key,parent,command,style=None):
        widget=ttk.Button(parent,command=command,takefocus=True,**({'style':style} if style else {}));self.widgets[key]=widget;self.labels[key]=widget;return widget
    def field(self,parent,key,var,browse=None,width=None):
        """Caption above an entry, with an optional folder picker, inside a card."""
        self.label(key,parent,380,'Muted.Card.TLabel').pack(anchor='w',pady=(10,5))
        row=ttk.Frame(parent,style='Card.TFrame');row.pack(fill='x')
        widget=ttk.Entry(row,textvariable=var,**({'width':width} if width else {}));widget.pack(side='left',**({} if width else {'fill':'x','expand':True}));self.widgets[key]=widget
        if browse:
            button=ttk.Button(row,text='…',command=browse,style='Icon.TButton');button.pack(side='left',padx=(6,0));self.widgets[key+'_browse']=button
        return row
    def paint_entry(self):
        """The starting points an unclear-entry refusal lists, as a choice; hidden otherwise."""
        if not hasattr(self,'entry_box'):return
        found=entry_choices(self.failure) if self.failure else []  # a reopened job keeps its choice in self.entry, unshown
        if self.entry.get() not in found:self.entry.set(found[0] if found else self.entry.get())
        self.widgets['entry'].configure(values=found)
        shown(self.entry_box,bool(found),fill='x')
    def toggle_guide(self):
        self.guide_open=not self.guide_open;self.paint_dashboard()
    def toggle_options(self):
        self.options_open=not self.options_open;self.paint_options()
    def pick_policy(self):
        selected = filedialog.askopenfilename(parent=self.root, filetypes=[('JSON', '*.json')])
        if selected:
            self.agent_policy.set(selected)
    def paint_options(self):
        """Link text carries the limit in force, so a closed panel hides no setting that matters."""
        if not hasattr(self,'options_toggle'):return
        strings=TEXT[self.language.get()];note=strings['limit_unit']%(self.limit.get().strip() or '?')
        if hasattr(self, 'output_limit') and self.output_limit.get().strip():
            note += (' · 출력 ' if self.language.get() == 'ko' else ' · output ') + self.output_limit.get().strip()[:6]
        if hasattr(self, 'agent_policy') and self.agent_policy.get().strip():
            note += ' · 도구 정책' if self.language.get() == 'ko' else ' · tool policy'
        if hasattr(self, 'max_turns') and self.max_turns.get().strip():
            note += (' · 턴 ' if self.language.get() == 'ko' else ' · turns ') + self.max_turns.get().strip()[:3]
        if self.invisible.get()=='1':note+=' · '+strings['invisible']
        if hasattr(self, 'blank') and self.blank.get()=='1': note += ' · ' + strings['blank']
        self.options_toggle.configure(text=strings['less'] if self.options_open else strings['options']+' · '+note)
        shown(self.options,self.options_open,fill='x')
    def paint_approve(self):
        """Approve opens only while the tick holds the hash of the plan on screen."""
        if not hasattr(self,'stepper') or self.busy or not self.review:return
        self.widgets['approve'].configure(state='normal' if self.review['token'] and self.confirm.get()==self.review['plan_hash'] else 'disabled')
    def paint_mode(self):
        if hasattr(self,'mode_note'):self.mode_note.configure(text=TEXT[self.language.get()]['b' if self.mode.get()=='B' else 'a'])
    def show_help(self):
        """Open the usage guide in its own window; pressing again raises the open window instead of adding one."""
        if self.help_window is not None and self.help_window.winfo_exists():
            self.paint_help();self.help_window.lift();self.help_window.focus_force();return
        window=tk.Toplevel(self.root,background=theme.BG);window.geometry('760x680');window.minsize(520,420);window.transient(self.root)
        window.columnconfigure(0,weight=1);window.rowconfigure(0,weight=1)
        text=tk.Text(window,wrap='word',font=self.fonts['base'],background=theme.CARD,foreground=theme.SOFT,selectbackground=theme.TONES['accent'][2],selectforeground=theme.INK,relief='flat',borderwidth=0,highlightthickness=0,padx=18,pady=14,spacing1=2,spacing3=4)
        text.grid(row=0,column=0,sticky='nsew',padx=(16,0),pady=(16,8));text.tag_configure('heading',font=self.fonts['action'],foreground=theme.INK,spacing1=12,spacing3=4)
        scroll=ttk.Scrollbar(window,command=text.yview);scroll.grid(row=0,column=1,sticky='ns',padx=(0,16),pady=(16,8));text.configure(yscrollcommand=scroll.set)
        close=ttk.Button(window,command=self.close_help);close.grid(row=1,column=0,columnspan=2,sticky='e',padx=16,pady=(0,16))
        window.bind('<Escape>',lambda event:self.close_help());window.protocol('WM_DELETE_WINDOW',self.close_help)
        self.help_window,self.help_text,self.help_close=window,text,close;self.paint_help();bring_front(window)
    def paint_help(self):
        lang=self.language.get();self.help_window.title(usage_guide.TITLE.get(lang,usage_guide.TITLE['en']));self.help_close.configure(text=usage_guide.CLOSE.get(lang,usage_guide.CLOSE['en']))
        self.help_text.configure(state='normal');self.help_text.delete('1.0','end')
        for heading,body in usage_guide.sections(lang):self.help_text.insert('end',heading+'\n','heading');self.help_text.insert('end',body+'\n')
        self.help_text.configure(state='disabled')  # read-only; text can still be selected and copied
    def close_help(self):
        if self.help_window is not None and self.help_window.winfo_exists():self.help_window.destroy();self.root.focus_set()  # keyboard focus back to the main window
        self.help_window=None
    def toggle_sdk(self):
        self.sdk_open=not self.sdk_open
        if self.sdk_open:self.sdk_panel.grid(row=3,column=0,columnspan=2,sticky='ew',pady=(4,0))
        else:self.sdk_panel.grid_remove()
        self.paint_dashboard()
    def paint_dashboard(self):
        """Show the controls of the selected job's state and colour the stepper, badge, status line and console; text comes from render()."""
        lang=self.language.get();strings=TEXT[lang];row=self.engine.get(self.job) if self.job else None;state=row['state'] if row else None
        self.stepper.paint(state,lang);self.widgets['persona'].configure(text=strings['persona' if self.persona.get()=='beginner' else 'simple'])
        tone=theme.tone(state);self.state_badge.configure(text=guide.friendly(state,lang),style=tone+'.Badge.TLabel')
        title,did,todo,after=guide.guide(state,lang);action,hint=guide.short(state,lang)
        if state=='EXPORTED' and row['export_path']:hint=home_path(row['export_path'])
        review=self.review if row else None;actions=review['actions'] if review else []
        code=self.failure or (review['stopped'] if review else None)
        if code:
            # A refused action, or a job only a new review can take on, is what the user needs to act on now.
            (action,hint),(title,did,todo,after)=guide.failure(code,lang);tone='err';self.state_badge.configure(text=strings['refused'] if self.failure else title,style='err.Badge.TLabel')
        self.guide_action.configure(text=action);self.guide_hint.configure(text=hint)
        for (caption,text),label,value in zip(self.guide_rows,guide.CAPTIONS.get(lang,guide.CAPTIONS['en']),(did,todo,after)):caption.configure(text=label);text.configure(text=value)
        self.guide_more.configure(text=strings['less' if self.guide_open else 'more'])
        # One button carries the accent: the action the guide names. The card that holds it is outlined.
        stale=any(code in (self.failure or '') for code in guide.INSPECT_AGAIN)  # the job on screen cannot go on; only a new review can
        wanted='inspect' if stale or not review or review['next']=='prepare' else review['next']
        # The Engine says what it accepts now; the theme only says which of those stay under Details.
        more=theme.MORE_ACTIONS.get(state,());names=[name for name in actions if self.guide_open or name not in more]
        for key in ('inspect','approve','apply','verify','recover','export'):self.widgets[key].configure(style='Primary.TButton' if key==wanted else 'TButton')
        self.widgets['inspect'].configure(text=strings['inspect_again' if row else 'inspect'])
        theme.mark(self.input_card,wanted=='inspect');theme.mark(self.step_card,bool(row) and wanted!='inspect')
        if self.guide_open and row and wanted!='inspect':self.input_card.grid_remove()  # the opened details take its room; a smaller window still shows them whole
        else:self.input_card.grid()
        if row or self.failure:self.step_card.grid()
        else:self.step_card.grid_remove()
        for widget in (self.confirm_row,self.export_row,self.step_actions,self.guide_more,self.guide_detail,*(self.widgets[key] for key in theme.STEP_BUTTONS)):widget.pack_forget()
        shown(self.confirm_row,'approve' in actions,fill='x')
        shown(self.export_row,'export' in actions,fill='x')
        shown(self.step_actions,bool(names),fill='x',pady=(14,0))
        for key in names:self.widgets[key].pack(side='left',padx=(0,8))
        self.guide_more.pack(anchor='w',pady=(8,0));shown(self.guide_detail,self.guide_open,fill='x')
        if row and not self.busy:
            if self.widgets['confirm'].cget('onvalue')!=review['plan_hash']:
                self.widgets['confirm'].configure(onvalue=review['plan_hash']);self.confirm.set('')
            if 'export' in actions and self.destination.get() in ('',self.auto_destination):
                self.auto_destination=self.engine.propose_destination(self.job);self.destination.set(self.auto_destination)
        self.paint_approve();self.paint_options();self.paint_mode();self.paint_jobs()
        # The status line is hidden while it only repeats the guide or state badge; results, warnings and errors keep it visible.
        generic=(strings['ready'],(state or '')+' — '+strings['done'])
        if self.status.get() in generic and not self.busy:self.status_row.grid_remove()
        else:self.status_row.grid()
        if self.busy:self.widgets['cancel'].grid(row=0,column=1,padx=(10,0))
        else:self.widgets['cancel'].grid_remove()
        failed=self.status.get().startswith(strings['failed'])
        self.status_strip.configure(style=('err' if failed else tone)+'.Strip.TLabel')
        if state=='EXPORTED' or (review and review.get('preview_available')):self.sdk_toggle.grid(row=2,column=0,columnspan=2,sticky='w',pady=(6,0))
        else:
            self.sdk_toggle.grid_remove()
            if self.sdk_open:self.sdk_open=False;self.sdk_panel.grid_remove()
        self.sdk_toggle.configure(text=strings['card_sdk']+' — '+strings['sdk_hide' if self.sdk_open else 'sdk_show'])
        theme.mark_review(self.text,review_view.TITLES[lang]['diff'],review_view.TITLES[lang]['impact'])
    def paint_jobs(self):
        tree=self.widgets['jobs'];lang=self.language.get()
        rows=[(job,(name,guide.friendly(state,lang),job[:8])) for job,name,state in self.job_rows]
        if [(job,tuple(tree.item(job,'values'))) for job in tree.get_children()]!=rows:
            tree.delete(*tree.get_children())
            for job,values in rows:tree.insert('','end',iid=job,values=values)
        if self.job and tree.exists(self.job) and tree.selection()!=(self.job,):tree.selection_set(self.job);tree.see(self.job)
        if rows and not self.guide_open:self.jobs_card.grid()  # the opened details take the room of the list
        else:self.jobs_card.grid_remove()
    def open_selected(self):
        chosen=self.widgets['jobs'].selection()
        if not chosen or chosen[0]==self.job:return
        if self.busy:self.paint_jobs();return  # the running action belongs to the job on screen
        self.jobs.set(chosen[0]);self.reopen()
    def pick(self,var,new=False):
        value=filedialog.askdirectory(mustexist=True)
        if not value:return
        # The export folder must not exist yet: the chosen folder is where a new one is proposed.
        if new and self.job:value=self.engine.propose_destination(self.job,value) or value
        var.set(value)
    def need_job(self):
        if not self.job:raise ValueError('Select a saved job / 저장 작업을 선택하세요')
        return self.job
    def refresh(self):
        rows=self.engine.list();labels={r['id']:r['id']+' | '+r['state'] for r in rows};self.job_rows=[(r['id'],Path(r['source']).name,r['state']) for r in rows]
        # Keep the selected job ID; only its shown state follows the ledger (never re-select by list position).
        selected=self.jobs.get().split(' | ')[0]
        if selected in labels:self.jobs.set(labels[selected])
    def reopen(self):
        if self.busy:return
        value=self.jobs.get().split(' | ')[0]
        if value:
            row=self.engine.get(value);self.job=value;self.failure=None;self.source.set(row['source'])
            if hasattr(self,'entry'):self.entry.set(row['payload'].get('entry') or '');self.paint_entry()
            rule = row['payload'].get('input_rules', {}).get('rule')
            if hasattr(self, 'agent_policy'):
                self.agent_policy.set(json.dumps(row['payload']['agent_policy'], sort_keys=True) if 'agent_policy' in row['payload'] else '')
            if hasattr(self, 'max_turns'): self.max_turns.set(str(row['payload'].get('max_turns', '')))
            if hasattr(self, 'output_limit'): self.output_limit.set(str(profile.output_rules.selected(row['payload']) or ''))
            if hasattr(self, 'blank'): self.blank.set('1' if rule in (input_rules.BLANK, input_rules.BOTH) else '0')
            self.limit.set(str(row['payload']['limit']));self.invisible.set('1' if rule in (input_rules.RULE, input_rules.BOTH) else '0');self.confirm.set('');self.destination.set('');self.render()
    def render(self,status_override=None):
        lang=self.language.get();strings=TEXT[lang];self.root.title(strings['title'])
        for key,widget in self.labels.items():widget.configure(text=strings[key])
        if 'help' in self.widgets:self.widgets['help'].configure(text=usage_guide.BUTTON.get(lang,usage_guide.BUTTON['en']))
        if getattr(self,'help_window',None) is not None and self.help_window.winfo_exists():self.paint_help()  # an open guide follows the language
        if self.busy:return  # the worker owns the Engine until it finishes; poll() draws the review again then, in the language chosen
        self.next.set(strings['ready'])
        if self.job:
            # One answer holds the text, its plan hash and the approval token: what is ticked and approved is what is shown.
            self.review=review=self.engine.review(self.job,lang,self.persona.get()=='expert');body=review_view.plain(review);self.mode.set(review['mode'])
            row=self.engine.get(self.job);plan=row['payload'];state=row['state'];checks=self.engine.sdk_checks(self.job)
            self.status.set(status_override if status_override is not None else state+(' ['+', '.join(row['recovery']['reasons'])+']' if row['recovery']['certainty']=='UNCONFIRMED' else '')+(' · SDK '+checks[-1]['outcome'] if checks else '')+' — '+strings['done'])
            advice=STATES.get(state,('Inspect saved state.','확인된 저장 상태를 검토하세요.'))
            from . import facilities_profile as facilities
            if state=='EXPORTED' and plan.get('profile')==facilities.PROFILE:
                advice=('Static package saved. Review the package path and export record. Installed-SDK checks, result linking and Studio conversion are unsupported for this facilities profile. Recovery quarantines the candidate only.',
                        '정적 패키지가 저장됐습니다. 패키지 경로와 내보내기 기록을 확인하세요. 이 시설 프로필은 설치 SDK 검사·결과 연결·Studio 변환을 지원하지 않습니다. 복구는 후보만 격리합니다.')
            from . import sdk_targets
            target=sdk_targets.for_profile(plan.get('profile'))
            if state=='EXPORTED' and plan.get('profile') in profile.SOURCE_PROFILES and target is not None:
                if hasattr(self.engine,'pack_inputs'):
                    advice=('Static source package saved. This managed pack supports only LangGraph; this profile has no managed SDK pack.',
                            '정적 소스 패키지가 저장됐습니다. 관리형 팩은 LangGraph만 지원하며 이 프로필의 관리형 SDK 팩은 없습니다.')
                else:
                    advice=('Source package saved. Select an existing hash-locked %s venv (CPython %s) and matching wheelhouse to run the SDK check, or link a separate result. Studio conversion is unsupported.' % (target,sdk_targets.get(target)['python']),
                            '소스 패키지가 저장됐습니다. 기존 해시 고정 %s venv(CPython %s)와 wheelhouse로 SDK 검사를 실행하거나 별도 결과를 연결하세요. Studio 변환은 미지원입니다.' % (target,sdk_targets.get(target)['python']))
            elif state=='EXPORTED' and plan.get('profile') in profile.SOURCE_PROFILES:
                advice=('Static source package saved. Review the export path and evidence. Installed-SDK checks, result linking and Studio conversion are unsupported for this profile.', '정적 소스 패키지가 저장됐습니다. 내보내기 경로와 근거를 확인하세요. 이 프로필의 설치 SDK 검사·결과 연결·Studio 변환은 미지원입니다.')
            self.next.set(strings['next']+': '+advice[0 if lang=='en' else 1])
            if any(item['outcome']=='UNCONFIRMED' for item in row['exports']):
                self.status.set(self.status.get()+' · EXPORT EFFECTS UNCONFIRMED / 내보내기 영향 미확정')
                self.next.set(self.next.get()+' — Inspect recorded export destinations; no automatic retry. / 기록된 내보내기 목적지를 확인하세요. 자동 재시도 없음.')
        else:
            self.review=None;body=review_view.SCOPE[lang]+'\n'
            if not self.busy:self.status.set(strings['ready'] if status_override is None else status_override)
        if not self.busy:
            from . import facilities_profile as facilities
            from . import sdk_targets
            static_task=self.job and (sdk_targets.for_profile(row['payload'].get('profile')) is None or (hasattr(self.engine,'pack_inputs') and sdk_targets.for_profile(row['payload'].get('profile')) != 'langgraph'))
            for name in ('sdk_run','sdk_link'):
                if name in self.widgets:self.widgets[name].configure(state='disabled' if static_task or (self.review and self.review.get('preview_available')) else 'normal')
            preview = bool(self.job and self.review and self.review.get('preview_available'))
            sealed_sdk=self.job and row['payload'].get('profile')==profile.sdk_entry_profile.PROFILE and bool(row['export_path'])
            if 'container_run' in self.widgets:
                label = '승인 전 Docker 검사' if self.language.get() == 'ko' else 'Preview in Docker'
                self.widgets['container_run'].configure(state='normal' if sealed_sdk or preview else 'disabled',
                                                        text=label if preview else strings.get('container_run', 'Docker'))
        if self.failure:body=strings['reason']+'\n'+self.failure.replace(' — INPUT_GUIDANCE: ','\n\nINPUT_GUIDANCE: ')+'\n\n'+body
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('end',input_rules.visible(body));self.text.configure(state='disabled')
        if hasattr(self,'stepper'):self.paint_dashboard()
    def submit(self,action,call):
        if self.busy:return
        if action == 'container_run' and self.review and self.review.get('preview_available'):
            from tkinter import messagebox
            preview_hash = self.review['plan_hash']
            ko = self.language.get() == 'ko'
            warning = ('의존성 다운로드 시 네트워크를 사용합니다. 후보 코드는 네트워크가 꺼진 Docker에서 실행됩니다. '
                       '기존 검토는 종료되며 변경하려면 다시 승인해야 합니다. 실행할까요?' if ko else
                       'Dependencies download online. Run the candidate in Docker without network? '
                       'This retires the current review. Changes require a new approval.')
            if not messagebox.askyesno('Docker', warning + '\n' + preview_hash, parent=self.root, default='no'):
                return
            action = 'preview_container'
        self.busy=True;self.generation+=1;generation=self.generation;self.cancel_event=threading.Event();self.status.set(TEXT[self.language.get()]['waiting']);self.next.set(TEXT[self.language.get()]['cancel'])
        for name in ACTIONS:self.widgets[name].configure(state='disabled')
        if hasattr(self,'stepper'):self.status_row.grid();self.widgets['cancel'].grid(row=0,column=1,padx=(10,0))
        # Snapshot UI values are captured in the GUI thread; Tcl variables must not
        # be read from the worker. The action dispatch below supplies frozen args.
        policy_text = self.agent_policy.get().strip() if hasattr(self, 'agent_policy') else ''
        def selected_policy():
            from .agent_policy import read
            if policy_text.startswith('{'):
                return json_bytes(policy_text.encode('utf-8'))
            return read(policy_text) if policy_text else None
        turns = self.max_turns.get().strip() if hasattr(self, 'max_turns') else ''
        output_limit = self.output_limit.get().strip() if hasattr(self, 'output_limit') else ''
        blank = hasattr(self,'blank') and self.blank.get() == '1'
        job=self.job;source=self.source.get();limit=self.limit.get();invisible=self.invisible.get()=='1';entry=self.entry.get().strip() or None if hasattr(self,'entry') else None;confirm=self.confirm.get();token=self.review['token'] if self.review else None;destination=self.destination.get();mode=self.mode.get();cancel=self.cancel_event
        venv=self.sdk_venv.get().strip();wheelhouse=self.sdk_wheelhouse.get().strip();folder=self.sdk_folder.get().strip()
        def chosen():
            if not job:raise ValueError('Select a saved job / 저장 작업을 선택하세요')
            return job
        def approve():
            # One press: approve exactly the ticked plan with the token of the review on screen, save its candidate, recheck it.
            self.engine.approve(job,'APPROVE '+confirm,token);return self.engine.save(job,cancel)
        calls={'inspect':lambda:self.engine.prepare(chosen_folder(source),whole(limit),cancel,invisible,entry=entry,reject_blank=blank,output_limit=whole(output_limit) if output_limit else None,max_turns=whole(turns) if turns else None,agent_policy=selected_policy()),'approve':approve,'reject':lambda:self.engine.reject(job),'apply':lambda:self.engine.save(job,cancel),'verify':lambda:self.engine.verify(job,cancel),'recover':lambda:self.engine.recover(job),'export':lambda:self.engine.export(job,destination,mode,cancel),'sdk_run':lambda:self.engine.run_sdk_check(chosen(),venv,wheelhouse,cancel),'sdk_link':lambda:self.engine.link_sdk_check(chosen(),folder),'container_run':lambda:self.engine.run_container_check(chosen(),cancel)}
        if action == 'preview_container':
            calls[action] = lambda: self.engine.preview_container(chosen(), 'RUN ' + preview_hash, token, cancel)
        def worker():
            try:result=calls[action]();self.queue.put((generation,action,result,None))
            except Exception as exc:self.queue.put((generation,action,None,type(exc).__name__+': '+str(exc)))
        threading.Thread(target=worker,daemon=True).start()
    def cancel(self):
        if self.busy:self.cancel_event.set();self.generation+=1;self.status.set(TEXT[self.language.get()]['cancelled'])
    def poll(self):
        try:
            generation,action,result,error=self.queue.get_nowait();self.busy=False
            for name in ACTIONS:self.widgets[name].configure(state='normal')
            self.refresh()
            if generation==self.generation:
                if action in ('inspect','preview_container') and not error:self.job=result['id'];self.confirm.set('');self.destination.set('');self.jobs.set(result['id']+' | '+result['state'])
                # Render the action message before appending persisted safety notices.
                # The strip shows the refusal itself; its fix guidance goes to the review text and the guide card.
                self.failure=error;self.paint_entry()
                message=TEXT[self.language.get()]['failed']+' '+error.split(' — INPUT_GUIDANCE: ')[0] if error else (TEXT[self.language.get()]['done']+' '+result['path'] if action=='export' else None)
                fits=re.search('set the maximum to ([0-9]{1,5}) or more',error) if action=='inspect' and error else None
                if fits and int(fits[1])<=10000:self.limit.set(fits[1]);message+=' · '+TEXT[self.language.get()]['limit_raised']%fits[1]  # shown in the plan and approved with it
                self.render(message)
            else:
                # Late response cannot switch jobs or assert success after cancel.
                self.render(TEXT[self.language.get()]['cancelled'])
        except queue.Empty:pass
        self.poll_id=self.root.after(50,self.poll)
    def close(self):
        if self.busy:self.cancel();return
        preferences=self.engine.root/'ui-preferences.json';temporary=self.engine.root/'ui-preferences.tmp'
        current=read_file(preferences) if preferences.exists() else None
        if current!=self._preferences_raw:raise ValueError('UI_PREFERENCES_CHANGED_DURING_SESSION')
        # Preserve newer fields and unsupported values, not just the UI fallbacks.
        settings=dict(self._preferences)
        for key,value in (('language',self.language.get()),('persona',self.persona.get())):
            if key not in settings or value!=self._initial_preferences[key]:settings[key]=value
        if current is None or settings!=self._preferences:
            if temporary.exists():
                # Retain an interrupted owned preference file; never silently delete.
                temporary.rename(self.engine.root/('ui-preferences-interrupted-'+__import__('uuid').uuid4().hex+'.json'))
            saved=canonical(settings)
            with temporary.open('xb') as handle:handle.write(saved)
            temporary.replace(preferences)
            # A later shutdown failure must not make our own save look external.
            self._preferences_raw=saved
            self._preferences=settings
            self._initial_preferences={'language':self.language.get(),'persona':self.persona.get()}
        self.root.after_cancel(self.poll_id);self.engine.close();self.root.destroy()

def entry_choices(error):
    """module:name of each starting point an SDK_ENTRY_UNCLEAR or SDK_ENTRY_NOT_FOUND refusal lists."""
    if 'SDK_ENTRY_UNCLEAR' not in error and 'SDK_ENTRY_NOT_FOUND' not in error:return []
    listed=error.split(' — INPUT_GUIDANCE: ')[0].split('found: ' if 'SDK_ENTRY_NOT_FOUND' in error else 'Found: ',1)[-1]
    return list(dict.fromkeys(re.findall(r'([A-Za-z_][\w.]*:[A-Za-z_]\w*) \(',listed)))


def shown(widget,visible,**options):
    """Pack or unpack a widget of the step card."""
    if visible:widget.pack(**options)
    else:widget.pack_forget()

def autohide(scroll):
    """Scroll command that shows the bar only while there is something to scroll."""
    def scrolled(first,last):
        scroll.set(first,last)
        if float(first)<=0 and float(last)>=1:scroll.grid_remove()
        else:scroll.grid()
    return scrolled

def home_path(path):
    """Display form of a path under the home folder."""
    try:return str(Path('~')/Path(path).relative_to(Path.home()))
    except ValueError:return str(path)

def whole(text):
    """The maximum input characters field as int; other text becomes the engine's own limit refusal."""
    return int(text) if re.fullmatch('[0-9]{1,6}',text.strip()) else text

def chosen_folder(text):
    if not text.strip():raise Blocked('INPUT_FOLDER_REQUIRED: choose the agent folder or ZIP first')  # '' would mean the current directory
    return text

def bring_front(window):
    """Raise the new window above other apps once; it stays a normal (not always-on-top) window."""
    # Draw first: on macOS Tk 9 a lift/focus_force before the first draw leaves the window blank white for good.
    if sys.platform=='darwin' and tk.TkVersion<9:window.update_idletasks()  # Tk 8.6 spends seconds in update() on recent macOS and needs no first draw
    else:window.update()
    try:
        if not window.winfo_exists():return  # an event handled by update() may already have closed it
    except tk.TclError:return  # the whole application was destroyed during update()
    window.lift();window.attributes('-topmost',True);window.focus_force()
    def release():  # the timer lives on the root, so closing a help window early cannot orphan it
        try:
            if window.winfo_exists():window.attributes('-topmost',False)
        except tk.TclError:pass
    window._root().after(400,release)

def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--workspace',default=str(Path.home()/'FoundryDeliveryCandidate'));args=parser.parse_args()
    root=tk.Tk()
    try:
        # 3.11 raises no thread-start audit event, so foundry.runtime_guard could not deny thread starts.
        if sys.version_info<(3,12):raise RuntimeError('Python 3.12+ is required (running %d.%d). Create the venv with py -3.12 -m venv .venv'%sys.version_info[:2])
        Desktop(root,args.workspace);bring_front(root)
    except Exception as exc:
        from tkinter import messagebox
        messagebox.showerror('Foundry startup blocked / 시작 차단',str(exc),parent=root);root.destroy();return 2
    root.mainloop();return 0
if __name__=='__main__':main()
