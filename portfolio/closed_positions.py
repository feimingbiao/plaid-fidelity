"""Fidelity closed-lot CSV imports and relational Oracle queries."""
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
import io
import json
from pathlib import Path
import re
from time import perf_counter
import uuid

import db
from config import closed_account_map

HEADER = ('symbolcusip', 'securitydescription', 'dateacquired', 'datesold', 'quantity',
          'costbasis', 'proceeds', 'shorttermgainloss', 'longtermgainloss')
FIELDS = ('source_row', 'record_type', 'security_key', 'symbol', 'security_type', 'option_symbol', 'description', 'acquired_on', 'acquired_text',
          'sold_on', 'quantity', 'cost_basis', 'proceeds', 'short_gain', 'long_gain', 'gain_loss',
          'wash_cost_basis', 'wash_proceeds', 'wash_short_gain', 'wash_long_gain', 'raw_fields')
NUMBERS = ('quantity', 'cost_basis', 'proceeds', 'short_gain', 'long_gain', 'gain_loss',
           'wash_cost_basis', 'wash_proceeds', 'wash_short_gain', 'wash_long_gain')


class ClosedLotsRebuildError(RuntimeError):
    """DDL may already be committed even when the subsequent import fails."""


def normalize_security(raw_symbol):
    cleaned = re.sub(r'\([^()]*\)', '', raw_symbol).strip().upper()
    if not cleaned or '(' in cleaned or ')' in cleaned:
        raise ValueError('Invalid symbol')
    contract = cleaned.lstrip('-')
    match = re.fullmatch(r'([A-Z][A-Z0-9./]*?)(\d{6})([CP])(\d+(?:\.\d+)?)', contract)
    if match:
        datetime.strptime(match[2], '%y%m%d')
        return dict(symbol=match[1], security_key=match[1], security_type='option', option_symbol=contract)
    return dict(symbol=cleaned, security_key=cleaned, security_type='stock', option_symbol=None)


def number(text):
    text = text.strip()
    if text in ('', '--', 'N/A') or re.fullmatch(r'Unknown Cost Basis(?: \*+)?', text, re.I):
        return None
    text = text.replace('$', '').replace(',', '')
    if text.startswith('(') and text.endswith(')'):
        text = '-' + text[1:-1]
    try:
        result = Decimal(text)
    except InvalidOperation:
        raise ValueError('Invalid numeric field') from None
    if not result.is_finite() or len(result.as_tuple().digits) > 38 or (result and not -120 <= result.adjusted() <= 120):
        raise ValueError('Numeric field exceeds supported precision')
    return result


def reported_gain(short_gain, long_gain):
    known = [Decimal(str(value)) for value in (short_gain, long_gain) if value is not None]
    if not known:
        return None
    with localcontext() as context:
        context.prec = 80
        return number(str(sum(known)))


