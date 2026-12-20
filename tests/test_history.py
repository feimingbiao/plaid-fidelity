import csv

import pytest
from fastapi.testclient import TestClient

from portfolio import storage
from portfolio.app import app
from portfolio.history import HEADER, build_history, import_export, parse_export


def export(tmp_path, rows):
    path = tmp_path / 'history.csv'
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerows([['Balance change Export'], ['All Accounts'], ['Balance change'], HEADER,
                         ['Total', '--', '$35', '$2', '-$1', '$100', '-$20', '$216'], *rows,
                         ['Disclosure text']])
    return path


@pytest.fixture
def rows():
    return [
        ['Feb 2026 (As of Feb-18-2026)', '$211', '$25', '--', '--', '--', '-$20', '$216'],
        ['Jan 2026', '$100', '$10', '$2', '-$1', '$100', '--', '$211'],
    ]


def test_parse_and_cash_flow_calculations(tmp_path, rows):
    parsed = parse_export(export(tmp_path, rows))
    assert parsed[0]['month'] == '2026-01'
    assert parsed[1]['date'] == '2026-02-18'
    assert parsed[1]['partial']
    result = build_history({'source': 'history.csv', 'rows': parsed})
    jan, feb = result['monthly']
    assert jan['gain'] == 11
    assert jan['net_income'] == 1
    assert feb['gain'] == 25
    assert feb['balance_without_trade'] == 180
    assert feb['total_gain'] == 36
    assert result['annual'][0]['gain'] == 36
    assert result['annual'][0]['estimated_return_pct'] == pytest.approx(((1 + 11/150) * (1 + 25/201) - 1) * 100)
    assert result['annual'][0]['partial']
    assert not result['warnings']


def test_reimport_atomic_and_api(tmp_path, monkeypatch, rows):
    monkeypatch.setenv('PORTFOLIO_DB', str(tmp_path / 'test.sqlite3'))
    path = export(tmp_path, rows)
    import_export(path)
    import_export(path)
    assert len(storage.historical_window()['rows']) == 2
    response = TestClient(app).get('/api/performance')
    assert response.status_code == 200
    assert response.json()['historical']['annual'][0]['gain'] == 36
    assert response.json()['history'] == []
    rows[0][1] = 'invalid'
    with pytest.raises(ValueError):
        import_export(export(tmp_path, rows))
    assert len(storage.historical_window()['rows']) == 2


@pytest.mark.parametrize('kind', ['duplicate', 'missing', 'nonfinite', 'bad_date', 'missing_amount'])
def test_reject_invalid_data(tmp_path, rows, kind):
    if kind == 'duplicate':
        rows.append(rows[-1])
    elif kind == 'missing':
        rows[0][0] = 'Apr 2026'
    elif kind == 'nonfinite':
        rows[0][1] = 'NaN'
    elif kind == 'bad_date':
        rows[0][0] = 'Feb 2026 (As of Mar-18-2026)'
    else:
        rows[0].pop()
    with pytest.raises(ValueError):
        parse_export(export(tmp_path, rows))


def test_reconciliation_and_unavailable_return(tmp_path, rows):
    rows[-1][1] = '--'
    rows[-1][5] = '--'
    result = build_history({'source': 'test', 'rows': parse_export(export(tmp_path, rows))})
    assert result['warnings']
    assert result['annual'][0]['estimated_return_pct'] is None
