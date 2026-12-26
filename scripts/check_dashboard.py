"""Browser smoke check of the local dashboard; no Plaid sync calls."""
import os
from playwright.sync_api import sync_playwright

url = os.environ.get('PORTFOLIO_TEST_URL', 'http://127.0.0.1:5678').rstrip('/')

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    errors, external = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: external.append(request.url) if not request.url.startswith((url + '/', 'data:', 'blob:')) else None)
    page.goto(url, wait_until='networkidle')
    page.locator('#asof').filter(has_not_text='Loading').wait_for()
    for view in ['Overview', 'Positions', 'Options', 'Short positions', 'Concentration', 'Fidelity history', 'Daily balances', 'Risk analysis', 'Transactions', 'Diagnostics']:
        page.get_by_role('button', name=view, exact=True).click()
        page.wait_for_load_state('networkidle')
        assert page.locator('h1').inner_text() == view
        page.wait_for_function("document.getElementById('content').innerText.trim().length > 0")
        assert page.locator('#content').inner_text().strip(), view
        if view == 'Positions':
            page.locator('#positionMode').select_option('consolidated')
        if view == 'Concentration':
            page.locator('#group').select_option('sector')
            page.wait_for_load_state('networkidle')
        if view == 'Fidelity history' and page.locator('#historyWindow').count():
            page.wait_for_selector('#annualReturnChart .main-svg')
            assert page.locator('.js-plotly-plot').count() == 5
            months = page.evaluate("document.getElementById('growthChart').data[0].x.length")
            page.locator('#historyWindow').select_option('all')
            assert page.evaluate("document.getElementById('monthlyGainChart').data[0].x.length") == months
            page.locator('#historyWindow').select_option('60')
            assert page.evaluate("document.getElementById('monthlyGainChart').data[0].x.length") == min(60, months)
            page.locator('summary').click()
            page.wait_for_selector('#importedHistoryTable.tabulator')
            page.set_viewport_size({'width': 390, 'height': 844})
            page.wait_for_timeout(300)
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 2')
            page.set_viewport_size({'width': 1440, 'height': 1000})
        if view == 'Risk analysis':
            page.get_by_role('button', name='Calculate scenario').click()
            page.wait_for_load_state('networkidle')
            page.wait_for_function("document.getElementById('scenarioResult').innerText.trim().length > 0")
            assert page.locator('#scenarioResult').inner_text().strip()
        assert not page.locator('#status.error').count(), page.locator('#status').inner_text()
        print('OK:', view)
    page.get_by_role('button', name='Overview', exact=True).click()
    page.wait_for_load_state('networkidle')
    if os.environ.get('DASHBOARD_SCREENSHOT'):
        page.screenshot(path=os.environ['DASHBOARD_SCREENSHOT'], full_page=True)
    page.set_viewport_size({'width':390,'height':844})
    page.reload(wait_until='networkidle')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 2')
    assert not errors, errors
    assert not external, external
    browser.close()
    print('All views and mobile layout passed; no JavaScript errors or external requests.')
