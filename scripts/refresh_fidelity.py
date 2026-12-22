"""Refresh Fidelity immediately and every 12 hours while this process is running."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from portfolio import storage
from portfolio.plaid import PlaidClient, PlaidError

REFRESH_INTERVAL_SECONDS = 12 * 60 * 60


def main():
    client = PlaidClient()
    refreshed = client.refresh()
    payload = client.snapshot()
    payload['request_ids']['refresh'] = refreshed.get('request_id')
    snapshot_id = storage.save(payload)
    print(f'Fidelity refresh complete. Saved snapshot {snapshot_id}.', flush=True)


def run_forever():
    next_run = time.monotonic()
    while True:
        try:
            main()
        except PlaidError as exc:
            print(f'Fidelity refresh failed: {exc}', file=sys.stderr, flush=True)
        next_run += REFRESH_INTERVAL_SECONDS
        now = time.monotonic()
        # Skip missed intervals instead of sending catch-up refresh requests.
        if next_run <= now:
            next_run += (int((now - next_run) // REFRESH_INTERVAL_SECONDS) + 1) * REFRESH_INTERVAL_SECONDS
        time.sleep(next_run - now)


if __name__ == '__main__':
    try:
        run_forever()
    except KeyboardInterrupt:
        pass
