import json
from unittest.mock import patch

import pytest

import run_dashboard


@pytest.mark.parametrize('hosts,arguments,expected_host,expected_port', [
    ([], [], '127.0.0.1', 5678),
    (['100.64.0.1'], [], '0.0.0.0', 5678),
    (['100.64.0.1'], ['--host', '127.0.0.1'], '127.0.0.1', 5678),
    ([], ['--host', '0.0.0.0', '--port', '9000'], '0.0.0.0', 9000),
])
def test_launcher_binding(monkeypatch, hosts, arguments, expected_host, expected_port):
    monkeypatch.setenv('PORTFOLIO_ALLOWED_HOSTS', '')
    monkeypatch.setattr('sys.argv', ['run_dashboard.py', *arguments])
    with patch.object(run_dashboard, 'tailscale_hosts', return_value=hosts), patch.object(run_dashboard.uvicorn, 'run') as run:
        run_dashboard.main()
        run.assert_called_once_with('portfolio.app:app', host=expected_host, port=expected_port)


def test_missing_tailscale():
    with patch.object(run_dashboard.shutil, 'which', return_value=None), patch.object(run_dashboard.Path, 'is_file', return_value=False):
        assert run_dashboard.tailscale_hosts() == []


@pytest.mark.parametrize('state,expected', [('Running', ['alien', '100.64.0.1']), ('Stopped', [])])
def test_tailscale_state(state, expected):
    with patch.object(run_dashboard.shutil, 'which', return_value='tailscale'), patch.object(run_dashboard.subprocess, 'run') as run:
        run.return_value.stdout = json.dumps({'BackendState': state, 'Self': {'HostName': 'Alien', 'TailscaleIPs': ['100.64.0.1']}})
        assert run_dashboard.tailscale_hosts() == expected


@pytest.mark.parametrize('release,available,expected', [
    ('6.8.0-generic', ['/usr/bin/tailscale'], '/usr/bin/tailscale'),
    ('6.8.0-generic', ['/mnt/c/Program Files/Tailscale/tailscale.exe'], None),
    ('5.15.0-microsoft-standard-WSL2', ['/mnt/c/Program Files/Tailscale/tailscale.exe'],
     '/mnt/c/Program Files/Tailscale/tailscale.exe'),
    ('5.15.0-microsoft-standard-WSL2', ['/usr/bin/tailscale', '/mnt/c/Program Files/Tailscale/tailscale.exe'],
     '/usr/bin/tailscale'),
])
def test_linux_tailscale_discovery(monkeypatch, release, available, expected):
    monkeypatch.setattr(run_dashboard.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(run_dashboard.platform, 'release', lambda: release)
    monkeypatch.setattr(run_dashboard.shutil, 'which', lambda name: None)
    monkeypatch.setattr(run_dashboard.Path, 'is_file', lambda path: str(path) in available)
    monkeypatch.setattr(run_dashboard.os, 'access', lambda path, mode: True)
    with patch.object(run_dashboard.subprocess, 'run') as run:
        run.return_value.stdout = json.dumps({
            'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.1']}})
        assert run_dashboard.tailscale_hosts() == (['100.64.0.1'] if expected else [])
        if expected:
            assert run.call_args.args[0] == [expected, 'status', '--json']
        else:
            run.assert_not_called()
