"""Pooled Oracle connections and schema initialization for portfolio storage."""
from contextlib import contextmanager
import os
import threading

from config import get_settings

try:
    import oracledb
except ImportError:
    oracledb = None

_POOL = None
_POOL_SETTINGS = None
_POOL_LOCK = threading.Lock()
_THICK_INITIALIZED = False


def _build_pool_kwargs(cfg):
    kwargs = dict(user=cfg.oracle_user, password=cfg.oracle_password,
                  dsn=cfg.oracle_service, min=1, max=4, increment=1)
    if cfg.oracle_wallet_path:
        kwargs['config_dir'] = cfg.oracle_wallet_path
        if not cfg.oracle_use_thick_client:
            kwargs['wallet_location'] = cfg.oracle_wallet_path
            if cfg.oracle_wallet_password:
                kwargs['wallet_password'] = cfg.oracle_wallet_password
    return kwargs


def _closed_lots_columns(prefix):
    return f"""import_id VARCHAR2(32 CHAR) NOT NULL REFERENCES {prefix}CLOSED_IMPORTS(import_id),
                source_row NUMBER NOT NULL, record_type VARCHAR2(20 CHAR) NOT NULL, security_key VARCHAR2(500 CHAR) NOT NULL,
                symbol VARCHAR2(100 CHAR), security_type VARCHAR2(6 CHAR) CHECK (security_type IN ('stock', 'option')),
                option_symbol VARCHAR2(100 CHAR), description VARCHAR2(500 CHAR),
                acquired_on DATE, acquired_text VARCHAR2(100 CHAR), sold_on DATE,
                quantity NUMBER, proceeds NUMBER, cost_basis NUMBER, gain_loss NUMBER,
                short_gain NUMBER, long_gain NUMBER, wash_cost_basis NUMBER, wash_proceeds NUMBER,
                wash_short_gain NUMBER, wash_long_gain NUMBER, raw_fields CLOB NOT NULL,
                PRIMARY KEY (import_id, source_row)"""


def recreate_closed_lots(cur):
    """Explicit schema rebuild: Oracle DDL commits and cannot be rolled back."""
    table = table_name('closed_lots')
    cur.execute('SELECT COUNT(*) FROM USER_TABLES WHERE TABLE_NAME=:1', [table])
    if cur.fetchone()[0]:
        cur.execute(f'DROP TABLE {table}')
    cfg = _POOL_SETTINGS or get_settings()
    cur.execute(f'CREATE TABLE {table} ({_closed_lots_columns(cfg.oracle_table_prefix)})')


