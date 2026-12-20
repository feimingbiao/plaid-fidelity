import os
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

response = requests.post(
    "https://production.plaid.com/link/token/create",
    json={
        "client_id": os.environ["PLAID_CLIENT_ID"],
        "secret": os.environ["PLAID_SECRET"],
        "client_name": "Personal Portfolio",
        "user": {"client_user_id": "personal-user-1"},
        "products": ["investments"],
        "country_codes": ["US"],
        "language": "en",
    },
    timeout=30,
)
response.raise_for_status()
print(response.json()["link_token"])
