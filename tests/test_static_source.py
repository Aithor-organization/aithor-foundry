"""Core-independent checks for safe static source inspection."""
import json
import unittest
from foundry.python_profile import inspect
from foundry.safety import Blocked,canonical
from tests.test_python_identity import python_blobs

class StaticSourceTests(unittest.TestCase):
    def test_top_level_raise_is_never_executed(self):
        result=inspect(python_blobs())
        self.assertFalse(result['source_imported_or_executed'])
        self.assertEqual(result['entrypoint']['line'],2)
        self.assertEqual(result['execution_admission'],'blocked_no_OS_sandbox')
    def altered(self,key,value):
        blobs=python_blobs();manifest=json.loads(blobs['foundry-agent.json'])
        manifest[key]=value;blobs['foundry-agent.json']=canonical(manifest)
        return blobs
    def test_forged_approval_is_rejected(self):
        with self.assertRaises(Blocked):inspect(self.altered('approved',True))
    def test_dangling_graph_is_rejected(self):
        with self.assertRaises(Blocked):inspect(self.altered('edges',[['main','missing']]))
    def test_source_path_escape_is_rejected(self):
        with self.assertRaises(Blocked):inspect(self.altered('entrypoint',{'file':'../outside.py','symbol':'agent_main'}))

if __name__=='__main__':unittest.main()
