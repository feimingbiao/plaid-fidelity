from contextlib import contextmanager
import csv
import json
from datetime import datetime
from decimal import Decimal
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from portfolio import closed_positions as closed
from portfolio.app import app
from scripts.import_closed_positions import main

HEADER = ['Symbol(CUSIP)', 'Security description', 'Date acquired', 'Date sold', 'Quantity',
          'Cost basis', 'Proceeds', 'Short-term gain/loss', 'Long-term gain/loss']
LOT = ['TEST', 'Synthetic security', '2023-03-01', '2025-01-02', '2.5', '1,000.10', '1,200.25', '200.15', '0']
WASH = ['', '', '', 'Wash Sale', '', '10.25', '0', '-10.25', '0']


def write_csv(path, rows, header=HEADER):
    with path.open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows([list(row) + [''] for row in rows])
    return path


@pytest.fixture
def export(tmp_path):
    return write_csv(tmp_path / 'Test_SYNTHETIC_2025.csv', [LOT, WASH, LOT])


@pytest.fixture
def database(monkeypatch):
    import config
    monkeypatch.setattr(config, 'settings', lambda: {'CLOSED_ACCOUNT_MAP': json.dumps({
        'Test_SYNTHETIC': 'Test connected', 'Other_SYNTHETIC': 'Other connected', 'Other': 'Other connected'})})
    conn = sqlite3.connect(':memory:', check_same_thread=False)
    conn.executescript('''
      CREATE TABLE accounts(account_key TEXT PRIMARY KEY, account_ref TEXT, label TEXT, plaid_account_id TEXT);
      CREATE TABLE snapshots(id INTEGER PRIMARY KEY, payload TEXT);
      CREATE TABLE closed_imports(import_id TEXT PRIMARY KEY, account_key TEXT, export_year INTEGER,
        filename TEXT, file_hash TEXT, imported_at TEXT, row_count INTEGER, UNIQUE(account_key, export_year));
    ''')
    conn.execute('INSERT OR REPLACE INTO snapshots VALUES (1, ?)', (json.dumps({'accounts': [
        {'account_id': 'test-plaid', 'name': 'Test connected', 'mask': '0001'},
        {'account_id': 'other-plaid', 'name': 'Other connected', 'mask': '0002'}]}),))
    conn.commit()
    columns = ', '.join(f'{name} TEXT' for name in closed.FIELDS if name != 'source_row')
    conn.execute(f'CREATE TABLE closed_lots(import_id TEXT, source_row INTEGER, {columns}, PRIMARY KEY(import_id, source_row))')
    state = {'fail': False, 'calls': [], 'bindings': [], 'lot_batches': 0, 'fail_lot_batch': None, 'commits': 0}

    class Cursor:
        def __init__(self):
            self.connection = self

        def cursor(self):
            return Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def setinputsizes(self, **kwargs):
            state['bindings'].append(kwargs)
            assert kwargs['raw_fields'] in ('CLOB', 4000)
            assert kwargs['sold_on'] == 'DATE'
            assert kwargs['cost_basis'] == 'NUMBER'

        def executemany(self, sql, rows):
            state['calls'].append(('executemany', sql, len(rows)))
            if sql.startswith('INSERT INTO closed_lots'):
                state['lot_batches'] += 1
                if state['lot_batches'] == state['fail_lot_batch']:
                    raise RuntimeError('later lot batch failed')
            self.in_batch = True
            try:
                for row in rows:
                    self.execute(sql, row)
            finally:
                self.in_batch = False

        def execute(self, sql, params=None, fetch_decimals=False, **kwargs):
            if not getattr(self, 'in_batch', False):
                state['calls'].append(('execute', sql, None))
            if sql.startswith(('LOCK TABLE', 'ALTER SESSION')):
                return
            if sql.startswith('SELECT i.account_key'):
                assert fetch_decimals is True
            if state['fail'] and sql.startswith('INSERT INTO closed_lots'):
                raise RuntimeError('simulated write failure')
            params = params or kwargs
            params = {key: str(value) if isinstance(value, Decimal) else value.isoformat() if isinstance(value, datetime) else value
                      for key, value in params.items()}
            sql = sql.replace('OFFSET :offset ROWS FETCH NEXT :limit ROWS ONLY', 'LIMIT :limit OFFSET :offset').replace('FETCH FIRST 1 ROW ONLY', 'LIMIT 1')
            self.result = conn.execute(sql, params)

        def fetchone(self):
            return self.result.fetchone()

        def fetchall(self):
            fields = [c[0] for c in self.result.description]
            return [tuple(datetime.fromisoformat(value) if field in ('acquired_on', 'sold_on') and value else value
                          for field, value in zip(fields, row)) for row in self.result.fetchall()]

    @contextmanager
    def cursor():
        try:
            yield Cursor()
            conn.commit()
            state['commits'] += 1
        except Exception:
            conn.rollback()
            raise

    monkeypatch.setattr(closed.db, 'oracle_cursor', cursor)
    monkeypatch.setattr(closed.db, 'table_name', lambda name: name)
    monkeypatch.setattr(closed.db, 'oracledb', SimpleNamespace(DB_TYPE_CLOB='CLOB', DB_TYPE_DATE='DATE', DB_TYPE_NUMBER='NUMBER'))
    yield conn, state
    conn.close()


