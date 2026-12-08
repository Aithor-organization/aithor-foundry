"""The installed-SDK child's audit policy, exercised in this interpreter without an SDK (no venv needed).

The child file is loaded as a module (its main() never runs) and its hook is called directly. The calling test method then
stands where the SDK code performing the operation would be, so pointing the module's SITE at this folder or elsewhere
decides whether that caller counts as installed SDK code or as package code.
"""
import importlib.util
import os
import socket
import tempfile
import unittest
from pathlib import Path
from . import sdk_delivery

HERE = str(Path(__file__).absolute().parent)


def load_child():
    spec = importlib.util.spec_from_file_location('foundry_sdk_child_under_test', sdk_delivery.CHILD)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


class ChildAuditPolicy(unittest.TestCase):
    def setUp(self):
        self.child = load_child(); self.temp = tempfile.TemporaryDirectory(prefix='foundry-child-'); self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name); self.scratch = root / 'home'; self.scratch.mkdir(); self.outside = root / 'outside'; self.outside.mkdir()
        self.child.SITE = HERE  # this test method is the "installed SDK" caller

    def denied(self, event, *args):
        before = len(self.child.events)
        with self.assertRaises(PermissionError): self.child.audit(event, args)
        self.assertEqual(len(self.child.events), before + 1); return self.child.events[-1]

    def allowed(self, event, *args):
        before = (len(self.child.events), len(self.child.scratch_writes))
        self.child.audit(event, args)
        self.assertEqual(len(self.child.events), before[0]); return self.child.scratch_writes[before[1]:]

    def test_without_scratch_every_write_network_and_process_attempt_is_denied(self):
        inside = str(self.scratch / 'f')
        record = self.denied('open', inside, 'w', os.O_WRONLY | os.O_CREAT)
        self.assertEqual((record['phase'], record['event'], record['path']), ('sdk_import', 'open-for-write', inside))
        for event, args in (('os.remove', (inside, -1)), ('os.mkdir', (inside, 0o777, -1)), ('os.rename', (inside, inside + '2', -1, -1)), ('shutil.rmtree', (inside, None)),
                            ('socket.connect', (None, ('203.0.113.1', 443))), ('socket.getaddrinfo', ('example.com', 443, 0, 0, 0)), ('subprocess.Popen', ('sh', ['sh'], None, None))):
            with self.subTest(event=event): self.denied(event, *args)
        self.assertEqual(self.child.scratch_writes, [])
        self.allowed('open', inside, 'r', os.O_RDONLY)  # reads are not audited as writes

    def test_scratch_tolerates_only_sdk_writes_inside_the_private_folder(self):
        self.child.scratch[0] = os.path.realpath(self.scratch); inside = str(self.scratch / 'sub' / 'key'); outside = str(self.outside / 'key')
        # CPython reports an os.* call without dir_fd as -1, shutil.rmtree as None: both are placeable paths
        for event, args in (('open', (inside, 'wb', os.O_WRONLY | os.O_CREAT)), ('os.remove', (inside, -1)), ('os.mkdir', (inside, 0o777, -1)),
                            ('os.rename', (inside, inside + '.new', -1, -1)), ('shutil.rmtree', (inside, None))):
            with self.subTest(event=event):
                [write] = self.allowed(event, *args)
                self.assertEqual((write['path'], write['by'], write['count']), (os.path.join('sub', 'key'), os.path.basename(__file__), 1))  # relative to the folder, host separator
        for event, args in (('open', (outside, 'w', os.O_WRONLY)), ('os.rename', (inside, outside, -1, -1)), ('os.rename', (outside, inside, -1, -1)),
                            ('os.remove', (inside, 7)), ('os.mkdir', (inside, 0o777, 7)), ('os.rename', (inside, inside + '.new', 7, -1)), ('open', (3, 'w', os.O_WRONLY))):
            with self.subTest(refused=event, args=args): self.denied(event, *args)  # outside, or relative to a descriptor that cannot be placed

    def test_relative_names_are_denied_since_open_does_not_say_relative_to_what(self):
        self.child.scratch[0] = os.path.realpath(self.scratch); cwd = os.getcwd(); os.chdir(self.scratch)
        try:
            self.denied('open', 'key', 'w', os.O_WRONLY | os.O_CREAT)  # os.open('key', ..., dir_fd=<outside>) audits exactly like this
            self.denied('os.remove', 'key', -1)
        finally: os.chdir(cwd)

    def test_every_tolerated_write_is_counted_and_the_record_limit_denies_instead_of_dropping(self):
        self.child.scratch[0] = os.path.realpath(self.scratch); self.child.SCRATCH_LIMIT = 2
        for _ in range(3): self.child.audit('open', (str(self.scratch / 'a'), 'w', os.O_WRONLY))
        self.child.audit('open', (str(self.scratch / 'b'), 'w', os.O_WRONLY))
        self.assertEqual([(w['path'], w['count']) for w in self.child.scratch_writes], [('a', 3), ('b', 1)])
        record = self.denied('open', str(self.scratch / 'c'), 'w', os.O_WRONLY)
        self.assertEqual(record['reason'], 'scratch write record limit reached')  # a denied attempt: the result cannot pass
        self.child.audit('open', (str(self.scratch / 'a'), 'w', os.O_WRONLY)); self.assertEqual(self.child.scratch_writes[0]['count'], 4)

    def test_long_scratch_paths_are_counted_by_their_full_identity_and_only_shown_shortened(self):
        self.child.scratch[0] = os.path.realpath(self.scratch); stem = 'a' * 130  # both names share their first 120 characters
        first, second, third = (str(self.scratch / (stem + suffix)) for suffix in ('-first', '-second', '-third'))
        def one(path): self.child.audit('open', (path, 'w', os.O_WRONLY))
        def two(path): self.child.audit('open', (path, 'w', os.O_WRONLY))
        for path in (first, second, first): one(path)
        two(first)  # same path, another calling function: its own record
        self.assertEqual([(w['path'], w['caller'].rsplit(':', 1)[1], w['count']) for w in self.child.scratch_writes],
                         [(stem[:120], 'one', 2), (stem[:120], 'one', 1), (stem[:120], 'two', 1)])
        self.assertEqual(len({w['identity_sha256'] for w in self.child.scratch_writes}), 3)  # the shortened records stay distinguishable
        self.child.SCRATCH_LIMIT = 3
        record = self.denied('open', third, 'w', os.O_WRONLY)  # a distinct long path still meets the record limit
        self.assertEqual((record['reason'], record['path']), ('scratch write record limit reached', third[:120]))
        one(second); self.assertEqual(self.child.scratch_writes[1]['count'], 2)
        self.denied('open', str(self.outside / stem), 'w', os.O_WRONLY)  # containment is unchanged for long names

    def test_long_sdk_file_names_sharing_their_shown_prefix_stay_separate_records(self):
        self.child.scratch[0] = os.path.realpath(self.scratch); key = str(self.scratch / 'key'); stem = 'b' * 130
        # One stdlib-placed helper performs every write, so `caller` is identical and only the SDK file (`by`) differs;
        # code compiled under a long file name inside SITE stands for an installed SDK file.
        space = {'child': self.child, 'os': os}
        exec(compile("def helper(path): child.audit('open', (path, 'w', os.O_WRONLY))", os.path.join(self.child.STDLIB, 'foundry_test_helper.py'), 'exec'), space)
        writers = []
        for suffix in ('-one.py', '-two.py'):
            exec(compile('def write(path): helper(path)', os.path.join(HERE, stem + suffix), 'exec'), space); writers.append(space['write'])
        for write in writers + writers[:1]: write(key)
        self.assertEqual(len({w['caller'] for w in self.child.scratch_writes}), 1)
        self.assertEqual([(w['by'], w['count']) for w in self.child.scratch_writes], [(stem[:120], 2), (stem[:120], 1)])
        self.assertEqual(len({w['identity_sha256'] for w in self.child.scratch_writes}), 2)

    def test_a_link_inside_the_folder_that_points_outside_is_denied(self):
        self.child.scratch[0] = os.path.realpath(self.scratch)
        try: (self.scratch / 'escape').symlink_to(self.outside, target_is_directory=True)
        except OSError as exc: self.skipTest('SYMLINK_UNAVAILABLE: this host cannot create symbolic links (' + type(exc).__name__ + '); the escaping-link denial did not run')
        self.denied('open', str(self.scratch / 'escape' / 'key'), 'w', os.O_WRONLY | os.O_CREAT)

    def test_package_code_inside_the_folder_is_still_denied(self):
        self.child.scratch[0] = os.path.realpath(self.scratch); self.child.SITE = str(self.outside)  # this caller is no longer installed SDK code
        self.denied('open', str(self.scratch / 'key'), 'w', os.O_WRONLY | os.O_CREAT)

    def test_scratch_never_opens_network_or_processes(self):
        self.child.scratch[0] = os.path.realpath(self.scratch)
        for event, args in (('socket.bind', (None, ('::1', 0))), ('socket.connect', (None, str(self.scratch / 'sock'))), ('socket.sendto', (None, ('203.0.113.1', 53))),
                            ('socket.sendmsg', (None, '/run/systemd/journal/socket')), ('os.system', ('true',)), ('os.posix_spawn', ('/bin/true', ['true'], None))):
            with self.subTest(event=event): self.denied(event, *args)

    def test_graph_phase_denies_network_sockets_but_not_the_asyncio_self_pipe(self):
        self.allowed('socket.__new__', None, socket.AF_INET, socket.SOCK_STREAM, 0)  # SDK import keeps its contract: bind/connect are the denied events
        self.child.phase[0] = 'graph'
        local = getattr(socket, 'AF_UNIX', self.child.AF_UNIX)  # absent from the socket module on Windows; the child is a Linux-lane file and names the family itself
        self.assertEqual(self.allowed('socket.__new__', None, local, socket.SOCK_STREAM, 0), [])  # every asyncio loop makes one
        for family in (socket.AF_INET, socket.AF_INET6):
            with self.subTest(family=family):
                record = self.denied('socket.__new__', None, family, socket.SOCK_STREAM, 0)
                self.assertEqual((record['phase'], record['family']), ('graph', repr(family)[:20]))
        self.denied('socket.connect', None, str(self.scratch / 'sock'))  # an AF_UNIX connect is still denied


class HostPreflight(unittest.TestCase):
    def test_local_wakeup_reports_a_refused_socket_pair_instead_of_raising(self):
        self.assertIn(type(sdk_delivery.local_wakeup()), (type(None), str))  # None here unless an agent/OS sandbox refuses the pair
        class Refusing:
            def __init__(self): self.calls = 0
            def __enter__(self): return self
            def __exit__(self, *exc): return False
            def settimeout(self, value): pass
            def send(self, data): raise PermissionError(1, 'Operation not permitted')
            def recv(self, size): raise AssertionError('recv after a refused send')
        from unittest.mock import patch
        with patch.object(sdk_delivery.socket, 'socketpair', return_value=(Refusing(), Refusing())):
            self.assertEqual(sdk_delivery.local_wakeup(), 'PermissionError: [Errno 1] Operation not permitted')
        with patch.object(sdk_delivery.socket, 'socketpair', side_effect=OSError(97, 'Address family not supported')):
            self.assertEqual(sdk_delivery.local_wakeup(), 'OSError: [Errno 97] Address family not supported')


if __name__ == '__main__':
    unittest.main(verbosity=2)
