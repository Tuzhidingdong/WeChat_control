param(
    [ValidateSet("manual", "scheduled", "collect")]
    [string]$Mode = "manual"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogRoot = Join-Path $RepoRoot "logs\launcher"
$RuntimeConfig = Join-Path $RepoRoot "config\windows_runtime.json"
New-Item -ItemType Directory -Force -Path $LogRoot | Out-Null

try {
    if (-not (Test-Path -LiteralPath $RuntimeConfig -PathType Leaf)) {
        throw "Windows runtime is not configured. Run scripts\Install_WeChat_Drafts_Task.ps1 once."
    }
    $Runtime = Get-Content -LiteralPath $RuntimeConfig -Raw -Encoding UTF8 | ConvertFrom-Json
    $Python = [string]$Runtime.python_executable
    if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw "Configured Python executable is missing: $Python"
    }
    if ($Runtime.opencode_cli_path) {
        $OpenCode = [string]$Runtime.opencode_cli_path
        if (-not (Test-Path -LiteralPath $OpenCode -PathType Leaf)) {
            throw "Configured OpenCode CLI executable is missing: $OpenCode"
        }
        $env:OPENCODE_CLI_PATH = $OpenCode
    }

    if ($Mode -eq "collect") {
        & $Python -X utf8 (Join-Path $PSScriptRoot "collect_failure_bundle.py")
    } else {
        & $Python -X utf8 (Join-Path $PSScriptRoot "windows_launcher.py") --mode $Mode
    }
    $Code = $LASTEXITCODE
    if ($null -eq $Code) { $Code = 2 }
    exit [int]$Code
}
catch {
    $Message = "[Bootstrap] " + $_.Exception.Message
    $Path = Join-Path $LogRoot "bootstrap-error.txt"
    Add-Content -LiteralPath $Path -Value ("[{0}] {1}" -f (Get-Date -Format o), $Message) -Encoding UTF8
    Write-Host $Message -ForegroundColor Red
    exit 2
}
