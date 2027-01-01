import copy
from datetime import date, timedelta
from hashlib import sha256
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from portfolio import storage
from portfolio.app import app
from portfolio.plaid import PlaidClient, PlaidError
from portfolio.transactions import bank_transaction
from connect_plaid import link_payload


@pytest.fixture
def client():
    client = object.__new__(PlaidClient)
    client.token = 'access-production-test'
    return client


def row(identifier, amount=10, **extra):
    return {'transaction_id': identifier, 'account_id': 'cash', 'date': date.today().isoformat(),
            'amount': amount, 'name': 'DIRECT DEBIT', 'iso_currency_code': 'USD', 'pending': False, **extra}


def page(added=(), modified=(), removed=(), cursor='done', more=False):
    return {'added': list(added), 'modified': list(modified),
            'removed': [{'transaction_id': identifier} for identifier in removed],
            'next_cursor': cursor, 'has_more': more,
            'accounts': [{'account_id': 'cash', 'name': 'Cash Management', 'type': 'depository'}],
            'transactions_update_status': 'HISTORICAL_UPDATE_COMPLETE', 'request_id': 'test'}


def test_sync_pages_and_incremental_changes(client):
    with patch.object(client, 'post', side_effect=[page([row('a')], cursor='p1', more=True),
                                                  page([row('b')])]) as post:
        first = client.bank_transactions()
        assert [r['transaction_id'] for r in first['transactions']] == ['a', 'b']
        assert post.call_args_list[0].kwargs['cursor'] == ''
        assert post.call_args_list[0].kwargs['options']['days_requested'] == 730
        assert post.call_args_list[1].kwargs['cursor'] == 'p1'
    unchanged = copy.deepcopy(first)
    with patch.object(client, 'post', return_value=page([row('c')], [row('b', 25)], ['a'], cursor='next')) as post:
        second = client.bank_transactions(first)
        assert post.call_args.kwargs['cursor'] == 'done'
        assert {r['transaction_id']: r['amount'] for r in second['transactions']} == {'b': 25, 'c': 10}
        assert second['cursor'] == 'next'
        assert first == unchanged
    with patch.object(client, 'post', return_value=page(cursor='next')):
        assert client.bank_transactions(second)['transactions'] == second['transactions']


def test_mutation_restarts_entire_update(client):
    previous = {'token_key': sha256(client.token.encode()).hexdigest(), 'cursor': 'saved',
                'transactions': [row('original')]}
    with patch.object(client, 'post', side_effect=[
        page([row('discard')], cursor='partial', more=True),
        PlaidError('TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION'),
        page([row('keep')]),
    ]) as post:
        result = client.bank_transactions(previous)
    assert [call.kwargs['cursor'] for call in post.call_args_list] == ['saved', 'partial', 'saved']
    assert {r['transaction_id'] for r in result['transactions']} == {'original', 'keep'}


def test_retry_limit_and_no_progress(client):
    with patch.object(client, 'post', side_effect=PlaidError('TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION')) as post:
        with pytest.raises(PlaidError):
            client.bank_transactions()
        assert post.call_count == 3
    with patch.object(client, 'post', return_value=page(cursor='', more=True)):
        with pytest.raises(PlaidError, match='INCOMPLETE_BANK'):
            client.bank_transactions()


def test_changed_token_does_not_reuse_cache(client):
    with patch.object(client, 'post', return_value=page()) as post:
        result = client.bank_transactions({'token_key': 'another-item', 'cursor': 'old', 'transactions': [row('old')]})
        assert post.call_args.kwargs['cursor'] == ''
        assert result['transactions'] == []


