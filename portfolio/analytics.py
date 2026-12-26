"""Conservative analytics: currencies stay separate and unknowns stay unknown."""
import math
import pandas as pd


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def currency(row):
    return row.get('iso_currency_code') or row.get('unofficial_currency_code') or 'UNKNOWN'


def positions(snapshot):
    if not snapshot:
        return []
    accounts = {a['account_id']: a for a in snapshot.get('accounts', [])}
    securities = {s['security_id']: s for s in snapshot.get('securities', [])}
    rows = []
    for holding in snapshot.get('holdings', []):
        quantity = number(holding.get('quantity'))
        if quantity == 0:
            continue
        account = accounts.get(holding['account_id'], {})
        security = securities.get(holding.get('security_id'), {})
        value, basis = number(holding.get('institution_value')), number(holding.get('cost_basis'))
        lots = holding.get('tax_lots') or []
        short = (quantity is not None and quantity < 0) or any(l.get('position_type') == 'SHORT' for l in lots)
        option = security.get('option_contract') or {}
        is_option = bool(option) or security.get('subtype') == 'option'
        # Plaid basis for shorts is not assumed to represent signed opening proceeds.
        gain = value - basis if value is not None and basis is not None and not short else None
        # Fidelity reports both short market value and opening basis as negative.
        # Other short sign conventions remain unknown rather than guessed.
        capital_gain = None
        if not is_option and value is not None and basis is not None:
            if not short or (value <= 0 and basis <= 0):
                capital_gain = value - basis
        rows.append({
            'account_id': holding['account_id'], 'account': account.get('name', 'Unknown account'),
            'account_type': account.get('type'), 'account_subtype': account.get('subtype'),
            'security_id': holding.get('security_id'), 'symbol': security.get('ticker_symbol'),
            'security': security.get('name') or holding.get('security_id') or 'Unknown security',
            'type': security.get('type') or 'unknown', 'sector': security.get('sector') or 'Unknown',
            'quantity': quantity, 'price': number(holding.get('institution_price')),
            'market_value': value, 'cost_basis': basis, 'unrealized_gain': gain,
            'unrealized_capital_gain': capital_gain,
            'currency': currency(holding), 'short': short, 'is_option': is_option,
            'cash_equivalent': bool(security.get('is_cash_equivalent')),
            'price_as_of': holding.get('institution_price_datetime') or holding.get('institution_price_as_of'),
            'expiration': option.get('expiration_date'), 'strike': number(option.get('strike_price')),
            'option_type': option.get('contract_type'), 'underlying': option.get('underlying_security_ticker'),
            'tax_lots': lots,
        })
    return rows


def sum_known(values):
    values = [v for v in values if v is not None]
    return sum(values) if values else None


def account_totals(snapshot):
    grouped = {}
    for a in (snapshot or {}).get('accounts', []):
        balances = a.get('balances') or {}
        cur = currency(balances)
        g = grouped.setdefault(cur, {'currency': cur, 'assets': 0, 'liabilities': 0,
                                    'missing_balances': 0, 'known_accounts': 0})
        value = number(balances.get('current'))
        if value is None:
            g['missing_balances'] += 1
        else:
            g['known_accounts'] += 1
            g['liabilities' if a.get('type') in ('credit', 'loan') else 'assets'] += value
    for g in grouped.values():
        g['net_reported_balance'] = g['assets'] - g['liabilities'] if g['known_accounts'] else None
        if not g['known_accounts']:
            g['assets'] = g['liabilities'] = None
    return list(grouped.values())


def overview(snapshot):
    rows = positions(snapshot)
    totals = account_totals(snapshot)
    balance_currencies = {t['currency'] for t in totals}
    for cur in sorted({r['currency'] for r in rows} - balance_currencies):
        totals.append({'currency': cur, 'assets': None, 'liabilities': None,
                       'missing_balances': 0, 'known_accounts': 0, 'net_reported_balance': None})
    for total in totals:
        subset = [r for r in rows if r['currency'] == total['currency']]
        total.update({
            'holdings_value': sum_known(r['market_value'] for r in subset),
            'cash_equivalents': sum_known(r['market_value'] for r in subset if r['cash_equivalent']),
            'unrealized_gain_known_long_positions': sum_known(r['unrealized_gain'] for r in subset),
            'unrealized_capital_gain': sum_known(r['unrealized_capital_gain'] for r in subset),
            'capital_gain_excluded_positions': sum(not r['is_option'] and r['unrealized_capital_gain'] is None for r in subset),
            'positions_with_unknown_gain': sum(r['unrealized_gain'] is None for r in subset),
        })
    warnings = []
    if not snapshot:
        warnings.append('No snapshot yet. Fetch from Plaid to start.')
    elif not rows:
        warnings.append('Plaid supplied no open holdings. This does not mean the portfolio has no positions.')
    covered_accounts = {r['account_id'] for r in rows}
    uncovered_accounts = [a.get('name', a['account_id']) for a in (snapshot or {}).get('accounts', [])
                          if a.get('type') == 'investment' and a['account_id'] not in covered_accounts
                          and number((a.get('balances') or {}).get('current')) not in (None, 0)]
    if rows and uncovered_accounts:
        warnings.append(f'{len(uncovered_accounts)} investment accounts with nonzero balances have no supplied holdings. Holdings analysis may be incomplete.')
    if any(t['missing_balances'] for t in totals):
        warnings.append('Some balances are missing. Reported net balance is partial, not complete net worth.')
    return {'snapshot_id': snapshot.get('id') if snapshot else None,
            'captured_at': snapshot.get('captured_at') if snapshot else None,
            'accounts_count': len((snapshot or {}).get('accounts', [])), 'positions_count': len(rows),
            'totals': totals, 'warnings': warnings,
            'accounts_without_holdings': uncovered_accounts,
            'request_ids': (snapshot or {}).get('request_ids', {}),
            'daily_pl': None, 'daily_pl_note': 'Daily trading P/L is unavailable; snapshot balance changes include cash flows.'}


