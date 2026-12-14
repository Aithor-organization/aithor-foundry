"""Cold upgrades and independent CLI receipt checks using disposable local workspaces."""
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from platform_candidate_v014 import cli, consumer, workspace_copy
from platform_candidate_v014.dependencies import Blocked, write_blobs
from platform_candidate_v014.engine import Engine
from tests.test_third_delivery import simple


class ReleaseWorkspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = self.root / 'work'
        self.saved = self.root / 'backup'
        self.dest = self.root / 'fresh'
        self.src = self.root / 'in'
        write_blobs(self.src, simple())
        engine = Engine(self.store)
        try:
            self.job = engine.prepare(self.src)['id']
        finally:
            engine.close()

    def invoke(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(list(map(str, args)), out, err), code, err.getvalue())
        return json.loads(out.getvalue()) if not code else err.getvalue()

    def test_backup_restore_and_list(self):
        before = self.invoke('jobs', '--workspace', self.store)
        result = self.invoke('backup', '--workspace', self.store, '--out', self.saved)
        self.assertEqual(result['ledger'], 'VERIFIED')
        restore = self.invoke('restore', self.saved, '--sha256', result['sha256'], '--out', self.dest)
        self.assertEqual(restore['sha256'], result['sha256'])
        self.assertEqual(self.invoke('jobs', '--workspace', self.dest), before)
        self.assertEqual(before, [{'job': self.job, 'ledger_state': 'REVIEW_REQUIRED'}])
        self.assertFalse((self.dest / 'platform-owner.json').exists())
        with self.assertRaisesRegex(Blocked, 'DESTINATION_EXISTS'):
            workspace_copy.copy(self.store, self.dest)

    def test_live_and_overlapping_store_refused(self):
        engine = Engine(self.store)
        try:
            with self.assertRaisesRegex(Blocked, 'CLOSED_WORKSPACE'):
                workspace_copy.copy(self.store, self.saved)
        finally:
            engine.close()
        with self.assertRaisesRegex(Blocked, 'OVERLAP'):
            workspace_copy.copy(self.store, self.store / 'nested')
        (self.store / 'platform-ledger.sqlite-wal').write_bytes(b'')
        with self.assertRaisesRegex(Blocked, 'CLOSED_WORKSPACE'):
            workspace_copy.copy(self.store, self.saved)
        self.assertFalse(self.saved.exists())

    def test_damaged_checkpoint_and_untrusted_copy_refused(self):
        result = workspace_copy.copy(self.store, self.saved)
        (self.saved / 'extra').write_bytes(b'added later')
        with self.assertRaisesRegex(Blocked, 'DIGEST_MISMATCH'):
            workspace_copy.copy(self.saved, self.dest, result['sha256'])
        conn = sqlite3.connect(self.store / 'platform-ledger.sqlite')
        with conn:
            conn.execute("UPDATE ledger_heads SET head='changed'")
        conn.close()
        with self.assertRaisesRegex(Blocked, 'LEDGER_BROKEN'):
            workspace_copy.copy(self.store, self.dest)
        self.assertFalse(self.dest.exists())

    def test_interrupted_copy_does_not_publish(self):
        original = workspace_copy._file
        def fail(source, target):
            result = original(source, target)
            if target:
                raise OSError('interrupted')
            return result
        with patch.object(workspace_copy, '_file', side_effect=fail), self.assertRaises(OSError):
            workspace_copy.copy(self.store, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertFalse(list(self.root.glob('.foundry-copy-*')))

    def test_receipt_matches_committed_export_and_rejects_tampering(self):
        self.assertIn('COMMITTED_A', self.invoke('receipt', self.job, '--workspace', self.store, code=2))
        engine = Engine(self.store)
        try:
            row = engine.get(self.job)
            engine.approve(self.job, 'APPROVE ' + row['plan_hash'], engine.review(self.job)['token'])
            engine.save(self.job)
            engine.export(self.job, self.dest)
        finally:
            engine.close()
        pins = self.invoke('receipt', self.job, '--workspace', self.store)
        self.assertEqual(set(pins), set(consumer.PINS))
        path = self.root / 'receipt.json'
        path.write_text(json.dumps(pins))
        self.assertEqual(self.invoke('verify', self.dest, '--pins', path)['status'], 'STATIC_A_PACKAGE_ADMITTED')
        self.assertIn('MUST_BE_SEPARATE', self.invoke('verify', self.dest, '--pins', self.dest / 'manifest.json', code=2))
        (self.dest / 'verification.json').write_text('{}')
        self.invoke('verify', self.dest, '--pins', path, code=2)
        self.invoke('receipt', self.job, '--workspace', self.store, code=2)