@pytest.mark.parametrize('amount,category,expected', [
    (10, {}, 'withdrawal'), (-10, {}, 'deposit'),
    (5, {'primary': 'BANK_FEES'}, 'Fee'),
    (-1, {'detailed': 'INCOME_INTEREST_EARNED'}, 'interest'),
    (None, {}, 'other'),
])
def test_bank_row_mapping(amount, category, expected):
    original = row('a', amount, personal_finance_category=category, original_description='Original DIRECT DEBIT')
    result = bank_transaction(original)
    assert result['subtype'] == expected
    assert result['name'] == 'Original DIRECT DEBIT'
    assert result['amount'] == amount
    assert result['quantity'] is None
    assert 'subtype' not in original


def test_combined_fetch_date_range_and_atomic_failure(client, oracle_storage):
    today = date.today()
    older = (today - timedelta(days=60)).isoformat()
    bank_pages = [page([row('debit'), row('deposit', -20), row('old', date=older), row('pending', pending=True)])]
    investment = {'transactions': [{'investment_transaction_id': 'inv', 'account_id': 'broker',
                                   'date': today.isoformat(), 'amount': 50, 'type': 'buy', 'subtype': 'buy'}],
                  'securities': [], 'start_date': today.isoformat(), 'end_date': today.isoformat(), 'request_id': 'inv'}
    dates = {'start_date': today.isoformat(), 'end_date': today.isoformat()}
    api = TestClient(app)
    with patch('portfolio.app.PlaidClient', return_value=client), patch.object(client, 'transactions', return_value=investment), \
            patch.object(client, 'post', side_effect=bank_pages):
        assert api.post('/api/transactions/sync', json=dates).status_code == 200
    saved = storage.latest('transaction_batches')
    assert len(saved['bank_sync']['transactions']) == 4
    data = api.get('/api/transactions').json()
    assert len(data['transactions']) == 3
    assert data['start_date'] == today.isoformat()
    assert {r['subtype'] for r in data['transactions']} == {'buy', 'withdrawal', 'deposit'}
    assert all(r['account'] == 'Cash Management' for r in data['transactions'] if r['source'] == 'transactions')
    assert 'bank_sync' not in data  # Cursor/cache stay on the server.
    with patch('portfolio.app.PlaidClient', return_value=client), patch.object(client, 'transactions', return_value=investment), \
            patch.object(client, 'post', side_effect=PlaidError('ADDITIONAL_CONSENT_REQUIRED')):
        response = api.post('/api/transactions/sync', json=dates)
        assert response.status_code == 502
        assert '--update-transactions' in response.json()['detail']
    assert storage.latest('transaction_batches') == saved
    # Widening the range uses the full bank cache even with no new changes.
    wider = {**investment, 'transactions': [], 'start_date': older}
    with patch('portfolio.app.PlaidClient', return_value=client), patch.object(client, 'transactions', return_value=wider), \
            patch.object(client, 'post', return_value=page()) as post:
        assert api.post('/api/transactions/sync', json={**dates, 'start_date': older}).status_code == 200
        assert post.call_args.kwargs['cursor'] == 'done'
    assert len(api.get('/api/transactions').json()['transactions']) == 3


def test_empty_initial_sync_can_be_polled(client):
    first_page = page(cursor='')
    first_page['transactions_update_status'] = 'NOT_READY'
    with patch.object(client, 'post', return_value=first_page):
        first = client.bank_transactions()
        assert first['cursor'] == ''
    with patch.object(client, 'post', return_value=page([row('a')])):
        assert len(client.bank_transactions(first)['transactions']) == 1


def test_link_update_preserves_token_and_requests_consent(monkeypatch):
    monkeypatch.setenv('PLAID_ACCESS_TOKEN', 'access-production-test')
    update = link_payload(True)
    assert update['access_token'] == 'access-production-test'
    assert update['additional_consented_products'] == ['transactions']
    assert 'products' not in update
    assert 'transactions' not in update
    new = link_payload(False)
    assert new['products'] == ['investments']
    assert new['optional_products'] == ['transactions']
    assert new['transactions']['days_requested'] == 730
    assert 'access_token' not in new