def test_parser_preserves_duplicates_and_wash(export):
    parsed = closed.parse_file(export)
    assert len(parsed['lots']) == 2
    assert parsed['adjustments'] == 1
    first = parsed['lots'][0]
    assert first['cost_basis'] == Decimal('1000.10')
    assert first['gain_loss'] == Decimal('200.15')
    assert first['wash_short_gain'] == Decimal('-10.25')
    assert parsed['lots'][1]['wash_short_gain'] is None
    assert 'wash_sales' in first['raw_fields']


def test_format_variants_unknown_basis_and_short_dates(tmp_path):
    row = LOT.copy()
    row[2:4] = ['2025-02-03', '2024-01-01']
    row[5] = 'Unknown Cost Basis ***'
    header = [s.title().replace('Short-Term', 'Short Term').replace('Long-Term', 'Long Term') for s in HEADER]
    item = closed.parse_file(write_csv(tmp_path / 'Test_2025.csv', [row], header))
    assert item['lots'][0]['cost_basis'] is None
    assert item['lots'][0]['sold_on'].year == 2024
    assert item['year'] == 2025


def test_orphan_adjustment_and_various(tmp_path):
    row = LOT.copy()
    row[2] = 'Various'
    data = closed.parse_file(write_csv(tmp_path / 'Test_2025.csv', [WASH, row]))
    assert data['lots'][0]['record_type'] == 'adjustment'
    assert data['lots'][0]['sold_on'] is None
    assert data['lots'][1]['acquired_on'] is None


@pytest.mark.parametrize('bad', ['NaN', 'Infinity', '1e999', 'bad value'])
def test_reject_invalid_number(tmp_path, bad):
    row = LOT.copy(); row[5] = bad
    with pytest.raises(ValueError, match='Row 2'):
        closed.parse_file(write_csv(tmp_path / 'Test_2025.csv', [row]))


def test_empty_requires_opt_in(tmp_path):
    path = write_csv(tmp_path / 'Test_2025.csv', [])
    with pytest.raises(ValueError, match='Empty export'):
        closed.parse_file(path)
    assert closed.parse_file(path, allow_empty=True)['lots'] == []


def test_full_replacement_and_natural_account_keys(export, database, tmp_path):
    original = closed.parse_file(export)
    assert original['account_key'] == 'Test_SYNTHETIC'
    assert 'file_hash' not in original and 'label' not in original
    older = closed.parse_file(write_csv(tmp_path / 'Test_SYNTHETIC_2024.csv', [LOT]))
    another = closed.parse_file(write_csv(tmp_path / 'Other_SYNTHETIC_2025.csv', [LOT]))
    result = closed.import_files([original, older, another])
    assert result == {'imported': 3, 'records': 4, 'accounts': 2}
    assert closed.query()['total'] == 4
    closed.import_files([original, older, another])
    assert closed.query()['total'] == 4  # A full rerun replaces, never appends.
    changed = closed.parse_file(write_csv(export, [LOT]))
    closed.import_files([changed])
    assert closed.query()['total'] == 1
    assert closed.query(year=2024)['total'] == 0
    assert closed.query(account=original['account_key'])['total'] == 1
    assert closed.query(security='missing')['total'] == 0
    assert database[0].execute('SELECT COUNT(*) FROM accounts').fetchone()[0] == 1
    assert database[0].execute('SELECT COUNT(*) FROM snapshots').fetchone()[0] == 1
    closed.import_files([closed.parse_file(write_csv(export, []), allow_empty=True)])
    assert closed.query()['total'] == 0


