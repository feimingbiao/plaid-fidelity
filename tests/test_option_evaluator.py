from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import options
from options import get_atr_history as fetch_alpaca_history
from portfolio.app import app


@pytest.fixture(autouse=True)
def mock_atr_history():
    with patch.object(options, 'get_atr_history', return_value=pd.DataFrame([dict(High=102, Low=98, Close=100)] * 20)) as mock:
        yield mock


def fixture_company():
    rows = [dict(strike=k, volume=10, impliedVolatility=.3, bid=1, ask=1.2, lastPrice=.9)
            for k in (120, 95, 90)]
    rows += [dict(strike=92, volume=float('nan'), impliedVolatility=.3),
             dict(strike=93, volume=10, impliedVolatility=float('nan'))]
    return SimpleNamespace(info=dict(currentPrice=100, previousClose=0, longName='Example <stock>',
                                     marketCap=143580000000, dividendRate=1.5),
                           history=lambda **kwargs: pd.DataFrame([dict(High=102, Low=98, Close=100)] * 20),
                           options=('2026-12-29','2027-01-08','2027-12-31'),
                           option_chain=lambda expiry: SimpleNamespace(puts=pd.DataFrame(rows), calls=pd.DataFrame([
                               dict(strike=k, volume=10, impliedVolatility=.3, bid=2, ask=2.2, lastPrice=1.9)
                               for k in (120, 105, 100, 115, 95, 130, 135, 150)])))


def test_chain_unsorted_missing_values_dates_and_sizing():
    with patch.object(options.yf, 'Ticker', return_value=fixture_company()), patch.object(options, 'get_current_risk_free_rate', return_value=(.04,None)):
        result=options.prepare_option_chain(' exm ',90,99,contracts=2,today=date(2026,12,29))
    assert len(result['option_chain']) == 1
    group=result['option_chain'][0]
    assert group['days_from_now'] == 10
    assert [r['strike'] for r in group['strikes']] == [90,95]
    row=group['strikes'][0]
    assert row['premium'] == 1.1
    assert row['last'] == .9
    assert row['total_premium'] == pytest.approx(220)
    assert row['collateral'] == 18000
    assert result['atr'] == 4
    assert row['atr_distance'] == 2.5
    assert group['trading_days_remaining'] == 7
    assert row['adjusted_atr_distance'] == pytest.approx(2.5 / 7**.5)
    assert result['dividend_yield'] == .015
    assert result['change_pct'] is None
    assert result['skipped_rows'] == 2


def test_formatting_and_model():
    assert options.prepare_readable_currency(143580000000) == '143.58B'
    assert options.prepare_readable_currency(None) == 'N/A'
    assert options.prepare_readable_currency(0) == '0.00'
    assert options.calculate_delta(90,100,0,.04,.3,'put') == -1
    expected, probability=options.get_expected_return(2,100,100,0,30)
    assert expected == 2 and probability == 0
    # Closed-form ATM, zero-drift expected payoff for total volatility 0.2.
    expected, probability=options.expected_return_helper(2,100,100,.2)
    assert expected == pytest.approx(-5.9655674554)
    assert probability == pytest.approx(.4601721627)
    bands=options.calculate_expected_price_swing(100,.2,365)
    assert bands[2][2] == .9973
    assert bands[0][0] == pytest.approx(80.2518798)


def test_last_trade_fallback_and_partial_failure():
    company=fixture_company()
    company.options=('2027-01-08','2027-01-15')
    def chain(expiry):
        if expiry == '2027-01-15':
            raise RuntimeError('provider failure')
        return SimpleNamespace(puts=pd.DataFrame([dict(strike=90,volume=6,impliedVolatility=.3,bid=0,ask=2,lastPrice=.5)]))
    company.option_chain=chain
    with patch.object(options.yf,'Ticker',return_value=company), patch.object(options,'get_current_risk_free_rate',return_value=(.042,'Fallback')):
        result=options.prepare_option_chain('EXM',80,99,today=date(2026,12,29))
        assert result['option_chain'][0]['strikes'][0]['premium_source'] == 'Last trade'
        assert any('incomplete' in w for w in result['warnings'])
        company.options=('2027-01-15',)
        with pytest.raises(options.MarketDataError):
            options.prepare_option_chain('EXM',80,99,today=date(2026,12,29))


