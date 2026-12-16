<#  kalsync – odinštalovanie. Konfigurácia v %APPDATA%\kalsync ostane, kým nepridáš -RemoveConfig.  #>
param([switch]$RemoveConfig)
$ErrorActionPreference = 'Continue'
Unregister-ScheduledTask -TaskName 'kalsync' -Confirm:$false -ErrorAction SilentlyContinue
$venv = Join-Path $env:LOCALAPPDATA 'kalsync'
Remove-Item -Recurse -Force $venv -ErrorAction SilentlyContinue
$bin = Join-Path $venv 'venv\Scripts'
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
[Environment]::SetEnvironmentVariable('Path', (($userPath -split ';' | Where-Object { $_ -and $_ -ne $bin }) -join ';'), 'User')
if ($RemoveConfig) { Remove-Item -Recurse -Force (Join-Path $env:APPDATA 'kalsync') -ErrorAction SilentlyContinue }
Write-Host 'kalsync je odinštalovaný.'
