"""Linux process identity adapter. Kernel-source failures are simulated at unit level only."""
import contextlib
import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from foundry import identity
from foundry.identity import process_identity
from foundry.safety import Blocked

KEYS={'adapter','subject_fingerprint','credential_scope','authenticated_process_principal',
      'human_presence_verified','raw_sid_or_token_persisted','new_authentication_created'}
MACHINE='0123456789abcdef0123456789abcdef'
BOOT='01234567-89ab-cdef-0123-456789abcdef'

def kernel(uid=1000,status=None,uid_map='0 0 4294967295\n',machine=MACHINE+'\n',boot=BOOT+'\n',ns=4026531837,
           ns_link=None,proc_self=None,resuid=None):
    """Unit-level stand-in for procfs/etc sources; integration never uses this."""
    files={'/proc/self/status':status if status is not None else 'Name:\tpython3\nUid:\t%d\t%d\t%d\t%d\n'%((uid,)*4),
           '/proc/self/uid_map':uid_map,'/etc/machine-id':machine,'/proc/sys/kernel/random/boot_id':boot}
    def read(path,limit=4096):
        value=files[path]
        if isinstance(value,BaseException):raise value
        return value
    links={'/proc/self':proc_self if proc_self is not None else str(os.getpid()),
           '/proc/self/ns/user':ns_link if ns_link is not None else 'user:[%d]'%ns}
    stack=contextlib.ExitStack()
    stack.enter_context(patch.object(identity,'_linux_read',side_effect=read))
    getresuid=resuid if callable(resuid) else (lambda:resuid or (uid,uid,uid))
    # getresuid does not exist on Windows; create it only for the duration of the simulation.
    stack.enter_context(patch.object(identity.os,'getresuid',side_effect=getresuid,create=True))
    stack.enter_context(patch.object(identity.os,'readlink',side_effect=lambda p:links[p]))
    stack.enter_context(patch.object(identity.os,'stat',side_effect=lambda p:SimpleNamespace(st_ino=ns)))
    stack.enter_context(patch.object(identity.os,'name','posix'))
    stack.enter_context(patch.object(identity.sys,'platform','linux'))
    return stack

@unittest.skipUnless(sys.platform.startswith('linux'),'Linux adapter')
class ActualLinuxIdentityTests(unittest.TestCase):
    def test_actual_existing_kernel_credentials(self):
        first=process_identity();second=process_identity()
        self.assertEqual(first,second);self.assertEqual(set(first),KEYS)
        self.assertEqual(first['adapter'],identity.LINUX_ADAPTER)
        self.assertRegex(first['subject_fingerprint'],'^[0-9a-f]{64}$')
        self.assertTrue(first['authenticated_process_principal'])
        self.assertFalse(first['human_presence_verified']);self.assertFalse(first['new_authentication_created'])
        rendered=repr(first)
        for path in ('/etc/machine-id','/proc/sys/kernel/random/boot_id'):
            with open(path) as handle:self.assertNotIn(handle.read().strip(),rendered)

