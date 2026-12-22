"""Start the local dashboard; Plaid requests run only on explicit user actions."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess

import uvicorn


def tailscale_hosts():
    executable = shutil.which('tailscale')
    windows_candidates = [
        Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Tailscale' / 'tailscale.exe',
        Path('/mnt/c/Program Files/Tailscale/tailscale.exe'),
    ]
    for candidate in windows_candidates:
        if not executable and candidate.is_file():
            executable = str(candidate)
    if not executable:
        return []
    try:
        result = subprocess.run([executable, 'status', '--json'], capture_output=True,
                                text=True, timeout=10, check=True)
        status = json.loads(result.stdout)
        device = status.get('Self') or {}
        if status.get('BackendState') != 'Running' or not device.get('TailscaleIPs'):
            return []
        return [value.rstrip('.').lower() for value in
                [device.get('HostName'), device.get('DNSName'), *device.get('TailscaleIPs', [])]
                if value]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', help='Override listen address (default: all IPv4 interfaces with active Tailscale, otherwise localhost)')
    parser.add_argument('--port', type=int, default=5678)
    parser.add_argument('--allowed-host', action='append', default=[], help='Additional allowed hostname or IP; repeat as needed')
    args = parser.parse_args()
    hosts = tailscale_hosts()
    listen_host = args.host or ('0.0.0.0' if hosts else '127.0.0.1')
    configured = os.environ.get('PORTFOLIO_ALLOWED_HOSTS', '').split(',')
    os.environ['PORTFOLIO_ALLOWED_HOSTS'] = ','.join(
        sorted({h.strip().lower() for h in [socket.gethostname(), *hosts, *configured, *args.allowed_host] if h.strip()}))
    if listen_host in ('127.0.0.1', 'localhost', '::1'):
        print(f'Local access only: http://{listen_host if listen_host != "::1" else "[::1]"}:{args.port}', flush=True)
    else:
        print('Network access enabled. Restrict inbound port access to Tailscale in your firewall.', flush=True)
        for host in hosts:
            if ':' not in host:
                print(f'Tailscale URL: http://{host}:{args.port}', flush=True)
    uvicorn.run('portfolio.app:app', host=listen_host, port=args.port)

if __name__ == '__main__':
    main()
