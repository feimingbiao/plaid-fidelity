import copy
from datetime import date, timedelta
from unittest.mock import call, patch

import pytest
from fastapi.testclient import TestClient

from portfolio import analytics, storage
from portfolio.app import app
from portfolio.plaid import PlaidClient, PlaidError


@pytest.fixture
def snapshot():
    return {
        'captured_at': '2026-12-19T18:00:00+00:00',
        'accounts': [
            {'account_id': 'ira', 'name': 'IRA', 'type': 'investment', 'subtype': 'ira', 'balances': {'current': 1500, 'iso_currency_code': 'USD'}},
            {'account_id': 'broker', 'name': 'Brokerage', 'type': 'investment', 'subtype': 'brokerage', 'balances': {'current': 500, 'iso_currency_code': 'USD'}},
            {'account_id': 'card', 'name': 'Card', 'type': 'credit', 'balances': {'current': 100, 'iso_currency_code': 'USD'}},
            {'account_id': 'euro', 'name': 'EUR', 'type': 'investment', 'balances': {'current': 900, 'iso_currency_code': 'EUR'}},
        ],
        'holdings': [
            {'account_id': 'ira', 'security_id': 'stock', 'quantity': 10, 'institution_price': 100, 'institution_value': 1000, 'cost_basis': 800, 'iso_currency_code': 'USD'},
            {'account_id': 'broker', 'security_id': 'stock', 'quantity': 5, 'institution_price': 100, 'institution_value': 500, 'cost_basis': None, 'iso_currency_code': 'USD'},
            {'account_id': 'broker', 'security_id': 'vol', 'quantity': -10, 'institution_price': 20, 'institution_value': -200, 'cost_basis': 250, 'iso_currency_code': 'USD'},
            {'account_id': 'broker', 'security_id': 'opt', 'quantity': -2, 'institution_price': 2, 'institution_value': -400, 'cost_basis': None, 'iso_currency_code': 'USD'},
            {'account_id': 'ira', 'security_id': 'cash', 'quantity': 50, 'institution_price': 1, 'institution_value': 50, 'cost_basis': 50, 'iso_currency_code': 'USD'},
            {'account_id': 'ira', 'security_id': 'closed', 'quantity': 0, 'institution_value': 0, 'iso_currency_code': 'USD'},
        ],
        'securities': [
            {'security_id': 'stock', 'name': 'Example stock', 'ticker_symbol': 'EXM', 'type': 'equity', 'sector': 'Technology'},
            {'security_id': 'vol', 'name': 'Volatility product', 'ticker_symbol': 'UVXY', 'type': 'etf'},
            {'security_id': 'opt', 'name': 'Example put', 'ticker_symbol': 'EXM-PUT', 'type': 'derivative', 'option_contract': {'expiration_date': '2027-01-15', 'strike_price': 100, 'contract_type': 'put', 'underlying_security_ticker': 'EXM'}},
            {'security_id': 'cash', 'name': 'Cash', 'type': 'cash', 'is_cash_equivalent': True},
        ], 'request_ids': {'holdings': 'test-request'},
    }


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('PORTFOLIO_DB', str(tmp_path / 'test.sqlite3'))
    return tmp_path


def test_empty_is_unknown_not_zero():
    result = analytics.overview({'accounts': [], 'holdings': [], 'securities': []})
    assert result['positions_count'] == 0
    assert 'does not mean' in result['warnings'][0]
    assert result['daily_pl'] is None


def test_values_basis_shorts_and_currencies(snapshot):
    rows = analytics.positions(snapshot)
    assert len(rows) == 5
    assert rows[0]['unrealized_gain'] == 200
    assert rows[1]['unrealized_gain'] is None
    assert rows[2]['short'] and rows[2]['unrealized_gain'] is None
    overview = analytics.overview(snapshot)
    summary = {t['currency']: t for t in overview['totals']}
    assert not any('Short-position profit' in w or 'Unrealized gain covers only' in w for w in overview['warnings'])
    assert summary['USD']['net_reported_balance'] == 1900
    assert summary['EUR']['net_reported_balance'] == 900
    assert summary['USD']['cash_equivalents'] == 50
    assert summary['USD']['unrealized_gain_known_long_positions'] == 200


def test_missing_balance_and_zero_basis(snapshot):
    snapshot['accounts'][2]['balances']['current'] = None
    snapshot['holdings'][0]['cost_basis'] = 0
    result = analytics.overview(snapshot)
    assert any('partial' in w for w in result['warnings'])
    assert analytics.positions(snapshot)[0]['unrealized_gain'] == 1000