def test_batch_rollback_on_write_failure(export, database):
    closed.import_files([closed.parse_file(export)])
    before = closed.query()
    database[1]['fail'] = True
    changed = closed.parse_file(write_csv(export, [LOT]))
    with pytest.raises(RuntimeError):
        closed.import_files([changed])
    assert closed.query() == before


def test_duplicate_partition_rejected(export, database):
    data = closed.parse_file(export)
    with pytest.raises(ValueError, match='Multiple files'):
        closed.import_files([data, data])
    assert closed.query()['total'] == 0


def test_api_filters_and_page(export, database):
    closed.import_files([closed.parse_file(export)])
    client = TestClient(app)
    response = client.get('/api/closed-positions?year=2025&security=TEST&page_size=1')
    assert response.status_code == 200
    data = response.json()
    assert data['total'] == 2
    assert len(data['rows']) == 1
    assert data['rows'][0]['cost_basis'] == '1010.35'
    assert 'filename' not in response.text and 'account_ref' not in response.text
    assert client.get('/api/closed-positions?page=0').status_code == 422
    assert client.get('/closed-positions').status_code == 200
    assert '/closed-positions' in client.get('/').text


def test_cli_dry_run(export, monkeypatch, capsys):
    monkeypatch.setattr(closed.db, 'get_pool', lambda: pytest.fail('Dry run contacted Oracle'))
    assert main([str(export.parent), '--dry-run']) == 0
    assert export.stem not in capsys.readouterr().out


def test_cli_validates_entire_batch_before_writing(export, monkeypatch, tmp_path):
    write_csv(tmp_path / 'Other_2025.csv', [LOT], header=['wrong'])
    monkeypatch.setattr(closed.db, 'get_pool', lambda: pytest.fail('Invalid batch contacted Oracle'))
    assert main([str(tmp_path)]) == 1


def test_batch_failure_restores_earlier_partitions(export, database, tmp_path, monkeypatch):
    closed.import_files([closed.parse_file(export)])
    before = closed.query()
    first = closed.parse_file(write_csv(export, [LOT]))
    second = closed.parse_file(write_csv(tmp_path / 'Other_2025.csv', [LOT]))
    original_cursor = closed.db.oracle_cursor

    @contextmanager
    def failing_cursor():
        with original_cursor() as cur:
            execute = cur.execute
            insert_count = 0

            def execute_with_failure(sql, *args, **kwargs):
                nonlocal insert_count
                if sql.startswith('INSERT INTO closed_imports'):
                    insert_count += 1
                    if insert_count == 2:
                        raise RuntimeError('second partition failed')
                return execute(sql, *args, **kwargs)

            cur.execute = execute_with_failure
            yield cur

    monkeypatch.setattr(closed.db, 'oracle_cursor', failing_cursor)
    with pytest.raises(RuntimeError, match='second partition'):
        closed.import_files([first, second])
    assert closed.query() == before


def test_single_snapshot_read_and_one_record_write_for_all_files(export, database):
    parsed = closed.parse_file(export)
    exports = [dict(parsed, year=2000 + i, filename=f'Synthetic_{2000+i}.csv') for i in range(63)]
    assert closed.import_files(exports) == {'imported': 63, 'records': 126, 'accounts': 1}
    calls = database[1]['calls']
    selects = [call for call in calls if call[0] == 'execute' and call[1].startswith('SELECT')]
    assert len(selects) == 1 and 'FROM snapshots' in selects[0][1]
    deletes = [call[1] for call in calls if call[0] == 'execute' and call[1].startswith('DELETE')]
    assert deletes == ['DELETE FROM closed_lots', 'DELETE FROM closed_imports', 'DELETE FROM accounts']
    batches = [call for call in calls if call[0] == 'executemany']
    assert [(call[1].split()[2], call[2]) for call in batches] == [
        ('accounts', 1), ('closed_imports', 63), ('closed_lots', 126)]
    assert database[1]['commits'] == 1
    database[1]['calls'].clear()
    assert closed.import_files(exports)['records'] == 126
    assert any(call[0] == 'executemany' for call in database[1]['calls'])


