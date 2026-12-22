# Run in Windows PowerShell as Administrator. Re-run if the WSL IP changes.
param([string]$Distro = 'Ubuntu')
$ErrorActionPreference = 'Stop'
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open Windows PowerShell as Administrator, then run this script.'
}
$tailscale = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
$tailIP = (& $tailscale ip -4 | Select-Object -First 1).Trim()
if ($LASTEXITCODE -ne 0 -or $tailIP -notmatch '^100\.') { throw 'Could not find the Tailscale IPv4 address.' }
$wslOutput = & wsl.exe -d $Distro -- hostname -I
if ($LASTEXITCODE -ne 0) { throw 'Could not find the WSL address.' }
$wslIP = ($wslOutput.Trim() -split '\s+' | Where-Object { $_ -match '^\d+\.\d+\.\d+\.\d+$' } | Select-Object -First 1)
if (-not $wslIP) { throw 'No WSL IPv4 address found.' }
& netsh.exe interface portproxy add v4tov4 "listenaddress=$tailIP" listenport=5678 "connectaddress=$wslIP" connectport=5678
if ($LASTEXITCODE -ne 0) { throw 'Failed to configure port forwarding.' }
$ruleName = 'Fidelity Dashboard - Tailscale'
Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort 5678 -LocalAddress $tailIP -RemoteAddress '100.64.0.0/10' -Profile Any | Out-Null
Write-Host "Dashboard forwarding enabled: http://${tailIP}:5678 -> ${wslIP}:5678"
Write-Host 'Keep run_dashboard.py running in WSL. Re-run this script if the WSL address changes.'
