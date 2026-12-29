# Manual update (the admin console > System > Updates does the same with automatic rollback).
# Your photos, database and settings in data\ are kept; a settings backup is made first.
# Run from an elevated (Administrator) PowerShell.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$vpy = "$PSScriptRoot\.venv\Scripts\python.exe"
& $vpy -m app.cli backup
git -c safe.directory=* pull --ff-only
if ($LASTEXITCODE -ne 0) { throw "git pull failed" }
& $vpy -m pip install -r requirements.txt -q
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*app.main*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
if (Get-ScheduledTask -TaskName "PhotoSlide" -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName "PhotoSlide" -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName "PhotoSlide"
    Write-Host "Restarted the PhotoSlide task."
} else {
    Write-Host "Updated. Start with .\start.ps1"
}
