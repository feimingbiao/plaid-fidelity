"""Option research with Yahoo quotes and Alpaca history; no import-time I/O."""
from datetime import date, datetime, time, timedelta
from math import exp, isfinite, log, sqrt
from statistics import NormalDist
from zoneinfo import ZoneInfo
import re

import yfinance as yf
import pandas as pd
import requests
import pandas_market_calendars as mcal

from portfolio.config import settings

norm = NormalDist()
market_calendar = mcal.get_calendar('NYSE')


def trading_days_remaining(today, expiry):
    """Full sessions after today through expiry; early closes count as one."""
    if expiry <= today:
        return 0
    return len(market_calendar.valid_days(today + timedelta(days=1), expiry))


class MarketDataError(Exception):
    pass


def get_atr_history(symbol, today):
    """Adjusted SIP daily bars, excluding today's incomplete trading session."""
    config = settings()
    key = config.get('ALPACA_API_KEY') or config.get('APCA_API_KEY_ID')
    secret = config.get('ALPACA_SECRET_KEY') or config.get('APCA_API_SECRET_KEY')
    if not key or not secret:
        raise MarketDataError('Alpaca credentials missing; ATR distance is N/A.')
    midnight = datetime.combine(today, time.min, ZoneInfo('America/New_York'))
    params = dict(symbols=symbol, timeframe='1Day', feed='sip', adjustment='all',
                  start=(midnight-timedelta(days=90)).isoformat(),
                  end=(midnight-timedelta(seconds=1)).isoformat(), limit=1000, sort='asc')
    bars = []
    try:
        while True:
            response = requests.get('https://data.alpaca.markets/v2/stocks/bars',
                                    headers={'APCA-API-KEY-ID': key, 'APCA-API-SECRET-KEY': secret},
                                    params=params, timeout=20)
            if response.status_code != 200:
                raise MarketDataError(f'Alpaca history request failed (HTTP {response.status_code}); ATR distance is N/A.')
            payload = response.json()
            bars.extend((payload.get('bars') or {}).get(symbol, []))
            token = payload.get('next_page_token')
            if not token:
                break
            params['page_token'] = token
    except (requests.RequestException, ValueError) as exc:
        raise MarketDataError('Alpaca history unavailable; ATR distance is N/A.') from exc
    frame = pd.DataFrame(bars)
    if frame.empty:
        return frame
    frame = frame.sort_values('t').drop_duplicates('t')
    return frame.rename(columns={'h': 'High', 'l': 'Low', 'c': 'Close'})


def number(value):
    try:
        value = float(value)
        return value if isfinite(value) else None
    except (TypeError, ValueError):
        return None


def calculate_atr(history, period=14):
    """Wilder ATR from daily OHLC bars, seeded with 14 true ranges."""
    previous_close = None
    ranges = []
    atr = None
    for _, row in history.iterrows():
        high, low, close = (number(row.get(key)) for key in ('High', 'Low', 'Close'))
        if high is None or low is None or close is None or low <= 0 or high < low or close <= 0:
            # Providers can return incomplete bars. Keep the latest
            # valid ATR and previous close when a bar has no usable prices.
            continue
        if previous_close is not None:
            true_range = max(high-low, abs(high-previous_close), abs(low-previous_close))
            if atr is None:
                ranges.append(true_range)
                if len(ranges) == period:
                    atr = sum(ranges) / period
            else:
                atr = (atr * (period-1) + true_range) / period
        previous_close = close
    return atr if atr is not None and atr > 0 else None


def get_current_risk_free_rate():
    try:
        rate = number(yf.Ticker('^IRX').info.get('regularMarketPrice'))
        if rate is not None and rate >= 0:
            return rate / 100, None
    except Exception:
        pass
    return 0.042, 'Treasury quote unavailable; delta uses a 4.2% fallback rate.'


def calculate_delta(S, K, T, r, sigma, option_type, dividend_yield=0):
    if option_type not in ('call', 'put'):
        raise ValueError('Option type must be call or put')
    if S <= 0 or K <= 0 or T < 0 or sigma < 0:
        raise ValueError('Invalid pricing inputs')
    if T == 0 or sigma == 0:
        forward = S * exp((r - dividend_yield) * T)
        call = 1.0 if forward > K else 0.0 if forward < K else 0.5
    else:
        d1 = (log(S / K) + (r - dividend_yield + sigma ** 2 / 2) * T) / (sigma * sqrt(T))
        call = norm.cdf(d1)
    return exp(-dividend_yield * T) * (call if option_type == 'call' else call - 1)


