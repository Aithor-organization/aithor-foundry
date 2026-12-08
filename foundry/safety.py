import hashlib
import json
import os
import re
import stat
import zipfile
from pathlib import Path

MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_FILES = 2000

class Blocked(ValueError):
    pass

def canonical(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                       separators=(',', ':')) + '\n').encode('utf-8')

def digest(data):
    return hashlib.sha256(data).hexdigest()

def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Blocked('duplicate JSON key')
        result[key] = value
    return result

def json_bytes(data):
    if len(data) > MAX_FILE:
        raise Blocked('JSON size exceeded')
    try:
        obj = json.loads(data, object_pairs_hook=no_duplicates,
                         parse_constant=lambda x: (_ for _ in ()).throw(Blocked('invalid number')))
        def depth(value, level=0):
            if level > 24:
                raise Blocked('JSON depth exceeded')
            if isinstance(value, dict):
                for child in value.values(): depth(child, level + 1)
            elif isinstance(value, list):
                for child in value: depth(child, level + 1)
        depth(obj)
        return obj
    except Blocked:
        raise
    except (ValueError, RecursionError) as exc:  # bad UTF-8, bad JSON, or a number longer than Python converts
        raise Blocked('invalid JSON') from exc

def relative(value):
    if not isinstance(value, str) or not value or len(value) > 240:
        raise Blocked('invalid path')
    if re.search(r'[\\:*?<>|\x00-\x1f]', value) or value.startswith('/'):
        raise Blocked('absolute/drive/UNC/ADS path')
    for part in value.split('/'):
        if part in ('', '.', '..') or part.endswith((' ', '.')) or re.fullmatch(
                r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?', part, re.I):
            raise Blocked('unsafe path component')
        if part.lower() in ('.git', '.ssh', '.aws', '.env', 'credentials.json'):
            raise Blocked('sensitive/internal path')
    return value

def no_link(path):
    path = Path(path).absolute()
    for p in [path, *path.parents]:
        info = p.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise Blocked('symlink/reparse point')
    return path.resolve(strict=True)

def read_file(path):
    path = no_link(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_FILE:
        raise Blocked('nonregular/hardlink/oversize file')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as f:
        opened = os.fstat(f.fileno())
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise Blocked('source race')
        data = f.read(MAX_FILE + 1)
    after = path.lstat()
    if len(data) > MAX_FILE or (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino, after.st_size, after.st_mtime_ns):
        raise Blocked('source changed during read')
    return data

def unreadable(exc):
    raise Blocked('unreadable folder: ' + str(exc.filename)) from exc

def inventory(source, skip=frozenset()):
    """skip: relative paths (files or directories) left out without being read or checked; empty = everything is read."""
    source = no_link(source)
    blobs = {}
    seen = set()
    total = 0
    def add(name, data):
        nonlocal total
        name = relative(name)
        key = name.casefold()
        if key in seen or any(key.startswith(x + '/') or x.startswith(key + '/') for x in seen):
            raise Blocked('duplicate/colliding path')
        if len(data) > MAX_FILE:
            raise Blocked('file size exceeded')
        seen.add(key)
        total += len(data)
        if total > MAX_TOTAL or len(seen) > MAX_FILES:
            raise Blocked('inventory budget exceeded')
        blobs[name] = data
    if source.is_dir():
        directories = 0
        for root, dirs, files in os.walk(source, onerror=unreadable, followlinks=False):
            dirs.sort(); files.sort()
            directories += len(dirs)
            if directories > MAX_FILES: raise Blocked('directory count exceeded')
            for name in [d for d in dirs if (Path(root) / d).relative_to(source).as_posix() in skip]:
                dirs.remove(name)
            for name in dirs:
                p = Path(root) / name
                no_link(p)
                relative(p.relative_to(source).as_posix())
            for name in files:
                p = Path(root) / name
                if p.relative_to(source).as_posix() in skip: continue
                add(p.relative_to(source).as_posix(), read_file(p))
    elif source.suffix.lower() == '.zip':
        if source.stat().st_size > MAX_TOTAL:
            raise Blocked('archive size exceeded')
        if source.stat().st_nlink != 1:
            raise Blocked('archive hardlink')
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_FILES:
                raise Blocked('archive entry count exceeded')
            declared = 0
            for entry in infos:
                if entry.filename in skip: continue
                # ZipInfo normalizes Windows backslashes and truncates NULs.
                # Validate its original decoded header name before that change.
                relative(entry.orig_filename.rstrip('/'))
                if entry.orig_filename != entry.filename:
                    raise Blocked('archive normalized hostile filename')
                relative(entry.filename.rstrip('/'))
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise Blocked('archive special file')
                if entry.flag_bits & 1:
                    raise Blocked('encrypted archive')
                if entry.is_dir(): continue
                declared += entry.file_size
                if entry.file_size > MAX_FILE or declared > MAX_TOTAL or entry.file_size > 100 * max(1, entry.compress_size):
                    raise Blocked('archive bomb budget')
                with archive.open(entry) as f:
                    data = f.read(MAX_FILE + 1)
                if len(data) != entry.file_size:
                    raise Blocked('archive size mismatch')
                add(entry.filename, data)
    else:
        raise Blocked('only folders and ZIP are supported')
    if not blobs:
        raise Blocked('empty input')
    return blobs

def blob_manifest(blobs):
    return {name: {'sha256': digest(data), 'bytes': len(data)} for name, data in sorted(blobs.items())}

def tree_digest(blobs):
    return digest(canonical(blob_manifest(blobs)))

def write_blobs(destination, blobs):
    destination = Path(destination)
    no_link(destination.parent)
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in blobs.items():
        target = destination / relative(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as f: f.write(data)
