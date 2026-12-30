"use strict";
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (n, digits=2) => n == null ? 'N/A' : Number(n).toLocaleString(undefined,{minimumFractionDigits:digits, maximumFractionDigits:digits});
const compact = n => n == null ? 'N/A' : new Intl.NumberFormat(undefined,{notation:'compact',maximumFractionDigits:2}).format(n);
let data;
let strategy = 'put';
function atrIndicator(value, adjusted, isCall=false) {
 if (!Number.isFinite(value)) return '';
 const limits=adjusted ? [.25,.5,.75,1,1.5] : [1,2,3,4,5];
 const labels=adjusted ? ['Very narrow','Narrow','Moderate','Relatively wide','Wide','Very wide'] : ['Very narrow','Narrow','Moderate','Wide','Very wide','Exceptional'];
 const index=limits.findIndex(limit => value < limit);
 const band=index < 0 ? 5 : index;
 const label=value <= 0 ? 'None' : labels[band];
 const color=['red','orange','yellow','green','green','green'][band];
 const description=isCall ? (value <= 0 ? "At or in the money: no upside room to strike" : `${label} distance to strike`) : `${label} buffer`;
 return `<span class="dot ${color}" role="img" aria-label="${description}" title="${description}"></span>`;
}
function renderChains(){
 const isCall=data.strategy === 'covered_call';
 const filtered=$('matches').checked;
 const groups=data.option_chain.map(g => ({...g,strikes:g.strikes.filter(r => !filtered || r.highlight)})).filter(g => g.strikes.length);
 const columns=[
  ['Strike','strike'],
  ...(isCall ? [['Upside to strike %','upside_to_strike'],['ATR distance','atr_distance'],['Adjusted ATR distance','adjusted_atr_distance'],['Premium cushion %','premium_cushion'],['Breakeven','break_even']] : [['Buffer %','buffer'],['ATR distance','atr_distance'],['Adjusted ATR distance','adjusted_atr_distance']]),
  ['Premium / share','premium'], ['Last','last'], ['Bid','bid'], ['Ask','ask'], ['IV %','iv'],
  [isCall ? 'Call delta' : 'Put delta','delta'],
  [isCall ? 'Below strike %' : 'Above strike %','probability'],
  ['Ann. premium %','annual_return'],
  [isCall ? `Stock value · ${data.contracts*100} shares` : 'Cash required',isCall ? 'stock_value' : 'collateral'],
  ['68.27% band','range0'], ['95.45% band','range1'], ['99.73% band','range2'],
  ...(isCall ? [['Capped return %','max_return'],['Ann. capped return %','max_annual_return']] : []),
  [isCall ? 'Expected stock + call P/L / share' : 'Expected P/L / share','expected_return'],
  [isCall ? 'Ann. expected stock + call %' : 'Ann. expected %','expected_annual_return'],
  [`Premium · ${data.contracts} contracts`,'total_premium'],
  [isCall ? `Expected stock + call P/L · ${data.contracts} contracts` : `Expected P/L · ${data.contracts} contracts`,'total_expected']
 ];
 const cell=(row,key) => {
  if (key.startsWith('range')) {
   const band=row.ranges[Number(key.slice(-1))];
   return `<td><span class="band-bound">${fmt(band[0])} –</span> <span class="band-bound">${fmt(band[1])}</span></td>`;
  }
  if (key === 'atr_distance' || key === 'adjusted_atr_distance') {
   const value=row[key];
   return `<td class="${value<0 ? 'negative' : ''}">${atrIndicator(value,key === 'adjusted_atr_distance',isCall)}${Number.isFinite(value) ? fmt(value) : 'N/A'}</td>`;
  }
  const suffix=key === 'premium' ? `<small>${esc(row.premium_source)}</small>` : key === 'strike' && row.highlight ? '<small class="match-marker">● Criteria met</small>' : '';
  return `<td class="${row[key]<0 ? 'negative' : ''}">${fmt(row[key])}${suffix}</td>`;
 };
 const columnHeader=(label,key) => {
  const guides={atr_distance:['atr-distance','Distance to strike in multiples of 14-day ATR. Open explanation.'],adjusted_atr_distance:['adjusted-distance','ATR distance divided by the square root of trading days remaining. Open explanation.']};
  const guide=guides[key];
  return guide ? `<a class="metric-help" href="/static/atr-guide.html#${guide[0]}" target="_blank" rel="noopener" title="${guide[1]}" aria-label="${esc(label)}: explanation (opens in new tab)">${heading(label)}</a>` : heading(label);
 };
 const heading=label => {
  const words=label.split(' ');
  if (words.length === 1) return esc(label);
  // Balance the two lines; longer descriptions may wrap further within each line.
  let split=1, distance=Infinity;
  for (let i=1;i<words.length;i++) {
   if (/^[%·/+]/.test(words[i])) continue;
   const difference=Math.abs(words.slice(0,i).join(' ').length - words.slice(i).join(' ').length);
   if (difference<distance) {split=i;distance=difference;}
  }
  return `<span class="column-heading"><span>${esc(words.slice(0,split).join(' '))}</span> <span>${esc(words.slice(split).join(' '))}</span></span>`;
 };
 $('chains').innerHTML=groups.length ? groups.map(g => `<details class="panel expiration" open><summary>${esc(g.expiration)} <span class="badge">${g.days_from_now} days to expiry${g.trading_days_remaining != null ? ` · ${g.trading_days_remaining} trading days` : ''}</span><span class="count">${g.strikes.length} ${g.strikes.length === 1 ? 'strike' : 'strikes'}</span></summary><div class="table-scroll" tabindex="0" role="region" aria-label="${esc(g.expiration)} option chain"><table><thead><tr>${columns.map(([label,key]) => `<th scope="col" aria-label="${esc(label)}" title="${esc(label)}">${columnHeader(label,key)}</th>`).join('')}</tr></thead><tbody>${g.strikes.map(r => `<tr class="${r.highlight ? 'match' : ''}">${columns.map(([,key]) => cell(r,key)).join('')}</tr>`).join('')}</tbody></table></div></details>`).join('') : '<div class="panel empty"><h2>No matching contracts</h2><p>Try a different strike range or turn off the criteria filter. Quotes with missing volume, invalid prices, or unavailable volatility are excluded.</p></div>';
}
function renderDayRange() {
 const low=data.day_low, high=data.day_high, price=data.stock_price;
 const valid=Number.isFinite(low) && Number.isFinite(high) && high >= low;
 const indicator=valid && high > low && Number.isFinite(price)
  ? `<progress aria-label="Price within Yahoo day range" max="${high-low}" value="${Math.min(high-low, Math.max(0, price-low))}"></progress>` : '';
 $('day-range').innerHTML=`<p class="live-label">Day range <small>· Yahoo Finance</small></p>${valid ? `${indicator}<div class="range-labels"><span>Low <strong>${fmt(low)}</strong></span><span>High <strong>${fmt(high)}</strong></span></div>` : '<p class="muted">Day range unavailable</p>'}`;
}
function apiError(body) {
 if (typeof body.detail === 'string') return body.detail;
 if (Array.isArray(body.detail)) {
  if (body.detail.some(e => e.type === 'missing' && ['min_strike','max_strike'].includes(e.loc?.at(-1)))) {
   return 'The server is running an older evaluator API. Restart the dashboard, then search again. You can also enter both strike bounds and use Update range.';
  }
  return body.detail.map(e => `${e.loc?.at(-1) || 'Input'}: ${e.msg}`).join('; ');
 }
 return 'Could not load this evaluation. Please try again.';
}
function render(){
 renderDayRange();
 const isCall=data.strategy === 'covered_call';
 const rows=data.option_chain.flatMap(g=>g.strikes), matches=rows.filter(r=>r.highlight).length;
 const metric=(label,value)=>`<div><dt>${label}</dt><dd>${value}</dd></div>`;
 $('company-info').innerHTML=`<h2>${esc(data.name)}</h2><dl>${metric('Market capitalization',compact(data.market_cap))}${metric('Total revenue',(data.revenue == null ? 'N/A' : new Intl.NumberFormat('en-US',{style:'currency',currency:data.financial_currency || 'USD',notation:'compact',maximumFractionDigits:2}).format(data.revenue)))}${metric('Trailing P/E',fmt(data.trailing_pe))}${metric('Forward P/E',fmt(data.forward_pe))}${metric('Annual dividend yield',data.dividend_yield==null?'N/A':fmt(data.dividend_yield*100)+'%')}${metric('Risk-free rate',fmt(data.risk_free_rate*100)+'%')}</dl>`;
 $('results').innerHTML=`${data.warnings.map(w=>`<p class="warning">${esc(w)}</p>`).join('')}<p class="source">Option-chain data retrieved ${esc(new Date(data.retrieved_at).toLocaleString())}${data.quote_time?' · Stock quote '+esc(new Date(data.quote_time*1000).toLocaleString()):' · Stock quote time unavailable'} · Amounts in ${esc(data.currency)} unless stated</p><div class="section-heading"><div><h2>${isCall ? 'Covered call' : 'Put option'} chain <span class="badge">${rows.length} ${rows.length === 1 ? 'contract' : 'contracts'}</span></h2><p><span class="match-marker">●</span> ${matches} meet criteria: annualized premium &gt; 10% and modeled ${isCall ? 'below' : 'above'}-strike probability &gt; 85%</p></div><label class="match-toggle"><input id="matches" type="checkbox">Only show criteria matches</label></div><div id="chains"></div><p class="source">${data.skipped_rows} in-range rows excluded for insufficient volume or invalid pricing / volatility.</p>`;
 $('matches').addEventListener('change',renderChains);renderChains();
}
let selectedSymbol = null;
let requestId = 0;
let controller;
function showLiveQuote(symbol) {
 $('live-quote').hidden = false;
 $('live-quote').innerHTML = `<div class="panel live-card"><div class="quote-column"><h2>${esc(symbol)}</h2><div class="live-quote"><p class="live-label"><span aria-hidden="true">●</span> Live quote · Stockstracker</p><iframe id="customerList" title="Stockstracker quote for ${esc(symbol)}" src="https://stockstracker.app/userstocks.html?ticks=${encodeURIComponent(symbol)}" width="320" height="72" referrerpolicy="no-referrer"></iframe><a class="quote-provider" href="https://stockstracker.app/userstocks.html?ticks=${encodeURIComponent(symbol)}" target="_blank" rel="noopener noreferrer">Open quote in Stockstracker ↗</a></div><div id="day-range" class="range day-range"><p class="live-label">Day range <small>· Yahoo Finance</small></p><p class="muted">Loading day range…</p></div></div><section id="company-info" class="company-info" aria-label="Company information"><p class="muted">Loading company information…</p></section></div>`;
}
async function evaluate(symbol, bounds) {
 const id = ++requestId;
 controller?.abort();
 controller = new AbortController();
 $('submit').disabled=true;
 $('update').disabled=true;
 $('status').className='';
 $('status').textContent=bounds ? 'Loading the selected strike range…' : 'Finding the default strike range and loading option chains…';
 $('results').setAttribute('aria-busy','true');
 $('results').replaceChildren();
 $('company-info').innerHTML='<p class="muted">Loading company information…</p>';
 try {
  const params = new URLSearchParams({symbol, strategy, ...bounds});
  const response = await fetch('/api/option-evaluator?' + params, {signal:controller.signal});
  const body = await response.json();
  if (id !== requestId) return;
  if (!response.ok) throw Error(apiError(body));
  if (body.strategy !== strategy) throw Error('The server needs to be restarted to support strategy selection.');
  data=body;
  selectedSymbol=data.ticker;
  $('min-strike').value=Number(data.min_strike ?? bounds?.min_strike).toFixed(2);
  $('max-strike').value=Number(data.max_strike ?? bounds?.max_strike).toFixed(2);
 
  render();
  $('status').textContent=`Evaluation complete for ${data.ticker}. Adjust the strike range above to refine it.`;
 } catch (error) {
  if (id !== requestId || error.name === 'AbortError') return;
  $('status').className='error';
  $('status').textContent=error.message;
  $('company-info').innerHTML='<p class="muted">Company information unavailable. Try again.</p>';
  if (!bounds) $('day-range').innerHTML='<p class="live-label">Day range <small>· Yahoo Finance</small></p><p class="muted">Day range unavailable. Search again to retry.</p>';
 } finally {
  if (id === requestId) {
   $('submit').disabled=false;
   $('update').disabled=false;
   $('results').setAttribute('aria-busy','false');
  }
 }
}
$('search').addEventListener('submit', event => {
 event.preventDefault();
 const symbol=$('symbol').value.trim().toUpperCase();
 if (!/^[A-Z0-9^][A-Z0-9.^=-]{0,19}$/.test(symbol)) {
  $('status').className='error';
  $('status').textContent='Enter a valid ticker symbol.';
  return;
 }
 $('symbol').value=symbol;
 selectedSymbol=symbol;

 $('min-strike').value='';
 $('max-strike').value='';
 showLiveQuote(symbol);
 evaluate(symbol);
});
$('range-search').addEventListener('submit', event => {
 event.preventDefault();
 if (!selectedSymbol) {
  const symbol=$('symbol').value.trim().toUpperCase();
  if (!/^[A-Z0-9^][A-Z0-9.^=-]{0,19}$/.test(symbol)) {
   $('status').className='error';
   $('status').textContent='Enter a valid ticker symbol.';
   return;
  }
  selectedSymbol=symbol;
  showLiveQuote(symbol);
 }
 const min=Number($('min-strike').value), max=Number($('max-strike').value);
 if (min>max) {
  $('status').className='error';
  $('status').textContent='Strike from must not exceed strike to.';
  return;
 }
 evaluate(selectedSymbol, {min_strike:min, max_strike:max});
});

