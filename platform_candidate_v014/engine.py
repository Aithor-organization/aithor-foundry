"""Versioned candidate ledger. Store is an operator boundary, not an OS sandbox.

Approval authority is session-only: restart invalidates it. Persisted checksums or
approved fields cannot create approval. Recovery never writes the input folder.
"""
import datetime
import json
import tomllib
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import uuid
import zipfile
import zlib
from pathlib import Path
from .dependencies import *
from foundry import safety
from . import human_presence, injection_scan, ledger_chain, diagnostics,profile,studio_b,workspace_lease,tool_profile,facilities_profile as facilities,runtime_policy,security_review,input_rules,review_view

PLAN_SECONDS=1800
CLOCK_SLACK=60  # a small backwards step (time synchronization) right after the review is not a rollback
# A clock that setting the wall clock does not move and that keeps counting while the computer sleeps.
STEADY=getattr(time,'CLOCK_BOOTTIME',getattr(time,'CLOCK_MONOTONIC_RAW',None) if sys.platform=='darwin' else None)
def steady():return time.monotonic() if STEADY is None else time.clock_gettime(STEADY)

# call -> ledger states it is accepted in; the calls below enforce this table and `actions` reports it, so no front end keeps its own.
CALLS={'approve':('REVIEW_REQUIRED',),'apply':('APPROVED',),'verify':('SAVED_PENDING_RECHECK','READY_STATIC_EXPORT','RECHECK_FAILED','EXPORTED'),
       'export':('READY_STATIC_EXPORT',),'recover':('SAVED_PENDING_RECHECK','READY_STATIC_EXPORT','RECHECK_FAILED','UNKNOWN_RECOVERY_REQUIRED','RECOVERY_FAILED','EXPORTED'),
       'reject':('REVIEW_REQUIRED','APPROVED')}
# ledger state -> the call that takes the job on; 'prepare' means a new review, None means done
NEXT_CALL={'REVIEW_REQUIRED':'approve','APPROVED':'apply','SAVED_PENDING_RECHECK':'verify','READY_STATIC_EXPORT':'export','RECHECK_FAILED':'verify',
           'UNKNOWN_RECOVERY_REQUIRED':'recover','RECOVERY_FAILED':'recover','EXPORTED':None}

def check_export_budget(files):
    """The consumer must be able to inventory both trees and the generated evidence."""
    if (len(files) > safety.MAX_FILES or sum(map(len, files.values())) > safety.MAX_TOTAL
            or any(len(raw) > safety.MAX_FILE for raw in files.values())):
        raise Blocked('EXPORT_INVENTORY_BUDGET_EXCEEDED')
    directories = set()
    for name in files:
        parts = relative(name).split('/')
        directories.update('/'.join(parts[:i]) for i in range(1, len(parts)))
        if len(directories) > safety.MAX_FILES:
            raise Blocked('EXPORT_INVENTORY_BUDGET_EXCEEDED')


def revision():
    paths = [Path(__file__), Path(profile.__file__), Path(__file__).with_name('dependencies.py'), Path(__file__).with_name('desktop.py'), Path(pure.__file__), Path(projection.__file__), PRODUCT/'foundry/runtime.py', PRODUCT/'foundry/safety.py', PRODUCT/'foundry/identity.py']
    paths += [Path(studio_b.__file__),Path(workspace_lease.__file__),Path(facilities.__file__),Path(tool_profile.__file__),Path(profile.openai_tool_profile.__file__),Path(profile.crewai_flow_profile.__file__),Path(profile.crewai_flow_profile.reviewed.__file__),Path(profile.raw_profile.__file__),Path(runtime_policy.__file__),Path(security_review.__file__),Path(review_view.__file__),Path(review_view.__file__).with_name('review_ko.py'),Path(review_view.__file__).with_name('sealed_container.py'),Path(review_view.__file__).with_name('sealed_container_child.py'),Path(input_rules.__file__),Path(profile.sealed_profile.__file__),Path(profile.sealed_profile.wiring.__file__),Path(profile.compat.__file__),Path(profile.sdk_entry_profile.__file__),Path(profile.sdk_entry_profile.shapes.__file__),Path(profile.sdk_entry_profile.template.__file__),Path(profile.sdk_entry_profile.langgraph.__file__),Path(profile.compat.__file__).with_name('compat_aside.py'),Path(profile.compat.legal_notices.__file__)]
    paths += [Path(__file__).with_name(name) for name in ('cli.py', 'agent_graph_openai.py', 'tool_reach.py', 'diagnostics.py', 'intake.py', 'preflight.py', 'output_rules.py', 'usage_comparison.py', 'human_presence.py', 'injection_scan.py', 'ledger_chain.py', 'workspace_copy.py', 'agent_policy.py', 'policy_signature.py', 'ed25519.py', 'sdk_delivery.py', 'sdk_delivery_child.py', 'sdk_targets.py', 'optimization.py')]
    paths += [facilities.DATA/name for name in sorted(facilities.DATA_PINS)]
    paths += [PRODUCT/'foundry'/name for name in ('cores.py','workers.py','shield_worker.py','source_check.py','loop_worker.mjs')]
    paths += [path for path in (PRODUCT/'cores.lock.json',PRODUCT/'shield_core/lock.json') if path.exists()]
    return digest(canonical({p.name + ':' + str(i): digest(read_file(p)) for i,p in enumerate(paths)}))

def no_authority(check):
    """A recorded core check grants nothing. Unavailable results already say so; an observed Shield or Loop result does not,
    and the consumer requires the statement (REQUIRED_FALSE), so every stored check carries it."""
    return dict(check, approval_granted=False, production_apply=False)

class Cancelled(Blocked): pass

