# Registers a Windows Task Scheduler job so Shorts Bot runs automatically at logon.
# Run in PowerShell: .\install_task.ps1

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe  = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$TaskName   = "ShortsBot"

if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment python not found at $PythonExe"
    exit 1
}

$Action   = New-ScheduledTaskAction -Execute $PythonExe -Argument "main.py run" -WorkingDirectory $ProjectDir
$Trigger  = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -ExecutionTimeLimit (New-TimeSpan -Days 365)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Automated YouTube Game Shorts producer and daily publisher" `
    -Force

Write-Host "Registered Task Scheduler job '$TaskName'. Start it now with: Start-ScheduledTask -TaskName $TaskName"
