"""Linux/macOS platform-workspace ownership, not execution recovery or authentication.

The stable flock file must never be unlinked. A scoped, versioned stale lease is
archived only after owner-death evidence (Linux pidfd; macOS kill(pid, 0) ESRCH
while this process holds the flock). Legacy/foreign/unknown owners remain
blocked. No SDK attempt is completed or retried by this module.
"""
import ctypes
import errno
import json
import re
import os
import select
import sqlite3
import stat
import sys
import uuid
from pathlib import Path
from .dependencies import Blocked, canonical, digest, json_bytes, no_link, read_file, process_identity

DARWIN=sys.platform=='darwin'
SCHEMA='foundry-darwin-workspace-owner/1' if DARWIN else 'foundry-linux-workspace-owner/1'

def supported():
    return sys.platform=='darwin' or sys.platform.startswith('linux')

def scope():
    principal=process_identity()
    if DARWIN:
        # No PID namespaces on macOS; the principal already binds host UUID and boot session.
        if principal.get('adapter')!='darwin-process-credentials/1':raise Blocked('WORKSPACE_OWNER_SCOPE_UNAVAILABLE')
        return digest(canonical({'principal':principal['subject_fingerprint'],'pid_namespace':'darwin-host'}))
    if principal.get('adapter')!='linux-kernel-process-credentials/1':
        raise Blocked('WORKSPACE_OWNER_SCOPE_UNAVAILABLE')
    if os.readlink('/proc/self')!=str(os.getpid()):
        raise Blocked('WORKSPACE_OWNER_SCOPE_UNAVAILABLE')
    ns=os.stat('/proc/self/ns/pid')
    return digest(canonical({'principal':principal['subject_fingerprint'],
                             'pid_namespace_device':ns.st_dev,'pid_namespace_inode':ns.st_ino}))

def death_proof(pid):
    """A live/reused PID, denied query, or missing pidfd support never admits takeover."""
    if DARWIN:
        # Caller holds the flock, so no live owner can still hold it; only ESRCH admits.
        try:os.kill(pid,0)
        except ProcessLookupError:return 'kill_ESRCH'
        except OSError as exc:raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: PID query denied') from exc
        raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: PID live or reused')
    try:fd=os.pidfd_open(pid,0)
    except ProcessLookupError:return 'pidfd_ESRCH'
    except (OSError,AttributeError) as exc:
        raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: pidfd query unavailable') from exc
    try:
        poll=select.poll();poll.register(fd,select.POLLIN)
        events=poll.poll(0)
        if any(flags & select.POLLIN for _,flags in events):return 'pidfd_exited'
        raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: PID live or reused')
    finally:os.close(fd)

def sync_directory(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)

def publish_exclusive(source,target):
    """Atomic no-overwrite publication; no hard-link window or unsafe fallback."""
    libc=ctypes.CDLL(None,use_errno=True)
    if DARWIN:
        try:rename=libc.renamex_np  # RENAME_EXCL=0x4: fail with EEXIST instead of replacing
        except AttributeError as exc:raise OSError(errno.ENOSYS,'renamex_np unavailable') from exc
        rename.argtypes=(ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint);rename.restype=ctypes.c_int
        if rename(os.fsencode(source),os.fsencode(target),4)!=0:
            error=ctypes.get_errno()
            raise OSError(error,os.strerror(error),os.fspath(target))
        return
    try:rename=libc.renameat2
    except AttributeError as exc:raise OSError(errno.ENOSYS,'renameat2 unavailable') from exc
    rename.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    rename.restype=ctypes.c_int
    if rename(-100,os.fsencode(source),-100,os.fsencode(target),1)!=0:
        error=ctypes.get_errno()
        raise OSError(error,os.strerror(error),os.fspath(target))

