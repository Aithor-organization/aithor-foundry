"""Fixed safe self-test only. Approval simulations never represent human approval."""
from pathlib import Path
from foundry.product import Foundry
from foundry.safety import Blocked, inventory, tree_digest

def run(data, resources):
    data=Path(data);source=resources/'examples/source'
    before=tree_digest(inventory(source));checks=[]
    f=Foundry(data/'qa-store')
    try:
        job=f.ingest(source)['id'];analysis=f.analyze(job)
        assert analysis['shield']['status']=='observed', analysis['shield']
        checks.append('real_frozen_shield_worker')
        plan=f.propose(job)
        try:f.apply(plan['plan_id'])
        except Blocked:checks.append('unapproved_apply_blocked')
        else:raise AssertionError('unapproved apply allowed')
        try:f.approve(plan['plan_id'],'0'*64,'APPROVE '+'0'*64,actor='frozen_QA',simulation=True)
        except Blocked:checks.append('wrong_approval_blocked')
        else:raise AssertionError('wrong approval allowed')
        f.approve(plan['plan_id'],plan['plan_hash'],'APPROVE '+plan['plan_hash'],actor='frozen_QA',simulation=True)
        f.apply(plan['plan_id'])
        try:f.apply(plan['plan_id'])
        except Blocked:checks.append('duplicate_apply_blocked')
        else:raise AssertionError('duplicate apply allowed')
        report=f.verify(job)
        assert report['shield']['status']=='observed',report['shield']
        assert report['compiler']['status']=='unavailable'
        destination=data/'qa-export'
        if report['loop']['status']=='observed':
            assert report['status']=='PASS',report
            f.export(job,destination);checks.append('declarative_preservation_export_PASS_external_Loop')
        else:
            assert report['status']=='FAIL'
            try:f.export(job,destination)
            except Blocked:checks.append('missing_external_Loop_export_blocked')
            else:raise AssertionError('missing Loop export allowed')
        assert tree_digest(inventory(source))==before
        checks.append('original_fixture_bytes_preserved')
        # Fixed loss fixture must fail and rollback must preserve it.
        loss=resources/'examples/source-function-loss';loss_before=tree_digest(inventory(loss))
        loss_job=f.ingest(loss)['id'];f.analyze(loss_job);loss_plan=f.propose(loss_job)
        f.approve(loss_plan['plan_id'],loss_plan['plan_hash'],'APPROVE '+loss_plan['plan_hash'],actor='frozen_QA',simulation=True)
        f.apply(loss_plan['plan_id']);loss_report=f.verify(loss_job)
        assert loss_report['status']=='FAIL'
        f.rollback(loss_job)
        assert tree_digest(inventory(loss))==loss_before
        checks.append('function_loss_blocked_and_candidate_quarantined')
        return {'status':'PASS','approval_simulation':True,'human_presence_verified':False,'os_sandbox':'unavailable',
                'checks':checks,'verification':report,'data_directory':str(data)}
    finally:f.close()
