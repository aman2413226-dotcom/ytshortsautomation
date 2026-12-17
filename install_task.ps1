# Registers Windows Task Scheduler jobs so Shorts Bot (producer/publisher + Telegram
# review listener) runs automatically in the background at logon.
# Run in PowerShell: .\install_task.ps1

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW    = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
$PythonExe  = if (Test-Path $PythonW) { $PythonW } else { Join-Path $ProjectDir ".venv\Scripts\python.exe" }

if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment python not found at $PythonExe"
    exit 1
}

$Trigger  = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -ExecutionTimeLimit (New-TimeSpan -Days 365)

$Jobs = @(
    @{ Name = "ShortsBot";       Args = "main.py run";        Desc = "Automated YouTube Game Shorts producer and daily publisher" },
    @{ Name = "ShortsBotReview"; Args = "main.py review-bot"; Desc = "Telegram Approve/Reject/Edit Title listener for Shorts Bot" }
)

foreach ($Job in $Jobs) {
    $Action = New-ScheduledTaskAction -Execute $PythonExe -Argument $Job.Args -WorkingDirectory $ProjectDir
    Register-ScheduledTask `
        -TaskName $Job.Name `
        -Action $Action `
        -Trigger $Trigger `
        -Settings $Settings `
        -Description $Job.Desc `
        -Force | Out-Null
    Write-Host "Registered Task Scheduler job '$($Job.Name)' ($($Job.Args))"
}

Write-Host ""
Write-Host "Start both now with:"
Write-Host "  Start-ScheduledTask -TaskName ShortsBot"
Write-Host "  Start-ScheduledTask -TaskName ShortsBotReview"
