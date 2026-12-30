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
    if kind not in ('snapshots', 'transaction_batches', 'historical_window'):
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
