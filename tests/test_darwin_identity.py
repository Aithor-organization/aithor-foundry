"""macOS process identity adapter. libc-source failures are simulated at unit level only."""
import contextlib
import ctypes
import sys
import unittest
from unittest.mock import patch
from foundry import identity
from foundry.identity import process_identity, process_alive
from foundry.safety import Blocked

KEYS={'adapter','subject_fingerprint','credential_scope','authenticated_process_principal',
      'human_presence_verified','raw_sid_or_token_persisted','new_authentication_created'}
HOST=bytes(range(1,17))
BOOT='9A2C0E1B-4F3D-4C5E-8A7B-0123456789AB'

class FakeLibc:
    """Unit-level stand-in for sysctlbyname/gethostuuid; integration never uses this."""
    def __init__(self,host=HOST,boot=BOOT,host_rc=0,sysctl_rc=0):
        self.host,self.boot,self.host_rc,self.sysctl_rc=host,boot,host_rc,sysctl_rc
    def gethostuuid(self,buffer,wait):
        if self.host_rc==0:ctypes.memmove(buffer,self.host,16)
        return self.host_rc
    def sysctlbyname(self,name,buffer,size,new,newlen):
        if self.sysctl_rc!=0:return self.sysctl_rc
        raw=self.boot if isinstance(self.boot,bytes) else self.boot.encode()+b'\0'
        if len(raw)>size._obj.value:return -1
        ctypes.memmove(buffer,raw,len(raw));size._obj.value=len(raw);return 0

@contextlib.contextmanager
def darwin(uid=501,euid=None,libc=None):
    libs=libc if isinstance(libc,list) else [libc or FakeLibc()]
    calls=iter(libs+[libs[-1]]*4)
    with patch.object(identity.os,'name','posix'),patch.object(identity.sys,'platform','darwin'),\
         patch.object(identity.os,'getuid',return_value=uid,create=True),patch.object(identity.os,'geteuid',return_value=uid if euid is None else euid,create=True),\
         patch.object(identity,'_darwin_libc',side_effect=lambda:next(calls)):
        yield

class SimulatedDarwinSourceTests(unittest.TestCase):
    def fingerprint(self,**kw):
        with darwin(**kw):return process_identity()['subject_fingerprint']
    def test_dispatch_returns_only_the_hashed_principal(self):
        with darwin():got=process_identity()
        self.assertEqual(set(got),KEYS);self.assertEqual(got['adapter'],identity.DARWIN_ADAPTER)
        self.assertTrue(got['authenticated_process_principal']);self.assertFalse(got['human_presence_verified'])
        self.assertNotIn(BOOT.lower(),repr(got));self.assertNotIn(HOST.hex(),repr(got))
    def test_uid_host_and_boot_session_each_change_the_principal(self):
        base=self.fingerprint()
        self.assertEqual(base,self.fingerprint(libc=FakeLibc(boot=BOOT.lower())))  # case-normalized
        for other in (self.fingerprint(uid=502),self.fingerprint(libc=FakeLibc(host=bytes(range(2,18)))),
                      self.fingerprint(libc=FakeLibc(boot='0'*8+BOOT[8:]))):
            self.assertNotEqual(base,other)
    def test_ambiguous_or_invalid_sources_are_refused(self):
        cases=[('CREDENTIALS_AMBIGUOUS',dict(euid=0)),
               ('HOST_ID_UNAVAILABLE',dict(libc=FakeLibc(host_rc=-1))),
               ('HOST_ID_INVALID',dict(libc=FakeLibc(host=bytes(16)))),
               ('SYSCTL_FAILED:kern.bootsessionuuid',dict(libc=FakeLibc(sysctl_rc=-1))),
               ('BOOT_ID_INVALID',dict(libc=FakeLibc(boot='not-a-uuid'))),
               ('SYSCTL_FAILED',dict(libc=FakeLibc(boot=b'A'*80)))]
        for code,kw in cases:
            with self.subTest(code=code),darwin(**kw),self.assertRaisesRegex(Blocked,'macOS process identity unavailable: '+code):
                process_identity()
    def test_source_change_between_reads_is_refused(self):
        with darwin(libc=[FakeLibc(),FakeLibc(boot='0'*8+BOOT[8:])]),self.assertRaisesRegex(Blocked,'CHANGED_DURING_QUERY'):
            process_identity()
    def test_liveness_admits_absence_only_on_esrch(self):
        with patch.object(identity.os,'name','posix'),patch.object(identity.sys,'platform','darwin'):
            for effect,alive in ((ProcessLookupError(),False),(PermissionError(),True),(None,True)):
                with self.subTest(effect=type(effect).__name__),patch.object(identity.os,'kill',side_effect=effect):
                    self.assertIs(process_alive(4242),alive)

@unittest.skipUnless(sys.platform=='darwin','real macOS libc sources')
class RealDarwinIdentityTests(unittest.TestCase):
    def test_existing_process_principal_is_stable_and_unpersisted(self):
        first=process_identity();second=process_identity()
        self.assertEqual(first,second);self.assertEqual(set(first),KEYS);self.assertEqual(first['adapter'],identity.DARWIN_ADAPTER)
    def test_real_child_liveness(self):
        import subprocess
        child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(5)'])
        try:self.assertTrue(process_alive(child.pid))
        finally:child.kill();child.wait()
        self.assertFalse(process_alive(child.pid))

if __name__=='__main__':unittest.main()
