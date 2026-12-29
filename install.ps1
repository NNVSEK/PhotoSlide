<#
  PhotoSlide installer for Windows 10/11 / Server 2019+.
  Run in an elevated PowerShell from the repo folder:
      Set-ExecutionPolicy -Scope Process Bypass; .\install.ps1

  It installs the app, opens the two ports, syncs the clock, locks down the data folder and
  starts PhotoSlide. The admin account, 2FA, PIN and allowed IPs are set up afterwards in the
  admin console (web setup wizard) using the setup code printed at the end.
#>
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$AppDir = $PSScriptRoot
Write-Host "== PhotoSlide install ($AppDir) ==" -ForegroundColor Cyan

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "Please run this in PowerShell opened with 'Run as administrator'." -ForegroundColor Red
    exit 1
}

# Run Python and return ONLY its last stdout line (warnings go to stderr and are ignored).
function Invoke-Py([string]$Code) {
    $out = & $script:vpy -c $Code 2>$null
    if ($LASTEXITCODE -ne 0) { throw "Python step failed: $Code" }
    return (@($out) | Select-Object -Last 1).ToString().Trim()
}

# --- 1. Python 3.10+
$py = $null
foreach ($cand in @("py -3", "python")) {
    try {
        $v = & ([scriptblock]::Create("$cand -c `"import sys;print('%d%02d'%sys.version_info[:2])`"")) 2>$null
        if ($v -and [int]$v -ge 310) { $py = $cand; break }
    } catch {}
}
if (-not $py) {
    Write-Host "Python 3.10+ not found. Installing with winget..." -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --scope machine --accept-package-agreements --accept-source-agreements
    Write-Host "Python installed. Close this window, open a NEW PowerShell as administrator and run install.ps1 again." -ForegroundColor Yellow
    exit 1
}
Write-Host "Using: $py"

# --- 2. venv + packages
if (-not (Test-Path ".venv")) { & ([scriptblock]::Create("$py -m venv .venv")) }
$script:vpy = Join-Path $AppDir ".venv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip -q
& $vpy -m pip install -r requirements.txt -q
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
Write-Host "Python packages installed." -ForegroundColor Green

# --- 3. ports -> data\config.json (written by Python so it is always valid JSON)
New-Item -ItemType Directory -Force -Path data | Out-Null
$cfgOk = $false
if (Test-Path "data\config.json") {
    try { Get-Content data\config.json -Raw | ConvertFrom-Json | Out-Null; $cfgOk = $true } catch { Write-Host "data\config.json is invalid - recreating it." -ForegroundColor Yellow }
}
if (-not $cfgOk) {
    $sp = Read-Host "Slideshow port [8080]"; if ("$sp" -notmatch '^\d+$') { $sp = 8080 }
    $ap = Read-Host "Admin console port [8443]"; if ("$ap" -notmatch '^\d+$') { $ap = 8443 }
    Invoke-Py "import json; json.dump({'slideshow_port': $sp, 'admin_port': $ap}, open(r'data\config.json', 'w'), indent=2); print('ok')" | Out-Null
}
$sp = [int](Invoke-Py "from app.config import CONFIG; print(CONFIG['slideshow_port'])")
$ap = [int](Invoke-Py "from app.config import CONFIG; print(CONFIG['admin_port'])")
Write-Host "Ports: slideshow $sp, admin $ap"

# --- 4. Windows Firewall: open both ports on ALL profiles (PhotoSlide's allowlist decides who gets in)
Get-NetFirewallRule -DisplayName "PhotoSlide*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
try {
    New-NetFirewallRule -DisplayName "PhotoSlide Slideshow" -Direction Inbound -Protocol TCP -LocalPort $sp -Action Allow -Profile Any | Out-Null
    New-NetFirewallRule -DisplayName "PhotoSlide Admin" -Direction Inbound -Protocol TCP -LocalPort $ap -Action Allow -Profile Any | Out-Null
    Write-Host "Windows Firewall: ports $sp and $ap open (all network profiles)." -ForegroundColor Green
} catch {
    Write-Host "Could not create the firewall rules: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "You can repair them later from the admin console > System." -ForegroundColor Yellow
}

# --- 5. Clock: 2FA codes need the right time (time zone doesn't matter, real time does)
try {
    Set-Service w32time -StartupType Automatic
    Start-Service w32time -ErrorAction SilentlyContinue
    w32tm /config /manualpeerlist:"time.windows.com,0x9 pool.ntp.org,0x9" /syncfromflags:manual /update | Out-Null
    w32tm /resync /force | Out-Null
    Write-Host "Clock synced with internet time." -ForegroundColor Green
} catch { Write-Host "Clock sync failed: $($_.Exception.Message) - fix it later from the admin console > System." -ForegroundColor Yellow }

$tzNow = Get-TimeZone
Write-Host "Time zone: $($tzNow.Id) (from this computer)   Local time: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ForegroundColor Green
if ($tzNow.Id -eq "UTC" -or $tzNow.Id -like "*Coordinated Universal*") {
    Write-Host "This computer is on UTC. The admin console > System will suggest its real time zone (one-click change)." -ForegroundColor Yellow
}

# --- 5b. Lean server checkout: keep only the files a Windows server needs (dev tools, Linux files and docs removed).
#         Your development PC keeps the full repository. The updater keeps this list current.
try {
    $lean = Invoke-Py "from app import checkout; print(checkout.apply(force=True))"
    Write-Host "Server files: $lean" -ForegroundColor Green
} catch { Write-Host "Lean checkout skipped: $($_.Exception.Message)" -ForegroundColor Yellow }

# --- 6. Permissions. PhotoSlide runs as SYSTEM, so normal users must not be able to change its code
#        or read data\secret.key. Set the ACL on the folder itself, then make every file INHERIT it
#        (never strip inheritance from individual files - that left python.exe with no access, BUG-004).
$SYS = "*S-1-5-18"; $ADM = "*S-1-5-32-544"; $USR = "*S-1-5-32-545"
icacls "$AppDir" /inheritance:r /grant:r "${SYS}:(OI)(CI)F" "${ADM}:(OI)(CI)F" "${USR}:(OI)(CI)RX" /Q | Out-Null
icacls "$AppDir\*" /reset /T /C /Q | Out-Null
icacls "$AppDir\data" /inheritance:r /grant:r "${SYS}:(OI)(CI)F" "${ADM}:(OI)(CI)F" /Q | Out-Null
if (Get-ChildItem "$AppDir\data" -Force) { icacls "$AppDir\data\*" /reset /T /C /Q | Out-Null }
& $vpy -c "print('ok')" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Python can't run after setting permissions - run: icacls `"$AppDir`" /reset /T  and report this." }
Write-Host "Permissions: code read-only for normal users; data folder SYSTEM + Administrators only." -ForegroundColor Green

# --- 7. setup code for the web wizard (only while no admin exists)
$setupCode = Invoke-Py "from app import db, security; db.init(); print('' if db.query_one('SELECT 1 AS x FROM admins') else security.setup_code())"

# --- 8. start at boot as SYSTEM
$a = Read-Host "Start PhotoSlide automatically at boot (scheduled task as SYSTEM)? [Y/n]"
if ($a -notmatch '^[Nn]') {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*app.main*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    $action = New-ScheduledTaskAction -Execute $vpy -Argument "-m app.main" -WorkingDirectory $AppDir
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName "PhotoSlide" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    Start-ScheduledTask -TaskName "PhotoSlide"
    Start-Sleep -Seconds 4
    $listening = Get-NetTCPConnection -LocalPort $ap -State Listen -ErrorAction SilentlyContinue
    if ($listening) { Write-Host "PhotoSlide is running (scheduled task 'PhotoSlide')." -ForegroundColor Green }
    else { Write-Host "The task started but port $ap isn't listening yet. If it stays that way, run .\start.ps1 to see the error." -ForegroundColor Yellow }
    Write-Host "Note: running as SYSTEM, add NAS folders as the 'SMB share' type (with a username)." -ForegroundColor Yellow
} else {
    Write-Host "Start manually with: .\start.ps1"
}

# --- 9. summary
$ips = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } | Select-Object -ExpandProperty IPAddress
Write-Host ""
Write-Host "==================================================================" -ForegroundColor Cyan
foreach ($ip in $ips) {
    Write-Host "  Admin console : https://${ip}:$ap/"
    Write-Host "  Slideshow     : http://${ip}:$sp/"
}
if ($setupCode) {
    Write-Host ""
    Write-Host "  SETUP CODE    : $setupCode" -ForegroundColor Yellow
    Write-Host "  Open the admin console, enter this code, then create your admin, 2FA, PIN and allowed IPs."
    Write-Host "  (also in data\SETUP-CODE.txt - deleted automatically once setup is done)"
}
Write-Host "  The admin console uses a self-signed certificate - accept the browser warning once."
Write-Host "==================================================================" -ForegroundColor Cyan
