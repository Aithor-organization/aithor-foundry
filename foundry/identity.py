"""Read existing Windows/Linux/macOS process identity. No credentials or signing keys created."""
import ctypes
import hashlib
import os
import re
import sys
from ctypes import wintypes
from .safety import Blocked, canonical

def process_alive(pid):
    if pid == os.getpid():return True
    if type(pid) is not int or pid<=0:return False
    if os.name!='nt':
        if sys.platform=='darwin':return _darwin_process_alive(pid)
        return True  # unknown; do not invent crash evidence
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:return ctypes.get_last_error()!=87  # invalid PID is dead; denied is unknown/live
    try:
        code=wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)):return True
        return code.value==259
    finally:kernel.CloseHandle(handle)

LINUX_ADAPTER='linux-kernel-process-credentials/1'
_UUID=re.compile('[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')

def _linux_fail(code):
    raise Blocked('Linux process identity unavailable: '+code)

def _linux_read(path,limit=4096):
    with open(path,'rb') as handle:data=handle.read(limit+1)
    if len(data)>limit:_linux_fail('SOURCE_OVERSIZED')
    if path=='/proc/self/status':
        # Name: (comm) may be non-ASCII; only the Uid: record is parsed.
        return '\n'.join(l.decode('ascii') for l in data.split(b'\n') if l.startswith(b'Uid:'))
    return data.decode('ascii')

def _linux_numbers(text,count):
    parts=text.split()
    if len(parts)!=count or not all(p.isdigit() for p in parts):_linux_fail('MALFORMED_KERNEL_RECORD')
    return [int(p) for p in parts]

def _linux_snapshot():
    """One read of kernel credentials plus the host boot and user-namespace scope."""
    try:
        resuid=os.getresuid()
        lines=[l for l in _linux_read('/proc/self/status',65536).splitlines() if l.startswith('Uid:')]
        if len(lines)!=1:_linux_fail('MALFORMED_KERNEL_RECORD')
        kernel=_linux_numbers(lines[0][4:],4)
        # setuid/transition processes are ambiguous principals: never pick one.
        if len(set(resuid))!=1 or kernel!=[resuid[0]]*4:_linux_fail('CREDENTIALS_AMBIGUOUS')
        uid=resuid[0]
        if os.readlink('/proc/self')!=str(os.getpid()):_linux_fail('PROCFS_UNTRUSTED')
        namespace=os.stat('/proc/self/ns/user').st_ino
        if os.readlink('/proc/self/ns/user')!='user:[%d]'%namespace:_linux_fail('USER_NAMESPACE_INCONSISTENT')
        mapping=[_linux_numbers(line,3) for line in _linux_read('/proc/self/uid_map',16384).splitlines()]  # kernel max 340 lines
        if not mapping or not any(inside<=uid<inside+count for inside,_,count in mapping):_linux_fail('UID_UNMAPPED')
        machine=_linux_read('/etc/machine-id').strip()
        if not re.fullmatch('[0-9a-f]{32}',machine) or set(machine)=={'0'}:_linux_fail('HOST_ID_INVALID')
        boot=_linux_read('/proc/sys/kernel/random/boot_id').strip()
        if not _UUID.fullmatch(boot):_linux_fail('BOOT_ID_INVALID')
    except Blocked:raise
    except (OSError,ValueError,UnicodeError) as exc:_linux_fail('QUERY_FAILED:'+type(exc).__name__)
    # Raw uid/host/boot values only enter the hash; they are never returned or persisted.
    return {'schema':'foundry-linux-process-credentials/1','uid':uid,'user_namespace_inode':namespace,'uid_map':mapping,
            'host_machine_id_sha256':hashlib.sha256(machine.encode()).hexdigest(),
            'host_boot_id_sha256':hashlib.sha256(boot.encode()).hexdigest()}

def _linux_process_identity():
    before=_linux_snapshot();after=_linux_snapshot()
    if before!=after:_linux_fail('CHANGED_DURING_QUERY')
    return {'adapter':LINUX_ADAPTER,'subject_fingerprint':hashlib.sha256(canonical(before)).hexdigest(),
            'credential_scope':'kernel-uid+user-namespace+host-machine-id+boot-id',
            'authenticated_process_principal':True,'human_presence_verified':False,
            'raw_sid_or_token_persisted':False,'new_authentication_created':False}

DARWIN_ADAPTER='darwin-process-credentials/1'

def _darwin_process_alive(pid):
    """Only ESRCH proves absence. A reused or other-user PID stays live (blocks, never admits)."""
    try:os.kill(pid,0)
    except ProcessLookupError:return False
    except PermissionError:return True
    return True

def _darwin_fail(code):
    raise Blocked('macOS process identity unavailable: '+code)

class _Timespec(ctypes.Structure):
    _fields_=[('tv_sec',ctypes.c_long),('tv_nsec',ctypes.c_long)]

