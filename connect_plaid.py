"""Local, desktop-browser Plaid Link setup. Run, then open the printed URL."""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests
from dotenv import load_dotenv, set_key

ENV_FILE = Path(__file__).with_name('.env')
load_dotenv(ENV_FILE)
ORIGIN = 'http://127.0.0.1:8765'
UPDATE_TRANSACTIONS = False


def plaid_post(endpoint, payload):
    response = requests.post(
        'https://production.plaid.com' + endpoint,
        headers={'PLAID-CLIENT-ID': os.environ['PLAID_CLIENT_ID'],
                 'PLAID-SECRET': os.environ['PLAID_SECRET']},
        json=payload, timeout=30,
    )
    data = response.json()
    if not response.ok:
        raise ValueError(f"{data.get('error_code')}: {data.get('error_message')}")
    return data


PAGE = '''<!doctype html><meta charset="utf-8"><title>Connect Fidelity</title>
<h1>Connect Fidelity</h1><p>Use a desktop browser and allow Plaid's sign-in popup.</p>
<button id="connect" disabled>Loading…</button><p id="status"></p>
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
<script>
const button = document.getElementById('connect');
const status = document.getElementById('status');
async function post(path, body) {
  const response = await fetch(path, {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}
(async () => {
  try {
    const data = await post('/link', {});
    const handler = Plaid.create({token: data.link_token,
      onSuccess: async (public_token) => {
        button.disabled = true;
        try {
          if (data.update_mode) {
            status.textContent = 'Transactions access updated. Return to the dashboard and fetch transactions.';
          } else {
            await post('/exchange', {public_token});
            status.textContent = 'Connected. Access token saved to .env. Start the portfolio dashboard.';
          }
        } catch (error) {status.textContent = error.message;}
      },
      onExit: (error) => {if (error) status.textContent = error.error_message;}
    });
    button.textContent = 'Connect Fidelity';
    button.disabled = false;
    button.onclick = () => handler.open();
  } catch (error) {status.textContent = error.message;}
})();
</script>'''


def link_payload(update_transactions=False):
    payload = {'client_name': 'Personal Portfolio',
               'user': {'client_user_id': 'personal-user-1'},
               'country_codes': ['US'], 'language': 'en'}
    if update_transactions:
        token = os.getenv('PLAID_ACCESS_TOKEN', '')
        if not token.startswith('access-production-'):
            raise ValueError('Configure the existing Production PLAID_ACCESS_TOKEN first.')
        payload.update(access_token=token, additional_consented_products=['transactions'])
    else:
        payload.update(products=['investments'], optional_products=['transactions'],
                       transactions={'days_requested': 730})
    if os.getenv('PLAID_REDIRECT_URI'):
        payload['redirect_uri'] = os.environ['PLAID_REDIRECT_URI']
    return payload


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not log tokens or request contents.

    def reply(self, status, body, content_type='application/json'):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.headers.get('Host') != '127.0.0.1:8765':
            return self.reply(403, '{}')
        if self.path != '/':
            return self.reply(404, '{}')
        self.reply(200, PAGE, 'text/html; charset=utf-8')

    def do_POST(self):
        if (self.headers.get('Host') != '127.0.0.1:8765'
                or self.headers.get('Origin') != ORIGIN):
            return self.reply(403, '{}')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length < 16384:
                raise ValueError('Invalid request size')
            body = json.loads(self.rfile.read(length))
            if self.path == '/link':
                data = plaid_post('/link/token/create', link_payload(UPDATE_TRANSACTIONS))
                result = {'link_token': data['link_token'], 'update_mode': UPDATE_TRANSACTIONS}
            elif self.path == '/exchange':
                if UPDATE_TRANSACTIONS:
                    return self.reply(400, json.dumps({'error': 'Update mode keeps the existing access token.'}))
                token = body.get('public_token')
                if not isinstance(token, str) or not token.startswith('public-'):
                    raise ValueError('Expected a public token from Plaid Link')
                data = plaid_post('/item/public_token/exchange', {'public_token': token})
                set_key(ENV_FILE, 'PLAID_ACCESS_TOKEN', data['access_token'])
                ENV_FILE.chmod(0o600)
                result = {'saved': True}
            else:
                return self.reply(404, '{}')
            self.reply(200, json.dumps(result))
        except (ValueError, KeyError, OSError, requests.RequestException) as error:
            self.reply(400, json.dumps({'error': str(error)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--update-transactions', action='store_true',
                        help='Add Transactions consent to the existing connection without replacing its token.')
    UPDATE_TRANSACTIONS = parser.parse_args().update_transactions
    load_dotenv(ENV_FILE, override=True)
    link_payload(UPDATE_TRANSACTIONS)
    for key in ('PLAID_CLIENT_ID', 'PLAID_SECRET'):
        if not os.getenv(key):
            raise SystemExit(f'Set {key} in .env first.')
    print(f'Open {ORIGIN} in your desktop browser. Ctrl+C stops the server.', flush=True)
    try:
        HTTPServer(('127.0.0.1', 8765), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
