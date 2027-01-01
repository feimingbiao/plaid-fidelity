const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/app.js', 'utf8');
const context = vm.createContext({});
vm.runInContext(source.slice(source.indexOf('function selectHistoryWindow(')), context);
const monthly = Array.from({length: 132}, (_, i) => {
  const date = new Date(Date.UTC(2015, i + 6, 1));
  const month = date.toISOString().slice(0, 7);
  return {month, date: `${month}-28`, beginning_balance: 1000 + i * 15,
    ending_balance: 1015 + i * 15, net_flow: 10, net_income: 2, gain: 5,
    withdrawals: -3, interest: i % 2 === 0 ? -4 : 1,
    estimated_return_pct: 1, partial: i === 131};
});
const history = {monthly, warnings: ['2015-07: old warning', '2026-06: recent warning']};

test('every year window rebases totals and aggregates only included months', () => {
  for (let years = 3; years <= 10; years++) {
    const result = context.selectHistoryWindow(history, String(years * 12));
    const opening = monthly[132 - years * 12].beginning_balance;
    assert.equal(result.monthly.length, years * 12);
    assert.equal(result.monthly[0].beginning_balance, opening);
    assert.equal(result.monthly[0].total_gain, 5);
    assert.equal(result.monthly.at(-1).total_gain, years * 12 * 5);
    assert.equal(result.monthly.at(-1).total_income, years * 12 * 2);
    assert.equal(result.monthly.at(-1).balance_without_trade, opening + years * 12 * 10);
    assert.equal(result.annual.reduce((sum, row) => sum + row.gain, 0), years * 12 * 5);
    assert.equal(result.annual[0].partial, true);
    assert.equal(result.annual.at(-1).partial, true);
    assert.ok(Math.abs(result.annual[0].estimated_return_pct - (1.01 ** 6 - 1) * 100) < 1e-10);
    assert.equal(result.warnings.length, 1);
  }
  assert.equal(monthly[0].total_gain, undefined, 'source data remains unchanged');
});

test('all history, short history, and unavailable returns', () => {
  assert.equal(context.selectHistoryWindow(history, 'all').monthly.length, 132);
  const short = {monthly: [{...monthly[0], estimated_return_pct: null}], warnings: []};
  const result = context.selectHistoryWindow(short, '120');
  assert.equal(result.monthly.length, 1);
  assert.equal(result.annual[0].estimated_return_pct, null);
  assert.equal(result.start_date, '2015-07-01');
});

test('changing the selector updates all charts, cards, and detail data', () => {
  const elements = {};
  const plots = {};
  let cardData;
  let detailRows;
  let toggle;
  const root = {innerHTML: '', querySelectorAll: () => [],
    querySelector: () => ({open: true, addEventListener: (_, callback) => {toggle = callback;}})};
  Object.assign(context, {
    state: {currency: 'USD', historyWindow: '60'}, tables: [],
    $: id => elements[id] ||= {classList: {contains: () => false}},
    escapeText: String, money: value => value, fmt: String, note: () => '',
    cards: rows => {cardData = rows; return '';},
    plot: (id, traces) => {plots[id] = traces;},
    col: () => {}, numeric: () => {}, table: (_, rows) => {detailRows = rows;},
  });
  context.renderHistoricalPerformance(root, {...history, currency: 'USD'});
  assert.equal(plots.growthChart[0].x.length, 60);
  for (const value of ['ytd', '12', '36', '120', 'all', '48']) {
    elements.historyWindow.value = value;
    elements.historyWindow.onchange();
    const count = value === 'all' ? 132 : value === 'ytd' ? 6 : Number(value);
    for (const id of ['growthChart', 'incomeChart', 'monthlyGainChart']) {
      assert.equal(plots[id][0].x.length, count);
    }
    assert.equal(plots.annualGainChart[0].y.reduce((a, b) => a + b, 0), count * 5);
    assert.equal(plots.annualReturnChart[0].x.length, value === 'ytd' ? 1 : count / 12 + 1);
    assert.equal(cardData[0][1], monthly[132 - count].beginning_balance);
    assert.equal(cardData[2][1], count * 5);
    assert.equal(cardData[4][1], count * 2);
    assert.equal(cardData.find(row => row[0] === 'Withdrawals')[1], count * 3);
    assert.equal(cardData.find(row => row[0] === 'Paid interest')[1], count / 2 * 4);
    toggle();
    assert.equal(detailRows.length, count);
  }
});

test('YTD uses the latest imported year and resets at January', () => {
  const result = context.selectHistoryWindow(history, 'ytd');
  assert.equal(result.start_date, '2026-01-01');
  assert.equal(result.monthly.length, 6);
  assert.equal(result.monthly[0].total_gain, 5);
  assert.equal(result.annual[0].year, '2026');
  assert.equal(result.annual[0].partial, true);
  const january = context.selectHistoryWindow({...history, monthly: monthly.slice(0, -5)}, 'ytd');
  assert.equal(january.monthly.length, 1);
  assert.equal(january.monthly[0].month, '2026-01');
});
