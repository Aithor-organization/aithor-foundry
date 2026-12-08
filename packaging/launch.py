"""Existing-runtime development launcher; no installer, downloads or OS sandbox."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import sys
import tempfile

ROOT=Path(__file__).resolve().parent.parent

class PreflightError(ValueError):pass

def plain(path):
    path=Path(path).absolute()
    for entry in (path,*path.parents):
        if not entry.exists() and not entry.is_symlink():continue
        info=entry.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
            raise PreflightError('symlink/reparse path rejected')
    return path.resolve(strict=False)

def read(path):
    path=plain(path);info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>2*1024*1024:
        raise PreflightError('nonregular/hardlinked/oversized package file')
    data=path.read_bytes()
    if len(data)>2*1024*1024:raise PreflightError('oversized package file')
    return data

def relative(name):
    if not isinstance(name,str) or not name or len(name)>240 or any(c in name for c in '\\:*?<>|') or any(ord(c)<32 for c in name):raise PreflightError('unsafe manifest path')
    if any(p in ('','.','..') or p.endswith((' ','.')) for p in name.split('/')):raise PreflightError('unsafe manifest component')
    return name

def unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise PreflightError('duplicate manifest key')
        result[k]=v
    return result

def verify(root=ROOT):
    root=plain(root)
    raw=read(root/'portable-manifest.json')
    if len(raw)>512*1024:raise PreflightError('manifest budget exceeded')
    manifest=json.loads(raw,object_pairs_hook=unique)
    if not isinstance(manifest,dict) or manifest.get('schema')!='foundry-development-package/1' or not isinstance(manifest.get('files'),dict):raise PreflightError('invalid development manifest')
    if not isinstance(manifest.get('version'),str) or not 1<=len(manifest['version'])<=80:raise PreflightError('invalid manifest version')
    if not 1<=len(manifest['files'])<=2000:raise PreflightError('invalid manifest file count')
    for name,entry in manifest['files'].items():
        relative(name)
        if not isinstance(entry,dict) or set(entry)!={'bytes','sha256'} or type(entry['bytes']) is not int or not 0<=entry['bytes']<=2*1024*1024:
            raise PreflightError('invalid manifest file record')
        value=entry['sha256']
        if not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):raise PreflightError('invalid manifest digest')
    expected=manifest['files'];actual=set();total=0;count=0
    for folder,dirs,files in os.walk(root,followlinks=False):
        for name in dirs:plain(Path(folder)/name);count+=1
        for name in files:
            path=Path(folder)/name;key=path.relative_to(root).as_posix();count+=1
            if key=='portable-manifest.json':continue
            relative(key);data=read(path);total+=len(data);actual.add(key)
            if expected.get(key)!={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}:raise PreflightError('package bytes/inventory mismatch: '+key)
        if count>2000 or total>64*1024*1024:raise PreflightError('package inventory budget exceeded')
    if actual!=set(expected):raise PreflightError('package file inventory incomplete')
    for name in expected:relative(name)
    return manifest,hashlib.sha256(raw).hexdigest()

def data_path(value,root,release):
    target=plain(value or (Path(tempfile.gettempdir())/'AITHOR-Foundry-Development'/release[:16]))
    if target==root or root in target.parents or target in root.parents:raise PreflightError('data and application folders must be disjoint')
    return target

def initialize_data(target):
    # Never erase data or an older install. Actual write errors are fatal before UI.
    target.mkdir(parents=True,exist_ok=True);plain(target)
    with tempfile.TemporaryFile(dir=target) as probe:probe.write(b'foundry preflight');probe.flush()

def diagnose(manifest,release,data,mode,port):
    if sys.version_info<(3,12):raise PreflightError('existing Python 3.12+ is required (3.11 cannot deny thread starts); no automatic installation')
    try:
        import tkinter
    except ImportError as exc:raise PreflightError('existing Python with Tk is required') from exc
    try:tk_version=tkinter.Tcl().eval('info patchlevel')
    except tkinter.TclError as exc:raise PreflightError('existing Tcl/Tk is unusable') from exc
    from foundry import cores
    lock=json.loads(read(ROOT/'cores.lock.json'));core_status={}
    for name in ('shield','loop'):
        try:
            cores.check_pack(lock[name])
            if name=='loop' and not shutil.which('node'):raise PreflightError('existing Node unavailable')
            core_status[name]={'status':'pinned_bytes_available','version':lock[name]['version'],'execution':'not_run_by_diagnostics'}
        except (OSError,ValueError) as exc:core_status[name]={'status':'unavailable','reason':str(exc)}
    if mode=='web':
        if not 1<=port<=65535:raise PreflightError('port must be 1..65535')
        try:
            with socket.socket() as sock:
                if os.name=='nt':sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                sock.bind(('127.0.0.1',port))
        except OSError as exc:raise PreflightError('loopback port unavailable; choose --port with another free port') from exc
    return {'status':'READY_DEVELOPMENT_WITH_LIMITS','version':manifest['version'],
            'manifest_sha256':release,'manifest_authenticity':'checksums_only_not_signature',
            'python':sys.version.split()[0],'python_executable':sys.executable,'tk':tk_version,
            'data_directory':str(data),'data_retention':'temporary directory may be cleaned by OS; choose external --data-dir for durable user data',
            'data_write_check':'not_run_in_read_only_check','cores':core_status,'compiler':cores.compiler(),
            'limits':['development source package; existing Python/Tk required','Loop external checkout/Node required for successful export verification','fixed declarative runtime only; arbitrary Python/LangGraph unavailable','OS sandbox unavailable; not an installer'],
            'network':'no download/update/provider request; web binds loopback only if explicitly selected'}

def main(argv=None):
    parser=argparse.ArgumentParser(description='Foundry development preparation package; existing runtime only')
    parser.add_argument('--check',action='store_true',help='read-only package/environment diagnostics')
    parser.add_argument('--smoke',action='store_true',help='create and close actual Tk app for preparation QA')
    parser.add_argument('--mode',choices=('desktop','web'),default='desktop')
    parser.add_argument('--data-dir');parser.add_argument('--port',type=int,default=8765)
    args=parser.parse_args(argv)
    try:
        manifest,release=verify();root=plain(ROOT);data=data_path(args.data_dir,root,release)
        sys.path.insert(0,str(root))
        report=diagnose(manifest,release,data,args.mode,args.port)
        if args.check:print(json.dumps(report,ensure_ascii=True));return 0
        initialize_data(data)
        if args.mode=='desktop':
            import tkinter as tk
            from foundry.desktop import Desktop
            try:window=tk.Tk()
            except tk.TclError as exc:raise PreflightError('desktop display/Tk unavailable; run diagnostics first') from exc
            if args.smoke:window.withdraw()
            Desktop(window,data/'store');window.title('AITHOR Agent Foundry — 개발 준비판 / 기존 Python 필요')
            if args.smoke:
                window.update_idletasks();window.destroy();report['actual_tk_app']='created_and_closed';report['data_write_check']='PASS';print(json.dumps(report,ensure_ascii=True));return 0
            window.mainloop()
        else:
            if args.smoke:raise PreflightError('--smoke is supported for desktop only')
            from foundry.web import main as web_main
            sys.argv=['foundry.web','--store',str(data/'store'),'--port',str(args.port)];web_main()
        return 0
    except (OSError,ValueError,RuntimeError) as exc:
        print(json.dumps({'status':'BLOCKED','reason':str(exc),'recovery':'Original application and user data are preserved. Fix the indicated dependency/path/port; no automatic install or repair.'},ensure_ascii=True));return 2

if __name__=='__main__':raise SystemExit(main())