def _init_schema(conn, prefix):
    with conn.cursor() as cur:
        for name in ('SNAPSHOTS', 'TRANSACTION_BATCHES', 'HISTORICAL_WINDOW'):
            table = prefix + name
            cur.execute('SELECT COUNT(*) FROM USER_TABLES WHERE TABLE_NAME = :1', [table])
            if cur.fetchone()[0]:
                continue
            columns = ('id NUMBER PRIMARY KEY CHECK (id = 1), payload CLOB NOT NULL'
                       if name == 'HISTORICAL_WINDOW' else
                       'id NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, '
                       'captured_at VARCHAR2(40 CHAR) NOT NULL, payload CLOB NOT NULL')
            try:
                cur.execute(f'CREATE TABLE {table} ({columns})')
            except oracledb.DatabaseError as exc:
                # Another process may initialize the same schema concurrently.
                if exc.args[0].code != 955:
                    raise

        # Relational closed-position imports, isolated from Plaid snapshots.
        schemas = {
            'ACCOUNTS': "account_key VARCHAR2(200 CHAR) PRIMARY KEY, account_ref VARCHAR2(200 CHAR) NOT NULL, label VARCHAR2(200 CHAR) NOT NULL, plaid_account_id VARCHAR2(200 CHAR)",
            'CLOSED_IMPORTS': f"""import_id VARCHAR2(32 CHAR) PRIMARY KEY,
                account_key VARCHAR2(200 CHAR) NOT NULL REFERENCES {prefix}ACCOUNTS(account_key),
                export_year NUMBER(4) NOT NULL, filename VARCHAR2(500 CHAR) NOT NULL,
                imported_at VARCHAR2(40 CHAR) NOT NULL,
                row_count NUMBER NOT NULL, UNIQUE (account_key, export_year)""",
            'CLOSED_LOTS': _closed_lots_columns(prefix),
        }
        for name, columns in schemas.items():
            table = prefix + name
            cur.execute('SELECT COUNT(*) FROM USER_TABLES WHERE TABLE_NAME = :1', [table])
            if cur.fetchone()[0]:
                continue
            try:
                cur.execute(f'CREATE TABLE {table} ({columns})')
            except oracledb.DatabaseError as exc:
                if exc.args[0].code != 955:
                    raise

        # Upgrade existing installations without changing their imported data.
        cur.execute("SELECT COUNT(*) FROM USER_TAB_COLUMNS WHERE TABLE_NAME=:1 AND COLUMN_NAME='PLAID_ACCOUNT_ID'",
                    [prefix + 'ACCOUNTS'])
        if not cur.fetchone()[0]:
            try:
                cur.execute(f'ALTER TABLE {prefix}ACCOUNTS ADD (plaid_account_id VARCHAR2(200 CHAR))')
            except oracledb.DatabaseError as exc:
                if exc.args[0].code != 1430:
                    raise

        # Older installs used a 64-character hash key and a required file hash.
        # Widen keys and make the obsolete hash optional before any import DML.
        for name in ('ACCOUNTS', 'CLOSED_IMPORTS'):
            cur.execute("SELECT CHAR_LENGTH FROM USER_TAB_COLUMNS WHERE TABLE_NAME=:1 AND COLUMN_NAME='ACCOUNT_KEY'",
                        [prefix + name])
            row = cur.fetchone()
            if row and row[0] < 200:
                cur.execute(f'ALTER TABLE {prefix}{name} MODIFY (account_key VARCHAR2(200 CHAR))')
        cur.execute("SELECT NULLABLE FROM USER_TAB_COLUMNS WHERE TABLE_NAME=:1 AND COLUMN_NAME='FILE_HASH'",
                    [prefix + 'CLOSED_IMPORTS'])
        row = cur.fetchone()
        if row and row[0] == 'N':
            cur.execute(f'ALTER TABLE {prefix}CLOSED_IMPORTS MODIFY (file_hash NULL)')


def get_pool():
    global _POOL, _POOL_SETTINGS, _THICK_INITIALIZED
    with _POOL_LOCK:
        if _POOL is not None:
            return _POOL
        if oracledb is None:
            raise RuntimeError('Oracle driver missing; run pip install -r requirements.txt')
        cfg = get_settings()
        missing = [name for name, value in [('ORACLE_USER', cfg.oracle_user),
                   ('ORACLE_PASSWORD', cfg.oracle_password), ('ORACLE_SERVICE', cfg.oracle_service)] if not value]
        if missing:
            raise RuntimeError('Missing Oracle configuration: ' + ', '.join(missing))
        if cfg.oracle_wallet_path and not os.path.isdir(cfg.oracle_wallet_path):
            raise RuntimeError('Oracle wallet directory does not exist')
        if cfg.oracle_use_thick_client and not _THICK_INITIALIZED:
            kwargs = {}
            if cfg.oracle_client_lib_dir:
                kwargs['lib_dir'] = cfg.oracle_client_lib_dir
            if cfg.oracle_wallet_path:
                kwargs['config_dir'] = cfg.oracle_wallet_path
            oracledb.init_oracle_client(**kwargs)
            _THICK_INITIALIZED = True
        pool = oracledb.create_pool(**_build_pool_kwargs(cfg))
        try:
            with pool.acquire() as conn:
                _init_schema(conn, cfg.oracle_table_prefix)
        except Exception:
            pool.close()
            raise
        _POOL_SETTINGS = cfg
        _POOL = pool
        return pool


def close_pool():
    global _POOL, _POOL_SETTINGS
    with _POOL_LOCK:
        if _POOL is not None:
            _POOL.close()
            _POOL = None
            _POOL_SETTINGS = None


def table_name(kind):
    if kind not in ('snapshots', 'transaction_batches', 'historical_window', 'accounts', 'closed_imports', 'closed_lots'):
        raise ValueError('Invalid storage kind')
    cfg = _POOL_SETTINGS or get_settings()
    return cfg.oracle_table_prefix + kind.upper()


@contextmanager
def oracle_cursor():
    with get_pool().acquire() as conn:
        try:
            with conn.cursor() as cur:
                yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
