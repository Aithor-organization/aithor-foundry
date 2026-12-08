"""Publication-failure regressions; only new owned stores/children, no SDK/model/UI."""
import contextlib,hashlib,json,os,select,signal,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from .engine import Engine
from .dependencies import Blocked,canonical
from . import workspace_lease as leases

LINUX=sys.platform.startswith('linux')
def owned_handle(p):
    """Linux: pidfd (no PID-reuse window). macOS: the unreaped Popen child itself."""
    return os.pidfd_open(p.pid) if LINUX else None
def kill_owned(p,fd):
    if fd is not None:signal.pidfd_send_signal(fd,signal.SIGKILL,None,0)
    else:p.kill()  # unreaped child: its PID cannot be reused before wait()
def close_owned(fd):
    if fd is not None:os.close(fd)

NEW_CHILD=r'''
import json,os,signal,sys
from pathlib import Path
from platform_candidate_v014 import workspace_lease as leases
from platform_candidate_v014.engine import Engine
root=Path(sys.argv[1]);real=leases.publish_exclusive
def gated(source,target):
 real(source,target)
 print(json.dumps({'pid':os.getpid(),'links':Path(target).stat().st_nlink}),flush=True)
 while True:signal.pause()
leases.publish_exclusive=gated
Engine(root)
'''

PAIR_CHILD=r'''
import fcntl,json,os,signal,sys,uuid
from pathlib import Path
from platform_candidate_v014.workspace_lease import scope,SCHEMA
from platform_candidate_v014.dependencies import canonical
root=Path(sys.argv[1]);fd=os.open(root/'platform-owner.lock',os.O_RDWR)
fcntl.flock(fd,fcntl.LOCK_EX)
owner={'schema':SCHEMA,'pid':os.getpid(),'instance':uuid.uuid4().hex,'scope':scope()}
temp=root/('platform-owner-'+uuid.uuid4().hex+'.tmp');temp.write_bytes(canonical(owner))
os.link(temp,root/'platform-owner.json')
print(json.dumps({'pid':os.getpid(),'temporary':str(temp),'links':temp.stat().st_nlink}),flush=True)
while True:signal.pause()
'''

