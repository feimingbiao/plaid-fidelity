"""Offline browser regression check with synthetic closed-position data."""
import argparse
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--screenshot', type=Path)
    args = parser.parse_args()
    records = [dict(account='Synthetic account', year=2025, record_type='lot', source_row=i + 2,
                    symbol='TEST', security_type='stock', option_symbol=None, description='<img src=x onerror=window.injected=true>',
                    acquired_text='Various', sold_on='2025-06-01', quantity='1.25', cost_basis=None,
                    proceeds='125.123456789012345678', gain_loss='25', short_gain='25', long_gain=None) for i in range(26)]
    filters = dict(years=[2025, 2024], accounts=[dict(id='synthetic', label='Synthetic account')],
                   securities=[dict(id='TEST', label='TEST — Synthetic security')])
    state = {'fail': False, 'empty': False, 'linked': False}
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1500, 'height': 1000})
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route(request):
            url = urlparse(request.request.url)
            if url.path == '/api/closed-positions/accounts':
                request.fulfill(content_type='application/json', body=json.dumps(dict(
                    imported=[dict(id='synthetic', source_label='Synthetic source',
                                   label='Overview account' if state['linked'] else 'Synthetic account',
                                   match='manual' if state['linked'] else 'unmatched',
                                   manual_account_id='linked' if state['linked'] else None)],
                    connected=[dict(id='linked', label='Overview account', mask='0001')])))
                return
            if url.path == '/api/closed-positions/accounts/synthetic':
                assert request.request.post_data_json == {'plaid_account_id': 'linked'}
                state['linked'] = True
                request.fulfill(content_type='application/json', body='{"saved": true}')
                return
            if url.path == '/api/overview':
                request.fulfill(content_type='application/json', body='{"totals": [], "warnings": [], "captured_at": null}')
                return
            if url.path in ('/api/positions', '/api/accounts'):
                request.fulfill(content_type='application/json', body='[]')
                return
            if url.path == '/api/closed-positions':
                if state['fail']:
                    request.fulfill(status=500, body='Unavailable')
                    return
                params = parse_qs(url.query)
                matching = [] if state['empty'] or params.get('year') == ['2024'] else records
                number = int(params.get('page', ['1'])[0])
                details = bool(params.get('year') or params.get('security'))
                label = 'Overview account' if state['linked'] else 'Synthetic account'
                summary = dict(account_id='synthetic', account=label, total=len(matching),
                               cost_basis=None, proceeds='3253.21', short_gain='650', long_gain=None, gain_loss='650')
                bucket = dict(lots=len(matching), missing_gain=0, cost_basis=None, proceeds='3253.21',
                              short_gain='650', long_gain=None, gain_loss='650', stock_gain='650', option_gain=None)
                analytics = {key: [dict(bucket, key=value)] if matching else []
                             for key, value in [('years', '2025'), ('symbols', 'TEST'), ('types', 'stock')]}
                request.fulfill(content_type='application/json', body=json.dumps(dict(
                    rows=matching[(number-1)*25:number*25] if details else [], total=len(matching), page=number, page_size=25,
                    summaries=[summary] if matching else [], details_available=details, analytics=analytics,
                    filters=dict(years=[], accounts=[], securities=[]) if state['empty'] else filters)))
                return
            relative = 'index.html' if url.path == '/closed-positions' else url.path.removeprefix('/static/')
            file = ROOT / 'web' / relative
            if file.is_file() and file.resolve().is_relative_to((ROOT / 'web').resolve()):
                request.fulfill(path=str(file))
            else:
                request.fulfill(status=404, body='Not found')

        page.route('**/*', route)
        page.goto('http://portfolio.test/closed-positions')
        expect(page.locator('#closedStatus')).to_contain_text('26 matching lots')
        expect(page.locator('#closed-table button')).to_have_count(0)
        expect(page.locator('#closed-table tfoot')).to_contain_text('$650.00')
        expect(page.locator('#closed-analysis .js-plotly-plot')).to_have_count(3)
        expect(page.locator('#closed-symbol-body')).to_contain_text('TEST')
        page.locator('#closed-symbol-search').fill('missing')
        expect(page.locator('#closed-symbol-body tr')).to_have_count(0)
        page.locator('#closed-symbol-search').fill('TEST')
        page.locator('#closed-symbol-body button').click()
        expect(page.locator('#security')).to_have_value('TEST')
        page.locator('#closed-table button').first.click()
        expect(page.locator('.closed-lots tbody tr')).to_have_count(25)
        assert page.evaluate('window.injected') is None
        assert not any('Wash:' in title for title in page.locator('.closed-lots th').all_text_contents())
        page.locator('#closed-table').get_by_role('button', name='Next', exact=True).click()
        expect(page.locator('.closed-lots tbody tr')).to_have_count(1)
        expect(page.locator('#closed-table')).to_contain_text('Page 2 of 2')
        page.locator('#year').select_option('2024')
        expect(page.locator('#closedStatus')).to_have_text('No records match these filters.')
        expect(page.locator('#closed-analysis')).to_be_empty()
        page.get_by_role('button', name='Clear filters').click()
        expect(page.locator('#closedStatus')).to_contain_text('26 matching lots')
        page.locator('#account').select_option('synthetic')
        expect(page.locator('#closed-table button')).to_have_count(0)
        page.locator('#year').select_option('2025')
        expect(page.locator('#closed-table button')).to_have_count(1)
        expect(page.locator('#closed-analysis .js-plotly-plot')).to_have_count(3)
        page.wait_for_function("document.querySelector('#closed-symbol-chart')?.data?.length === 1")
        page.evaluate("document.querySelector('#closed-symbol-chart').emit('plotly_click', {points:[{customdata:'TEST'}]})")
        expect(page.locator('#security')).to_have_value('TEST')
        page.locator('#matchAccounts summary').click()
        page.locator('#accountMappings select').select_option('linked')
        page.get_by_role('button', name='Save match').click()
        expect(page.locator('#accountMappings')).to_contain_text('Overview account (manual)')
        page.get_by_role('button', name='Positions', exact=True).click()
        expect(page.locator('#title')).to_have_text('Positions')
        page.get_by_role('button', name='Closed positions', exact=True).click()
        expect(page.locator('#closedStatus')).to_contain_text('26 matching lots')
        expect(page.locator('#closed-analysis .js-plotly-plot')).to_have_count(3)
        page.set_viewport_size({'width': 390, 'height': 844})
        expect(page.locator('#closed-symbol-body')).to_contain_text('TEST')
        page.wait_for_function('document.documentElement.scrollWidth <= window.innerWidth')
        page.set_viewport_size({'width': 1500, 'height': 1000})
        page.wait_for_function("Math.abs(document.querySelector('#closed-symbol-chart')._fullLayout.width - document.querySelector('#closed-symbol-chart').clientWidth) < 2")
        if args.screenshot:
            page.screenshot(path=str(args.screenshot), full_page=True)
        state['fail'] = True
        page.locator('#reload').click()
        expect(page.locator('#closedStatus')).to_contain_text('Unable to load')
        expect(page.locator('#closed-table')).to_be_empty()
        expect(page.locator('#closed-analysis')).to_be_empty()
        state.update(fail=False, empty=True)
        page.locator('#reload').click()
        expect(page.locator('#closedStatus')).to_contain_text('No closed positions imported yet')
        page.set_viewport_size({'width': 390, 'height': 844})
        assert page.locator('#filters').is_visible()
        browser.close()
    assert not errors, errors
    print('Closed-position browser checks passed: analysis charts, symbol drilldown, filters, pagination, mobile layout, safe text, error and empty states.')


if __name__ == '__main__':
    main()
