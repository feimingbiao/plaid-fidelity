"""Browser regression check with synthetic market data; no Yahoo/Plaid requests."""
import importlib.util
from urllib.parse import parse_qs, urlparse
from pathlib import Path
import sys
from datetime import date
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import options
from playwright.sync_api import sync_playwright

spec = importlib.util.spec_from_file_location('fixture', Path(__file__).resolve().parents[1] / 'tests/test_option_evaluator.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
company = fixture.fixture_company()
company.info.update(currentPrice=112.5, dayLow=110, dayHigh=115)
with patch.object(options, 'get_atr_history', return_value=company.history()), patch.object(options.yf, 'Ticker', return_value=company), patch.object(options, 'get_current_risk_free_rate', return_value=(.04, None)):
    payload = options.prepare_option_chain('EXM', today=date(2026,12,29))
    call_payload = options.prepare_option_chain('EXM', strategy='covered_call', today=date(2026,12,29))
for index, row in enumerate(payload['option_chain'][0]['strikes']):
    row['highlight'] = index == 0
base = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8765'
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width':1440,'height':1100})
    errors=[]
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('https://stockstracker.app/**', lambda route: route.fulfill(content_type='text/html', body='<p>Stockstracker test quote</p>'))
    requests = []
    def respond(route):
        query = parse_qs(urlparse(route.request.url).query)
        requests.append(query)
        result = dict(call_payload if query.get('strategy') == ['covered_call'] else payload, ticker=query['symbol'][0])
        if 'min_strike' in query:
            result.update(min_strike=float(query['min_strike'][0]), max_strike=float(query['max_strike'][0]))
        route.fulfill(json=result)
    page.route('**/api/option-evaluator?*', respond)
    page.goto(base + '/option-evaluator')
    page.locator('#symbol').fill('EXM')
    assert page.locator('#min-strike').is_visible()
    assert page.locator('#max-strike').is_visible()
    assert page.locator('#contracts').count() == 0
    page.locator('#submit').click()
    page.wait_for_selector('tbody tr')
    assert page.locator('tbody tr').count() == 2
    headers = page.locator('thead th').all_text_contents()
    assert headers[1:4] == ['Buffer %', 'ATR distance', 'Adjusted ATR distance']
    assert page.locator('tbody tr').first.locator('td').nth(3).inner_text() == '2.13'
    with page.expect_popup() as popup:
        page.get_by_role('link', name='Adjusted ATR distance: explanation (opens in new tab)', exact=True).click()
    guide = popup.value
    guide.wait_for_load_state()
    assert guide.locator('#adjusted-distance').is_visible()
    guide.set_viewport_size({'width':390,'height':844})
    assert guide.evaluate('document.documentElement.scrollWidth <= innerWidth')
    guide.close()
    assert page.locator('#customerList').get_attribute('src') == 'https://stockstracker.app/userstocks.html?ticks=EXM'
    assert page.get_by_text('Yahoo price used in calculations', exact=True).count() == 0
    assert page.locator('#min-strike').input_value() == '90.00'
    assert page.locator('#max-strike').input_value() == '95.00'
    assert requests[-1] == {'symbol': ['EXM'], 'strategy': ['put']}
    assert page.locator('#day-range').get_by_text('110.00', exact=True).is_visible()
    assert page.locator('#day-range').get_by_text('115.00', exact=True).is_visible()
    assert page.locator('#day-range progress').get_attribute('value') == '2.5'
    page.locator('#min-strike').fill('91')
    page.locator('#max-strike').fill('96')
    page.locator('#update').click()
    page.wait_for_function("document.querySelector('#min-strike').value === '91.00'")
    assert requests[-1] == {'symbol': ['EXM'], 'strategy': ['put'], 'min_strike': ['91'], 'max_strike': ['96']}
    # A fresh symbol search resets edited bounds and changes the live widget.
    page.locator('#symbol').fill('NEXT')
    page.locator('#submit').click()
    page.wait_for_function("document.querySelector('#status').textContent.includes('complete for NEXT')")
    assert requests[-1] == {'symbol': ['NEXT'], 'strategy': ['put']}
    assert page.locator('#min-strike').input_value() == '90.00'
    assert page.locator('#customerList').get_attribute('src').endswith('ticks=NEXT')
    assert page.get_by_text('Example <stock>', exact=False).count() == 1
    page.locator('#matches').check()
    assert page.locator('tbody tr').count() == 1
    page.locator('#matches').uncheck()
    page.screenshot(path='/tmp/option-evaluator-desktop.png', full_page=True)
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path='/tmp/option-evaluator-mobile.png', full_page=True)
    page.locator('#call-tab').click()
    page.get_by_role("columnheader", name='Call delta', exact=True).wait_for()
    assert requests[-1] == {'symbol':['NEXT'], 'strategy':['covered_call']}
    assert page.locator('#min-strike').input_value() == '146.25'
    assert page.locator('#max-strike').input_value() == '151.25'
    assert page.locator('#call-tab').get_attribute('aria-pressed') == 'true'
    assert page.locator('thead th').all_text_contents()[1:4] == ['Upside to strike %', 'ATR distance', 'Adjusted ATR distance']
    call_cells = page.locator('tbody tr').first.locator('td')
    assert call_cells.nth(2).inner_text() == '9.38'
    assert call_cells.nth(3).inner_text() == '3.54'
    assert call_cells.nth(2).locator('.dot.green').get_attribute('title') == 'Exceptional distance to strike'
    assert call_cells.nth(3).locator('.dot.green').get_attribute('title') == 'Very wide distance to strike'
    assert page.get_by_role('link', name='ATR distance: explanation (opens in new tab)', exact=True).count() == 1
    assert page.get_by_role("columnheader", name='Put delta', exact=True).count() == 0
    assert page.get_by_role("columnheader", name='Cash required', exact=True).count() == 0
    assert page.get_by_role("columnheader", name='Below strike %', exact=True).count() == 1
    assert page.get_by_role("columnheader", name='Stock value · 1000 shares', exact=True).count() == 1
    assert page.get_by_role("columnheader", name='Capped return %', exact=True).count() == 1
    assert page.locator('#customerList').is_visible()
    assert page.locator('#day-range').is_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path='/tmp/covered-call-mobile.png', full_page=True)
    page.set_viewport_size({'width':1440,'height':1100})
    page.screenshot(path='/tmp/covered-call-desktop.png', full_page=True)
    page.locator('#min-strike').fill('110')
    page.locator('#max-strike').fill('120')
    page.locator('#update').click()
    page.wait_for_function("document.querySelector('#min-strike').value === '110.00'")
    assert requests[-1] == {'symbol':['NEXT'], 'strategy':['covered_call'], 'min_strike':['110'], 'max_strike':['120']}
    page.locator('#put-tab').click()
    page.get_by_role("columnheader", name='Put delta', exact=True).wait_for()
    assert page.locator('#min-strike').input_value() == '90.00'
    assert requests[-1] == {'symbol':['NEXT'], 'strategy':['put']}

    page.unroute('**/api/option-evaluator?*')
    page.route('**/api/option-evaluator?*', lambda route: route.fulfill(status=502,json={'detail':'Market data unavailable'}))
    page.locator('#submit').click()
    page.wait_for_function("document.querySelector('#status').textContent === 'Market data unavailable'")
    assert page.locator('tbody tr').count() == 0
    assert page.locator('#submit').is_enabled()
    assert page.locator('#min-strike').is_visible()
    assert page.locator('#max-strike').is_visible()
    assert page.locator('#day-range').get_by_text('Day range unavailable. Search again to retry.').is_visible()
    page.unroute('**/api/option-evaluator?*')
    page.route('**/api/option-evaluator?*', lambda route: route.fulfill(status=422,json={'detail':[{'type':'missing','loc':['query','min_strike'],'msg':'Field required'}]}))
    page.locator('#submit').click()
    page.wait_for_function("document.querySelector('#status').textContent.includes('older evaluator API')")
    assert page.locator('#min-strike').is_visible()
    # Recover from a failed symbol search with manually entered bounds.
    page.unroute('**/api/option-evaluator?*')
    page.route('**/api/option-evaluator?*', respond)
    page.locator('#min-strike').fill('90')
    page.locator('#max-strike').fill('95')
    page.locator('#update').click()
    page.wait_for_selector('tbody tr')
    assert requests[-1]['min_strike'] == ['90']
    assert not errors, errors
    browser.close()
print('Evaluator browser checks passed: desktop, mobile, filter, escaped content, and provider error.')