@unittest.skipUnless(LINUX or sys.platform=='darwin','Linux/macOS publication')
class LeasePublication(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.work=self.root/'store';self.children=[]
        e=Engine(self.work);e.close()
    def tearDown(self):
        for p,fd in self.children:
            if p.poll() is None:kill_owned(p,fd);p.wait(timeout=10)
            close_owned(fd);p.stdout.close();p.stderr.close()
        self.temp.cleanup()
    def publication_crash(self,program,links):
        p=subprocess.Popen([sys.executable,'-B','-c',program,str(self.work)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        fd=owned_handle(p);self.children.append((p,fd))
        self.assertTrue(select.select([p.stdout],[],[],20)[0]);raw=p.stdout.readline()
        if not raw:self.fail(p.stderr.read().decode())
        event=json.loads(raw);self.assertEqual(event['pid'],p.pid);self.assertEqual(event['links'],links)
        print('OWNED_PUBLICATION_READY '+json.dumps(event),flush=True)
        kill_owned(p,fd);self.assertEqual(p.wait(timeout=10),-9)
        print('OWNED_CHILD_REAPED '+str(p.pid)+' -9',flush=True);return event
    def test_old_two_link_publication_crash_can_be_inspected_without_mutation(self):
        event=self.publication_crash(PAIR_CHILD,2);owner=self.work/'platform-owner.json';raw=owner.read_bytes()
        got=leases.inspect_workspace(self.work);self.assertTrue(got['read_only'])
        self.assertEqual(owner.read_bytes(),raw);self.assertEqual(owner.stat().st_nlink,2);self.assertTrue(Path(event['temporary']).exists())
    def test_old_two_link_publication_crash_can_be_reclaimed_preserving_bytes(self):
        event=self.publication_crash(PAIR_CHILD,2);owner=self.work/'platform-owner.json';raw=owner.read_bytes()
        e=Engine(self.work)
        try:
            self.assertEqual(owner.stat().st_nlink,1);self.assertEqual(Path(event['temporary']).read_bytes(),raw)
            records=list((self.work/'platform-owner-history').glob('*.json'));self.assertEqual(len(records),1)
            self.assertEqual(bytes.fromhex(json.loads(records[0].read_bytes())['owner_bytes_hex']),raw)
        finally:e.close()
    def test_post_publication_root_sync_failure_leaves_no_live_orphan(self):
        real=leases.sync_directory
        def failed(path):
            if Path(path)==self.work:raise OSError('injected post-publication root sync failure')
            return real(path)
        with patch.object(leases,'sync_directory',side_effect=failed),self.assertRaisesRegex(OSError,'post-publication'):Engine(self.work)
        self.assertFalse((self.work/'platform-owner.json').exists())
        preserved=list(self.work.glob('platform-owner-aborted-*.json'));self.assertEqual(len(preserved),1)
        self.assertEqual(json.loads(preserved[0].read_bytes())['pid'],os.getpid())
        # The failed call never entered Engine/SQLite work; a distinct normal open is possible.
        e=Engine(self.work);e.close()

    def test_new_atomic_publication_crash_has_one_link_and_reopens(self):
        self.publication_crash(NEW_CHILD,1);owner=self.work/'platform-owner.json';raw=owner.read_bytes()
        self.assertEqual(owner.stat().st_nlink,1);self.assertFalse(list(self.work.glob('platform-owner-*.tmp')))
        self.assertEqual(leases.inspect_workspace(self.work)['lease_sha256'],hashlib.sha256(raw).hexdigest())
        e=Engine(self.work)
        try:
            records=list((self.work/'platform-owner-history').glob('*.json'));self.assertEqual(len(records),1)
            self.assertEqual(bytes.fromhex(json.loads(records[0].read_bytes())['owner_bytes_hex']),raw)
        finally:e.close()
    def pair(self,pid=None,scope=None,alias=None):
        owner={'schema':leases.SCHEMA,'pid':pid or os.getpid(),'instance':'a'*32,'scope':scope or leases.scope()}
        path=self.work/'platform-owner.json';path.write_bytes(canonical(owner))
        os.link(path,self.work/(alias or ('platform-owner-'+'b'*32+'.tmp')));return path
    def test_live_two_link_owner_remains_blocked(self):
        owner=self.pair();raw=owner.read_bytes()
        with self.assertRaisesRegex(Blocked,'PID live or reused'):Engine(self.work)
        self.assertEqual(owner.read_bytes(),raw);self.assertEqual(owner.stat().st_nlink,2)
    def test_foreign_scope_two_link_owner_remains_blocked(self):
        owner=self.pair(scope='0'*64);raw=owner.read_bytes()
        with self.assertRaisesRegex(Blocked,'owner scope differs'):Engine(self.work)
        self.assertEqual(owner.read_bytes(),raw)
    def test_unrecognized_link_and_three_links_remain_blocked(self):
        owner=self.pair(alias='unrecognized');raw=owner.read_bytes()
        for operation in (lambda:Engine(self.work),lambda:leases.inspect_workspace(self.work)):
            with self.assertRaisesRegex(Blocked,'LINKS_UNCONFIRMED'):operation()
        os.link(owner,self.work/('platform-owner-'+'b'*32+'.tmp'))
        for operation in (lambda:Engine(self.work),lambda:leases.inspect_workspace(self.work)):
            with self.assertRaisesRegex(Blocked,'LINKS_UNCONFIRMED'):operation()
        self.assertEqual(owner.read_bytes(),raw);self.assertEqual(owner.stat().st_nlink,3)
    def test_move_then_error_retires_only_own_publication(self):
        real=leases.publish_exclusive
        def moved(source,target):
            real(source,target)
            if Path(target).name=='platform-owner.json':raise OSError('injected after successful rename')
        with patch.object(leases,'publish_exclusive',side_effect=moved),self.assertRaisesRegex(OSError,'successful rename'):Engine(self.work)
        self.assertFalse((self.work/'platform-owner.json').exists())
        self.assertEqual(len(list(self.work.glob('platform-owner-aborted-*.json'))),1)
        e=Engine(self.work);e.close()
    def test_retirement_failure_is_explicit_and_remains_blocked(self):
        real=leases.publish_exclusive
        def denied(source,target):
            if Path(target).name.startswith('platform-owner-aborted-'):raise OSError('injected retirement failure')
            return real(source,target)
        with patch.object(leases,'publish_exclusive',side_effect=denied),patch.object(leases,'sync_directory',side_effect=OSError('injected sync failure')):
            with self.assertRaisesRegex(OSError,'sync failure') as caught:Engine(self.work)
        self.assertTrue(any('retirement failure' in n for n in caught.exception.__notes__))
        owner=self.work/'platform-owner.json';raw=owner.read_bytes()
        with self.assertRaisesRegex(Blocked,'PID live or reused'):Engine(self.work)
        self.assertEqual(owner.read_bytes(),raw)
    def test_different_writer_inode_is_never_retired_after_failure(self):
        raw=canonical({'schema':leases.SCHEMA,'pid':os.getpid(),'instance':'f'*32,'scope':leases.scope()})
        def changed(path):
            replacement=self.work/'other-owned-test-publisher';replacement.write_bytes(raw)
            os.replace(replacement,self.work/'platform-owner.json');raise OSError('injected competing record')
        with patch.object(leases,'sync_directory',side_effect=changed),self.assertRaisesRegex(OSError,'competing record'):Engine(self.work)
        self.assertEqual((self.work/'platform-owner.json').read_bytes(),raw)
        self.assertFalse(list(self.work.glob('platform-owner-aborted-*.json')))
    def test_unsupported_atomic_publication_fails_without_lease_or_fallback(self):
        real=leases.ctypes.CDLL(None)
        class NoAtomicRename:  # hides only the exclusive-rename symbol; macOS identity still needs libc
            def __getattr__(self,name):
                if name in ('renameat2','renamex_np'):raise AttributeError(name)
                return getattr(real,name)
        with patch.object(leases.ctypes,'CDLL',return_value=NoAtomicRename()),self.assertRaises(OSError):Engine(self.work)
        self.assertFalse((self.work/'platform-owner.json').exists())
        self.assertTrue(list(self.work.glob('platform-owner-*.tmp')))

if __name__=='__main__':unittest.main(verbosity=2)
