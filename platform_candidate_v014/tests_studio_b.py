"""Authored closed JSON inputs; optional actual reviewed consumer core only."""
import copy,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from . import studio_b as b
from .engine import Engine
from .dependencies import canonical,inventory,tree_digest,Blocked,cores

def fixtures(root,expression=None):
    expression=expression or {'op':'concat','args':[{'op':'literal','value':'OK:'},{'op':'path','path':'input.input'}]}
    definition={'version':1,'inputs':[{'name':'input','type':'string','required':True}],'steps':[{'id':'transform','kind':'compute','title':'transform','dependsOn':[],'config':{'expression':expression}}],'outputStep':'transform'}
    source=root/'json-input';source.mkdir()
    for name,value in {'definition.json':definition,'agent.json':{'profile':b.PROFILE,'version':'1.0.0'},'fixtures.json':b.required_cases(definition)}.items():(source/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    return source

class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.source=fixtures(self.root);self.original=tree_digest(inventory(self.source));self.engine=Engine(self.root/'work')
        self.shield=patch.object(cores,'shield',return_value=cores.unavailable('Shield','B boundary unit suite; actual consumer DSL is tested separately'));self.shield.start()
        self.loop=patch.object(cores,'loop',return_value=cores.unavailable('Loop','B boundary unit suite'));self.loop.start()
    def tearDown(self):self.engine.close();self.assertEqual(tree_digest(inventory(self.source)),self.original);self.shield.stop();self.loop.stop();self.temp.cleanup()
    def reviewed(self):return self.engine.prepare(self.source)
    def ready(self):
        r=self.reviewed();self.engine.approve(r['id'],'APPROVE '+r['plan_hash'],self.engine.review(r['id'])['token']);self.engine.apply(r['id']);self.engine.verify(r['id']);return r
    def test_installed_sdk_check_is_refused_for_closed_json_B(self):
        r=self.reviewed()
        with self.engine.db:self.engine.db.execute('UPDATE jobs SET export_path=? WHERE id=?',(str(self.root/'b-out'),r['id'])) # injected-state double: a real B export needs the reviewed consumer core
        for call in (lambda:self.engine.run_sdk_check(r['id'],self.root/'v',self.root/'w'),lambda:self.engine.link_sdk_check(r['id'],self.root)):
            with self.assertRaisesRegex(Blocked,'SDK_CHECK_A_PACKAGE_ONLY'):call()
    def test_closed_json_review_before_mode_selection(self):
        r=self.reviewed();self.assertEqual(r['payload']['impact']['behavior_changes'],[]);self.assertIn('new length guard',r['payload']['impact']['unsupported']);self.assertFalse(self.engine.approvals)
    def test_no_core_fails_without_fake_pass(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaisesRegex(Blocked,'CORE_UNAVAILABLE'):b.conformance(b.detect(inventory(self.source))['definition'],b.detect(inventory(self.source))['cases'])
    def test_unsupported_operations_and_ambient_paths(self):
        definition=b.detect(inventory(self.source))['definition']
        for expression in [{'op':'upper','args':[]},{'op':'lower','args':[]},{'op':'count','args':[]},{'op':'path','path':'evidence.secret'},{'op':'literal','value':17}]:
            altered=copy.deepcopy(definition);altered['steps'][0]['config']['expression']=expression
            with self.assertRaises(Blocked):b.validate(altered)
    def test_python_or_approval_fields_never_admitted(self):
        blobs=inventory(self.source)
        for name,raw in [('graph.py',b'raise RuntimeError("must not execute")'),('approved.json',b'true')]:
            with self.assertRaises(Blocked):b.detect(dict(blobs,**{name:raw}))
    def test_duplicate_json_key_and_forged_fixture_rejected(self):
        blobs=inventory(self.source)
        with self.assertRaises(Blocked):b.detect(dict(blobs,**{'agent.json':b'{"profile":"x","profile":"y"}'}))
        with self.assertRaises(Blocked):b.detect(dict(blobs,**{'fixtures.json':b'[]'}))
    def test_no_new_length_guard(self):
        d=b.detect(inventory(self.source))['definition'];self.assertEqual(b.run(d,{'input':'x'*1001}),{'value':'OK:'+'x'*1001})
    def test_pin_change_blocks_without_execution(self):
        directory=self.root/'fake-core';directory.mkdir()
        for name in b.PINS:(directory/name).write_text('raise RuntimeError("must not execute")')
        with patch.dict(os.environ,{'FOUNDRY_STUDIO_B_CORE_DIRECTORY':str(directory)}):
            with self.assertRaisesRegex(Blocked,'CORE_PIN_CHANGED'):b.core()
    def test_rejection_does_not_allow_candidate(self):
        r=self.reviewed();self.engine.reject(r['id'])
        with self.assertRaises(Blocked):self.engine.apply(r['id'])
        self.assertFalse((self.engine.folder(r['id'])/'candidate').exists())
    @unittest.skipUnless(os.environ.get('FOUNDRY_STUDIO_B_CORE_DIRECTORY'),'actual core integration not installed')
    def test_real_core_and_package_recheck(self):
        r=self.ready();out=self.root/'B';result=self.engine.export(r['id'],out,'B');self.assertEqual(result['mode'],'B');self.assertEqual(b.verify_package(inventory(out))['status'],'PASS_PINNED_CONSUMER_CORE_FIXTURES')
        self.assertFalse(json.loads((out/'mapping.json').read_bytes())['approval_transferred'])
        with self.assertRaises(Blocked):self.engine.export(r['id'],self.root/'duplicate','B')
    @unittest.skipUnless(os.environ.get('FOUNDRY_STUDIO_B_CORE_DIRECTORY'),'actual core integration not installed')
    def test_restart_never_inherits_B_approval(self):
        r=self.ready();self.engine.close();self.engine=Engine(self.root/'work')
        with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):self.engine.export(r['id'],self.root/'B','B')
    @unittest.skipUnless(os.environ.get('FOUNDRY_STUDIO_B_CORE_DIRECTORY'),'actual core integration not installed')
    def test_tampered_package_file_and_evidence_block(self):
        r=self.ready();out=self.root/'B';self.engine.export(r['id'],out,'B');blobs=inventory(out)
        for name in ('mapping.json','receipt.json','evidence/verification.json'):
            modified=dict(blobs);modified[name]=b'{}'
            with self.assertRaises(Blocked):b.verify_package(modified)
    @unittest.skipUnless(os.environ.get('FOUNDRY_STUDIO_B_CORE_DIRECTORY'),'actual core integration not installed')
    def test_rejection_loss_oracle_blocks(self):
        d=b.detect(inventory(self.source));cases=copy.deepcopy(d['cases']);cases[7]['error']='fake'
        with self.assertRaisesRegex(Blocked,'SEMANTIC_OR_REJECTION_LOSS'):b.conformance(d['definition'],cases)
    @unittest.skipUnless(os.environ.get('FOUNDRY_STUDIO_B_CORE_DIRECTORY'),'actual core integration not installed')
    def test_rehashed_mapping_and_forged_approval_rejected(self):
        r=self.ready();out=self.root/'B';self.engine.export(r['id'],out,'B');blobs=inventory(out)
        for name,field,value in [('mapping.json','edges',[]),('receipt.json','approved',True)]:
            modified=dict(blobs);record=json.loads(modified[name]);record[field]=value;modified[name]=b.canonical(record)
            envelope=json.loads(modified['manifest.json']);envelope['manifest']['files'][name]={'sha256':b.digest(modified[name]),'bytes':len(modified[name])};envelope['sha256']=b.digest(b.canonical(envelope['manifest']));modified['manifest.json']=b.canonical(envelope)
            with self.assertRaises(Blocked):b.verify_package(modified)
    @unittest.skipUnless(os.environ.get('FOUNDRY_STUDIO_B_CORE_DIRECTORY'),'actual core integration not installed')
    def test_literal_path_concat_core_variants(self):
        for expression in ({'op':'literal','value':'한글😀'}, {'op':'path','path':'input.input'}, {'op':'concat','args':[{'op':'path','path':'input.input'},{'op':'literal','value':'e\u0301'}]}):
            d=copy.deepcopy(b.detect(inventory(self.source))['definition']);d['steps'][0]['config']['expression']=expression;self.assertEqual(b.conformance(d,b.required_cases(d))['status'],'PASS_PINNED_CONSUMER_CORE_FIXTURES')

if __name__=='__main__':unittest.main()
