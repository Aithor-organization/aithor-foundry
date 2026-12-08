"""Linux ownership regression: real child termination, no SDK/models/display.
Child gates delay real Engine operations; injected query errors are labelled below.
"""
import contextlib
import hashlib,json,os,select,signal,sqlite3,subprocess,sys,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from .engine import Engine
from .dependencies import Blocked,canonical,inventory,tree_digest
from . import workspace_lease as leases
from .tests import fixtures

LINUX=sys.platform.startswith('linux')
def owned_handle(p):
    """Linux: pidfd (no PID-reuse window). macOS: the unreaped Popen child itself."""
    return os.pidfd_open(p.pid) if LINUX else None
def kill_owned(p,fd):
    if fd is not None:signal.pidfd_send_signal(fd,signal.SIGKILL,None,0)
    else:p.kill()  # unreaped child: its PID cannot be reused before wait()
def close_owned(fd):
    if fd is not None:os.close(fd)

CHILD=r'''
import json,os,signal,sys
from pathlib import Path
from platform_candidate_v014 import engine,sdk_delivery
from platform_candidate_v014.tests import fixtures
root=Path(sys.argv[1]);mode=sys.argv[2];e=engine.Engine(root/'store');source=fixtures(root)
row=e.prepare(source);job=row['id'];e.approve(job,'APPROVE '+row['plan_hash'],e.review(job)['token'])
def ready():
 print(json.dumps({'pid':os.getpid(),'job':job,'lease':e.lease}),flush=True)
 while True:signal.pause()
if mode=='apply':
 real=engine.write_blobs
 def gated(destination,blobs):
  real(destination,blobs)
  if Path(destination).name=='staging':ready()
 engine.write_blobs=gated;e.apply(job)
elif mode=='sdk':
 e.apply(job);e.verify(job);e.export(job,root/'package')
 sdk_delivery.check=lambda *a,**k:ready()
 e.run_sdk_check(job,root/'unused-venv',root/'unused-wheelhouse')
else:ready()
'''

