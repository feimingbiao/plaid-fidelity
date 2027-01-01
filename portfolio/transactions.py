"""Display rules for Fidelity transactions; saved source records stay intact."""
import re


def normalized(value):
    return re.sub(r'[^A-Z0-9]+', ' ', (value or '').upper()).strip()


def excluded_account(account):
    return any('FIDELITY REWARDS VISA' in normalized(account.get(field))
               for field in ('name', 'official_name'))


def is_internal(transaction):
    name = normalized(transaction.get('name'))
    return any(phrase in name for phrase in (
        'SHORT VS MARGIN MARK TO MARKET',
        'JOURNALED JNL VS A C TYPES',
        'PURCHASE INTO CORE ACCOUNT',
        'REDEMPTION FROM CORE ACCOUNT',
        'CASH DISTRIBUTION',
    ))


def display_subtype(transaction):
    """Correct borrowing fees without changing the saved provider record."""
    if 'SHORT SALE BORROWING FEES' in normalized(transaction.get('name')):
        return 'Fee'
    return transaction.get('subtype')


def bank_transaction(row):
    """Map posted banking activity into the dashboard's investment-style columns."""
    category = row.get('personal_finance_category') or {}
    primary = category.get('primary', '')
    detailed = category.get('detailed', '')
    amount = row.get('amount')
    if primary == 'BANK_FEES':
        subtype = 'Fee'
    elif 'INTEREST' in detailed:
        subtype = 'interest' if amount is not None and amount < 0 else 'Fee'
    elif amount is not None and amount > 0:
        subtype = 'withdrawal'
    elif amount is not None and amount < 0:
        subtype = 'deposit'
    else:
        subtype = 'other'
    return {**row, 'source': 'transactions', 'type': 'cash', 'subtype': subtype,
            'name': row.get('original_description') or row.get('name') or row.get('merchant_name'),
            'quantity': None, 'price': None, 'fees': None}
