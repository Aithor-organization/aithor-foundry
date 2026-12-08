import ctypes
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import venv
import zipfile
import urllib.request
from unittest.mock import patch

ROOT=Path(__file__).resolve().parent.parent
def load(name,file):
    spec=importlib.util.spec_from_file_location(name,file);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
# TEST-RUNNER NOTE (OUT/optimized): Windows-only portable package (.cmd/COMSPEC). packaging/build_portable.py
# has never been committed; when it is absent the module is skipped with PACKAGING_BUILDER_ABSENT (not a pass).
if sys.platform!='win32':raise unittest.SkipTest('Windows-only: packaging/build_portable.py + COMSPEC .cmd launcher; launcher Popen is also out of scope')
if not (ROOT/'packaging/build_portable.py').is_file():raise unittest.SkipTest('PACKAGING_BUILDER_ABSENT: packaging/build_portable.py is not in this checkout; the portable package checks did not run')
builder=load('portable_builder',ROOT/'packaging/build_portable.py')

class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='packaging-qa-',dir=ROOT/'implementation')
        self.area=Path(self.temp.name).resolve();assert ROOT in self.area.parents
        self.package=self.area/'한글 준비판 공간';self.package.mkdir()
        archive=self.area/'candidate.zip';builder.build(archive)
        with zipfile.ZipFile(archive) as file:file.extractall(self.package) # locally authored explicit-file archive
        self.launch=load('portable_launcher',self.package/'packaging/launch.py')
    def tearDown(self):
        assert ROOT in self.area.parents
        self.temp.cleanup()
    def child(self,*args,env=None):
        return subprocess.run([sys.executable,'-I','-B',str(self.package/'packaging/launch.py'),*args],cwd=self.area,env=env,capture_output=True,text=True,encoding='utf-8',timeout=15,shell=False)
    def cmd(self,*args,env=None):
        # Raw Windows command line with the two documented cmd.exe quoting layers.
        command=subprocess.list2cmdline([os.environ['COMSPEC']])+' /d /s /c "'+subprocess.list2cmdline([str(self.package/'Foundry.cmd'),*args])+'"'
        return subprocess.run(command,cwd=self.area,env=env,capture_output=True,text=True,encoding='utf-8',timeout=15,shell=False)
    def test_actual_cmd_fresh_offline_venv_spaces_korean_and_hidden_tk(self):
        runtime=self.area/'새 런타임 공간';venv.EnvBuilder(with_pip=False).create(runtime)
        environment=dict(os.environ,FOUNDRY_PYTHON=str(runtime/'Scripts/python.exe'),FOUNDRY_NONINTERACTIVE='1',PATH='',PYTHONHOME='untrusted invalid location',PYTHONPATH=str(self.area/'poison'))
        before={p.relative_to(self.package).as_posix():p.read_bytes() for p in self.package.rglob('*') if p.is_file()}
        result=self.cmd('--smoke','--data-dir',str(self.area/'새 사용자 데이터'),env=environment)
        self.assertEqual(result.returncode,0,(result.stdout,result.stderr));report=json.loads(result.stdout)
        self.assertEqual(report['actual_tk_app'],'created_and_closed');self.assertEqual(report['cores']['loop']['status'],'unavailable')
        self.assertTrue((self.area/'새 사용자 데이터/store/ledger.sqlite').exists())
        after={p.relative_to(self.package).as_posix():p.read_bytes() for p in self.package.rglob('*') if p.is_file()};self.assertEqual(before,after)
    def test_read_only_check_does_not_create_data_and_outbound_network_denied_fixture(self):
        manifest,release=self.launch.verify(self.package);data=self.area/'not-created'
        with patch('socket.socket.connect',side_effect=AssertionError('offline network guard')),patch('socket.create_connection',side_effect=AssertionError('offline network guard')):
            result=self.child('--check','--data-dir',str(data))
            # Also inspect the actual in-process diagnostics with outbound connect denied.
            sys.path.insert(0,str(ROOT))
            try:self.launch.diagnose(manifest,release,data,'desktop',8765)
            finally:sys.path.remove(str(ROOT))
        self.assertEqual(result.returncode,0,result.stderr);self.assertFalse(data.exists())
    def test_actual_readonly_file_attributes_package_starts_without_writing_it(self):
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.GetFileAttributesW.argtypes=[ctypes.c_wchar_p];kernel.GetFileAttributesW.restype=ctypes.c_uint32
        kernel.SetFileAttributesW.argtypes=[ctypes.c_wchar_p,ctypes.c_uint32];kernel.SetFileAttributesW.restype=ctypes.c_int
        saved=[]
        try:
            for p in self.package.rglob('*'):
                if p.is_file():
                    attr=kernel.GetFileAttributesW(str(p));self.assertNotEqual(attr,0xffffffff)
                    self.assertTrue(kernel.SetFileAttributesW(str(p),attr|1));saved.append((p,attr))
            with self.assertRaises(PermissionError):(self.package/'README.md').write_text('forbidden fixture overwrite')
            result=self.child('--smoke','--data-dir',str(self.area/'readonly-app-data'))
            self.assertEqual(result.returncode,0,(result.stdout,result.stderr))
        finally:
            for p,attr in saved:self.assertTrue(kernel.SetFileAttributesW(str(p),attr))
    def test_manifest_tamper_and_unexpected_file_are_blocked_before_data_creation(self):
        runtime=self.package/'foundry/runtime.py';saved=runtime.read_bytes();runtime.write_bytes(saved+b'\n# tamper\n')
        result=self.child('--smoke','--data-dir',str(self.area/'untouched'))
        self.assertEqual(result.returncode,2);self.assertIn('mismatch',result.stdout);self.assertFalse((self.area/'untouched').exists())
        runtime.write_bytes(saved);(self.package/'unexpected.py').write_text('raise RuntimeError("never execute")')
        self.assertEqual(self.child('--check').returncode,2)
    def test_port_conflict_and_package_data_alias_are_actionable_without_mutation(self):
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1',0));occupied.listen();port=occupied.getsockname()[1]
            result=self.child('--check','--mode','web','--port',str(port))
        self.assertEqual(result.returncode,2);self.assertIn('port unavailable',result.stdout)
        alias=self.area/'alias';alias.mkdir()
        result=self.child('--smoke','--data-dir',str(alias/'..'/self.package.name/'data'))
        self.assertEqual(result.returncode,2);self.assertFalse((self.package/'data').exists())
    def test_missing_runtime_cmd_and_data_permission_failure_do_not_install_or_delete(self):
        environment=dict(os.environ,FOUNDRY_PYTHON='',PATH='',FOUNDRY_NONINTERACTIVE='1')
        result=self.cmd('--check',env=environment);self.assertEqual(result.returncode,2);self.assertIn('No automatic installation',result.stdout)
        marker=self.area/'existing-data';marker.mkdir();(marker/'preserved.txt').write_text('keep')
        with patch('tempfile.TemporaryFile',side_effect=PermissionError('read-only volume fixture')):
            with self.assertRaises(PermissionError):self.launch.initialize_data(marker)
        self.assertEqual((marker/'preserved.txt').read_text(),'keep')
    def test_invalid_manifest_shapes_provide_blocked_recovery_without_traceback(self):
        manifest=self.package/'portable-manifest.json';saved=manifest.read_bytes();base=json.loads(saved)
        for value in ([],None,1,{'schema':base['schema'],'files':base['files']},dict(base,version=[]),dict(base,files={'x':{'bytes':True,'sha256':'0'*64}})):
            manifest.write_text(json.dumps(value),encoding='utf-8');result=self.child('--smoke','--data-dir',str(self.area/'untouched'))
            self.assertEqual(result.returncode,2,(value,result.stdout,result.stderr));self.assertEqual(json.loads(result.stdout)['status'],'BLOCKED');self.assertNotIn('Traceback',result.stderr)
        manifest.write_bytes(saved);self.assertFalse((self.area/'untouched').exists())
    def test_diagnostics_wrapper_preserves_literal_percent_in_application_path(self):
        renamed=self.area/'앱 %FOUNDRY_UNEXPECTED% 공간';self.package.rename(renamed);self.package=renamed
        environment=dict(os.environ,FOUNDRY_PYTHON=sys.executable,FOUNDRY_NONINTERACTIVE='1',FOUNDRY_UNEXPECTED='WRONG_REEXPANSION')
        command=subprocess.list2cmdline([os.environ['COMSPEC']])+' /d /s /c Foundry-Diagnostics.cmd'
        result=subprocess.run(command,cwd=self.package,env=environment,capture_output=True,text=True,encoding='utf-8',timeout=15,shell=False)
        self.assertEqual(result.returncode,0,(result.stdout,result.stderr));self.assertIn('READY_DEVELOPMENT',result.stdout)
    def test_actual_loopback_web_launcher_starts_and_stops_only_its_child(self):
        with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
        data=self.area/'web data'
        process=subprocess.Popen([sys.executable,'-I','-B',str(self.package/'packaging/launch.py'),'--mode','web','--port',str(port),'--data-dir',str(data)],cwd=self.area,stdout=subprocess.PIPE,stderr=subprocess.PIPE,shell=False)
        try:
            ready=False
            for _ in range(60):
                if process.poll() is not None:break
                try:
                    with urllib.request.urlopen('http://127.0.0.1:'+str(port),timeout=.3) as response:
                        self.assertEqual(response.status,200);self.assertIn(b'Foundry',response.read());ready=True;break
                except OSError:time.sleep(.05)
            self.assertTrue(ready,'own loopback launcher startup failed')
            blocked=self.child('--mode','web','--port',str(port),'--data-dir',str(self.area/'conflicting unused data'))
            self.assertEqual(blocked.returncode,2);self.assertFalse((self.area/'conflicting unused data').exists())
        finally:
            process.terminate();process.communicate(timeout=5)
        self.assertIsNotNone(process.returncode);self.assertFalse((self.package/'store').exists())
