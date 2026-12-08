"""Runtime effect guard and its captured-preflight wiring; memory/fake only.

No SDK, model, network or child process: every forbidden operation is stopped by
the audit hook before the effect (socket object creation, write-open, thread start),
and process events are exercised by calling the hook with synthetic arguments.
"""
import ast
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
import unittest.mock
from foundry import runtime_guard as guard
from foundry.review import captured_preflight as cp
from foundry.review import guarded_preflight as gp

ROOT = Path(__file__).resolve().parent.parent


class GuardScopeTests(unittest.TestCase):
    def test_socket_creation_denied_inside_scope(self):
        with self.assertRaises(guard.EffectDenied):
            with guard.deny_effects():
                socket.socket()

    def test_swallowed_denial_still_fails_on_scope_exit(self):
        with self.assertRaises(guard.EffectDenied) as raised:
            with guard.deny_effects():
                try:
                    socket.socket()
                except PermissionError:
                    pass
        self.assertIn('socket.__new__', str(raised.exception))

    def test_write_open_denied_and_file_not_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'x.txt'
            with self.assertRaises(guard.EffectDenied):
                with guard.deny_effects():
                    open(target, 'w')
            self.assertFalse(target.exists())

    def test_read_open_allowed(self):
        with guard.deny_effects():
            self.assertTrue((ROOT / 'foundry/runtime_guard.py').read_bytes())

    def test_python_before_312_is_refused_before_the_scope_opens(self):
        ran = []
        with unittest.mock.patch.object(guard.sys, 'version_info', (3, 11, 4, 'final', 0)):
            with self.assertRaisesRegex(guard.EffectDenied, r'RUNTIME_GUARD_PYTHON_UNSUPPORTED:3\.11'):
                with guard.deny_effects():
                    ran.append(1)
        self.assertEqual(ran, [])
        self.assertEqual(guard._active, {})

    def test_thread_start_denied(self):
        ran = []
        with self.assertRaises(guard.EffectDenied):
            with guard.deny_effects():
                threading.Thread(target=lambda: ran.append(1)).start()
        self.assertEqual(ran, [])

    def test_process_and_native_events_denied_by_hook(self):
        for event, args in (('subprocess.Popen', ('x', [], None, None)), ('os.system', (b'x',)),
                            ('os.posix_spawn', ('x', [], {})), ('ctypes.dlopen', ('x',)),
                            ('os.fork', ()), ('os.remove', ('x', -1))):
            with self.subTest(event=event):
                with self.assertRaises(guard.EffectDenied):
                    with guard.deny_effects():
                        guard._audit(event, args)

    def test_pycache_write_is_the_only_allowed_write(self):
        with guard.deny_effects() as attempts:
            guard._audit('open', ('/p/__pycache__/m.cpython-313.pyc.140', None, os.O_WRONLY | os.O_CREAT))
            guard._audit('os.mkdir', ('/p/__pycache__', 0o777, -1))
        self.assertEqual(attempts, [])
        with self.assertRaises(guard.EffectDenied):
            with guard.deny_effects():
                guard._audit('open', ('/p/__pycache__/evil.txt', 'w', 0))

    def test_hook_is_inert_outside_scope_and_on_other_threads(self):
        socket.socket().close()
        seen = []
        def other():
            s = socket.socket(); s.close(); seen.append('ok')
        worker = threading.Thread(target=other); worker.start(); worker.join()
        self.assertEqual(seen, ['ok'])


def pin(raw):
    return {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def fake_package(preflight_body):
    init = ('from . import kernel, sdk_admission\nfrom .vendor import declarative_workflow\n'
            'def preflight(payload):\n' + preflight_body +
            '    return {"status":"INPUT_AND_LIMITED_METADATA_CHECKED_NOT_RUNTIME_ADMITTED",'
            '"runtime_allowed":False,"approval_granted":False,"export_authorized":False,"promotion_allowed":False}\n')
    package = {name: b'# fake\n' for name in cp.FILES}
    package['foundry_crew/__init__.py'] = init.encode()
    package['manifest.json'] = b'{"fake":true}'
    return package


class CapturedPreflightGuardTests(unittest.TestCase):
    def tearDown(self):
        for name in [n for n in sys.modules if n == cp.ROOT or n.startswith(cp.ROOT + '.')]:
            del sys.modules[name]

    def run_preflight(self, package):
        manifest = pin(package['manifest.json'])['sha256']
        def admit(captured, original, oracle, *, trusted_manifest_sha256, input_limit):
            return {'status': 'CAPTURED_PACKAGE_REVIEW_ADMITTED', 'manifest_sha256': manifest,
                    'captured_package_tree_sha256': cp.tree_hash(captured), 'approval_granted': False,
                    'export_authorized': False, 'promotion_allowed': False,
                    'native_runtime_equivalence': False, 'SDK': 'NOT_RUN'}
        pins = {path: pin(package[path]) for path, _ in cp.MODULES.values()}
        return gp.validate_captured_preflight_guarded(package, {}, b'{}', {'input': 'x'},
            trusted_manifest_sha256=manifest, reviewed_preflight_source_pins=pins,
            admit_captured=admit, validation_metadata_lookup=lambda name: None)

    def test_benign_captured_preflight_returns_with_guard_summary(self):
        result = self.run_preflight(fake_package(''))
        self.assertEqual(result['runtime_effect_guard']['os_sandbox'], 'NOT_PROVIDED')
        self.assertEqual(result['runtime_effect_attempts'], 0)
        self.assertEqual(result['status'], 'CAPTURED_ADMISSION_TO_SAME_BYTES_PREFLIGHT_VALIDATION_ONLY')
        self.assertFalse(result['runtime_allowed'])

    def test_captured_code_network_attempt_blocks_even_if_swallowed(self):
        body = '    import socket\n    try:\n        socket.socket()\n    except PermissionError:\n        pass\n'
        with self.assertRaises(guard.EffectDenied):
            self.run_preflight(fake_package(body))

    def test_captured_code_write_attempt_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'leak'
            body = '    open(%r, "w").write("x")\n' % str(target)
            with self.assertRaises(guard.EffectDenied):
                self.run_preflight(fake_package(body))
            self.assertFalse(target.exists())

    def test_static_wiring_validation_call_inside_guard(self):
        tree = ast.parse((ROOT / 'foundry/review/guarded_preflight.py').read_text(encoding='utf-8'))
        guarded = [w for w in ast.walk(tree) if isinstance(w, ast.With) and any(
            isinstance(i.context_expr, ast.Call) and getattr(i.context_expr.func, 'attr', '') == 'deny_effects'
            for i in w.items)]
        self.assertEqual(len(guarded), 1)
        calls = {ast.unparse(c.func) for c in ast.walk(guarded[0]) if isinstance(c, ast.Call)}
        self.assertIn('validate_captured_preflight', calls)


if __name__ == '__main__':
    unittest.main()
