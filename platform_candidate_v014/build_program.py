"""Separate first-party executable (Windows onedir EXE / macOS .app); existing EXE/core installations untouched."""
import argparse,hashlib,json,shutil,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'packaging'))
from release_guard import check_release_members
import supply_chain

# foundry/review: platform_candidate_v014.crewai_flow_profile imports foundry.review.crewai_adapter.
FOLDERS=('foundry','foundry/review','platform_candidate_v014','pure_profile_candidate_v012','projection_adapter_candidate_v013')
FONTS='platform_candidate_v014/fonts'
SHIELD='shield_core'  # AgentShield subset; `agent_shield` inside it is a top-level package
def font_pins(source):
    """[font files, licence texts], each name -> SHA-256, as pinned in the source tree's bundled_fonts.py.
    The file is read and executed here rather than imported, so no bytecode is written beside the sources."""
    path=source/'platform_candidate_v014/bundled_fonts.py';scope={'__file__':str(path),'__name__':'bundled_fonts'}
    exec(compile(path.read_bytes(),str(path),'exec',dont_inherit=True),scope)
    return [{name:pin[0] for name,pin in scope[key].items()} for key in ('FILES','LICENSES')]

def release_sources(source):
    # Pure collection of the copied first-party files; no lock or fixture-core may enter.
    members={}
    for folder in FOLDERS:
        for path in sorted((source/folder).glob('*')):
            if path.suffix in ('.py','.mjs','.html'):members[folder+'/'+path.name]=path
    # Reference data that facilities_profile pin-checks and engine.revision() hashes at every start.
    data='platform_candidate_v014/data/facilities-handoff'
    for path in sorted((source/data).glob('*')):
        if path.is_file():members[data+'/'+path.name]=path
    # Bundled UI fonts and their licence texts: exactly the pinned names, and only with the pinned bytes.
    for group in font_pins(source):
        for name,pin in sorted(group.items()):
            path=source/FONTS/name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=pin:raise RuntimeError('bundled font file missing or changed: '+name)
            members[FONTS+'/'+name]=path
    # The bundled AgentShield static compiler: exactly the pinned files, and only with the pinned bytes.
    lock=json.loads((source/SHIELD/'lock.json').read_bytes())
    if sorted(p.relative_to(source/SHIELD).as_posix() for p in (source/SHIELD).rglob('*.py'))!=sorted(lock['files']):raise RuntimeError('bundled AgentShield file inventory changed')
    for name,pin in sorted(lock['files'].items()):
        if hashlib.sha256((source/SHIELD/name).read_bytes()).hexdigest()!=pin:raise RuntimeError('bundled AgentShield file changed: '+name)
        members[SHIELD+'/'+name]=source/SHIELD/name
    for name in ('lock.json','LICENSE','NOTICE'):members[SHIELD+'/'+name]=source/SHIELD/name
    return check_release_members(members)

def runtime_licenses():
    """CPython and Tk license files of the building interpreter; a missing file stops the build."""
    cpython=[Path(sys.base_prefix)/'LICENSE.txt',Path(sys.base_prefix)/('lib/python%d.%d/LICENSE.txt'%sys.version_info[:2])]
    tk=[Path(sys.base_prefix)/'tcl/tk8.6/license.terms']
    if sys.platform=='darwin':
        import tkinter
        library=Path(tkinter.Tcl().eval('info library'))  # e.g. <tcl-tk>/lib/tcl9.1; Tcl only, no window
        tk+=[library.parent.parent/'license.terms']+sorted(library.parent.glob('tk*/license.terms'))
        tk+=sorted(library.parent.glob('tk*/demos/license.terms'))  # standalone builds (uv, GitHub runners) ship Tk's license only here
    found=[next((p for p in group if p.is_file()),None) for group in (cpython,tk)]
    if None in found:raise RuntimeError('runtime license file not found; refusing to build without it')
    return found

def built_executable(out):
    if sys.platform=='darwin':return out/'dist/FoundryDeliveryCandidate.app/Contents/MacOS/FoundryDeliveryCandidate'
    return out/'dist/FoundryDeliveryCandidate/FoundryDeliveryCandidate.exe'

def run_tool(command,timeout,what):
    result=subprocess.run(command,capture_output=True,text=True,timeout=timeout)
    if result.returncode:raise RuntimeError('%s failed (exit %d): %s'%(what,result.returncode,(result.stdout+result.stderr).strip()[-800:]))
    return result