def test_later_record_batch_failure_rolls_back_replacements(export, database, tmp_path):
    original = closed.parse_file(export)
    closed.import_files([original])
    before = closed.query()
    commits = database[1]['commits']
    database[1]['fail_lot_batch'] = database[1]['lot_batches'] + 2
    changed = closed.parse_file(write_csv(export, [LOT, LOT, LOT]))
    other = closed.parse_file(write_csv(tmp_path / 'Other_2025.csv', [LOT]))
    messages = []
    with pytest.raises(RuntimeError, match='later lot batch'):
        closed.import_files([changed, other], batch_size=2, progress=messages.append)
    assert database[1]['commits'] == commits
    assert not any('Transaction committed' in message for message in messages)
    assert closed.query() == before


def test_large_unicode_json_fallback_and_progress(export, database):
    parsed = closed.parse_file(export)
    large = json.dumps({'data': '测' * 1500}, ensure_ascii=False)
    parsed['lots'][1]['raw_fields'] = large
    messages = []
    closed.import_files([parsed], batch_size=1, progress=messages.append)
    assert [binding['raw_fields'] for binding in database[1]['bindings']] == [4000, 'CLOB']
    assert database[0].execute('SELECT raw_fields FROM closed_lots WHERE source_row=4').fetchone()[0] == large
    assert any('Records staged: 2/2' in message for message in messages)
    assert messages[-1].startswith('Transaction committed')
    assert not any(parsed['account_ref'] in message or parsed['filename'] in message for message in messages)


@pytest.mark.parametrize('size', [-1, 10001])
def test_invalid_batch_size(export, monkeypatch, size):
    monkeypatch.setattr(closed.db, 'oracle_cursor', lambda: pytest.fail('Invalid batch contacted Oracle'))
    with pytest.raises(ValueError, match='Batch size'):
        closed.import_files([closed.parse_file(export)], batch_size=size)
    with pytest.raises(SystemExit):
        main([str(export), '--batch-size', str(size)])


@pytest.mark.parametrize('short,long,expected', [(None, '12.35', '12.35'), ('-7.15', None, '-7.15'),
                                                ('0', None, '0'), (None, None, None)])
def test_reported_gain_with_one_term(short, long, expected):
    result = closed.reported_gain(short, long)
    assert (str(result) if result is not None else None) == expected


def test_existing_import_gains_repaired_without_reimport(export, database):
    closed.import_files([closed.parse_file(export)])
    database[0].execute("UPDATE closed_lots SET gain_loss=NULL, short_gain=NULL, long_gain='123.45'")
    database[0].commit()
    assert [row['gain_loss'] for row in closed.query(year=2025)['rows']] == ['113.20', '123.45']


def test_unique_mask_match_and_ambiguous_aliases():
    connected = [{'account_id': 'plaid-one', 'name': 'Actual Fidelity Name', 'mask': '0001'}]
    imported = [('key-one', 'Synthetic_TEST0001', 'Synthetic · opaque', None)]
    result = closed._resolve_accounts(imported, connected)
    assert result['key-one']['label'] == 'Actual Fidelity Name'
    assert result['key-one']['match'] == 'automatic'
    imported.append(('key-two', 'Renamed_TEST0001', 'Renamed · opaque', None))
    assert all(row['match'] == 'unmatched' for row in closed._resolve_accounts(imported, connected).values())
    imported[1] = (*imported[1][:3], 'plaid-one')
    assert closed._resolve_accounts(imported, connected)['key-two']['match'] == 'manual'
    duplicate_masks = connected + [{'account_id': 'plaid-two', 'name': 'Another Name', 'mask': '0001'}]
    assert closed._resolve_accounts(imported[:1], duplicate_masks)['key-one']['match'] == 'unmatched'


