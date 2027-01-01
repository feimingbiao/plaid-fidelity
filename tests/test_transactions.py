from fastapi.testclient import TestClient
import pytest

from portfolio import storage
from portfolio.app import app
from portfolio.transactions import display_subtype, is_internal


@pytest.mark.parametrize('name', [
    'SHORT VS MARGIN MARK TO MARKET (Short)',
    'short vs margin mark-to-market (Margin)',
    'JOURNALED   JNL VS A/C TYPES (Cash)',
    'FIDELITY GOVERNMENT MONEY MARKET - PURCHASE INTO CORE ACCOUNT',
    'CASH - REDEMPTION FROM CORE ACCOUNT',
    'CALL (COST) COSTCO WHOLESALE JAN 15 27 $1170 (100 SHS) - DISTRIBUTION CASH DISTRIBUTION CALL (COST) (Cash)',
])
def test_internal_entries(name):
    assert is_internal({'name': name})


@pytest.mark.parametrize('name,subtype,expected', [
    ('SHORT SALE BORROWING FEES (Cash)', 'withdrawal', 'Fee'),
    ('short-sale borrowing fees (Margin)', 'withdrawal', 'Fee'),
    ('Electronic Funds Transfer Paid', 'withdrawal', 'withdrawal'),
    ('DIRECT DEBIT ELAN WEB PYMT', 'withdrawal', 'withdrawal'),
    ('STOCK - YOU SOLD', 'sell', 'sell'),
    ('STOCK - DIVIDEND RECEIVED', 'dividend', 'dividend'),
    (None, None, None),
])
def test_display_subtype(name, subtype, expected):
    row = {'name': name, 'subtype': subtype}
    assert not is_internal(row)
    assert display_subtype(row) == expected
    assert row['subtype'] == subtype


def test_api_filters_and_classifies_without_changing_saved_records(oracle_storage):
    names = ['SHORT VS MARGIN MARK TO MARKET (Margin)', 'JOURNALED JNL VS A/C TYPES',
             'CASH - PURCHASE INTO CORE ACCOUNT', 'Electronic Funds Transfer Paid',
             'DIRECT DEPOSIT', 'STOCK - YOU SOLD', 'STOCK - DIVIDEND RECEIVED',
             'SHORT SALE BORROWING FEES', 'CALL (COST) - DISTRIBUTION CASH DISTRIBUTION (Cash)']
    rows = [{'investment_transaction_id': str(i), 'account_id': 'broker', 'name': name,
             'type': 'cash', 'subtype': 'deposit', 'amount': 100, 'iso_currency_code': 'USD'}
            for i, name in enumerate(names)]
    rows[-2]['subtype'] = 'withdrawal'
    storage.save({'captured_at': '2027-01-01T00:00:00Z', 'start_date': '2026-12-01',
                  'end_date': '2026-12-31', 'securities': [], 'transactions': rows}, 'transaction_batches')
    result = TestClient(app).get('/api/transactions')
    assert result.status_code == 200
    data = result.json()
    assert data['excluded_internal_count'] == 4
    assert len(data['transactions']) == 5
    assert all('activity_type' not in row for row in data['transactions'])
    assert data['transactions'][-1]['subtype'] == 'Fee'
    assert data['transactions'][0]['subtype'] == 'deposit'
    assert data['transactions'][0]['amount'] == 100
    assert storage.latest('transaction_batches')['transactions'] == rows


@pytest.mark.parametrize('account_source', ['snapshot', 'batch'])
def test_rewards_visa_excluded_but_cash_management_payments_remain(oracle_storage, account_source):
    accounts = [
        {'account_id': 'visa', 'name': 'Fidelity Rewards Visa Signature Card 2867'},
        {'account_id': 'renamed', 'name': 'My card', 'official_name': 'FIDELITY REWARDS VISA SIGNATURE'},
        {'account_id': 'cash', 'name': 'Cash Management'},
        {'account_id': 'other', 'name': 'Another credit card'},
    ]
    rows = [{'account_id': account['account_id'], 'name': 'DIRECT DEBIT ELAN WEB PYMT',
             'amount': 100, 'subtype': 'withdrawal'} for account in accounts]
    batch = {'start_date': '2026-09-01', 'end_date': '2026-09-30', 'transactions': rows, 'securities': []}
    if account_source == 'snapshot':
        storage.save({'accounts': accounts})
    else:
        batch['accounts'] = accounts
    storage.save(batch, 'transaction_batches')
    data = TestClient(app).get('/api/transactions').json()
    assert [row['account_id'] for row in data['transactions']] == ['cash', 'other']
    assert sum(row['amount'] for row in data['transactions']) == 200
    assert data['excluded_account_count'] == 2
    assert data['excluded_internal_count'] == 0
    assert storage.latest('transaction_batches')['transactions'] == rows
