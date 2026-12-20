"""Import or replace the saved All Accounts monthly historical window."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portfolio.history import import_export

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    args = parser.parse_args()
    try:
        result = import_export(args.csv)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'Import failed: {exc}\n')
    print(f'Imported {len(result["monthly"])} months: {result["start_date"]} through {result["end_date"]}.')
    for warning in result['warnings']:
        print(f'Note: {warning}')