def notarize(out,profile):
    """Submit the signed .app to Apple, staple the ticket, and require Gatekeeper acceptance.
    Credentials stay in the keychain profile (`xcrun notarytool store-credentials`); none are read here."""
    app=out/'dist/FoundryDeliveryCandidate.app';upload=out/'notarize-upload.zip'
    run_tool(['/usr/bin/codesign','--verify','--deep','--strict',str(app)],120,'codesign verify')
    run_tool(['/usr/bin/ditto','-c','-k','--keepParent',str(app),str(upload)],300,'upload zip')
    # notarytool --wait has its own limit; the process timeout sits just above it.
    submitted=json.loads(run_tool(['/usr/bin/xcrun','notarytool','submit',str(upload),'--keychain-profile',profile,'--wait','--timeout','30m','--output-format','json'],1900,'notarytool submit').stdout)
    upload.unlink()
    if submitted.get('status')!='Accepted':
        log=subprocess.run(['/usr/bin/xcrun','notarytool','log',submitted.get('id',''),'--keychain-profile',profile],capture_output=True,text=True,timeout=120)
        (out/'notary-log.json').write_text(log.stdout+log.stderr,encoding='utf-8')
        raise RuntimeError('notarization %s (id %s); see notary-log.json'%(submitted.get('status'),submitted.get('id')))
    run_tool(['/usr/bin/xcrun','stapler','staple',str(app)],300,'stapler staple')
    run_tool(['/usr/bin/xcrun','stapler','validate',str(app)],120,'stapler validate')
    assessed=run_tool(['/usr/sbin/spctl','--assess','--type','execute','-vv',str(app)],120,'Gatekeeper assessment');gatekeeper=assessed.stdout+assessed.stderr
    if 'source=Notarized Developer ID' not in gatekeeper:raise RuntimeError('Gatekeeper did not report a notarized Developer ID: '+gatekeeper.strip())
    # The distributable archive is made after stapling, so the ticket travels inside the .app.
    archive=out/('FoundryDeliveryCandidate-macos-%s.zip'%subprocess.run(['/usr/bin/uname','-m'],capture_output=True,text=True,timeout=10).stdout.strip())
    run_tool(['/usr/bin/ditto','-c','-k','--keepParent',str(app),str(archive)],300,'distribution zip')
    return {'notarized':True,'notary_submission_id':submitted['id'],'stapled':True,'gatekeeper':'accepted: Notarized Developer ID',
            'distribution_zip':archive.name,'distribution_zip_sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--codesign-identity',help='macOS only: Developer ID Application identity passed to PyInstaller; omitted = ad-hoc signature')
    parser.add_argument('--notary-profile',help='macOS only: notarytool keychain profile; submits, staples and Gatekeeper-checks the signed .app')
    parser.add_argument('--authenticode-sha1',help='Windows only: SHA-1 thumbprint of a code-signing certificate in the Windows store; omitted = unsigned')
    parser.add_argument('--timestamp-url',help='RFC 3161 timestamp server for --authenticode-sha1')
    parser.add_argument('--signtool',help='path to signtool.exe; default: PATH, then the newest Windows SDK copy')
    args=parser.parse_args()
    if args.codesign_identity and sys.platform!='darwin':parser.error('--codesign-identity is macOS only')
    if args.notary_profile and not args.codesign_identity:parser.error('--notary-profile requires --codesign-identity (Apple rejects ad-hoc signatures)')
    signing_error=supply_chain.check_signing_args(args.authenticode_sha1,args.timestamp_url)
    if signing_error:parser.error(signing_error)
    if args.signtool and not args.authenticode_sha1:parser.error('--signtool requires --authenticode-sha1')
    signtool=supply_chain.find_signtool(args.signtool) if args.authenticode_sha1 else None  # before the build, so a missing tool fails fast
    if args.codesign_identity and sys.platform!='darwin':parser.error('--codesign-identity is macOS only')
    if args.notary_profile and not args.codesign_identity:parser.error('--notary-profile requires --codesign-identity (Apple rejects ad-hoc signatures)')
    source=Path(args.source).absolute();out=Path(args.output).absolute();out.mkdir(exist_ok=False);stage=out/'resources';stage.mkdir()
    modules={};hashes={}  # module -> release file
    for name,path in release_sources(source).items():
        folder=name.rsplit('/',1)[0];package=folder.replace('/','.');(stage/folder).mkdir(parents=True,exist_ok=True);shutil.copyfile(path,stage/folder/path.name);hashes[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        if path.suffix=='.py':
            package=package[len(SHIELD)+1:] if folder.startswith(SHIELD+'/') else package
            modules[package if path.name=='__init__.py' else package+'.'+path.stem]=name
    license_dir=stage/'licenses';license_dir.mkdir();cpython_license,tk_license=runtime_licenses();shutil.copyfile(cpython_license,license_dir/'CPython-LICENSE.txt');shutil.copyfile(tk_license,license_dir/'Tk-license.terms');shutil.copyfile(source/'platform_candidate_v014/NOTICE_PROGRAM.txt',license_dir/'AITHOR-NOTICE.txt')
    for name in ('LICENSE','NOTICE'):shutil.copyfile(source/SHIELD/name,license_dir/('AgentShield-'+name+'.txt'))
    for name in font_pins(source)[1]:shutil.copyfile(source/FONTS/name,license_dir/name)  # SIL OFL 1.1 texts of the bundled fonts
    entry=stage/'delivery_entry.py'
    code='''import argparse,hashlib,json,sys,importlib.machinery,importlib.util,types
from pathlib import Path
EXPECTED = '''+repr(hashes)+'''
MODULES = '''+repr(modules)+'''
def normalized(code):
    return code.replace(co_filename='<first-party-candidate>',co_consts=tuple(normalized(c) if isinstance(c,types.CodeType) else c for c in code.co_consts))
def bundle_resources():
    """macOS .app keeps data in Contents/Resources behind Contents/Frameworks symlinks, which the
    product's no_link checks refuse. Return the real Resources directory, or None elsewhere."""
    if sys.platform!='darwin' or not getattr(sys,'frozen',False):return None
    resources=Path(sys._MEIPASS).parent/'Resources'
    if resources.is_symlink() or not (resources/'platform_candidate_v014').is_dir():raise ValueError('app bundle resources unavailable')
    return resources
def main():
    resources=bundle_resources()
    root=resources or Path(getattr(sys,'_MEIPASS',Path(__file__).absolute().parent))
    verified={}  # each pinned file is read once; later steps use these bytes, never the disk again
    for name,expected in EXPECTED.items():
        raw=(root/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('candidate source witness mismatch: '+name)
        verified[name]=raw
    sources={}
    for module,name in MODULES.items():
        spec=importlib.util.find_spec(module)
        if spec is None or not hasattr(spec.loader,'get_code'):raise ValueError('embedded module unavailable: '+module)
        loaded=spec.loader.get_code(module)
        expected=compile(verified[name],'<first-party-candidate>','exec',dont_inherit=True,optimize=0)
        # Code-object equality (bytecode, typed constants, names, line/exception tables, recursively). marshal bytes
        # are not canonical: equal code differs by string-interning reference flags (seen on CPython 3.14).
        if loaded is None or normalized(loaded)!=normalized(expected):raise ValueError('embedded code/source mismatch: '+module)
        sources[module]=name
    if resources is not None:
        # Run the verified bytes (code-equal to the embedded modules) with a real-path __file__ so the product
        # ROOT resolves without a symlink. No source re-read and no __pycache__ read or write.
        packages={m.split('.')[0] for m in MODULES}
        class VerifiedLoader:
            def create_module(self,spec):return None
            def exec_module(self,module):
                name=sources[module.__spec__.name]
                exec(compile(verified[name],str(resources/name),'exec',dont_inherit=True,optimize=0),module.__dict__)
        loader=VerifiedLoader()
        class ResourcesFirst:  # ahead of the frozen importer; unverified first-party names are refused
            @staticmethod
            def find_spec(name,path=None,target=None):
                if name.split('.')[0] not in packages:return None
                if name not in sources:raise ImportError('unverified first-party module: '+name)
                origin=resources/sources[name];package=origin.name=='__init__.py'
                spec=importlib.machinery.ModuleSpec(name,loader,origin=str(origin),is_package=package)
                spec.has_location=True
                if package:spec.submodule_search_locations=[str(origin.parent)]
                return spec
        for name in [n for n in sys.modules if n.split('.')[0] in packages]:del sys.modules[name]
        sys.dont_write_bytecode=True;sys.meta_path.insert(0,ResourcesFirst);importlib.invalidate_caches()
    parser=argparse.ArgumentParser(allow_abbrev=False);parser.add_argument('--check',action='store_true');parser.add_argument('--foundry-worker',choices=['shield']);parser.add_argument('--workspace');parser.add_argument('--qa-observer');args=parser.parse_args()
    if args.foundry_worker:  # the pinned static check, started by foundry.cores in its own process
        importlib.import_module('foundry.shield_worker');return 0
    if args.check:
        print(json.dumps({'status':'CHECKED','candidate':'FoundryDeliveryCandidate','source_files':len(EXPECTED),'external_cores':'AgentShield static compiler bundled; Loop and Compiler unavailable','native_sdk':'separate authored-fixture developer test only','os_sandbox':'NOT_RUN','clean_host':'NOT_RUN'}));return 0
    import tkinter as tk
    from tkinter import filedialog,messagebox
    from platform_candidate_v014.desktop import Desktop,bring_front
    window=tk.Tk()
    workspace=args.workspace
    if not workspace:
        window.withdraw();workspace=filedialog.askdirectory(title='Choose delivery workspace / 작업 공간 선택')
        if not workspace:window.destroy();return 0
        workspace=str(Path(workspace)/'FoundryDeliveryCandidate-workspace');window.deiconify()
    try:ui=Desktop(window,workspace);bring_front(window)
    except Exception as exc:
        import traceback  # also visible when launched from a terminal
        print(json.dumps({'status':'STARTUP_BLOCKED','reason':str(exc),'trace':traceback.format_exc(limit=-4)}),file=sys.stderr,flush=True)
        messagebox.showerror('Foundry startup blocked / 시작 차단',str(exc),parent=window);window.destroy();return 2
    if args.qa_observer:
        import ctypes
        observer=Path(args.qa_observer).absolute()
        if observer.parent!=Path(workspace).absolute():raise ValueError('read-only QA observer must be in the owned workspace')
        def observe():
            record={'pid':__import__('os').getpid(),'hwnd':window.winfo_id(),'status':ui.status.get(),'next':ui.next.get(),'job':ui.job,'busy':ui.busy,'text':ui.text.get('1.0','end'),'controls':{name:[w.winfo_rootx()+w.winfo_width()//2,w.winfo_rooty()+w.winfo_height()//2] for name,w in ui.widgets.items()}}
            record['focus']=next((name for name,w in ui.widgets.items() if w==window.focus_get()),None)
            record['entry_values']={name:w.get() for name,w in ui.widgets.items() if w.winfo_class()=='TEntry'}
            temporary=observer.with_suffix('.tmp')
            try:
                temporary.write_text(json.dumps(record,ensure_ascii=True),encoding='utf-8');temporary.replace(observer)
            except PermissionError:
                pass # Reader may briefly hold the Windows destination; retry next tick.
            window.after(60,observe)
        window.after(60,observe)
    window.mainloop();return 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as exc:print(json.dumps({'status':'BLOCKED','reason':str(exc)}));raise SystemExit(3)
'''
    entry.write_text(code,encoding='utf-8')
    window_mode=['--windowed','--osx-bundle-identifier','com.aithor.foundry.delivery-candidate'] if sys.platform=='darwin' else ['--console']
    if args.codesign_identity:window_mode+=['--codesign-identity',args.codesign_identity]
    command=[sys.executable,'-I','-m','PyInstaller','--noconfirm','--onedir',*window_mode,'--noupx','--name','FoundryDeliveryCandidate','--distpath',str(out/'dist'),'--workpath',str(out/'work'),'--specpath',str(out),'--paths',str(stage),'--paths',str(stage/SHIELD),'--add-data',str(stage)+':.']
    for module in modules:command+=['--hidden-import',module]
    command+=[str(entry)];result=subprocess.run(command,capture_output=True);(out/'build.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('candidate build failed')
    import PyInstaller
    executable=built_executable(out)
    signed=supply_chain.authenticode(executable,args.authenticode_sha1,args.timestamp_url,signtool,run_tool) if args.authenticode_sha1 else {}  # signing changes the bytes, so it precedes every hash
    receipt={'schema':'foundry-independent-program-build/1','exe_sha256':hashlib.sha256(executable.read_bytes()).hexdigest(),'source_hashes':hashes,'builder':'PyInstaller %s CPython %s %s'%(PyInstaller.__version__,sys.version.split()[0],sys.platform),
             'codesign':(args.codesign_identity or 'ad-hoc') if sys.platform=='darwin' else 'not applied','notarized':False,'existing_exe_replaced':False,'external_cores_bundled':['AgentShield static compiler'],'SDK_bundled':False,'clean_host':'NOT_RUN','os_sandbox':'NOT_RUN'}
    if args.notary_profile:receipt.update(notarize(out,args.notary_profile))
    receipt.update(signed)
    import datetime
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    document = supply_chain.sbom(executable, hashes, PyInstaller.__version__, supply_chain.runtime_versions(),
                                 supply_chain.build_environment(), stamp)
    receipt.update(supply_chain.write_sbom(out, document))
    (out/'BUILD_RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({'status':'BUILT','executable':str(executable),'sha256':receipt['exe_sha256']}))
if __name__=='__main__':main()
