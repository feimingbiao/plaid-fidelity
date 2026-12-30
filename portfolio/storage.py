import json
from datetime import datetime, timezone

import db


def _decode(value):
    # Read CLOBs while the owning connection is still open.
    return json.loads(value.read() if hasattr(value, 'read') else value)


def _row(row):
    return {**_decode(row[2]), 'id': int(row[0]), 'captured_at': row[1]}


def _validate_kind(kind):
    if kind not in ('snapshots', 'transaction_batches'):
        raise ValueError('Invalid storage kind')


def save(payload, kind='snapshots'):
    _validate_kind(kind)
    encoded = json.dumps(payload, allow_nan=False)
    captured = datetime.now(timezone.utc).isoformat()
    with db.oracle_cursor() as cur:
        identifier = cur.var(int)
        cur.setinputsizes(payload=db.oracledb.DB_TYPE_CLOB)
        cur.execute(f'INSERT INTO {db.table_name(kind)} (captured_at,payload) '
                    'VALUES (:captured, :payload) RETURNING id INTO :identifier',
                    captured=captured, payload=encoded, identifier=identifier)
        return int(identifier.getvalue()[0])


def snapshots():
    with db.oracle_cursor() as cur:
        cur.execute(f'SELECT id,captured_at,payload FROM {db.table_name("snapshots")} ORDER BY id')
        return [_row(row) for row in cur.fetchall()]


def latest(kind='snapshots'):
    _validate_kind(kind)
    with db.oracle_cursor() as cur:
        cur.execute(f'SELECT id,captured_at,payload FROM {db.table_name(kind)} '
                    'ORDER BY id DESC FETCH FIRST 1 ROW ONLY')
        row = cur.fetchone()
        return _row(row) if row else None


def historical_window():
    with db.oracle_cursor() as cur:
        cur.execute(f'SELECT payload FROM {db.table_name("historical_window")} WHERE id = 1')
        row = cur.fetchone()
        return _decode(row[0]) if row else None


def save_historical_window(payload):
    encoded = json.dumps(payload, allow_nan=False)
    with db.oracle_cursor() as cur:
        cur.setinputsizes(payload=db.oracledb.DB_TYPE_CLOB)
        cur.execute(f'MERGE INTO {db.table_name("historical_window")} t '
                    'USING (SELECT 1 AS id FROM dual) s ON (t.id = s.id) '
                    'WHEN MATCHED THEN UPDATE SET t.payload = :payload '
                    'WHEN NOT MATCHED THEN INSERT (id, payload) VALUES (1, :payload)',
                    payload=encoded)
