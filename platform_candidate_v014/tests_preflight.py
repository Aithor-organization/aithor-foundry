"""A package preflight never starts the SDK or imports an input module."""
import io
import json
import unittest
from unittest.mock import patch

from . import cli, consumer, preflight, tests
from .dependencies import Blocked


class Preflight(unittest.TestCase):
    setUp, tearDown = tests.Tests.setUp, tests.Tests.tearDown
    prepare, approved, ready = tests.Tests.prepare, tests.Tests.approved, tests.Tests.ready

    def export(self):
        job = self.ready()['id']
        self.engine.export(job, self.root / 'pkg')
        return self.engine.get(job)

    def test_cli_and_incomplete_review(self):
        row = self.export()
        self.engine.close()
        out = io.StringIO()
        code = cli.main(['preflight', row['id'], '--workspace', str(self.root / 'work'), '--json'], out, io.StringIO())
        self.engine = tests.Engine(self.root / 'work')
        report = json.loads(out.getvalue())
        self.assertEqual((code, report['status']), (2, 'ATTENTION'))
        self.assertEqual(report['sdk']['target'], 'langgraph')
        self.assertEqual(report['agent_execution'], 'NOT_RUN')
        self.assertFalse(report['release_authorized'])
        self.assertIn('SECURITY_REVIEW_REQUIRED', report['issues'])
        self.assertIn('SDK_FILES_NOT_CHECKED', report['issues'])
        self.assertEqual(report['environment'], {'status': 'NOT_CHECKED'})

    def test_pins_precede_readiness(self):
        with self.assertRaisesRegex(Blocked, 'PREFLIGHT_NEEDS_PINNED'):
            preflight.check(self.prepare())
        row = self.export()
        (self.root / 'pkg/source/graph.py').write_text('raise RuntimeError()', encoding='utf-8')
        with self.assertRaises(Blocked):
            preflight.check(row, check_env=True)

    def test_partial_or_invalid_sdk_inputs(self):
        row = self.export()
        with self.assertRaisesRegex(Blocked, 'TOGETHER'):
            preflight.check(row, venv='absent')
        with self.assertRaisesRegex(Blocked, 'SDK_ENVIRONMENT_MISSING'):
            preflight.check(row, venv=self.root / 'absent', wheelhouse=self.root / 'missing')

    def test_environment_only_iterates_selected_names(self):
        row = self.export()
        package = consumer.consume(row['export_path'], row['export_pins'])
        package['diagnostics']['candidate'].update(environment_count=51, environment_names=['KEY', 'GONE'], write_candidates=1)
        class Keys:
            def __iter__(self):
                return iter(['KEY', 'UNRELATED'])
            def __getitem__(self, key):
                raise AssertionError('must never read an environment value')
        with patch.object(consumer, 'consume', return_value=package), patch.object(preflight.os, 'environ', Keys()):
            report = preflight.check(row, check_env=True)
        self.assertEqual(report['environment'], {'status': 'NAMES_ONLY', 'checked': 2, 'missing': ['GONE']})
        self.assertNotIn('UNRELATED', json.dumps(report))
        self.assertIn('GONE', preflight.text(report))
        self.assertTrue({'REVIEW_EFFECT_PERMISSIONS', 'ENVIRONMENT_NAMES_MISSING', 'STATIC_SCAN_INCOMPLETE'} <= set(report['issues']))

    def test_linux_lock_and_review_are_required_together(self):
        row = self.export()
        package = consumer.consume(row['export_path'], row['export_pins'])
        package['security_review']['status'] = 'REVIEWED'
        proof = dict(lock_sha256='1' * 64, wheels_verified_by_lock_hash=38, python={'pyvenv_version': '3.14.1'}, not_bound=['stdlib'])
        with patch.object(consumer, 'consume', return_value=package), patch.object(preflight.sdk_delivery, 'environment', return_value=proof), \
                patch.object(preflight.sys, 'platform', 'linux'), patch.object(preflight.platform, 'machine', return_value='x86_64'):
            report = preflight.check(row, venv='prepared', wheelhouse='wheels')
            self.assertEqual(report['status'], 'CHECKS_PASSED')
            self.assertFalse(report['release_authorized'])
            package['profile'] = 'unsupported'
            self.assertIn('NO_INSTALLED_SDK_TARGET', preflight.check(row)['issues'])