@unittest.skipUnless(LINUX or sys.platform=='darwin','Linux/macOS kernel lease tests')
class LinuxWorkspaceLease(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.work=self.root/'store';self.children=[]
    def tearDown(self):
        for p,fd in self.children:self.stop(p,fd)
        self.temp.cleanup()
    def child(self,mode):
        env=dict(os.environ);env['PYTHONDONTWRITEBYTECODE']='1'
        p=subprocess.Popen([sys.executable,'-B','-c',CHILD,str(self.root),mode],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
        fd=owned_handle(p)
        self.children.append((p,fd))
        self.assertTrue(select.select([p.stdout],[],[],20)[0],'fixture child did not reach gate')
        line=p.stdout.readline()
        if not line:self.fail('child exited: '+p.stderr.read().decode())
        ready=json.loads(line);self.assertEqual(ready['pid'],p.pid);print('OWNED_CHILD_READY '+json.dumps(ready),flush=True);return p,fd,ready
    @staticmethod
    def stop(p,fd):
        if p.poll() is None:kill_owned(p,fd);p.wait(timeout=10)
        close_owned(fd);p.stdout.close();p.stderr.close()
    def terminate(self,p,fd):
        kill_owned(p,fd);self.assertEqual(p.wait(timeout=10),-9);print('OWNED_CHILD_REAPED '+str(p.pid)+' -9',flush=True)
    def tree(self):
        return {str(p.relative_to(self.work)):hashlib.sha256(p.read_bytes()).hexdigest() for p in self.work.rglob('*') if p.is_file()}
    def archived(self,raw):
        records=list((self.work/'platform-owner-history').glob('*.json'));self.assertEqual(len(records),1)
        got=json.loads(records[0].read_bytes());self.assertEqual(bytes.fromhex(got['owner_bytes_hex']),raw)
        self.assertIn(got['death_proof'],('pidfd_ESRCH','pidfd_exited') if LINUX else ('kill_ESRCH',))
    def test_real_stop_during_apply_reopens_unknown_and_quarantines_without_reapply(self):
        p,fd,r=self.child('apply');old=(self.work/'platform-owner.json').read_bytes()
        staging=self.work/'jobs'/r['job']/'staging';before=inventory(staging);source=inventory(self.root/'input')
        self.terminate(p,fd);e=Engine(self.work)
        try:
            self.assertEqual(e.get(r['job'])['state'],'UNKNOWN_RECOVERY_REQUIRED');self.assertEqual(e.approvals,{})
            with self.assertRaisesRegex(Blocked,'APPROVAL_UNAVAILABLE'):e.apply(r['job'])
            recovery=e.recover(r['job']);self.assertEqual(recovery['state'],'RECOVERED_CANDIDATE_QUARANTINED')
            self.assertEqual(len(recovery['paths']),1);self.assertEqual(inventory(recovery['paths'][0]),before)
            self.assertEqual(inventory(self.root/'input'),source);self.assertFalse(staging.exists())
            origins=e.db.execute("SELECT detail FROM recovery_log WHERE event='ORIGIN'").fetchall()
            self.assertTrue(any('interrupted_APPLYING' in x[0] for x in origins));self.archived(old)
        finally:e.close()
    def test_real_stop_before_sdk_preserves_started_without_running_or_resolving(self):
        p,fd,r=self.child('sdk');self.terminate(p,fd)
        with contextlib.closing(sqlite3.connect(self.work/'platform-ledger.sqlite')) as db:before=db.execute('SELECT * FROM installed_sdk_checks').fetchall()
        package=inventory(self.root/'package');e=Engine(self.work)
        try:
            checks=e.sdk_checks(r['job']);self.assertEqual(len(checks),1)
            self.assertEqual(checks[0]['outcome'],'STARTED_RESULT_NOT_CONFIRMED');self.assertEqual(checks[0]['events'],['STARTED'])
            self.assertEqual(e.db.execute('SELECT * FROM installed_sdk_checks').fetchall()[0]['attempt'],checks[0]['attempt'])
            self.assertEqual([tuple(x) for x in e.db.execute('SELECT * FROM installed_sdk_checks')],before)
            self.assertFalse(Path(checks[0]['folder']).exists());self.assertEqual(inventory(self.root/'package'),package)
            self.assertEqual(e.get(r['job'])['state'],'EXPORTED')
        finally:e.close()
    def test_live_other_process_and_same_process_both_block(self):
        p,fd,r=self.child('idle')
        with self.assertRaisesRegex(Blocked,'WORKSPACE_BUSY_OR_OWNER_UNKNOWN'):Engine(self.work)
        self.terminate(p,fd);e=Engine(self.work)
        try:
            with self.assertRaisesRegex(Blocked,'WORKSPACE_BUSY_OR_OWNER_UNKNOWN'):Engine(self.work)
        finally:e.close()
    def test_normal_close_keeps_stable_lock_inode_and_reopens(self):
        e=Engine(self.work);ino=(self.work/'platform-owner.lock').stat().st_ino;e.close()
        self.assertFalse((self.work/'platform-owner.json').exists());e=Engine(self.work);e.close()
        self.assertEqual((self.work/'platform-owner.lock').stat().st_ino,ino)
    def stale(self):
        e=Engine(self.work);owner=dict(e.lease);e.close();owner['pid']=2147483647
        (self.work/'platform-owner.json').write_bytes(canonical(owner));return owner
    def test_reused_live_pid_blocks_even_when_kernel_lock_is_free(self):
        owner=self.stale();owner['pid']=os.getpid();(self.work/'platform-owner.json').write_bytes(canonical(owner));before=self.tree()
        with self.assertRaisesRegex(Blocked,'PID live or reused'):Engine(self.work)
        self.assertEqual(self.tree(),before)
    def test_foreign_boot_or_namespace_scope_blocks(self):
        owner=self.stale();owner['scope']='0'*64;(self.work/'platform-owner.json').write_bytes(canonical(owner));before=self.tree()
        with self.assertRaisesRegex(Blocked,'owner scope differs'):Engine(self.work)
        self.assertEqual(self.tree(),before)
    @unittest.skipUnless(LINUX,'pidfd is Linux-only')
    def test_denied_or_unsupported_pidfd_never_reclaims_simulated_queries(self):
        self.stale();before=self.tree()
        for error in (PermissionError('injected denied query'),OSError(38,'injected unsupported')):
            with patch.object(leases.os,'pidfd_open',side_effect=error),self.assertRaisesRegex(Blocked,'pidfd query unavailable'):Engine(self.work)
            self.assertEqual(self.tree(),before)
    @unittest.skipUnless(sys.platform=='darwin','macOS kill(pid, 0) death proof')
    def test_denied_pid_query_never_reclaims_simulated_query(self):
        self.stale();before=self.tree()
        with patch.object(leases.os,'kill',side_effect=PermissionError('injected denied query')),self.assertRaisesRegex(Blocked,'PID query denied'):Engine(self.work)
        self.assertEqual(self.tree(),before)
    def test_legacy_stale_lease_stays_blocked_but_snapshot_is_read_only(self):
        e=Engine(self.work);source=fixtures(self.root);job=e.prepare(source)['id'];e.close()
        (self.work/'platform-owner.json').write_bytes(canonical({'pid':2147483647,'instance':'legacy'}));before=self.tree()
        with self.assertRaisesRegex(Blocked,'legacy or malformed'):Engine(self.work)
        report=leases.inspect_workspace(self.work);self.assertEqual(report['jobs'][0]['id'],job);self.assertTrue(report['read_only'])
        self.assertEqual(self.tree(),before)
    def test_inspector_refuses_journal_without_touching_it(self):
        e=Engine(self.work);e.close();(self.work/'platform-ledger.sqlite-wal').write_bytes(b'owned synthetic WAL marker');before=self.tree()
        with self.assertRaisesRegex(Blocked,'journal/WAL'):leases.inspect_workspace(self.work)
        self.assertEqual(self.tree(),before)
    def test_initializer_failure_releases_own_lock_and_lease(self):
        with patch('platform_candidate_v014.engine.sqlite3.connect',side_effect=sqlite3.OperationalError('injected open failure')):
            with self.assertRaises(sqlite3.OperationalError):Engine(self.work)
        self.assertFalse((self.work/'platform-owner.json').exists());e=Engine(self.work);e.close()
    def test_other_platform_dispatch_preserves_legacy_contract_simulation_only(self):
        with patch('platform_candidate_v014.engine.sys.platform','win32'):
            e=Engine(self.work)
            try:self.assertEqual(set(e.lease),{'pid','instance'});self.assertFalse((self.work/'platform-owner.lock').exists())
            finally:e.close()
    def test_lock_symlink_refused_without_target_modification(self):
        self.work.mkdir();target=self.root/'untouched';target.write_bytes(b'preserve');(self.work/'platform-owner.lock').symlink_to(target)
        with self.assertRaises((OSError,Blocked)):Engine(self.work)
        self.assertEqual(target.read_bytes(),b'preserve')
    def test_legacy_writer_appearing_at_publication_is_never_overwritten(self):
        real_publish=leases.publish_exclusive;legacy=canonical({'pid':os.getpid(),'instance':'simulated older writer'})
        def raced_publish(source,target):
            Path(target).write_bytes(legacy)
            return real_publish(source,target)
        with patch.object(leases,'publish_exclusive',side_effect=raced_publish),self.assertRaises(FileExistsError):Engine(self.work)
        self.assertEqual((self.work/'platform-owner.json').read_bytes(),legacy)
        self.assertFalse((self.work/'platform-ledger.sqlite').exists())
    def test_simultaneous_new_openers_have_only_one_owner(self):
        gate=threading.Barrier(2);finish=threading.Event();out=[]
        def contender():
            gate.wait()
            try:e=Engine(self.work)
            except Blocked as exc:out.append(('blocked',str(exc)));return
            except Exception as exc:out.append(('error',repr(exc)));return
            try:out.append(('owner',e.lease['instance']));finish.wait()
            finally:e.close()
        threads=[threading.Thread(target=contender) for _ in range(2)]
        for t in threads:t.start()
        try:
            import time
            until=time.monotonic()+10
            while len(out)<2 and time.monotonic()<until:time.sleep(.01)
            self.assertEqual(sorted(x[0] for x in out),['blocked','owner'],out)
        finally:
            finish.set()
            for t in threads:t.join(timeout=10)
        self.assertFalse(any(t.is_alive() for t in threads))
    def test_failed_retirement_does_not_replace_old_owner(self):
        self.stale();old=(self.work/'platform-owner.json').read_bytes()
        with patch.object(leases,'sync_directory',side_effect=OSError('injected archive sync failure')),self.assertRaises(OSError):Engine(self.work)
        self.assertEqual((self.work/'platform-owner.json').read_bytes(),old)
        self.assertEqual(len(list((self.work/'platform-owner-history').glob('*.json'))),1)
    def test_inspector_rejects_unexpected_blob_without_serialization_error(self):
        e=Engine(self.work);source=fixtures(self.root);job=e.prepare(source)['id']
        with e.db:e.db.execute('UPDATE jobs SET export_path=? WHERE id=?',(b'injected malformed path',job))
        e.close();before=self.tree()
        with self.assertRaisesRegex(Blocked,'ROW_INVALID'):leases.inspect_workspace(self.work)
        self.assertEqual(self.tree(),before)

if __name__=='__main__':unittest.main(verbosity=2)
