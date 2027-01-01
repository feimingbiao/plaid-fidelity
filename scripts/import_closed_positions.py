"""Replace all Oracle closed positions with the complete supplied CSV collection."""
import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from portfolio.closed_positions import parse_file, import_files, ClosedLotsRebuildError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='+', type=Path, help='CSV files or directories (nonrecursive)')
    parser.add_argument('--recreate-lots', action='store_true', help='Drop and recreate CLOSED_LOTS after validation; schema recreation cannot be rolled back')
    parser.add_argument('--dry-run', action='store_true', help='Validate all files without contacting Oracle')
    parser.add_argument('--allow-empty', action='store_true', help='Allow header-only exports in the complete replacement set')
    parser.add_argument('--batch-size', type=int, default=0, help='Rows per database batch (0 = all records in one batch, default; maximum: 10000)')
    args = parser.parse_args(argv)
    if not 0 <= args.batch_size <= 10000:
        parser.error('--batch-size must be between 0 and 10000')
    started = perf_counter()

    def progress(message):
        print(f'[{perf_counter() - started:.2f}s] {message}', flush=True)

    files = []
    for path in args.paths:
        if path.is_dir():
            files.extend(sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() == '.csv'))
        else:
            files.append(path)
    files = list(dict.fromkeys(p.resolve() for p in files))
    if not files:
        parser.error('No CSV files found')
    exports = []
    progress(f'Validating {len(files)} CSV files…')
    try:
        for index, path in enumerate(files, 1):
            try:
                exports.append(parse_file(path, allow_empty=args.allow_empty))
            except Exception as exc:
                detail = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError) else type(exc).__name__
                print(f'File {index} ({json.dumps(path.name, ensure_ascii=False)}): {detail}. No database changes made.', file=sys.stderr)
                return 1
        keys = [(e['account_key'], e['year']) for e in exports]
        if len(set(keys)) != len(keys):
            raise ValueError('Multiple files target the same account/year; choose one authoritative export')
        progress(f'Validated {len(exports)} files: {sum(len(e["lots"]) for e in exports)} records, '
              f'{sum(e["adjustments"] for e in exports)} wash-sale adjustments.')
        if args.dry_run:
            print('CSV validation complete. Oracle was not contacted; Plaid account mappings were not verified. The real import will replace all closed positions.')
            return 0
        progress('Full replacement: existing closed positions absent from these files will be removed.')
        result = import_files(exports, batch_size=args.batch_size, progress=progress, recreate_lots=args.recreate_lots)
        progress(f'Committed full replacement: {result["records"]} records from {result["imported"]} files.')
        return 0
    except ClosedLotsRebuildError as exc:
        print(f'Import failed:\n{exc}', file=sys.stderr)
        return 1
    except Exception as exc:
        detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print(f'Import failed:\n{detail}\n\nExisting closed-position data was preserved; no replacement was committed.', file=sys.stderr)
        return 1
    finally:
        db.close_pool()


if __name__ == '__main__':
    sys.exit(main())