class Engine:
    def __init__(self, root):
        options = human_presence.engine_options()
        self.presence = options.get('presence')
        self.require_presence = options.get('require_presence', False)
        self.root = Path(root).absolute(); no_link(self.root.parent)
        self.root.mkdir(exist_ok=True); no_link(self.root)
        for name in ('jobs', 'quarantine'):
            (self.root/name).mkdir(exist_ok=True); no_link(self.root/name)
        dbpath = self.root/'platform-ledger.sqlite'
        if dbpath.exists(): workspace_lease.ledger_file(dbpath)
        # One process owns this operator store. Unknown/live PID never authorizes
        # stealing the lease; PID reuse can block, but cannot silently overlap.
        self.lease_path=self.root/'platform-owner.json'
        self._linux_lease=None
        if workspace_lease.supported():
            self._linux_lease=workspace_lease.LinuxLease(self.root)
            self.lease=self._linux_lease.acquire()
        else:
            if self.lease_path.exists():
                lease=json_bytes(read_file(self.lease_path))
                if set(lease)!={'pid','instance'} or type(lease['pid']) is not int or process_alive(lease['pid']):raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN')
                self.lease_path.unlink()
            self.lease={'pid':os.getpid(),'instance':uuid.uuid4().hex}
            with self.lease_path.open('xb') as handle:handle.write(canonical(self.lease))
        try:
            self.db = sqlite3.connect(dbpath, check_same_thread=False)
            self.db.row_factory = sqlite3.Row
            self.db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, source TEXT, source_hash TEXT, payload BLOB, plan_hash TEXT, state TEXT, report_hash TEXT, export_path TEXT)')
            # Append-only recovery record. A job without rows has no record (recovered before it existed, or never).
            self.db.execute('CREATE TABLE IF NOT EXISTS recovery_log(seq INTEGER PRIMARY KEY, job TEXT, attempt TEXT, event TEXT, name TEXT, source TEXT, target TEXT, detail TEXT, at TEXT)')
            # Append-only record of installed-SDK checks bound to a job's exported A package (see run_sdk_check/link_sdk_check).
            self.db.execute('CREATE TABLE IF NOT EXISTS installed_sdk_checks(seq INTEGER PRIMARY KEY, job TEXT, attempt TEXT, event TEXT, folder TEXT, file TEXT, file_sha256 TEXT, detail TEXT, at TEXT)')
            # Append-only export intents; never backfill destinations from filesystem guesses.
            self.db.execute('CREATE TABLE IF NOT EXISTS export_log(seq INTEGER PRIMARY KEY, job TEXT, attempt TEXT, event TEXT, destination TEXT, mode TEXT, detail TEXT, at TEXT)')
            for table in ('recovery_log','installed_sdk_checks','export_log'): self.db.execute('CREATE INDEX IF NOT EXISTS '+table+'_job ON '+table+'(job)')
            # Pins of the exported A package, recorded at export. An older store gains the column empty: its exports stay unpinned.
            if 'export_pins' not in [c[1] for c in self.db.execute('PRAGMA table_info(jobs)').fetchall()]: self.db.execute('ALTER TABLE jobs ADD COLUMN export_pins BLOB')
            with self.db:
                migrated = ledger_chain.migrate(self.db)
                self.integrity = ledger_chain.verify(self.db, migrated)
                # Boot reset: record which interrupted state each job came from, then reset it (the cause stays distinguishable).
                interrupted=self.db.execute("SELECT id,state FROM jobs WHERE state IN ('APPLYING','VERIFYING','EXPORTING','RECOVERING')").fetchall()
                self.record(*[self.entry(r['id'] if hasattr(r,'keys') else r[0],'origin','ORIGIN',origin='interrupted_'+(r['state'] if hasattr(r,'keys') else r[1])) for r in interrupted],commit=False)
                self.db.execute("UPDATE jobs SET state='UNKNOWN_RECOVERY_REQUIRED' WHERE state IN ('APPLYING','VERIFYING','EXPORTING','RECOVERING')")
            self.db.commit(); self.approvals = {}; self.reviews = {}; self.deadlines = {}; self.lock = threading.RLock(); self.boot = revision()
        except BaseException:
            if hasattr(self,'db'):self.db.close()
            if self._linux_lease is not None:self._linux_lease.close()
            raise

    def close(self):
        self.db.close()
        if self._linux_lease is not None:self._linux_lease.close()
        else:
            if json_bytes(read_file(self.lease_path))!=self.lease:raise Blocked('WORKSPACE_OWNER_CHANGED')
            self.lease_path.unlink()
    def list(self):
        # `state` is the effective state (see recovery_assessment); the stored value stays available as `ledger_state`.
        rows=[]
        for r in self.db.execute('SELECT id,source,state,export_path FROM jobs ORDER BY rowid DESC').fetchall():
            row=dict(r); view=self.recovery_assessment(row['id'],row['state'])
            row.update(ledger_state=row['state'],state=view['state'],recovery_certainty=view['certainty'],recovery_reasons=view['reasons'],recorded_unconfirmed_exports=sum(x['outcome']=='UNCONFIRMED' for x in self.export_history(row['id']))); rows.append(row)
        return rows
    def folder(self, job):
        if not re.fullmatch('[a-f0-9]{32}', job): raise Blocked('INVALID_JOB_ID')
        return self.root/'jobs'/job
    def get(self, job):
        self.folder(job)
        row = self.db.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone()
        if row is None: raise Blocked('JOB_NOT_FOUND')
        result = dict(row); result['payload'] = json_bytes(result['payload'])
        result['export_pins'] = None if result['export_pins'] is None else json_bytes(result['export_pins'])
        view = self.recovery_assessment(job, result['state'])
        result.update(ledger_state=result['state'], state=view['state'], recovery=view,exports=self.export_history(job))
        return result
    def state(self, job, state, allowed=None, log=()):
        with self.db:
            if allowed:
                marks = ','.join('?' for _ in allowed)
                changed = self.db.execute('UPDATE jobs SET state=? WHERE id=? AND state IN ('+marks+')',(state,job,*allowed))
                if changed.rowcount != 1: raise Blocked('STATE_CONFLICT')
            else: self.db.execute('UPDATE jobs SET state=? WHERE id=?',(state,job))
            self.record(*log, commit=False)
    def entry(self, job, attempt, event, name=None, source=None, target=None, **detail):
        return (job,attempt,event,name,None if source is None else str(source),None if target is None else str(target),json.dumps(detail,sort_keys=True,ensure_ascii=False) if detail else None,datetime.datetime.now(datetime.timezone.utc).isoformat())
    def record(self, *entries, commit=True):
        if not commit:
            for entry in entries: ledger_chain.append(self.db, 'recovery_log', entry)
            return
        with self.db:
            for entry in entries: ledger_chain.append(self.db, 'recovery_log', entry)

    def _intact(self):
        self.integrity = ledger_chain.verify(self.db)
        if self.integrity['status'] != 'OK':
            raise Blocked('LEDGER_INTEGRITY_BROKEN: ' + ledger_chain.broken(self.integrity))

    def _present(self, reason):
        seen = human_presence.not_requested() if self.presence is None else self.presence(reason)
        status = seen.get('status')
        if status not in ('VERIFIED', 'NOT_REQUESTED', 'NOT_PROVIDED', 'UNAVAILABLE', 'DECLINED'):
            raise Blocked('HUMAN_PRESENCE_INVALID')
        if status == 'DECLINED' or (self.require_presence and status != 'VERIFIED'):
            raise Blocked('HUMAN_PRESENCE_' + status)
        return seen

    def disjoint(self, path, destination=True):
        path = Path(path).absolute()
        # Existing ancestors must be regular directories without reparse links.
        ancestor = path
        while not ancestor.exists(): ancestor = ancestor.parent
        no_link(ancestor)
        if path == self.root or self.root in path.parents or path in self.root.parents: raise Blocked('WORK_ROOT_OVERLAP')
        for row in self.db.execute('SELECT DISTINCT source FROM jobs').fetchall() if destination else []:
            source = Path(row[0])
            if path == source or source in path.parents or path in source.parents: raise Blocked('ORIGINAL_SOURCE_OVERLAP')
        return path
    def export_destination(self, destination):
        """The new export folder, or Blocked. Nothing is written, so a front end can ask before it asks for approval."""
        destination = self.disjoint(destination)
        if destination.exists(): raise Blocked('EXPORT_DESTINATION_EXISTS')
        if not destination.parent.is_dir(): raise Blocked('EXPORT_PARENT_MISSING: create the parent folder first; Foundry creates only the export folder itself')  # before the intent: refusal, not a failure needing recovery
        if not os.access(destination.parent,os.W_OK|os.X_OK): raise Blocked('EXPORT_PARENT_NOT_WRITABLE: this user cannot create a folder there')
        return destination
    def propose_destination(self, job, parent=None):
        """A new folder `export_destination` accepts: in `parent`, or beside the source, or in the home folder; '' when none is. Nothing is created."""
        source=Path(self.get(job)['source']); name=(source.stem if source.suffix.lower()=='.zip' else source.name)+'-foundry'
        for base in ([Path(parent)] if parent else [source.parent,Path.home()]):
            for number in range(1,100):
                target=base/(name if number==1 else '%s-%d'%(name,number))
                try: self.export_destination(target)
                except (Blocked,OSError) as exc:
                    if str(exc).startswith('EXPORT_DESTINATION_EXISTS'): continue
                    break
                return str(target)
        return ''
    def checkpoint(self, cancel):
        if cancel is not None and cancel.is_set(): raise Cancelled('CANCELLED')
    def prepare(self, source, limit=1000, cancel=None, reject_invisible=False, entry=None, reject_blank=False, output_limit=None, max_turns=None, agent_policy=None, check_env=False):
        with self.lock:
            if agent_policy is not None:
                from .agent_policy import validate
                agent_policy = validate(agent_policy)
            selection = input_rules.options(reject_invisible, reject_blank)
            if entry is not None and type(entry) is not str: raise Blocked('SDK_ENTRY_OPTION_INVALID')
            source = self.disjoint(source,destination=False); self.checkpoint(cancel)
            try: blobs, left_out = profile.compat.collect(source)  # documentation, tests, caches and VCS files are left out unread
            except FileNotFoundError: raise Blocked('INPUT_NOT_FOUND: there is no folder or ZIP at this path') from None
            # an operating-system refusal, or a ZIP this Python cannot open: the input is refused like any other, nothing is stored
            except (OSError,zipfile.BadZipFile,zlib.error,EOFError,RuntimeError) as exc: raise Blocked('INPUT_UNREADABLE: '+type(exc).__name__) from exc
            admission,candidate,diff = profile.propose(blobs,limit,invisible=selection,entry=entry,output_limit=output_limit,max_turns=max_turns, agent_policy=agent_policy)
            self.checkpoint(cancel)
            job = uuid.uuid4().hex; folder = self.folder(job); folder.mkdir()
            write_blobs(folder/'snapshot', blobs)
            shield = no_authority(cores.shield(folder/'snapshot'))  # pinned real static adapter or explicit unavailable
            self.checkpoint(cancel)
            payload = {'schema':'foundry-langgraph-file-wiring-plan/1','job':job,'source_hash':tree_digest(blobs),'candidate_hash':tree_digest(candidate),'revision':self.boot,'limit':limit,'expires':time.time()+PLAN_SECONDS,'diff':diff,'impact':{'preserved':['typed state, transform callback, dependency pin, original files'], 'changed':['START edge: input type/length guard before transform; inputs above bound now rejected'], 'omitted':[], 'A':'independent LangGraph source package; native SDK execution NOT_RUN', 'B':'BLOCKED_PENDING_CONSUMER_CONTRACT; no faithful upper/lower or guard mapping'},'checks':{'shield':shield,'compiler':cores.compiler(),'sandbox':{'status':'unavailable','os_sandbox':'NOT_RUN'},'seas_pi':{'status':'unavailable','reason':'optional source execution adapter not admitted; deterministic owned patch only'},'fixture_status':admission['fixture_review']['status']},'profile':profile.PROFILE,'platform_version':profile.VERSION}
            if admission['profile']==studio_b.PROFILE:
                payload['profile']=studio_b.PROFILE;payload['platform_version']=studio_b.VERSION;payload['impact']=studio_b.impact()
            if admission['profile']==facilities.PROFILE:
                payload.update(schema=facilities.PLAN_SCHEMA,profile=facilities.PROFILE,platform_version=facilities.VERSION,impact=facilities.impact())
            if admission['profile'] in profile.SOURCE_PROFILES:
                payload.update(schema=getattr(profile.source_backend(blobs),'PLAN_SCHEMA','foundry-sdk-tool-guard-plan/1'),profile=admission['profile'],platform_version=admission['version'],impact=profile.source_backend(blobs).impact(admission))
            # In the plan, so `APPROVE <plan hash>` covers the disposition of every Shield finding and the chosen input rule.
            payload['checks']['prompt_injection'] = injection_scan.scan(blobs)
            payload['checks']['security_review']=security_review.review(shield,admission['profile'])
            if admission['profile'] != studio_b.PROFILE:
                payload['diagnostics'] = diagnostics.inspect(blobs, candidate, admission)
            if left_out or admission.get('input_compat'):  # in the plan, so the approval covers what was left out and read differently
                payload['impact']['input_compat']={'left_out':left_out,'read_as':list(admission.get('input_compat',[]))}
            if entry is not None: payload['entry']=entry  # in the plan, so the approval covers the named entry
            if agent_policy is not None:
                payload['agent_policy'] = agent_policy
            if max_turns is not None:
                payload['max_turns'] = max_turns
                payload['impact']['changed'] = list(payload['impact']['changed']) + ['OpenAI Runner maximum turns per run: %d' % max_turns]
            if output_limit is not None:
                payload['output_guard'] = profile.output_rules.describe(output_limit)
                effect = ('reject non-string final responses and text over %d characters'
                          if admission['profile'] == profile.sdk_entry_profile.PROFILE else 'reject any output value over %d characters')
                payload['impact']['changed'] = list(payload['impact']['changed']) + [effect % output_limit]
            if selection:
                payload['input_rules']=input_rules.describe(selection)
            if reject_blank:
                payload['impact']['changed'] = list(payload['impact']['changed']) + ['input guard also refuses empty or whitespace-only text']
            if reject_invisible:
                payload['impact']['changed']=list(payload['impact']['changed'])+['input guard also refuses invisible and control characters (input_rules)']
            if admission['profile'] != studio_b.PROFILE:
                from . import preflight
                payload['checks']['readiness'] = preflight.preview(payload, check_env=check_env)
            return self._store_review(payload, folder, source)

    def _store_review(self, payload, folder, source):
        job = payload['job']
        raw = canonical(payload); hashed = digest(raw)
        write_blobs(folder/'review', {'plan.json':raw})
        with self.db: self.db.execute('INSERT INTO jobs(id,source,source_hash,payload,plan_hash,state,report_hash,export_path) VALUES(?,?,?,?,?,?,?,?)',(job,str(source),payload['source_hash'],raw,hashed,'REVIEW_REQUIRED',None,None))
        self.deadlines[job]=steady()+PLAN_SECONDS
        return self.get(job)

    def bound(self, job, fresh_source=True):
        row=self.get(job); payload=row['payload']
        if revision()!=self.boot: raise Blocked('PRODUCT_REVISION_CHANGED: the files of this Foundry changed while it was running; restart it and inspect the folder again')
        if payload['revision']!=self.boot: raise Blocked('PRODUCT_REVISION_CHANGED: another Foundry version made this job; inspect the same folder again for a new review')
        if digest(canonical(payload))!=row['plan_hash'] or read_file(self.folder(job)/'review/plan.json')!=canonical(payload): raise Blocked('PLAN_OR_EVIDENCE_CHANGED')
        before=inventory(self.folder(job)/'snapshot')
        admission,expected,diff=profile.propose(before,payload['limit'],invisible=input_rules.selected(payload),entry=payload.get('entry'),output_limit=profile.output_rules.selected(payload),max_turns=payload.get('max_turns'),agent_policy=payload.get('agent_policy'))
        if payload['job']!=job or tree_digest(before)!=row['source_hash'] or payload['source_hash']!=row['source_hash'] or tree_digest(expected)!=payload['candidate_hash'] or diff!=payload['diff']: raise Blocked('BINDING_CHANGED')
        if proof := payload['checks'].get('dynamic_preview'):
            previous = self.get(proof['previous_job'])
            attempt = proof['attempt']
            if not re.fullmatch('[0-9a-f]{32}', attempt):
                raise Blocked('PREVIEW_EVIDENCE_CHANGED')
            base = self.root / 'sdk-checks' / previous['id'] / attempt
            if (previous['plan_hash'] != proof['previous_plan'] or proof['candidate_hash'] != payload['candidate_hash']
                    or digest(read_file(base / 'result.json')) != proof['result_sha256']
                    or digest(read_file(base / 'dependencies.json')) != proof['dependencies_sha256']):
                raise Blocked('PREVIEW_EVIDENCE_CHANGED')
        if fresh_source and tree_digest(profile.compat.collect(row['source'])[0])!=row['source_hash']: raise Blocked('ORIGINAL_CHANGED')
        return row,before,expected
    def stopped(self,row):
        """The refusal that leaves this job only a new review, before anything is pressed; None while it can go on or is finished."""
        state=row['ledger_state']; call=NEXT_CALL.get(state)
        if call in (None,'recover'): return None
        if self.integrity['status'] != 'OK': return 'LEDGER_INTEGRITY_BROKEN'
        if row['payload'].get('revision')!=self.boot: return 'PRODUCT_REVISION_CHANGED'
        if state=='REVIEW_REQUIRED':
            if (row['payload'].get('checks',{}).get('security_review') or {}).get('status')=='BLOCKED': return 'SECURITY_REVIEW_BLOCKING'
            if not self.in_time(row): return 'APPROVAL_STATE_OR_EXPIRY'
        if state=='APPROVED':
            try: self.require_approval(row)
            except Blocked: return 'APPROVAL_UNAVAILABLE_OR_EXPIRED'
        return None
    def actions(self,job):
        """The calls the Engine would accept for this job now, by its ledger state and `stopped`. A call listed here can still be refused
        by its own checks (for example a changed original)."""
        row=self.get(job); names=[name for name,states in CALLS.items() if row['ledger_state'] in states]
        if row['payload'].get('revision')!=self.boot: return [name for name in names if name in ('recover','reject')]
        return [name for name in names if not self.stopped(row) or name!=NEXT_CALL[row['ledger_state']]]
    def next_call(self,row):
        return 'prepare' if self.stopped(row) else NEXT_CALL.get(row['ledger_state'],'prepare')
    def review(self,job,language='ko',expert=False):
        """Everything a person must see about this job, the calls accepted now and, for a plan that can be approved, the token `approve` needs."""
        return review_view.build(self,job,language,expert)
    def _issue_review(self,row):
        # Only review_view.build calls this, after it has made every section. The same token while it is unused, so showing the
        # review again (another language, a repaint, a second front end) does not void it; under the lock, so two never race.
        with self.lock:
            token,plan=self.reviews.get(row['id'],(None,None))
            if plan!=row['plan_hash']: token=secrets.token_hex(16); self.reviews[row['id']]=(token,row['plan_hash'])
            return token
    def _decision(self, job, plan_hash, decision, allowed, presence=None):
        # State and receipt commit together. No tokens, credentials or reusable approval in SQLite.
        with self.db:
            marks = ','.join('?' for _ in allowed)
            changed = self.db.execute('UPDATE jobs SET state=? WHERE id=? AND plan_hash=? AND state IN ('+marks+')',
                                      (decision, job, plan_hash, *allowed))
            if changed.rowcount != 1:
                raise Blocked('STATE_CONFLICT')
            ledger_chain.append(self.db, 'approval_log', (job, plan_hash, decision, presence,
                                datetime.datetime.now(datetime.timezone.utc).isoformat()))

    def approve(self,job,confirmation,review_token=None):
        with self.lock:
            self._intact()
            row,_,_=self.bound(job)
            if row['state']!='REVIEW_REQUIRED' or not self.in_time(row): raise Blocked('APPROVAL_STATE_OR_EXPIRY')
            security_review.need_open(row['payload'])
            if confirmation!='APPROVE '+row['plan_hash']: raise Blocked('EXACT_CONFIRMATION_REQUIRED')
            # Single use, this process only: the approval of a plan needs the review of that very plan to have been asked for.
            token,plan=self.reviews.pop(job,(None,None))
            if token is None or plan!=row['plan_hash'] or type(review_token) is not str or not secrets.compare_digest(token.encode(),review_token.encode()): raise Blocked('REVIEW_TOKEN_REQUIRED: show Engine.review of this plan, then approve with its token')
            presence = self._present('Approve Foundry plan ' + row['plan_hash'])
            if self.presence is not None:
                self._intact()
                renewed, _, _ = self.bound(job)
                if renewed['plan_hash'] != row['plan_hash'] or not self.in_time(renewed):
                    raise Blocked('APPROVAL_STATE_OR_EXPIRY')
            principal = dict(process_identity(), human_presence=presence)
            self._decision(job, row['plan_hash'], 'APPROVED', CALLS['approve'], presence['status'])
            self.approvals[job]=(row['plan_hash'],principal['subject_fingerprint'])
            return principal
    def in_time(self,row):
        """The plan is inside its 30 minutes by the wall clock and, in this process, by a clock nobody can set back."""
        left=row['payload']['expires']-time.time()
        if not 0<=left<=PLAN_SECONDS+CLOCK_SLACK: return False  # expired, or the wall clock is now before the review
        return steady()<=self.deadlines.setdefault(row['id'],steady()+left)
    def require_approval(self,row):
        if self.approvals.get(row['id']) != (row['plan_hash'],process_identity()['subject_fingerprint']) or not self.in_time(row): raise Blocked('APPROVAL_UNAVAILABLE_OR_EXPIRED: reopen requires fresh review')
    def reject(self,job):
        with self.lock:
            self.approvals.pop(job,None); self.reviews.pop(job,None); self._decision(job, self.get(job)['plan_hash'], 'REJECTED', CALLS['reject'])
    def save(self,job,cancel=None):
        """Apply the approved plan to a separate candidate and recheck it at once; each step keeps its own checks."""
        self.apply(job,cancel); return self.verify(job,cancel)
    def apply(self,job,cancel=None,fail_at=None):
        with self.lock:
            self._intact()
            row,before,expected=self.bound(job); self.require_approval(row); self.checkpoint(cancel)
            self.state(job,'APPLYING',CALLS['apply']); folder=self.folder(job)
            try:
                write_blobs(folder/'staging',expected)
                if fail_at=='after_stage': raise OSError('injected after_stage')
                self.checkpoint(cancel); self.bound(job); self.require_approval(row)
                if tree_digest(inventory(folder/'staging'))!=row['payload']['candidate_hash']: raise Blocked('STAGING_CHANGED')
                (folder/'staging').rename(folder/'candidate')
                if fail_at=='after_rename': raise OSError('injected after_rename')
                # Cancellation after the commit is saved, never represented as undone.
                self.state(job,'SAVED_PENDING_RECHECK')
            except Exception:
                self.state(job,'UNKNOWN_RECOVERY_REQUIRED',log=[self.entry(job,'origin','ORIGIN',origin='apply_failure')]); raise
            return self.get(job)
    def verify(self,job,cancel=None):
        with self.lock:
            self._intact()
            started=time.monotonic()
            row,before,expected=self.bound(job); self.checkpoint(cancel)
            self.state(job,'VERIFYING',CALLS['verify'])
            try:
                after=inventory(self.folder(job)/'candidate')
                report=profile.recheck(before,after,row['payload']['limit'],invisible=input_rules.selected(row['payload']),entry=row['payload'].get('entry'),output_limit=profile.output_rules.selected(row['payload']),max_turns=row['payload'].get('max_turns'),agent_policy=row['payload'].get('agent_policy')); self.checkpoint(cancel)
                admitted=profile.detect(before,row['payload'].get('entry'))
                try:
                    if admitted['profile'] in (studio_b.PROFILE,facilities.PROFILE,profile.sealed_profile.PROFILE,profile.sdk_entry_profile.PROFILE):raise Blocked('this profile has its own explicitly scoped static verification; no v013 callback projection')
                    declarative=projection.project(admitted['pure_ir'])
                except Blocked as exc:
                    report['v013_projection_crosscheck']={'status':'unavailable','reason':str(exc),'scope':'this callback has no existing fixed-runtime projection; A static delivery remains separate'}
                else:
                    matches=all({'answer':projection.run(declarative,c['input']['input'])}==c['expected'] for c in json_bytes(before['fixtures.json']))
                    if not matches:raise Blocked('LEGACY_PROJECTION_FIXTURE_MISMATCH')
                    report['v013_projection_crosscheck']={'status':'PASS_AUTHORED_FIXTURES','scope':'unchanged v013 project() and fixed declarative runtime; not LangGraph or Studio execution'}
                report['shield_candidate']=no_authority(cores.shield(self.folder(job)/'candidate'))
                report['security_review']=security_review.recheck(row['payload']['checks'].get('security_review'),report['shield_candidate'],admitted['profile'])
                if report['security_review']['status']=='BLOCKED':raise Blocked('SECURITY_REVIEW_BLOCKING: '+security_review.blocking(report['security_review']))
                # Loop remains a delivery-only analysis, never ongoing product optimization.
                metrics = security_review.loop_metrics(report.get('fixture_review'), report['security_review'])
                if metrics is None:
                    loop = {'status': 'unavailable', 'component': 'Loop', 'error_code': 'OBSERVATIONS_UNAVAILABLE',
                            'reason': 'Both executed pure fixtures and a compared security review are required'}
                else:
                    loop = cores.loop(metrics['quality'], metrics['safety'])
                report['loop'] = no_authority(loop)
                report['loop_observation_scope'] = (report['scope'] + '; quality = all authored fixtures match; '
                    'safety = no open, delegated, blocking or approval findings; no live operation, cost or performance observations')
                report['candidate_hash']=tree_digest(after); report['revision']=self.boot
                report['observed_at']=datetime.datetime.now(datetime.timezone.utc).isoformat()
                report['delivery_duration_seconds']=time.monotonic()-started
                report['verification_id']=uuid.uuid4().hex
                report['human_edit_time']='NOT_MEASURED'
                self.checkpoint(cancel); self.bound(job)
                if inventory(self.folder(job)/'candidate')!=expected: raise Blocked('CANDIDATE_CHANGED_DURING_RECHECK')
                raw=canonical(report)
                # Exclusive history; current report pointer is a ledger binding, not approval.
                name='report-'+uuid.uuid4().hex+'.json'
                with (self.folder(job)/name).open('xb') as handle: handle.write(raw)
                with self.db: self.db.execute('UPDATE jobs SET report_hash=?,state=? WHERE id=?',(digest(raw),'READY_STATIC_EXPORT',job))
                return report
            except Exception:
                self.state(job,'RECHECK_FAILED'); raise
    def report(self,job):
        row=self.get(job)
        matches=[]
        for path in self.folder(job).glob('report-*.json'):
            raw=read_file(path)
            if digest(raw)==row['report_hash']: matches.append(json_bytes(raw))
        if len(matches)!=1: raise Blocked('REPORT_UNAVAILABLE_OR_CHANGED')
        return matches[0]
    def recover(self,job,fail_at=None):
        with self.lock:
            row=self.get(job); attempt=uuid.uuid4().hex
            # prior_* bind what this attempt started from, so an earlier unrecorded attempt stays visible later.
            prior=self.db.execute("SELECT COUNT(DISTINCT attempt) FROM recovery_log WHERE job=? AND event!='ORIGIN'",(job,)).fetchone()[0]
            self.state(job,'RECOVERING',CALLS['recover'],log=[self.entry(job,attempt,'STARTED',prior_state=row['ledger_state'],prior_recorded_attempts=prior)])
            moved=[]; current=None; phase=None
            try:
                if fail_at=='before_move': raise OSError('injected recovery denial')
                for name in ('candidate','staging'):
                    path=self.folder(job)/name
                    if path.exists():
                        no_link(path)
                        target=self.root/'quarantine'/(job+'-'+name+'-'+uuid.uuid4().hex)
                        # The exact target is bound before the move; MOVED is written only after rename returns.
                        # `phase` names the step that raised, so a record failure is never reported as a rename failure.
                        current,phase=name,'record_planned'; self.record(self.entry(job,attempt,'PLANNED',name,path,target))
                        phase='rename'; path.rename(target)
                        phase='record_moved'; self.record(self.entry(job,attempt,'MOVED',name,path,target)); moved.append(str(target)); current=phase=None
                # The stored final state itself says whether the record confirms the recovery.
                reasons=self.recovery_assessment(job,'RECOVERED_CANDIDATE_QUARANTINED',completing=True)['reasons']; final='RECOVERED_UNCONFIRMED' if reasons else 'RECOVERED_CANDIDATE_QUARANTINED'
                self.approvals.pop(job,None); self.state(job,final,log=[self.entry(job,attempt,'COMPLETED',recorded_state=final,reasons=reasons)])
            except Exception as exc:
                self.state(job,'RECOVERY_FAILED',log=[self.entry(job,attempt,'FAILED',current,error=type(exc).__name__+': '+str(exc),phase=phase)]); raise
            # `paths` is what this call moved; `history` is every recorded attempt of this job.
            view=self.recovery_assessment(job,final)
            return {'paths':moved,'attempt':attempt,'state':view['state'],'recovery':view,'history':self.recovery_history(job),'original_written':False,'existing_export_retired':False}
    def recovery_assessment(self,job,ledger_state,completing=False):
        """Effective state and certainty of a job's recovery, read from the stored state plus this ledger's record only.

        A recovered job is RECOVERED_CANDIDATE_QUARANTINED only when the record confirms it; an unknown past is never
        promoted. Otherwise RECOVERED_UNCONFIRMED with reasons: UNCONFIRMED_MOVES (a planned move has no recorded result;
        never resolved by what exists on disk or by quarantine names), RENAME_ERROR_EFFECT_UNKNOWN (a rename call raised:
        the store root has no filesystem allowlist and rename(2) may report an error after the rename took effect, so the
        error, errno, path presence, quarantine names and later attempts never establish whether it moved; this can be a
        false uncertainty when nothing moved), PRIOR_ATTEMPT_UNRECORDED (the first recorded
        attempt started after an earlier attempt that left no record), PRIOR_ORIGIN_UNRECORDED (it started from
        UNKNOWN_RECOVERY_REQUIRED whose cause was never recorded, so an unrecorded recovery cannot be ruled out),
        PRIOR_STATE_UNRECORDED (its start row lacks the prior-state metadata), NO_RECORD / NO_COMPLETED_RECORD (recovered
        state without a recorded attempt / completion), UNCONFIRMED_REASON_NOT_DERIVABLE (the stored state is already
        RECOVERED_UNCONFIRMED but no reason can be derived: the stored state is never downgraded). Reasons recorded at
        completion are kept. Nothing is written; a fresh review does not change it."""
        history=self.recovery_history(job,observe=False); reasons=[]
        # Every move whose effect the record cannot establish: no recorded result, or a rename call that raised.
        unconfirmed=[{'attempt':a['attempt'],'name':m['name'],'status':m['status'],'source':m['source'],'target':m['target'],'error':a['error'] if m['status']=='RENAME_FAILED' else None} for a in history for m in a['moves'] if m['status'] in ('UNCONFIRMED','RENAME_FAILED')]
        if any(m['status']=='UNCONFIRMED' for m in unconfirmed):reasons.append('UNCONFIRMED_MOVES')
        if any(m['status']=='RENAME_FAILED' for m in unconfirmed):reasons.append('RENAME_ERROR_EFFECT_UNKNOWN')
        first=history[0] if history else None
        if first:
            if first['prior_state'] is None:reasons.append('PRIOR_STATE_UNRECORDED')
            elif first['prior_recorded_attempts']==0 and first['prior_state']=='RECOVERY_FAILED':reasons.append('PRIOR_ATTEMPT_UNRECORDED')
            elif first['prior_recorded_attempts']==0 and first['prior_state']=='UNKNOWN_RECOVERY_REQUIRED':
                origins=[json.loads(r['detail'])['origin'] for r in self.db.execute("SELECT detail FROM recovery_log WHERE job=? AND event='ORIGIN' AND seq<? ORDER BY seq",(job,first['started_seq'] or 0))]
                if not origins:reasons.append('PRIOR_ORIGIN_UNRECORDED')
                elif 'interrupted_RECOVERING' in origins:reasons.append('PRIOR_ATTEMPT_UNRECORDED')
        recovered=ledger_state in ('RECOVERED_CANDIDATE_QUARANTINED','RECOVERED_UNCONFIRMED')
        if not recovered:return {'state':ledger_state,'certainty':'NOT_RECOVERED','reasons':[],'unconfirmed_moves':unconfirmed,'attempts':len(history)}
        if not history:reasons.append('NO_RECORD')
        elif not completing and not any(a['outcome']=='COMPLETED' for a in history):reasons.append('NO_COMPLETED_RECORD')
        for a in history:reasons+=[r for r in a['recorded_reasons'] if r not in reasons]
        if ledger_state=='RECOVERED_UNCONFIRMED' and not reasons:reasons.append('UNCONFIRMED_REASON_NOT_DERIVABLE')
        return {'state':'RECOVERED_UNCONFIRMED' if reasons else 'RECOVERED_CANDIDATE_QUARANTINED','certainty':'UNCONFIRMED' if reasons else 'RECORDED_COMPLETE','reasons':reasons,'unconfirmed_moves':unconfirmed,'attempts':len(history)}
    def recovery_history(self,job,observe=True):
        """Recorded recovery attempts of this job, oldest first, from this ledger only.

        Not a complete past: attempts before the record existed (or by a version without it) are absent and stay
        UNVERIFIED even once newer attempts are listed; quarantine names are never attributed. MOVED: rename returned
        and was recorded at that time (history, not a current byte check). RENAME_FAILED: the rename call itself
        raised (diagnostic only: whether it moved is unknown, see RENAME_ERROR_EFFECT_UNKNOWN). UNCONFIRMED: no recorded result for the planned target (never reported as moved). observed_now is
        path presence at query time, not integrity."""
        self.folder(job); attempts={}
        for r in self.db.execute('SELECT seq,attempt,event,name,source,target,detail,at FROM recovery_log WHERE job=? ORDER BY seq',(job,)):
            if r['event']=='ORIGIN':continue # cause of an UNKNOWN state, not part of an attempt
            attempt=attempts.setdefault(r['attempt'],{'attempt':r['attempt'],'started':None,'started_seq':None,'recorded_reasons':[],'prior_state':None,'prior_recorded_attempts':None,'outcome':'NO_END_RECORD','ended':None,'error':None,'moves':{}})
            detail=json.loads(r['detail']) if r['detail'] else {}; moves=attempt['moves']
            if r['event']=='STARTED':attempt.update(started=r['at'],started_seq=r['seq'],prior_state=detail.get('prior_state'),prior_recorded_attempts=detail.get('prior_recorded_attempts'))
            elif r['event']=='PLANNED':moves[r['name']]={'name':r['name'],'source':r['source'],'target':r['target'],'status':'UNCONFIRMED'}
            elif r['event']=='MOVED' and r['name'] in moves:moves[r['name']]['status']='MOVED'
            elif r['event'] in ('FAILED','COMPLETED'):
                attempt.update(outcome=r['event'],ended=r['at'],error=detail.get('error'))
                if r['event']=='COMPLETED':attempt['recorded_reasons']=list(detail.get('reasons') or [])
                if r['name'] in moves and detail.get('phase')=='rename':moves[r['name']]['status']='RENAME_FAILED'
        result=[]
        for attempt in attempts.values():
            attempt['moves']=list(attempt['moves'].values())
            if observe:
                for move in attempt['moves']:move['observed_now']={'source_exists':Path(move['source']).exists(),'target_exists':Path(move['target']).exists()}
            result.append(attempt)
        return result
    def export_record(self,job,attempt,event,destination,mode,detail=None,commit=True):
        values=(job,attempt,event,str(destination),mode,json.dumps(detail or {},sort_keys=True,ensure_ascii=False),datetime.datetime.now(datetime.timezone.utc).isoformat())
        if commit:
            with self.db:ledger_chain.append(self.db,'export_log',values)
        else:ledger_chain.append(self.db,'export_log',values)
    def begin_export(self,row,destination,mode):
        # One transaction: an externally writable phase must always have its intent.
        attempt=uuid.uuid4().hex
        with self.db:
            changed=self.db.execute("UPDATE jobs SET state='EXPORTING' WHERE id=? AND state IN ("+','.join('?'*len(CALLS['export']))+')',(row['id'],*CALLS['export']))
            if changed.rowcount!=1:raise Blocked('STATE_CONFLICT')
            self.export_record(row['id'],attempt,'INTENT',destination,mode,
                               {'plan_hash':row['plan_hash'],'producer_revision':self.boot,'candidate_hash':row['payload']['candidate_hash'],'report_hash':row['report_hash']},commit=False)
        return attempt
    def failed_export(self,job,attempt,destination,mode,error):
        # Someone else made the folder between the check and our mkdir, which write_blobs does first: no file was written.
        taken=isinstance(error,FileExistsError) and error.filename is not None and Path(error.filename)==Path(destination)
        try:
            if taken:
                with self.db:
                    self.db.execute("UPDATE jobs SET state='READY_STATIC_EXPORT' WHERE id=?",(job,))
                    self.export_record(job,attempt,'REFUSED',destination,mode,{'error':'EXPORT_DESTINATION_EXISTS','effects':'NO_FILE_WRITTEN'},commit=False)
            else:
                with self.db:
                    self.db.execute("UPDATE jobs SET state='UNKNOWN_RECOVERY_REQUIRED' WHERE id=?",(job,))
                    self.record(self.entry(job,'origin','ORIGIN',origin='export_failure',export_attempt=attempt),commit=False)
                    self.export_record(job,attempt,'ERROR',destination,mode,{'error':type(error).__name__+': '+str(error),'effects':'UNCONFIRMED'},commit=False)
        except Exception as record_error:
            # The already committed INTENT remains evidence even if this transaction fails.
            error.add_note('Export failure recording failed; intent remains unconfirmed: '+str(record_error))
        else:
            if taken: raise Blocked('EXPORT_DESTINATION_EXISTS: another program made this folder first; choose a new one') from error
    def export_history(self,job):
        """Recorded attempts only. Destinations are intent, not present files or authority.

        No path is probed, opened, cleaned, consumed or retried. Old missing history
        is not reconstructed. COMMITTED is a past ledger event, not current integrity.
        """
        self.folder(job);attempts={}
        for r in self.db.execute('SELECT * FROM export_log WHERE job=? ORDER BY seq',(job,)):
            detail=json.loads(r['detail']) if r['detail'] else {}
            item=attempts.setdefault(r['attempt'],{'attempt':r['attempt'],'events':[],'destination':r['destination'],'mode':r['mode'],'started_at':r['at'],'outcome':'UNCONFIRMED','intent':{},'error':None})
            item['events'].append(r['event'])
            if r['event']=='INTENT':item['intent']=detail
            if r['event'] in ('ERROR','REFUSED'):item['error']=detail.get('error')
            if r['event']=='COMMITTED':item['committed_at']=r['at'];item['completion']=detail
        for item in attempts.values():
            if item['events']==['INTENT','COMMITTED']:item['outcome']='COMMITTED'
            if item['events']==['INTENT','REFUSED']:item['outcome']='REFUSED'
        return list(attempts.values())
    def export(self,job,destination,mode='A',cancel=None):
        with self.lock:
            self._intact()
            if mode=='B':return self.export_b(job,destination,cancel)
            if mode!='A': raise Blocked('B_UNAVAILABLE: current Studio importer admits installed catalogue digest only; new package/mapping/guard import contract unavailable')
            row,before,expected=self.bound(job); report=self.report(job)
            if row['payload']['profile']==studio_b.PROFILE:raise Blocked('A_UNAVAILABLE_FOR_CLOSED_JSON_B_PROFILE')
            if row['state']!='READY_STATIC_EXPORT' or report['status']!='PASS_STATIC_DELIVERY' or report['revision']!=self.boot or report['candidate_hash']!=tree_digest(expected) or inventory(self.folder(job)/'candidate')!=expected or report.get('security_review',{}).get('status') not in ('REVIEWED','NOT_RUN'): raise Blocked('EXPORT_RECHECK_REQUIRED')
            source_admission=profile.detect(before,row['payload'].get('entry'))
            tool_source=source_admission['profile'] in profile.SOURCE_PROFILES
            destination=self.export_destination(destination)
            self.checkpoint(cancel); attempt=None
            try:
                receipt={'schema':'foundry-studio-handoff/0.14-proposed','producer_version':'0.14-candidate','package_mode':'A','verification_kind':'owned_ir_simulation','source_tree_sha256':row['source_hash'],'source_platform':'LangGraph Python','source_version':profile.VERSION,'candidate_tree_sha256':tree_digest(expected),'agent_version':toml_version(before),'code_revision':self.boot,'task':{'input_contract':'input: string'},'acceptance':{'native_sdk_execution':'NOT_RUN','oracle':'authored fixtures only'},'model':None,'configuration':{'max_input_chars':row['payload']['limit']},'tools':[],'result':{'status':report['status']},'observed_at':report['observed_at'],'potential_cost':{'new_model_calls':0,'future_native_execution':'not estimated'},'evidence':{'report_sha256':row['report_hash']},'mapping':{'B':'BLOCKED_PENDING_CONSUMER_CONTRACT'},'consumer_contract_version':None,'consumer_import_status':'NOT_RUN'}
                receipt['evaluation_record']={'schema':'foundry-evaluation-record/0.14-producer-proposed','input_task':{'contract':'messages: list (each human message content: string)' if source_admission.get('sealed',{}).get('input_mode')=='messages' else 'inputs: '+', '.join(source_admission['sealed']['input_keys'])+' (each a string)' if source_admission.get('sealed',{}).get('input_mode')=='keys' else 'input: string','caseset_sha256':digest(facilities.reference('oracle.json') if row['payload']['profile']==facilities.PROFILE else before.get('fixtures.json',b'[]'))},'success_criteria':{'authored_fixture_oracle':'equivalent','native_sdk_execution':'NOT_RUN','business_quality':'NOT_MEASURED'},'model':{'provider':None,'exact_version':None,'status':'NOT_APPLICABLE_NO_MODEL_CALL'},'config':{'hash':digest(canonical({'max_input_chars':row['payload']['limit']})),'artifact_revision':row['plan_hash']},'tools':[],'code_agent_version':{'agent_version':toml_version(before),'source_revision':row['source_hash'],'candidate_revision':tree_digest(expected),'producer_revision':self.boot},'result':{'artifact_refs':['verification.json'],'sha256':row['report_hash'],'status':report['status']},'time':{'actual_duration_seconds':report['delivery_duration_seconds'],'scope':'Foundry static delivery and owned-IR fixture checks including local analysis adapters; not native agent execution','observed_at':report['observed_at'],'human_edit_time':'NOT_MEASURED'},'cost':{'actual_observation':'NOT_MEASURED','currency':None,'model_calls':0},'source':{'platform':'LangGraph Python','platform_version':profile.VERSION,'execution_id':report['verification_id'],'source_revision':row['source_hash']},'actual_vs_simulation':'owned_ir_simulation; native_sdk_not_run','verification_level':'STATIC_DELIVERY_AND_AUTHORED_OWNED_IR','provenance':{'oracle':'authored fixtures; not authenticated production tasks','approval_transferred':False,'studio_import':'NOT_RUN','package_importability':'not an aithor-capability-pack/v1 catalog export'}}
                facility=row['payload']['profile']==facilities.PROFILE
                if facility:
                    receipt['verification_kind']='owned_exact_document_simulation'
                    receipt['task']['input_contract']='exact dict input:string, maximum 1024; existing boundary unchanged'
                    receipt['evaluation_record']['input_task']['contract']=receipt['task']['input_contract']
                    receipt['evaluation_record']['success_criteria']['authored_fixture_oracle']='A preserved plus exact reviewed B document addition'
                    receipt['evaluation_record']['provenance']['oracle']='prior authored facilities task; not customer validation'
                if tool_source:
                    receipt['source_platform']=source_admission['platform'];receipt['source_version']=source_admission['version']
                    receipt['task']['input_contract']=profile.source_backend(before).input_contract(row['payload']['limit'])
                    receipt['evaluation_record']['input_task']['contract']=receipt['task']['input_contract']
                    receipt['evaluation_record']['source'].update(platform=source_admission['platform'],platform_version=source_admission['version'])
                if source_admission['profile'] in (profile.sealed_profile.PROFILE,profile.sdk_entry_profile.PROFILE):
                    # Sealed nodes may call a model or tools: record that they exist and were not inspected, never "no model call".
                    sealed=source_admission['sealed']
                    receipt['verification_kind']='static_structure_preservation_sealed_nodes'
                    receipt['tools']=[{'node':name,'kind':node['kind'],'findings':node['findings'],'behavior':node['behavior']} for name,node in sealed['nodes'].items()]
                    receipt['tools']+=[{'module':name,'kind':'sealed','findings':m['findings'],'behavior':m['behavior']} for name,m in sealed['extra_modules'].items()] if source_admission['profile']==profile.sdk_entry_profile.PROFILE else []
                    if sealed.get('input_mode')=='keys':receipt['task']['input_contract']=dict(receipt['task']['input_contract'],logical_input='dict of text inputs: '+', '.join(sealed['input_keys']));receipt['evaluation_record']['input_task']['contract']='inputs: '+', '.join(sealed['input_keys'])+' (each a string)'
                    receipt['acceptance']['oracle']='authored inputs only; sealed node outputs are not predicted'
                    receipt['evaluation_record']['model']={'provider':None,'exact_version':None,'status':'SEALED_NOT_INSPECTED'}
                    receipt['evaluation_record']['tools']=receipt['tools']
                    receipt['evaluation_record']['success_criteria']['authored_fixture_oracle']='NOT_EVALUATED: sealed nodes'
                    receipt['evaluation_record']['cost']['model_calls']='NOT_MEASURED'
                    receipt['evaluation_record']['verification_level']='STATIC_STRUCTURE_PRESERVATION_SEALED_NODES'
                    receipt['evaluation_record']['actual_vs_simulation']='no simulation of sealed nodes; native_sdk_not_run'
                if 'agent_policy' in report:
                    receipt['task']['agent_policy'] = report['agent_policy']
                if 'max_turns' in report:
                    receipt['task']['max_turns'] = report['max_turns']
                if 'output_guard' in report:
                    receipt['task']['output_guard'] = report['output_guard']
                # Runtime policy: derived from reviewed facts, bound by the manifest below, unsigned and not enforced here.
                policy_files=runtime_policy.build(source_admission,row['payload']['limit'],original_tree=tree_digest(before),candidate_tree=tree_digest(expected),
                    producer_revision=self.boot,plan_sha256=digest(canonical(row['payload'])),report_sha256=digest(canonical(report)),pyproject=expected['pyproject.toml'],
                    input_rules=row['payload'].get('input_rules'),output_guard=report.get('output_guard'),max_turns=report.get('max_turns'),agent_policy=report.get('agent_policy'),shield_review=report['security_review']['status'])
                policy_sha256=json_bytes(policy_files[runtime_policy.POLICY_FILE])['sha256']
                receipt['runtime_policy']={'file':runtime_policy.POLICY_FILE,'sha256':policy_sha256,'signing_request':runtime_policy.REQUEST_FILE,'signature_status':runtime_policy.SIGNATURE_STATUS,'enforcement':runtime_policy.ENFORCEMENT}
                files={'source/'+k:v for k,v in expected.items()}
                files.update({'original/'+k:v for k,v in before.items()})
                files.update(policy_files)
                files.update({'verification.json':canonical(report),'handoff.json':canonical(receipt),'plan.json':canonical(row['payload']),'README.md':(facilities.EXPORT_README if facility else profile.source_backend(before).EXPORT_README if tool_source else EXPORT_README).encode()})
                if facility:files['task-oracle.json']=facilities.reference('oracle.json')
                files['manifest.json']=canonical({'schema':facilities.PACKAGE_SCHEMA if facility else getattr(profile.source_backend(before),'PACKAGE_SCHEMA','foundry-independent-sdk-tool-source/1') if tool_source else 'foundry-independent-langgraph-source/1','mode':'A','files':{k:digest(v) for k,v in files.items()},'producer_revision':self.boot,'approval_authority':'not transferable; no exported file can grant approval'})
                check_export_budget(files)
                attempt=self.begin_export(row,destination,'A')
                write_blobs(destination,files)
                self.checkpoint(cancel)
                if inventory(destination)!=files: raise Blocked('EXPORT_BYTES_CHANGED')
                self.bound(job)
                # The seven consumer pins, taken from the bytes just written and verified; an SDK check uses these, never pins read from the package.
                pins={'manifest_sha256':digest(files['manifest.json']),'tree_sha256':tree_digest(files),'producer_revision':self.boot,'original_tree':tree_digest(before),'candidate_tree':tree_digest(expected),'plan_sha256':digest(files['plan.json']),'report_sha256':digest(files['verification.json'])}
                with self.db:
                    self.db.execute('UPDATE jobs SET state=?,export_path=?,export_pins=? WHERE id=?',('EXPORTED',str(destination),canonical(pins),job))
                    self.export_record(job,attempt,'COMMITTED',destination,'A',{'tree_sha256':pins['tree_sha256'],'pins':pins},commit=False)
                return {'path':str(destination),'tree_sha256':tree_digest(files),'mode':'A','native_sdk_execution':'NOT_RUN','runtime_policy_sha256':policy_sha256,'signature_status':runtime_policy.SIGNATURE_STATUS,'release_status':'NOT_RELEASABLE_UNTIL_ORG_SIGNATURE'}
            except Exception as exc:
                if attempt is not None: self.failed_export(job,attempt,destination,'A',exc)
                raise

    def export_b(self,job,destination,cancel=None):
        self._intact()
        row,before,expected=self.bound(job)
        if row['payload']['profile']!=studio_b.PROFILE:raise Blocked('B_UNAVAILABLE: Python guard/upper/lower do not have a lossless agreed mapping')
        self.require_approval(row) # A previous/exported/imported approval never admits this conversion.
        report=self.report(job)
        if row['state']!='READY_STATIC_EXPORT' or report['status']!='PASS_STATIC_DELIVERY' or report['revision']!=self.boot or report['candidate_hash']!=tree_digest(expected) or inventory(self.folder(job)/'candidate')!=expected or report.get('security_review',{}).get('status') not in ('REVIEWED','NOT_RUN'):raise Blocked('EXPORT_RECHECK_REQUIRED')
        # Fresh actual core check rather than trusting saved evidence.
        studio_b.recheck(before,expected,row['payload']['limit'])
        destination=self.export_destination(destination)
        self.checkpoint(cancel);attempt=self.begin_export(row,destination,'B')
        try:
            files,package_hash=studio_b.package(before,expected,row,report,self.boot)
            write_blobs(destination,files);self.checkpoint(cancel)
            if inventory(destination)!=files:raise Blocked('EXPORT_BYTES_CHANGED')
            studio_b.verify_package(files);self.bound(job);self.require_approval(row)
            with self.db:
                self.db.execute('UPDATE jobs SET state=?,export_path=? WHERE id=?',('EXPORTED',str(destination),job))
                self.export_record(job,attempt,'COMMITTED',destination,'B',{'tree_sha256':tree_digest(files),'package_sha256':package_hash},commit=False)
            return {'path':str(destination),'tree_sha256':tree_digest(files),'package_sha256':package_hash,'version':studio_b.VERSION,'mode':'B','Studio_import':'NOT_RUN'}
        except Exception as exc:self.failed_export(job,attempt,destination,'B',exc);raise

    # Installed-SDK check of a job's exported A package (Linux, sdk_delivery). run_sdk_check runs sdk_delivery.check with the
    # pins this ledger recorded at export, never pins read from the package; link_sdk_check records the result folder of a
    # separate run. A result belongs to a job only when the package tree and producer revision it names equal those pins.
    # Result files are not authenticated: the binding says which package a file names, observed_now is the file at display time.
    SDK_FILES=('SDK_DELIVERY_RECEIPT.json','SDK_DELIVERY_FAILURE.json','SDK_RUN_STARTED.json')
    def sdk_pins(self,job):
        row=self.get(job)
        from . import sdk_targets  # source profiles with a reviewed SDK target are checked; raw Python stays static delivery only
        if row['payload'].get('profile') in profile.SOURCE_PROFILES and sdk_targets.for_profile(row['payload'].get('profile')) is None:raise Blocked('SDK_CHECK_UNSUPPORTED_PROFILE: SDK source static delivery only; no attempt started')
        if row['payload'].get('profile')==facilities.PROFILE:raise Blocked('SDK_CHECK_UNSUPPORTED_PROFILE: facilities static delivery only; no attempt started')
        if row['payload'].get('profile')==studio_b.PROFILE:raise Blocked('SDK_CHECK_A_PACKAGE_ONLY')
        if not row['export_path']:raise Blocked('SDK_CHECK_NEEDS_EXPORTED_A_PACKAGE')
        if row['export_pins'] is None:raise Blocked('SDK_CHECK_UNAVAILABLE_EXPORT_PINS_UNRECORDED')
        return row,row['export_pins']
    def sdk_result(self,folder):
        folder=Path(folder).absolute()
        if not folder.is_dir():raise Blocked('SDK_RESULT_FOLDER_MISSING')
        no_link(folder)
        present=[name for name in self.SDK_FILES if os.path.lexists(folder/name)]
        if not present:raise Blocked('SDK_RESULT_NOT_FOUND')
        if self.SDK_FILES[0] in present and self.SDK_FILES[1] in present:raise Blocked('SDK_RESULT_AMBIGUOUS')
        name=present[0];raw=read_file(folder/name);texts=lambda v:type(v) is list and all(type(x) is str for x in v)
        try:
            data=json_bytes(raw);package=data['package']
            result={'file':str(folder/name),'file_sha256':digest(raw),'tree_sha256':package['tree_sha256'],'producer_revision':package['producer_revision'],'findings':[],'qualifications':[],'code':None}
            if name=='SDK_DELIVERY_RECEIPT.json':
                # A completed run is a pass with no findings or a named SDK_* mismatch with findings; outcome names this record reserves for other kinds are refused.
                ok=data['schema']=='foundry-installed-sdk-delivery-check/1' and data['native_sdk_execution']=='RUN_COMPLETED' and texts(data['findings']) and texts(data['qualifications']) and type(data['status']) is str and ((data['status']=='PASS_INSTALLED_SDK_FIXTURES' and not data['findings']) or (re.fullmatch('SDK_[A-Z_]+',data['status']) is not None and data['status'] not in ('SDK_RUN_FAILED_AFTER_START',) and bool(data['findings'])))
                result.update(outcome=data['status'],native_sdk_execution='RUN_COMPLETED',findings=data['findings'],qualifications=data['qualifications'])
            elif name=='SDK_DELIVERY_FAILURE.json':
                ok=data['schema']=='foundry-installed-sdk-delivery-check/1' and data['status']=='SDK_RUN_FAILED_AFTER_START' and data['native_sdk_execution']=='STARTED_RESULT_NOT_CONFIRMED' and type(data['code']) is str
                result.update(outcome='SDK_RUN_FAILED_AFTER_START',native_sdk_execution='STARTED_RESULT_NOT_CONFIRMED',code=data['code'])
            else:  # the start marker alone: the check started and left no final receipt
                ok=data['schema']=='foundry-installed-sdk-delivery-start/1' and data['native_sdk_execution']=='STARTED_RESULT_NOT_CONFIRMED'
                result.update(outcome='STARTED_RESULT_NOT_CONFIRMED',native_sdk_execution='STARTED_RESULT_NOT_CONFIRMED')
        except (Blocked,KeyError,TypeError,ValueError):ok=False
        if not ok or not all(type(result[k]) is str and re.fullmatch('[0-9a-f]{64}',result[k]) for k in ('tree_sha256','producer_revision')):raise Blocked('SDK_RESULT_MALFORMED: '+name)
        if name=='SDK_DELIVERY_RECEIPT.json':
            from . import sdk_delivery  # imported on use, as in run_sdk_check
            # The status is not taken on its word: the receipt's own records (denied attempts, failed loads or cases, exit code) must agree with it.
            try:why=sdk_delivery.receipt_contradiction(data)
            except (KeyError,TypeError,ValueError,AttributeError):why='records malformed'
            if why:raise Blocked('SDK_RESULT_CONTRADICTORY: '+why)
            for key in ('comparison', 'workspace_observation', 'output_guard'):
                if key in data: result[key] = data[key]
        return result
    def sdk_bind(self,pins,result):
        if (result['tree_sha256'],result['producer_revision'])!=(pins['tree_sha256'],pins['producer_revision']):raise Blocked('SDK_RESULT_FOR_OTHER_PACKAGE')
    def _bind_output_guard(self,row,result):
        if result['native_sdk_execution']=='RUN_COMPLETED' and result.get('output_guard')!=row['payload'].get('output_guard'):
            raise Blocked('SDK_RESULT_FOR_OTHER_PACKAGE')
    def sdk_record(self,job,attempt,event,folder,result=None,**detail):
        fields={k:v for k,v in (result or {}).items() if k in ('outcome','native_sdk_execution','code','findings','qualifications','comparison','workspace_observation','output_guard','tree_sha256','producer_revision')}
        with self.db:ledger_chain.append(self.db,'installed_sdk_checks',(job,attempt,event,str(folder),(result or {}).get('file'),(result or {}).get('file_sha256'),json.dumps(dict(fields,**detail),sort_keys=True,ensure_ascii=False),datetime.datetime.now(datetime.timezone.utc).isoformat()))
    def run_sdk_check(self,job,venv,wheelhouse,cancel=None):
        from . import sdk_delivery  # imported on use: consumer (imported by sdk_delivery) depends on this module
        with self.lock:
            self._intact()
            row,pins=self.sdk_pins(job);self.checkpoint(cancel)
            if not str(venv).strip() or not str(wheelhouse).strip():raise Blocked('SDK_ENVIRONMENT_NOT_CHOSEN')
            presence = self._present('Foundry run_sdk_check ' + job + ' ' + pins['tree_sha256'][:16])
            self._intact()
            self.checkpoint(cancel)
            base=self.root/'sdk-checks';base.mkdir(exist_ok=True);no_link(base);(base/job).mkdir(exist_ok=True);no_link(base/job)
            attempt=uuid.uuid4().hex;output=base/job/attempt
            # Recorded before check() starts: a STARTED row without a RESULT row stays unconfirmed and is never resolved from the folder.
            self.sdk_record(job,attempt,'STARTED',output,human_presence=presence,source='gui_run',venv=str(Path(venv).absolute()),wheelhouse=str(Path(wheelhouse).absolute()))
            try:
                try:sdk_delivery.check(row['export_path'],pins,venv,wheelhouse,output)
                except sdk_delivery.StartedFailure:result=self.sdk_result(output)
                except Blocked as exc:result={'outcome':'REJECTED','native_sdk_execution':'NOT_RUN','code':str(exc)}
                else:result=self.sdk_result(output)
                if result['outcome']!='REJECTED':self.sdk_bind(pins,result);self._bind_output_guard(row,result)  # the folder's files are read back, so they are bound like a linked folder
            except Exception as exc:  # check, read-back or binding failed: the attempt stays unconfirmed with this text
                self.sdk_record(job,attempt,'ERROR',output,source='gui_run',error=type(exc).__name__+': '+str(exc));raise
            self.sdk_record(job,attempt,'RESULT',output,result,source='gui_run')
            return self.sdk_checks(job)[-1]
    def preview_container(self, job, confirmation, review_token, cancel=None):
        """Consent to one isolated check only. Retire the old review even if the check fails."""
        from . import sealed_container
        with self.lock:
            self._intact()
            row, before, candidate = self.bound(job)
            plan = row['payload']
            if row['ledger_state'] != 'REVIEW_REQUIRED' or not self.in_time(row):
                raise Blocked('APPROVAL_STATE_OR_EXPIRY')
            if plan['profile'] not in (sealed_container.PROFILE, profile.PROFILE):
                raise Blocked('CONTAINER_CHECK_SEALED_SDK_ONLY')
            if plan['checks']['security_review']['status'] != 'REVIEWED':
                raise Blocked('PREVIEW_REQUIRES_SECURITY_REVIEW')
            if 'dynamic_preview' in plan['checks']:
                raise Blocked('ALREADY_PREVIEWED')
            if confirmation != 'RUN ' + row['plan_hash']:
                raise Blocked('EXACT_RUN_CONFIRMATION_REQUIRED')
            if not review_token or self.reviews.get(job) != (review_token, row['plan_hash']):
                raise Blocked('REVIEW_TOKEN_REQUIRED')
            if not sealed_container.docker_ready():
                raise Blocked('CONTAINER_UNAVAILABLE')
            facts = ({'framework': 'langgraph', 'exact_graph': True} if plan['profile'] == profile.PROFILE
                     else profile.detect(before, plan.get('entry'))['entry_facts'])
            req = tomllib.loads(before['pyproject.toml'].decode())['project'].get('dependencies', [])
            requirements = sealed_container.requirements_of(req)
            self.checkpoint(cancel)
            presence = self._present('Foundry preview ' + job + ' ' + row['plan_hash'][:16])
            import tempfile
            with tempfile.TemporaryDirectory(dir=self.folder(job)) as tmp:
                staged = Path(tmp) / 'candidate'
                write_blobs(staged, candidate)
                checked = security_review.recheck(plan['checks']['security_review'],
                                                  no_authority(cores.shield(staged)), plan['profile'])
                if checked['status'] != 'REVIEWED' or inventory(staged) != candidate:
                    raise Blocked('PREVIEW_REQUIRES_SECURITY_REVIEW')
            self._intact()
            renewed, _, _ = self.bound(job)
            if renewed['plan_hash'] != row['plan_hash'] or not self.in_time(row):
                raise Blocked('APPROVAL_STATE_OR_EXPIRY')
            # No write to the input, no export, no approval token usable after a run.
            self.reject(job)
            attempt = uuid.uuid4().hex
            folder = self.root / 'sdk-checks' / job / attempt
            no_link(self.root)
            for parent in (folder.parent.parent, folder.parent):
                parent.mkdir(exist_ok=True)
                no_link(parent)
            pins = dict(tree_sha256=plan['candidate_hash'], candidate_tree=plan['candidate_hash'],
                        producer_revision=plan['revision'])
            self.sdk_record(job, attempt, 'STARTED', folder, source='preview', human_presence=presence,
                            reviewed_plan=row['plan_hash'])
            try:
                result = sealed_container.check_source(candidate, plan, pins, facts, plan['limit'], requirements, folder, cancel, preview=True)
                self.sdk_record(job, attempt, 'RESULT', folder, result, source='preview')
            except Exception as exc:
                self.sdk_record(job, attempt, 'ERROR', folder, source='preview', error=type(exc).__name__)
                raise
            if (result['outcome'] != 'GUARD_OBSERVED_IN_CONTAINER'
                    or result['native_sdk_execution'] != 'RUN_IN_CONTAINER_NO_NETWORK'
                    or result['tree_sha256'] != plan['candidate_hash'] or result['producer_revision'] != self.boot
                    or result['findings']):
                raise Blocked('PREVIEW_FAILED: ' + result['outcome'])
            self._intact()
            renewed, _, _ = self.bound(job)
            if renewed['plan_hash'] != row['plan_hash']:
                raise Blocked('PLAN_OR_EVIDENCE_CHANGED')
            self.checkpoint(cancel)
            if not self.in_time(row):
                raise Blocked('APPROVAL_STATE_OR_EXPIRY')
            evidence = dict(previous_job=job, previous_plan=row['plan_hash'], attempt=attempt,
                            candidate_hash=plan['candidate_hash'], outcome=result['outcome'],
                            result_sha256=result['file_sha256'], image=result['image'],
                            dependencies_sha256=digest(read_file(folder / 'dependencies.json')),
                            preview_execution=result['native_sdk_execution'], release_authorized=False,
                            observations=result['child']['effects'])
            new = uuid.uuid4().hex
            next_plan = dict(plan, job=new, checks=dict(plan['checks'], dynamic_preview=evidence))
            destination = self.folder(new)
            destination.mkdir()
            write_blobs(destination / 'snapshot', before)
            return self._store_review(next_plan, destination, row['source'])

    def run_container_check(self,job,cancel=None):
        """Container check of an exported sealed SDK agent (sealed_container); recorded like an installed-SDK check run here."""
        from . import sealed_container
        with self.lock:
            self._intact()
            row=self.get(job)
            if row['payload'].get('profile')!=sealed_container.PROFILE:raise Blocked('CONTAINER_CHECK_SEALED_SDK_ONLY: only sealed SDK agent packages are checked in a container')
            if not row['export_path']:raise Blocked('SDK_CHECK_NEEDS_EXPORTED_A_PACKAGE')
            if row['export_pins'] is None:raise Blocked('SDK_CHECK_UNAVAILABLE_EXPORT_PINS_UNRECORDED')
            pins=row['export_pins'];self.checkpoint(cancel)
            package=inventory(row['export_path']);original={k[len('original/'):]:v for k,v in package.items() if k.startswith('original/')}
            if tree_digest(original)!=pins['original_tree']:raise Blocked('CONTAINER_CHECK_PACKAGE_CHANGED: original/ is not the reviewed input')
            facts=profile.detect(original,row['payload'].get('entry'))['entry_facts']  # static, as at review; nothing is imported here
            requirements=list(tomllib.loads(original['pyproject.toml'].decode('utf-8'))['project'].get('dependencies',[]))
            presence = self._present('Foundry run_container_check ' + job + ' ' + pins['tree_sha256'][:16])
            self._intact()
            self.checkpoint(cancel)
            base=self.root/'sdk-checks';base.mkdir(exist_ok=True);no_link(base);(base/job).mkdir(exist_ok=True);no_link(base/job)
            attempt=uuid.uuid4().hex;output=base/job/attempt
            self.sdk_record(job,attempt,'STARTED',output,human_presence=presence,source='container_run')
            try:
                try:result=sealed_container.check(row['export_path'],pins,facts,row['payload']['limit'],requirements,output,cancel)
                except Blocked as exc:result={'outcome':'REJECTED','native_sdk_execution':'NOT_RUN','code':str(exc)}
            except Exception as exc:
                self.sdk_record(job,attempt,'ERROR',output,source='container_run',error=type(exc).__name__+': '+str(exc));raise
            self.sdk_record(job,attempt,'RESULT',output,result,source='container_run')
            return self.sdk_checks(job)[-1]
    def link_sdk_check(self,job,folder):
        with self.lock:
            self._intact()
            row,pins=self.sdk_pins(job);result=self.sdk_result(folder);self.sdk_bind(pins,result);self._bind_output_guard(row,result)
            known=[c for c in self.sdk_checks(job) if (c.get('file'),c.get('file_sha256'))==(result['file'],result['file_sha256'])]
            if known:return known[-1]  # the same file bytes are already recorded for this job
            self.sdk_record(job,uuid.uuid4().hex,'LINKED',Path(folder).absolute(),result,source='linked_folder')
            return self.sdk_checks(job)[-1]
    def sdk_checks(self,job,observe=True):
        self.folder(job);attempts={}
        for r in self.db.execute('SELECT attempt,event,folder,file,file_sha256,detail,at FROM installed_sdk_checks WHERE job=? ORDER BY seq',(job,)).fetchall():
            view=attempts.setdefault(r['attempt'],{'attempt':r['attempt'],'folder':r['folder'],'started_at':r['at'],'events':[]})
            view['events'].append(r['event']);view.update(json.loads(r['detail']) if r['detail'] else {})
            if r['event'] in ('RESULT','LINKED'):view.update(file=r['file'],file_sha256=r['file_sha256'],at=r['at'])
        result=[]
        for view in attempts.values():
            if 'outcome' not in view:view.update(outcome='STARTED_RESULT_NOT_CONFIRMED',native_sdk_execution='STARTED_RESULT_NOT_CONFIRMED',reason='NO_RECORDED_RESULT')
            if observe and view.get('file'):view['observed_now']=observe_file(view['file'],view['file_sha256'])
            result.append(view)
        return result