def test_direct_env_mapping_groups_source_aliases(export, database, tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, 'settings', lambda: {'CLOSED_ACCOUNT_MAP': json.dumps({
        'Test_SYNTHETIC': 'Test connected', 'Other': 'test-plaid'})})
    first = closed.parse_file(export)
    second = closed.parse_file(write_csv(tmp_path / 'Other_2025.csv', [LOT]))
    closed.import_files([first, second])
    data = TestClient(app).get('/api/closed-positions?account=plaid:test-plaid&year=2025').json()
    assert data['total'] == 3
    assert len(data['summaries']) == 1
    assert data['summaries'][0]['total'] == 3
    assert Decimal(data['summaries'][0]['gain_loss']) == Decimal('590.20')
    assert all(row['account'] == 'Test connected' for row in data['rows'])
    assert data['filters']['accounts'] == [{'id': 'plaid:test-plaid', 'label': 'Test connected'}]
    stored = database[0].execute('SELECT account_key, label, plaid_account_id FROM accounts ORDER BY account_key').fetchall()
    assert stored == [('Other', 'Test connected', 'test-plaid'), ('Test_SYNTHETIC', 'Test connected', 'test-plaid')]


def test_env_account_map_precedence_and_ambiguous_names():
    imported = [('source', 'Retirement_TEST0001', 'Retirement · hash', 'old-id')]
    connected = [{'account_id': 'old-id', 'name': 'Old name', 'mask': '0001'},
                 {'account_id': 'new-id', 'name': 'Name from Overview', 'mask': '0002'}]
    mapping = {'TEST0001': 'Old name', 'Retirement_TEST0001': 'Name from Overview'}
    result = closed._resolve_accounts(imported, connected, mapping)['source']
    assert result['label'] == 'Name from Overview'
    assert result['match'] == 'env'
    assert result['account_id'] == 'new-id'
    connected.append({'account_id': 'third-id', 'name': 'Name from Overview', 'mask': '0003'})
    result = closed._resolve_accounts(imported, connected, mapping)['source']
    assert result['match'] == 'env_unresolved' and result['account_id'] is None
    result = closed._resolve_accounts(imported, connected, {'TEST0001': 'new-id'})['source']
    assert result['account_id'] == 'new-id'
    assert closed._resolve_accounts(imported, connected, {'TEST0001': 'does-not-exist'})['source']['match'] == 'env_unresolved'


def test_env_map_updates_existing_rows_without_reimport(export, database, monkeypatch):
    import config
    parsed = closed.parse_file(export)
    closed.import_files([parsed])
    database[0].execute('INSERT OR REPLACE INTO snapshots VALUES (1, ?)', (json.dumps({'accounts': [
        {'account_id': 'target-id', 'name': 'Actual connected name', 'mask': '0001'}]}),))
    database[0].commit()
    values = {'CLOSED_ACCOUNT_MAP': json.dumps({parsed['account_ref']: 'Actual connected name'})}
    monkeypatch.setattr(config, 'settings', lambda: values)
    response = TestClient(app).get('/api/closed-positions?year=2025').json()
    assert all(row['account'] == 'Actual connected name' for row in response['rows'])
    assert response['filters']['accounts'] == [{'id': 'plaid:target-id', 'label': 'Actual connected name'}]
    with pytest.raises(ValueError, match='CLOSED_ACCOUNT_MAP'):
        closed.set_account_link(parsed['account_key'], None)
    values['CLOSED_ACCOUNT_MAP'] = '{}'
    assert closed.account_links()['imported'][0]['match'] == 'unmatched'


@pytest.mark.parametrize('value', ['[]', '{bad}', '{"key":1}', '{"key":""}', '{" key":"name"}',
                                   '{"key":"name","key":"another"}'])
def test_invalid_env_map_does_not_expose_configuration(monkeypatch, value):
    import config
    monkeypatch.setattr(config, 'settings', lambda: {'CLOSED_ACCOUNT_MAP': value})
    with pytest.raises(ValueError, match='CLOSED_ACCOUNT_MAP') as error:
        config.closed_account_map()
    assert value not in str(error.value)


