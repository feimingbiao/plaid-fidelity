from datetime import date, timedelta
import os
from threading import Lock

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, model_validator

from . import analytics, storage, closed_positions
import options as option_evaluator
from .history import build_history
from .transactions import bank_transaction, display_subtype, excluded_account, is_internal
from .config import ROOT
from .plaid import PlaidClient, PlaidError

app = FastAPI(title='Local Fidelity Portfolio', version='1.0.0')
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[
    'localhost', '127.0.0.1', '[::1]', 'testserver',
    *[host.strip().lower() for host in os.environ.get('PORTFOLIO_ALLOWED_HOSTS', '').split(',') if host.strip()],
])
sync_lock = Lock()


@app.middleware('http')
async def local_only(request: Request, call_next):
    origin = request.headers.get('origin')
    # No cross-origin browser reads or writes, including requests to localhost.
    if origin and origin.rstrip('/') != str(request.base_url).rstrip('/'):
        return JSONResponse({'detail': 'Cross-origin requests are not allowed'}, status_code=403)
    if request.headers.get('sec-fetch-site') == 'cross-site':
        return JSONResponse({'detail': 'Cross-site requests are not allowed'}, status_code=403)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@app.exception_handler(PlaidError)
async def plaid_error(request, error):
    return JSONResponse(status_code=502, content={'detail': str(error), 'request_id': error.request_id})


@app.get('/api/health')
def health():
    return {'status': 'ok'}


@app.post('/api/sync')
def sync():
    return save_snapshot()


@app.post('/api/refresh')
def refresh():
    return save_snapshot(refresh_from_institution=True)


def save_snapshot(refresh_from_institution=False):
    if not sync_lock.acquire(blocking=False):
        raise HTTPException(409, 'A sync is already running')
    try:
        client = PlaidClient()
        refresh_result = client.refresh() if refresh_from_institution else None
        payload = client.snapshot()
        if refresh_result is not None:
            payload['request_ids']['refresh'] = refresh_result.get('request_id')
        storage.save(payload)
        return analytics.overview(storage.latest())
    finally:
        sync_lock.release()


@app.get('/api/overview')
def overview():
    return analytics.overview(storage.latest())


@app.get('/api/accounts')
def accounts():
    return (storage.latest() or {}).get('accounts', [])


@app.get('/api/positions')
def positions(account_id: str | None = None, symbol: str | None = None, short_only: bool = False):
    rows = analytics.positions(storage.latest())
    return [r for r in rows if (account_id is None or r['account_id'] == account_id)
            and (symbol is None or (r['symbol'] or '').upper() == symbol.upper())
            and (not short_only or r['short'])]


@app.get('/api/options')
def options(multiplier: int = Query(100, ge=1, le=10000)):
    return {'assumption': f'Assignment notional assumes {multiplier} units per contract; verify adjusted deliverables. Not a loss estimate or margin requirement.',
            'positions': analytics.option_positions(storage.latest(), multiplier)}


@app.get('/api/option-evaluator')
def evaluate_options(symbol: str = Query(..., min_length=1, max_length=20),
                     min_strike: float | None = Query(None, gt=0, allow_inf_nan=False),
                     max_strike: float | None = Query(None, gt=0, allow_inf_nan=False),
                     contracts: int = Query(10, ge=1, le=10000),
                     strategy: str = Query('put', pattern='^(put|covered_call)$')):
    try:
        return option_evaluator.prepare_option_chain(symbol, min_strike, max_strike, contracts=contracts, strategy=strategy)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except option_evaluator.MarketDataError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get('/option-evaluator')
def option_evaluator_page():
    return FileResponse(ROOT / 'web' / 'option-evaluator.html')


@app.get('/option-evaluator/atr')
def atr_guide():
    return FileResponse(ROOT / 'web' / 'atr-guide.html')


@app.get('/closed-positions')
def closed_positions_page():
    return FileResponse(ROOT / 'web' / 'index.html')


@app.get('/api/closed-positions')
def closed_positions_data(year: int | None = Query(None, ge=1900, le=2100),
                          account: str | None = Query(None, max_length=206),
                          security: str | None = Query(None, max_length=500),
                          page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500)):
    try:
        return closed_positions.query(year, account, security, page, page_size)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class ClosedAccountLink(BaseModel):
    plaid_account_id: str | None = Field(None, max_length=200)


@app.get('/api/closed-positions/accounts')
def closed_account_links():
    try:
        return closed_positions.account_links()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post('/api/closed-positions/accounts/{account_key}')
