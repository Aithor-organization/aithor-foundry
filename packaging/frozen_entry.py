"""Unsigned one-folder candidate; fixed roles only, no arbitrary source execution."""
import argparse
import hashlib
import importlib.util
import json
import marshal
import os
from pathlib import Path
import sys
import types

sys.dont_write_bytecode = True
for stream in (sys.stdout,sys.stderr):
    if stream is not None and hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')

APP = Path(sys.executable).resolve().parent
RESOURCES = Path(getattr(sys, '_MEIPASS', Path(__file__).parent))

def normalize(code):
    return code.replace(co_filename='<reviewed-source>', co_consts=tuple(normalize(c) if isinstance(c, types.CodeType) else c for c in code.co_consts))

def preflight():
    import launch
    app = launch.plain(APP)
    raw = launch.read(app/'compiled-manifest.json')
    if len(raw)>512*1024:raise ValueError('manifest byte budget exceeded')
    manifest = json.loads(raw, object_pairs_hook=launch.unique)
    if not isinstance(manifest, dict) or manifest.get('schema')!='foundry-compiled-candidate/1' or not isinstance(manifest.get('files'),dict):
        raise ValueError('invalid compiled manifest')
    if not isinstance(manifest.get('version'),str) or not 1<=len(manifest['version'])<=80:raise ValueError('invalid compiled version')
    expected=manifest['files']
    if not 1<=len(expected)<=3000:raise ValueError('manifest file budget exceeded')
    actual=set();total=0;count=0
    for folder,dirs,files in os.walk(app,followlinks=False):
        for name in dirs:launch.plain(Path(folder)/name);count+=1
        for name in files:
            path=launch.plain(Path(folder)/name);key=path.relative_to(app).as_posix();count+=1
            if key=='compiled-manifest.json':continue
            launch.relative(key);info=path.stat()
            if not path.is_file() or info.st_nlink!=1 or info.st_size>50*1024*1024:raise ValueError('unsafe compiled file')
            total+=info.st_size;actual.add(key)
            entry=expected.get(key)
            if not isinstance(entry,dict) or set(entry)!={'bytes','sha256'} or type(entry['bytes']) is not int or entry!={'bytes':info.st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}:
                raise ValueError('compiled inventory/bytes mismatch: '+key)
        if count>3000 or total>200*1024*1024:raise ValueError('compiled package budget exceeded')
    if actual!=set(expected):raise ValueError('compiled inventory incomplete')
    # Compare embedded PYZ code to included source, not merely source-to-source hashes.
    witnessed=[]
    for source in sorted((RESOURCES/'foundry').glob('*.py')):
        name='foundry' if source.name=='__init__.py' else 'foundry.'+source.stem
        spec=importlib.util.find_spec(name)
        if spec is None or not hasattr(spec.loader,'get_code'):raise ValueError('embedded module unavailable: '+name)
        embedded=spec.loader.get_code(name)
        reviewed=compile(source.read_bytes(),'<reviewed-source>','exec',dont_inherit=True,optimize=0)
        if embedded is None or marshal.dumps(normalize(embedded))!=marshal.dumps(normalize(reviewed)):
            raise ValueError('embedded code/source witness mismatch: '+name)
        witnessed.append(name)
    if len(witnessed)<15:raise ValueError('source witness incomplete')
    launch.ROOT=RESOURCES
    return launch,manifest,hashlib.sha256(raw).hexdigest(),witnessed

def main():
    try:
        launch,manifest,release,witness=preflight()
        if len(sys.argv)>1 and sys.argv[1]=='--foundry-worker':
            from foundry.workers import ROLES
            if len(sys.argv)!=3 or sys.argv[2] not in ROLES:raise ValueError('unsupported worker role')
            # Two immutable trusted worker modules; never a caller-selected module.
            import runpy
            runpy.run_module(ROLES[sys.argv[2]],run_name='__main__');return 0
        if len(sys.argv)>1 and sys.argv[1]=='--cli':
            if len(sys.argv)<5 or sys.argv[2]!='--store':raise ValueError('CLI requires explicit external --store path')
            store=launch.data_path(sys.argv[3],APP,release)
            if any(arg.startswith('-') and arg not in ('--max-input-chars','--hash') for arg in sys.argv[4:]):
                raise ValueError('CLI duplicate/abbreviated store or unsupported option rejected')
            from foundry.cli import main as cli
            sys.argv=[sys.argv[0],'--store',str(store),*sys.argv[4:]];return cli()
        p=argparse.ArgumentParser(description='Foundry unsigned 32-bit one-folder development candidate')
        p.add_argument('--check',action='store_true');p.add_argument('--smoke',action='store_true')
        p.add_argument('--qa-self-test',action='store_true',help='safe embedded fixtures; approvals explicitly simulated')
        p.add_argument('--data-dir');p.add_argument('--mode',choices=('desktop','web'),default='desktop');p.add_argument('--port',type=int,default=8765)
        a=p.parse_args()
        data=launch.data_path(a.data_dir,APP,release)
        report=launch.diagnose(manifest,release,data,a.mode,a.port)
        report.update(version='0.6-compiled-candidate',runtime='bundled CPython 3.11.4/Tk; win32',embedded_source_witness=witness,
                      limits=['unsigned development candidate; not system installer','Loop external pinned checkout/Node required for successful export verification','Compiler unavailable; fixed declarative profile only','OS sandbox unavailable; checksums are not signatures'])
        if a.check:print(json.dumps(report,ensure_ascii=True));return 0
        launch.initialize_data(data)
        if a.qa_self_test:
            from frozen_qa import run
            print(json.dumps(run(data,RESOURCES),ensure_ascii=True));return 0
        if a.mode=='web':
            if a.smoke:raise ValueError('desktop-only smoke')
            from foundry.web import main as web
            sys.argv=[sys.argv[0],'--store',str(data/'store'),'--port',str(a.port)];web();return 0
        import tkinter as tk
        from foundry.desktop import Desktop
        root=tk.Tk()
        if a.smoke:root.withdraw()
        Desktop(root,data/'store');root.title('AITHOR Agent Foundry — 개발 EXE 후보 / 32-bit')
        if a.smoke:
            root.update_idletasks();root.destroy();report['actual_tk_app']='created_and_closed';report['data_write_check']='PASS';print(json.dumps(report,ensure_ascii=True));return 0
        root.mainloop();return 0
    except (OSError,ValueError,RuntimeError,AssertionError) as exc:
        print(json.dumps({'status':'BLOCKED','reason':str(exc),'recovery':'Preserve source/user data; re-extract sealed candidate to a new folder. No automatic install or repair.'},ensure_ascii=True));return 2

if __name__=='__main__':raise SystemExit(main())