def test_env_map_dotenv_quoting(tmp_path, monkeypatch):
    import config
    (tmp_path / '.env').write_text("CLOSED_ACCOUNT_MAP='{\"TEST0001\":\"Example Account (Joint)\"}'\n")
    monkeypatch.setattr(config, 'BASE_DIR', tmp_path)
    monkeypatch.setenv('CLOSED_ACCOUNT_MAP', '{}')
    assert config.closed_account_map() == {'TEST0001': 'Example Account (Joint)'}


@pytest.mark.parametrize('mapping', [{}, {'Test_SYNTHETIC': 'not-a-saved-account'}])
def test_bad_mapping_preserves_entire_previous_dataset(export, database, monkeypatch, mapping):
    import config
    original = closed.parse_file(export)
    closed.import_files([original])
    before = {table: database[0].execute(f'SELECT * FROM {table}').fetchall()
              for table in ('accounts', 'closed_imports', 'closed_lots', 'snapshots')}
    database[1]['calls'].clear()
    monkeypatch.setattr(config, 'settings', lambda: {'CLOSED_ACCOUNT_MAP': json.dumps(mapping)})
    with pytest.raises(ValueError, match='CLOSED_ACCOUNT_MAP'):
        closed.import_files([original])
    assert not any(call[1].startswith('DELETE') for call in database[1]['calls'])
    for table, rows in before.items():
        assert database[0].execute(f'SELECT * FROM {table}').fetchall() == rows


def test_no_files_cannot_clear_database(database):
    with pytest.raises(ValueError, match='No exports'):
        closed.import_files([])
    assert not database[1]['calls']


def test_missing_mapping_details_list_all_sources_and_example_keys():
    exports = [dict(account_ref='Roth_TEST0001', filename='Roth_TEST0001_2025.csv'),
               dict(account_ref='Roth_TEST0001', filename='Roth_TEST0001_2026.csv'),
               dict(account_ref='Other_TEST0002', filename='Other_TEST0002_2025.csv')]
    with pytest.raises(ValueError) as error:
        closed._mapped_accounts(exports, [{'account_id': 'one', 'name': 'Example account'}], {})
    message = str(error.value)
    assert '2 source account(s)' in message
    assert 'File 1: "Roth_TEST0001_2025.csv" (same source in 2 files)' in message
    assert '"Roth_TEST0001", "TEST0001"' in message
    assert 'File 3: "Other_TEST0002_2025.csv"' in message
    assert 'Merge this entry into your existing CLOSED_ACCOUNT_MAP JSON object' in message
    assert '{"Roth_TEST0001": "<exact Connected accounts name or Plaid account_id>"}' in message


def test_target_mapping_errors_distinguish_missing_and_ambiguous():
    exports = [dict(account_ref='Synthetic', filename='Synthetic_2025.csv')]
    connected = [{'account_id': 'one', 'name': 'Duplicate'}, {'account_id': 'two', 'name': 'Duplicate'}]
    with pytest.raises(ValueError, match='matches 2 connected accounts; use a unique Plaid account_id'):
        closed._mapped_accounts(exports, connected, {'Synthetic': 'Duplicate'})
    with pytest.raises(ValueError, match='does not match any name or account_id'):
        closed._mapped_accounts(exports, connected, {'Synthetic': 'Missing'})
    with pytest.raises(ValueError, match='No saved connected accounts'):
        closed._mapped_accounts(exports, [], {'Synthetic': 'Missing'})


def test_cli_mapping_error_prints_actionable_details(export, database, monkeypatch, capsys):
    import config
    monkeypatch.setattr(config, 'settings', lambda: {'CLOSED_ACCOUNT_MAP': '{}'})
    assert main([str(export)]) == 1
    message = capsys.readouterr().err
    assert export.name in message
    assert 'Checked these case-sensitive keys' in message
    assert 'no replacement was committed' in message
    assert not any(call[1].startswith('DELETE') for call in database[1]['calls'])