def parse_file(path, allow_empty=False):
    path = Path(path)
    match = re.fullmatch(r'(.+)_(\d{4})', path.stem)
    if not match or not 1900 <= int(match[2]) <= 2100:
        raise ValueError('Expected a filename ending in _YYYY.csv')
    account_ref, year = match[1], int(match[2])
    if len(account_ref) > 200 or len(path.name) > 500:
        raise ValueError('Filename is too long')
    content = path.read_bytes()
    reader = csv.reader(io.StringIO(content.decode('utf-8-sig')), strict=True)
    header = next(reader, [])
    if tuple(re.sub(r'[^a-z]', '', c.lower()) for c in header) != HEADER:
        raise ValueError('Unsupported closed-position CSV header')
    lots = []
    adjustments = 0
    for row in reader:
        line = reader.line_num
        if not any(c.strip() for c in row):
            continue
        if len(row) < 9 or any(c.strip() for c in row[9:]):
            raise ValueError(f'Row {line}: unexpected columns')
        row = [c.strip() for c in row[:9]]
        try:
            if row[3].lower() == 'wash sale':
                if any(row[i] for i in (0, 1, 2, 4)):
                    raise ValueError('Malformed wash-sale adjustment')
                if not lots or lots[-1]['_wash']:
                    # A few source exports start with an unassigned adjustment.
                    # Preserve it explicitly without inventing a security or date.
                    lot = dict.fromkeys(FIELDS)
                    lot.update(source_row=line, record_type='adjustment', security_key='__UNASSIGNED_WASH__',
                               description='Unassigned wash-sale adjustment', _raw=None, _wash=[])
                    lots.append(lot)
                lot = lots[-1]
                for key, cell in zip(('wash_cost_basis', 'wash_proceeds', 'wash_short_gain', 'wash_long_gain'), row[5:9]):
                    lot[key] = number(cell)
                lot['_wash'].append({'source_row': line, 'fields': row})
                adjustments += 1
                continue
            if not row[0] or not row[1] or len(row[0]) > 100 or len(row[1]) > 500:
                raise ValueError('Missing or oversized security fields')
            closed = datetime.strptime(row[3], '%Y-%m-%d')
            acquired = None if row[2].lower() in ('', 'various', 'unknown') else datetime.strptime(row[2], '%Y-%m-%d')
            values = dict(zip(('quantity', 'cost_basis', 'proceeds', 'short_gain', 'long_gain'), map(number, row[4:9])))
            gain = reported_gain(values['short_gain'], values['long_gain'])
            lots.append(dict(source_row=line, record_type='lot', **normalize_security(row[0]), description=row[1],
                             acquired_on=acquired, acquired_text=row[2] or None, sold_on=closed,
                             **values, gain_loss=gain, wash_cost_basis=None, wash_proceeds=None,
                             wash_short_gain=None, wash_long_gain=None, _raw=row, _wash=[]))
        except ValueError:
            # Do not echo private values, filenames, or account identifiers.
            raise ValueError(f'Row {line}: invalid closed lot or wash-sale adjustment') from None
    if not lots and not allow_empty:
        raise ValueError('Empty export rejected; use --allow-empty to include header-only exports in the full replacement')
    for lot in lots:
        lot['raw_fields'] = json.dumps({'lot': lot.pop('_raw'), 'wash_sales': lot.pop('_wash')}, ensure_ascii=False)
    return dict(account_key=account_ref, account_ref=account_ref, year=year,
                filename=path.name, lots=lots, adjustments=adjustments)


def _write_batches(cur, sql, rows, batch_size, report, label):
    batch_size = batch_size or len(rows) or 1
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        started = perf_counter()
        cur.executemany(sql, batch)
        report(f'{label}: {start + len(batch)}/{len(rows)} ({perf_counter() - started:.2f}s)')


def _mapped_accounts(exports, connected, configured):
    """Validate every source and report actionable mapping errors together."""
    targets = {account['account_id']: account for account in connected}
    sources = {}
    for index, export in enumerate(exports, 1):
        sources.setdefault(export['account_ref'], []).append((index, export['filename']))
    mapped, errors = {}, []
    for ref, files in sources.items():
        suffix = ref.rsplit('_', 1)[-1]
        mapping_key = ref if ref in configured else suffix
        target = configured.get(mapping_key)
        index, filename = files[0]
        context = f'File {index}: {json.dumps(filename, ensure_ascii=False)}'
        if len(files) > 1:
            context += f' (same source in {len(files)} files)'
        if target is None:
            keys = list(dict.fromkeys([ref, suffix]))
            example = json.dumps({ref: '<exact Connected accounts name or Plaid account_id>'}, ensure_ascii=False)
            errors.append(context + '\n  Missing mapping. Checked these case-sensitive keys: '
                          + ', '.join(json.dumps(key, ensure_ascii=False) for key in keys)
                          + '\n  Merge this entry into your existing CLOSED_ACCOUNT_MAP JSON object: '
                          + example)
            continue
        matches = [a for a in connected if a.get('name') == target]
        account = targets.get(target) or (matches[0] if len(matches) == 1 else None)
        if account is None:
            reason = (f'matches {len(matches)} connected accounts; use a unique Plaid account_id'
                      if len(matches) > 1 else 'does not match any name or account_id in the saved Plaid snapshot')
            errors.append(context + '\n  Mapping ' + json.dumps(mapping_key, ensure_ascii=False)
                          + ' -> ' + json.dumps(target, ensure_ascii=False) + ' ' + reason + '.')
            continue
        mapped[ref] = dict(key=ref, ref=ref, label=account['name'], target=account['account_id'])
    if errors:
        hint = ('Use the exact name from Overview > Connected accounts, or a Plaid account_id. '
                'Filename keys exclude the trailing _YYYY.csv. Keep all existing mapping entries.'
                if connected else 'No saved connected accounts were found. Sync Plaid first, then retry.')
        raise ValueError(f'CLOSED_ACCOUNT_MAP validation failed for {len(errors)} source account(s):\n'
                         + '\n\n'.join(errors) + '\n\n' + hint)
    return mapped


