"""Offline storage tests; the application itself only uses Oracle."""
from contextlib import contextmanager
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import db as oracle_db


@pytest.fixture
def oracle_storage(monkeypatch):
    conn = sqlite3.connect(':memory:', check_same_thread=False)
    conn.executescript('''
        CREATE TABLE PF_SNAPSHOTS (id INTEGER PRIMARY KEY, captured_at TEXT, payload TEXT);
        CREATE TABLE PF_TRANSACTION_BATCHES (id INTEGER PRIMARY KEY, captured_at TEXT, payload TEXT);
        CREATE TABLE PF_HISTORICAL_WINDOW (id INTEGER PRIMARY KEY, payload TEXT);
    ''')

    class Cursor:
        def var(self, kind):
            assert kind is int
            self.identifier = Mock()
            return self.identifier

        def setinputsizes(self, **kwargs):
            assert kwargs == {'payload': 'CLOB'}

        def execute(self, sql, **params):
            if 'RETURNING id INTO :identifier' in sql:
                assert params.pop('identifier') is self.identifier
                sql = sql.replace(' RETURNING id INTO :identifier', '')
                self.result = conn.execute(sql, params)
                self.identifier.getvalue.return_value = [self.result.lastrowid]
            elif sql.startswith('MERGE INTO PF_HISTORICAL_WINDOW'):
                assert 'WHEN MATCHED THEN UPDATE' in sql
                self.result = conn.execute('INSERT OR REPLACE INTO PF_HISTORICAL_WINDOW VALUES (1, :payload)', params)
            else:
                self.result = conn.execute(sql.replace('FETCH FIRST 1 ROW ONLY', 'LIMIT 1'), params)

        def fetchone(self):
            return self.result.fetchone()

        def fetchall(self):
            return self.result.fetchall()

    @contextmanager
    def cursor():
        try:
            yield Cursor()
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    monkeypatch.setattr(oracle_db, 'oracle_cursor', cursor)
    monkeypatch.setattr(oracle_db, 'oracledb', SimpleNamespace(DB_TYPE_CLOB='CLOB'))
    monkeypatch.setattr(oracle_db, '_POOL_SETTINGS', SimpleNamespace(oracle_table_prefix='PF_'))
    yield
    conn.close()
