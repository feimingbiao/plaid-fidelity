"use strict";
const views = [
  "Overview",
  "Positions",
  "Closed positions",
  "Options",
  "Short positions",
  "Concentration",
  "Fidelity history",
  "Daily balances",
  "Risk analysis",
  "Transactions",
  "Diagnostics",
];
const state = {
  view: location.pathname === "/closed-positions" ? "Closed positions" : "Overview",
  currency: "USD",
  overview: null,
  positions: [],
  accounts: [],
  generation: 0,
  historyWindow: "60",
};
const $ = (id) => document.getElementById(id);
const escapeText = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const fmt = (n, d = 2) =>
  n === null || n === undefined
    ? "N/A"
    : Number(n).toLocaleString(undefined, {
        minimumFractionDigits: d,
        maximumFractionDigits: d,
      });
const money = (n, currency = state.currency) => {
  if (n === null || n === undefined) return "N/A";
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency", currency, minimumFractionDigits: 2, maximumFractionDigits: 2,
    }).format(n);
  } catch {
    return `${currency} ${fmt(n)}`;
  }
};
const sameCurrency = (r) => r.currency === state.currency;
const note = (s) => `<p class="note">${escapeText(s)}</p>`;
const empty = (
  title = "No holdings supplied",
  message = "Use Sync Plaid to load data. An empty holdings response does not mean there are no positions.",
) =>
  `<div class="empty"><strong>${escapeText(title)}</strong>${escapeText(message)}</div>`;
