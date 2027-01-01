# Local Fidelity portfolio dashboard

This project is a local personal-finance dashboard for retrieving and reviewing Fidelity portfolio data. It can report connected accounts, balances, investment holdings, options, short positions, concentration, transactions and historical portfolio snapshots. The dashboard stores snapshots in Oracle and uses a FastAPI backend plus HTML/JavaScript frontend to display them. A separate stdio MCP server lets tools such as AnythingLLM read the same local portfolio data.

The project uses Plaid as a secure data-access intermediary for Fidelity. Plaid Link lets you authorize the specific Fidelity accounts and data that the app should read, and Plaid provides an access token for subsequent API requests. There is no publicly documented Fidelity consumer API that lets this project log in with or scrape account credentials. Directly calling a Fidelity website or mobile app API is not supported by a stable integration interface and can expose credentials or violate Fidelity's terms. Instead, this app obtains read-only portfolio data through Plaid's Investments API and does not place trades or change account settings.

Existing `fidelity_test.py` and `connect_plaid.py` remain usable. `fidelity_test.py` is a read-only command-line check for accounts and positions; `connect_plaid.py` authorizes Fidelity and saves the Plaid access token.

## Getting Plaid credentials

1. Create or sign in to a [Plaid account](https://dashboard.plaid.com/) and open the Dashboard.
2. In your Team or application settings, select the environment you will use:
   - Use **Sandbox** while testing; it provides test institutions and credentials.
   - Use **Production** to connect real Fidelity accounts. Production access requires Plaid approval and is subject to Plaid's requirements.
3. Copy the environment's **client ID** and **secret** into `.env`:

   ```dotenv
   PLAID_CLIENT_ID=your-client-id
   PLAID_SECRET=your-secret
   ```

4. Add the Fidelity access token by running:

   ```bash
   python connect_plaid.py
   ```

5. Open the printed local URL, select **Fidelity** in Plaid Link, and complete authorization. `connect_plaid.py` exchanges Plaid's temporary public token and writes the persistent access token to `.env` as `PLAID_ACCESS_TOKEN`.

Do not put your client secret or access token in source control. Keep `.env` private; it is excluded by `.gitignore`. A `link-*` or `public-*` value is not an access token.

To verify the production integration independently, run:

```bash
python fidelity_test.py
python fidelity_test.py --dump-json
```

The `--dump-json` form prints private financial data, so use it only locally and avoid sharing its output.

## Cash Management transactions

The Transactions page combines investment activity from `/investments/transactions/get`
with posted banking activity from `/transactions/sync`, including Cash Management direct
debits and transfers. Pending banking entries are excluded from the table and totals.
Banking amounts retain Plaid's convention: positive is money out, negative is money in.
The subtype is mapped to withdrawal, deposit, interest, or Fee for the existing filter.

Existing Investments-only connections may need additional Transactions consent:

```bash
python connect_plaid.py --update-transactions
```

Open the printed local URL and complete Plaid Link, then use **Fetch transactions** in
the dashboard. Update mode retains the existing access token. If your institution's
OAuth flow requires a redirect URI, configure `PLAID_REDIRECT_URI` with a URI registered
in your Plaid Dashboard. New connections request Transactions as an optional product.

The first fetch requests up to 730 days of available banking history. Plaid may return
an empty initial response while loading; fetch again after it finishes. Previously
initialized Items retain their original history limit. The selected date range filters
the saved banking cache; changing the range does not discard older cached records.
Added, modified, and removed records and the sync cursor are saved together in Oracle's
transaction batch, only after both feeds finish successfully. A failed fetch preserves
the previous batch and cursor.

References: [Transactions sync](https://plaid.com/docs/api/products/transactions/#transactionssync),
[adding consent through Link update mode](https://plaid.com/docs/link/update-mode/#requesting-additional-consented-products).

## Run on this machine / WSL

```bash
pip install -r requirements.txt
python run_dashboard.py
```

Open **http://127.0.0.1:5678**. Click **Fetch from Plaid** to save a new snapshot. Reloading the page reads Oracle and does not call Plaid. Keep the terminal running. Stop with Ctrl+C. API documentation: http://127.0.0.1:5678/docs.

The setup uses the existing `.env` beside the scripts:

```dotenv
PLAID_CLIENT_ID=...
PLAID_SECRET=...
PLAID_ACCESS_TOKEN=access-production-...
```

Do not use a Link token here. If authorization is needed, run `python connect_plaid.py`, open its printed URL, and authorize Fidelity. `.env` takes precedence over old exported values and is reread on each sync. API secrets are not sent to the dashboard or MCP client.

The current implementation reads one authorized Plaid Item, including all accounts shared through that connection. Additional institutions require additional access tokens and are not yet configured.

## Native Windows

In PowerShell, from this project directory:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run_dashboard.py
```

Use the same browser URL locally. `python run_dashboard.py` uses port 5678 and listens on all IPv4 interfaces when active Tailscale is detected; otherwise it binds to `127.0.0.1` for local access only. It automatically allows the machine's hostname and its Tailscale hostname/IPs (including Tailscale installed on Windows when running in WSL). You can add a host with `--allowed-host NAME_OR_IP`. To restrict listening to local access again, use `--host 127.0.0.1`.

For remote access, use the printed Tailscale URL and restrict inbound port 5678 to Tailscale using your firewall. This app has no login; allowed-host checks are not authentication. Do not expose the port to the public internet. Windows-hosted Tailscale with a WSL backend may additionally require Windows-to-WSL port forwarding and a Windows Firewall rule; binding to all interfaces alone does not configure either.

## Views

- **Overview:** reported net account balance, supplied holdings value, known unrealized capital gain/loss on long and short non-option positions, cash-equivalent holdings, account balances and largest security exposures.
- **Positions:** security, quantity, reported price, market value, available basis, price date; filterable tables grouped by account or consolidated by security. Includes long stock, ETF, fund, cash-equivalent and other non-derivative holdings across brokerage, retirement and HSA accounts. Options and other derivatives are excluded; short holdings have their own view. Zero-quantity holdings are omitted.
- **Options:** expiration calendar, underlying, strike, call/put, signed quantity, market value and illustrative short-assignment notional. Notional assumes 100 units per contract; `/api/options?multiplier=...` can change the assumption. Adjusted deliverables must be verified separately.
- **Option evaluator:** a separate research page at `/option-evaluator`, linked from the dashboard and served by the same FastAPI process. Search a ticker to automatically populate a strike range and fetch Yahoo Finance quotes and put/call chains through yfinance. Switch between Sell Put and Covered Call modes. Includes company metrics, delta, price bands, modeled returns, and cash requirements.
- **Short positions:** non-option, non-derivative holdings with negative quantity or short tax lots. No unverified short P/L is invented.
- **Concentration:** security, sector, or account; gross weights are absolute market values within each currency. Unknown sectors are retained. Fund look-through and option delta exposure are not available.
- **Fidelity history:** imported Fidelity monthly history with growth, annual and monthly gain/loss, net income, and estimated annual returns. Includes 5-year, 10-year, and full-history monthly windows. Without an import, shows CSV import instructions.
- **Daily balances:** observed daily snapshot balances and drawdowns, available independently of imported Fidelity history.
- **Risk analysis:** user-selected linear price shocks, with a separate UVIX/UVXY product-price shock. Cash equivalents stay flat. Options, unknown derivatives and ambiguous short signs are excluded and counted. This is a scenario calculation, not an options-pricing, margin, Monte Carlo or volatility-path model.
- **Transactions:** explicitly fetch a selected range (last 730 days maximum), with pagination. Displays the most recently fetched range; all fetched batches are retained in Oracle. Initial history can be incomplete while Plaid loads it. No tax-lot matching or realized-gain inference.
- **Diagnostics:** data coverage and Plaid request IDs for support. No credentials.

## Financial interpretation

Missing data is **N/A**, not zero. A successful Plaid response with empty holdings remains visibly flagged and is stored as an empty snapshot; old positions are never passed off as current. Failed requests leave the last saved snapshot intact.

Reported net balance is known assets minus known credit/loan balances. It is not necessarily complete net worth: only connected accounts are visible, some balances may be missing, and account relationships may create overlap (for example, a retirement plan and a BrokerageLink subaccount). The app does not automatically deduplicate overlapping accounts. Account names and per-account balances are shown for review.

Overview unrealized capital gain/loss excludes options and uses reported market value minus supplied total cost basis. Shorts are included when both value and basis are nonpositive, matching the signed values in the saved Fidelity holdings. Missing values and unsupported short sign conventions are excluded and counted on the card. This is unrealized position gain, not realized taxable gain or a short-term/long-term tax classification. Daily trading P/L is unavailable. Imported monthly history provides cash-flow-adjusted dollar gains and estimated returns with a mid-month cash-flow assumption. Deposits, withdrawals, transfers, fees and changed account coverage can affect observed balance change and drawdown. Prices are institution-reported, not live quotes. Currency totals remain separate; there is no FX conversion. Option assignment notional is not maximum loss or a margin requirement.

## Import historical performance

First, sign in to Fidelity and open the **Performance** tab. Select **All Accounts** and the full available history, then download the **Balance change** details at **Monthly** frequency as `Balance_change_detail.csv`. Download the complete history each time, since importing replaces the saved historical window.

Import the downloaded file:

```bash
python scripts/import_balance_history.py "<path>/Balance_change_detail.csv"
```

Open **Fidelity history** after importing (restart an already-running backend after installing this code). No Plaid fetch is needed. The importer reads Fidelity's **All Accounts** monthly Balance change export, handles its metadata, totals, signed currency amounts and partial-month dates, and saves the validated window in the configured Oracle database. Re-running replaces the imported window atomically, so overlapping months are not duplicated. Use a complete export each time; gaps, duplicate months and malformed amounts are rejected. Existing Plaid snapshots remain available separately in the API.

Gain/loss equals ending balance minus beginning balance minus net deposits, where withdrawals retain their negative sign. The growth chart shows ending balance, cumulative gain, initial capital plus cumulative net deposits, and cumulative dividends plus signed interest. Interest charges are included as exported; the file does not identify short borrowing fees separately. Source reconciliation differences are shown in the expandable monthly-data section.

Estimated annual returns compound monthly gain divided by opening balance plus half of net deposits. This assumes cash flows occur at mid-month; actual cash-flow dates and Fidelity-reported returns are absent from the CSV. Partial periods are marked with `*` and are not annualized. Returns are unavailable when the estimated capital denominator is nonpositive or consecutive balances do not join. Imported All Accounts history is USD and is not automatically spliced with Plaid account balances, which may cover different accounts.

## Closed positions

Open **http://127.0.0.1:5678/closed-positions** or choose **Closed positions** between **Positions** and **Options** in the dashboard navigation. The view shows full account totals with year, account, and security filters. Select a year or security to expand an account and browse its lots in 25-row pages. Totals and lot amounts include signed wash-sale adjustments. It does not fetch from Fidelity or Plaid.

The performance section includes annual realized gains by export year, stock/ETF versus option gains, the 20 largest underlying-symbol contributions, and a searchable, sortable symbol table. All analysis covers the full filtered dataset, independently of lot pagination. Symbol totals combine shares and option contracts for the same underlying, with separate stock and option gain columns. Click a symbol or contribution bar to filter to its lots. Unknown gains remain N/A and are excluded from gain sums; these dollar results are not portfolio return percentages.

Install the updated dependencies and restart the dashboard after updating:

```bash
pip install -r requirements.txt
```

Bulk import a directory of complete account/year CSV exports:

```bash
python scripts/import_closed_positions.py /path/to/exports --dry-run
python scripts/import_closed_positions.py /path/to/exports
```

Every import is a **full replacement of all closed-position data**. Supply the complete historical collection on every run, including older years and all accounts you want to retain. Files omitted from the input will no longer have records in the database. Plaid snapshots, transactions, and imported balance history are separate and are not deleted.

You can supply multiple files or directories. Directory scanning is nonrecursive. Each filename must end in `_YYYY.csv`. The preceding filename stem is used directly as the source account key; no account or file hashes are calculated. Years with the same stem belong to the same source account. Different source stems remain separate, even when explicitly mapped to the same connected account; their rows share the connected account label and filter.

Configure every source in `.env` using `CLOSED_ACCOUNT_MAP`. Use the filename stem **without `_YYYY.csv`**, or its final account identifier, as the key. The value must be an exact, unique **Connected accounts** name or its Plaid `account_id`. For the synthetic file `Brokerage_TEST0001_2025.csv`:

```dotenv
CLOSED_ACCOUNT_MAP='{"Brokerage_TEST0001":"Example Brokerage","Retirement_TEST0002":"Example IRA"}'
```

A full-stem entry takes precedence over an account-identifier entry. The importer reads the saved Plaid accounts once and resolves every source before deleting anything. Missing mappings, missing connected accounts, and ambiguous names abort the replacement and preserve existing records. Use a Plaid ID to disambiguate duplicate account names. If no snapshot exists, sync Plaid first. No Plaid network request is made by the importer. The imported account label is the actual connected account name, not a generated hash label.

CSV files are read once and validated in memory. Metadata and all prepared records are then written with one batch per table by default. For a particularly large collection, `--batch-size 1000` limits array sizes while retaining a single transaction; the default `--batch-size 0` writes all records together. Timestamped progress reports show connection/schema time, preparation, deletion, writing, and commit. Small source JSON strings are bound directly into the CLOB column, with a CLOB binding fallback for larger payloads. Progress output contains counts and timings. Mapping validation errors identify the affected filenames, the exact keys checked, and a JSON entry to merge into `CLOSED_ACCOUNT_MAP`. All unresolved sources are reported together before any deletion. These local error messages can contain private source identifiers.

The replacement uses transactional DELETE, followed by batch inserts and one commit. Without schema recreation, an insertion failure rolls back the deletion and restores the previous dataset. Concurrent imports are serialized with table locks; rerun if another import holds the lock. Duplicate source/year inputs are rejected. An empty file collection cannot erase data; header-only exports require `--allow-empty`. `--dry-run` validates CSVs only and never connects to Oracle, so it does not verify the saved Plaid account mappings.

Data is stored in `PF_ACCOUNTS`, `PF_CLOSED_IMPORTS`, and `PF_CLOSED_LOTS` (or the configured prefix). These three tables are rebuilt from the supplied files on every successful import, including unchanged files. Source fields remain available for troubleshooting; original CSV files are not modified. Account keys are now filename stems and may contain private identifiers. Keep real source mappings in the ignored `.env`. Older database schemas are upgraded automatically to accept longer keys and an unused nullable legacy hash column. The next full import removes old hash-based account rows. Restart the backend once after installing the changes.

The account-matching panel continues to show existing matches, but full imports rebuild them from `.env`; use `.env` for persistent account mapping. Editing the mapping changes displayed labels on reload without requiring a reimport.

To rebuild `CLOSED_LOTS` for the symbol/type schema change, use:

```bash
python scripts/import_closed_positions.py /path/to/exports --recreate-lots
```

This validates the files and account mappings first, then drops and recreates only the closed-lots table before loading the complete dataset. Oracle commits DDL separately: **a failure after recreation does not restore the previous closed lots**. Rerun the complete import if loading fails. Normal imports without this flag retain transactional replacement. The importer disables parallel DML for its session to avoid the parallel-operation deadlock seen during cleanup.

Symbols are normalized before storage. `INO(45773H102)` becomes `INO`. An option such as `ETHU250926P120(8062929GE)` is stored as `symbol=ETHU`, `security_type=option`, and `option_symbol=ETHU250926P120`. Non-option symbols use `security_type=stock` and a null `option_symbol`; this two-category classification also puts funds/ETFs in the stock bucket. The security filter groups stock and option rows by the normalized underlying symbol. The table includes Type and Option contract columns. Original CSV values remain in the raw source fields. Unassigned wash-sale adjustments have no security type because they identify no security.

Both observed Fidelity header variants are supported, including trailing empty CSV fields, `Various` acquisition dates, and unknown cost basis. Duplicate-looking lots are retained. Wash-sale adjustment rows are stored alongside their preceding lot, with separate adjustment columns; an adjustment without an associated lot is retained as an explicitly unassigned adjustment. The reported gain/loss column sums whichever of the short- and long-term gain/loss fields are present, without adding wash adjustments again. Fidelity normally fills just one term and leaves the other as a dash; that still produces a reported total. If both fields are unavailable, the total remains N/A. This calculation also fixes existing imports at read time without reimporting. Other missing values remain unavailable rather than zero. Amounts are shown as exported without assuming a currency absent from the CSV.

The year filter uses the **filename/export year**, not the sale-date year. Some exports contain sale dates outside that year, including records whose acquisition date follows the sale date. Both dates are preserved without inferring a new closing date. Only imported years are listed; absent years do not imply zero activity.

Validation:

```bash
python -m pytest -q
python scripts/check_closed_positions.py
```

The browser check uses synthetic local responses and never contacts Oracle, Fidelity, or Plaid. Tests cover batching across files, rollback after a later batch fails, account matching, and the missing-term gain calculation. Oracle decimal fetching uses the [python-oracledb cursor API](https://python-oracledb.readthedocs.io/en/v3.4.0/api_manual/cursor.html); version 3.4 or later is required.

## Local storage and history

Oracle stores raw account/holdings/securities payloads without credentials, transaction batches, and imported monthly history in `PF_SNAPSHOTS`, `PF_TRANSACTION_BATCHES`, and `PF_HISTORICAL_WINDOW`. All captures are retained; charts choose the final snapshot of each UTC day. Use Fetch from Plaid to save Plaid's latest available data. Use **Refresh from Fidelity** to call `/investments/refresh` first, then fetch and save updated balances and holdings. This requires Plaid refresh access and may incur Plaid refresh fees. Neither button updates separately imported historical performance. There is no background scheduler.

Configure `ORACLE_USER`, `ORACLE_PASSWORD`, and `ORACLE_SERVICE` in `.env`. `ORACLE_SERVICE` accepts `host:1521/service_name` or a wallet TNS alias (`ORACLE_DSN` is also accepted). Oracle 12c or later is required. The app creates its tables on first use; the database user needs CREATE TABLE privileges and tablespace quota. JSON payloads use CLOBs. `ORACLE_TABLE_PREFIX` defaults to `PF_` and can isolate this app from other tables.

For a wallet connection, set `ORACLE_WALLET_PATH` and, if needed, `ORACLE_WALLET_PASSWORD`. Platform-specific `ORACLE_WALLET_PATH_WINDOWS` / `ORACLE_WALLET_PATH_LINUX` override the generic path. Thin mode is the default. To use an installed Oracle Instant Client, set `ORACLE_USE_THICK_CLIENT=true` and optionally `ORACLE_CLIENT_LIB_DIR`. Restart the application after changing Oracle settings. See the [python-oracledb connection documentation](https://python-oracledb.readthedocs.io/en/stable/user_guide/connection_handling.html).

`PORTFOLIO_DB` is no longer used. Existing `data/portfolio.sqlite3` files are left untouched and are not automatically migrated. Fetch a new snapshot and reimport the Fidelity CSV to populate Oracle, or use the migration script below to retain existing snapshots and imported history. Back up Oracle using your database backup tooling; the database contains private financial data.

### Migrate existing SQLite data to Oracle

Stop the dashboard and all refresh/import jobs for the entire migration. Configure the Oracle credentials in `.env` as above, then run from the project directory:

```bash
python scripts/migrate_sqlite_to_oracle.py --dry-run
python scripts/migrate_sqlite_to_oracle.py
```

The default source is `data/portfolio.sqlite3`. To use another source:

```bash
python scripts/migrate_sqlite_to_oracle.py /path/to/portfolio.sqlite3 --dry-run
python scripts/migrate_sqlite_to_oracle.py /path/to/portfolio.sqlite3
```

The dry run validates only the SQLite source and reports row counts; it does not connect to Oracle. The script reads SQLite in read-only mode and copies snapshots, transaction batches, and imported historical data, preserving IDs, timestamps, and the exact JSON text. Older databases without `historical_window` are supported. All source and destination rows are loaded into memory for verification.

Use an empty Oracle destination (or a new `ORACLE_TABLE_PREFIX`). The script refuses to overwrite different existing data. An exact match is accepted on reruns without duplicating records. It verifies every copied row before committing the inserts together. Oracle schema creation and identity changes are DDL and commit separately; the Oracle user must own the tables or have the necessary CREATE/ALTER privileges and tablespace quota.

The final identity reset ensures future dashboard saves generate IDs beyond the imported maximum, using Oracle's [`START WITH LIMIT VALUE`](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/ALTER-TABLE.html). If the process is interrupted or reports a failed identity reset, keep the dashboard stopped and rerun the same command to finish. Restart the dashboard only after the script reports success. The source file is not deleted or modified.

Plotly 3.0.1 and Tabulator 6.3.1 are vendored under `web/vendor`, including licenses. No CDN requests are made when viewing the dashboard. To redownload those pinned libraries: `python scripts/fetch_web_assets.py`.

## AnythingLLM MCP

1. Start `python run_dashboard.py` and fetch a snapshot.
2. Generate the configuration for your Python installation:

   ```bash
   python scripts/mcp_config.py
   ```

   The generated paths are specific to your machine. The repository's `anythingllm_mcp_servers.example.json` shows the expected structure; use the generated configuration rather than copying the placeholders.

   For **Windows AnythingLLM with Python in WSL**:

   ```bash
   python scripts/mcp_config.py --wsl
   # If needed: python scripts/mcp_config.py --wsl --distro Ubuntu
   ```

3. Merge the generated `fidelity-portfolio` entry into the `mcpServers` object in AnythingLLM's `storage/plugins/anythingllm_mcp_servers.json`. Preserve other entries. On native Windows, run the generator with `.venv\Scripts\python.exe` so it generates Windows paths.
4. Reload the MCP servers in AnythingLLM and enable the server's tools for your agent.

The bridge uses stdio, so it does not open an additional network port. It supports overview, accounts, positions, options, concentration, history, transactions and illustrative scenarios. It cannot trade, refresh Plaid, change credentials, execute SQL, or write snapshots. Start the FastAPI server first; the MCP bridge does not start it for you. An optional `PORTFOLIO_API_URL` environment variable can select another **loopback** port.

Example prompts: “List my short positions and their capture date”; “Which securities dominate gross USD exposure?”; “What information is missing from the portfolio?”; “Estimate a 20% price decline with UVXY up 100%, and explain exclusions.”

The portfolio service and MCP run locally. To keep model inference local as well, use a local model in AnythingLLM; a cloud model provider may receive tool results.

## Validation

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

Tests use an offline Oracle cursor adapter and synthetic fixtures, not your credentials or a live Oracle database. They cover missing data, shorts, cost basis, currency separation, concentration, options, scenarios, history, API failure preservation, local-origin protection and transaction pagination.

To run the browser smoke test against a running server:

```bash
python -m playwright install chromium
python scripts/check_dashboard.py
```

This only reads cached data and exercises local calculations; it does not fetch from Plaid. To test the MCP protocol against the running API: `python scripts/check_mcp.py`.

References: [Plaid Investments](https://plaid.com/docs/api/products/investments/), [AnythingLLM MCP configuration](https://docs.anythingllm.com/mcp-compatibility/overview), [FastAPI static files](https://fastapi.tiangolo.com/tutorial/static-files/).

## Option evaluator

After updating, install `requirements.txt` and restart `python run_dashboard.py`. Open **http://127.0.0.1:5678/option-evaluator** or follow **Option evaluator** from the dashboard. No second server is needed. `options.py` is now a calculation/data module imported by the existing app; it does not make network requests on import.

ATR distance uses Alpaca SIP adjusted daily bars from the last 90 days, excluding the current US Eastern trading day. Set `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` in `.env`. Missing credentials or failed history requests show an Alpaca warning and N/A; ATR history does not fall back to Yahoo.

The evaluator makes Yahoo Finance requests on symbol search, range updates, or strategy changes for a selected symbol, independently of Plaid. Results also embed the Stockstracker live-quote widget for the selected symbol. That iframe is display-only: calculations and automatic strike bounds still use the Yahoo quote internally, and the widget does not feed prices into the model. The Yahoo price is not displayed. In Sell Put mode, symbol search sets the lower bound to 80% of the fetched price, rounded to cents, and the upper bound to that value plus 5. Covered Call mode starts 30% above the fetched stock price (rounded to cents) and extends 5 higher. Switching modes resets the range and fetches the matching chain. Use Update range to evaluate custom bounds. The contract-count input is removed; position-total columns retain the original fixed 10-contract assumption. It examines out-of-the-money puts or calls in the selected range, expiring in 1–180 calendar days (US Eastern date), with reported volume at least 5 and valid implied volatility. Known nonstandard contract sizes are excluded. It assumes 100 shares per contract; verify deliverables separately. Missing company data displays N/A. Failed expiration requests are identified, and a complete provider failure produces an error instead of an empty successful result.

The original zero-drift lognormal expected-return calculation is retained. Its probability is labeled **above strike**, not winning probability. The third price band is correctly labeled **99.73%**, rather than 99%. Delta uses a Treasury-rate proxy fetched per evaluation, with an explicit 4.2% fallback warning, and an annual dividend yield derived from annual cash dividends divided by the stock quote. Currency abbreviations, missing/nonfinite quotes, unsorted strikes, expiration dates, and stale-last-price labeling are corrected. Returns use simple annualization and exclude fees and early exercise; full assumptions appear on the page.

Browser regression check against a running server (uses synthetic data, not Yahoo or Plaid):

```bash
python scripts/check_option_evaluator.py http://127.0.0.1:5678
```

Covered Call mode assumes 100 shares owned per call; the fixed 10-contract totals require 1,000 shares. It does not verify share ownership. It displays upside to strike, premium cushion, breakeven, long-call delta, modeled below-strike probability, capped returns, and expected combined stock-plus-call P/L. Cash collateral is replaced by the current value of covering shares. P/L is measured from the fetched stock value, not historical purchase cost. Manual call ranges can include in-the-money strikes.

Covered-call terminal P/L per share is `min(S_T, strike) - S_0 + premium`; expected P/L uses the same zero-drift lognormal distribution as puts. Maximum gain is `strike - S_0 + premium`, and return denominators use gross stock value `S_0`. Below-strike probability is not profit probability or assurance against early assignment. Return estimates exclude dividends, fees, taxes, and early exercise. The methodology section explains these assumptions and links to the Options Industry Council reference. `/api/option-evaluator?symbol=NVDA&strategy=covered_call` selects calls; `strategy=put` is the backward-compatible default.

Adjusted ATR distance divides ATR distance by the square root of NYSE trading sessions after today through expiration (holidays/weekends excluded; early closes count as one). Zero remaining sessions show N/A. Both ATR column headers link to `/option-evaluator/atr`, with formulas, examples, and qualitative interpretation bands.