def test_api_validation_errors_and_page():
    client=TestClient(app)
    assert client.get('/option-evaluator').status_code == 200
    for query in ('symbol=X&min_strike=nan&max_strike=100', 'symbol=X&min_strike=0&max_strike=100',
                  'symbol=X&min_strike=110&max_strike=100','symbol=<script>&min_strike=90&max_strike=100',
                  'symbol=X&min_strike=90&max_strike=100&contracts=0'):
        assert client.get('/api/option-evaluator?'+query).status_code == 422
    with patch.object(options,'prepare_option_chain',side_effect=options.MarketDataError('Unavailable')):
        assert client.get('/api/option-evaluator?symbol=X&min_strike=90&max_strike=100').status_code == 502
    with patch.object(options,'prepare_option_chain',return_value={'ticker':'X'}) as prepare:
        assert client.get('/api/option-evaluator?symbol=X&min_strike=90&max_strike=100&contracts=3').json() == {'ticker':'X'}
        prepare.assert_called_once_with('X',90,100,contracts=3,strategy='put')


def test_automatic_range_and_manual_override():
    company = fixture_company()
    company.info['currentPrice'] = 159.22
    with patch.object(options.yf, 'Ticker', return_value=company), patch.object(options, 'get_current_risk_free_rate', return_value=(.04, None)):
        automatic = options.prepare_option_chain('EXM', today=date(2026,12,29))
        assert automatic['min_strike'] == 127.38
        assert automatic['max_strike'] == 132.38
        manual = options.prepare_option_chain('EXM', 90, 95, today=date(2026,12,29))
        assert manual['min_strike'] == 90
        assert manual['max_strike'] == 95
        for bounds in ((90, None), (None, 95)):
            with pytest.raises(ValueError):
                options.prepare_option_chain('EXM', *bounds)
        client = TestClient(app)
        response = client.get('/api/option-evaluator?symbol=EXM')
        assert response.status_code == 200
        assert response.json()['min_strike'] == 127.38
        assert client.get('/api/option-evaluator?symbol=EXM&min_strike=90').status_code == 422


def test_covered_call_payoff_model():
    # In the deterministic limit, stock + call equals min(S_T, K) - S_0 + premium.
    assert options.get_covered_call_return(2,100,110,0,30) == (2, 1)
    assert options.get_covered_call_return(12,100,90,0,30) == (2, 0)
    expected, below = options.get_covered_call_return(2,100,100,.2,365)
    assert expected == pytest.approx(-5.9655674554)
    assert below == pytest.approx(.5398278373)
    # Independently integrate the terminal combined payoff over a standard normal.
    from math import exp, sqrt, pi
    for strike in (90, 100, 110):
        n, width = 20000, 16 / 20000
        integral = 0
        for i in range(n):
            z = -8 + (i + .5) * width
            terminal = 100 * exp(-.2**2/2 + .2*z)
            integral += (min(terminal, strike) - 100 + 2) * exp(-z*z/2) / sqrt(2*pi) * width
        modeled, _ = options.get_covered_call_return(2,100,strike,.2,365)
        assert modeled == pytest.approx(integral, abs=1e-5)


