"""Actual Win32 mouse/keyboard actions on our visible native UI.

Widget coordinates/text are locators and assertions only. No .invoke(), backend
workflow methods, state injection or direct API stage replacement is used.
"""
import ctypes
import importlib.util
import json
import time
import uuid
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from .desktop import Desktop
from .tests import fixtures
from .dependencies import inventory, tree_digest, canonical

ULONG_PTR=wintypes.WPARAM
class Mouse(ctypes.Structure):_fields_=[('dx',wintypes.LONG),('dy',wintypes.LONG),('data',wintypes.DWORD),('flags',wintypes.DWORD),('time',wintypes.DWORD),('extra',ULONG_PTR)]
class Key(ctypes.Structure):_fields_=[('vk',wintypes.WORD),('scan',wintypes.WORD),('flags',wintypes.DWORD),('time',wintypes.DWORD),('extra',ULONG_PTR)]
class Union(ctypes.Union):_fields_=[('mouse',Mouse),('key',Key)]
class Input(ctypes.Structure):_fields_=[('type',wintypes.DWORD),('value',Union)]
user=ctypes.WinDLL('user32',use_last_error=True)
user.SendInput.argtypes=[wintypes.UINT,ctypes.POINTER(Input),ctypes.c_int]
user.SendInput.restype=wintypes.UINT
user.SetForegroundWindow.argtypes=[wintypes.HWND]
user.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT];user.GetAncestor.restype=wintypes.HWND

def key(vk,up=False):
    item=Input(type=1,value=Union(key=Key(vk=vk,flags=2 if up else 0)))
    if user.SendInput(1,ctypes.byref(item),ctypes.sizeof(item))!=1:raise OSError('actual keyboard input denied')
def press(vk):key(vk);key(vk,True)
def write(text):
    for i in range(0,len(text.encode('utf-16-le')),2):
        scan=int.from_bytes(text.encode('utf-16-le')[i:i+2],'little')
        for flags in (4,6):
            item=Input(type=1,value=Union(key=Key(scan=scan,flags=flags)))
            if user.SendInput(1,ctypes.byref(item),ctypes.sizeof(item))!=1:raise OSError('Unicode keyboard input denied')

