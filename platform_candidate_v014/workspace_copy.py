"""Verified cold copies to new directories only. Never replay jobs or modify the source."""
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

from . import ledger_chain, workspace_lease
from .dependencies import Blocked, canonical, digest, no_link

DB = 'platform-ledger.sqlite'
OWNER = 'platform-owner.json'
LOCK = 'platform-owner.lock'
SIDECARS = {DB + ext for ext in ('-wal', '-shm', '-journal')}


def _closed(root):
    if any(os.path.lexists(root / name) for name in (OWNER, *SIDECARS)):
        raise Blocked('COPY_REQUIRES_CLOSED_WORKSPACE')


def _check(root):
    workspace_lease.inspect_workspace(root)
    db = sqlite3.connect(':memory:')
    try:
        db.deserialize(workspace_lease.read_ledger(root / DB))
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'ledger_heads' in tables:
            if ledger_chain.verify(db)['status'] != 'OK':
                raise Blocked('COPY_LEDGER_BROKEN')
            return 'VERIFIED'
        if 'approval_log' in tables or any(
                col[1] in ('prev_hash', 'row_hash') for name in ledger_chain.TABLES
                for col in db.execute(f'PRAGMA table_info({name})')):
            raise Blocked('COPY_LEDGER_BROKEN')
        return 'LEGACY_UNCHAINED'
    finally:
        db.close()


def _file(source, target):
    before = workspace_lease.ledger_file(source)
    checksum = hashlib.sha256()
    flags = getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(source, os.O_RDONLY | flags | getattr(os, 'O_NONBLOCK', 0)), 'rb') as reader:
        opened = os.fstat(reader.fileno())
        if not os.path.samestat(before, opened) or opened.st_nlink != 1:
            raise Blocked('COPY_SOURCE_CHANGED')
        writer = None
        try:
            if target is not None:
                no_link(target.parent)
                mode = 0o700 if before.st_mode & stat.S_IXUSR else 0o600
                writer = os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | flags, mode), 'wb')
            while chunk := reader.read(1024 * 1024):
                checksum.update(chunk)
                if writer:
                    writer.write(chunk)
            if writer:
                writer.flush()
                os.fsync(writer.fileno())
        finally:
            if writer:
                writer.close()
    after = workspace_lease.ledger_file(source)
    if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise Blocked('COPY_SOURCE_CHANGED')
    return checksum.hexdigest()


def _tree(root, dest=None):
    records = {}
    def visit(folder):
        for path in sorted(folder.iterdir()):
            name = path.relative_to(root).as_posix()
            if name == LOCK:
                continue
            if name == OWNER or name in SIDECARS:
                raise Blocked('COPY_REQUIRES_CLOSED_WORKSPACE')
            no_link(path)
            target = dest / name if dest else None
            if path.is_dir():
                if target:
                    no_link(target.parent)
                    target.mkdir(mode=0o700)
                records[name] = None
                visit(path)
            else:
                records[name] = _file(path, target)
    visit(root)
    return records


def copy(source, destination, expected=None):
    source = no_link(Path(source).expanduser().absolute())
    target = Path(destination).expanduser().absolute()
    target = no_link(target.parent) / target.name
    if source == target or target.is_relative_to(source) or source.is_relative_to(target):
        raise Blocked('COPY_PATH_OVERLAP')
    if os.path.lexists(target):
        raise Blocked('COPY_DESTINATION_EXISTS')
    _closed(source)
    state = _check(source)
    records = _tree(source)
    bound = digest(canonical(records))
    if expected is not None and expected != bound:
        raise Blocked('COPY_DIGEST_MISMATCH')
    _closed(source)
    # Create beside the destination. A partial copy is never a usable destination.
    with tempfile.TemporaryDirectory(prefix='.foundry-copy-', dir=target.parent) as tmp:
        staged = Path(tmp) / 'store'
        staged.mkdir(mode=0o700)
        if (_tree(source, staged) != records or _tree(staged) != records
                or _check(staged) != state or _tree(source) != records):
            raise Blocked('COPY_SOURCE_CHANGED')
        _closed(source)
        if os.name == 'nt':
            os.rename(staged, target)  # Windows refuses an existing destination.
        else:
            workspace_lease.publish_exclusive(staged, target)
            workspace_lease.sync_directory(target.parent)
    return dict(status='RESTORED' if expected is not None else 'BACKED_UP', sha256=bound,
                files=sum(value is not None for value in records.values()), ledger=state,
                external_paths_copied=False, approval_transferred=False)
