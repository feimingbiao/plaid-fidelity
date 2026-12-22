"""Refresh Fidelity through Plaid and save a snapshot without the dashboard running."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from portfolio import storage
from portfolio.plaid import PlaidClient, PlaidError


def main():
    client = PlaidClient()
    refreshed = client.refresh()
    payload = client.snapshot()
    payload['request_ids']['refresh'] = refreshed.get('request_id')
    snapshot_id = storage.save(payload)
    print(f'Fidelity refresh complete. Saved snapshot {snapshot_id}.')


if __name__ == '__main__':
    try:
        main()
    except PlaidError as exc:
        print(f'Fidelity refresh failed: {exc}', file=sys.stderr)
        sys.exit(1)