def read_owner(path):
    """Read a normal lease or one exact interrupted old hard-link publication pair.

    Only this owner-file reader permits that pair. It does not remove the alias,
    infer death, acquire ownership, or relax the general file reader.
    """
    path=no_link(path);before=path.lstat()
    if before.st_nlink==1:return read_file(path)
    if path.name!='platform-owner.json' or before.st_nlink!=2 or not stat.S_ISREG(before.st_mode) or before.st_size>4096:
        raise Blocked('WORKSPACE_OWNER_LINKS_UNCONFIRMED')
    def stamp(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_nlink,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    matches=[]
    with os.scandir(path.parent) as entries:
        for count,entry in enumerate(entries):
            if count>=4096:raise Blocked('WORKSPACE_OWNER_LINK_SCAN_LIMIT')
            if re.fullmatch(r'platform-owner-[0-9a-f]{32}\.tmp',entry.name):
                info=entry.stat(follow_symlinks=False)
                if (info.st_dev,info.st_ino)==(before.st_dev,before.st_ino):matches.append(Path(entry.path))
    if len(matches)!=1 or stamp(matches[0].lstat())!=stamp(before):
        raise Blocked('WORKSPACE_OWNER_LINKS_UNCONFIRMED')
    fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as handle:
        if stamp(os.fstat(handle.fileno()))!=stamp(before):raise Blocked('WORKSPACE_OWNER_CHANGED')
        raw=handle.read(4097)
    if len(raw)>4096 or stamp(path.lstat())!=stamp(before) or stamp(matches[0].lstat())!=stamp(before):
        raise Blocked('WORKSPACE_OWNER_CHANGED')
    owner=json_bytes(raw);LinuxLease.validate(owner)
    if canonical(owner)!=raw:raise Blocked('WORKSPACE_OWNER_LINKS_UNCONFIRMED: noncanonical old publication')
    return raw

class LinuxLease:
    def __init__(self,root):
        self.root=Path(root);self.path=self.root/'platform-owner.json'
        self.lockpath=self.root/'platform-owner.lock';self.fd=None;self.owner=None
    def verify_lock(self):
        before=os.fstat(self.fd);current=self.lockpath.lstat()
        if (before.st_dev,before.st_ino)!=(current.st_dev,current.st_ino) or current.st_nlink!=1 or not stat.S_ISREG(current.st_mode):
            raise Blocked('WORKSPACE_LOCK_CHANGED')
    def acquire(self):
        import fcntl
        # Do not create even the lock file in an unscoped legacy store.
        if self.path.exists():self.validate(json_bytes(read_owner(self.path)))
        candidate_inode=None;candidate_raw=None
        try:
            self.fd=os.open(self.lockpath,os.O_CREAT|os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW,0o600)
            self.verify_lock()
            try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError as exc:raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: kernel lock unavailable') from exc
            self.verify_lock();current_scope=scope();old_raw=None
            if self.path.exists():
                raw=read_owner(self.path);old_raw=raw;old=json_bytes(raw);self.validate(old)
                if old['scope']!=current_scope:raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: owner scope differs')
                proof=death_proof(old['pid'])
                if read_owner(self.path)!=raw:raise Blocked('WORKSPACE_OWNER_CHANGED')
                history=self.root/'platform-owner-history';history.mkdir(exist_ok=True);no_link(history)
                archive=history/(uuid.uuid4().hex+'.json')
                # Preserve exact old bytes as well as the reason for replacement, before replacement.
                with archive.open('xb') as handle:
                    handle.write(canonical({'schema':'foundry-lease-retirement/1','owner_bytes_hex':raw.hex(),
                                            'owner_sha256':digest(raw),'death_proof':proof,
                                            'effects':'UNCONFIRMED; no operation retried'}));handle.flush();os.fsync(handle.fileno())
                sync_directory(history)
            self.owner={'schema':SCHEMA,'pid':os.getpid(),'instance':uuid.uuid4().hex,'scope':current_scope}
            temporary=self.root/('platform-owner-'+uuid.uuid4().hex+'.tmp')
            with temporary.open('xb') as handle:
                candidate_raw=canonical(self.owner)
                handle.write(candidate_raw);handle.flush();os.fsync(handle.fileno())
                info=os.fstat(handle.fileno());candidate_inode=(info.st_dev,info.st_ino)
            self.verify_lock()
            if old_raw is None:
                # Older writers do not take flock. Publish without replacing an
                # owner that appeared after our absent-file check.
                publish_exclusive(temporary,self.path)
            else:
                if read_owner(self.path)!=old_raw:raise Blocked('WORKSPACE_OWNER_CHANGED')
                os.replace(temporary,self.path)
            sync_directory(self.root)
            return self.owner
        except BaseException as error:
            try:
                # Engine has not opened its ledger or run any operation yet.
                # Even a publisher that moved then raised is checked by inode.
                if candidate_inode is not None:self.retire_failed_publication(candidate_inode,candidate_raw)
            except BaseException as cleanup_error:
                error.add_note('Own lease retirement incomplete: '+str(cleanup_error))
            finally:self.drop_lock()
            raise
    def retire_failed_publication(self,inode,raw):
        self.verify_lock()
        try:info=self.path.lstat()
        except FileNotFoundError:return
        if (info.st_dev,info.st_ino)!=inode:return
        if read_owner(self.path)!=raw:raise Blocked('WORKSPACE_OWNER_CHANGED: failed publication retained')
        current=self.path.lstat()
        if (current.st_dev,current.st_ino)!=inode:raise Blocked('WORKSPACE_OWNER_CHANGED: failed publication retained')
        target=self.root/('platform-owner-aborted-'+self.owner['instance']+'.json')
        publish_exclusive(self.path,target)
        sync_directory(self.root)
    @staticmethod
    def validate(owner):
        if not isinstance(owner,dict) or set(owner)!={'schema','pid','instance','scope'} or owner.get('schema')!=SCHEMA:
            raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: legacy or malformed lease; read-only inspection available')
        import re
        if type(owner['pid']) is not int or not 0<owner['pid']<=2147483647 or not isinstance(owner['instance'],str) or not re.fullmatch('[0-9a-f]{32}',owner['instance']) or not isinstance(owner['scope'],str) or not re.fullmatch('[0-9a-f]{64}',owner['scope']):
            raise Blocked('WORKSPACE_BUSY_OR_OWNER_UNKNOWN: malformed lease')
    def drop_lock(self):
        if self.fd is not None:os.close(self.fd);self.fd=None
    def close(self):
        try:
            self.verify_lock()
            if json_bytes(read_owner(self.path))!=self.owner:raise Blocked('WORKSPACE_OWNER_CHANGED')
            self.path.unlink();sync_directory(self.root)
        finally:self.drop_lock()

LEDGER_READ=256*1024*1024

def ledger_file(path):
    """The ledger grows with every job, so it is checked as a plain unlinked file and is not capped like an input file."""
    info=no_link(path).lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise Blocked('WORKSPACE_LEDGER_NOT_A_PLAIN_FILE')
    return info

def read_ledger(path):
    before=ledger_file(path)
    if before.st_size>LEDGER_READ:raise Blocked('WORKSPACE_INSPECTION_LEDGER_TOO_LARGE')
    raw=path.read_bytes();after=ledger_file(path)
    if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns) or len(raw)!=before.st_size:raise Blocked('WORKSPACE_INSPECTION_LEDGER_CHANGED')
    return raw