let tables = [];
async function api(path, body) {
  const response = await fetch(
    "/api" + path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  const data = await response.json();
  if (!response.ok)
    throw Error(
      typeof data.detail === "string"
        ? data.detail
        : Array.isArray(data.detail)
          ? data.detail.map((error) => error.msg).join("; ")
          : JSON.stringify(data.detail),
    );
  return data;
}
function status(message, error = false) {
  $("status").className = error ? "error" : "success";
  $("status").textContent = message;
}
function table(id, rows, columns, groupBy, overrides = {}) {
  const element = $(id);
  if (!rows.length) {
    element.innerHTML = empty(
      "No rows available",
      "No matching data is present in the saved snapshot.",
    );
    return;
  }
  const options = {
    data: rows,
    layout: "fitDataStretch",
    height: 480,
    pagination: true,
    paginationSize: 25,
    columnDefaults: { headerSort: true, formatter: "plaintext", minWidth: 105 },
    columns,
    ...overrides,
  };
  if (groupBy) {
    options.groupBy = groupBy;
    options.groupHeader = (value, count) =>
      `${escapeText(value)} (${count} positions)`;
  }
  const instance = new Tabulator(element, options);
  tables.push(instance);
  return instance;
}
const col = (title, field, extra = {}) => ({ title, field, ...extra });
const numeric = (title, field, d = 2) =>
  col(title, field, {
    hozAlign: "right",
    sorter: "number",
    formatter: (c) => fmt(c.getValue(), d),
  });
function sumKnownGains(values) {
  const known = values.filter(Number.isFinite);
  return known.length ? known.reduce((sum, value) => sum + value, 0) : values.length ? null : 0;
}
function updatePositionGainTotal(rows) {
  const values = rows.map((r) => r.unrealized_gain);
  $("positionGainTotal").textContent = `Total unrealized gain: ${money(sumKnownGains(values))}`;
}
function positionColumns() {
  return [
    col("Account", "account", { headerFilter: "input", minWidth: 190 }),
    col("Security", "security", { headerFilter: "input", minWidth: 220 }),
    col("Symbol", "symbol", { headerFilter: "input" }),
    numeric("Quantity", "quantity", 4),
    numeric("Price", "price"),
    numeric("Market value", "market_value"),
    numeric("Cost basis", "cost_basis"),
    numeric("Unrealized gain¹", "unrealized_gain"),
    col("Price as of", "price_as_of"),
  ];
}
function drawPositionConcentration(rows) {
  const accounts = new Map();
  for (const row of rows) {
    const key = row.account_id || row.account;
    if (!accounts.has(key)) accounts.set(key, { name: row.account, securities: new Map() });
    if (!Number.isFinite(row.market_value) || row.market_value <= 0) continue;
    const securities = accounts.get(key).securities;
    const securityKey = row.security_id || row.symbol || row.security;
    if (!securities.has(securityKey)) {
      securities.set(securityKey, { label: row.symbol || row.security || "Unknown", value: 0 });
    }
    securities.get(securityKey).value += row.market_value;
  }
  $("positionCharts").innerHTML = [...accounts.values()].map((account, index) =>
    `<div class="panel"><h3>${escapeText(account.name)}</h3><div id="positionChart${index}" class="plot"></div></div>`,
  ).join("") || empty("No account positions", "No long positions are available in this currency.");
  [...accounts.values()].forEach((account, index) => {
    const securities = [...account.securities.values()].sort((a, b) => b.value - a.value);
    plot(`positionChart${index}`, [{
      type: "pie",
      labels: securities.map((s) => escapeText(s.label)),
      values: securities.map((s) => s.value),
      customdata: securities.map((s) => money(s.value)),
      texttemplate: "%{label}<br>%{percent}<br>%{customdata}",
      textposition: "inside",
      hovertemplate: "%{label}<br>Concentration: %{percent}<br>Current value: %{customdata}<extra></extra>",
      sort: false,
      marker: {
        colors: securities.map((_, index) => `hsl(${(index * 137.508) % 360}, 62%, 48%)`),
        line: { color: "#ffffff", width: 1 },
      },
    }], {
      height: 420,
      margin: { t: 15, r: 15, b: 15, l: 15 },
      showlegend: false,
      uniformtext: { minsize: 11, mode: "hide" },
    });
  });
}
function cards(items) {
  return `<div class="cards">${items.map(([label, value, caption]) => `<div class="card"><div class="label">${escapeText(label)}</div><div class="value">${escapeText(value)}</div><div class="caption">${escapeText(caption)}</div></div>`).join("")}</div>`;
}
function capitalGain(row) {
  if (row.is_option) return null;
  if (row.unrealized_capital_gain !== undefined) return row.unrealized_capital_gain;
  // Support a backend started before this field was added.
  const value = row.market_value, basis = row.cost_basis;
  if (!Number.isFinite(value) || !Number.isFinite(basis)) return null;
  if (row.short && (value > 0 || basis > 0)) return null;
  return value - basis;
}
function concentrationSummary(rows) {
  const securities = new Map();
  let gross = 0, cash = 0, missing = 0;
  for (const row of rows) {
    if (row.market_value === null || !Number.isFinite(row.market_value)) {
      missing++;
      continue;
    }
    const value = Math.abs(row.market_value);
    if (!value) continue;
    const key = row.security_id || "Unknown";
    const holding = securities.get(key) || {
      label: row.symbol || row.security || "Unknown security", value: 0,
    };
    holding.value += value;
    securities.set(key, holding);
    gross += value;
    if (row.cash_equivalent) cash += value;
  }
  const ranked = [...securities.values()].sort((a, b) => b.value - a.value);
  const top = (n) => gross ? ranked.slice(0, n).reduce((sum, r) => sum + r.value, 0) / gross * 100 : null;
  const squaredWeights = gross ? ranked.reduce((sum, r) => sum + (r.value / gross) ** 2, 0) : null;
  return { top1: top(1), top3: top(3), top5: top(5), top10: top(10),
    leader: ranked[0]?.label, hhi: squaredWeights === null ? null : squaredWeights * 10000,
    effective: squaredWeights ? 1 / squaredWeights : null,
    count: ranked.length, cash: gross ? cash / gross * 100 : null, gross, missing };
}

function concentrationCards(rows) {
  const s = concentrationSummary(rows);
  const percent = (value) => value === null ? "N/A" : `${fmt(value)}%`;
  return cards([
    ["Top 1 holding", percent(s.top1), s.leader || "No valued holdings"],
    ["Top 5 concentration", percent(s.top5), `Top 3: ${percent(s.top3)} · Top 10: ${percent(s.top10)}`],
    ["HHI score", fmt(s.hhi, 0), "Sum of squared weights · scale up to 10,000"],
    ["Effective holdings", fmt(s.effective, 1), `${s.count} distinct valued securities · 10,000 / HHI`],
    ["Cash allocation", percent(s.cash), `Gross holdings base: ${money(s.gross)} · reported cash equivalents`],
  ]) + note("Summary uses security-level gross weights, including cash equivalents, across supplied accounts in the selected currency. Long and short values do not offset. " +
    (s.missing ? `${s.missing} holdings with missing market values are excluded.` : ""));
}
function plot(id, data, layout = {}) {
  if (!data.length || !data.some((t) => t.x?.length || t.values?.length)) {
    $(id).innerHTML = empty(
      "No chart data",
      "Collect snapshots or holdings to populate this chart.",
    );
    return;
  }
  Plotly.newPlot(
    id,
    data,
    {
      paper_bgcolor: "transparent",
      plot_bgcolor: "transparent",
      font: { family: "Segoe UI, Arial", color: "#65778a", size: 11 },
      margin: { t: 25, r: 25, b: 75, l: 80 },
      colorway: ["#228b22", "#397ec2", "#d5a853", "#825fac", "#79bcb1"],
      ...layout,
    },
    { responsive: true, displaylogo: false },
  );
}
async function load() {
  [state.overview, state.positions, state.accounts] = await Promise.all([
    api("/overview"),
    api("/positions"),
    api("/accounts"),
  ]);
  const currencies = [
    ...new Set([
      "USD",
      ...state.overview.totals.map((r) => r.currency),
      ...state.positions.map((r) => r.currency),
    ]),
  ].sort();
  if (!currencies.length) currencies.push("USD");
  if (!currencies.includes(state.currency)) state.currency = currencies[0];
  $("currency").replaceChildren(
    ...currencies.map((cur) => {
      let o = document.createElement("option");
      o.value = cur;
      o.textContent = cur;
      o.selected = cur === state.currency;
      return o;
    }),
  );
  $("asof").textContent = state.overview.captured_at
    ? `Saved ${new Date(state.overview.captured_at).toLocaleString()} · ${state.overview.accounts_count} accounts · ${state.overview.positions_count} positions · data may predate capture`
    : "No saved snapshot. Use Sync Plaid to begin.";
  $("warnings").innerHTML = state.overview.warnings
    .map((w) => `<div class="warning">${escapeText(w)}</div>`)
    .join("");
  await render();
}
async function render() {
  const generation = ++state.generation;
  tables.forEach((t) => t.destroy());
  tables = [];
  document.querySelectorAll(".js-plotly-plot").forEach((p) => Plotly.purge(p));
  $("title").textContent = state.view;
  document.querySelectorAll("nav button").forEach((b) => {
    b.classList.toggle("active", b.textContent === state.view);
    b.setAttribute(
      "aria-current",
      b.textContent === state.view ? "page" : "false",
    );
  });
  const root = $("content");
  root.innerHTML = "";
  const rows = state.positions.filter(sameCurrency);
  const total = (state.overview?.totals || []).find(sameCurrency) || {};
  const closed = state.view === "Closed positions";
  $("currency").closest(".actions").style.display = closed ? "none" : "";
  $("warnings").hidden = closed;
  document.querySelector("main > footer").textContent = closed
    ? "Closed positions reflect imported Fidelity CSV exports. Missing values are N/A. No live quotes or trades are requested."
    : "Values reflect the latest data supplied by Plaid, not live quotes. No trades are placed. Amounts are never combined across currencies.";
  $("asof").textContent = closed ? "Imported Fidelity account/year exports" : state.overview?.captured_at
    ? `Saved ${new Date(state.overview.captured_at).toLocaleString()} · ${state.overview.accounts_count} accounts · ${state.overview.positions_count} positions · data may predate capture`
    : "No saved snapshot. Use Sync Plaid to begin.";
  if (closed) {
    window.mountClosedPositions(root, () => generation === state.generation, instance => tables.push(instance));
  } else if (state.view === "Overview") {
    const gains = rows.filter((row) => !row.is_option).map(capitalGain);
    const knownGains = gains.filter((gain) => gain !== null);
    const capitalGainTotal = knownGains.length ? knownGains.reduce((sum, gain) => sum + gain, 0) : null;
    const excludedGains = gains.length - knownGains.length;
    root.innerHTML =
      cards([
        [
          "Reported net balance",
          money(total.net_reported_balance),
          "Known assets less known liabilities; may be partial",
        ],
        [
          "Known holdings value",
          money(total.holdings_value),
          "Signed position values supplied by Plaid",
        ],
        [
          "Unrealized capital gain/loss",
          money(capitalGainTotal),
          `Long and short positions; excludes options · ${excludedGains} positions with unavailable gain`,
        ],
        [
          "Cash-equivalent holdings",
          money(total.cash_equivalents),
          "Reported cash-equivalent securities only",
        ],
      ]) +
      note(
        "Daily trading P/L: unavailable. Balance changes include deposits, withdrawals, and other cash flows.",
      ) +
      '<div class="grid"><div class="panel"><h2>Account balances</h2><div id="accountChart" class="plot"></div></div><div class="panel"><h2>Largest security exposures</h2><p class="note">Absolute market value, not delta-adjusted exposure</p><div id="allocationChart" class="plot"></div></div></div><div class="panel"><h2>Unrealized gains / losses over 10K</h2><p class="note">Aggregated by security across accounts in the selected currency. Includes long and short positions; excludes options. Securities with any missing basis or unsupported short-value signs are excluded. This is unrealized gain/loss, not daily P/L.</p><div id="gainLossChart" class="plot"></div></div><div class="panel"><h2>Connected accounts</h2><div id="accountsTable"></div></div>';
    const securityGains = new Map();
    for (const row of rows) {
      if (row.is_option) continue;
      const key = row.security_id || row.symbol || row.security;
      if (!securityGains.has(key)) {
        securityGains.set(key, {
          label: row.symbol || row.security,
          security: row.security,
          gain: 0,
          complete: true,
        });
      }
      const entry = securityGains.get(key);
      const gain = capitalGain(row);
      if (gain === null) entry.complete = false;
      else entry.gain += gain;
    }
    const gainLoss = [...securityGains.values()]
      .filter((entry) => entry.complete && Math.abs(entry.gain) > 10000)
      .sort((a, b) => b.gain - a.gain);
    if (!gainLoss.length) {
      $("gainLossChart").innerHTML = empty(
        "No qualifying securities",
        "No securities with complete gain/loss data exceed +10K or fall below −10K in this currency.",
      );
    } else {
      plot("gainLossChart", [{
        type: "bar",
        x: gainLoss.map((entry) => entry.label),
        y: gainLoss.map((entry) => entry.gain),
        customdata: gainLoss.map((entry) => escapeText(entry.security)),
        marker: {
          color: gainLoss.map((entry) => entry.gain > 0 ? "#228b22" : "#c04444"),
        },
        hovertemplate: `%{customdata}<br>Unrealized gain/loss: ${state.currency === "USD" ? "$" : escapeText(state.currency) + " "}%{y:,.2f}<extra></extra>`,
      }], {
        xaxis: { type: "category", categoryorder: "array", categoryarray: gainLoss.map((entry) => entry.label) },
        yaxis: { title: { text: `Unrealized gain / loss (${state.currency})` }, zeroline: true, zerolinecolor: "#65778a", zerolinewidth: 1 },
      });
    }
    const accounts = state.accounts
      .filter(
        (a) =>
          (a.balances.iso_currency_code ||
            a.balances.unofficial_currency_code ||
            "UNKNOWN") === state.currency,
      )
      .map((a) => ({
        name: a.name,
        type: a.type,
        subtype: a.subtype,
        balance: a.balances.current,
      }));
    const known = accounts.filter((a) => a.balance != null);
    plot(
      "accountChart",
      [
        {
          type: "bar",
          x: known.map((a) => a.name),
          y: known.map((a) => a.balance),
          marker: { color: "#825fac" },
        },
      ],
      { yaxis: { title: { text: state.currency } } },
    );
    table("accountsTable", accounts, [
      col("Account", "name", { minWidth: 270 }),
      col("Type", "type"),
      col("Subtype", "subtype"),
      numeric("Reported balance", "balance"),
    ]);
    const allocation = await api("/concentration");
    if (generation !== state.generation) return;
    const chosen = allocation.filter(sameCurrency).slice(0, 10);
    plot("allocationChart", [
      {
        type: "bar",
        x: chosen.map((r) => r.label),
        y: chosen.map((r) => r.gross_value),
        marker: { color: "#397ec2" },
      },
    ]);
  } else if (state.view === "Positions" || state.view === "Short positions") {
    const shorts = state.view === "Short positions";
    const selected = rows.filter(
      (r) => !r.is_option && r.type !== "derivative" && r.short === shorts,
    );
    root.innerHTML =
      note(
        shorts
          ? "Short stock and fund holdings only; options and other derivatives are excluded. Profit is unavailable without verified opening proceeds."
          : "Long holdings, including stocks, ETFs, funds and cash equivalents, grouped by account. Options and other derivatives are excluded; short holdings appear under Short positions.",
      ) +
      note(
        "¹ Unrealized gain = reported value − cost basis for non-short positions with both fields available. N/A is not zero. Totals sum available gains in the filtered rows across all pages; unavailable gains are excluded.",
      ) +
      `<div class="panel"><div class="toolbar"><label>View <select id="positionMode"><option value="account">By account</option><option value="consolidated">Consolidated securities</option></select></label>${shorts ? "" : '<label><input type="checkbox" id="losingOnly"> Losing positions only</label>'}<span id="positionCount" class="muted"></span></div><div id="positionsTable"></div>${shorts ? "" : '<p><strong id="positionGainTotal" aria-live="polite"></strong></p>'}</div>` +
      (shorts ? "" : '<h2>Concentration by account</h2><p class="note">All long positions in the selected currency, independent of table filters. Percentages use positive current market values; missing, zero and negative values are excluded. Options and derivatives are excluded. Hover for symbol, percentage and current value.</p><div id="positionCharts" class="grid"></div>');
    const draw = () => {
      tables.forEach((t) => t.destroy());
      tables = [];
      const filterLosses = (data) => $("losingOnly")?.checked
        ? data.filter((r) => Number.isFinite(r.unrealized_gain) && r.unrealized_gain < 0)
        : data;
      if ($("positionMode").value === "account") {
        const visible = filterLosses(selected);
        $("positionCount").textContent = `${visible.length} of ${selected.length} account positions in this currency`;
        const columns = positionColumns();
        if (!shorts) {
          columns.find((c) => c.field === "account").bottomCalc = () => "Account subtotal¹";
          Object.assign(columns.find((c) => c.field === "unrealized_gain"), {
            bottomCalc: sumKnownGains,
            bottomCalcFormatter: (cell) => money(cell.getValue()),
          });
          updatePositionGainTotal(visible);
        }
        const positionsTable = table("positionsTable", visible, columns, "account", {
          columnCalcs: "group",
        });
        if (!shorts && positionsTable) positionsTable.on("dataFiltered", (_filters, filtered) =>
          updatePositionGainTotal(filtered.map((row) => row.getData())),
        );
        return;
      }
      const grouped = new Map();
      selected.forEach((r) => {
        const key = r.security_id || r.security;
        let g = grouped.get(key);
        if (!g) {
          g = {
            security: r.security,
            symbol: r.symbol,
            quantity: 0,
            market_value: 0,
            cost_basis: 0,
            unrealized_gain: 0,
            currency: r.currency,
            accounts: new Set(),
          };
          grouped.set(key, g);
        }
        g.accounts.add(r.account);
        ["quantity", "market_value", "cost_basis", "unrealized_gain"].forEach(
          (k) => {
            g[k] = g[k] === null || r[k] === null ? null : g[k] + r[k];
          },
        );
      });
      const visible = filterLosses([...grouped.values()]);
      if (!shorts) updatePositionGainTotal(visible);
      $("positionCount").textContent = `${visible.length} of ${grouped.size} consolidated securities in this currency`;
      table(
        "positionsTable",
        visible.map((r) => ({ ...r, accounts: r.accounts.size })),
        [
          col("Security", "security", { minWidth: 240 }),
          col("Symbol", "symbol"),
          numeric("Net quantity", "quantity", 4),
          numeric("Market value", "market_value"),
          numeric("Cost basis", "cost_basis"),
          numeric("Unrealized gain¹", "unrealized_gain"),
          numeric("Accounts", "accounts", 0),
        ],
      );
    };
    $("positionMode").onchange = draw;
    if (!shorts) $("losingOnly").onchange = draw;
    draw();
    if (!shorts) drawPositionConcentration(selected);
  } else if (state.view === "Options") {
    const data = await api("/options");
    if (generation !== state.generation) return;
    const opts = data.positions.filter(sameCurrency);
    root.innerHTML =
      note(data.assumption) +
      '<div class="panel"><h2>Expiration calendar</h2><p class="note">Each segment represents one account/contract position, regardless of quantity. Hover over a segment for contract details.</p><div id="expiryChart" class="plot"></div></div><div class="panel"><h2>Option contracts</h2><div class="toolbar"><label>Table filter <select id="optionFilter"><option value="all">All options</option><option value="short-put">Short puts</option><option value="short-call">Short calls</option></select></label><button id="clearOptionFilters">Clear table filters</button><span id="optionCount" class="muted"></span></div><p class="note">Negative quantities are short contracts. All contracts supplied in the snapshot are shown, including any past their expiration date. Use the column search fields to find an account or contract.</p><div id="optionsTable"></div></div>';
    const dates = [...new Set(opts.map((o) => o.expiration || "Unknown expiration"))].sort();
    plot(
      "expiryChart",
      opts.map((o, index) => ({
        type: "bar",
        name: o.security,
        x: [o.expiration || "Unknown expiration"],
        y: [1],
        marker: {
          color: `hsl(${(index * 137.508) % 360}, 62%, 48%)`,
          line: { color: "#ffffff", width: 1 },
        },
        hovertemplate: [
          `<b>${escapeText(o.security)}</b>`,
          `Account: ${escapeText(o.account)}`,
          `Symbol: ${escapeText(o.symbol || "N/A")}`,
          `Position: ${o.short ? "Short" : o.quantity == null ? "Unknown" : "Long"} ${escapeText(o.option_type || "option")}`,
          `Underlying: ${escapeText(o.underlying || "N/A")}`,
          `Expiration: ${escapeText(o.expiration || "N/A")}`,
          `Strike: ${escapeText(money(o.strike, o.currency))}`,
          `Quantity: ${fmt(o.quantity, 0)} contracts`,
          `Price: ${escapeText(money(o.price, o.currency))}`,
          `Market value: ${escapeText(money(o.market_value, o.currency))}`,
          `Cost basis: ${escapeText(money(o.cost_basis, o.currency))}`,
        ].join("<br>") + "<extra></extra>",
      })),
      {
        barmode: "stack",
        showlegend: false,
        hovermode: "closest",
        hoverlabel: { namelength: -1 },
        xaxis: {
          type: "category",
          categoryorder: "array",
          categoryarray: dates,
          title: { text: "Expiration date" },
        },
        yaxis: { title: { text: "Account/contract positions" }, dtick: 1 },
      },
    );
    const optionTable = table("optionsTable", opts, [
      col("Account", "account", { minWidth: 170, headerFilter: "input" }),
      col("Contract", "security", { minWidth: 230, headerFilter: "input" }),
      col("Underlying", "underlying", { headerFilter: "input" }),
      col("Type", "option_type", {
        headerFilter: (_cell, _onRendered, success) => {
          const select = document.createElement("select");
          select.setAttribute("aria-label", "Filter option type");
          select.style.width = "100%";
          select.style.margin = "0";
          const placeholder = document.createElement("option");
          placeholder.value = "";
          placeholder.textContent = "Type…";
          placeholder.hidden = true;
          select.append(placeholder);
          for (const type of ["put", "call"]) {
            const option = document.createElement("option");
            option.value = type;
            option.textContent = type;
            select.append(option);
          }
          select.addEventListener("change", () => success(select.value));
          return select;
        },
        headerFilterFunc: "=",
      }),
      col("Expiration", "expiration"),
      numeric("Strike", "strike"),
      numeric("Quantity", "quantity"),
      numeric("Market value", "market_value"),
      numeric(
        "Illustrative assignment notional",
        "illustrative_assignment_notional",
      ),
      col("Symbol", "symbol", { headerFilter: "input" }),
    ], undefined, {
      paginationSize: 50,
      paginationSizeSelector: [25, 50, 100, true],
      paginationCounter: "rows",
    });
    $("optionCount").textContent = `${opts.length} contracts in this currency`;
    $("clearOptionFilters").onclick = () => {
      if (!optionTable) return;
      optionTable.clearHeaderFilter();
      optionTable.clearFilter();
      $("optionFilter").value = "all";
    };
    $("optionFilter").onchange = () => {
      if (!optionTable) return;
      const selected = $("optionFilter").value;
      if (selected === "all") optionTable.clearFilter();
      else optionTable.setFilter((row) =>
        row.short && row.option_type === (selected === "short-put" ? "put" : "call"),
      );
    };
  } else if (state.view === "Concentration") {
    root.innerHTML =
      concentrationCards(rows) +
      note(
        "Weights use absolute reported market values within each currency. Options are valued at their reported premium value, not underlying or delta exposure. Unknown sectors remain Unknown.",
      ) +
      '<div class="panel"><div class="toolbar"><label>Group by <select id="group"><option value="security">Security</option><option value="sector">Sector</option><option value="account">Account</option></select></label></div><div id="concentrationChart" class="plot"></div><div id="concentrationTable"></div></div>';
    let requestNumber = 0;
    const draw = async () => {
      const request = ++requestNumber;
      const data = (
        await api("/concentration?group_by=" + $("group").value)
      ).filter(sameCurrency);
      if (generation !== state.generation || request !== requestNumber) return;
      tables.forEach((t) => t.destroy());
      tables = [];
      plot(
        "concentrationChart",
        [
          {
            type: "pie",
            labels: data.map((r) => r.label),
            values: data.map((r) => r.gross_value),
            sort: false,
            text: data.map((r) =>
              r.gross_weight_pct > 2 ? escapeText(r.label) : "",
            ),
            textinfo: "text+percent",
            textposition: "inside",
            hovertemplate:
              "%{label}<br>Gross market value: %{value:,.2f}<br>Weight: %{percent}<extra></extra>",
            marker: {
              colors: data.map((_, index) =>
                `hsl(${(index * 137.508) % 360}, 62%, 48%)`,
              ),
              line: { color: "#ffffff", width: 1 },
            },
          },
        ],
        {
          height: 540,
          margin: { t: 20, r: 20, b: 20, l: 20 },
          uniformtext: { minsize: 11, mode: "hide" },
          legend: { font: { size: 11 } },
        },
      );
      table("concentrationTable", data, [
        col("Group", "label", { minWidth: 220 }),
        numeric("Net market value", "net_value"),
        numeric("Gross market value", "gross_value"),
        numeric("Gross weight %", "gross_weight_pct"),
      ]);
    };
    $("group").onchange = () => draw().catch((e) => status(e.message, true));
    await draw();
  } else if (state.view === "Fidelity history") {
    const data = await api("/performance");
    if (generation !== state.generation) return;
    if (data.historical) {
      renderHistoricalPerformance(root, data.historical);
    } else {
      root.innerHTML =
        '<div class="panel"><h2>No Fidelity history imported</h2>' +
        '<p>To see performance history, open the Performance tab in Fidelity, select All Accounts and the full available history, then export the Balance change details at Monthly frequency as <code>Balance_change_detail.csv</code>.</p>' +
        '<p>On the machine running this dashboard, run this command from the project directory using the same database configuration as the server:</p>' +
        '<pre><code>python scripts/import_balance_history.py /path/to/Balance_change_detail.csv</code></pre>' +
        '<p>Replace the path with your downloaded CSV location, then reopen Fidelity history. Each import replaces the saved historical window, so use the complete export.</p></div>';
    }
  } else if (state.view === "Daily balances") {
    const data = await api("/performance");
    if (generation !== state.generation) return;
    const history = data.history.filter(sameCurrency);
    root.innerHTML =
      note(data.note) +
      '<div class="panel"><h2>Observed portfolio balance</h2><div id="historyChart" class="plot"></div></div><div class="panel"><h2>Balance drawdown from observed peak</h2><div id="drawdownChart" class="plot"></div></div><div class="panel"><div id="historyTable"></div></div>';
    plot("historyChart", [
      {
        type: "scatter",
        mode: "lines+markers",
        x: history.map((r) => r.date),
        y: history.map((r) => r.net_reported_balance),
        line: { color: "#228b22" },
      },
    ]);
    plot(
      "drawdownChart",
      [
        {
          type: "scatter",
          mode: "lines+markers",
          fill: "tozeroy",
          x: history.map((r) => r.date),
          y: history.map((r) => r.balance_drawdown_pct),
          line: { color: "#b64542" },
        },
      ],
      { yaxis: { title: { text: "Drawdown %" } } },
    );
    table("historyTable", history, [
      col("Date (UTC)", "date"),
      numeric("Reported net balance", "net_reported_balance"),
      numeric("Change since previous day", "change_since_previous_day"),
      numeric("Balance drawdown %", "balance_drawdown_pct"),
      col("Coverage changed", "coverage_changed"),
      numeric("Missing balances", "missing_balances", 0),
    ]);
  } else if (state.view === "Risk analysis") {
    root.innerHTML =
      '<div class="panel"><h2>Illustrative price-shock scenario</h2>' +
      note(
        "Apply independent one-step price changes. This is a sensitivity exercise, not a probability model or a forecast. The UVIX/UVXY input changes those product prices directly; it does not model VIX or daily leverage.",
      ) +
      '<div class="scenario-grid"><label>Other modeled assets<div id="marketValue" class="range-value">−20%</div><input aria-label="Market price shock" id="market" type="range" min="-100" max="100" value="-20"></label><label>UVIX / UVXY price change<div id="volValue" class="range-value">+100%</div><input aria-label="Volatility product price shock" id="vol" type="range" min="-100" max="500" value="100"></label></div><button id="runScenario" class="primary">Calculate scenario</button></div><div id="scenarioResult"></div>';
    ["market", "vol"].forEach(
      (id) =>
        ($(id).oninput = () =>
          ($(id === "market" ? "marketValue" : "volValue").textContent =
            `${$(id).value}%`)),
    );
    $("runScenario").onclick = async () => {
      try {
        const data = await api("/scenario", {
          market_shock: Number($("market").value) / 100,
          volatility_shock: Number($("vol").value) / 100,
        });
        if (generation !== state.generation) return;
        const r = data.results.find(sameCurrency);
        $("scenarioResult").innerHTML =
          note(data.assumptions) +
          (r
            ? cards([
                [
                  "Estimated value change",
                  money(r.estimated_change),
                  "Only modeled positions",
                ],
                [
                  "Modeled gross value",
                  money(r.modeled_gross_value),
                  "Absolute market value",
                ],
                [
                  "Modeled positions",
                  r.modeled_positions,
                  "Linear price sensitivity",
                ],
                [
                  "Excluded positions",
                  r.excluded_positions,
                  "Options, missing inputs, or ambiguous shorts",
                ],
              ])
            : empty());
      } catch (e) {
        status(e.message, true);
      }
    };
  } else if (state.view === "Transactions") {
    const data = await api("/transactions");
    if (generation !== state.generation) return;
    root.innerHTML =
      note(data.note) +
      '<div class="panel"><div class="toolbar"><label>From <input id="startDate" type="date"></label><label>Through <input id="endDate" type="date"></label><button id="syncTransactions">Fetch transactions</button></div><p class="note" id="transactionRange"></p><div id="transactionsTable"></div></div>';
    // Older backends lack limits; use local calendar dates until restarted.
    const localDate = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
    const today = new Date(), start = new Date(), earliest = new Date();
    start.setDate(start.getDate() - 30);
    earliest.setDate(earliest.getDate() - 730);
    const maxDate = data.max_date || localDate(today);
    const minDate = data.min_date || localDate(earliest);
    for (const id of ["startDate", "endDate"]) {
      $(id).min = minDate;
      $(id).max = maxDate;
      $(id).required = true;
    }
    $("startDate").value = data.start_date || data.default_start_date || localDate(start);
    $("endDate").value = data.end_date || maxDate;
    $("transactionRange").textContent = data.captured_at
      ? `Range ${data.start_date} to ${data.end_date} · fetched ${new Date(data.captured_at).toLocaleString()}`
      : "No transactions fetched yet.";
    const transactionTable = table(
      "transactionsTable",
      data.transactions.filter(
        (t) =>
          (t.iso_currency_code || t.unofficial_currency_code || "UNKNOWN") ===
          state.currency,
      ),
      [
        col("Date", "date"),
        col("Account", "account", { minWidth: 180 }),
        col("Description", "name", { width: 320, minWidth: 200, formatter: "textarea", variableHeight: true, cssClass: "transaction-description", bottomCalc: () => "Grand total" }),
        col("Symbol", "symbol"),
        col("Type", "type"),
        col("Subtype", "subtype", { headerFilter: "list", headerFilterParams: { valuesLookup: true, clearable: true }, headerFilterFunc: "=" }),
        numeric("Quantity", "quantity", 4),
        numeric("Price", "price"),
        { ...numeric("Amount", "amount"), bottomCalc: sumKnownGains, bottomCalcFormatter: cell => money(cell.getValue()) },
        numeric("Fees", "fees"),
      ],
      undefined,
      // Each page has only 25 rows; basic rendering keeps wrapped row heights stable.
      { renderVertical: "basic" },
    );
    transactionTable?.on("dataFiltering", filters => {
      $("transactionsTable").classList.toggle("show-amount-total", filters.some(filter => filter.field === "subtype" && filter.value !== ""));
    });
    $("syncTransactions").onclick = async () => {
      if (!$("startDate").reportValidity() || !$("endDate").reportValidity()) return;
      if ($("startDate").value > $("endDate").value) {
        status("Choose a start date on or before the end date.", true);
        return;
      }
      const button = $("syncTransactions");
      button.disabled = true;
      try {
        const result = await api("/transactions/sync", {
          start_date: $("startDate").value,
          end_date: $("endDate").value,
        });
        status(`Fetched ${result.count} transactions.`);
        await render();
      } catch (e) {
        status(e.message, true);
      } finally {
        button.disabled = false;
      }
    };
  } else {
    const data = await api("/diagnostics");
    if (generation !== state.generation) return;
    root.innerHTML =
      '<div class="panel"><h2>Latest snapshot diagnostics</h2>' +
      note(
        "HTTP success does not guarantee complete holdings. Use request IDs below when contacting Plaid support. Credentials are never returned to this page.",
      ) +
      '<pre id="diagnosticJson"></pre></div>';
    $("diagnosticJson").textContent = JSON.stringify(data, null, 2);
  }
}
views.forEach((view) => {
  const button = document.createElement("button");
  button.textContent = view;
  button.onclick = () => {
    state.view = view;
    history.replaceState(null, "", view === "Closed positions" ? "/closed-positions" : "/");
    (view !== "Closed positions" && !state.overview ? load() : render()).catch((e) => status(e.message, true));
  };
  $("nav").append(button);
});
$("currency").onchange = () => {
  state.currency = $("currency").value;
  render().catch((e) => status(e.message, true));
};
async function fetchSnapshot(refresh = false) {
  const button = $(refresh ? "refresh" : "sync");
  $("sync").disabled = true;
  $("refresh").disabled = true;
  button.querySelector(".action-label").textContent = refresh ? "Refreshing…" : "Syncing…";
  status(refresh ? "Refreshing Fidelity data through Plaid. This may take a minute…" : "Fetching data from Plaid…");
  try {
    await api(refresh ? "/refresh" : "/sync", {});
    await load();
    status("Snapshot saved locally. Review data coverage below.");
  } catch (e) {
    status(e.message, true);
  } finally {
    $("sync").disabled = false;
    $("refresh").disabled = false;
    $("sync").querySelector(".action-label").textContent = "Sync Plaid";
    $("refresh").querySelector(".action-label").textContent = "Refresh from Fidelity";
  }
}
$("sync").onclick = () => fetchSnapshot();
$("refresh").onclick = () => fetchSnapshot(true);
(state.view === "Closed positions" ? render() : load()).catch((e) => status(e.message, true));


function selectHistoryWindow(history, value) {
  const latestYear = history.monthly.at(-1).month.slice(0, 4);
  const selected = value === "all" ? history.monthly : value === "ytd"
    ? history.monthly.filter(row => row.month.slice(0, 4) === latestYear)
    : history.monthly.slice(-Number(value));
  let capital = selected[0].beginning_balance;
  let income = 0;
  const monthly = selected.map(row => {
    capital += row.net_flow;
    income += row.net_income;
    return { ...row, balance_without_trade: capital,
      total_gain: row.ending_balance - capital, total_income: income };
  });
  const years = new Map();
  for (const row of monthly) {
    const year = row.month.slice(0, 4);
    if (!years.has(year)) years.set(year, []);
    years.get(year).push(row);
  }
  const annual = [...years].map(([year, rows]) => ({
    year,
    gain: rows.reduce((sum, row) => sum + row.gain, 0),
    estimated_return_pct: rows.some(row => row.estimated_return_pct == null) ? null :
      (rows.reduce((factor, row) => factor * (1 + row.estimated_return_pct / 100), 1) - 1) * 100,
    partial: rows.length !== 12 || rows.some(row => row.partial),
  }));
  return { ...history, monthly, annual, start_date: `${monthly[0].month}-01`,
    warnings: history.warnings.filter(warning => selected.some(row => warning.startsWith(`${row.month}:`))) };
}

function renderHistoricalPerformance(root, history) {
  if (state.currency !== history.currency) {
    root.innerHTML = empty("History is available in USD", "Select USD to view the imported All Accounts balance history.");
    return;
  }
  const fullHistory = history;
  history = selectHistoryWindow(history, state.historyWindow);
  const months = history.monthly;
  const last = months[months.length - 1];
  const panel = (id, title, cls = "") => `<section class="panel ${cls}"><h2>${title}</h2><div id="${id}" class="plot"></div></section>`;
  root.innerHTML =
    `<p class="note">${escapeText(history.source)} · ${escapeText(history.scope)} · ${escapeText(history.start_date)} – ${escapeText(history.end_date)} · ${months.length} monthly observations</p>` +
    cards([
      ["Beginning balance", money(months[0].beginning_balance), `At start of ${history.start_date}`],
      ["Ending balance", money(last.ending_balance), `As of ${history.end_date}`],
      ["Total gain / loss", money(last.total_gain), "Since the start of the selected window"],
      ["Net contributed capital", money(last.balance_without_trade), "Window opening balance plus net deposits"],
      ["Dividends + net interest", money(last.total_income), "Selected window income, including signed interest"],
      ["Withdrawals", money(-months.reduce((sum, row) => sum + row.withdrawals, 0)), "Total withdrawn during the selected window"],
      ["Paid interest", money(months.reduce((sum, row) => sum + Math.max(0, -row.interest), 0)), "Sum of monthly interest charges in the selected window"],
    ]) +
    `<div class="toolbar"><label>Time window <select id="historyWindow"><option value="ytd">YTD</option><option value="12">Last 1 year</option>${Array.from({length: 8}, (_, i) => `<option value="${(i + 3) * 12}">Last ${i + 3} years</option>`).join("")}<option value="all">All history</option></select></label><span class="muted">Applies to all cards, charts, and monthly data. Windows end at the latest imported month; YTD starts in January of that year. Click a legend to toggle a series.</span></div>` +
    '<div class="performance-top">' +
    panel("growthChart", "Growth Over Time ($)", "performance-growth") +
    panel("annualGainChart", "Annual Gain/Loss ($)") +
    panel("incomeChart", "Monthly Dividends and Net Interest ($)") + '</div>' +
    '<div class="performance-bottom">' +
    panel("monthlyGainChart", "Monthly Gain/Loss ($)") +
    panel("annualReturnChart", "Estimated Annual Investment Return (%)") + '</div>' +
    note(history.note) +
    '<details class="panel"><summary>Source reconciliation and monthly data</summary>' +
    history.warnings.map(w => `<p class="note">${escapeText(w)}</p>`).join("") +
    '<p class="note">Partial periods are marked *. The export does not identify short borrowing fees separately; signed interest is included as provided.</p><div id="importedHistoryTable"></div></details>';
  const axis = { gridcolor: "#e5eaf3", zerolinecolor: "#8a929d", tickformat: "~s", automargin: true };
  const layout = {
    margin: { t: 55, r: 20, b: 45, l: 65 },
    xaxis: { showgrid: false, automargin: true }, yaxis: axis,
    legend: { orientation: "h", x: 1, xanchor: "right", y: 1.14 },
    hovermode: "x unified",
    hoverlabel: {
      bgcolor: "#ffffff",
      bordercolor: "#65778a",
      font: { color: "#162536", size: 13 },
    },
  };
  plot("growthChart", [
    ["Ending Balance", "ending_balance", "#50afd1"],
    ["Total Gain", "total_gain", "#555b8b"],
    ["Balance Without Trade", "balance_without_trade", "#77cf9c"],
    ["Total Dividends + Net Interest", "total_income", "#fa8950"],
  ].map(([name, field, color]) => ({
    type: "scatter", mode: "lines", name,
    x: months.map(r => r.date), y: months.map(r => r[field]),
    line: { color, width: 3 },
    hovertemplate: "%{y:$,.2f}<extra>%{fullData.name}</extra>",
  })), {
    ...layout,
    height: 700,
    legend: { ...layout.legend, font: { size: 14, color: "#162536" } },
    yaxis: {
      ...axis,
      showgrid: true,
      gridcolor: "#dfe6f2",
      gridwidth: 1,
      nticks: 10,
      ticks: "outside",
      ticklen: 5,
      tickcolor: "#8a929d",
      minor: {
        showgrid: true,
        gridcolor: "#f0f3fa",
        gridwidth: 1,
        nticks: 5,
        ticks: "outside",
        ticklen: 3,
        tickcolor: "#8a929d",
      },
    },
  });
  const annualLabels = history.annual.map(r => r.year + (r.partial ? "*" : ""));
  const barColors = {
    annualGainChart: "#397ec2",
    monthlyGainChart: "#f28c38",
    annualReturnChart: "#825fac",
    incomeChart: "#50a6c2",
  };
  function bars(id, rows, key, name, annual = false, percent = false) {
    const labels = annual ? annualLabels : rows.map(r => r.month + (r.partial ? "*" : ""));
    plot(id, [{
      type: "bar", name, x: labels, y: rows.map(r => r[key]),
      marker: {
        color: rows.map(r => r[key] < 0 ? "rgb(255, 0, 0)" : barColors[id]),
      },
      texttemplate: annual ? (percent ? "%{y:.1f}" : "%{y:.3~s}") : undefined,
      textposition: "outside",
      textfont: { size: annual ? 14 : 11, color: "#162536" },
      textangle: annual ? -60 : "auto",
      cliponaxis: false,
      customdata: rows.map(r => percent ? `${fmt(r[key])}%` : money(r[key])),
      hovertemplate: `%{x}<br>${name}: %{customdata}<extra></extra>`,
    }], {
      ...layout, height: annual && percent ? 400 : annual ? 300 : id === "monthlyGainChart" ? 400 : 300,
      showlegend: false,
      uniformtext: annual ? { minsize: 14, mode: "show" } : undefined,
      xaxis: { type: "category", nticks: annual ? 8 : 6, showgrid: false, automargin: true },
      yaxis: { ...axis, ticksuffix: percent ? "%" : "" },
    });
  }
  bars("annualGainChart", history.annual, "gain", "Gain/Loss", true);
  bars("annualReturnChart", history.annual, "estimated_return_pct", "Estimated return", true, true);
  bars("incomeChart", months, "net_income", "Dividends + net interest");
  bars("monthlyGainChart", months, "gain", "Gain/Loss");
  $("historyWindow").value = state.historyWindow;
  $("historyWindow").onchange = () => {
    state.historyWindow = $("historyWindow").value;
    tables.forEach(t => t.destroy());
    tables = [];
    root.querySelectorAll(".js-plotly-plot").forEach(p => Plotly.purge(p));
    renderHistoricalPerformance(root, fullHistory);
  };
  const details = root.querySelector("details");
  details.addEventListener("toggle", () => {
    if (details.open && !$("importedHistoryTable").classList.contains("tabulator")) {
      table("importedHistoryTable", [...months].reverse(), [
        col("Month", "month"), col("As of", "date"), col("Partial", "partial"),
        numeric("Beginning balance", "beginning_balance"), numeric("Ending balance", "ending_balance"),
        numeric("Net deposits", "net_flow"), numeric("Market change", "market_change"),
        numeric("Dividends", "dividends"), numeric("Interest", "interest"),
        numeric("Gain/loss", "gain"), numeric("Reconciliation", "reconciliation"),
      ]);
    }
  });
}