def concentration(snapshot, group_by='security'):
    rows = positions(snapshot)
    if not rows:
        return []
    records = []
    for r in rows:
        if r['market_value'] is None:
            continue
        key = r.get('security_id') if group_by == 'security' else r.get(group_by)
        records.append({'currency': r['currency'], 'key': key or 'Unknown',
                        'label': (r['symbol'] or r['security']) if group_by == 'security' else key or 'Unknown',
                        'net_value': r['market_value'], 'gross_value': abs(r['market_value'])})
    if not records:
        return []
    frame = pd.DataFrame(records).groupby(['currency', 'key', 'label'], as_index=False)[['net_value', 'gross_value']].sum()
    denominator = frame.groupby('currency')['gross_value'].transform('sum')
    frame['gross_weight_pct'] = (frame['gross_value'] / denominator.where(denominator != 0) * 100).fillna(0)
    return frame.sort_values('gross_value', ascending=False).to_dict(orient='records')


def performance(snapshots):
    # Keep the final capture per UTC day. This is observed value history, not total return.
    days = {s['captured_at'][:10]: s for s in snapshots}
    result, peaks, previous, signatures = [], {}, {}, {}
    for day, snapshot in sorted(days.items()):
        for t in account_totals(snapshot):
            cur, value = t['currency'], t['net_reported_balance']
            ids = sorted(a['account_id'] for a in snapshot['accounts']
                         if currency(a.get('balances') or {}) == cur)
            signature = tuple(ids)
            comparable = (t['missing_balances'] == 0 and value is not None)
            changed = cur in signatures and signatures[cur] != signature
            if changed or not comparable:
                peaks.pop(cur, None)
                previous.pop(cur, None)
            change = value - previous[cur] if comparable and cur in previous else None
            if comparable:
                peaks[cur] = max(peaks.get(cur, value), value)
            peak = peaks.get(cur)
            drawdown = (value / peak - 1) * 100 if comparable and peak is not None and peak > 0 else None
            result.append({'date': day, 'captured_at': snapshot['captured_at'], 'currency': cur,
                           'net_reported_balance': value, 'change_since_previous_day': change,
                           'balance_drawdown_pct': drawdown, 'recovered_to_observed_peak': drawdown == 0 if drawdown is not None else None,
                           'coverage_changed': changed, 'missing_balances': t['missing_balances']})
            if comparable:
                previous[cur] = value
            signatures[cur] = signature
    return result


def option_positions(snapshot, assumed_multiplier=100):
    result = []
    for row in positions(snapshot):
        if not row['is_option']:
            continue
        qty, strike = row['quantity'], row['strike']
        # Explicit illustrative assumption, not a verified contract deliverable.
        notional = abs(qty) * strike * assumed_multiplier if row['short'] and qty is not None and strike is not None else None
        result.append({**row, 'assumed_multiplier': assumed_multiplier,
                       'illustrative_assignment_notional': notional})
    return sorted(result, key=lambda r: r['expiration'] or '9999')


def scenario(snapshot, market_shock=-0.2, volatility_shock=1.0):
    rows, result = positions(snapshot), {}
    for row in rows:
        cur = row['currency']
        g = result.setdefault(cur, {'currency': cur, 'estimated_change': 0, 'modeled_positions': 0,
                                    'excluded_positions': 0, 'modeled_gross_value': 0})
        value, qty = row['market_value'], row['quantity']
        if row['is_option'] or row['type'] in ('derivative', 'unknown') or value is None or qty is None or (row['short'] and value > 0):
            g['excluded_positions'] += 1
            continue
        shock = (0 if row['cash_equivalent'] else volatility_shock if row['symbol'] in ('UVIX', 'UVXY') else market_shock)
        g['estimated_change'] += value * shock
        g['modeled_positions'] += 1
        g['modeled_gross_value'] += abs(value)
    for g in result.values():
        if not g['modeled_positions']:
            g['estimated_change'] = None
    return {'assumptions': 'One-step price shocks, not a forecast. UVIX/UVXY receive their own price shock (not a VIX multiplier). Cash equivalents are held flat. Options, unknown derivatives and ambiguous short signs are excluded. No Greeks, leverage path, liquidity, fees or margin model.',
            'market_shock': market_shock, 'volatility_product_price_shock': volatility_shock,
            'results': list(result.values())}
