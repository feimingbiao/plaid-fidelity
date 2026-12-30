import json
import sqlite3
from unittest.mock import MagicMock

import pytest

from scripts import migrate_sqlite_to_oracle as migration


@pytest.fixture
def source(tmp_path):
    path = tmp_path / 'portfolio.sqlite3'
    with sqlite3.connect(path) as conn:
        conn.executescript('''
            CREATE TABLE snapshots (id INTEGER PRIMARY KEY, captured_at TEXT, payload TEXT);
            CREATE TABLE transaction_batches (id INTEGER PRIMARY KEY, captured_at TEXT, payload TEXT);
            CREATE TABLE historical_window (id INTEGER PRIMARY KEY, payload TEXT);
        ''')
        conn.executemany('INSERT INTO snapshots VALUES (?, ?, ?)', [
            (2, '2026-01-01T01:00:00+00:00', '{"accounts": []}'),
            (50, '2026-02-01T01:00:00+00:00', json.dumps({'text': '测试' * 40000})),
        ])
        conn.execute('INSERT INTO transaction_batches VALUES (7, ?, ?)', ('2026-01-01', '{"transactions": []}'))
        conn.execute('INSERT INTO historical_window VALUES (1, ?)', ('{"rows": []}',))
    return path


@pytest.fixture
def target(monkeypatch):
    backend = sqlite3.connect(':memory:')
    backend.executescript('''
        CREATE TABLE snapshots (id INTEGER PRIMARY KEY, captured_at TEXT, payload TEXT);
        CREATE TABLE transaction_batches (id INTEGER PRIMARY KEY, captured_at TEXT, payload TEXT);
        CREATE TABLE historical_window (id INTEGER PRIMARY KEY, payload TEXT);
    ''')
    statements = []
    fail = {'insert': False, 'reset': False, 'verify': False}

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def setinputsizes(self, **kwargs):
            assert 'payload' in kwargs

        def execute(self, sql, params=None):
            statements.append(sql)
            if sql.startswith('ALTER'):
                if fail['reset'] and 'LIMIT VALUE' in sql:
                    raise RuntimeError('reset failure')
                backend.commit()  # Oracle DDL implicitly commits.
                return
            if sql.startswith('LOCK'):
                return
            if fail['insert'] and sql.startswith('INSERT INTO transaction_batches'):
                raise RuntimeError('insert failure')
            self.result = backend.execute(sql, params or {})

        def fetchall(self):
            rows = self.result.fetchall()
            if fail['verify'] and rows and any(s.startswith('INSERT') for s in statements):
                return []
            return rows

    conn = MagicMock()
    conn.cursor.side_effect = Cursor
    conn.commit.side_effect = backend.commit
    conn.rollback.side_effect = backend.rollback
    pool = MagicMock()
    pool.acquire.return_value.__enter__.return_value = conn
    monkeypatch.setattr(migration.db, 'get_pool', lambda: pool)
    monkeypatch.setattr(migration.db, 'table_name', lambda kind: kind)
    monkeypatch.setattr(migration.db, 'oracledb', MagicMock())
    yield backend, statements, fail
    backend.close()


def test_copy_preserves_every_row_and_retry(source, target):
    before = source.read_bytes()
    data = migration.read_source(source)
    assert migration.migrate(data) == 'empty'
    backend, statements, _ = target
    for kind, columns in migration.TABLES.items():
        assert backend.execute(f'SELECT {columns} FROM {kind} ORDER BY id').fetchall() == data[kind]
    assert sum('START WITH LIMIT VALUE' in sql for sql in statements) == 2
    statements.clear()
    assert migration.migrate(data) == 'matching'
    assert not any(s.startswith('INSERT') for s in statements)
    assert source.read_bytes() == before


def test_conflicting_destination_unchanged(source, target):
    backend, statements, _ = target
    backend.execute("INSERT INTO snapshots VALUES (99, 'today', '{}')")
    backend.commit()
    with pytest.raises(ValueError, match='different data'):
        migration.migrate(migration.read_source(source))
    assert backend.execute('SELECT id FROM snapshots').fetchall() == [(99,)]
    assert not any(s.startswith('ALTER') for s in statements)


@pytest.mark.parametrize('failure', ['insert', 'verify'])
def test_failure_rolls_back_all_tables(source, target, failure):
    backend, _, fail = target
    fail[failure] = True
    with pytest.raises((RuntimeError, ValueError)):
        migration.migrate(migration.read_source(source))
    for kind in migration.TABLES:
        assert backend.execute(f'SELECT COUNT(*) FROM {kind}').fetchone()[0] == 0


def test_retry_finishes_identity_reset(source, target):
    _, _, fail = target
    fail['reset'] = True
    data = migration.read_source(source)
    with pytest.raises(RuntimeError, match='Data was committed'):
        migration.migrate(data)
    fail['reset'] = False
    assert migration.migrate(data) == 'matching'


def test_missing_file_not_created(tmp_path):
    path = tmp_path / 'missing.sqlite3'
    with pytest.raises(FileNotFoundError):
        migration.read_source(path)
    assert not path.exists()


def test_invalid_source_json(source):
    with sqlite3.connect(source) as conn:
        conn.execute("UPDATE snapshots SET payload = 'NaN' WHERE id = 2")
    with pytest.raises(ValueError, match='Invalid JSON'):
        migration.read_source(source)


def test_optional_history(source):
    with sqlite3.connect(source) as conn:
        conn.execute('DROP TABLE historical_window')
    assert migration.read_source(source)['historical_window'] == []


def test_dry_run_does_not_connect(source, monkeypatch, capsys):
    pool = MagicMock(side_effect=AssertionError('Must not connect'))
    monkeypatch.setattr(migration.db, 'get_pool', pool)
    assert migration.main([str(source), '--dry-run']) == 0
    pool.assert_not_called()
    assert 'snapshots: 2 rows' in capsys.readouterr().out