@pytest.mark.parametrize('raw,expected', [
    ('INO(45773H102)', ('INO', 'stock', None)),
    ('ETHU250926P120(8062929GE)', ('ETHU', 'option', 'ETHU250926P120')),
    ('-AAPL260116C200(FAKE)', ('AAPL', 'option', 'AAPL260116C200')),
    ('ABC1260116P12.5', ('ABC1', 'option', 'ABC1260116P12.5')),
    ('BRK.B(FAKE)', ('BRK.B', 'stock', None)),
])
def test_normalize_stock_and_option_symbols(raw, expected):
    result = closed.normalize_security(raw)
    assert (result['symbol'], result['security_type'], result['option_symbol']) == expected
    assert result['security_key'] == expected[0]


def test_underlying_filter_includes_stock_and_contracts(tmp_path, database):
    rows = []
    for symbol in ('ETHU(FAKE)', 'ETHU250926P120(FAKE)', 'ETHU251017C150(FAKE)'):
        row = LOT.copy(); row[0] = symbol
        rows.append(row)
    parsed = closed.parse_file(write_csv(tmp_path / 'Test_SYNTHETIC_2025.csv', rows))
    assert 'ETHU250926P120(FAKE)' in parsed['lots'][1]['raw_fields']
    closed.import_files([parsed])
    data = TestClient(app).get('/api/closed-positions?security=ETHU').json()
    assert data['total'] == 3
    assert len(data['summaries']) == 1
    assert data['summaries'][0]['total'] == 3
    assert Decimal(data['summaries'][0]['gain_loss']) == Decimal('600.45')
    assert {row['symbol'] for row in data['rows']} == {'ETHU'}
    assert {row['security_type'] for row in data['rows']} == {'stock', 'option'}
    assert len(data['filters']['securities']) == 1
    assert data['rows'][1]['option_symbol'] == 'ETHU250926P120'


def test_rebuild_only_after_mapping_validation(export, database, monkeypatch):
    import config
    monkeypatch.setattr(config, 'settings', lambda: {'CLOSED_ACCOUNT_MAP': '{}'})
    monkeypatch.setattr(closed.db, 'recreate_closed_lots', lambda cur: pytest.fail('Rebuilt before validation'))
    with pytest.raises(ValueError, match='CLOSED_ACCOUNT_MAP'):
        closed.import_files([closed.parse_file(export)], recreate_lots=True)


def test_rebuild_error_does_not_claim_old_lots_preserved(export, database, monkeypatch):
    parsed = closed.parse_file(export)
    closed.import_files([parsed])
    conn = database[0]

    def rebuild(cur):
        # Model Oracle's implicit DDL commits, then simulate a failed insertion.
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name='closed_lots'").fetchone()[0]
        conn.commit()
        conn.execute('DROP TABLE closed_lots')
        conn.execute(ddl)
        conn.commit()
        database[1]['fail'] = True

    monkeypatch.setattr(closed.db, 'recreate_closed_lots', rebuild)
    with pytest.raises(closed.ClosedLotsRebuildError, match='previous closed lots may already have been removed'):
        closed.import_files([parsed], recreate_lots=True)
    assert conn.execute('SELECT COUNT(*) FROM closed_lots').fetchone()[0] == 0


@pytest.mark.parametrize('filters', [{}, {'account': 'plaid:test-plaid'}])
def test_unfiltered_summary_has_no_lots(export, database, filters):
    closed.import_files([closed.parse_file(export)])
    database[1]['calls'].clear()
    data = closed.query(page_size=1, **filters)
    assert data['rows'] == []
    assert data['details_available'] is False
    assert data['total'] == 2
    assert len(data['summaries']) == 1
    summary = data['summaries'][0]
    assert summary['total'] == 2
    assert Decimal(summary['gain_loss']) == Decimal('390.05')
    assert Decimal(summary['cost_basis']) == Decimal('2010.45')
    assert not any('OFFSET' in sql for _, sql, _ in database[1]['calls'])