def inspect_workspace(root):
    """Bounded disk snapshot to an in-memory SQLite DB; never acquire/delete a lease.

    Refuse journal/WAL stores: no partial/live WAL reconstruction, no migrations,
    SQLite sidecars or on-disk connection. This is evidence, not authority to retry.
    """
    root=no_link(root);path=root/'platform-ledger.sqlite'
    sidecars=[Path(str(path)+suffix) for suffix in ('-journal','-wal','-shm')]
    if any(os.path.lexists(p) for p in sidecars):raise Blocked('WORKSPACE_INSPECTION_NEEDS_STABLE_DB: journal/WAL present')
    raw=read_ledger(path)
    if any(os.path.lexists(p) for p in sidecars):raise Blocked('WORKSPACE_INSPECTION_NEEDS_STABLE_DB: journal/WAL present')
    db=sqlite3.connect(':memory:')
    try:
        db.deserialize(raw);db.execute('PRAGMA query_only=ON');db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise Blocked('WORKSPACE_INSPECTION_DB_INVALID')
        names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        jobs=[dict(zip(('id','state','export_path'),r)) for r in db.execute('SELECT id,state,export_path FROM jobs ORDER BY rowid')]
        if any(type(j['id']) is not str or type(j['state']) is not str or (j['export_path'] is not None and type(j['export_path']) is not str) for j in jobs):
            raise Blocked('WORKSPACE_INSPECTION_ROW_INVALID')
        checks=[]
        if 'installed_sdk_checks' in names:
            for row in db.execute('SELECT job,attempt,event,detail FROM installed_sdk_checks ORDER BY seq'):
                if any(type(value) is not str for value in row[:3]) or (row[3] is not None and type(row[3]) is not str):
                    raise Blocked('WORKSPACE_INSPECTION_ROW_INVALID')
                checks.append(dict(zip(('job','attempt','event','detail'),row)))
        exports=[]
        if 'export_log' in names:
            for row in db.execute('SELECT job,attempt,event,destination,mode,detail,at FROM export_log ORDER BY seq'):
                if any(type(value) is not str for value in row):raise Blocked('WORKSPACE_INSPECTION_ROW_INVALID')
                exports.append(dict(zip(('job','attempt','event','destination','mode','detail','at'),row)))
        lease=root/'platform-owner.json';lease_raw=read_owner(lease) if lease.exists() else None
        return {'schema':'foundry-workspace-inspection/1','read_only':True,'database_sha256':digest(raw),
                'lease_sha256':digest(lease_raw) if lease_raw is not None else None,'jobs':jobs,'sdk_events':checks,'export_events':exports,
                'scope':'stored rows only; not recovered, not live status, no retry authorized'}
    finally:db.close()

def main():
    import argparse
    parser=argparse.ArgumentParser(description='Read-only evidence from a stable workspace; no lease recovery or SDK execution')
    parser.add_argument('workspace');args=parser.parse_args()
    try:print(json.dumps(inspect_workspace(args.workspace),ensure_ascii=False,indent=2));return 0
    except (Blocked,OSError,sqlite3.Error) as exc:print(json.dumps({'status':'BLOCKED','reason':str(exc)}));return 2

if __name__=='__main__':raise SystemExit(main())
