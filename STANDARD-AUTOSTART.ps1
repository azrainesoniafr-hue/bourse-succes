# Starts the whole bot after a Windows logon, in order: Ollama, MetaTrader 5, the MT5 bridge, Docker and its containers.
# What already runs is left alone, so it can be run at any time. Log: autostart.log. It never starts live trading.
#   .\STANDARD-AUTOSTART.ps1 -Install   registers the scheduled task (this user's logon + 45 s)
# A scheduled task and not the Startup folder: after a Windows Update restart Windows reopens the session locked, and the
# Startup folder waits for the unlock (2026-12-23: session at 03:00, Docker and the others at 07:46) while tasks run.
param([switch]$Install)

$task = 'TradingBot-Autostart'
$root = $PSScriptRoot

if ($Install) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -WorkingDirectory $root `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $trigger.Delay = 'PT45S'
    # Interactive: MT5 and Docker Desktop need the user's session. The battery defaults would skip the task on a laptop.
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
        -Description 'Trading bot: Ollama, MT5, MT5 bridge, then Docker (STANDARD-AUTOSTART.ps1)' -Force
    return
}

function Log([string]$text) {
    Add-Content -Path (Join-Path $root 'autostart.log') -Encoding utf8 -Value ('{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $text)
}

function Get-Json([string]$url) {   # $null when nothing answers
    try { Invoke-RestMethod -Uri $url -TimeoutSec 15 } catch { $null }
}

function Wait-For([string]$what, [int]$seconds, [scriptblock]$ready) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (-not (& $ready)) {
        if ($clock.Elapsed.TotalSeconds -gt $seconds) { Log "[FAIL] $what not ready after $seconds s"; return $false }
        Start-Sleep -Seconds 3
    }
    Log ('[OK] {0} ({1:N0} s)' -f $what, $clock.Elapsed.TotalSeconds)
    return $true
}

function Test-Docker { docker info --format '{{.ServerVersion}}' 2>$null | Out-Null; return $LASTEXITCODE -eq 0 }

function Start-Stack {
    $ok = $true

    if (-not (Get-Json 'http://localhost:11434/api/version')) {
        Start-Process "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
    }
    if (-not (Wait-For 'Ollama' 90 { Get-Json 'http://localhost:11434/api/version' })) { $ok = $false }

    if (-not (Get-Process terminal64 -ErrorAction SilentlyContinue)) {
        Start-Process "$env:ProgramFiles\MetaTrader 5\terminal64.exe"
    }
    if (-not (Wait-For 'MetaTrader 5' 60 { Get-Process terminal64 -ErrorAction SilentlyContinue })) { $ok = $false }

    if (-not (Get-Json 'http://localhost:5000/health')) {
        # the same window as STANDARD-LAUNCH.bat, so STANDARD-STOP.bat still closes it by its title
        $env:PATH = "$env:LOCALAPPDATA\Programs\Python\Python311;$env:PATH"
        Start-Process cmd.exe -WorkingDirectory $root -WindowStyle Minimized `
            -ArgumentList '/k "title MT5 Bridge Service && python mt5_bridge_service.py"'
    }
    # it logs in to MT5 before it listens; without the broker the containers start anyway and the AI pilot tries again
    if (-not (Wait-For 'MT5 bridge, connected to the broker' 240 { (Get-Json 'http://localhost:5000/health').mt5_terminal })) { $ok = $false }

    if (-not (Test-Docker) -and -not (Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue)) {
        Start-Process "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
    }
    if (-not (Wait-For 'Docker' 420 { Test-Docker })) { return $false }
    docker compose --project-directory $root up -d --no-recreate 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { Log "[FAIL] docker compose up: exit code $LASTEXITCODE"; $ok = $false }

    $health = { Get-Json 'http://localhost:8000/health' }
    if (-not (Wait-For 'Backend' 300 $health)) { return $false }
    if (-not (& $health).database.connected) {
        # MongoDB came more than 2 s after it: the backend then has no database until it is restarted
        Log '[WARN] Backend started before MongoDB: restarting it'
        docker restart trading-bot-backend 2>$null | Out-Null
        if (-not (Wait-For 'Backend with its database' 300 { (& $health).database.connected })) { $ok = $false }
    }
    # the balance route connects the backend to the bridge again when Docker was up before the bridge
    $linked = { Get-Json 'http://localhost:8000/api/mt5/balance' | Out-Null; (& $health).mt5.connected }
    if (-not (Wait-For 'Backend connected to MT5' 120 $linked)) { $ok = $false }
    return $ok
}

Log '--- start'
foreach ($attempt in 1..6) {
    if (Start-Stack) { Log '[OK] The whole stack is up'; exit 0 }
    Log "[WARN] Attempt $attempt incomplete, again in 5 minutes"
    Start-Sleep -Seconds 300
}
Log '[FAIL] Giving up'
exit 1
