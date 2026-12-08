"""Black-box normal EXE UI. Observer reads labels/geometry only; no actions API."""
import argparse,ctypes,json,os,re,subprocess,time
from pathlib import Path
from .ui_acceptance import key,press,write,user
from .tests import fixtures
from .dependencies import inventory,tree_digest

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--exe',required=True);parser.add_argument('--output',required=True);args=parser.parse_args();root=Path(args.output).absolute();root.mkdir(exist_ok=False);source=fixtures(root);original=tree_digest(inventory(source));store=root/'workspace';store.mkdir();observer=store/'ui-observer.json'
    process=subprocess.Popen([str(Path(args.exe).absolute()),'--workspace',str(store),'--qa-observer',str(observer)],cwd=root,stdout=(root/'stdout.log').open('wb'),stderr=(root/'stderr.log').open('wb'))
    actions=[]
    def read():
        for _ in range(30):
            try:return json.loads(observer.read_bytes())
            except (FileNotFoundError,ValueError,PermissionError):time.sleep(.1)
        raise RuntimeError('EXE did not expose read-only UI observations')
    def click(name):
        for attempt in range(3):
            r=read();hwnd=user.GetAncestor(r['hwnd'],2);press(0x12);user.BringWindowToTop(hwnd);user.SetForegroundWindow(hwnd);time.sleep(.15);x,y=r['controls'][name];user.SetCursorPos(x,y);user.mouse_event(2,0,0,0,0);user.mouse_event(4,0,0,0,0);actions.append({'actual_click':name,'attempt':attempt+1});time.sleep(.2)
            if name not in r.get('entry_values',{}) or read().get('focus')==name:return
        raise AssertionError('actual entry focus not obtained: '+name)
    def enter(name,text):
        click(name);key(0x11);press(0x41);key(0x11,True);write(text);time.sleep(.15)
        assert read()['entry_values'][name]==text,'actual keyboard input did not reach entry'
    def settle(state=None):
        end=time.monotonic()+20
        while time.monotonic()<end:
            r=read()
            if not r['busy'] and (state is None or r['status'].startswith(state)):return r
            time.sleep(.1)
        raise AssertionError({'expected':state,'observed':read()['status']})
    try:
        r=read();user.MoveWindow(user.GetAncestor(r['hwnd'],2),10,10,min(1080,user.GetSystemMetrics(0)-30),min(890,user.GetSystemMetrics(1)-70),True);time.sleep(.4)
        enter('source',str(source));click('inspect');r=settle('REVIEW_REQUIRED');assert re.search(r'\nPlan hash: [a-f0-9]{64}\n',r['text'])
        click('confirm');click('approve');settle('READY_STATIC_EXPORT')
        enter('destination',str(root/'package'));click('export');settle();assert (root/'package/source/graph.py').exists()
        assert tree_digest(inventory(source))==original
        (root/'RESULT.json').write_text(json.dumps({'status':'PASS_NORMAL_EXE_UI_JOURNEY','actions':actions,'observer':'read-only actual displayed labels/geometry; no backend actions or stage injection','source_unchanged':True,'external_cores_bundled':False,'SDK_in_user_flow':'NOT_RUN','clean_host':'NOT_RUN','os_sandbox':'NOT_RUN'},indent=2),encoding='utf-8')
        key(0x12);press(0x73);key(0x12,True);process.wait(timeout=10);print(json.dumps({'status':'PASS_NORMAL_EXE_UI_JOURNEY','exit':process.returncode}))
    finally:
        if process.poll() is None:
            # Stop only this exact owned child, never other app/service processes.
            process.terminate();process.wait(timeout=10)
if __name__=='__main__':main()