def calculate_expected_price_swing(stock_price, volatility, expiration_in_days):
    v = volatility * sqrt(expiration_in_days / 365)
    mean = log(stock_price) - v * v / 2
    return tuple((exp(mean - n * v), exp(mean + n * v), coverage)
                 for n, coverage in ((1, .6827), (2, .9545), (3, .9973)))


def expected_return_helper(option_price, stock_price, strike_price, actual_volatility):
    if actual_volatility <= 0:
        return option_price - max(strike_price - stock_price, 0), float(stock_price > strike_price)
    z = (log(strike_price / stock_price) + actual_volatility ** 2 / 2) / actual_volatility
    loss = strike_price * norm.cdf(z) - stock_price * norm.cdf(z - actual_volatility)
    return option_price - loss, 1 - norm.cdf(z)


def get_expected_return(option_price, stock_price, strike_price, implied_volatility, expiration_in_days):
    return expected_return_helper(option_price, stock_price, strike_price,
                                  implied_volatility * sqrt(expiration_in_days / 365))


def get_covered_call_return(premium, stock_price, strike_price, implied_volatility, expiration_in_days):
    """Expected stock + short-call P/L relative to today's stock value; zero drift.

    At expiry P/L = min(S_T, K) - S_0 + premium. Probability is S_T < K,
    not profit probability or a guarantee against early assignment.
    """
    v = implied_volatility * sqrt(expiration_in_days / 365)
    if v <= 0:
        return premium + min(stock_price, strike_price) - stock_price, float(stock_price < strike_price)
    z = (log(strike_price / stock_price) + v * v / 2) / v
    call_payoff = stock_price * norm.cdf(v - z) - strike_price * norm.cdf(-z)
    return premium - call_payoff, norm.cdf(z)


def prepare_readable_currency(value):
    value = number(value)
    if value is None:
        return 'N/A'
    for unit in ('', 'K', 'M', 'B', 'T'):
        if abs(value) < 1000 or unit == 'T':
            return f'{value:.2f}{unit}'
        value /= 1000