def observe_file(path,expected):
    """The file at display time: UNCHANGED/CHANGED against the recorded sha256, ABSENT or UNREADABLE. Not authenticity."""
    try:raw=read_file(path)
    except FileNotFoundError:return 'ABSENT'
    except (OSError,Blocked):return 'UNREADABLE'
    return 'UNCHANGED' if digest(raw)==expected else 'CHANGED'

def toml_version(blobs):
    import tomllib
    return tomllib.loads(blobs['pyproject.toml'].decode())['project']['version']

EXPORT_README='''# Independent LangGraph source candidate

Mode A. source/ is the modified agent; original/ preserves the admitted snapshot.
No Foundry or Studio dependency is needed by source/. Python + pinned LangGraph
1.2.14 and its separately licensed dependencies are needed to run it. This delivery
did NOT install dependencies, import uploaded Python, execute LangGraph, establish
OS isolation or verify clean-host installation. verification.json records only
static wiring and authored fixtures interpreted by the bounded Foundry evaluator.

For a trusted operator's separately approved environment: install the project's
declared dependency into a new venv, then use the LangGraph graph configured in
source/langgraph.json. Such installation/execution was not performed here. Do not
run untrusted source merely because this static delivery passed. Business state
input/answer is preserved; non-string/overlong input now raises ValueError.

The guard covers ordinary input, which enters through START. A caller that may pass
Command(goto=...) as the graph input starts a node directly, beside the guard, and
calling a node function skips it too. Accept only ordinary input from untrusted callers.

To recover, retain this package and select Recover in Foundry to quarantine its
owned candidate. Original input is never overwritten. Recovery does not revoke or
delete an already exported copy. B Studio conversion/import remains unavailable.
No account credentials, signing keys, model calls or ongoing monitoring included.
'''
