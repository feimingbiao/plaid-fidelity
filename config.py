"""Oracle configuration shared by the dashboard and command-line importers."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent


def settings():
    # Match the Plaid configuration: .env takes precedence and is reread.
    return {**os.environ, **{k: v for k, v in dotenv_values(BASE_DIR / '.env').items() if v is not None}}


@dataclass(frozen=True)
class Settings:
    oracle_user: str
    oracle_password: str = field(repr=False)
    oracle_service: str
    oracle_wallet_path: str = ''
    oracle_wallet_password: str = field(default='', repr=False)
    oracle_use_thick_client: bool = False
    oracle_client_lib_dir: str = ''
    oracle_table_prefix: str = 'PF_'


def get_settings() -> Settings:
    env = settings()
    platform = 'WINDOWS' if os.name == 'nt' else 'LINUX'
    wallet = env.get(f'ORACLE_WALLET_PATH_{platform}') or env.get('ORACLE_WALLET_PATH', '')
    prefix = env.get('ORACLE_TABLE_PREFIX', 'PF_').strip().upper() or 'PF_'
    # Keep all table identifiers within Oracle's traditional 30-byte limit.
    if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,10}', prefix):
        raise ValueError('ORACLE_TABLE_PREFIX must start with a letter and contain 1–11 ASCII letters, digits or underscores')
    return Settings(
        oracle_user=env.get('ORACLE_USER', '').strip(),
        oracle_password=env.get('ORACLE_PASSWORD', ''),
        oracle_service=(env.get('ORACLE_SERVICE') or env.get('ORACLE_DSN', '')).strip(),
        oracle_wallet_path=os.path.expanduser(os.path.expandvars(wallet.strip())),
        oracle_wallet_password=env.get('ORACLE_WALLET_PASSWORD', ''),
        oracle_use_thick_client=env.get('ORACLE_USE_THICK_CLIENT', '').strip().lower() in {'1', 'true', 'yes', 'on'},
        oracle_client_lib_dir=os.path.expanduser(os.path.expandvars(env.get('ORACLE_CLIENT_LIB_DIR', '').strip())),
        oracle_table_prefix=prefix,
    )
