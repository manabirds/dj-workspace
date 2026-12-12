# Windows タスクスケジューラー / 手動実行用ラッパー
param(
    [switch]$AnalyzeOnly,
    [switch]$GitCommit,
    [switch]$GitPush,
    [switch]$Force,
    [switch]$IncludeFlp,
    [string]$File = "",
    [string]$OutputDir = "",
    [string]$Model = "gemini-3.8-flash",
    [string]$SecretProject = "777823448440",
    [string]$SecretName = "Gemini_VSC_for_free",
    [string]$GcloudAccount = "dj.manabirds@gmail.com"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $ScriptDir ".venv\Scripts\python.exe"
$ReviewerPy = Join-Path $ScriptDir "reviewer.py"
$LogDir = Join-Path $ScriptDir "logs"

if (-not (Test-Path $PythonExe)) {
    Write-Error "仮想環境が見つかりません: $PythonExe"
    exit 1
}

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

# GEMINI_API_KEY が未設定の場合、Secret Manager からメモリ上へ安全に取得（ログには出力しない）
if (-not $AnalyzeOnly -and [string]::IsNullOrWhiteSpace($env:GEMINI_API_KEY)) {
    $secretVal = & gcloud secrets versions access latest `
        --secret=$SecretName `
        --project=$SecretProject `
        --account=$GcloudAccount 2>$null
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($secretVal)) {
        Write-Error "Secret Manager ($SecretProject/$SecretName) からの API キー取得に失敗しました。"
        exit 1
    }
    $env:GEMINI_API_KEY = $secretVal.Trim()
}

$ArgsList = @($ReviewerPy, "--model", $Model)
if ($AnalyzeOnly) { $ArgsList += "--analyze-only" }
if ($GitCommit) { $ArgsList += "--git-commit" }
if ($GitPush) { $ArgsList += "--git-push" }
if ($Force) { $ArgsList += "--force" }
if ($IncludeFlp) { $ArgsList += "--include-flp" }
if (-not [string]::IsNullOrWhiteSpace($File)) { $ArgsList += @("--file", $File) }
if (-not [string]::IsNullOrWhiteSpace($OutputDir)) { $ArgsList += @("--output-dir", $OutputDir) }

$Timestamp = Get-Date -Format "yyyyMMdd"
$LogFile = Join-Path $LogDir "reviewer_$Timestamp.log"

"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Starting reviewer.py (model=$Model)" | Out-File -FilePath $LogFile -Append -Encoding utf8
$ErrorActionPreference = "Continue"
& $PythonExe @ArgsList 2>&1 | ForEach-Object {
    $line = $_.ToString()
    Write-Host $line
    $line | Out-File -FilePath $LogFile -Append -Encoding utf8
}
exit $LASTEXITCODE