@pytest.mark.parametrize('filters', [{'year': 2025}, {'security': 'TEST'}])
def test_filtered_totals_cover_all_pages(export, database, filters):
    closed.import_files([closed.parse_file(export)])
    first = closed.query(page_size=1, **filters)
    second = closed.query(page_size=1, page=2, **filters)
    assert first['details_available'] is True
    assert len(first['rows']) == len(second['rows']) == 1
    assert first['rows'][0]['source_row'] != second['rows'][0]['source_row']
    assert first['summaries'] == second['summaries']
    assert Decimal(first['summaries'][0]['gain_loss']) == Decimal('390.05')
    assert closed.query(year=2024)['summaries'] == []


def test_summary_preserves_unknown_gains(export, database):
    closed.import_files([closed.parse_file(export)])
    database[0].execute('UPDATE closed_lots SET short_gain=NULL, long_gain=NULL, wash_short_gain=NULL, wash_long_gain=NULL')
    assert closed.query()['summaries'][0]['gain_loss'] is None
    database[0].execute("UPDATE closed_lots SET long_gain='123.45'")
    summary = closed.query()['summaries'][0]
    assert summary['short_gain'] is None
    assert Decimal(summary['gain_loss']) == Decimal('246.90')


def test_signed_wash_adjustments_reconcile_lots_and_totals(tmp_path, database):
    adjustment = ['', '', '', 'Wash Sale', '', '-50.00', '0', '50.00', '0']
    path = write_csv(tmp_path / 'Test_SYNTHETIC_2019.csv', [LOT, adjustment, LOT])
    closed.import_files([closed.parse_file(path)])
    data = closed.query(year=2019)
    assert {row['year'] for row in data['rows']} == {2019}
    assert {row['sold_on'] for row in data['rows']} == {'2025-01-02'}
    summary = data['summaries'][0]
    for field, expected in [('cost_basis', '1950.20'), ('proceeds', '2400.50'),
                            ('short_gain', '450.30'), ('gain_loss', '450.30')]:
        assert Decimal(summary[field]) == Decimal(expected)
        assert sum(Decimal(row[field]) for row in data['rows']) == Decimal(expected)
    # Reading adjustments does not modify their stored values or apply them twice.
    assert closed.query(year=2019)['summaries'] == data['summaries']
    assert closed.query(year=2025)['total'] == 0


def test_analysis_reconciles_across_symbols_years_and_types(tmp_path, database):
    option = ['-TEST250117P50', 'Synthetic option', *LOT[2:]]
    other = ['OTHER', 'Other stock', *LOT[2:]]
    unknown = ['UNKNOWN', 'Unknown gains', *LOT[2:7], '--', '--']
    first = closed.parse_file(write_csv(tmp_path / 'Test_SYNTHETIC_2019.csv', [LOT, WASH, option, other, unknown]))
    second = closed.parse_file(write_csv(tmp_path / 'Other_SYNTHETIC_2025.csv', [LOT]))
    closed.import_files([first, second])
    data = closed.query(page_size=1)
    assert data['rows'] == []
    expected = sum(Decimal(row['gain_loss']) for row in data['summaries'])
    for rows in data['analytics'].values():
        assert sum(Decimal(row['gain_loss'] or '0') for row in rows) == expected
        assert sum(row['lots'] for row in rows) == 5
        assert sum(row['missing_gain'] for row in rows) == 1
    symbols = {row['key']: row for row in data['analytics']['symbols']}
    assert Decimal(symbols['TEST']['stock_gain']) == Decimal('390.05')
    assert Decimal(symbols['TEST']['option_gain']) == Decimal('200.15')
    assert symbols['UNKNOWN']['gain_loss'] is None
    assert [row['key'] for row in data['analytics']['years']] == ['2019', '2025']
    filtered = closed.query(year=2019, security='TEST', account='plaid:test-plaid', page_size=1)
    assert len(filtered['rows']) == 1
    assert filtered['analytics']['symbols'][0]['lots'] == 2
    assert Decimal(filtered['analytics']['symbols'][0]['gain_loss']) == Decimal('390.05')
    assert filtered['analytics'] == closed.query(year=2019, security='TEST', account='plaid:test-plaid', page_size=1, page=2)['analytics']
    assert closed.query(security='missing')['analytics'] == {'years': [], 'symbols': [], 'types': []}