class SimulatedLinuxSourceTests(unittest.TestCase):
    def fingerprint(self,**kw):
        with kernel(**kw):return process_identity()['subject_fingerprint']
    def blocked(self,code,**kw):
        with kernel(**kw):
            with self.assertRaisesRegex(Blocked,'Linux process identity unavailable: '+re.escape(code)):process_identity()

    def test_simulated_sources_produce_stable_identity(self):
        self.assertEqual(self.fingerprint(),self.fingerprint())
    def test_ambiguous_setuid_credentials_block(self):
        self.blocked('CREDENTIALS_AMBIGUOUS',resuid=(1000,0,1000))
    def test_kernel_status_mismatch_blocks(self):
        self.blocked('CREDENTIALS_AMBIGUOUS',status='Uid:\t1000\t1000\t1000\t0\n')
        self.blocked('CREDENTIALS_AMBIGUOUS',status='Uid:\t1001\t1001\t1001\t1001\n')
    def test_malformed_or_duplicate_status_blocks(self):
        self.blocked('MALFORMED_KERNEL_RECORD',status='Uid:\t1000\t1000\n')
        self.blocked('MALFORMED_KERNEL_RECORD',status='Name:\tx\n')
        self.blocked('MALFORMED_KERNEL_RECORD',status='Uid:\t1000\t1000\t1000\t1000\nUid:\t1000\t1000\t1000\t1000\n')
    def test_foreign_procfs_blocks(self):
        self.blocked('PROCFS_UNTRUSTED',proc_self=str(os.getpid()+1))  # never the current PID, even when run as PID 1
    def test_user_namespace_link_mismatch_blocks(self):
        self.blocked('USER_NAMESPACE_INCONSISTENT',ns_link='user:[1]')
    def test_uid_map_invalid_or_unmapped_blocks(self):
        self.blocked('UID_UNMAPPED',uid_map='')
        self.blocked('UID_UNMAPPED',uid_map='0 100000 1000\n')
        self.blocked('MALFORMED_KERNEL_RECORD',uid_map='0 0\n')
    def test_host_id_invalid_blocks(self):
        for value in ('','0'*32+'\n','uninitialized\n',MACHINE.upper()+'\n'):
            self.blocked('HOST_ID_INVALID',machine=value)
        self.blocked('QUERY_FAILED:FileNotFoundError',machine=FileNotFoundError())
    def test_boot_id_invalid_or_missing_blocks(self):
        self.blocked('BOOT_ID_INVALID',boot='not-a-uuid\n')
        self.blocked('QUERY_FAILED:PermissionError',boot=PermissionError())
    def test_no_environment_or_pid_fallback(self):
        with patch.dict(os.environ,{'USER':'someone','LOGNAME':'someone','USERNAME':'someone'}):
            self.blocked('QUERY_FAILED:FileNotFoundError',machine=FileNotFoundError())
    def test_scope_binding_changes_fingerprint(self):
        base=self.fingerprint()
        for change in ({'ns':4026532000},{'machine':'f'*32+'\n'},{'boot':BOOT.replace('0','1')+'\n'},{'uid':1001},
                       {'uid_map':'0 100000 65536\n','uid':1000}):
            self.assertNotEqual(self.fingerprint(**change),base,change)
    def test_credentials_changing_during_query_block(self):
        uids=iter([1000,1001]);current={}
        def resuid():current['uid']=next(uids);return (current['uid'],)*3
        files={'/proc/self/uid_map':'0 0 4294967295\n','/etc/machine-id':MACHINE+'\n','/proc/sys/kernel/random/boot_id':BOOT+'\n'}
        def read(path,limit=4096):
            return 'Uid:\t%d\t%d\t%d\t%d\n'%((current['uid'],)*4) if path=='/proc/self/status' else files[path]
        with kernel(resuid=resuid):
            with patch.object(identity,'_linux_read',side_effect=read):
                with self.assertRaisesRegex(Blocked,'CHANGED_DURING_QUERY'):process_identity()

    def test_scope_changing_between_reads_blocks(self):
        boots=iter([BOOT+'\n',BOOT.replace('0','2')+'\n'])
        files={'/proc/self/status':'Uid:\t1000\t1000\t1000\t1000\n','/proc/self/uid_map':'0 0 4294967295\n','/etc/machine-id':MACHINE+'\n'}
        with kernel():
            with patch.object(identity,'_linux_read',side_effect=lambda p,limit=4096:next(boots) if p.endswith('boot_id') else files[p]):
                with self.assertRaisesRegex(Blocked,'CHANGED_DURING_QUERY'):process_identity()
    def test_reader_parses_only_uid_record_and_bounds_uid_map(self):
        from unittest.mock import mock_open
        with patch('builtins.open',mock_open(read_data='Name:\tété\nUid:\t7\t7\t7\t7\n'.encode('utf-8'))):
            self.assertEqual(identity._linux_read('/proc/self/status',65536),'Uid:\t7\t7\t7\t7')
        full_map=''.join('%d %d 1\n'%(i*10**6,i*10**6) for i in range(340)).encode()
        with patch('builtins.open',mock_open(read_data=full_map)):
            self.assertEqual(len(identity._linux_read('/proc/self/uid_map',16384).splitlines()),340)
        with patch('builtins.open',mock_open(read_data=b'0'*16385)):
            with self.assertRaisesRegex(Blocked,'SOURCE_OVERSIZED'):identity._linux_read('/proc/self/uid_map',16384)
    def test_other_posix_platform_stays_unavailable(self):
        with patch.object(identity.os,'name','posix'),patch.object(identity.sys,'platform','freebsd14'):
            with self.assertRaisesRegex(Blocked,'^OS process identity adapter unavailable on this platform$'):process_identity()

if __name__=='__main__':unittest.main()
