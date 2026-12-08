"""Narrow bridge into the existing declarative contract; no new approval authority."""
import importlib.util,json,sys,time,uuid
from pathlib import Path

HERE=Path(__file__).absolute().parent
WORKSPACE=HERE.parent
PRODUCT=WORKSPACE/'exe_completion_v0112/build-candidate/resources'
PURE=WORKSPACE/'pure_profile_candidate_v012'
sys.path.insert(0,str(PRODUCT))
from foundry.product import Foundry
from foundry import revisions
from foundry.runtime import run,validate,PROFILE as DECLARATIVE
from foundry.safety import Blocked,canonical,digest,inventory,tree_digest,write_blobs,read_file,no_link,json_bytes

spec=importlib.util.spec_from_file_location('projection_pure_core',PURE/'profile.py')
pure=importlib.util.module_from_spec(spec);spec.loader.exec_module(pure)
spec=importlib.util.spec_from_file_location('projection_pure_io',PURE/'review.py')
pure_io=importlib.util.module_from_spec(spec);spec.loader.exec_module(pure_io)

def revision():
    return {'schema':'projection-bridge-revision/1','product':revisions.admit(),'adapter':digest(read_file(HERE/'adapter.py')),'pure_core':digest(read_file(PURE/'profile.py')),'pure_io':digest(read_file(PURE/'review.py'))}

def project(ir):
    if set(ir['fields'])!={'answer'}:raise Blocked('existing export contract supports one answer string only')
    def chain(expr):
        if expr[0]=='input':return []
        if expr[0] in ('upper','lower'):return chain(expr[1])+[{'op':expr[0],'value':''}]
        if expr[0]=='concat' and expr[1][0]=='literal':return chain(expr[2])+[{'op':'prefix','value':expr[1][1]}]
        raise Blocked('expression has no lossless existing declarative projection')
    steps=chain(ir['fields']['answer'])
    # Existing runtime requires at least one step; an empty prefix is its identity.
    if not steps:steps=[{'op':'prefix','value':''}]
    return validate({'profile':DECLARATIVE,'steps':steps,'policy':{'max_input_chars':10000,'blocked_tools':[],'approval_required':False}})

