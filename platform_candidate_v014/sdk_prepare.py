"""Developer-only preparation, never called by user workflow/agent packages.

Fixed official runtime + wheel-only SDK; no system installer, hooks or auth.

Windows: the official CPython embeddable runtime plus win_amd64 wheels (`--lock docs/AUTHORED_SDK_REQUIREMENTS.lock`).
Linux x86_64: the hash-locked venv that `sdk_delivery` checks for one `--target` (sdk_targets: LangGraph,
OpenAI Agents, PydanticAI, Google ADK on CPython 3.14; CrewAI on CPython 3.13 via `--python`), built from that target's
reviewed lock in a new folder (`pip-env/` installs only, `venv/` has no pip, `wheelhouse/` is kept for the
check) and then verified with the checker's own `sdk_delivery.environment()` before PREPARED is reported. pip comes from
the standard library's bundled ensurepip wheel, not from the system interpreter, so a system Python without pip works.
Any other platform is refused before anything is written or downloaded. Nothing here runs package or SDK code.
"""
import argparse,hashlib,json,os,platform,subprocess,sys,urllib.request,zipfile
from pathlib import Path

VERSION='3.13.16'
URL='https://www.python.org/ftp/python/3.13.16/python-3.13.16-embed-amd64.zip'
HASH='97dae5274cc54867065e8d5a3226e48c35017ed332a0fdb0e27d5b5821961297'
SDK='langgraph==1.2.14'
LINUX_LOCK=Path(__file__).absolute().with_name('sdk_linux_cp314.lock')  # the LangGraph target's lock (sdk_targets)
LINUX_SCHEMA='foundry-sdk-linux-install/1'
LINUX_STEP_TIMEOUT={'pip-env':180,'venv':180,'download':900,'install':600,'check':180}
PROXY_KEYS=('HTTPS_PROXY','https_proxy','HTTP_PROXY','http_proxy','NO_PROXY','no_proxy')

class Refused(ValueError):
    """Refused before the output folder or any download exists."""

def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--lock',required=sys.platform=='win32')
    parser.add_argument('--target',default='langgraph',help='Linux: SDK target from sdk_targets (langgraph, openai-agents, pydantic-ai, google-adk, crewai)')
    parser.add_argument('--python',default=sys.executable,help='Linux: CPython of the target series (crewai needs 3.13); default: this interpreter');args=parser.parse_args(argv)
    if sys.platform=='win32':return prepare_windows(args)
    if sys.platform.startswith('linux'):return prepare_linux(args)
    print(json.dumps({'status':'REJECTED','code':'SDK_PREPARE_PLATFORM_UNSUPPORTED: '+sys.platform,'written':False}));return 2

def prepare_windows(args):
    input_lock=Path(args.lock).absolute()
    if not input_lock.is_file():raise ValueError('reviewed exact dependency lock required')
    root=Path(args.output).absolute();root.mkdir(exist_ok=False)
    data=urllib.request.urlopen(URL,timeout=40).read(32*1024*1024)
    if hashlib.sha256(data).hexdigest()!=HASH:raise ValueError('official runtime hash mismatch; no extraction/execution')
    archive=root/'runtime.zip';archive.write_bytes(data);runtime=root/'runtime';runtime.mkdir()
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name=info.filename
            if '\\' in name or ':' in name or name.startswith('/') or '..' in name.split('/') or info.file_size>32*1024*1024:raise ValueError('runtime archive path/budget rejected')
        z.extractall(runtime)
    wheelhouse=root/'wheelhouse';wheelhouse.mkdir()
    env={k:v for k,v in os.environ.items() if k in ('SYSTEMROOT','WINDIR','TEMP','TMP','PATH')};env['PIP_CONFIG_FILE']='NUL'
    base=[sys.executable,'-I','-m','pip','--isolated','--disable-pip-version-check']
    download=base+['download','--no-input','--no-cache-dir','--index-url','https://pypi.org/simple','--only-binary=:all:','--platform','win_amd64','--python-version','313','--implementation','cp','--abi','cp313','--dest',str(wheelhouse),'--require-hashes','-r',str(input_lock)]
    r=subprocess.run(download,env=env,capture_output=True);(root/'download.log').write_bytes(r.stdout+r.stderr)
    if r.returncode:raise RuntimeError('official fixed SDK wheel download failed; see owned download.log')
    wheels=sorted(wheelhouse.glob('*.whl'));records=[]
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as z:
            names=[x for x in z.namelist() if x.endswith('.dist-info/METADATA')]
            if len(names)!=1:raise ValueError('wheel metadata identity missing')
            metadata=z.read(names[0]).decode();name=next(x[6:] for x in metadata.splitlines() if x.startswith('Name: '));version=next(x[9:] for x in metadata.splitlines() if x.startswith('Version: '))
            records.append({'name':name,'version':version,'file':wheel.name,'sha256':hashlib.sha256(wheel.read_bytes()).hexdigest()})
    lock=root/'requirements.lock';lock.write_text(''.join(x['name']+'=='+x['version']+' --hash=sha256:'+x['sha256']+'\n' for x in records),encoding='utf-8')
    install=base+['install','--no-input','--no-cache-dir','--no-index','--find-links',str(wheelhouse),'--only-binary=:all:','--platform','win_amd64','--python-version','313','--implementation','cp','--abi','cp313','--no-compile','--require-hashes','--target',str(root/'site-packages'),'-r',str(lock)]
    r=subprocess.run(install,env=env,capture_output=True);(root/'install.log').write_bytes(r.stdout+r.stderr)
    if r.returncode:raise RuntimeError('offline hash-locked target install failed')
    # Owned embeddable search paths only; do not enable ambient site/user packages.
    (runtime/'python313._pth').write_bytes(b'python313.zip\n.\n../site-packages\n')
    record={'schema':'foundry-sdk-test-install/1','runtime':VERSION,'runtime_url':URL,'runtime_sha256':HASH,'sdk_pin':SDK,'wheels':records,'system_install':False,'auth_changes':False,'os_sandbox':'NOT_RUN','source_hooks_executed':False,'target_source_executed':False}
    (root/'INSTALL_RECEIPT.json').write_text(json.dumps(record,indent=2),encoding='utf-8');print(json.dumps({'status':'PREPARED','wheels':len(records),'runtime':str(runtime/'python.exe'),'os_sandbox':'NOT_RUN'}))

