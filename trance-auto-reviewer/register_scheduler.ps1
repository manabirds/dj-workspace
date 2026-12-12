# Windows タスクスケジューラー登録スクリプト（Trance Auto-Reviewer 定期監視）
param(
    [int]$IntervalMinutes = 15,
    [string]$TaskName = "TranceAutoReviewer"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunnerScript = Join-Path $ScriptDir "run_reviewer.ps1"

if (-not (Test-Path $RunnerScript)) {
    Write-Error "run_reviewer.ps1 が見つかりません: $RunnerScript"
    exit 1
}

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunnerScript`" -GitCommit"

$Trigger = New-ScheduledTaskTrigger `
    -Once `
    -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
    -RepetitionDuration (New-TimeSpan -Days 3650)

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "dist/ と workspace/ の新規WAVを検知して Gemini API で自動添削し reports/ へ出力します" `
    -Force

Write-Host "タスクスケジューラー登録完了: $TaskName (毎 $IntervalMinutes 分)"
