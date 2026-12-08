"""Private local delivery lab, not a generic package installer or user executor."""
import argparse,hashlib,json,os,shutil,subprocess
from pathlib import Path
from .sdk_fixture_runner import AFTER

def main():
    p=argparse.ArgumentParser();p.add_argument('--installation',required=True);p.add_argument('--package',required=True);p.add_argument('--output',required=True);a=p.parse_args();installation=Path(a.installation).absolute();package=Path(a.package).absolute();output=Path(a.output).absolute()
    if (package/'source/graph.py').read_bytes()!=AFTER.encode():raise ValueError('only exact owned authored A fixture package allowed')
    output.mkdir(exist_ok=False)
    for folder in ('runtime','site-packages'):shutil.copytree(installation/folder,output/folder)
    shutil.copytree(package,output/'delivery-source')
    shutil.copyfile(Path(__file__).with_name('sdk_fixture_runner.py'),output/'authored_fixture_runner.py');shutil.copyfile(installation/'INSTALL_RECEIPT.json',output/'INSTALL_RECEIPT.json');shutil.copyfile(installation/'requirements.lock',output/'requirements.lock')
    env={k:v for k,v in os.environ.items() if k in ('SYSTEMROOT','WINDIR')};env.update(TEMP=str(output),TMP=str(output),PATH=str(output/'runtime'))
    command=[str(output/'runtime/python.exe'),'-I','-B',str(output/'authored_fixture_runner.py'),'--source',str(output/'delivery-source/source/graph.py'),'--fixture','normal-after','--output',str(output/'NATIVE_AUTHORED_RECEIPT.json')]
    result=subprocess.run(command,cwd=output,env=env,capture_output=True,timeout=20);(output/'stdout.log').write_bytes(result.stdout);(output/'stderr.log').write_bytes(result.stderr)
    if result.returncode:raise RuntimeError('standalone authored A native sample failed')
    receipt={'status':'PASS_LOCAL_SEPARATE_DIRECTORY_AUTHORED_A','source_sha256':hashlib.sha256(AFTER.encode()).hexdigest(),'Foundry_GUI_required':False,'Studio_required':False,'developer_Seas_pi_required':False,'system_python_required':False,'sdk':'langgraph==1.2.14','runtime':'CPython 3.13.16 amd64 official embeddable','models':[],'tools':[],'clean_host':'NOT_RUN same host with a new package directory','os_sandbox':'NOT_RUN','generic_user_project_execution':'BLOCKED','distribution':'private local test candidate only; no third-party binaries uploaded to Git'}
    (output/'DELIVERY_LAB_RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps(receipt))
if __name__=='__main__':main()
