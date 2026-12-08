"""The container check without Docker: what the two containers are given, how a report is judged, and what is refused
before any container starts. tests_sealed_container_docker runs real containers."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import sealed_container as sc, review_view
from .dependencies import Blocked, cores, write_blobs
from .engine import Engine

sys.path.insert(0, str(Path(__file__).absolute().parents[1]))
from tests import test_sdk_entry as t

PASSING = {'import': 'ok', 'limit': 200, 'bad': [{'input': 'None', 'verdict': 'rejected', 'network_attempts': 0}],
           'good': {'raised': 'APIConnectionError', 'message': 'Connection error.', 'network_attempts': 3, 'first_hosts': ['api.openai.com']}}


def exported(root):
    """An exported sealed OpenAI Agents package and its engine (no security core, as in the other unit tests)."""
    write_blobs(root / 'input', t.OPENAI); engine = Engine(root / 'work')
    row = engine.prepare(root / 'input', 200); job = row['id']
    engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token']); engine.apply(job); engine.verify(job); engine.export(job, root / 'out')
    return engine, job


class Commands(unittest.TestCase):
    def test_the_run_container_is_isolated_and_mounts_read_only(self):
        command = sc.run_command('img@sha256:x', '/c/env', '/c/source', '/c/child.py', {'bad': [], 'good': 'x'}, 'n')
        for option in (['--network', 'none'], ['--cap-drop', 'ALL'], ['--security-opt', 'no-new-privileges'], ['--read-only'], ['--rm'],
                       ['--pids-limit', '256'], ['--memory', '2g'], ['-v', '/c/source:/pkg:ro'], ['-v', '/c/env:/env:ro'], ['-v', '/c/child.py:/child.py:ro']):
            self.assertTrue(any(command[i:i + len(option)] == option for i in range(len(command))), option)
        self.assertNotIn('0:0', command[command.index('--user') + 1])
        self.assertEqual(command[command.index('img@sha256:x') + 1:command.index('img@sha256:x') + 4], ['/env/venv/bin/python', '-I', '-B'])

    def test_only_the_download_has_network_and_it_installs_nothing(self):
        download, install = sc.download_command('img@sha256:x', '/c/env', 'n'), sc.install_command('img@sha256:x', '/c/env', 'n')
        for command in (download, install): self.assertEqual([command[i + 1] for i, a in enumerate(command) if a == '-v'], ['/c/env:/env'])  # the package is never mounted
        self.assertEqual((download[download.index('--network') + 1], install[install.index('--network') + 1]), ('bridge', 'none'))
        self.assertIn('download', download[-1]); self.assertNotIn('install', download[-1]); self.assertNotIn('/env/venv', download[-1])
        self.assertIn('--only-binary=:all:', download[-1]); self.assertIn('--isolated', download[-1])
        self.assertIn('--no-index', install[-1]); self.assertIn('--memory', install)
        self.assertNotIn('freeze', install[-1])  # no interpreter of the venv starts after installing, here
        self.assertTrue(all('@sha256:' in image for image in sc.IMAGES.values()))

    def test_a_dependency_that_is_not_a_plain_requirement_is_refused(self):
        self.assertEqual(sc.requirements_of(['openai-agents==0.23.1', 'pydantic-ai-slim[openai]==2.64.0', 'httpx>=0.27,<1']),
                         ['openai-agents==0.23.1', 'pydantic-ai-slim[openai]==2.64.0', 'httpx>=0.27,<1'])
        for bad in ('openai-agents\n--index-url https://attacker.example/simple', '--no-binary :all:', 'x @ https://e.example/x.whl',
                    'x; python_version<"3"', '-e .', './local'):
            with self.subTest(bad), self.assertRaisesRegex(Blocked, 'CONTAINER_CHECK_DEPENDENCY_UNSUPPORTED'): sc.requirements_of([bad])

    def test_probes_follow_the_entry_shape(self):
        self.assertEqual(sc.probes({'keys': None}, 5)['bad'], [None, 7, ['x'], 'xxxxxx'])
        keyed = sc.probes({'keys': ['topic']}, 3)
        self.assertEqual((keyed['good'], keyed['bad'][3]), ({'topic': 'x'}, {'topic': 'xxxx'}))
        clash = sc.probes({'keys': ['extra']}, 3)
        self.assertNotEqual(clash['bad'][2], clash['good'])  # the extra-key probe never uses an approved key
        crowded = sc.probes({'keys': ['extra', 'foundry_extra_0', 'foundry_extra_1']}, 3)
        self.assertEqual(set(crowded['bad'][2]) - set(crowded['good']), {'foundry_extra_2'})


class Judge(unittest.TestCase):
    def test_a_guard_that_refuses_before_the_network_passes(self):
        outcome, findings, notes = sc.judge(PASSING, 200, 1, 0)
        self.assertIn('not evidence against', notes[-1])
        self.assertEqual((outcome, findings), ('GUARD_OBSERVED_IN_CONTAINER', []))
        self.assertIn('api.openai.com', notes[0]); self.assertIn('NOT_RUN', notes[1])

    def test_an_agent_that_fails_before_any_network_call_is_not_a_pass(self):
        early = dict(PASSING, good={'raised': 'ValueError', 'message': '1 validation error for Crew', 'network_attempts': 0, 'first_hosts': []})
        outcome, findings, notes = sc.judge(early, 200, 1, 0)
        self.assertEqual(outcome, 'AGENT_FAILED_BEFORE_NETWORK')
        self.assertIn('ValueError before any network call: 1 validation error for Crew', findings[0])
        self.assertFalse([n for n in notes if 'NOT_RUN' in n])  # the model was never the reason
        answered = dict(PASSING, good={'returned': 'done', 'network_attempts': 0, 'first_hosts': []})
        self.assertEqual(sc.judge(answered, 200, 1, 0)[0], 'GUARD_OBSERVED_IN_CONTAINER')  # an agent that answers without a model

    def test_each_failure_is_named(self):
        def bad(**change): return dict(PASSING, bad=[dict(PASSING['bad'][0], **change)])
        self.assertIn('not refused', sc.judge(bad(verdict='not_rejected'), 200)[1][0])
        self.assertIn('2 network attempts before the refusal', sc.judge(bad(network_attempts=2), 200)[1][0])
        self.assertIn('not the approved 200', sc.judge(dict(PASSING, limit=999), 200)[1][0])
        self.assertEqual(sc.judge(dict(PASSING, **{'import': 'failed: ImportError: no openai'}), 200)[0], 'IMPORT_FAILED')
        refused = dict(PASSING, good={'raised': 'ValueError', 'message': 'Foundry input contract rejected', 'network_attempts': 0})
        self.assertIn('good input was refused', sc.judge(refused, 200)[1][0])
        self.assertEqual(sc.judge(None, 200)[0], 'RUN_FAILED')
        forged = {'import': 'ok', 'limit': 200, 'bad': [{'verdict': 'rejected', 'network_attempts': 0}]}  # no good result, then os._exit(7)
        self.assertEqual(sc.judge(forged, 200, 1, 7)[0], 'RUN_FAILED')
        self.assertEqual(sc.judge(dict(forged, good={}), 200, 4, 0)[0], 'RUN_FAILED')  # not every probe answered
        self.assertEqual(sc.judge(dict(forged, good={}), 200, 1, 0)[0], 'RUN_FAILED')  # the good probe has no result
        for malformed in ([], {'import': 'ok', 'limit': 200, 'bad': [None]}, {'import': 'ok', 'limit': 200, 'bad': [{'verdict': 'rejected'}]}, 'x'):
            with self.subTest(malformed): self.assertEqual(sc.judge(malformed, 200, 1, 0)[0], 'RUN_FAILED')
        hosts = dict(PASSING, good={'raised': 'RuntimeError', 'message': 'x', 'network_attempts': 0, 'first_hosts': [1]})
        self.assertEqual(sc.judge(hosts, 200, 1, 0)[0], 'RUN_FAILED')

    @unittest.skipIf(os.name == 'nt', 'Windows has no host user id; the container runs as nobody there')
    def test_root_is_refused(self):
        with patch('os.getuid', return_value=0), self.assertRaisesRegex(Blocked, 'CONTAINER_CHECK_ROOT_USER'): sc.isolation('n')

    def test_on_windows_the_container_runs_as_nobody(self):
        with patch('os.name', 'nt'):
            command = sc.isolation('n')
        self.assertEqual(command[command.index('--user') + 1], '65534:65534')


class Stream(unittest.TestCase):
    def test_output_is_drained_bounded_and_marks_are_counted_over_all_of_it(self):
        import sys as _sys
        script = ("import os,sys; sys.stdout.write('FOUNDRY_CONTAINER_RESULT old\\n' + 'x' * (1 << 21) + '\\nFOUNDRY_CONTAINER_RESULT new\\n'); "
                  "sys.stdout.flush(); os.write(2, b'e' * (1 << 21))")
        with tempfile.TemporaryDirectory() as name:
            code, out, marks = sc.run([_sys.executable, '-I', '-c', script], 60, None, 'unused', Path(name) / 'err.log')
            self.assertEqual((code, marks), (0, 2)); self.assertLessEqual(len(out), sc.OUTPUT_LIMIT)
            self.assertEqual((Path(name) / 'err.log').stat().st_size, sc.OUTPUT_LIMIT)
            burst = "import os; os.write(2, b'x' * (65 * %d))" % sc.OUTPUT_LIMIT  # finishes before the first poll
            with self.assertRaisesRegex(Blocked, 'OUTPUT_TOO_LARGE'): sc.run([_sys.executable, '-I', '-c', burst], 60, None, 'unused', Path(name) / 'burst.log')
            flood = "import os\nwhile True: os.write(2, b'x' * 65536)"
            with patch.object(sc.subprocess, 'run'), self.assertRaisesRegex(Blocked, 'OUTPUT_TOO_LARGE'):
                sc.run([_sys.executable, '-I', '-c', flood], 60, None, 'unused', Path(name) / 'flood.log')


class Engine_(unittest.TestCase):
    def test_without_docker_nothing_runs_and_the_refusal_is_recorded(self):
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')), patch.object(sc, 'docker_ready', return_value=False), \
                patch.object(sc.subprocess, 'Popen', side_effect=AssertionError('nothing may start')):
            engine, job = exported(Path(name))
            try:
                text = review_view.sdk_text(engine, engine.get(job), engine.sdk_checks(job))
                self.assertIn('Container check / 격리 실행 확인: NOT_RUN', text)
                check = engine.run_container_check(job)
                self.assertEqual((check['outcome'], check['source']), ('REJECTED', 'container_run'))
                self.assertIn('CONTAINER_UNAVAILABLE', check['code'])
            finally: engine.close()  # Windows cannot delete the workspace while its ledger is open

    def test_a_changed_package_is_refused_before_any_container(self):
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')), patch.object(sc, 'docker_ready', return_value=True), \
                patch.object(sc.subprocess, 'Popen', side_effect=AssertionError('nothing may start')):
            engine, job = exported(Path(name))
            try:
                entry = Path(name) / 'out/source/foundry_entry.py'; entry.write_bytes(entry.read_bytes().replace(b'LIMIT = 200', b'LIMIT = 9999'))
                self.assertIn('CONTAINER_CHECK_PACKAGE_CHANGED', engine.run_container_check(job)['code'])
            finally: engine.close()  # Windows cannot delete the workspace while its ledger is open

    def test_other_profiles_are_not_checked_in_a_container(self):
        from tests.test_cloud_pure_logic import graph_blobs
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            root = Path(name); write_blobs(root / 'input', graph_blobs()); engine = Engine(root / 'work')
            try:
                row = engine.prepare(root / 'input', 200)
                with self.assertRaisesRegex(Blocked, 'CONTAINER_CHECK_SEALED_SDK_ONLY'): engine.run_container_check(row['id'])
            finally: engine.close()  # Windows cannot delete the workspace while its ledger is open


class Desktop(unittest.TestCase):
    def test_the_button_is_offered_for_an_exported_sdk_agent_and_records_its_check(self):
        import time, tkinter as tk
        from .desktop import Desktop as App
        try: root = tk.Tk()
        except tk.TclError as exc: self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this Tk check did not run and is not a pass')
        root.withdraw()
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')), patch.object(sc, 'docker_ready', return_value=False):
            engine, job = exported(Path(name)); engine.close()
            ui = App(root, Path(name) / 'work')
            try:
                ui.job = job; ui.render()
                self.assertEqual(str(ui.widgets['container_run'].cget('state')), 'normal')
                ui.submit('container_run', None)
                for _ in range(400):
                    ui.poll()
                    if not ui.busy: break
                    time.sleep(0.05)
                self.assertIsNone(ui.failure)
                self.assertEqual(ui.engine.sdk_checks(job)[-1]['source'], 'container_run')
                self.assertIn('CONTAINER_UNAVAILABLE', ui.text.get('1.0', 'end'))
            finally: ui.close()


if __name__ == '__main__':
    unittest.main()