def interpreter_identity(python):
    """(implementation, (major, minor), machine, realpath) of the interpreter that will build the environments."""
    if os.path.realpath(python)==os.path.realpath(sys.executable):
        return sys.implementation.name,sys.version_info[:2],platform.machine(),os.path.realpath(sys.executable)
    probe='import json,platform,sys;print(json.dumps([sys.implementation.name,list(sys.version_info[:2]),platform.machine(),sys.executable]))'
    try:r=subprocess.run([python,'-I','-c',probe],capture_output=True,timeout=30,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
    except (OSError,subprocess.TimeoutExpired) as exc:raise Refused('SDK_PREPARE_PYTHON_UNUSABLE: %s (%s)' % (python,type(exc).__name__)) from None
    if r.returncode:raise Refused('SDK_PREPARE_PYTHON_UNUSABLE: %s exit %d' % (python,r.returncode))
    name,version,machine,executable=json.loads(r.stdout)
    return name,tuple(version),machine,os.path.realpath(executable)

def linux_preconditions(output,lock,target='langgraph',python=None):
    """Everything checked before the output folder exists; returns (root, reviewed lock bytes, target spec, interpreter)."""
    from . import sdk_targets
    if target not in sdk_targets.TARGETS:raise Refused('SDK_PREPARE_TARGET_UNKNOWN: %s (known: %s)' % (target,', '.join(sdk_targets.TARGETS)))
    spec=sdk_targets.TARGETS[target];series=tuple(int(x) for x in spec['python'].split('.'))
    python=python or sys.executable;name,version,machine,executable=interpreter_identity(python)
    if name!='cpython' or version!=series:
        raise Refused('SDK_PREPARE_PYTHON_UNSUPPORTED: %s needs CPython %s (--python <python%s>); %s is %s %s' % (target,spec['python'],spec['python'],python,name,'.'.join(map(str,version))))
    if machine!='x86_64':raise Refused('SDK_PREPARE_MACHINE_UNSUPPORTED: the locks hold x86_64 wheels, not '+machine)
    reviewed_path=sdk_targets.lock_path(target);reviewed=reviewed_path.read_bytes()
    if lock is not None and Path(lock).absolute().read_bytes()!=reviewed:
        raise Refused('SDK_PREPARE_LOCK_NOT_REVIEWED: Linux preparation of %s uses only %s (docs/AUTHORED_SDK_REQUIREMENTS.lock is the Windows cp313 lock)' % (target,reviewed_path))
    root=Path(output).absolute()
    if os.path.lexists(root):raise Refused('SDK_PREPARE_OUTPUT_EXISTS: choose a new folder')
    if not root.parent.is_dir():raise Refused('SDK_PREPARE_OUTPUT_PARENT_MISSING')
    if not os.access(root.parent,os.W_OK|os.X_OK):
        raise Refused('SDK_PREPARE_OUTPUT_NOT_WRITABLE: %s (in an agent or OS sandbox, prepare outside it; the check itself can run inside)' % root.parent)
    return root,reviewed,dict(spec,name=target,lock_path=reviewed_path),executable

def step(root,name,command,env):
    """Run one preparation step with a timeout; its output is kept in the owned <name>.log."""
    try:r=subprocess.run(command,env=env,cwd=root,capture_output=True,timeout=LINUX_STEP_TIMEOUT[name])
    except subprocess.TimeoutExpired as exc:
        (root/(name+'.log')).write_bytes((exc.stdout or b'')+(exc.stderr or b''));raise RuntimeError('SDK_PREPARE_STEP_TIMEOUT: %s; see owned %s.log' % (name,name)) from None
    (root/(name+'.log')).write_bytes(r.stdout+r.stderr)
    if r.returncode:
        hint=' (needs HTTPS access to pypi.org; agent/OS sandboxes usually block it)' if name=='download' else ''
        raise RuntimeError('SDK_PREPARE_STEP_FAILED: %s exit %d; see owned %s.log%s' % (name,r.returncode,name,hint))

def prepare_linux(args):
    try:root,reviewed,spec,python=linux_preconditions(args.output,args.lock,args.target,args.python)
    except (Refused,OSError) as exc:
        print(json.dumps({'status':'REJECTED','code':str(exc),'written':False}));return 2
    from . import sdk_delivery  # imported on use; the Windows path needs nothing from the product
    root.mkdir();temp=root/'tmp';temp.mkdir()
    pip_env,venv,house=root/'pip-env',root/'venv',root/'wheelhouse'
    # No ambient configuration: pip runs --isolated with no cache; only proxy settings pass through.
    # PYTHONDONTWRITEBYTECODE: `pip --python <venv> check` re-runs pip under the venv interpreter, and pip's vendored rich imports
    # attrs from it when the lock has attrs; without it that import leaves __pycache__ files no wheel RECORD lists.
    env=dict({k:v for k,v in os.environ.items() if k in PROXY_KEYS},PATH='/usr/bin:/bin',LANG='C.UTF-8',HOME=str(temp),TMPDIR=str(temp),PYTHONDONTWRITEBYTECODE='1')
    pip=[str(pip_env/'bin'/'python'),'-I','-m','pip','--isolated','--disable-pip-version-check','--no-input','--no-cache-dir','--timeout','30']
    target=['--python',str(venv/'bin'/'python')]
    lock=str(spec['lock_path'])
    try:
        step(root,'pip-env',[python,'-I','-m','venv',str(pip_env)],env)
        step(root,'venv',[python,'-I','-m','venv','--without-pip',str(venv)],env)
        step(root,'download',pip+['download','--index-url','https://pypi.org/simple','--only-binary=:all:','--no-deps','--require-hashes','--dest',str(house),'-r',lock],env)
        step(root,'install',pip+target+['install','--no-index','--find-links',str(house),'--require-hashes','--only-binary=:all:','--no-deps','--no-compile','-r',lock],env)
        step(root,'check',pip+target+['check'],env)
        verified=sdk_delivery.environment(venv,reviewed,house,spec['name'])  # the same fail-closed verification the installed-SDK check performs
    except (RuntimeError,OSError,sdk_delivery.Blocked) as exc:
        print(json.dumps({'status':'PREPARATION_FAILED','code':str(exc),'folder':str(root),'kept':'owned folder and logs kept for inspection; nothing is retried or removed'}));return 3
    pin='%s==%s' % spec['pin']
    record={'schema':LINUX_SCHEMA,'sdk_target':spec['name'],'platform':'linux-x86_64','python':verified['python']['pyvenv_version'],'python_executable':python,'sdk_pin':pin,
            'lock':spec['lock_path'].name,'lock_sha256':hashlib.sha256(reviewed).hexdigest(),'venv':'venv','wheelhouse':'wheelhouse','installer_env':'pip-env (installs only; never used by checks)',
            'environment':verified,'pip_check':'run under the venv interpreter without bytecode; pip may import installed packages it vendors support for (attrs)','system_install':False,'auth_changes':False,'os_sandbox':'NOT_RUN','source_hooks_executed':False,'target_source_executed':False}
    with (root/'INSTALL_RECEIPT.json').open('x',encoding='utf-8') as handle:handle.write(json.dumps(record,indent=2))
    print(json.dumps({'status':'PREPARED','sdk_target':spec['name'],'sdk_pin':pin,'platform':'linux-x86_64','wheels':verified['wheels_verified_by_lock_hash'],'venv':str(venv),'wheelhouse':str(house),
                      'use':'FOUNDRY_SDK_VENV=%s FOUNDRY_SDK_WHEELHOUSE=%s' % (venv,house),'os_sandbox':'NOT_RUN'}))
    return 0

if __name__=='__main__':raise SystemExit(main())