def _darwin_libc():
    libc=ctypes.CDLL(None,use_errno=True)
    libc.sysctlbyname.argtypes=[ctypes.c_char_p,ctypes.c_void_p,ctypes.POINTER(ctypes.c_size_t),ctypes.c_void_p,ctypes.c_size_t]
    libc.sysctlbyname.restype=ctypes.c_int
    libc.gethostuuid.argtypes=[ctypes.c_void_p,ctypes.POINTER(_Timespec)]
    libc.gethostuuid.restype=ctypes.c_int
    return libc

def _darwin_sysctl_text(libc,name,limit=64):
    buffer=ctypes.create_string_buffer(limit);size=ctypes.c_size_t(limit)
    if libc.sysctlbyname(name.encode('ascii'),buffer,ctypes.byref(size),None,0)!=0:_darwin_fail('SYSCTL_FAILED:'+name)
    if not 0<size.value<=limit:_darwin_fail('SOURCE_OVERSIZED')
    return buffer.raw[:size.value].rstrip(b'\0').decode('ascii')

def _darwin_snapshot():
    """One read of the process uid plus the host hardware UUID and boot session UUID.

    macOS has no PID/user namespaces and no public saved-uid query; real and
    effective uid must agree. The boot session scopes the principal to one boot.
    """
    try:
        uid,euid=os.getuid(),os.geteuid()
        if uid!=euid:_darwin_fail('CREDENTIALS_AMBIGUOUS')
        libc=_darwin_libc();host=(ctypes.c_ubyte*16)()
        if libc.gethostuuid(host,ctypes.byref(_Timespec(1,0)))!=0:_darwin_fail('HOST_ID_UNAVAILABLE')
        host=bytes(host)
        if host==bytes(16):_darwin_fail('HOST_ID_INVALID')
        boot=_darwin_sysctl_text(libc,'kern.bootsessionuuid').lower()
        if not _UUID.fullmatch(boot):_darwin_fail('BOOT_ID_INVALID')
    except Blocked:raise
    except (OSError,ValueError,UnicodeError,AttributeError) as exc:_darwin_fail('QUERY_FAILED:'+type(exc).__name__)
    # Raw uid/host/boot values only enter the hash; they are never returned or persisted.
    return {'schema':'foundry-darwin-process-credentials/1','uid':uid,
            'host_uuid_sha256':hashlib.sha256(host).hexdigest(),
            'host_boot_session_sha256':hashlib.sha256(boot.encode()).hexdigest()}

def _darwin_process_identity():
    before=_darwin_snapshot();after=_darwin_snapshot()
    if before!=after:_darwin_fail('CHANGED_DURING_QUERY')
    return {'adapter':DARWIN_ADAPTER,'subject_fingerprint':hashlib.sha256(canonical(before)).hexdigest(),
            'credential_scope':'uid+host-uuid+boot-session-uuid',
            'authenticated_process_principal':True,'human_presence_verified':False,
            'raw_sid_or_token_persisted':False,'new_authentication_created':False}

def process_identity():
    if os.name != 'nt':
        if sys.platform.startswith('linux'):return _linux_process_identity()
        if sys.platform=='darwin':return _darwin_process_identity()
        raise Blocked('OS process identity adapter unavailable on this platform')
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    advapi=ctypes.WinDLL('advapi32',use_last_error=True)
    kernel.GetCurrentProcess.restype=wintypes.HANDLE
    advapi.OpenProcessToken.argtypes=[wintypes.HANDLE,wintypes.DWORD,ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes=[wintypes.HANDLE,ctypes.c_int,wintypes.LPVOID,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes=[wintypes.LPVOID,ctypes.POINTER(wintypes.LPWSTR)]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    kernel.LocalFree.argtypes=[wintypes.HLOCAL]
    token=wintypes.HANDLE();needed=wintypes.DWORD()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(),8,ctypes.byref(token)):
        raise Blocked('existing process token query denied')
    try:
        advapi.GetTokenInformation(token,1,None,0,ctypes.byref(needed))
        if not 0<needed.value<=65536:raise Blocked('identity query size invalid')
        buffer=ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token,1,buffer,needed,ctypes.byref(needed)):
            raise Blocked('existing process token identity unavailable')
        sid=ctypes.cast(buffer,ctypes.POINTER(ctypes.c_void_p))[0]
        string=wintypes.LPWSTR()
        if not advapi.ConvertSidToStringSidW(sid,ctypes.byref(string)):raise Blocked('SID conversion failed')
        try:fingerprint=hashlib.sha256(string.value.encode('utf-8')).hexdigest()
        finally:kernel.LocalFree(ctypes.cast(string,wintypes.HLOCAL))
        return {'adapter':'windows-existing-process-token/1','subject_fingerprint':fingerprint,
                'authenticated_process_principal':True,'human_presence_verified':False,
                'raw_sid_or_token_persisted':False,'new_authentication_created':False}
    finally:kernel.CloseHandle(token)
