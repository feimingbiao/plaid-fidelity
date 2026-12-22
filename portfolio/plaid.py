from datetime import date
import requests
from .config import settings


class PlaidError(Exception):
    def __init__(self, code, request_id=None):
        self.code = code
        self.request_id = request_id
        super().__init__(f'{code}' + (f' (request {request_id})' if request_id else ''))


class PlaidClient:
    def __init__(self):
        config = settings()
        self.token = config.get('PLAID_ACCESS_TOKEN', '')
        if not all(config.get(k) for k in ('PLAID_CLIENT_ID', 'PLAID_SECRET')):
            raise PlaidError('MISSING_CREDENTIALS: configure .env')
        if not self.token.startswith('access-production-'):
            raise PlaidError('INVALID_ACCESS_TOKEN: run connect_plaid.py to authorize Production access')
        self.headers = {'PLAID-CLIENT-ID': config['PLAID_CLIENT_ID'], 'PLAID-SECRET': config['PLAID_SECRET']}

    def post(self, endpoint, **payload):
        try:
            response = requests.post('https://production.plaid.com' + endpoint,
                                     headers=self.headers,
                                     json={'access_token': self.token, **payload}, timeout=(10, 90))
            data = response.json()
        except (requests.RequestException, ValueError) as error:
            raise PlaidError('PLAID_UNAVAILABLE: network error or invalid response') from error
        if not response.ok:
            # Never forward raw upstream errors that could contain credentials.
            raise PlaidError(data.get('error_code', 'PLAID_ERROR'), data.get('request_id'))
        return data

    def refresh(self):
        return self.post('/investments/refresh')

    def snapshot(self):
        accounts = self.post('/accounts/get')
        holdings = self.post('/investments/holdings/get')
        merged = {a['account_id']: a for a in accounts['accounts']}
        merged.update({a['account_id']: a for a in holdings.get('accounts', [])})
        return {'accounts': list(merged.values()), 'holdings': holdings.get('holdings', []),
                'securities': holdings.get('securities', []),
                'request_ids': {'accounts': accounts.get('request_id'), 'holdings': holdings.get('request_id')}}

    def transactions(self, start: date, end: date):
        rows, securities, offset = [], {}, 0
        while True:
            data = self.post('/investments/transactions/get', start_date=start.isoformat(),
                             end_date=end.isoformat(), options={'count': 500, 'offset': offset})
            page = data['investment_transactions']
            rows.extend(page)
            securities.update({s['security_id']: s for s in data.get('securities', [])})
            offset += len(page)
            if offset >= data['total_investment_transactions']:
                break
            if not page or offset > 100000:
                raise PlaidError('INCOMPLETE_TRANSACTION_PAGINATION')
        return {'transactions': rows, 'securities': list(securities.values()),
                'start_date': start.isoformat(), 'end_date': end.isoformat(),
                'request_id': data.get('request_id')}
