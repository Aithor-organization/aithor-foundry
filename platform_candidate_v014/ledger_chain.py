"""Chain append-only histories with a local checkpoint per table.

During the first schema migration only, previously unhashed histories receive
hashes. A checkpoint catches tail truncation. This detects inconsistent local
edits, not a writer who rewrites both the ledger and its checkpoints or restores
an earlier copy of the entire database. Callers own the enclosing transaction.
"""
from .dependencies import canonical, digest

SCHEMA = 'foundry-ledger-chain/1'
TABLES = {'approval_log': ('job', 'plan_hash', 'decision', 'presence', 'at'),
          'recovery_log': ('job', 'attempt', 'event', 'name', 'source', 'target', 'detail', 'at'),
          'export_log': ('job', 'attempt', 'event', 'destination', 'mode', 'detail', 'at'),
          'installed_sdk_checks': ('job', 'attempt', 'event', 'folder', 'file', 'file_sha256', 'detail', 'at')}


def genesis(table):
    return digest((SCHEMA + ':' + table).encode('utf-8'))


def link(prev, table, values):
    return digest(canonical([prev, table, list(values)]))


def migrate(db):
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    initialized = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_heads'").fetchone()
    db.execute('CREATE TABLE IF NOT EXISTS ledger_heads(name TEXT PRIMARY KEY, last_seq INTEGER, head TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS approval_log(seq INTEGER PRIMARY KEY, job TEXT, plan_hash TEXT, decision TEXT, presence TEXT, at TEXT)')
    migrated = {}
    for table, columns in TABLES.items():
        present = {c[1] for c in db.execute(f'PRAGMA table_info({table})')}
        legacy = not initialized and not {'prev_hash', 'row_hash'}.intersection(present)
        for column in ('prev_hash', 'row_hash'):
            if column not in present:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {column} TEXT')
        if not legacy:
            continue
        prev, seq, count = genesis(table), 0, 0
        for row in db.execute(f"SELECT seq,{','.join(columns)} FROM {table} ORDER BY seq"):
            seq = row[0]
            value = link(prev, table, tuple(row)[1:])
            db.execute(f'UPDATE {table} SET prev_hash=?,row_hash=? WHERE seq=?', (prev, value, seq))
            prev = value
            count += 1
        db.execute('INSERT INTO ledger_heads VALUES(?,?,?)', (table, seq, prev))
        migrated[table] = count
    return migrated


def append(db, table, values):
    columns = TABLES[table]
    if len(values) != len(columns):
        raise ValueError('LEDGER_ROW_SHAPE')
    last = db.execute(f'SELECT seq,row_hash FROM {table} ORDER BY seq DESC LIMIT 1').fetchone()
    seq, prev = (0, genesis(table)) if last is None else tuple(last)
    row_hash = link(prev, table, values)
    query = 'INSERT INTO %s(%s,prev_hash,row_hash) VALUES(%s)' % (table, ','.join(columns), ','.join('?' * (len(columns) + 2)))
    cursor = db.execute(query, (*values, prev, row_hash))
    # A boot-time recovery event may be necessary even on a broken store.
    # Never replace a mismatched checkpoint with the tip of an invalid history.
    db.execute('UPDATE ledger_heads SET last_seq=?, head=? WHERE name=? AND last_seq=? AND head=?',
               (cursor.lastrowid, row_hash, table, seq, prev))


def verify(db, migrated=None):
    report = {'schema': SCHEMA, 'status': 'OK', 'tables': {}}
    for table, columns in TABLES.items():
        prev, seq, count, problem = genesis(table), 0, 0, None
        for row in db.execute(f"SELECT seq,{','.join(columns)},prev_hash,row_hash FROM {table} ORDER BY seq"):
            seq, *values, row_prev, row_hash = row
            count += 1
            if row_hash is None:
                problem = f'row {seq} has no chain hash'
            elif row_prev != prev:
                problem = f'row {seq} does not follow the previous row'
            elif seq != count or any(v is not None and type(v) is not str for v in values) or row_hash != link(prev, table, values):
                problem = f'row {seq} was changed after it was recorded'
            if problem:
                break
            prev = row_hash
        anchor = db.execute('SELECT last_seq,head FROM ledger_heads WHERE name=?', (table,)).fetchone()
        if not problem and (anchor is None or tuple(anchor) != (seq, prev)):
            problem = 'checkpoint mismatch'
        report['tables'][table] = {'rows': count, 'backfilled': (migrated or {}).get(table, 0), 'problem': problem}
        if problem:
            report['status'] = 'BROKEN'
    return report


def broken(report):
    return '; '.join('%s: %s' % (t, v['problem']) for t, v in report['tables'].items() if v['problem'])
