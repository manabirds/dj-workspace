$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Config = Get-Content -Path (Join-Path $ScriptDir "config.json") -Raw | ConvertFrom-Json

$TaskName = "DJ_Inbox_Watcher"
$PythonwExe = Join-Path $ScriptDir ".venv\Scripts\pythonw.exe"
$WatcherPy = Join-Path $ScriptDir "watch_dj_inbox.py"
$WorkDir = $Config.work_dir

$Action = New-ScheduledTaskAction -Execute $PythonwExe -Argument "`"$WatcherPy`"" -WorkingDirectory $WorkDir
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -Hidden

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Silent Drive Inbox Watcher for dj-workspace" -Force | Out-Null

Get-ScheduledTask -TaskName $TaskName | Select-Object TaskName, State