function selectStrategy(next) {
 if (next === strategy) return;
 strategy=next;
 const isCall=strategy === 'covered_call';
 document.querySelectorAll('[data-strategy]').forEach(button => {
  button.setAttribute('aria-pressed', String(button.dataset.strategy === strategy));
 });
 $('page-title').textContent=isCall ? 'Covered calls, in perspective.' : 'Put opportunities, in perspective.';
 $('strategy-badge').textContent=isCall ? 'SELL CALL · SHARES OWNED' : 'SELL PUT · CASH SECURED';
 $('strategy-note').textContent=isCall
  ? 'Evaluate calls against shares you own. P/L includes the stock and short call, measured from today’s stock value. Totals assume 10 calls covered by 1,000 shares.'
  : 'Compare out-of-the-money puts backed by cash.';
 $('range-note').textContent=isCall
  ? 'Default: 30% above the fetched Yahoo stock price, rounded to cents; upper bound = lower + 5. Edit the bounds to include other strikes, including in-the-money calls.'
  : 'Default: 20% below the fetched Yahoo price, rounded to cents; upper bound = lower + 5. Adjust either bound to explore another range.';
 $('put-method').hidden=isCall;
 $('call-method').hidden=!isCall;
 $('min-strike').value='';
 $('max-strike').value='';
 if (selectedSymbol) evaluate(selectedSymbol);
}
document.querySelectorAll('[data-strategy]').forEach(button => {
 button.addEventListener('click', () => selectStrategy(button.dataset.strategy));
});
