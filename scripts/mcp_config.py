"""Print an AnythingLLM MCP configuration using this Python interpreter."""
import argparse
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--wsl', action='store_true', help='For Windows AnythingLLM launching this environment via wsl.exe')
parser.add_argument('--distro', help='Optional WSL distribution name')
args = parser.parse_args()
script = str(Path(__file__).resolve().parents[1] / 'portfolio_mcp.py')
command = sys.executable
arguments = [script]
if args.wsl:
    arguments = (['-d', args.distro] if args.distro else []) + ['--exec', command, script]
    command = 'wsl.exe'
print(json.dumps({'mcpServers': {'fidelity-portfolio': {'command': command, 'args': arguments}}}, indent=2))
