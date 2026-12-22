import argparse
import json
import os
import requests
from pathlib import Path
from dotenv import load_dotenv

# Prefer local credentials over stale values exported by the calling shell.
load_dotenv(Path(__file__).with_name(".env"), override=True)

# Configuration
ACCESS_TOKEN = os.getenv("PLAID_ACCESS_TOKEN")
CLIENT_ID = os.getenv("PLAID_CLIENT_ID")
SECRET = os.getenv("PLAID_SECRET")
BASE_URL = "https://production.plaid.com"

def get_fidelity_accounts(dump_json=False):
    """
    Fetch and enumerate Fidelity accounts using the Plaid API.
    Run connect_plaid.py first to authorize Fidelity and save an access token.
    """
    if not ACCESS_TOKEN:
        raise SystemExit("Run python connect_plaid.py to connect Fidelity first.")

    if ACCESS_TOKEN.startswith(("link-", "public-")):
        raise SystemExit("PLAID_ACCESS_TOKEN is not an access token. Run python connect_plaid.py, "
                         "then open http://127.0.0.1:8765 to authorize Fidelity.")

    if not CLIENT_ID or not SECRET:
        print("Error: PLAID_CLIENT_ID or PLAID_SECRET is not set in the .env file.")
        raise SystemExit(1)

    headers = {
        "Content-Type": "application/json",
        "PLAID-CLIENT-ID": CLIENT_ID,
        "PLAID-SECRET": SECRET,
    }

    # print('Refreshing investment holdings...')

    # # run this once to refresh investment holdings, otherwise may get 0 holdings back
    # response = requests.post(
    #     f"{BASE_URL}/investments/refresh",
    #     headers=headers,
    #     json={"access_token": ACCESS_TOKEN},
    #     timeout=60
    # )

    # print("Refresh status:", response.status_code)
    # print(json.dumps(response.json(), indent=2))

    # 1. Get Account Information
    print("\n--- Fetching Account Information ---")
    accounts_endpoint = f"{BASE_URL}/accounts/get"
    accounts_data = {
        "access_token": ACCESS_TOKEN,
    }

    try:
        response = requests.post(accounts_endpoint, headers=headers, json=accounts_data, timeout=30)
        response.raise_for_status()
        account_data = response.json()
        if dump_json:
            print("\n--- Raw /accounts/get response ---")
            print(json.dumps(account_data, indent=2))
        accounts = account_data.get("accounts", [])
        if not accounts:
            print("No accounts found.")
        for account in accounts:
            print(f"Name: {account.get('name')}")
            balances = account.get("balances", {})
            currency = balances.get("iso_currency_code") or balances.get("unofficial_currency_code") or ""
            print(f"Balance: {balances.get('current')} {currency}")
            print(f"Account ID: {account.get('account_id')}")
            print("-" * 30)
    except requests.exceptions.RequestException as e:
        print(f"Error fetching accounts: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(e.response.text)
        raise SystemExit(1)

    # # Diagnostic: inspect Plaid Item
    # print("\n--- Plaid Item Diagnostics ---")

    # response = requests.post(
    #     f"{BASE_URL}/item/get",
    #     headers=headers,
    #     json={"access_token": ACCESS_TOKEN},
    #     timeout=30
    # )

    # response.raise_for_status()
    # result = response.json()
    # item = result["item"]

    # for key in [
    #     "institution_id",
    #     "available_products",
    #     "billed_products",
    #     "consented_products",
    #     "consented_data_scopes",
    #     "error",
    #     "update_type",
    #     "consent_expiration_time"
    # ]:
    #     print(f"{key}: {item.get(key)}")

    # print("\n--- Account Types ---")

    # for account in accounts:
    #     print(
    #         account.get("name"),
    #         account.get("type"),
    #         account.get("subtype")
    #     )

    # # 2. Get Investment Holdings (Specific to Fidelity/Investments)
    # print("\n--- Fetching Investment Holdings ---")
    # holdings_endpoint = f"{BASE_URL}/investments/holdings/get"
    # holdings_data = {
    #     "access_token": ACCESS_TOKEN,
    # }

    # try:
    #     response = requests.post(holdings_endpoint, headers=headers, json=holdings_data, timeout=30)
    #     response.raise_for_status()
    #     data = response.json()
    #     if dump_json:
    #         print("\n--- Raw /investments/holdings/get response ---")
    #         print(json.dumps(data, indent=2))
    #     holdings = data.get("holdings", [])
    #     securities = {security["security_id"]: security for security in data.get("securities", [])}
    #     account_map = {account["account_id"]: account for account in accounts}
    #     account_map.update({account["account_id"]: account for account in data.get("accounts", [])})
    #     print(f"HTTP status: {response.status_code}")
    #     print(f"Request ID: {data.get('request_id', 'N/A')}")
    #     print(f"Accounts returned: {len(data.get('accounts', []))}; "
    #           f"holdings: {len(holdings)}; securities: {len(securities)}")
    #     if not holdings:
    #         print("Plaid returned an empty holdings list. This does not establish that your accounts have no positions.")
    #     for holding in holdings:
    #         # Exclude zero-quantity positions but retain short positions and unknown quantities.
    #         if holding.get("quantity") == 0:
    #             continue
    #         account = account_map.get(holding.get("account_id"), {})
    #         security = securities.get(holding.get("security_id"), {})
    #         currency = holding.get("iso_currency_code") or holding.get("unofficial_currency_code") or "currency unavailable"
    #         def value(field):
    #             result = holding.get(field)
    #             return "N/A" if result is None else str(result)
    #         print(f"Account: {account.get('name', holding.get('account_id'))} ({account.get('subtype', 'unknown type')})")
    #         print(f"Security: {security.get('name') or holding.get('security_id')}")
    #         print(f"Symbol: {security.get('ticker_symbol') or 'N/A'}")
    #         print(f"Quantity: {value('quantity')}")
    #         print(f"Price: {value('institution_price')} {currency}")
    #         print(f"Market value: {value('institution_value')} {currency}")
    #         print(f"Cost basis: {value('cost_basis')} {currency}")
    #         print(f"Price as of: {holding.get('institution_price_as_of') or holding.get('institution_price_datetime') or 'N/A'}")
    #         print("-" * 30)
    # except requests.exceptions.RequestException as e:
    #     print(f"Error fetching holdings: {e}")
    #     if hasattr(e, 'response') and e.response is not None:
    #         print(e.response.text)

    #     raise SystemExit(1)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch Fidelity accounts and current investment positions.")
    parser.add_argument("--dump-json", action="store_true", help="Also print full Plaid responses (contains private financial data).")
    get_fidelity_accounts(dump_json=parser.parse_args().dump_json)
