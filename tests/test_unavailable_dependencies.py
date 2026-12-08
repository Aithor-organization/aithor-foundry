"""Actual missing-installation paths: never mock a successful backend."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from foundry import cores
from foundry.safety import Blocked,canonical

ROOT=Path(__file__).resolve().parent.parent

class UnavailableDependencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def unavailable(self,result):
        self.assertEqual(result['status'],'unavailable')
        self.assertEqual(result['error_code'],'DEPENDENCY_UNAVAILABLE')
        self.assertIn('docs/LOCAL_SETUP.md',result['guidance'])
        self.assertFalse(result['approval_granted']);self.assertFalse(result['production_apply'])
    def test_shield_missing_lock_does_not_spawn(self):
        with patch.object(cores,'ROOT',self.root),patch.object(cores,'process') as spawn:
            self.unavailable(cores.shield(self.root));spawn.assert_not_called()
    def test_loop_missing_lock_does_not_spawn(self):
        with patch.object(cores,'ROOT',self.root),patch.object(cores,'process') as spawn:
            self.unavailable(cores.loop(1,1));spawn.assert_not_called()
    def test_missing_core_pack_is_not_observed(self):
        (self.root/'cores.lock.json').write_bytes(canonical({'shield':{'path':'absent','version':'fixture','extensions':['.py'],'files':{'engine.py':'0'*64}}}))
        with patch.object(cores,'ROOT',self.root),patch.object(cores,'process') as spawn:
            self.unavailable(cores.shield(self.root));spawn.assert_not_called()
    def test_changed_pin_remains_blocked(self):
        pack=self.root/'pack';pack.mkdir();(pack/'engine.py').write_text('raise RuntimeError("never execute")',encoding='utf-8')
        (self.root/'cores.lock.json').write_bytes(canonical({'shield':{'path':'pack','version':'fixture','extensions':['.py'],'files':{'engine.py':'0'*64}}}))
        with patch.object(cores,'ROOT',self.root),patch.object(cores,'process') as spawn:
            self.unavailable(cores.shield(self.root));spawn.assert_not_called()
    def fresh_checkout(self):
        clone=self.root/'checkout';clone.mkdir()
        for folder in ('foundry',):
            shutil.copytree(ROOT/folder,clone/folder,ignore=shutil.ignore_patterns('__pycache__','*.pyc','adapter-pin.json','interface','evidence'))
        self.assertFalse((clone/'cores.lock.json').exists());return clone
    def cli(self,module,*args):
        clone=self.fresh_checkout()
        r=subprocess.run([sys.executable,'-B','-m',module,*map(str,args)],cwd=clone,capture_output=True,encoding='utf-8',timeout=15,shell=False)
        self.assertEqual(r.returncode,2,r.stderr);self.assertFalse(r.stderr.strip(),r.stderr)
        result=json.loads(r.stdout);self.assertEqual(result['status'],'BLOCKED')
        self.assertEqual(result['error_code'],'DEPENDENCY_UNAVAILABLE');self.assertIn('LOCAL_SETUP',result['guidance'])
        self.assertFalse(result['approval_granted']);self.assertFalse(result['production_apply'])
        return result
    def test_fresh_legacy_cli_no_config_is_structured_before_store_creation(self):
        store=self.root/'store';self.cli('foundry.cli','--store',store,'jobs');self.assertFalse(store.exists())

if __name__=='__main__':unittest.main()
