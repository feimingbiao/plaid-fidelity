"""Download pinned UI libraries once; the dashboard then uses local assets only."""
from pathlib import Path
import requests

DEST = Path(__file__).resolve().parents[1] / 'web' / 'vendor'
ASSETS = {
    'plotly.min.js': 'https://cdn.plot.ly/plotly-3.0.1.min.js',
    'tabulator.min.js': 'https://unpkg.com/tabulator-tables@6.3.1/dist/js/tabulator.min.js',
    'tabulator.min.css': 'https://unpkg.com/tabulator-tables@6.3.1/dist/css/tabulator.min.css',
    'tabulator-LICENSE': 'https://unpkg.com/tabulator-tables@6.3.1/LICENSE',
    'plotly-LICENSE': 'https://raw.githubusercontent.com/plotly/plotly.js/v3.0.1/LICENSE',
}
if __name__ == '__main__':
    DEST.mkdir(parents=True, exist_ok=True)
    for filename, url in ASSETS.items():
        response = requests.get(url, timeout=90)
        response.raise_for_status()
        (DEST / filename).write_bytes(response.content)
        print('Saved', filename)