def prepare_option_chain(ticker_sym, minprice=None, maxprice=None, caller_ip='local', caller_location='local', *, contracts=10, today=None, strategy='put'):
    if strategy not in ('put', 'covered_call'):
        raise ValueError('Strategy must be put or covered_call')
    is_call = strategy == 'covered_call'
    symbol = ticker_sym.strip().upper()
    if not re.fullmatch(r'[A-Z0-9^][A-Z0-9.^=-]{0,19}', symbol):
        raise ValueError('Enter a valid ticker symbol')
    automatic_range = minprice is None and maxprice is None
    if not automatic_range and (number(minprice) is None or number(maxprice) is None or not 0 < minprice <= maxprice):
        raise ValueError('Provide both positive strike bounds, with minimum no greater than maximum')
    if not isinstance(contracts, int) or not 1 <= contracts <= 10000:
        raise ValueError('Contracts must be between 1 and 10,000')
    today = today or datetime.now(ZoneInfo('America/New_York')).date()
    try:
        company = yf.Ticker(symbol)
        info = company.info
        price = number(info.get('currentPrice')) or number(info.get('regularMarketPrice'))
        if price is None or price <= 0:
            raise MarketDataError('No stock quote available. Check the symbol or try again later.')
        expirations = company.options
    except MarketDataError:
        raise
    except Exception as exc:
        raise MarketDataError('Yahoo Finance is unavailable or rate limited. Try again later.') from exc
    if automatic_range:
        minprice = max(0.01, round(price * (1.3 if is_call else 0.8), 2))
        maxprice = round(minprice + 5, 2)
    rate, warning = get_current_risk_free_rate()
    warnings = [warning] if warning else []
    atr = None
    if not is_call:
        try:
            atr = calculate_atr(get_atr_history(symbol, today))
        except MarketDataError as exc:
            warnings.append(str(exc))
        else:
            if atr is None:
                warnings.append('Alpaca daily price history insufficient or ATR is zero; ATR distance is N/A.')
    # Derive a consistent forward yield from annual cash dividends and the quote.
    dividend_rate = number(info.get('dividendRate'))
    dividend_yield = dividend_rate / price if dividend_rate is not None and dividend_rate >= 0 else None
    prev = number(info.get('previousClose'))
    result = dict(strategy=strategy, ticker=symbol, name=info.get('longName') or info.get('shortName') or symbol,
                  min_strike=minprice, max_strike=maxprice,
                  stock_price=price, atr=atr, currency=info.get('currency') or 'USD',
                  financial_currency=info.get('financialCurrency') or info.get('currency') or 'USD',
                  change=price-prev if prev else None, change_pct=(price/prev-1)*100 if prev else None,
                  day_low=number(info.get('dayLow')), day_high=number(info.get('dayHigh')),
                  bid=number(info.get('bid')), ask=number(info.get('ask')),
                  market_cap=number(info.get('marketCap')), revenue=number(info.get('totalRevenue')),
                  trailing_pe=number(info.get('trailingPE')), forward_pe=number(info.get('forwardPE')),
                  dividend_yield=dividend_yield, risk_free_rate=rate, contracts=contracts,
                  retrieved_at=datetime.now(ZoneInfo('UTC')).isoformat(),
                  quote_time=number(info.get('regularMarketTime')), option_chain=[], warnings=warnings)
    if dividend_yield is None:
        warnings.append('Dividend rate unavailable; delta assumes no dividends.')
    failed, attempted, skipped = 0, 0, 0
    for expiry in sorted(expirations):
        days = (date.fromisoformat(expiry) - today).days
        if not 1 <= days <= 180:
            continue
        trading_days = trading_days_remaining(today, date.fromisoformat(expiry)) if not is_call else None
        attempted += 1
        try:
            chain = company.option_chain(expiry)
            contracts_frame = chain.calls if is_call else chain.puts
        except Exception:
            failed += 1
            warnings.append(f'Could not load {expiry}; results are incomplete.')
            continue
        rows = []
        for _, row in contracts_frame.iterrows():
            strike, volume, iv = (number(row.get(k)) for k in ('strike', 'volume', 'impliedVolatility'))
            if strike is None or not minprice <= strike <= maxprice or (not is_call and strike >= price):
                continue
            if row.get('contractSize', 'REGULAR') != 'REGULAR' or volume is None or volume < 5 or iv is None or iv <= .0001:
                skipped += 1
                continue
            bid, ask, last = (number(row.get(k)) for k in ('bid', 'ask', 'lastPrice'))
            use_mid = bid is not None and ask is not None and 0 < bid <= ask <= 3 * bid
            premium = (bid + ask) / 2 if use_mid else last
            if premium is None or premium < .01 or premium >= min(strike, price):
                skipped += 1
                continue
            capital = price if is_call else strike
            return_model = get_covered_call_return if is_call else get_expected_return
            expected, probability = return_model(premium, price, strike, iv, days)
            annual = premium / capital * 365 / days * 100
            values = dict(strike=strike, last=last, bid=bid, ask=ask,
                premium=premium, premium_source='Midpoint' if use_mid else 'Last trade',
                iv=iv*100, delta=calculate_delta(price, strike, days/365, rate, iv,
                                               'call' if is_call else 'put', dividend_yield or 0),
                probability=probability*100, ranges=calculate_expected_price_swing(price, iv, days),
                annual_return=annual, expected_return=expected, expected_annual_return=expected/capital*365/days*100,
                total_premium=premium*contracts*100, total_expected=expected*contracts*100,
                volume=volume, highlight=annual > 10 and probability > .85)
            if is_call:
                max_gain = strike - price + premium
                values.update(upside_to_strike=(strike-price)/price*100,
                              premium_cushion=premium/price*100,
                              break_even=price-premium if max_gain >= 0 else None,
                              max_gain=max_gain, max_return=max_gain/price*100,
                              max_annual_return=max_gain/price*365/days*100,
                              stock_value=price*contracts*100, shares_required=contracts*100)
            else:
                values.update(buffer=(price-strike)/price*100,
                              atr_distance=(price-strike)/atr if atr else None,
                              adjusted_atr_distance=(price-strike)/(atr*sqrt(trading_days)) if atr and trading_days else None,
                              collateral=strike*contracts*100)
            rows.append(values)
        if rows:
            result['option_chain'].append(dict(expiration=expiry, days_from_now=days,
                                              trading_days_remaining=trading_days,
                                              strikes=sorted(rows, key=lambda r: r['strike'])))
    if attempted and failed == attempted:
        raise MarketDataError('No expiration chains could be loaded from Yahoo Finance. Try again later.')
    result['skipped_rows'] = skipped
    return result
