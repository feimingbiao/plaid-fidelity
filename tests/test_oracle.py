from dataclasses import replace
from unittest.mock import MagicMock

import pytest

import config
import db
from portfolio import storage


@pytest.fixture
def cfg(monkeypatch):
    value = config.Settings('portfolio', 'password', 'localhost:1521/service')
    monkeypatch.setattr(db, 'get_settings', lambda: value)
    monkeypatch.setattr(db, '_POOL', None)
    monkeypatch.setattr(db, '_POOL_SETTINGS', None)
    return value


def test_configuration(monkeypatch):
    monkeypatch.setattr(config, 'settings', lambda: {
        'ORACLE_USER': 'user', 'ORACLE_PASSWORD': ' password ',
        'ORACLE_DSN': 'host/service', 'ORACLE_TABLE_PREFIX': 'test_',
        'ORACLE_WALLET_PATH': '~/wallet', 'ORACLE_USE_THICK_CLIENT': 'true'})
    cfg = config.get_settings()
    assert cfg.oracle_password == ' password '
    assert cfg.oracle_service == 'host/service'
    assert cfg.oracle_table_prefix == 'TEST_'
    assert cfg.oracle_wallet_path.endswith('/wallet')
    assert cfg.oracle_use_thick_client
    assert ' password ' not in repr(cfg)


@pytest.mark.parametrize('prefix', ['1BAD', 'A;DROP', 'É_', 'A' * 12])
def test_invalid_prefix(monkeypatch, prefix):
    monkeypatch.setattr(config, 'settings', lambda: {'ORACLE_TABLE_PREFIX': prefix})
    with pytest.raises(ValueError):
        config.get_settings()


def test_wallet_modes(cfg):
    cfg = replace(cfg, oracle_wallet_path='/wallet', oracle_wallet_password='secret')
    assert db._build_pool_kwargs(cfg)['wallet_location'] == '/wallet'
    assert db._build_pool_kwargs(cfg)['wallet_password'] == 'secret'
    thick = db._build_pool_kwargs(replace(cfg, oracle_use_thick_client=True))
    assert thick['config_dir'] == '/wallet'
    assert 'wallet_location' not in thick
    assert 'wallet_password' not in thick


def test_pool_initialization_and_reuse(monkeypatch, cfg):
    driver = MagicMock()
    monkeypatch.setattr(db, 'oracledb', driver)
    conn = driver.create_pool.return_value.acquire.return_value.__enter__.return_value
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.return_value = (0,)
    pool = db.get_pool()
    assert db.get_pool() is pool
    driver.create_pool.assert_called_once_with(user='portfolio', password='password',
        dsn='localhost:1521/service', min=1, max=4, increment=1)
    ddl = [args.args[0] for args in cur.execute.call_args_list if args.args[0].startswith('CREATE TABLE')]
    assert len(ddl) == 6
    assert all('payload CLOB NOT NULL' in sql for sql in ddl[:3])
    assert any('CLOSED_LOTS' in sql and 'short_gain NUMBER' in sql for sql in ddl)
    db.close_pool()
    pool.close.assert_called_once()
    assert db._POOL is None


def test_missing_credentials(monkeypatch, cfg):
    monkeypatch.setattr(db, 'oracledb', MagicMock())
    monkeypatch.setattr(db, 'get_settings', lambda: replace(cfg, oracle_password=''))
    with pytest.raises(RuntimeError, match='ORACLE_PASSWORD'):
        db.get_pool()
    db.oracledb.create_pool.assert_not_called()


@pytest.mark.parametrize('fail', [False, True])
def test_transaction_cleanup(monkeypatch, fail):
    pool = MagicMock()
    monkeypatch.setattr(db, 'get_pool', lambda: pool)
    conn = pool.acquire.return_value.__enter__.return_value
    if fail:
        with pytest.raises(ValueError):
            with db.oracle_cursor():
                raise ValueError('failed write')
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
    else:
        with db.oracle_cursor():
            pass
        conn.commit.assert_called_once()
        conn.rollback.assert_not_called()
    conn.cursor.return_value.__exit__.assert_called_once()
    pool.acquire.return_value.__exit__.assert_called_once()


def test_large_payload_and_storage_kinds(oracle_storage):
    payload = {'description': '测试' * 40000}
    first = storage.save(payload)
    second = storage.save({'accounts': []})
    assert second > first
    assert storage.snapshots()[0]['description'] == payload['description']
    assert storage.latest()['id'] == second
    assert storage.latest('transaction_batches') is None
    storage.save(payload, 'transaction_batches')
    assert storage.latest('transaction_batches')['description'] == payload['description']
    storage.save_historical_window(payload)
    storage.save_historical_window({'rows': []})
    assert storage.historical_window() == {'rows': []}
    with pytest.raises(ValueError):
        storage.save({'value': float('nan')})
    assert len(storage.snapshots()) == 2
    with pytest.raises(ValueError):
        storage.latest('unknown')


def test_clob_decoding():
    lob = MagicMock()
    lob.read.return_value = '{"rows": []}'
    assert storage._decode(lob) == {'rows': []}
    lob.read.assert_called_once()


def test_legacy_closed_schema_accepts_natural_keys_and_no_file_hash():
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value

    def result():
        sql, params = cur.execute.call_args.args
        if 'CHAR_LENGTH' in sql:
            return (64,)
        if 'NULLABLE' in sql:
            return ('N',)
        return (1,)  # Existing tables and account-link column.

    cur.fetchone.side_effect = result
    db._init_schema(conn, 'PF_')
    alterations = [call.args[0] for call in cur.execute.call_args_list if call.args[0].startswith('ALTER TABLE')]
    assert alterations == [
        'ALTER TABLE PF_ACCOUNTS MODIFY (account_key VARCHAR2(200 CHAR))',
        'ALTER TABLE PF_CLOSED_IMPORTS MODIFY (account_key VARCHAR2(200 CHAR))',
        'ALTER TABLE PF_CLOSED_IMPORTS MODIFY (file_hash NULL)',
    ]


def test_explicit_lots_rebuild_uses_new_schema(monkeypatch, cfg):
    monkeypatch.setattr(db, 'table_name', lambda kind: 'PF_CLOSED_LOTS')
    cur = MagicMock()
    cur.fetchone.return_value = (1,)
    db.recreate_closed_lots(cur)
    statements = [call.args[0] for call in cur.execute.call_args_list]
    assert statements[1] == 'DROP TABLE PF_CLOSED_LOTS'
    assert statements[2].startswith('CREATE TABLE PF_CLOSED_LOTS')
    assert "security_type IN ('stock', 'option')" in statements[2]
    assert 'option_symbol VARCHAR2(100 CHAR)' in statements[2]