def import_files(exports, batch_size=0, progress=None, recreate_lots=False):
    """Replace closed data in one transaction; optional schema rebuild is DDL."""
    if not 0 <= batch_size <= 10000:
        raise ValueError('Batch size must be between 0 and 10000 (0 writes all records together)')
    if not exports:
        raise ValueError('No exports supplied; existing data was not changed')
    keys = [(e['account_ref'], e['year']) for e in exports]
    if len(keys) != len(set(keys)):
        raise ValueError('Multiple files target the same account/year; choose one authoritative export')
    configured = closed_account_map()
    report = progress or (lambda message: None)
    started = perf_counter()
    report('Connecting to Oracle and checking schema…')
    rebuild_started = False
    try:
        with db.oracle_cursor() as cur:
            report(f'Connection/schema ready ({perf_counter() - started:.2f}s)')
            accounts, imports, lots = (db.table_name(k) for k in ('accounts', 'closed_imports', 'closed_lots'))
            report('Loading saved Plaid accounts once and preparing the full replacement in memory…')
            connected = _saved_snapshot(cur).get('accounts', [])
            new_accounts = _mapped_accounts(exports, connected, configured)
            new_imports, new_lots = [], []
            now = datetime.now(timezone.utc).isoformat()
            for export in exports:
                ref = export['account_ref']
                identifier = uuid.uuid4().hex
                new_imports.append(dict(id=identifier, key=ref, year=export['year'], filename=export['filename'],
                                        now=now, count=len(export['lots'])))
                new_lots.extend(dict(import_id=identifier, **lot) for lot in export['lots'])
            report(f'Prepared {len(new_accounts)} mapped sources, {len(new_imports)} files, {len(new_lots)} records')
            if recreate_lots:
                report('Dropping and recreating the closed-lots table; Oracle DDL commits separately…')
                rebuild_started = True
                db.recreate_closed_lots(cur)
            # Autonomous database services can enable parallel DML by default.
            # Serial DML permits delete + insert + verification in one transaction.
            cur.execute('ALTER SESSION DISABLE PARALLEL DML')
            cur.execute('ALTER SESSION DISABLE PARALLEL QUERY')
            report('Locking closed-position tables for full replacement…')
            for table in (accounts, imports, lots):
                cur.execute(f'LOCK TABLE {table} IN EXCLUSIVE MODE NOWAIT')
            # DELETE is transactional. TRUNCATE would commit and break rollback.
            # Plaid snapshots and imported balance history are separate tables.
            report('Removing all existing closed-position records and import metadata…')
            for table in (lots, imports, accounts):
                cur.execute(f'DELETE FROM {table}')
            _write_batches(cur, f'INSERT INTO {accounts} (account_key, account_ref, label, plaid_account_id) '
                           'VALUES (:key, :ref, :label, :target)',
                           list(new_accounts.values()), batch_size, report, 'Mapped accounts')
            _write_batches(cur, f'INSERT INTO {imports} (import_id, account_key, export_year, filename, imported_at, row_count) '
                           'VALUES (:id, :key, :year, :filename, :now, :count)',
                           new_imports, batch_size, report, 'Import metadata')
            columns = ('import_id', *FIELDS)
            sql = f'INSERT INTO {lots} ({", ".join(columns)}) VALUES ({", ".join(":" + k for k in columns)})'
            with cur.connection.cursor() as writer:
                write_size = batch_size or len(new_lots) or 1
                for start in range(0, len(new_lots), write_size):
                    batch = new_lots[start:start + write_size]
                    # Small JSON strings can be bound directly into the CLOB column.
                    # Keep a LOB binding fallback for larger or multibyte payloads.
                    small_json = all(len(row['raw_fields'].encode('utf-8')) <= 4000 for row in batch)
                    writer.setinputsizes(raw_fields=4000 if small_json else db.oracledb.DB_TYPE_CLOB,
                                         import_id=32, record_type=20, security_key=500, symbol=100, security_type=6, option_symbol=100,
                                         description=500, acquired_text=100,
                                         acquired_on=db.oracledb.DB_TYPE_DATE, sold_on=db.oracledb.DB_TYPE_DATE,
                                         source_row=db.oracledb.DB_TYPE_NUMBER,
                                         **{key: db.oracledb.DB_TYPE_NUMBER for key in NUMBERS})
                    mode = 'string binds' if small_json else 'CLOB binds'
                    report(f'Writing records {start + 1}–{start + len(batch)}/{len(new_lots)} ({mode})…')
                    started = perf_counter()
                    writer.executemany(sql, batch)
                    report(f'Records staged: {start + len(batch)}/{len(new_lots)} ({perf_counter() - started:.2f}s)')
            report('Committing transaction…')
            started = perf_counter()
    except Exception as exc:
        if rebuild_started:
            detail = exc.args[0] if exc.args else None
            code = getattr(detail, 'full_code', None) or type(exc).__name__
            raise ClosedLotsRebuildError(
                f'Closed-lots rebuild/import failed ({code}). Oracle table recreation commits separately; '
                'previous closed lots may already have been removed. Rerun the complete import to finish.'
            ) from exc
        raise
    report(f'Transaction committed ({perf_counter() - started:.2f}s)')
    return {'imported': len(exports), 'records': len(new_lots), 'accounts': len(new_accounts)}


