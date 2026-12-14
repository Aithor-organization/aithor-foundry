"""Hash chain over the engine's append-only ledger tables (platform_candidate_v014.ledger_chain).

Pure chain checks run on an in-memory SQLite copy of the legacy tables; the engine checks open a real workspace and
edit its SQLite file the way an operator with file access could.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from platform_candidate_v014 import ledger_chain as chain
from platform_candidate_v014.engine import Engine
from platform_candidate_v014.dependencies import Blocked

DDL = {'recovery_log': 'CREATE TABLE recovery_log(seq INTEGER PRIMARY KEY, job TEXT, attempt TEXT, event TEXT, name TEXT, source TEXT, target TEXT, detail TEXT, at TEXT)',
       'export_log': 'CREATE TABLE export_log(seq INTEGER PRIMARY KEY, job TEXT, attempt TEXT, event TEXT, destination TEXT, mode TEXT, detail TEXT, at TEXT)',
       'installed_sdk_checks': 'CREATE TABLE installed_sdk_checks(seq INTEGER PRIMARY KEY, job TEXT, attempt TEXT, event TEXT, folder TEXT, file TEXT, file_sha256 TEXT, detail TEXT, at TEXT)'}
ROW = ('a' * 32, 'attempt', 'PLANNED', None, 'src', 'dst', '{"k":1}', '2026-11-18T00:00:00+00:00')


def store(case, legacy_rows=0):
    db = sqlite3.connect(':memory:')
    case.addCleanup(db.close)
    for sql in DDL.values(): db.execute(sql)
    for i in range(legacy_rows):  # a store written before the chain existed
        db.execute('INSERT INTO recovery_log(job,attempt,event,name,source,target,detail,at) VALUES(?,?,?,?,?,?,?,?)', ROW[:2] + ('LEGACY%d' % i,) + ROW[3:])
    migrated = chain.migrate(db)
    return (db, migrated) if legacy_rows else db


def add(db, n=3, table='recovery_log'):
    for i in range(n): chain.append(db, table, ROW[:2] + ('E%d' % i,) + ROW[3:] if table == 'recovery_log' else ('j', 'a', 'E%d' % i, 'd', 'A', '{}', 'at') if table == 'export_log' else ('j', 'a', 'E%d' % i, 'f', None, None, '{}', 'at'))


class ChainTests(unittest.TestCase):
    def test_fresh_rows_verify(self):
        db = store(self); add(db); add(db, table='export_log'); add(db, table='installed_sdk_checks')
        report = chain.verify(db)
        self.assertEqual(report['status'], 'OK'); self.assertEqual(report['tables']['recovery_log'], {'rows': 3, 'backfilled': 0, 'problem': None})

    def test_first_row_links_to_the_table_genesis(self):
        db = store(self); add(db, 1)
        prev, = db.execute('SELECT prev_hash FROM recovery_log').fetchone()
        self.assertEqual(prev, chain.genesis('recovery_log')); self.assertNotEqual(chain.genesis('recovery_log'), chain.genesis('export_log'))

    def test_changed_value_is_detected(self):
        db = store(self); add(db)
        db.execute("UPDATE recovery_log SET detail='{\"k\":2}' WHERE seq=2")
        report = chain.verify(db)
        self.assertEqual(report['status'], 'BROKEN'); self.assertIn('row 2 was changed', report['tables']['recovery_log']['problem'])

    def test_removed_middle_row_is_detected(self):
        db = store(self); add(db); db.execute('DELETE FROM recovery_log WHERE seq=2')
        self.assertIn('row 3 does not follow', chain.verify(db)['tables']['recovery_log']['problem'])

    def test_row_added_past_the_engine_is_detected_not_repaired(self):
        db = store(self); add(db, 2)
        db.execute('INSERT INTO recovery_log(job,attempt,event,name,source,target,detail,at) VALUES(?,?,?,?,?,?,?,?)', ROW)
        report = chain.verify(db)
        self.assertIn('row 3 has no chain hash', report['tables']['recovery_log']['problem'])
        self.assertIsNone(db.execute('SELECT row_hash FROM recovery_log WHERE seq=3').fetchone()[0])
        add(db, 1)  # a later engine append after the unhashed row keeps the break visible
        self.assertEqual(chain.verify(db)['status'], 'BROKEN')

    def test_rewritten_hash_without_matching_values_is_detected(self):
        db = store(self); add(db)
        db.execute("UPDATE recovery_log SET event='FORGED', row_hash=? WHERE seq=3", ('0' * 64,))
        self.assertIn('row 3 was changed', chain.verify(db)['tables']['recovery_log']['problem'])

    def test_legacy_rows_are_chained_once(self):
        db, migrated = store(self, legacy_rows=2)
        first = chain.verify(db, migrated)
        self.assertEqual((first['status'], first['tables']['recovery_log']['backfilled']), ('OK', 2))
        add(db, 1)
        again = chain.verify(db)
        self.assertEqual((again['status'], again['tables']['recovery_log']['backfilled'], again['tables']['recovery_log']['rows']), ('OK', 0, 3))

    def test_tail_loss_or_cleared_hash_is_never_repaired_on_restart(self):
        for command in ('DELETE FROM recovery_log WHERE seq=3', 'UPDATE recovery_log SET row_hash=NULL WHERE seq=1',
                        'DELETE FROM ledger_heads'):
            db = store(self)
            add(db)
            db.execute(command)
            chain.migrate(db)
            self.assertEqual(chain.verify(db)['status'], 'BROKEN')
            db.close()

    def test_append_refuses_wrong_shape(self):
        with self.assertRaises(ValueError): chain.append(store(self), 'export_log', ROW)


def ledger_problem(engine):
    return chain.broken(chain.verify(engine.db))


class EngineChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'work'

    def open(self):
        engine = Engine(self.root); self.addCleanup(lambda: engine.db.close() if engine.db else None)
        return engine

    def test_engine_records_are_chained_and_reopen_clean(self):
        engine = self.open()
        engine.record(engine.entry('b' * 32, 'x', 'PLANNED'), engine.entry('b' * 32, 'x', 'COMPLETED'))
        engine.export_record('b' * 32, 'x', 'INTENT', self.tmp.name, 'A')
        self.assertEqual(engine.integrity['status'], 'OK'); engine.close()
        reopened = self.open()
        self.assertEqual(reopened.integrity['status'], 'OK'); self.assertEqual(reopened.integrity['tables']['recovery_log']['rows'], 2)
        reopened._intact(); reopened.close()

    def test_edited_store_blocks_state_changes_but_still_opens(self):
        engine = self.open(); engine.record(engine.entry('c' * 32, 'x', 'PLANNED'), engine.entry('c' * 32, 'x', 'COMPLETED')); engine.close()
        db = sqlite3.connect(self.root / 'platform-ledger.sqlite')
        with db: db.execute("UPDATE recovery_log SET event='FAILED' WHERE seq=1")
        db.close()
        reopened = self.open()
        self.assertEqual(reopened.integrity['status'], 'BROKEN')
        self.assertEqual(reopened.list(), [])  # reading stays available
        with self.assertRaisesRegex(Blocked, 'LEDGER_INTEGRITY_BROKEN: recovery_log: row 1 was changed'): reopened.approve('c' * 32, 'APPROVE x')
        with self.assertRaisesRegex(Blocked, 'LEDGER_INTEGRITY_BROKEN'): reopened.export('c' * 32, self.tmp.name)
        with self.assertRaisesRegex(Blocked, 'LEDGER_INTEGRITY_BROKEN'): reopened.apply('c' * 32)
        with self.assertRaisesRegex(Blocked, 'LEDGER_INTEGRITY_BROKEN'): reopened.run_sdk_check('c' * 32, 'v', 'w')
        reopened.close()

    def test_moves_toward_refusal_stay_allowed_on_a_broken_store(self):
        engine = self.open(); engine.record(engine.entry('d' * 32, 'x', 'PLANNED')); engine.close()
        db = sqlite3.connect(self.root / 'platform-ledger.sqlite')
        with db:
            db.execute("UPDATE recovery_log SET event='EDITED' WHERE seq=1")
            db.execute("INSERT INTO jobs(id,source,source_hash,payload,plan_hash,state) VALUES('eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee','s','h','{}','p','APPLYING')")
        db.close()
        reopened = self.open()  # the boot reset still marks the interrupted job, and the earlier break stays reported
        self.assertEqual([r['state'] for r in reopened.db.execute('SELECT state FROM jobs').fetchall()], ['UNKNOWN_RECOVERY_REQUIRED'])
        self.assertEqual(reopened.integrity['status'], 'BROKEN'); self.assertIn('row 1 was changed', ledger_problem(reopened))
        reopened.close()


if __name__ == '__main__':
    unittest.main()
