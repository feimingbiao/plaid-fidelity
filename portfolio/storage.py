import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from .config import database_path


@contextmanager
def connection():
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS historical_window (
          id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS snapshots (
          id INTEGER PRIMARY KEY, captured_at TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS transaction_batches (
          id INTEGER PRIMARY KEY, captured_at TEXT NOT NULL, payload TEXT NOT NULL);
        ''')
        yield db
        db.commit()
    finally:
        db.close()


def save(payload, kind='snapshots'):
    if kind not in ('snapshots', 'transaction_batches'):
        raise ValueError('Invalid storage kind')
    captured = datetime.now(timezone.utc).isoformat()
    with connection() as db:
        cursor = db.execute(f'INSERT INTO {kind} (captured_at,payload) VALUES (?,?)',
                            (captured, json.dumps(payload, allow_nan=False)))
        return cursor.lastrowid


def snapshots():
    with connection() as db:
        rows = db.execute('SELECT id,captured_at,payload FROM snapshots ORDER BY id').fetchall()
    return [{**json.loads(r[2]), 'id': r[0], 'captured_at': r[1]} for r in rows]


def latest(kind='snapshots'):
    if kind not in ('snapshots', 'transaction_batches'):
        raise ValueError('Invalid storage kind')
    with connection() as db:
        row = db.execute(f'SELECT id,captured_at,payload FROM {kind} ORDER BY id DESC LIMIT 1').fetchone()
    return {**json.loads(row[2]), 'id': row[0], 'captured_at': row[1]} if row else None


def historical_window():
    with connection() as db:
        row = db.execute('SELECT payload FROM historical_window WHERE id = 1').fetchone()
    return json.loads(row[0]) if row else None