def _saved_snapshot(cur):
    cur.execute(f'SELECT payload FROM {db.table_name("snapshots")} ORDER BY id DESC FETCH FIRST 1 ROW ONLY')
    row = cur.fetchone()
    if not row:
        return {}
    value = row[0].read() if hasattr(row[0], 'read') else row[0]
    return json.loads(value)


def _resolve_accounts(imported, connected, configured=None):
    """Use explicit links or unique, bidirectional account-mask matches."""
    configured = configured or {}
    targets = {account['account_id']: account for account in connected}
    candidates = {}
    for key, ref, label, manual in imported:
        identifier = ref.rsplit('_', 1)[-1]
        matches = [a['account_id'] for a in connected
                   if len(str(a.get('mask') or '')) >= 4 and identifier.endswith(str(a['mask']))]
        candidates[key] = matches[0] if len(matches) == 1 else None
    resolved = {}
    for key, ref, label, manual in imported:
        automatic = candidates[key]
        if automatic and sum(candidate == automatic for candidate in candidates.values()) != 1:
            automatic = None
        configured_target = configured.get(ref, configured.get(ref.rsplit('_', 1)[-1]))
        target_id = manual if manual else automatic
        match = 'manual' if manual else 'automatic'
        if configured_target is not None:
            # IDs are stable across display-name changes. Names must be unique.
            matches = [a['account_id'] for a in connected if a.get('name') == configured_target]
            target_id = configured_target if configured_target in targets else matches[0] if len(matches) == 1 else None
            match = 'env' if target_id else 'env_unresolved'
        target = targets.get(target_id)
        identifier = ref.rsplit('_', 1)[-1]
        base = label.split(' · ')[0]
        source_label = f'{base} (••••{identifier[-4:]})' if re.search(r'\d', identifier) else base
        resolved[key] = dict(id=key, source_label=source_label, manual_account_id=manual,
                             account_id=target_id if target else None,
                             filter_id='plaid:' + target_id if target else key,
                             label=target['name'] if target else source_label + ' (unmatched)',
                             match=match if target or configured_target is not None else 'unmatched',
                             env_configured=configured_target is not None)
    return resolved


