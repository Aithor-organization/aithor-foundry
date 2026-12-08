"""Thread-scoped in-process effect denial for reviewed adapter code.

One process audit hook (installed once; audit hooks cannot be removed) denies
network, process, native-call, thread-start, write-open and filesystem-mutation
events, but only while the calling thread is inside deny_effects(). Other threads
and code outside the scope are untouched, so the hook cannot leak into unrelated
callers the way a permanently armed hook does.

This is an application check, not an OS sandbox: native extensions, threads that
already existed before the scope, and effects without an audit event are outside it.
A denied attempt that the guarded code catches is still recorded, and leaving the
scope then raises EffectDenied, so swallowing the exception cannot hide it.

Python 3.12+ is required: 3.11 raises no audit event when a thread starts, so the
thread-start denial would silently not apply. On older Pythons deny_effects()
refuses to open a scope instead of running the guarded code half-guarded.
"""
import os
import re
import sys
import threading
from contextlib import contextmanager

DENIED_PREFIXES = ('socket.', 'subprocess.', 'ctypes.', 'os.exec', 'os.spawn', 'os.posix_spawn',
                   '_thread.start', 'winreg.', '_winapi.', 'webbrowser.', 'urllib.Request',
                   'http.client.', 'ftplib.', 'smtplib.', 'telnetlib.', 'imaplib.', 'poplib.', 'nntplib.')
DENIED_EVENTS = frozenset(('os.system', 'os.fork', 'os.forkpty', 'os.startfile', 'os.kill', 'os.killpg',
                           'signal.pthread_kill', 'sqlite3.connect', 'shutil.rmtree', 'shutil.move',
                           'os.remove', 'os.rename', 'os.rmdir', 'os.mkdir', 'os.symlink', 'os.link',
                           'os.truncate', 'os.chmod', 'os.chown', 'os.chflags', 'os.utime', 'os.putenv',
                           'os.unsetenv'))
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# importlib's own bytecode cache write (it swallows OSError) is the only allowed write.
PYC = re.compile(r'(^|[\\/])__pycache__[\\/][^\\/]+\.pyc(\.\d+)?$')

MINIMUM_PYTHON = (3, 12)  # first version with the _thread.start_new_thread audit event

_active = {}
_install_lock = threading.Lock()
_installed = False


class EffectDenied(PermissionError):
    pass


def _writes(args):
    mode = args[1] if len(args) > 1 else 'r'
    flags = args[2] if len(args) > 2 else 0
    if isinstance(mode, str):
        return any(c in mode for c in 'wax+')
    return bool(isinstance(flags, int) and flags & WRITE_FLAGS)


def _audit(event, args):
    attempts = _active.get(threading.get_ident())
    if attempts is None:
        return
    if event == 'open':
        if not _writes(args) or PYC.search(os.fsdecode(args[0]) if isinstance(args[0], (str, bytes)) else ''):
            return
    elif event == 'os.mkdir':
        if os.path.basename(os.fsdecode(args[0])) == '__pycache__':
            return
    elif not (event in DENIED_EVENTS or event.startswith(DENIED_PREFIXES)):
        return
    attempts.append(event)
    raise EffectDenied('RUNTIME_EFFECT_DENIED:' + event)


def _install():
    global _installed
    with _install_lock:
        if not _installed:
            sys.addaudithook(_audit)
            _installed = True


@contextmanager
def deny_effects():
    """Yield the attempt list; nested scopes on one thread share the outer list."""
    if tuple(sys.version_info[:2]) < MINIMUM_PYTHON:
        raise EffectDenied('RUNTIME_GUARD_PYTHON_UNSUPPORTED:%d.%d (3.12+ required)' % tuple(sys.version_info[:2]))
    _install()
    ident = threading.get_ident()
    if ident in _active:
        yield _active[ident]
        return
    attempts = []
    _active[ident] = attempts
    try:
        yield attempts
    finally:
        del _active[ident]
    if attempts:
        raise EffectDenied('RUNTIME_EFFECTS_ATTEMPTED:' + ','.join(attempts))


def scope_summary():
    return {'mechanism': 'thread-scoped Python audit hook', 'os_sandbox': 'NOT_PROVIDED',
            'denied': 'network/process/ctypes/thread-start/write-open/fs-mutation',
            'native_effects': 'NOT_COVERED'}