def test_covered_call_chain_defaults_and_custom_itm():
    with patch.object(options.yf,'Ticker',return_value=fixture_company()), patch.object(options,'get_current_risk_free_rate',return_value=(.04,None)):
        result=options.prepare_option_chain('EXM', strategy='covered_call', today=date(2026,12,29))
        assert result['strategy'] == 'covered_call'
        assert (result['min_strike'], result['max_strike']) == (130,135)
        assert [r['strike'] for r in result['option_chain'][0]['strikes']] == [130,135]
        manual=options.prepare_option_chain('EXM',100,105,strategy='covered_call',today=date(2026,12,29))
        rows=manual['option_chain'][0]['strikes']
        assert [r['strike'] for r in rows] == [100,105]
        row=rows[1]
        assert row['premium'] == 2.1  # Call quotes, not the put quotes.
        assert row['upside_to_strike'] == 5
        assert manual['atr'] == 4
        assert manual['option_chain'][0]['trading_days_remaining'] == 7
        assert row['atr_distance'] == 1.25
        assert row['adjusted_atr_distance'] == pytest.approx(1.25 / 7**.5)
        assert rows[0]['atr_distance'] == 0
        assert rows[0]['adjusted_atr_distance'] == 0
        assert row['premium_cushion'] == pytest.approx(2.1)
        assert row['break_even'] == 97.9
        assert row['max_gain'] == pytest.approx(7.1)
        assert row['max_return'] == pytest.approx(7.1)
        assert row['max_annual_return'] == pytest.approx(7.1 * 365 / 10)
        assert row['annual_return'] == pytest.approx(2.1 * 365 / 10)
        assert 0 < row['delta'] < 1
        assert row['stock_value'] == 100000
        assert row['shares_required'] == 1000
        assert 'collateral' not in row and 'buffer' not in row
        assert row['expected_return'] <= row['max_gain']
        assert row['total_expected'] == pytest.approx(row['expected_return'] * 1000)
        custom=options.prepare_option_chain('EXM',95,95,strategy='covered_call',today=date(2026,12,29))
        itm=custom['option_chain'][0]['strikes'][0]
        assert itm['strike'] == 95
        assert itm['upside_to_strike'] == -5
        assert itm['atr_distance'] == -1.25
        assert itm['adjusted_atr_distance'] == pytest.approx(-1.25 / 7**.5)
        assert itm['max_gain'] < 0 and itm['break_even'] is None
        client=TestClient(app)
        response=client.get('/api/option-evaluator?symbol=EXM&strategy=covered_call')
        assert response.status_code == 200
        assert response.json()['strategy'] == 'covered_call'
        assert client.get('/api/option-evaluator?symbol=EXM&strategy=naked_call').status_code == 422
    with pytest.raises(ValueError, match='Strategy'):
        options.prepare_option_chain('EXM', strategy='invalid')


def test_atr_gaps_wilder_smoothing_and_missing_history(mock_atr_history):
    history = pd.DataFrame([dict(High=101, Low=99, Close=100)] * 15
                           + [dict(High=111, Low=109, Close=110)])
    assert options.calculate_atr(history) == pytest.approx((2 * 13 + 11) / 14)
    assert options.calculate_atr(history.iloc[:14]) is None
    assert options.calculate_atr(pd.DataFrame()) is None
    assert options.calculate_atr(pd.DataFrame([dict(High=100, Low=100, Close=100)] * 20)) is None
    company = fixture_company()
    mock_atr_history.return_value = pd.DataFrame()
    with patch.object(options.yf, 'Ticker', return_value=company), patch.object(options, 'get_current_risk_free_rate', return_value=(.04, None)):
        result = options.prepare_option_chain('EXM', 90, 99, today=date(2026,12,29))
    assert result['option_chain'][0]['strikes'][0]['atr_distance'] is None
    assert any('ATR distance is N/A' in warning for warning in result['warnings'])


def test_atr_ignores_incomplete_latest_bar(mock_atr_history):
    company = fixture_company()
    history = company.history()
    incomplete = pd.DataFrame([dict(High=float('nan'), Low=float('nan'),
                                    Close=float('nan'), Volume=20554218)])
    mock_atr_history.return_value = pd.concat([history, incomplete], ignore_index=True)
    with patch.object(options.yf, 'Ticker', return_value=company), patch.object(options, 'get_current_risk_free_rate', return_value=(.04, None)):
        result = options.prepare_option_chain('EXM', 90, 99, today=date(2026,12,29))
    assert result['atr'] == 4
    assert result['option_chain'][0]['strikes'][0]['atr_distance'] == 2.5
    assert not any('ATR distance is N/A' in warning for warning in result['warnings'])
    assert options.calculate_atr(incomplete) is None