class ProjectionAdapter:
    def __init__(self,root):
        self.root=Path(root).absolute()
        no_link(self.root.parent)
        self.root.mkdir(exist_ok=False)
        for name in ('projections','reviews'): (self.root/name).mkdir()
        self.native=Foundry(self.root/'store')
        self.boot=revision();self.records={}

    def close(self):self.native.close()

    def prepare(self,baseline,candidate,fixtures,max_input_chars=1000):
        if revision()!=self.boot:raise Blocked('adapter/product revision changed; new reviewed session required')
        paths=[Path(p).absolute() for p in (baseline,candidate,fixtures)]
        if any(self.root==p or self.root in p.parents or p in self.root.parents for p in paths):raise Blocked('external source and isolated adapter work root must be disjoint')
        old=pure_io.read_regular(paths[0],pure.LIMITS['source_bytes']);new=pure_io.read_regular(paths[1],pure.LIMITS['source_bytes'])
        raw=pure_io.read_regular(paths[2],4*1024*1024);gold=pure_io.strict_json(raw)
        review=pure.compare(old,new,gold)
        if review['status']!='FIXTURE_EQUIVALENT':raise Blocked('pure fixture review does not authorize projection: '+review['status'])
        before=project(pure.lower(old)['ir']);after=project(pure.lower(new)['ir'])
        if before!=after:raise Blocked('existing remediation contract cannot change function steps; only policy wiring is admitted')
        if not 4<=len(gold)<=50:raise Blocked('fixture suite exceeds existing golden contract')
        if type(max_input_chars) is not int or not 1<=max_input_chars<=10000:raise Blocked('projection policy bound invalid')
        cases=[]
        for case in gold:
            if len(case['input']['input'])>max_input_chars:raise Blocked('fixture exceeds proposed bounded policy')
            actual=run(before,case['input']['input'])
            if {'answer':actual}!=case['expected']:raise Blocked('projection drops output semantics on fixture')
            cases.append({'input':case['input']['input'],'expected':actual})
        source=self.root/'projections'/uuid.uuid4().hex
        blobs={'agent.json':canonical(before),'golden.json':canonical(cases),'README.md':b'Isolated derived declarative projection only; original Python is outside this package.\n'}
        write_blobs(source,blobs)
        job=self.native.ingest(source)['id']
        self.native.analyze(job)
        proposal=self.native.propose(job,max_input_chars)
        ident=proposal['plan_id']
        receipt={'schema':'foundry-pure-projection-binding/1','plan_id':ident,'plan_hash':proposal['plan_hash'],'job':job,'projection_source_hash':tree_digest(blobs),'projection_candidate_hash':proposal['payload']['candidate_hash'],'revision':json.loads(json.dumps(self.boot)),'original_paths':[str(p) for p in paths],'original_hashes':[digest(x) for x in (old,new,raw)],'pure_review_sha256':digest(canonical(review)),'scope':'existing fixed_declarative_local_runtime_only; not general Python export','approval_authority':'existing native ledger only; this receipt is not an approval','production_apply':False}
        evidence={'baseline.py':old,'candidate.py':new,'fixtures.json':raw,'review.json':canonical(review),'binding.json':canonical(receipt)}
        write_blobs(self.root/'reviews'/ident,evidence)
        self.records[ident]={'receipt':json.loads(json.dumps(receipt)),'evidence_hash':tree_digest(evidence)}
        return {'proposal':proposal,'binding':receipt,'binding_sha256':digest(canonical(receipt)),'approval_granted':False,'pure_review_status':review['status']}

    def _record(self,ident):
        if ident not in self.records:raise Blocked('reviewed adapter session binding unavailable; no automatic admission after restart')
        record=self.records[ident];receipt=record['receipt']
        if revision()!=receipt['revision']:raise Blocked('adapter/product revision stale; re-review required')
        if tree_digest(inventory(self.root/'reviews'/ident))!=record['evidence_hash']:raise Blocked('projection evidence tampered')
        plan=self.native.plan(ident)
        if plan['hash']!=receipt['plan_hash'] or plan['job']!=receipt['job'] or plan['payload']['source_hash']!=receipt['projection_source_hash'] or plan['payload']['candidate_hash']!=receipt['projection_candidate_hash']:raise Blocked('native plan binding changed')
        for path,expected in zip(receipt['original_paths'],receipt['original_hashes']):
            if digest(pure_io.read_regular(path,4*1024*1024))!=expected:raise Blocked('original pure source/fixture changed; reviewed binding stale')
        return plan,receipt

    def apply(self,ident,fail_at=None):
        self._record(ident)
        return self.native.apply(ident,fail_at=fail_at)

    def _approved(self,ident):
        plan,receipt=self._record(ident)
        if not plan['approved'] or plan['expires']<time.time():raise Blocked('existing approval missing or expired')
        return plan,receipt

    def verify(self,ident):
        plan,receipt=self._approved(ident)
        result=self.native.verify(plan['job'])
        self._record(ident)
        return {'native_verification':result,'pure_review_sha256':receipt['pure_review_sha256'],'projection_only':True,'original_python_execution':False,'production_apply':False}

    def export(self,ident,destination):
        plan,receipt=self._approved(ident)
        result=self.native.export(plan['job'],destination)
        return {'native_export':result,'scope':receipt['scope'],'original_python_in_package':False,'approval_simulation':bool(plan['simulation']),'production_apply':False}

    def rollback(self,job):
        row=self.native.job(job)
        source=Path(row['source']).absolute()
        if self.root/'projections' not in source.parents:raise Blocked('rollback target is not an owned isolated projection')
        return self.native.rollback(job)
