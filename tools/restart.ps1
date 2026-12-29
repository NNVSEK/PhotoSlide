# Started by Photo Slide's updater through its own short-lived scheduled task ("PhotoSlide Restart").
# Waits until the old PhotoSlide task instance has fully exited, then starts the PhotoSlide task again,
# so Windows keeps managing the new version (and restarts it after reboots).
Start-Sleep -Seconds 2
for ($i = 0; $i -lt 60; $i++) {
    if ((Get-ScheduledTask -TaskName PhotoSlide).State -ne 'Running') { break }
    Start-Sleep -Seconds 1
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*app.main*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1
Start-ScheduledTask -TaskName PhotoSlide