class Journey:
    def __init__(self,path):self.path=path;self.events=[];self.root=None;self.ui=None
    def pump(self,duration=.12):
        until=time.monotonic()+duration
        while time.monotonic()<until:self.root.update();time.sleep(.01)
    def open(self,store):
        self.root=tk.Tk();self.ui=Desktop(self.root,store);self.pump();hwnd=user.GetAncestor(self.root.winfo_id(),2)
        user.MoveWindow(hwnd,10,10,min(1080,user.GetSystemMetrics(0)-30),min(890,user.GetSystemMetrics(1)-70),True)
        user.SetForegroundWindow(hwnd);self.pump()
    def click(self,name):
        widget=self.ui.widgets[name]
        for attempt in range(3):
            self.pump();hwnd=user.GetAncestor(self.root.winfo_id(),2);user.BringWindowToTop(hwnd);user.SetForegroundWindow(hwnd);self.pump()
            x=widget.winfo_rootx()+widget.winfo_width()//2;y=widget.winfo_rooty()+widget.winfo_height()//2
            if not user.SetCursorPos(x,y):raise OSError('actual cursor movement denied: '+str(ctypes.get_last_error()))
            user.mouse_event(2,0,0,0,0);user.mouse_event(4,0,0,0,0);self.events.append({'action':'actual_mouse_click','control':name,'attempt':attempt+1});self.pump()
            if widget.winfo_class()!='TEntry' or self.root.focus_get()==widget:return
        raise AssertionError('entry did not receive actual focus: '+name)
    def enter(self,name,value):
        self.click(name);key(0x11);press(0x41);key(0x11,True);write(value);self.pump();self.events.append({'action':'actual_unicode_typing','control':name})
    def settings(self,lang,persona):
        if self.ui.language.get()!=lang:self.click('language')
        if self.ui.persona.get()!=persona:self.click('persona')
    def open_job(self,job):
        """Click the saved job's own row; the list scrolls, so the row is located by its full job ID."""
        tree=self.ui.widgets['jobs'];tree.see(job);self.pump();x,y,width,height=tree.bbox(job)
        hwnd=user.GetAncestor(self.root.winfo_id(),2);user.BringWindowToTop(hwnd);user.SetForegroundWindow(hwnd);self.pump()
        user.SetCursorPos(tree.winfo_rootx()+x+width//2,tree.winfo_rooty()+y+height//2);user.mouse_event(2,0,0,0,0);user.mouse_event(4,0,0,0,0);self.pump()
        self.events.append({'action':'actual_mouse_click','control':'jobs','row':job});assert self.ui.job==job
    def settle(self):
        end=time.monotonic()+40
        while self.ui.busy and time.monotonic()<end:self.pump(.05)
        if self.ui.busy:raise TimeoutError('UI worker did not settle')
        self.pump()
    def state(self,expected):
        if not self.ui.status.get().startswith(expected):raise AssertionError((expected,self.ui.status.get()))
        self.events.append({'assert':'visible_state','value':expected})
    def approve(self,expected='READY_STATIC_EXPORT'):
        if 'Plan hash: '+self.ui.review['plan_hash'] not in self.ui.text.get('1.0','end'):raise AssertionError('plan hash not visible')
        self.click('confirm');assert self.ui.confirm.get()==self.ui.review['plan_hash']
        self.click('approve');self.settle()
        if expected:self.state(expected)
    def double_click(self,name):
        widget=self.ui.widgets[name];self.pump();user.SetForegroundWindow(user.GetAncestor(self.root.winfo_id(),2));user.SetCursorPos(widget.winfo_rootx()+widget.winfo_width()//2,widget.winfo_rooty()+widget.winfo_height()//2)
        for _ in range(2):user.mouse_event(2,0,0,0,0);user.mouse_event(4,0,0,0,0)
        self.events.append({'action':'actual_rapid_double_click','control':name});self.pump()
    def close_window(self):
        # Actual Alt+F4 reaches the same close flow as the window manager.
        try:
            if not self.root.winfo_exists():return
        except tk.TclError:return
        key(0x12);press(0x73);key(0x12,True)
        end=time.monotonic()+3
        while time.monotonic()<end:
            try:
                self.root.update()
                if not self.root.winfo_exists():break
            except tk.TclError:break
            time.sleep(.01)

def main():
    root=Path(__file__).with_name('ui-evidence-'+uuid.uuid4().hex[:8]);root.mkdir(exist_ok=False)
    capture_spec=importlib.util.spec_from_file_location('own_capture',Path(__file__).absolute().parent/'native_capture.py');capture=importlib.util.module_from_spec(capture_spec);capture_spec.loader.exec_module(capture)
    results=[]
    for lang in ('ko','en'):
        for persona in ('beginner','expert'):
            family=root/(lang+'-'+persona);family.mkdir();source=fixtures(family);original=tree_digest(inventory(source));journey=Journey(family);journey.open(family/'workspace')
            try:
                journey.settings(lang,persona)
                assert journey.ui.language.get()==lang and journey.ui.persona.get()==persona
                journey.enter('source',str(source))
                capture.capture(journey.root,family/'before-inspect-client.bmp')
                if journey.ui.source.get()!=str(source):raise AssertionError({'input_delivery':'NOT_OBSERVED','actual_entry':journey.ui.source.get(),'focus':str(journey.root.focus_get()),'expected':str(source)})
                journey.click('inspect');journey.settle();journey.state('REVIEW_REQUIRED')
                # Approve without the tick does nothing; with it, a rapid double press approves, saves and rechecks once.
                journey.click('approve');journey.settle();journey.state('REVIEW_REQUIRED')
                journey.click('confirm');journey.double_click('approve');journey.settle();journey.state('READY_STATIC_EXPORT')
                saved_job=journey.ui.job
                # Restart before the export; reopening restores the saved candidate, not an approval.
                journey.close_window();journey.open(family/'workspace');journey.open_job(saved_job);journey.state('READY_STATIC_EXPORT');assert not journey.ui.engine.approvals
                journey.enter('destination',str(family/'export'));journey.click('export');journey.settle()
                if not (family/'export/source/graph.py').is_file():raise AssertionError({'export_not_observed':journey.ui.status.get(),'mode':journey.ui.mode.get(),'destination':journey.ui.destination.get(),'screen':[user.GetSystemMetrics(0),user.GetSystemMetrics(1)]})
                capture.capture(journey.root,family/'exported-client.bmp')
                # Keyboard traversal and actual OS window resizing, with readable
                # label geometry observations (not a comprehensive usability claim).
                journey.click('source');press(0x09);journey.pump();assert journey.root.focus_get() is not None
                hwnd=user.GetAncestor(journey.root.winfo_id(),2);user.MoveWindow(hwnd,20,20,900,760,True);journey.pump();capture.capture(journey.root,family/'resized-client.bmp')
                journey.close_window();journey.open(family/'workspace');assert journey.ui.language.get()==lang and journey.ui.persona.get()==persona
                journey.open_job(saved_job);journey.state('EXPORTED');journey.click('more')
                # An owned fixture directory outage, not backend state injection:
                # the normal Recover button must report the real rename failure.
                quarantine=family/'workspace/quarantine';offline=family/'workspace/quarantine-offline';quarantine.rename(offline)
                journey.events.append({'fault':'owned_quarantine_directory_temporarily_unavailable'})
                try:
                    journey.click('recover');journey.settle();assert 'OSError' in journey.ui.status.get() or 'FileNotFoundError' in journey.ui.status.get();assert (family/'workspace/jobs'/journey.ui.job/'candidate').exists()
                finally:offline.rename(quarantine)
                journey.click('recover');journey.settle();journey.state('RECOVERED_CANDIDATE_QUARANTINED')
                # Cancel an actual pending inspect; generation guard must not
                # promote a late result into the displayed selected job.
                prior=journey.ui.job;journey.click('inspect');assert journey.ui.busy;journey.click('cancel');journey.settle();assert journey.ui.job==prior
                journey.events.append({'assert':'cancel_requested_while_actual_worker_busy_and_late_response_did_not_switch_job'})
                # Ordinary Reject, then a separate fresh approval and actual
                # apply failure caused solely by an owned staging collision.
                journey.click('inspect');journey.settle();journey.state('REVIEW_REQUIRED');journey.click('reject');journey.settle();journey.state('REJECTED')
                journey.click('inspect');journey.settle();journey.state('REVIEW_REQUIRED');failed_job=journey.ui.job
                staging=family/'workspace/jobs'/failed_job/'staging';staging.mkdir()
                journey.events.append({'fault':'owned_staging_directory_collision'})
                journey.approve(None);assert 'FileExistsError' in journey.ui.status.get();assert staging.exists();assert not staging.with_name('candidate').exists()
                journey.events.append({'assert':'actual_apply_failure_retained_staging_and_no_candidate'})
                journey.close_window();journey.open(family/'workspace');journey.open_job(failed_job);journey.state('UNKNOWN_RECOVERY_REQUIRED');journey.click('recover');journey.settle();journey.state('RECOVERED_CANDIDATE_QUARANTINED')
                assert not journey.ui.busy;assert tree_digest(inventory(source))==original
                results.append({'language':lang,'persona':persona,'status':'PASS_OBSERVED_JOURNEY','actions':journey.events,'scope':'actual mouse/keyboard; normal, approve without the tick, rapid duplicate approve, restart before export, export, resize/focus, restart/reopen, quarantine, cancellation with late-response guard, reject, real staging-collision apply failure and restart recovery','recovery_failure_ui':'observed real rename failure; candidate retained, then successful recovery','manual_usability':'NOT_RUN','native_sdk_execution':'NOT_RUN'})
            finally:journey.close_window()
    (root/'results.json').write_bytes(canonical(results));print(json.dumps({'families':len(results),'status':'PASS_OBSERVED_JOURNEY','manual_usability':'NOT_RUN'}))
if __name__=='__main__':main()
