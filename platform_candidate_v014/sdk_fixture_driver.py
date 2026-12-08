"""Developer-only clean-directory SDK fixture tests, separately bounded child.

The interpreter comes from the installation sdk_prepare made for this host: on Windows its embeddable
`runtime/python.exe`; on Linux the receipt-bound `venv/bin/python`, verified again against the reviewed lock with
`sdk_delivery.environment()` before it starts. An installation for another platform, or one without its receipt, is
refused before the output folder is created or any interpreter starts.
"""
import argparse,json,os,subprocess,sys
from pathlib import Path
from .sdk_fixture_runner import REGISTRY

LINUX_ENV={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}

def interpreter(install):
    """(python, environment without the temp folders) for this host; ValueError before anything is written or started."""
    if sys.platform=='win32':
        python=install/'runtime/python.exe'
        if not python.is_file():raise ValueError('SDK_INSTALLATION_PLATFORM_MISMATCH: no Windows runtime/python.exe in '+str(install))
        env={k:v for k,v in os.environ.items() if k in ('SYSTEMROOT','WINDIR')};env['PATH']=str(install/'runtime')
        return python,env
    if not sys.platform.startswith('linux'):raise ValueError('SDK_FIXTURE_PLATFORM_UNSUPPORTED: '+sys.platform)
    from . import sdk_delivery,sdk_prepare  # imported on use; the Windows path needs nothing from the product
    from .dependencies import Blocked,digest,json_bytes,read_file
    try:receipt=json_bytes(read_file(install/'INSTALL_RECEIPT.json'))
    except (OSError,Blocked):raise ValueError('SDK_INSTALLATION_RECEIPT_MISSING: prepare one with python3.14 -m platform_candidate_v014.sdk_prepare --output <new folder>') from None
    if type(receipt) is not dict or receipt.get('schema')!=sdk_prepare.LINUX_SCHEMA:
        raise ValueError('SDK_INSTALLATION_PLATFORM_MISMATCH: %s is not a Linux installation (a Windows embeddable runtime cannot start here)' % install)
    if receipt.get('sdk_target','langgraph')!='langgraph':
        raise ValueError('SDK_INSTALLATION_TARGET_UNSUPPORTED: the authored fixtures are LangGraph graphs; %s was prepared for %s' % (install,receipt.get('sdk_target')))
    lock=read_file(sdk_delivery.LOCK)
    if receipt.get('lock_sha256')!=digest(lock):raise ValueError('SDK_INSTALLATION_LOCK_MISMATCH: prepared from another lock')
    try:sdk_delivery.environment(install/'venv',lock,install/'wheelhouse')
    except Blocked as exc:raise ValueError('SDK_INSTALLATION_NOT_VERIFIED: '+str(exc)) from None
    return install/'venv/bin/python',dict(LINUX_ENV)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--installation',required=True);parser.add_argument('--output',required=True);args=parser.parse_args();install=Path(args.installation).absolute();root=Path(args.output).absolute()
    python,env=interpreter(install);root.mkdir(exist_ok=False)
    env.update({'TEMP':str(root),'TMP':str(root)} if sys.platform=='win32' else {'HOME':str(root),'TMPDIR':str(root)})
    records=[]
    for name,raw in REGISTRY.items():
        source=root/(name+'.py');source.write_bytes(raw);output=root/(name+'.json')
        command=[str(python),'-I','-B',str(Path(__file__).with_name('sdk_fixture_runner.py')),'--source',str(source),'--fixture',name,'--output',str(output)]
        result=subprocess.run(command,env=env,cwd=root,capture_output=True,timeout=20);(root/(name+'.stdout')).write_bytes(result.stdout);(root/(name+'.stderr')).write_bytes(result.stderr)
        record={'fixture':name,'exit_code':result.returncode,'receipt_created':output.exists()};records.append(record)
        if result.returncode!=(2 if name=='function-loss' else 0):raise RuntimeError('authored SDK test failed: '+name)
    (root/'RESULTS.json').write_text(json.dumps(records,indent=2),encoding='utf-8');print(json.dumps({'fixtures':len(records),'expected_results_observed':True,'scope':'authored fixed SDK fixtures only','os_sandbox':'NOT_RUN','clean_host':'NOT_RUN'}))
if __name__=='__main__':main()
