"""Actual compiled-candidate integration; no installer/global/runtime removal."""
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
import urllib.request
import sys

# TEST-RUNNER NOTE (OUT/optimized): Windows-only compiled EXE suite. The private Windows build under
# implementation/ is gitignored; when it is absent the suite is skipped with FROZEN_BUILD_ABSENT (not a pass).
if sys.platform!='win32':raise unittest.SkipTest('Windows-only: compiled Foundry.exe, WinDLL/COMSPEC; not runnable on this Linux host')

ROOT=Path(__file__).resolve().parent.parent
BUILD=ROOT/'implementation/compiled-candidate-6.22.3/dist/Foundry'

def hashes(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}

class CompiledTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BUILD.is_dir():raise unittest.SkipTest('FROZEN_BUILD_ABSENT: '+BUILD.relative_to(ROOT).as_posix()+' is a private Windows build that is not in this checkout; build the approved EXE candidate to run this suite')
        cls.temporary=tempfile.TemporaryDirectory(prefix='compiled-QA-',dir=ROOT/'implementation')
        cls.root=Path(cls.temporary.name);cls.app=cls.root/'한글 공백 % literal EXE'
        shutil.copytree(BUILD,cls.app);cls.exe=cls.app/'Foundry.exe';cls.original=hashes(cls.app)
        cls.env=dict(os.environ,PATH='',PYTHONHOME=str(cls.root/'absent-python'),PYTHONPATH=str(cls.root/'poison'),TCL_LIBRARY=str(cls.root/'absent-tcl'),TK_LIBRARY=str(cls.root/'absent-tk'))
    @classmethod
    def tearDownClass(cls):
        assert hashes(cls.app)==cls.original, 'application bytes mutated by QA'
        cls.temporary.cleanup()
    def command(self,*args,env=None,input=None,code=0):
        p=subprocess.run([str(self.exe),*map(str,args)],env=self.env if env is None else env,cwd=self.root,input=input,text=True,encoding='utf-8',capture_output=True,timeout=40)
        self.assertEqual(p.returncode,code,p.stdout+'\n'+p.stderr)
        self.assertNotIn('Traceback',p.stderr)
        return json.loads(p.stdout)
    def data(self,name):return self.root/('외부 데이터 '+name)
    def test_bundled_runtime_without_python_path_and_read_only_check(self):
        data=self.data('check');r=self.command('--check','--data-dir',data)
        self.assertFalse(data.exists());self.assertEqual(r['python_executable'],str(self.exe))
        self.assertEqual(r['tk'],'8.6.12');self.assertEqual(len(r['embedded_source_witness']),15)
        self.assertEqual(r['cores']['loop']['status'],'unavailable');self.assertEqual(r['compiler']['status'],'unavailable')
        blob=self.exe.read_bytes();offset=struct.unpack_from('<I',blob,0x3c)[0]
        self.assertEqual(blob[offset:offset+4],b'PE\0\0');self.assertEqual(struct.unpack_from('<H',blob,offset+4)[0],0x14c)
        self.assertTrue((self.app/'_internal/licenses/CPython-3.11.4-LICENSE.txt').is_file())
        self.assertTrue((self.app/'_internal/licenses/Tcl-8.6.12-license.terms').is_file())
    def test_actual_tk_smoke_with_readonly_application(self):
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.GetFileAttributesW.argtypes=[wintypes.LPCWSTR];kernel.GetFileAttributesW.restype=wintypes.DWORD
        kernel.SetFileAttributesW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD];kernel.SetFileAttributesW.restype=wintypes.BOOL
        saved=[]
        try:
            for p in self.app.rglob('*'):
                if p.is_file():
                    attr=kernel.GetFileAttributesW(str(p));self.assertNotEqual(attr,0xffffffff)
                    self.assertTrue(kernel.SetFileAttributesW(str(p),attr|1));saved.append((p,attr))
            with self.assertRaises(PermissionError):(self.app/'README.md').write_bytes(b'forbidden')
            r=self.command('--smoke','--data-dir',self.data('Tk'))
            self.assertEqual(r['actual_tk_app'],'created_and_closed');self.assertEqual(r['data_write_check'],'PASS')
        finally:
            for p,attr in saved:self.assertTrue(kernel.SetFileAttributesW(str(p),attr))
    def test_frozen_real_shield_and_missing_loop_gate(self):
        r=self.command('--qa-self-test','--data-dir',self.data('no Node'))
        self.assertEqual(r['status'],'PASS');self.assertTrue(r['approval_simulation'])
        self.assertIn('missing_external_Loop_export_blocked',r['checks'])
        (ROOT/'implementation/evidence/frozen-qa-without-node.json').write_text(json.dumps(r,indent=2)+'\n',encoding='utf-8')
    def test_host_external_loop_full_fixture_flow(self):
        r=self.command('--qa-self-test','--data-dir',self.data('host Loop'),env=dict(os.environ))
        self.assertEqual(r['status'],'PASS');self.assertIn('declarative_preservation_export_PASS_external_Loop',r['checks'])
        (ROOT/'implementation/evidence/frozen-qa-host-loop.json').write_text(json.dumps(r,indent=2)+'\n',encoding='utf-8')
    def test_frozen_static_python_worker_and_role_whitelist(self):
        from tests.test_python_identity import python_blobs
        source=self.data('python snapshot');source.mkdir()
        for name,data in python_blobs().items():(source/name).write_bytes(data)
        before=hashes(source)
        r=self.command('--foundry-worker','python',input=json.dumps({'snapshot':str(source)}))
        self.assertFalse(r['source_imported_or_executed']);self.assertEqual(hashes(source),before)
        self.command('--foundry-worker','os',code=2)
    def test_invalid_manifest_is_blocked_without_traceback(self):
        path=self.app/'compiled-manifest.json';original=path.read_bytes();base=json.loads(original)
        try:
            for bad in ([],{k:v for k,v in base.items() if k!='version'},dict(base,version=1)):
                path.write_text(json.dumps(bad),encoding='utf-8')
                r=self.command('--check','--data-dir',self.data('invalid manifest'),code=2);self.assertEqual(r['status'],'BLOCKED')
            path.write_bytes(b' '* (512*1024+1));self.command('--check',code=2)
        finally:path.write_bytes(original)
        self.assertFalse(self.data('invalid manifest').exists())
    def test_package_tamper_and_rehashed_source_witness(self):
        manifest=self.app/'compiled-manifest.json';raw=manifest.read_bytes()
        source=self.app/'_internal/foundry/runtime.py';original=source.read_bytes()
        try:
            source.write_bytes(original+b'\nADDED_UNREVIEWED = True\n')
            self.command('--check',code=2)
            meta=json.loads(raw);key=source.relative_to(self.app).as_posix()
            meta['files'][key]={'bytes':source.stat().st_size,'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}
            manifest.write_text(json.dumps(meta),encoding='utf-8')
            r=self.command('--check',code=2);self.assertIn('embedded code/source witness mismatch',r['reason'])
        finally:source.write_bytes(original);manifest.write_bytes(raw)
        extra=self.app/'unexpected.txt'
        try:extra.write_bytes(b'unknown');self.command('--check',code=2)
        finally:extra.unlink()
    def test_cli_duplicate_equals_abbreviation_and_application_data_blocked(self):
        for duplicate in (['--store',str(self.app)],['--store='+str(self.app)],['--sto',str(self.app)],['--st='+str(self.app)]):
            self.command('--cli','--store',self.data('cli'),*duplicate,'jobs',code=2)
        self.command('--cli','--store',self.app,'jobs',code=2)
        self.assertFalse((self.app/'ledger.sqlite').exists());self.assertFalse(self.data('cli').exists())
        self.command('--cli','--store',self.data('CLI external'),'jobs')
    def test_noninteractive_cli_approval_cannot_claim_human_approval(self):
        store=self.data('approval store');source=self.app/'_internal/examples/source'
        job=self.command('--cli','--store',store,'import',source)['id']
        self.command('--cli','--store',store,'analyze',job)
        plan=self.command('--cli','--store',store,'propose',job)
        r=self.command('--cli','--store',store,'approve',plan['plan_id'],'--hash',plan['plan_hash'],input='APPROVE '+plan['plan_hash']+'\n',code=2)
        self.assertIn('interactive console',r['reason'])
    def test_actual_loopback_web_port_conflict_and_bundled_dll_paths(self):
        with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
        data=self.data('web')
        child=subprocess.Popen([str(self.exe),'--mode','web','--port',str(port),'--data-dir',str(data)],cwd=self.root,env=self.env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            deadline=time.monotonic()+20
            while True:
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/',timeout=1) as response:self.assertEqual(response.status,200)
                    break
                except OSError:
                    if child.poll() is not None or time.monotonic()>deadline:self.fail('owned EXE web child failed to start')
                    time.sleep(.1)
            r=self.command('--mode','web','--port',port,'--data-dir',self.data('conflict'),code=2)
            self.assertIn('port unavailable',r['reason']);self.assertFalse(self.data('conflict').exists())
            kernel=ctypes.WinDLL('kernel32',use_last_error=True);psapi=ctypes.WinDLL('psapi',use_last_error=True)
            kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
            kernel.CloseHandle.argtypes=[wintypes.HANDLE]
            psapi.EnumProcessModules.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.HMODULE),wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
            psapi.GetModuleFileNameExW.argtypes=[wintypes.HANDLE,wintypes.HMODULE,wintypes.LPWSTR,wintypes.DWORD]
            handle=kernel.OpenProcess(0x410,False,child.pid);self.assertTrue(handle)
            try:
                modules=(wintypes.HMODULE*512)();needed=wintypes.DWORD()
                self.assertTrue(psapi.EnumProcessModules(handle,modules,ctypes.sizeof(modules),ctypes.byref(needed)))
                paths=[]
                for module in modules[:needed.value//ctypes.sizeof(wintypes.HMODULE)]:
                    text=ctypes.create_unicode_buffer(32768);self.assertTrue(psapi.GetModuleFileNameExW(handle,module,text,len(text)));paths.append(text.value)
                runtime=[p for p in paths if Path(p).name.lower() in ('python311.dll','tcl86t.dll','tk86t.dll')]
                self.assertEqual(len(runtime),3,runtime)
                self.assertTrue(all(self.app in Path(p).parents for p in runtime),runtime)
                (ROOT/'implementation/evidence/frozen-runtime-loaded-dlls.json').write_text(json.dumps({'owned_child_only':True,'runtime_dlls':runtime,'python_removed_from_PATH':True,'clean_machine':False},indent=2)+'\n',encoding='utf-8')
            finally:kernel.CloseHandle(handle)
        finally:
            if child.poll() is None:child.terminate()
            child.wait(timeout=10)
    def test_data_write_failure_preserves_existing_marker(self):
        marker=self.data('file instead directory');marker.write_bytes(b'preserve')
        self.command('--smoke','--data-dir',marker,code=2);self.assertEqual(marker.read_bytes(),b'preserve')

if __name__=='__main__':unittest.main()
