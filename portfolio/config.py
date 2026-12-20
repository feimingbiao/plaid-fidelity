import os
from pathlib import Path
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent


def settings():
    # Read on each sync so a new Link authorization takes effect without restart.
    return {**os.environ, **{k: v for k, v in dotenv_values(ROOT / '.env').items() if v is not None}}


def database_path():
    return Path(settings().get('PORTFOLIO_DB', str(ROOT / 'data' / 'portfolio.sqlite3')))