def _account_catalog(cur, snapshot=None):
    snapshot = _saved_snapshot(cur) if snapshot is None else snapshot
    cur.execute(f'SELECT account_key, account_ref, label, plaid_account_id FROM {db.table_name("accounts")} ORDER BY label')
    return _resolve_accounts(cur.fetchall(), snapshot.get('accounts', []), closed_account_map()), snapshot


def account_links():
    with db.oracle_cursor() as cur:
        resolved, snapshot = _account_catalog(cur)
    return dict(imported=list(resolved.values()), connected=[
        dict(id=a['account_id'], label=a['name'], mask=a.get('mask')) for a in snapshot.get('accounts', [])])


def set_account_link(key, account_id):
    with db.oracle_cursor() as cur:
        accounts = _saved_snapshot(cur).get('accounts', [])
        if account_id is not None and account_id not in {a['account_id'] for a in accounts}:
            raise ValueError('Choose an account from the current saved snapshot')
        table = db.table_name('accounts')
        cur.execute(f'SELECT account_key, account_ref FROM {table} WHERE account_key=:key', key=key)
        row = cur.fetchone()
        if not row:
            raise ValueError('Imported account does not exist')
        configured = closed_account_map()
        if row[1] in configured or row[1].rsplit('_', 1)[-1] in configured:
            raise ValueError('This account uses CLOSED_ACCOUNT_MAP; edit or remove its .env entry first')
        cur.execute(f'UPDATE {table} SET plaid_account_id=:target WHERE account_key=:key', target=account_id, key=key)


