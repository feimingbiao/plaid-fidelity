"""Read-only MCP bridge to the running local FastAPI dashboard."""
import os
from urllib.parse import urlsplit
import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP('Fidelity Portfolio')
API_URL = os.environ.get('PORTFOLIO_API_URL', 'http://127.0.0.1:8000').rstrip('/')
if urlsplit(API_URL).hostname not in ('127.0.0.1', 'localhost', '::1'):
    raise ValueError('PORTFOLIO_API_URL must point to the local dashboard')


def get(path, **params):
    try:
        response = httpx.get(API_URL + path, params=params, timeout=30)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as error:
        raise ValueError('Local portfolio API unavailable. Start run_dashboard.py and retry.') from error


@mcp.tool()
def portfolio_overview() -> dict:
    """Read cached balances, partial-data warnings, capture time and coverage. No live refresh."""
    return get('/api/overview')


@mcp.tool()
def portfolio_positions(symbol: str | None = None, account_id: str | None = None, short_only: bool = False) -> dict:
    """Read cached holdings, signed quantities, available basis and long-position gains. Empty means no data supplied, not zero exposure."""
    params = {'short_only': short_only}
    if symbol:
        params['symbol'] = symbol
    if account_id:
        params['account_id'] = account_id
    return {'overview': get('/api/overview'), 'positions': get('/api/positions', **params)}


@mcp.tool()
def portfolio_accounts() -> list:
    """Read linked account names, types, currencies and cached balances."""
    return get('/api/accounts')


@mcp.tool()
def portfolio_options(multiplier: int = 100) -> dict:
    """Option expiration, strike and illustrative assignment notional. Multiplier is an assumption, not a verified deliverable."""
    return get('/api/options', multiplier=multiplier)


@mcp.tool()
def portfolio_concentration(group_by: str = 'security') -> list:
    """Market-value concentration by security, sector or account. Gross weights use absolute values per currency; not delta exposure."""
    return get('/api/concentration', group_by=group_by)


@mcp.tool()
def portfolio_history() -> dict:
    """Observed balance changes and drawdowns, not cash-flow-adjusted investment returns."""
    return get('/api/performance')


@mcp.tool()
def portfolio_transactions() -> dict:
    """Read the latest explicitly fetched transaction date range; does not trigger Plaid calls."""
    return get('/api/transactions')


@mcp.tool()
def portfolio_scenario(market_shock: float = -0.2, volatility_shock: float = 1.0) -> dict:
    """Illustrative linear price shocks. Options are excluded; volatility_shock is the UVIX/UVXY price change, not VIX itself."""
    response = httpx.post(API_URL + '/api/scenario', json={'market_shock': market_shock, 'volatility_shock': volatility_shock}, timeout=30)
    response.raise_for_status()
    return response.json()


if __name__ == '__main__':
    mcp.run(transport='stdio')