def link_closed_account(account_key: str, body: ClosedAccountLink):
    try:
        closed_positions.set_account_link(account_key, body.plaid_account_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {'saved': True}


@app.get('/api/concentration')
def concentration(group_by: str = Query('security', pattern='^(security|sector|account)$')):
    return analytics.concentration(storage.latest(), group_by)


@app.get('/api/performance')
def performance():
    return {'historical': build_history(storage.historical_window()), 'note': 'Observed end-of-day UTC account balances, not investment returns. Deposits, withdrawals and account changes affect this series. Missing balances or account-set changes reset comparison. No historical backfill is implied.',
            'history': analytics.performance(storage.snapshots())}


class Scenario(BaseModel):
    market_shock: float = Field(-0.2, ge=-1, le=10, allow_inf_nan=False)
    volatility_shock: float = Field(1, ge=-1, le=20, allow_inf_nan=False)


@app.post('/api/scenario')
def scenario(body: Scenario):
    return analytics.scenario(storage.latest(), body.market_shock, body.volatility_shock)


class TransactionRange(BaseModel):
    start_date: date
    end_date: date

    @model_validator(mode='after')
    def dates(self):
        if self.start_date > self.end_date or self.end_date > date.today():
            raise ValueError('Use an ordered range ending today or earlier')
        if (date.today() - self.start_date).days > 730:
            raise ValueError('Request at most the last 730 days')
        return self


@app.post('/api/transactions/sync')
def sync_transactions(body: TransactionRange):
    if not sync_lock.acquire(blocking=False):
        raise HTTPException(409, 'A sync is already running')
    try:
        client = PlaidClient()
        previous = storage.latest('transaction_batches') or {}
        payload = client.transactions(body.start_date, body.end_date)
        try:
            bank = client.bank_transactions(previous.get('bank_sync'))
        except PlaidError as error:
            if error.code == 'ADDITIONAL_CONSENT_REQUIRED':
                raise PlaidError('ADDITIONAL_CONSENT_REQUIRED: run python connect_plaid.py --update-transactions, '
                                 'complete Plaid Link, then fetch transactions again', error.request_id) from error
            raise
        payload['transactions'] = [{**row, 'source': 'investments'} for row in payload['transactions']]
        payload['transactions'].extend(
            bank_transaction(row) for row in bank['transactions']
            if not row.get('pending') and body.start_date.isoformat() <= row['date'] <= body.end_date.isoformat()
        )
        payload['bank_sync'] = bank
        payload['accounts'] = bank['accounts']
        payload['bank_update_status'] = bank['update_status']
        # Persist the full bank cache and its cursor atomically with the displayed range.
        storage.save(payload, 'transaction_batches')
        return {'count': len(payload['transactions']), 'request_id': payload['request_id']}
    finally:
        sync_lock.release()


@app.get('/api/transactions')
def transactions():
    today = date.today()
    limits = {'max_date': today.isoformat(),
              'min_date': (today - timedelta(days=730)).isoformat(),
              'default_start_date': (today - timedelta(days=30)).isoformat()}
    batch = storage.latest('transaction_batches')
    if not batch:
        return {**limits, 'transactions': [], 'captured_at': None, 'note': 'No transactions fetched yet.'}
    securities = {s['security_id']: s for s in batch['securities']}
    account_records = [*accounts(), *batch.get('accounts', [])]
    names = {a['account_id']: a['name'] for a in account_records}
    excluded_ids = {a['account_id'] for a in account_records if excluded_account(a)}
    excluded_account_count = 0
    excluded_internal_count = 0
    rows = []
    for t in batch['transactions']:
        if t['account_id'] in excluded_ids:
            excluded_account_count += 1
            continue
        if is_internal(t):
            excluded_internal_count += 1
            continue
        security = securities.get(t.get('security_id'), {})
        rows.append({**t, 'subtype': display_subtype(t), 'account': names.get(t['account_id'], t['account_id']),
                     'symbol': security.get('ticker_symbol'), 'security': security.get('name')})
    rows.sort(key=lambda row: row.get('date', ''), reverse=True)
    bank_status = batch.get('bank_update_status')
    bank_note = (' Banking history is still loading; fetch again shortly.'
                 if 'bank_sync' in batch and bank_status != 'HISTORICAL_UPDATE_COMPLETE' else '')
    if 'bank_sync' not in batch:
        bank_note = ' Fetch transactions to include Cash Management activity.'
    return {**limits, **{k: batch[k] for k in ('captured_at', 'start_date', 'end_date')},
            'transactions': rows, 'excluded_internal_count': excluded_internal_count,
            'excluded_account_count': excluded_account_count,
            'note': 'Fidelity Rewards Visa account activity is excluded. Internal journals, short/margin mark-to-market entries, core cash sweeps, and cash distributions are excluded. Short-sale borrowing fees are shown under subtype Fee. Latest requested date range only. Banking entries include posted transactions; pending entries are excluded. Banking amounts are positive for money out and negative for money in. Plaid may still be loading historical transactions; sync again later if incomplete.' + bank_note}


@app.get('/api/diagnostics')
def diagnostics():
    snapshot = storage.latest()
    return {'snapshot': analytics.overview(snapshot),
            'raw_counts': {k: len((snapshot or {}).get(k, [])) for k in ('accounts', 'holdings', 'securities')}}


@app.get('/')
def dashboard():
    return FileResponse(ROOT / 'web' / 'index.html')


app.mount('/static', StaticFiles(directory=ROOT / 'web'), name='static')