def query(year=None, account=None, security=None, page=1, page_size=100):
    with db.oracle_cursor() as cur:
        accounts, imports, lots = (db.table_name(k) for k in ('accounts', 'closed_imports', 'closed_lots'))
        resolved, snapshot = _account_catalog(cur)
        cur.execute(f'SELECT DISTINCT export_year FROM {imports} ORDER BY export_year DESC')
        years = [int(r[0]) for r in cur.fetchall()]
        choices = sorted({entry['filter_id']: dict(id=entry['filter_id'], label=entry['label'])
                          for entry in resolved.values()}.values(), key=lambda row: row['label'])
        cur.execute(f"SELECT security_key, MAX(CASE WHEN security_type='stock' THEN description END) FROM {lots} GROUP BY security_key ORDER BY security_key")
        securities = [{'id': r[0], 'label': f'{r[0]} — {r[1]}' if r[1] else 'Unassigned wash-sale adjustment' if r[0] == '__UNASSIGNED_WASH__' else r[0]} for r in cur.fetchall()]
        where, params = [], {}
        for key, value, column in [('year', year, 'i.export_year'), ('security', security, 'l.security_key')]:
            if value is not None:
                where.append(f'{column}=:{key}')
                params[key] = value
        if account is not None:
            selected = [key for key, entry in resolved.items() if entry['filter_id'] == account or key == account]
            if selected:
                params.update({f'account{index}': key for index, key in enumerate(selected)})
                where.append('i.account_key IN (' + ', '.join(f':account{index}' for index in range(len(selected))) + ')')
            else:
                where.append('1=0')
        source = f' FROM {lots} l JOIN {imports} i ON i.import_id=l.import_id JOIN {accounts} a ON a.account_key=i.account_key'
        if where:
            source += ' WHERE ' + ' AND '.join(where)
        cur.execute('SELECT COUNT(*)' + source, params)
        count = int(cur.fetchone()[0])
        aggregate_fields = ('cost_basis', 'proceeds', 'short_gain', 'long_gain', 'gain_loss')
        def sum_known_sql(*columns):
            return ('CASE WHEN ' + ' AND '.join(f'{column} IS NULL' for column in columns) +
                    ' THEN NULL ELSE ' + ' + '.join(f'COALESCE({column}, 0)' for column in columns) + ' END')

        # Fidelity's separate wash rows are signed adjustments to the parent lot.
        adjusted = [sum_known_sql(f'l.{key}', f'l.wash_{key}') for key in aggregate_fields[:-1]]
        gain_sql = sum_known_sql('l.short_gain', 'l.long_gain', 'l.wash_short_gain', 'l.wash_long_gain')
        expressions = [f'SUM({expression})' for expression in [*adjusted, gain_sql]]
        cur.execute('SELECT i.account_key, COUNT(*), ' + ', '.join(expressions) + source +
                    ' GROUP BY i.account_key', params, fetch_decimals=True)
        summaries = {}
        for key, records, *values in cur.fetchall():
            entry = resolved[key]
            summary = summaries.setdefault(entry['filter_id'], dict(
                account_id=entry['filter_id'], account=entry['label'], total=0,
                **{field: None for field in aggregate_fields}))
            summary['total'] += int(records)
            for field, value in zip(aggregate_fields, values):
                if value is not None:
                    summary[field] = (summary[field] or Decimal(0)) + Decimal(str(value))
        summaries = sorted(summaries.values(), key=lambda row: (row['account'], row['account_id']))
        for summary in summaries:
            for field in aggregate_fields:
                summary[field] = str(summary[field]) if summary[field] is not None else None
        # Aggregate in SQL across the full filtered dataset, independently of lot pagination.
        cur.execute('SELECT i.export_year, l.security_key, l.security_type, COUNT(*), ' +
                    ', '.join(expressions) + f', COUNT({gain_sql})' + source +
                    ' GROUP BY i.export_year, l.security_key, l.security_type', params, fetch_decimals=True)
        groups = {'years': {}, 'symbols': {}, 'types': {}}
        for export_year, symbol, security_type, records, *values in cur.fetchall():
            known = int(values.pop())
            for dimension, key in [('years', str(int(export_year))), ('symbols', symbol),
                                   ('types', security_type or 'adjustment')]:
                bucket = groups[dimension].setdefault(key, dict(key=key, lots=0, missing_gain=0,
                    **{field: None for field in aggregate_fields}, stock_gain=None, option_gain=None))
                bucket['lots'] += int(records)
                bucket['missing_gain'] += int(records) - known
                for field, value in zip(aggregate_fields, values):
                    if value is not None:
                        bucket[field] = (bucket[field] or Decimal(0)) + Decimal(str(value))
                if security_type in ('stock', 'option') and values[-1] is not None:
                    field = f'{security_type}_gain'
                    bucket[field] = (bucket[field] or Decimal(0)) + Decimal(str(values[-1]))
        analytics = {}
        for dimension, buckets in groups.items():
            analytics[dimension] = sorted(buckets.values(), key=lambda row: row['key'])
            for bucket in analytics[dimension]:
                for field in (*aggregate_fields, 'stock_gain', 'option_gain'):
                    bucket[field] = str(bucket[field]) if bucket[field] is not None else None
        details_available = year is not None or bool(security)
        rows = []
        if details_available:
            fields = ('account_key', 'year', *[k for k in FIELDS if k != 'raw_fields'])
            cur.execute('SELECT i.account_key, i.export_year, ' + ', '.join('l.' + k for k in fields[2:]) + source +
                        ' ORDER BY l.sold_on DESC NULLS LAST, i.account_key, i.export_year DESC, l.source_row OFFSET :offset ROWS FETCH NEXT :limit ROWS ONLY',
                        dict(params, offset=(page - 1) * page_size, limit=page_size), fetch_decimals=True)
            rows = []
            for values in cur.fetchall():
                row = dict(zip(fields, values))
                row['account_id'] = resolved[row['account_key']]['filter_id']
                row['account'] = resolved[row['account_key']]['label']
                row['year'] = int(row['year'])
                row['source_row'] = int(row['source_row'])
                # Apply stored adjustments at read time; no reimport is necessary.
                for key in aggregate_fields[:-1]:
                    row[key] = reported_gain(row[key], row[f'wash_{key}'])
                row['gain_loss'] = reported_gain(row['short_gain'], row['long_gain'])
                for key in NUMBERS:
                    row[key] = str(row[key]) if row[key] is not None else None
                for key in ('acquired_on', 'sold_on'):
                    row[key] = row[key].strftime('%Y-%m-%d') if row[key] else None
                rows.append(row)
    return dict(rows=rows, summaries=summaries, analytics=analytics, details_available=details_available,
                total=count, page=page, page_size=page_size,
                filters=dict(years=years, accounts=choices, securities=securities))
