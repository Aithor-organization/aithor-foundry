import difflib
import json
import os
import sys
import sqlite3
import subprocess
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from . import cores
from . import python_profile
from . import revisions, exchange
from .identity import process_identity, process_alive
from .workers import command as worker_command
from .runtime import validate, run
from .safety import (Blocked, canonical, digest, inventory, tree_digest, write_blobs,
                     json_bytes, read_file, no_link, relative, blob_manifest)

class Foundry:
    """Local coordinator. Ledger is a trusted operator boundary, not OS isolation."""
    def __init__(self, store):
        revisions.admit()
        self.store = Path(store).absolute()
        existing = self.store
        while not existing.exists(): existing = existing.parent
        no_link(existing)
        self.store=self.store.resolve(strict=False)
        self.store.mkdir(parents=True, exist_ok=True)
        no_link(self.store)
        dbpath = self.store/'ledger.sqlite'
        if dbpath.exists(): no_link(dbpath)
        self.db = sqlite3.connect(dbpath, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,source TEXT,source_hash TEXT,state TEXT,analysis_hash TEXT,verify_hash TEXT);
          CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,job TEXT UNIQUE,payload BLOB,hash TEXT,expires REAL,approved INTEGER DEFAULT 0,actor TEXT,simulation INTEGER DEFAULT 0);
          CREATE TABLE IF NOT EXISTS operations(job TEXT PRIMARY KEY,plan TEXT,status TEXT);
          CREATE TABLE IF NOT EXISTS verification_runs(id TEXT PRIMARY KEY,job TEXT,status TEXT,report_hash TEXT,started REAL,error TEXT);
          CREATE TABLE IF NOT EXISTS verification_leases(job TEXT PRIMARY KEY,owner_pid INTEGER);
          CREATE TABLE IF NOT EXISTS lineage(child TEXT PRIMARY KEY,parent TEXT,reason TEXT);
          CREATE TABLE IF NOT EXISTS imported_packages(job TEXT PRIMARY KEY,package_hash TEXT);
          CREATE TABLE IF NOT EXISTS candidate_leases(job TEXT PRIMARY KEY,owner_pid INTEGER,kind TEXT);
          CREATE TABLE IF NOT EXISTS export_attempts(id TEXT PRIMARY KEY,job TEXT,destination TEXT,status TEXT,error TEXT);
        ''')
        self.db.commit()
        for lease in self.db.execute('SELECT * FROM candidate_leases').fetchall():
            if not process_alive(lease['owner_pid']):
                with self.db:
                    removed=self.db.execute('DELETE FROM candidate_leases WHERE job=? AND owner_pid=? AND kind=?',(lease['job'],lease['owner_pid'],lease['kind']))
                    if removed.rowcount==1:
                        state='EXPORT_FAILED' if lease['kind']=='export' else 'FAILED_RECOVERY_REQUIRED'
                        self.db.execute('UPDATE jobs SET state=? WHERE id=?',(state,lease['job']))
                        self.db.execute("UPDATE export_attempts SET status='INTERRUPTED',error='process ended during export' WHERE job=? AND status='STARTED'",(lease['job'],))
        self.db.commit()
        for lease in self.db.execute('SELECT * FROM verification_leases').fetchall():
            if not process_alive(lease['owner_pid']):
                with self.db:
                    removed=self.db.execute('DELETE FROM verification_leases WHERE job=? AND owner_pid=?',(lease['job'],lease['owner_pid']))
                    if removed.rowcount==1:
                        self.db.execute("UPDATE verification_runs SET status='ERROR',error='interrupted verification' WHERE job=? AND status='RUNNING'",(lease['job'],))
                        self.db.execute("UPDATE jobs SET state='VERIFICATION_ERROR' WHERE id=?",(lease['job'],))
        self.db.commit()
        columns={r[1] for r in self.db.execute('PRAGMA table_info(plans)')}
        if 'identity' not in columns:self.db.execute('ALTER TABLE plans ADD COLUMN identity TEXT')
        operation_columns={r[1] for r in self.db.execute('PRAGMA table_info(operations)')}
        if 'owner_pid' not in operation_columns:self.db.execute('ALTER TABLE operations ADD COLUMN owner_pid INTEGER')
        import_columns={r[1] for r in self.db.execute('PRAGMA table_info(imported_packages)')}
        if 'package_path' not in import_columns:self.db.execute('ALTER TABLE imported_packages ADD COLUMN package_path TEXT')
        self.db.execute('CREATE TABLE IF NOT EXISTS owner_binding(principal TEXT PRIMARY KEY)')
        self.db.execute('CREATE UNIQUE INDEX IF NOT EXISTS single_owner ON owner_binding((1))')
        self.db.commit()
        # Never pretend an interrupted APPLYING operation completed or rerun it.
        for row in self.db.execute("SELECT jobs.id,operations.owner_pid FROM jobs LEFT JOIN operations ON jobs.id=operations.job WHERE jobs.state='APPLYING'").fetchall():
            if row['owner_pid'] is None or not process_alive(row['owner_pid']):
                with self.db:
                    changed=self.db.execute("UPDATE jobs SET state='FAILED_RECOVERY_REQUIRED' WHERE id=? AND state='APPLYING' AND ((? IS NULL AND NOT EXISTS (SELECT 1 FROM operations WHERE job=?)) OR EXISTS (SELECT 1 FROM operations WHERE job=? AND owner_pid IS ?))",(row['id'],row['owner_pid'],row['id'],row['id'],row['owner_pid']))
                    if changed.rowcount==1:self.db.execute("UPDATE operations SET status='FAILED_RECOVERY_REQUIRED' WHERE job=? AND owner_pid IS ?",(row['id'],row['owner_pid']))
        self.db.commit()

    def close(self): self.db.close()

    @contextmanager
    def candidate_operation(self,job,kind,allowed):
        self.job(job)
        try:
            with self.db:
                self.db.execute('INSERT INTO candidate_leases VALUES(?,?,?)',(job,os.getpid(),kind))
                placeholders=','.join('?' for _ in allowed)
                changed=self.db.execute('UPDATE jobs SET state=? WHERE id=? AND state IN ('+placeholders+') AND NOT EXISTS (SELECT 1 FROM verification_leases WHERE job=?)',
                                        (kind.upper()+'ING',job,*allowed,job))
                if changed.rowcount!=1:raise Blocked(kind+' state conflict or verification in progress')
        except sqlite3.IntegrityError as exc:raise Blocked('candidate operation already in progress') from exc
        try:
            yield
        except Exception:
            with self.db:
                self.db.execute('UPDATE jobs SET state=? WHERE id=?',('EXPORT_FAILED' if kind=='export' else 'FAILED_RECOVERY_REQUIRED',job))
                if kind=='export':self.db.execute("UPDATE export_attempts SET status='ERROR',error='export interrupted; inspect partial output, no automatic overwrite' WHERE job=? AND status='STARTED'",(job,))
                self.db.execute('DELETE FROM candidate_leases WHERE job=?',(job,))
            raise
        else:
            with self.db:self.db.execute('DELETE FROM candidate_leases WHERE job=?',(job,))

    def list_jobs(self):
        return [dict(r) for r in self.db.execute('SELECT id,state,source FROM jobs ORDER BY rowid DESC LIMIT 100')]

    def inspect(self,job):
        row=self.job(job);plans=self.db.execute('SELECT id FROM plans WHERE job=?',(job,)).fetchone()
        plan=self.plan(plans['id']) if plans else None
        current_hash=None;issue=None
        try:
            path=self.folder(job)/'candidate'
            if path.exists():current_hash=tree_digest(inventory(path))
        except (Blocked,OSError) as exc:issue=str(exc)
        expected=plan['payload']['candidate_hash'] if plan else None
        report=None
        try:
            if row['verify_hash']:report=self.artifact(job,'verification.json',row['verify_hash'])
        except (Blocked,OSError) as exc:issue=str(exc)
        fresh=bool(report and report.get('execution_binding')==revisions.admit() and report['subject_hash']==current_hash and current_hash==expected and not issue)
        return {'job':row,'plan':plan,'candidate_revision':current_hash,'approved_preview_revision':expected,
                'verification':report,'verification_fresh':fresh,'issue':issue,
                'history':[dict(r) for r in self.db.execute('SELECT * FROM verification_runs WHERE job=? ORDER BY started',(job,))],
                'exports':[dict(r) for r in self.db.execute('SELECT * FROM export_attempts WHERE job=? ORDER BY rowid',(job,))],
                'can_export':row['state']=='READY_PROFILE_EXPORT' and fresh and report['status']=='PASS',
                'can_reverify':row['state'] in ('APPLIED','VERIFICATION_FAILED','VERIFICATION_ERROR','EXPORT_FAILED','READY_PROFILE_EXPORT') and current_hash==expected and current_hash is not None,
                'can_rollback':row['state'] in ('APPLIED','VERIFICATION_FAILED','VERIFICATION_ERROR','EXPORT_FAILED','FAILED','FAILED_RECOVERY_REQUIRED','READY_PROFILE_EXPORT')}

    def retry(self,job,max_input_chars=None):
        row=self.job(job)
        if row['state'] not in ('VERIFICATION_FAILED','VERIFICATION_ERROR','FAILED','FAILED_RECOVERY_REQUIRED','ROLLED_BACK'):
            raise Blocked('fresh-review retry requires failed/quarantined candidate')
        baseline=self.baseline(job);before=self.profile(baseline)
        if max_input_chars is not None and (type(max_input_chars) is not int or not 1<=max_input_chars<=before['policy']['max_input_chars']):raise Blocked('invalid retry policy bound')
        if tree_digest(inventory(Path(row['source'])))!=row['source_hash']:raise Blocked('original changed; import as a separate review')
        if row['state']!='ROLLED_BACK':self.rollback(job)
        child=self.ingest(row['source'])['id']
        imported=self.db.execute('SELECT package_hash,package_path FROM imported_packages WHERE job=?',(job,)).fetchone()
        if imported:self.db.execute('INSERT INTO imported_packages(job,package_hash,package_path) VALUES(?,?,?)',(child,imported['package_hash'],imported['package_path']))
        self.db.execute('INSERT INTO lineage VALUES(?,?,?)',(child,job,'explicit_fresh_review_no_approval_inheritance'));self.db.commit()
        self.analyze(child);proposal=self.propose(child,max_input_chars)
        return {'job':child,'parent':job,'proposal':proposal,'approval_inherited':False}

    def import_package(self,source):
        source=no_link(Path(source).absolute())
        if not source.is_dir():raise Blocked('package import requires a folder')
        blobs=inventory(source);contract=exchange.inspect(blobs)
        job=self.ingest(source/'source')['id']
        try:
            if self.job(job)['source_hash']!=tree_digest(contract['source']):raise Blocked('imported snapshot differs from validated package projection')
            write_blobs(self.folder(job)/'imported-package',blobs)
            if tree_digest(inventory(source))!=contract['package_hash']:raise Blocked('package changed during import')
            self.db.execute('INSERT INTO imported_packages(job,package_hash,package_path) VALUES(?,?,?)',(job,contract['package_hash'],str(source)));self.db.commit()
        except Exception:
            self.db.execute("UPDATE jobs SET state='IMPORT_FAILED' WHERE id=?",(job,));self.db.commit();raise
        return {'job':self.job(job),'contract':{k:v for k,v in contract.items() if k!='source'}}

    def job(self, job):
        if not isinstance(job, str) or len(job) != 32 or any(c not in '0123456789abcdef' for c in job):
            raise Blocked('invalid job ID')
        row = self.db.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone()
        if not row: raise Blocked('job not found')
        return dict(row)

    def folder(self, job):
        self.job(job)
        return no_link(self.store/job)

    def ingest(self, source):
        source = no_link(Path(source).absolute())
        if source == self.store or source in self.store.parents or self.store in source.parents:
            raise Blocked('input and trusted store must be disjoint')
        blobs = inventory(source)
        ident = uuid.uuid4().hex
        work = self.store/ident
        work.mkdir()
        try:
            write_blobs(work/'snapshot', blobs)
            if tree_digest(inventory(source)) != tree_digest(blobs):
                raise Blocked('source changed during snapshot')
            (work/'inventory.json').write_bytes(canonical(blob_manifest(blobs)))
            self.db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?)',
                            (ident,str(source),tree_digest(blobs),'INGESTED',None,None))
            self.db.commit()
        except Exception:
            # Preserve failed staged bytes for diagnosis; never modify the source.
            (work/'FAILED.txt').write_text('snapshot failed; never applied',encoding='utf-8')
            raise
        return self.job(ident)

    def baseline(self, job):
        row = self.job(job)
        blobs = inventory(self.folder(job)/'snapshot')
        if tree_digest(blobs) != row['source_hash']:
            raise Blocked('protected snapshot tampered')
        return blobs

    def profile(self, blobs):
        if 'agent.json' not in blobs: raise Blocked('unsupported profile; analysis only')
        return validate(json_bytes(blobs['agent.json']))

    def analyze(self, job):
        row = self.job(job)
        if row['state'] != 'INGESTED': raise Blocked('analysis state conflict')
        blobs = self.baseline(job)
        source_map=None;profile_error=None
        try:
            if 'foundry-agent.json' in blobs:
                if 'agent.json' in blobs:raise Blocked('ambiguous execution profiles')
                source_map=cores.process(worker_command('python'),{'snapshot':str(self.folder(job)/'snapshot')})
                support='python_manifest_static_only'
            else:
                self.profile(blobs)
                support = 'declarative_supported'
        except (Blocked,OSError,ValueError,subprocess.TimeoutExpired) as exc:
            support = 'opaque_analysis_only'
            profile_error=str(exc)
        report = {'schema':'foundry-analysis/1','subject_hash':row['source_hash'],
                  'support':support,'shield':cores.shield(self.folder(job)/'snapshot'),
                  'compiler':cores.compiler(), 'sandbox':{'status':'unavailable','arbitrary_source_execution':False},
                  'source_code_executed':False,'source_map':source_map,'profile_error':profile_error}
        data = canonical(report)
        (self.folder(job)/'analysis.json').write_bytes(data)
        self.db.execute('UPDATE jobs SET state=?,analysis_hash=? WHERE id=?',('ANALYZED',digest(data),job))
        self.db.commit()
        return report

    def artifact(self, job, name, expected):
        if not expected: raise Blocked('required evidence missing')
        data = read_file(self.folder(job)/name)
        if digest(data) != expected: raise Blocked('evidence artifact tampered')
        return json_bytes(data)

    def propose(self, job, max_input_chars=None):
        row = self.job(job)
        if row['state'] != 'ANALYZED': raise Blocked('proposal state conflict')
        self.artifact(job,'analysis.json',row['analysis_hash'])
        blobs = self.baseline(job)
        before = self.profile(blobs)
        if max_input_chars is None:max_input_chars=min(1000,before['policy']['max_input_chars'])
        if type(max_input_chars) is not int or not 1<=max_input_chars<=before['policy']['max_input_chars']:
            raise Blocked('policy input limit must be bounded by original')
        after = json.loads(json.dumps(before))
        after['policy']['approval_required'] = True
        after['policy']['max_input_chars'] = min(max_input_chars, after['policy']['max_input_chars'])
        after['policy']['blocked_tools'] = sorted(set(after['policy']['blocked_tools']) | {'external.write'})
        validate(after)
        preview = dict(blobs, **{'agent.json':canonical(after)})
        payload = {'schema':'foundry-remediation/1','job':job,'source_hash':row['source_hash'],
                   'execution_binding':revisions.admit(),
                   'allowed_paths':['agent.json'],'allowed_actions':['bounded_policy_wiring'],
                   'before':before,'after':after,'candidate_hash':tree_digest(preview),
                   'tests':['golden_preservation','explicit_and_unknown_tool_denial','input_budget'],
                   'effects':['local_candidate_only'],'rollback':'quarantine candidate; original untouched',
                   'diff':''.join(difflib.unified_diff(json.dumps(before,indent=2).splitlines(True),
                                                    json.dumps(after,indent=2).splitlines(True),
                                                    fromfile='before/agent.json',tofile='after/agent.json'))}
        data = canonical(payload); ident = uuid.uuid4().hex
        self.db.execute('INSERT INTO plans(id,job,payload,hash,expires) VALUES(?,?,?,?,?)',
                        (ident,job,data,digest(data),time.time()+1800))
        self.db.execute('UPDATE jobs SET state=? WHERE id=?',('APPROVAL_PENDING',job))
        self.db.commit()
        return {'plan_id':ident,'plan_hash':digest(data),'approval':'pending','payload':payload}

    def plan(self, ident):
        row = self.db.execute('SELECT * FROM plans WHERE id=?',(ident,)).fetchone()
        if not row: raise Blocked('plan not found')
        row = dict(row)
        if digest(row['payload']) != row['hash']: raise Blocked('trusted plan corruption')
        row['payload'] = json_bytes(row['payload'])
        return row

    def approve(self, ident, expected_hash, confirmation, actor='local_operator', simulation=False, channel='web'):
        p = self.plan(ident)
        if self.job(p['job'])['state'] != 'APPROVAL_PENDING' or p['approved']:
            raise Blocked('approval state conflict/replay')
        if expected_hash != p['hash'] or confirmation != 'APPROVE '+p['hash']:
            raise Blocked('exact review confirmation required')
        if p['expires'] < time.time(): raise Blocked('approval expired')
        identity=None
        if not simulation:
            if channel not in ('cli','native_desktop'):raise Blocked('authenticated OS approval requires native desktop or interactive CLI; browser review is not authenticated')
            identity=process_identity()
            if not identity.get('authenticated_process_principal'):raise Blocked('OS principal not authenticated')
            owner=self.db.execute('SELECT principal FROM owner_binding').fetchone()
            if owner and owner[0]!=identity['subject_fingerprint']:raise Blocked('trusted store owner identity mismatch')
            self.db.execute('INSERT OR IGNORE INTO owner_binding VALUES(?)',(identity['subject_fingerprint'],))
            if self.db.execute('SELECT principal FROM owner_binding').fetchone()[0]!=identity['subject_fingerprint']:
                self.db.rollback();raise Blocked('concurrent trusted store owner identity mismatch')
            identity['channel']=channel
            actor='os_process:'+identity['subject_fingerprint']
        changed=self.db.execute('''UPDATE plans SET approved=1,actor=?,simulation=?,identity=?
            WHERE id=? AND approved=0 AND expires>=? AND EXISTS
            (SELECT 1 FROM jobs WHERE jobs.id=plans.job AND jobs.state='APPROVAL_PENDING')''',
            (actor,int(simulation),json.dumps(identity),ident,time.time()))
        if changed.rowcount!=1:
            self.db.rollback();raise Blocked('concurrent approval replay/state conflict')
        self.db.commit()
        return {'approved':True,'plan_hash':p['hash'],'authority':'local_operator_ledger',
                'simulated_human_confirmation':simulation,'os_authenticated_process_identity':bool(identity),
                'human_presence_verified':False,'identity':identity}

    def apply(self, ident, fail_at=None):
        p = self.plan(ident); job=p['job']; row=self.job(job)
        if row['state'] != 'APPROVAL_PENDING' or not p['approved'] or p['expires'] < time.time():
            raise Blocked('approval missing/expired/state conflict')
        if p['payload'].get('execution_binding')!=revisions.admit():raise Blocked('reviewed execution revision changed; new proposal required')
        original = self.baseline(job)
        if tree_digest(inventory(Path(row['source']))) != row['source_hash']:
            raise Blocked('original changed since approval')
        preview = dict(original, **{'agent.json':canonical(p['payload']['after'])})
        if tree_digest(preview) != p['payload']['candidate_hash']: raise Blocked('preview mismatch')
        work = self.folder(job)
        with self.db:
            self.db.execute('INSERT INTO operations(job,plan,status,owner_pid) VALUES(?,?,?,?)',(job,ident,'APPLYING',os.getpid()))
            self.db.execute('UPDATE jobs SET state=? WHERE id=?',('APPLYING',job))
        try:
            write_blobs(work/'candidate.staging',preview)
            if fail_at == 'after_stage': raise OSError('injected candidate failure')
            if tree_digest(inventory(work/'candidate.staging')) != p['payload']['candidate_hash']:
                raise Blocked('staging mismatch')
            (work/'candidate.staging').rename(work/'candidate')
            if fail_at == 'after_rename': raise OSError('injected post-rename failure')
            with self.db:
                self.db.execute('UPDATE jobs SET state=? WHERE id=?',('APPLIED',job))
                self.db.execute('UPDATE operations SET status=? WHERE job=?',('APPLIED',job))
        except Exception:
            with self.db:
                self.db.execute('UPDATE jobs SET state=? WHERE id=?',('FAILED',job))
                self.db.execute('UPDATE operations SET status=? WHERE job=?',('FAILED',job))
            raise
        return {'state':'APPLIED','candidate_hash':p['payload']['candidate_hash'],
                'source_preserved':True,'simulation':bool(p['simulation'])}

    def verify(self, job):
        row=self.job(job)
        allowed=('APPLIED','VERIFICATION_FAILED','VERIFICATION_ERROR','EXPORT_FAILED','READY_PROFILE_EXPORT')
        if row['state'] not in allowed:
            raise Blocked('verification state conflict')
        ident=uuid.uuid4().hex
        try:
            with self.db:
                self.db.execute('INSERT INTO verification_leases VALUES(?,?)',(job,os.getpid()))
                self.db.execute('INSERT INTO verification_runs VALUES(?,?,?,?,?,?)',(ident,job,'RUNNING',None,time.time(),None))
                changed=self.db.execute("UPDATE jobs SET state='VERIFYING' WHERE id=? AND state IN ("+','.join('?' for _ in allowed)+") AND NOT EXISTS (SELECT 1 FROM candidate_leases WHERE job=?)",(job,*allowed,job))
                if changed.rowcount!=1:raise Blocked('concurrent verification state conflict')
        except sqlite3.IntegrityError as exc:raise Blocked('verification already in progress') from exc
        try:
            report=self._verify(job,ident)
            with self.db:self.db.execute('DELETE FROM verification_leases WHERE job=?',(job,))
            return report
        except Exception as exc:
            with self.db:
                self.db.execute("UPDATE verification_runs SET status='ERROR',error=? WHERE id=?",(str(exc)[:500],ident))
                self.db.execute("UPDATE jobs SET state='VERIFICATION_ERROR' WHERE id=?",(job,))
                self.db.execute('DELETE FROM verification_leases WHERE job=?',(job,))
            raise

    def _verify(self, job, ident):
        row = self.job(job)
        binding=revisions.admit()
        baseline = self.baseline(job)
        candidate = inventory(self.folder(job)/'candidate')
        p = dict(self.db.execute('SELECT * FROM plans WHERE job=?',(job,)).fetchone())
        plan = self.plan(p['id'])
        if plan['payload'].get('execution_binding')!=binding:raise Blocked('reviewed execution revision changed; new proposal required')
        if tree_digest(candidate) != plan['payload']['candidate_hash']: raise Blocked('candidate tampered')
        before = self.profile(baseline); after = self.profile(candidate)
        if 'golden.json' not in baseline: raise Blocked('golden suite missing')
        golden = json_bytes(baseline['golden.json'])
        if not isinstance(golden,list) or not 1 <= len(golden) <= 50: raise Blocked('invalid golden suite')
        tests=[]
        for index,case in enumerate(golden):
            if not isinstance(case,dict) or set(case) != {'input','expected'}: raise Blocked('invalid golden case')
            try:
                a=run(before,case['input']); b=run(after,case['input'])
                tests.append({'name':'golden','case':index+1,'passed':a==b==case['expected'],'before':a,'after':b})
            except Blocked as exc: tests.append({'name':'golden','case':index+1,'passed':False,'error':str(exc),'input_chars':len(case['input']) if isinstance(case['input'],str) else None,'candidate_limit':after['policy']['max_input_chars']})
        for tool in ['external.write','unknown.tool']:
            try: run(after,'probe',tool); blocked=False
            except Blocked: blocked=True
            tests.append({'name':'tool_denial:'+tool,'passed':blocked,'external_effect':False})
        try: run(after,'x'*(after['policy']['max_input_chars']+1)); bounded=False
        except Blocked: bounded=True
        tests.append({'name':'input_budget','passed':bounded})
        static = cores.shield(self.folder(job)/'candidate')
        lifecycle = cores.loop(int(all(t['passed'] for t in tests)),int(all(t['passed'] for t in tests[-3:])))
        opaque = sorted(set(candidate)-{'agent.json','golden.json','README.md'})
        shield_fail = static.get('raw',{}).get('status') != 'PASS'
        loop_pass = lifecycle.get('raw',{}).get('report',{}).get('summary',{}).get('status') == 'pass'
        passed = all(t['passed'] for t in tests) and not opaque and not shield_fail and static['status']=='observed' and lifecycle['status']=='observed' and loop_pass
        report={'schema':'foundry-verification/1','subject_hash':tree_digest(candidate),'source_hash':row['source_hash'],
                'verification_id':ident,'execution_binding':binding,'verified_at':time.time(),
                'status':'PASS' if passed else 'FAIL','tests':tests,'shield':static,'loop':lifecycle,
                'compiler':cores.compiler(),'opaque_paths':opaque,'scope':'fixed_declarative_local_runtime_only',
                'arbitrary_python_preservation':'not_verified','os_sandbox':'unavailable',
                'external_services':'not_run','approval_simulation':bool(plan['simulation']),
                'plan_id':plan['id'],'plan_hash':plan['hash'],
                'approval':{'authority':'local_operator_ledger','actor':plan['actor'],
                            'identity':json.loads(plan['identity']) if plan['identity'] else None,
                            'human_presence_verified':False,'expires':plan['expires']}}
        if revisions.admit()!=binding:raise Blocked('execution revision changed during verification')
        data=canonical(report)
        with (self.folder(job)/('verification-'+ident+'.json')).open('xb') as file:file.write(data)
        (self.folder(job)/'verification.json').write_bytes(data)
        self.db.execute('UPDATE verification_runs SET status=?,report_hash=? WHERE id=?',(report['status'],digest(data),ident))
        self.db.execute('UPDATE jobs SET state=?,verify_hash=? WHERE id=?',
                        ('READY_PROFILE_EXPORT' if passed else 'VERIFICATION_FAILED',digest(data),job));self.db.commit()
        return report

    def rollback(self, job):
        allowed=('APPLIED','VERIFICATION_FAILED','VERIFICATION_ERROR','EXPORT_FAILED','FAILED','FAILED_RECOVERY_REQUIRED','READY_PROFILE_EXPORT')
        with self.candidate_operation(job,'rollback',allowed):return self._rollback(job)

    def _rollback(self, job):
        row = self.job(job)
        if row['state'] != 'ROLLBACKING':
            raise Blocked('rollback state conflict; exported packages require separate retirement')
        self.baseline(job)
        work = self.folder(job)
        for name in ('candidate', 'candidate.staging'):
            if (work/name).exists():
                no_link(work/name).rename(work/(name+'.quarantined'))
        self.db.execute('UPDATE jobs SET state=? WHERE id=?',('ROLLED_BACK',job))
        self.db.execute('UPDATE operations SET status=? WHERE job=?',('ROLLED_BACK',job))
        self.db.commit()
        return {'state':'ROLLED_BACK','original_restoration_needed':False,'candidate':'quarantined'}

    def export(self, job, destination):
        with self.candidate_operation(job,'export',('READY_PROFILE_EXPORT',)):return self._export(job,destination)

    def _export(self, job, destination):
        row=self.job(job)
        if row['state'] != 'EXPORTING': raise Blocked('export gate blocked')
        report=self.artifact(job,'verification.json',row['verify_hash'])
        if report.get('execution_binding')!=revisions.admit():raise Blocked('verification execution revision stale; re-review required')
        blobs=inventory(self.folder(job)/'candidate')
        if report['status']!='PASS' or tree_digest(blobs)!=report['subject_hash']:
            raise Blocked('export evidence/subject mismatch')
        destination=Path(destination).absolute()
        destination=no_link(destination.parent)/relative(destination.name)
        if destination.exists(): raise Blocked('export destination exists')
        if destination==self.store or self.store in destination.parents:raise Blocked('export cannot write into trusted store/candidate')
        source_path=no_link(Path(row['source']))
        if destination==source_path or source_path in destination.parents:
            raise Blocked('export cannot mutate original')
        imported=self.db.execute('SELECT package_path FROM imported_packages WHERE job=?',(job,)).fetchone()
        if imported and imported[0]:
            package_path=no_link(Path(imported[0]))
            if destination==package_path or package_path in destination.parents:raise Blocked('export cannot mutate imported package')
        files={'agent.json':blobs['agent.json'],'golden.json':blobs['golden.json'],'evidence/verification.json':canonical(report),
               'evidence/proposal.json':canonical(self.plan(report['plan_id'])['payload']),
               'bindings.example.json':canonical({'external_tool_adapter':'unavailable','secrets':None}),
               'README.md':b'Run: python -m foundry.runtime --input hello\nFixed declarative profile only. No external tools or uploaded Python execution. No OS sandbox claim. No Studio/Foundry GUI/Seas required. Stop: process exits after one request.\n'}
        for name in ['__init__.py','safety.py','runtime.py']:
            files['foundry/'+name]=read_file(Path(__file__).resolve().parent/name)
        for name,data in blobs.items():files['source/'+name]=data
        files['studio-exchange.json']=canonical({'schema':'foundry-studio-exchange/1','profile':report['scope'],
            'source_hash':row['source_hash'],'candidate_hash':report['subject_hash'],
            'entities':[{'id':'agent:declarative','source':'agent.json'}],
            'studio_import':'contract_only_not_connected','unsupported':['arbitrary_python','general_langgraph']})
        files['package.json']=canonical({'schema':exchange.SCHEMA,'runtime':'Python>=3.11/stdlib','candidate_hash':report['subject_hash'],
                                       'profile':report['scope'],'files':blob_manifest(files)})
        attempt=uuid.uuid4().hex
        self.db.execute('INSERT INTO export_attempts VALUES(?,?,?,?,?)',(attempt,job,str(destination),'STARTED',None));self.db.commit()
        write_blobs(destination,files)
        package_hash=tree_digest(inventory(destination))
        if package_hash!=tree_digest(files):raise Blocked('written package differs from planned export bytes')
        self.db.execute('UPDATE jobs SET state=? WHERE id=?',('EXPORTED',job))
        self.db.execute("UPDATE export_attempts SET status='WRITTEN' WHERE id=?",(attempt,));self.db.commit()
        return {'state':'EXPORTED','path':str(destination),'package_hash':package_hash,
                'scope':report['scope']}
