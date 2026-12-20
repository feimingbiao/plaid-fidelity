"""Import Fidelity monthly balance exports and build cash-flow-aware history."""
import calendar
import csv
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from itertools import groupby
from pathlib import Path

from . import storage

FIELDS = ('beginning_balance', 'market_change', 'dividends', 'interest', 'deposits', 'withdrawals', 'ending_balance')
HEADER = ['Monthly', 'Beginning balance', 'Market change', 'Dividends', 'Interest', 'Deposits', 'Withdrawals', 'Ending balance']


def amount(value):
    value = value.strip().replace('$', '').replace(',', '')
    if value == '--':
        return Decimal(0)
    try:
        result = Decimal(value)
        if not result.is_finite():
            raise ValueError('Non-finite amount')
        return result
    except InvalidOperation as exc:
        raise ValueError(f'Invalid amount: {value}') from exc


def parse_export(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        records = list(csv.reader(stream))
    try:
        header = records.index(HEADER)
    except ValueError as exc:
        raise ValueError('Expected Fidelity monthly balance-change header') from exc
    if header < 2 or records[header - 2] != ['All Accounts']:
        raise ValueError('Expected an All Accounts export')
    rows = []
    seen = set()
    for record in records[header + 1:]:
        if not record or not record[0].strip() or record[0] == 'Total':
            continue
        match = re.fullmatch(r'([A-Z][a-z]{2} \d{4})(?: \(As of ([A-Z][a-z]{2}-\d{2}-\d{4})\))?', record[0])
        if not match:
            if len(record) == 8:
                raise ValueError(f'Unrecognized monthly row: {record[0]}')
            continue
        if len(record) != 8:
            raise ValueError(f'Incomplete row: {record[0]}')
        month = datetime.strptime(match[1], '%b %Y').date()
        end = date(month.year, month.month, calendar.monthrange(month.year, month.month)[1])
        as_of = datetime.strptime(match[2], '%b-%d-%Y').date() if match[2] else end
        if (as_of.year, as_of.month) != (month.year, month.month):
            raise ValueError('As-of date must be in its month')
        if month in seen:
            raise ValueError(f'Duplicate month: {month}')
        seen.add(month)
        values = dict(zip(FIELDS, map(amount, record[1:])))
        residual = values['ending_balance'] - sum(values[k] for k in FIELDS[:-1])
        rows.append({'month': month.isoformat()[:7], 'date': as_of.isoformat(),
                     'partial': as_of != end, 'currency': 'USD',
                     **{k: float(v) for k, v in values.items()}, 'reconciliation': float(residual)})
    if not rows:
        raise ValueError('No monthly balances found')
    rows.sort(key=lambda r: r['month'])
    for previous, current in zip(rows, rows[1:]):
        year, month = map(int, previous['month'].split('-'))
        expected = f'{year + (month == 12):04d}-{month % 12 + 1:02d}'
        if current['month'] != expected:
            raise ValueError(f'Missing month before {current["month"]}')
    return rows


def import_export(path):
    rows = parse_export(path)  # Validate everything before replacing the historical window.
    with storage.connection() as db:
        db.execute('INSERT OR REPLACE INTO historical_window (id, payload) VALUES (1, ?)',
                   (json.dumps({'source': Path(path).name, 'rows': rows}, allow_nan=False),))
    return build_history({'source': Path(path).name, 'rows': rows})


def build_history(window):
    if not window:
        return None
    rows = []
    capital = window['rows'][0]['beginning_balance']
    income = 0
    warnings = []
    previous = None
    for original in window['rows']:
        r = dict(original)
        flow = r['deposits'] + r['withdrawals']
        capital += flow
        net_income = r['dividends'] + r['interest']
        income += net_income
        gain = r['ending_balance'] - r['beginning_balance'] - flow
        denominator = r['beginning_balance'] + flow / 2
        estimated_return = gain / denominator if denominator > 0 else None
        if abs(r['reconciliation']) > .05:
            warnings.append(f'{r["month"]}: balance components differ by ${r["reconciliation"]:,.2f}; gain includes this adjustment.')
        if previous is not None and abs(r['beginning_balance'] - previous) > .05:
            warnings.append(f'{r["month"]}: opening balance differs from the prior closing balance; annual return is unavailable.')
            estimated_return = None
        r.update(net_flow=round(flow, 2), net_income=round(net_income, 2), gain=round(gain, 2),
                 balance_without_trade=round(capital, 2), total_gain=round(r['ending_balance'] - capital, 2),
                 total_income=round(income, 2), estimated_return_pct=estimated_return * 100 if estimated_return is not None else None)
        rows.append(r)
        previous = r['ending_balance']
    annual = []
    for year, months in groupby(rows, key=lambda r: r['month'][:4]):
        months = list(months)
        factor = 1
        valid = True
        for r in months:
            rate = r['estimated_return_pct']
            if rate is None:
                valid = False
            else:
                factor *= 1 + rate / 100
        annual.append({'year': year, 'gain': round(sum(r['gain'] for r in months), 2),
                       'estimated_return_pct': (factor - 1) * 100 if valid else None,
                       'partial': len(months) != 12 or any(r['partial'] for r in months)})
    return {'source': window['source'], 'currency': 'USD', 'scope': 'All Accounts',
            'start_date': rows[0]['date'], 'end_date': rows[-1]['date'], 'monthly': rows,
            'annual': annual, 'warnings': warnings,
            'note': 'Gain/loss = ending balance − beginning balance − net deposits. Balance without trade = initial balance + cumulative net deposits. Income = dividends + signed interest (including any charges in that field). Annual returns are estimates: monthly gain / (opening balance + half of net deposits), compounded within each year. Cash flows are assumed mid-month; these are not Fidelity-reported returns. Partial years are not annualized.'}