def test_alpaca_history_request_and_pagination():
    from unittest.mock import Mock
    first = Mock(status_code=200)
    first.json.return_value = {'bars': {'EXM': [{'t': '2026-12-24T05:00:00Z', 'h': 102, 'l': 98, 'c': 100}]}, 'next_page_token': 'next'}
    second = Mock(status_code=200)
    second.json.return_value = {'bars': {'EXM': [{'t': '2026-12-28T05:00:00Z', 'h': 103, 'l': 99, 'c': 101}]}}
    calls = []
    def get(url, **kwargs):
        calls.append((url, {**kwargs, 'params': dict(kwargs['params'])}))
        return first if len(calls) == 1 else second
    with patch.object(options, 'settings', return_value={'ALPACA_API_KEY': 'test-key', 'ALPACA_SECRET_KEY': 'test-secret'}), patch.object(options.requests, 'get', side_effect=get):
        frame = fetch_alpaca_history('EXM', date(2026,12,29))
    assert frame['Close'].tolist() == [100, 101]
    url, request = calls[0]
    assert url == 'https://data.alpaca.markets/v2/stocks/bars'
    assert request['headers']['APCA-API-KEY-ID'] == 'test-key'
    assert request['params']['feed'] == 'sip'
    assert request['params']['adjustment'] == 'all'
    assert request['params']['end'] == '2026-12-28T23:59:59-05:00'
    assert request['params']['timeframe'] == '1Day'
    assert calls[1][1]['params']['page_token'] == 'next'


def test_alpaca_history_errors(mock_atr_history):
    from unittest.mock import Mock
    with patch.object(options, 'settings', return_value={}):
        with pytest.raises(options.MarketDataError, match='credentials missing'):
            fetch_alpaca_history('EXM', date(2026,12,29))
    with patch.object(options, 'settings', return_value={'ALPACA_API_KEY': 'test', 'ALPACA_SECRET_KEY': 'test'}), patch.object(options.requests, 'get', return_value=Mock(status_code=403)):
        with pytest.raises(options.MarketDataError, match='HTTP 403'):
            fetch_alpaca_history('EXM', date(2026,12,29))
    mock_atr_history.side_effect = options.MarketDataError('Alpaca history unavailable; ATR distance is N/A.')
    with patch.object(options.yf, 'Ticker', return_value=fixture_company()), patch.object(options, 'get_current_risk_free_rate', return_value=(.04, None)):
        result = options.prepare_option_chain('EXM', 90, 99, today=date(2026,12,29))
    assert result['atr'] is None
    assert any('Alpaca history unavailable' in warning for warning in result['warnings'])


def test_trading_days_calendar_and_zero_sessions():
    assert options.trading_days_remaining(date(2026,12,31), date(2027,1,4)) == 1
    assert options.trading_days_remaining(date(2026,4,2), date(2026,4,6)) == 1  # Good Friday
    assert options.trading_days_remaining(date(2026,11,26), date(2026,11,27)) == 1  # Early close
    assert options.trading_days_remaining(date(2026,12,29), date(2026,12,29)) == 0
    company = fixture_company()
    company.options = ('2027-01-02',)
    with patch.object(options.yf, 'Ticker', return_value=company), patch.object(options, 'get_current_risk_free_rate', return_value=(.04, None)):
        result = options.prepare_option_chain('EXM', 90, 99, today=date(2027,1,1))
    group = result['option_chain'][0]
    assert group['trading_days_remaining'] == 0
    assert group['strikes'][0]['atr_distance'] == 2.5
    assert group['strikes'][0]['adjusted_atr_distance'] is None


def test_atr_guide_page():
    response = TestClient(app).get('/option-evaluator/atr')
    assert response.status_code == 200
    assert 'id="atr-distance"' in response.text
    assert 'id="adjusted-distance"' in response.text


@pytest.mark.parametrize('atr, expiry, today', [(None, '2027-01-08', date(2026,12,29)), (4, '2027-01-02', date(2027,1,1))])
def test_call_adjusted_atr_unavailable(atr, expiry, today, mock_atr_history):
    company = fixture_company()
    company.options = (expiry,)
    with patch.object(options.yf, 'Ticker', return_value=company), patch.object(options, 'get_current_risk_free_rate', return_value=(.04,None)), patch.object(options, 'calculate_atr', return_value=atr):
        result = options.prepare_option_chain('EXM', 100, 105, strategy='covered_call', today=today)
    row = result['option_chain'][0]['strikes'][1]
    assert row['adjusted_atr_distance'] is None
    assert row['atr_distance'] == (1.25 if atr else None)
    mock_atr_history.assert_called_once_with('EXM', today)
