'use strict';
window.mountClosedPositions = function(root, isCurrent, registerTable) {
  root.innerHTML = `<p class="note">Account totals include all matching imported closed lots. Select a year or security to expand accounts and browse individual lots. Year is the export year. Cost basis, proceeds, and gain/loss include the signed wash-sale adjustments from the export.</p>
    <div class="panel">
      <form id="filters" class="toolbar closed-filters">
        <label>Year<select id="year"><option value="">All years</option></select></label>
        <label>Account<select id="account"><option value="">All accounts</option></select></label>
        <label>Security<select id="security"><option value="">All securities</option></select></label>
        <button type="reset">Clear filters</button><button type="button" id="reload">Reload</button>
      </form>
      <p id="closedStatus" role="status" aria-live="polite">Loading closed positions…</p>
      <div id="closed-table" aria-label="Closed-position lots"></div>
    </div>
    <section id="closed-analysis" aria-label="Closed-position performance"></section>
    <details id="matchAccounts" class="panel"><summary>Match imported accounts to Overview</summary>
      <p class="note">Names come from CLOSED_ACCOUNT_MAP in .env, saved matches below, or unique account-number suffix matches. Confirm ambiguous or renamed accounts below. Matching changes labels and filters; it does not merge or delete imported records.</p>
      <p id="mappingStatus" role="status"></p><div id="accountMappings"></div>
    </details>`;
  const $ = id => root.querySelector('#' + id);
  let requestNumber = 0;
  const pageSize = 25;
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const money = value => value == null ? 'N/A' : Number(value).toLocaleString('en-US', {style:'currency', currency:'USD'});
  const totals = ['cost_basis', 'proceeds', 'short_gain', 'long_gain', 'gain_loss'];
  const headings = ['Cost basis', 'Proceeds', 'Short-term gain/loss', 'Long-term gain/loss', 'Total gain/loss'];
  function clearAnalysis() {
    $('closed-analysis').querySelectorAll('.js-plotly-plot').forEach(node => Plotly.purge(node));
    $('closed-analysis').replaceChildren();
  }
  async function renderAnalysis(data) {
    clearAnalysis();
    if (!data.total) return;
    const {years, symbols, types} = data.analytics;
    const net = data.summaries.reduce((sum, row) => sum + Number(row.gain_loss || 0), 0);
    const known = symbols.filter(row => row.gain_loss != null);
    const missing = symbols.reduce((sum, row) => sum + row.missing_gain, 0);
    const best = [...known].sort((a,b) => Number(b.gain_loss) - Number(a.gain_loss))[0];
    const worst = [...known].sort((a,b) => Number(a.gain_loss) - Number(b.gain_loss))[0];
    const label = key => key === '__UNASSIGNED_WASH__' ? 'Unassigned adjustment' : key;
    $('closed-analysis').innerHTML = `<h2>Closed-position performance</h2>
      <p class="note">All matching imported lots, including wash-sale adjustments. Symbols combine stock and option contracts for the same underlying. Annual results use the filename’s export year. These are realized dollar gains, not portfolio returns.${missing ? ` ${missing.toLocaleString()} lots have unknown gain/loss and are excluded from gain totals.` : ''}</p>
      <div class="closed-metrics">
        <div><span>Net realized gain/loss</span><strong>${known.length ? money(net) : 'N/A'}</strong></div>
        <div><span>Underlying symbols</span><strong>${symbols.filter(row => row.key !== '__UNASSIGNED_WASH__').length.toLocaleString()}</strong></div>
        <div><span>Highest net result</span><strong>${best ? escape(label(best.key)) + ' · ' + money(best.gain_loss) : 'N/A'}</strong></div>
        <div><span>Lowest net result</span><strong>${worst ? escape(label(worst.key)) + ' · ' + money(worst.gain_loss) : 'N/A'}</strong></div>
      </div>
      <div class="closed-chart-grid">
        <div class="panel"><h3>Annual realized gain/loss</h3><div id="closed-annual" class="closed-chart" aria-label="Annual realized gain and loss"></div></div>
        <div class="panel"><h3>Stock vs. option gains</h3><div id="closed-types" class="closed-chart" aria-label="Gain and loss by instrument type"></div></div>
        <div class="panel closed-contributors"><h3>Largest symbol contributions</h3><p class="note">Up to 20 symbols ranked by absolute net gain/loss. Click a bar to filter to its underlying symbol.</p><div id="closed-symbol-chart" class="closed-chart" aria-label="Largest underlying symbol gains and losses"></div></div>
      </div>
      <div class="panel"><h3>Performance by underlying symbol</h3>
        <div class="closed-filters"><label>Find symbol<input id="closed-symbol-search" type="search" placeholder="Search symbols"></label>
        <label>Sort by<select id="closed-symbol-sort"><option value="gain">Net gain: highest first</option><option value="loss">Net gain: lowest first</option><option value="name">Symbol A–Z</option></select></label></div>
        <p class="note">Stock includes shares and ETFs. Options are grouped by underlying, across all contracts. Select a symbol to view its lots.</p>
        <div class="closed-analysis-scroll"><table class="closed-summary"><thead><tr><th>Symbol</th><th>Lots</th><th>Cost basis</th><th>Proceeds</th><th>Stock gain/loss</th><th>Option gain/loss</th><th>Net gain/loss</th></tr></thead><tbody id="closed-symbol-body"></tbody></table></div>
        <div class="closed-pagination"><button id="closed-symbol-prev">Previous</button><span id="closed-symbol-page"></span><button id="closed-symbol-next">Next</button></div>
      </div>`;
    const selectSymbol = key => { $('security').value = key; load(); };
    let symbolPage = 1;
    function renderSymbols() {
      const search = $('closed-symbol-search').value.trim().toUpperCase();
      const sort = $('closed-symbol-sort').value;
      const rows = symbols.filter(row => label(row.key).toUpperCase().includes(search)).sort((a,b) => {
        if (sort === 'name') return a.key.localeCompare(b.key);
        if (a.gain_loss == null) return b.gain_loss == null ? a.key.localeCompare(b.key) : 1;
        if (b.gain_loss == null) return -1;
        return (Number(a.gain_loss) - Number(b.gain_loss)) * (sort === 'loss' ? 1 : -1) || a.key.localeCompare(b.key);
      });
      $('closed-symbol-body').innerHTML = rows.slice((symbolPage - 1) * 25, symbolPage * 25).map(row =>
        `<tr><th scope="row"><button data-symbol="${escape(row.key)}">${escape(label(row.key))}</button></th><td>${row.lots.toLocaleString()}</td>${['cost_basis','proceeds','stock_gain','option_gain','gain_loss'].map(key => `<td>${money(row[key])}</td>`).join('')}</tr>`).join('');
      $('closed-symbol-body').querySelectorAll('button').forEach(button => { button.onclick = () => selectSymbol(button.dataset.symbol); });
      $('closed-symbol-prev').disabled = symbolPage <= 1;
      $('closed-symbol-next').disabled = symbolPage * 25 >= rows.length;
      $('closed-symbol-page').textContent = `${rows.length.toLocaleString()} symbols · Page ${symbolPage} of ${Math.max(1, Math.ceil(rows.length / 25))}`;
    }
    $('closed-symbol-search').oninput = $('closed-symbol-sort').onchange = () => { symbolPage = 1; renderSymbols(); };
    $('closed-symbol-prev').onclick = () => { symbolPage--; renderSymbols(); };
    $('closed-symbol-next').onclick = () => { symbolPage++; renderSymbols(); };
    renderSymbols();
    const colors = rows => rows.map(row => Number(row.gain_loss) < 0 ? '#FF0000' : (row.chartColor || '#38BDF8'));
    const config = {responsive:true, displaylogo:false, modeBarButtonsToRemove:['select2d','lasso2d']};
    const layout = {autosize:true, height:320, margin:{l:80,r:20,t:20,b:65}, paper_bgcolor:'transparent', plot_bgcolor:'transparent',
      font:{family:'Inter, system-ui, sans-serif',color:'#526172'}, yaxis:{tickprefix:'$',zeroline:true,zerolinecolor:'#8896a4'}, xaxis:{type:'category'}, showlegend:false};
    const bar = rows => ({type:'bar', x:rows.map(row => escape(label(row.key))), y:rows.map(row => row.gain_loss == null ? null : Number(row.gain_loss)), marker:{color:colors(rows)}, hovertemplate:'%{x}<br>%{y:$,.2f}<extra></extra>'});
    const largest = [...known].sort((a,b) => Math.abs(Number(b.gain_loss)) - Math.abs(Number(a.gain_loss))).slice(0,20).sort((a,b) => Number(a.gain_loss) - Number(b.gain_loss));
    const yearNode = $('closed-annual'), typeNode = $('closed-types'), symbolNode = $('closed-symbol-chart');
    await Promise.all([
      Plotly.newPlot(yearNode, [bar(years)], structuredClone(layout), config),
      Plotly.newPlot(typeNode, [bar(types.map(row => ({...row, chartColor:row.key === 'stock' ? '#FF9800' : '#38BDF8', key:({stock:'Stock / ETF',option:'Options',adjustment:'Unassigned adjustments'})[row.key] || row.key})))], structuredClone(layout), config),
      Plotly.newPlot(symbolNode, [{type:'bar', orientation:'h', y:largest.map(row => escape(label(row.key))), x:largest.map(row => Number(row.gain_loss)), customdata:largest.map(row => row.key), marker:{color:colors(largest)}, hovertemplate:'%{y}<br>%{x:$,.2f}<extra></extra>'}],
        {...layout, height:Math.max(320, largest.length * 27 + 70), margin:{l:145,r:30,t:15,b:55}, xaxis:{tickprefix:'$',zeroline:true,zerolinecolor:'#8896a4'}, yaxis:{type:'category',automargin:true}}, config)
    ]);
    if (isCurrent() && symbolNode.isConnected) symbolNode.on('plotly_click', event => selectSymbol(event.points[0].customdata));
  }
  function setChoices(id, choices, allLabel) {
    const selected = $(id).value;
    $(id).replaceChildren(new Option(allLabel, ''));
    for (const choice of choices) $(id).add(new Option(choice.label, String(choice.id)));
    if (choices.some(c => String(c.id) === selected)) $(id).value = selected;
  }
  async function fetchPositions(params) {
    const response = await fetch(`/api/closed-positions?${params}`);
    if (!response.ok) throw new Error('Unable to load closed positions. Check the database connection and retry.');
    return response.json();
  }
  async function load() {
    if (!isCurrent()) return;
    const request = ++requestNumber;
    $('closedStatus').className = '';
    $('closedStatus').textContent = 'Loading closed positions…';
    $('closed-table').replaceChildren();
    clearAnalysis();
    const params = new URLSearchParams({page:1, page_size:pageSize});
    for (const key of ['year','account','security']) if ($(key).value) params.set(key, $(key).value);
    try {
      const data = await fetchPositions(params);
      if (request !== requestNumber || !isCurrent()) return;
      setChoices('year', data.filters.years.map(y => ({id:y, label:String(y)})), 'All years');
      setChoices('account', data.filters.accounts, 'All accounts');
      setChoices('security', data.filters.securities, 'All securities');
      const table = document.createElement('table'); table.className = 'closed-summary';
      table.innerHTML = `<thead><tr><th>Account / Security</th>${headings.map(h => `<th>${h}</th>`).join('')}</tr></thead>`;
      const body = document.createElement('tbody'); table.append(body);
      for (const summary of data.summaries) {
        const row = document.createElement('tr');
        row.innerHTML = `<th scope="row">${escape(summary.account)}</th>${totals.map(k => `<td>${money(summary[k])}</td>`).join('')}`;
        body.append(row);
        if (!data.details_available) continue;
        const button = document.createElement('button');
        button.textContent = `▸ ${summary.account}`; button.setAttribute('aria-expanded', 'false');
        row.firstChild.replaceChildren(button);
        const detailRow = document.createElement('tr'); detailRow.hidden = true;
        const cell = document.createElement('td'); cell.colSpan = 6; detailRow.append(cell); body.append(detailRow);
        let detailPage = 1, detailRequest = 0;
        async function loadDetails() {
          const serial = ++detailRequest;
          cell.textContent = 'Loading lots…';
          const detailParams = new URLSearchParams(params);
          detailParams.set('account', summary.account_id); detailParams.set('page', detailPage);
          try {
            const result = await fetchPositions(detailParams);
            if (!isCurrent() || request !== requestNumber || serial !== detailRequest) return;
            const columns = [['Security','description'], ['Symbol','symbol'], ['Option contract','option_symbol'], ['Year','year'],
              ['Quantity','quantity'], ...headings.map((h,i) => [h, totals[i]]), ['Date acquired','acquired_text'], ['Date sold','sold_on']];
            cell.innerHTML = `<div class="closed-lots-scroll"><table class="closed-lots"><thead><tr>${columns.map(([h]) => `<th>${h}</th>`).join('')}</tr></thead><tbody>${result.rows.map(lot => `<tr>${columns.map(([,k]) => `<td>${totals.includes(k) ? money(lot[k]) : escape(lot[k] ?? 'N/A')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
            const nav = document.createElement('div'); nav.className = 'closed-pagination';
            const previous = document.createElement('button'); previous.textContent = 'Previous'; previous.disabled = detailPage <= 1;
            const next = document.createElement('button'); next.textContent = 'Next'; next.disabled = detailPage * pageSize >= result.total;
            const label = document.createElement('span'); label.textContent = `${result.total.toLocaleString()} lots · Page ${detailPage} of ${Math.max(1, Math.ceil(result.total / pageSize))}`;
            previous.onclick = () => { detailPage--; loadDetails(); }; next.onclick = () => { detailPage++; loadDetails(); };
            nav.append(previous, label, next); cell.append(nav);
          } catch (error) {
            if (isCurrent() && request === requestNumber && serial === detailRequest) cell.textContent = error.message;
          }
        }
        button.onclick = () => {
          detailRow.hidden = !detailRow.hidden;
          button.setAttribute('aria-expanded', String(!detailRow.hidden));
          button.textContent = `${detailRow.hidden ? '▸' : '▾'} ${summary.account}`;
          if (!detailRow.hidden) loadDetails();
        };
      }
      const footer = document.createElement('tfoot');
      footer.innerHTML = `<tr><th scope="row">Grand total</th>${totals.map(key => {
        const amounts = data.summaries.map(summary => summary[key]).filter(value => value != null);
        const total = amounts.length ? amounts.reduce((sum, value) => sum + Number(value), 0) : null;
        return `<td>${money(total)}</td>`;
      }).join('')}</tr>`;
      table.append(footer);
      $('closed-table').replaceChildren(table);
      $('closedStatus').textContent = data.total ? `${data.total.toLocaleString()} matching lots · ${data.details_available ? 'Expand an account to view lots.' : 'Select a year or security to view individual lots.'}` :
        data.filters.years.length ? 'No records match these filters.' : 'No closed positions imported yet. Import your Fidelity CSV exports to get started.';
      await renderAnalysis(data);
    } catch (error) {
      if (request !== requestNumber || !isCurrent()) return;
      $('closedStatus').className = 'error';
      $('closedStatus').textContent = error.message;
    }
  }
  async function mappingControls() {
    $('mappingStatus').textContent = 'Loading saved accounts…';
    try {
      const response = await fetch('/api/closed-positions/accounts');
      if (!response.ok) throw new Error('Unable to load account matches.');
      const data = await response.json();
      if (!isCurrent()) return;
      $('accountMappings').replaceChildren();
      $('mappingStatus').textContent = data.connected.length ? '' : 'No saved connected accounts. Sync Plaid first to match names from Overview.';
      for (const account of data.imported) {
        const row = document.createElement('div'); row.className = 'closed-account-link';
        const label = document.createElement('label');
        label.textContent = `${account.source_label} → ${account.label} (${account.match})`;
        const select = document.createElement('select');
        select.setAttribute('aria-label', `Match ${account.source_label}`);
        select.add(new Option('Automatic matching', ''));
        for (const target of data.connected) select.add(new Option(`${target.label}${target.mask ? ' (••••' + target.mask + ')' : ''}`, target.id));
        select.value = account.manual_account_id || '';
        if (account.manual_account_id && !data.connected.some(a => a.id === account.manual_account_id)) {
          select.add(new Option('Previously linked account (no longer in snapshot)', account.manual_account_id));
          select.value = account.manual_account_id;
        }
        label.append(select); row.append(label);
        const save = document.createElement('button'); save.textContent = 'Save match'; row.append(save);
        if (account.env_configured) {
          select.disabled = save.disabled = true;
          select.value = account.account_id || '';
          const info = document.createElement('span');
          info.className = 'note';
          info.textContent = account.match === 'env_unresolved'
            ? 'Edit CLOSED_ACCOUNT_MAP: the target name or ID is missing or ambiguous in the saved connected accounts.'
            : 'Managed by CLOSED_ACCOUNT_MAP in .env.';
          row.append(info);
        }
        save.onclick = async () => {
          save.disabled = true;
          try {
            const response = await fetch(`/api/closed-positions/accounts/${encodeURIComponent(account.id)}`, {
              method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({plaid_account_id:select.value || null})
            });
            if (!response.ok) throw new Error('Unable to save this account match. Reload and try again.');
            if (!isCurrent()) return;
            $('account').value = '';
            await load(); await mappingControls();
          } catch (error) { if (isCurrent()) $('mappingStatus').textContent = error.message; }
          finally { save.disabled = false; }
        };
        $('accountMappings').append(row);
      }
    } catch (error) { if (isCurrent()) $('mappingStatus').textContent = error.message; }
  }
  $('matchAccounts').addEventListener('toggle', () => { if ($('matchAccounts').open) mappingControls(); });
  $('filters').addEventListener('submit', event => event.preventDefault());
  $('filters').addEventListener('change', () => { load(); });
  $('filters').addEventListener('reset', event => {
    event.preventDefault();
    for (const id of ['year','account','security']) $(id).value = '';
    load();
  });
  $('reload').addEventListener('click', () => load());
  load();
};