def test_concentration_consolidates_without_short_netting(snapshot):
    groups = analytics.concentration(snapshot)
    stock = next(g for g in groups if g['key'] == 'stock')
    assert stock['net_value'] == 1500
    assert stock['gross_weight_pct'] == pytest.approx(1500/2150*100)
    assert sum(g['gross_weight_pct'] for g in groups) == pytest.approx(100)


def test_options_and_short_scenario(snapshot):
    option = analytics.option_positions(snapshot)[0]
    assert option['illustrative_assignment_notional'] == 20000
    assert option['assumed_multiplier'] == 100
    result = analytics.scenario(snapshot)['results'][0]
    assert result['estimated_change'] == -500  # stock -300; short UVXY -200; cash flat
    assert result['excluded_positions'] == 1  # option excluded, not repriced linearly


def test_missing_option_metadata_is_still_excluded(snapshot):
    snapshot['securities'][2].pop('option_contract')
    snapshot['securities'][2]['subtype'] = 'option'
    assert analytics.option_positions(snapshot)[0]['strike'] is None
    assert analytics.scenario(snapshot)['results'][0]['excluded_positions'] == 1


def test_history_deduplicates_days_resets_on_coverage_change(snapshot):
    first = copy.deepcopy(snapshot)
    first['captured_at'] = '2026-12-18T18:00:00+00:00'
    intraday = copy.deepcopy(snapshot)
    intraday['captured_at'] = '2026-12-19T09:00:00+00:00'
    snapshot['accounts'][0]['balances']['current'] = 1300
    next_day = copy.deepcopy(snapshot)
    next_day['captured_at'] = '2026-12-20T18:00:00+00:00'
    next_day['accounts'] = next_day['accounts'][1:]
    rows = [r for r in analytics.performance([first, intraday, snapshot, next_day]) if r['currency'] == 'USD']
    assert len(rows) == 3
    assert rows[1]['change_since_previous_day'] == -200
    assert rows[1]['balance_drawdown_pct'] == pytest.approx((1700/1900-1)*100)
    assert rows[2]['coverage_changed']
    assert rows[2]['change_since_previous_day'] is None


def test_favicon_is_linked_and_served():
    client = TestClient(app)
    assert 'rel="icon" type="image/png" href="/static/favicon.png"' in client.get('/').text
    response = client.get('/static/favicon.png')
    assert response.status_code == 200
    assert response.headers['content-type'] == 'image/png'
    assert response.content.startswith(b'\x89PNG\r\n\x1a\n')


def test_api_storage_and_security(db, snapshot):
    client = TestClient(app)
    assert client.get('/api/overview').json()['snapshot_id'] is None
    with patch('portfolio.app.PlaidClient') as plaid:
        plaid.return_value.snapshot.return_value = snapshot
        assert client.post('/api/sync').status_code == 200
        plaid.return_value.refresh.assert_not_called()
    assert len(storage.snapshots()) == 1
    assert len(client.get('/api/positions?symbol=EXM').json()) == 2
    assert len(client.get('/api/positions?short_only=true').json()) == 2
    assert client.get('/api/options').json()['positions'][0]['strike'] == 100
    assert client.get('/api/concentration?group_by=sector').status_code == 200
    assert client.get('/api/concentration?group_by=bad').status_code == 422
    assert client.post('/api/scenario', json={'market_shock': -2}).status_code == 422
    assert client.post('/api/sync', headers={'Origin': 'https://attacker.example'}).status_code == 403
    assert client.get('/api/accounts', headers={'Host': 'attacker.example'}).status_code == 400
    assert client.get('/.env').status_code == 404
    assert client.get('/static/../.env').status_code == 404
    assert client.get('/').status_code == 200
    before = storage.latest()['id']
    with patch('portfolio.app.PlaidClient') as plaid:
        plaid.return_value.snapshot.side_effect = PlaidError('PRODUCT_NOT_READY', 'request-test')
        assert client.post('/api/sync').status_code == 502
    assert storage.latest()['id'] == before


