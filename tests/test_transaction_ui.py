from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_transactions_remain_visible_when_scrolling_and_filtering():
    rows = [
        {'date': '2026-09-15', 'account': 'Cash Management',
         'name': f'Row {i} ' + 'LONG OPTION DESCRIPTION ' * (1 + (i * 7) % 30),
         'subtype': 'withdrawal' if i % 2 else 'deposit',
         'amount': i + 1, 'iso_currency_code': 'USD'}
        for i in range(100)
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1280, 'height': 900})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route(request):
            path = urlparse(request.request.url).path
            if path == '/api/transactions':
                return request.fulfill(json={'transactions': rows, 'start_date': '2026-09-01',
                                             'end_date': '2026-09-30'})
            file = ROOT / ('web/index.html' if path == '/' else 'web/' + path.removeprefix('/static/'))
            if file.name == 'app.js':
                # Start directly on Transactions; serve the actual UI and vendored renderer.
                text = file.read_text().replace(
                    '(state.view === "Closed positions" ? render() : load()).catch((e) => status(e.message, true));',
                    'state.view = "Transactions"; render().catch((e) => status(e.message, true));',
                )
                return request.fulfill(body=text, content_type='text/javascript')
            return request.fulfill(path=str(file))

        page.route('**/*', route)
        page.goto('http://127.0.0.1:5678/')
        page.wait_for_selector('#transactionsTable .tabulator-row')
        for subtype in [None, 'withdrawal', 'deposit', None]:
            page.evaluate('''subtype => {
                const table = Tabulator.findTable('#transactionsTable')[0];
                if (subtype) table.setHeaderFilterValue('subtype', subtype);
                else table.clearHeaderFilter();
            }''', subtype)
            page.wait_for_timeout(100)
            totals = page.locator('#transactionsTable .tabulator-calcs-holder')
            assert totals.is_visible() == bool(subtype)
            if subtype:
                expected = sum(row['amount'] for row in rows if row['subtype'] == subtype)
                assert page.evaluate("Tabulator.findTable('#transactionsTable')[0].getCalcResults().bottom.amount") == expected
            for number in [1, 2]:
                page.evaluate("n => Tabulator.findTable('#transactionsTable')[0].setPage(n)", number)
                holder = page.locator('#transactionsTable .tabulator-tableholder')
                for fraction in [0, 0.5, 1, 0, 1]:
                    holder.evaluate('(element, fraction) => element.scrollTop = (element.scrollHeight - element.clientHeight) * fraction', fraction)
                    page.wait_for_timeout(100)
                    geometry = holder.evaluate('''element => {
                        const bounds = element.getBoundingClientRect();
                        return {top: element.scrollTop, height: element.scrollHeight,
                            visible: [...element.querySelectorAll('.tabulator-row')].filter(row => {
                                const rect = row.getBoundingClientRect();
                                return rect.bottom > bounds.top && rect.top < bounds.bottom;
                            }).length};
                    }''')
                    assert geometry['visible'] > 0, (subtype, number, fraction, geometry)
        assert not errors
        browser.close()
