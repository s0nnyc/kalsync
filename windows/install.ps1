<#
  kalsync – inštalácia pre Windows (bez práv správcu).
  Spustenie v priečinku projektu:
      powershell -ExecutionPolicy Bypass -File .\windows\install.ps1
  Voliteľne: -IntervalMinutes 60   (predvolene 30)
#>
param(
    [int]$IntervalMinutes = 30
)
$ErrorActionPreference = 'Stop'
$root    = Split-Path -Parent $PSScriptRoot
$appData = Join-Path $env:APPDATA 'kalsync'
$venv    = Join-Path $env:LOCALAPPDATA 'kalsync\venv'
$task    = 'kalsync'

function Find-Python {
    foreach ($cand in @(@('py', '-3'), @('python'))) {
        $exe = Get-Command $cand[0] -ErrorAction SilentlyContinue
        if (-not $exe) { continue }
        $chk = @($cand | Select-Object -Skip 1) + @('-c', 'import sys; print(sys.version_info >= (3, 10))')
        $ok = & $exe.Source @chk 2>$null
        if ($ok -eq 'True') { return @($exe.Source) + @($cand | Select-Object -Skip 1) }
    }
    throw 'Nenašiel som Python 3.10 alebo novší. Nainštaluj ho z https://www.python.org/downloads/windows/ (zaškrtni "Add python.exe to PATH") alebo z Microsoft Store a spusti skript znova.'
}

Write-Host '1/4 Hľadám Python...'
$py = Find-Python
$pyExe = $py[0]; $pyArgs = @($py | Select-Object -Skip 1)

Write-Host "2/4 Vytváram prostredie v $venv ..."
& $pyExe @pyArgs -m venv $venv
$vpy  = Join-Path $venv 'Scripts\python.exe'
$vpyw = Join-Path $venv 'Scripts\pythonw.exe'
& $vpy -m pip install --quiet --upgrade pip
& $vpy -m pip install --quiet $root
if ($LASTEXITCODE -ne 0) { throw 'Inštalácia balíka zlyhala.' }

Write-Host '3/4 Pripravujem konfiguráciu...'
New-Item -ItemType Directory -Force -Path $appData | Out-Null
$cfg = Join-Path $appData 'config.toml'
if (-not (Test-Path $cfg)) {
    Copy-Item (Join-Path $root 'config.example.toml') $cfg
    Write-Host "   Vytvorená: $cfg"
} else {
    Write-Host "   Ponechávam existujúcu: $cfg"
}

Write-Host "4/4 Registrujem úlohu '$task' v Plánovači úloh (každých $IntervalMinutes min, zatiaľ vypnutú)..."
$action  = New-ScheduledTaskAction -Execute $vpyw -Argument "-m kalsync -c `"$cfg`" run --notify" -WorkingDirectory $appData
$repeat  = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
             -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
             -RepetitionDuration (New-TimeSpan -Days 3650)
$logon   = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
             -StartWhenAvailable -MultipleInstances IgnoreNew `
             -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $task -Action $action -Trigger @($repeat, $logon) `
    -Settings $settings -Principal $principal -Description 'kalsync: bloky obsadenosti medzi kalendármi klientov' -Force | Out-Null
Disable-ScheduledTask -TaskName $task | Out-Null

# skratka na príkaz kalsync v tomto okne aj v nových oknách PowerShellu
$bin = Join-Path $venv 'Scripts'
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not ($userPath -split ';' | Where-Object { $_ -eq $bin })) {
    [Environment]::SetEnvironmentVariable('Path', "$userPath;$bin", 'User')
}
$env:Path = "$env:Path;$bin"

Write-Host ''
Write-Host 'Hotovo. Ďalšie kroky (v novom okne PowerShellu):'
Write-Host "  1) notepad `"$cfg`"            # nastav SMTP, zdroje a adresy"
Write-Host '  2) kalsync set-password         # heslo odosielacej schránky do Správcu poverení'
Write-Host '  3) kalsync outlook-accounts     # (ak používaš klasický Outlook) presné názvy účtov'
Write-Host '  4) kalsync check                # čo nástroj vidí a kde sú kolízie'
Write-Host '  5) kalsync test-mail ja@klient-a.sk --cancel'
Write-Host '  6) kalsync run --dry-run $env:TEMP\kalsync-skuska'
Write-Host "  7) Enable-ScheduledTask -TaskName $task    # zapne automatický beh"