def test_refresh_saves_only_after_success_and_releases_lock(db, snapshot):
    client = TestClient(app)
    storage.save(snapshot)
    with patch('portfolio.app.PlaidClient') as plaid:
        plaid.return_value.refresh.side_effect = PlaidError('REFRESH_FAILED', 'refresh-error')
        assert client.post('/api/refresh').status_code == 502
        plaid.return_value.snapshot.assert_not_called()
        assert len(storage.snapshots()) == 1
    with patch('portfolio.app.PlaidClient') as plaid:
        plaid.return_value.refresh.return_value = {'request_id': 'refresh-ok'}
        plaid.return_value.snapshot.return_value = snapshot
        response = client.post('/api/refresh')
        assert response.status_code == 200
        assert plaid.return_value.method_calls == [call.refresh(), call.snapshot()]
        assert response.json()['request_ids']['refresh'] == 'refresh-ok'
        assert len(storage.snapshots()) == 2
    from portfolio.app import sync_lock
    with sync_lock, patch('portfolio.app.PlaidClient') as plaid:
        assert client.post('/api/refresh').status_code == 409
        plaid.assert_not_called()
    assert client.post('/api/refresh', headers={'Origin': 'https://attacker.example'}).status_code == 403


def test_refresh_endpoint():
    plaid = object.__new__(PlaidClient)
    with patch.object(plaid, 'post', return_value={'request_id': 'refresh-ok'}) as post:
        assert plaid.refresh() == {'request_id': 'refresh-ok'}
        post.assert_called_once_with('/investments/refresh')


def test_transaction_range_and_pagination(db):
    client = TestClient(app)
    tomorrow = (date.today()+timedelta(days=1)).isoformat()
    assert client.post('/api/transactions/sync', json={'start_date':tomorrow, 'end_date':tomorrow}).status_code == 422
    plaid = object.__new__(PlaidClient)
    with patch.object(plaid, 'post', side_effect=[
        {'investment_transactions':[{'investment_transaction_id':'1'}], 'securities':[], 'total_investment_transactions':2},
        {'investment_transactions':[{'investment_transaction_id':'2'}], 'securities':[], 'total_investment_transactions':2, 'request_id':'p2'},
    ]) as post:
        data = plaid.transactions(date.today(), date.today())
        assert len(data['transactions']) == 2
        assert post.call_args_list[1].kwargs['options']['offset'] == 1
    with patch.object(plaid, 'post', return_value={'investment_transactions':[], 'securities':[], 'total_investment_transactions':2}):
        with pytest.raises(PlaidError):
            plaid.transactions(date.today(), date.today())


def test_partial_account_coverage_and_holdings_currency(snapshot):
    snapshot['holdings'][0]['iso_currency_code'] = 'JPY'
    result = analytics.overview(snapshot)
    jpy = next(t for t in result['totals'] if t['currency'] == 'JPY')
    assert jpy['holdings_value'] == 1000
    assert jpy['net_reported_balance'] is None
    assert result['accounts_without_holdings'] == ['EUR']
    assert any('incomplete' in w for w in result['warnings'])


def test_transaction_defaults_match_server_calendar(db):
    from portfolio.app import TransactionRange
    class FixedDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 25)
    with patch('portfolio.app.date', FixedDate):
        data = TestClient(app).get('/api/transactions').json()
        assert data['max_date'] == '2026-12-25'
        assert data['default_start_date'] == '2026-11-25'
        assert data['min_date'] == (FixedDate.today() - timedelta(days=730)).isoformat()
        TransactionRange(start_date=data['default_start_date'], end_date=data['max_date'])
        with pytest.raises(ValueError, match='ending today or earlier'):
            TransactionRange(start_date=data['default_start_date'], end_date='2026-12-26')


@pytest.mark.parametrize('value,basis,expected', [(-60, -100, 40), (-140, -100, -40), (-60, 100, None), (60, -100, None), (-60, None, None)])
def test_capital_gain_short_signs_and_options(snapshot, value, basis, expected):
    holding = snapshot['holdings'][0]
    holding.update(quantity=-1, institution_value=value, cost_basis=basis)
    snapshot['holdings'] = [holding]
    row = analytics.positions(snapshot)[0]
    assert row['unrealized_capital_gain'] == expected
    total = next(t for t in analytics.overview(snapshot)['totals'] if t['currency'] == 'USD')
    assert total['unrealized_capital_gain'] == expected
    assert total['capital_gain_excluded_positions'] == (expected is None)
    security = next(s for s in snapshot['securities'] if s['security_id'] == holding['security_id'])
    security['subtype'] = 'option'
    assert analytics.positions(snapshot)[0]['unrealized_capital_gain'] is None


def test_capital_gain_long_zero_basis_and_empty(snapshot):
    snapshot['holdings'] = [snapshot['holdings'][0]]
    snapshot['holdings'][0]['cost_basis'] = 0
    assert analytics.positions(snapshot)[0]['unrealized_capital_gain'] == 1000
    snapshot['holdings'][0]['cost_basis'] = None
    assert analytics.positions(snapshot)[0]['unrealized_capital_gain'] is None
