param(
    [ValidateSet("manual", "scheduled", "preflight", "collect")]
    [string]$Mode = "manual"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogRoot = Join-Path $RepoRoot "logs\launcher"
$RuntimeConfig = Join-Path $RepoRoot "config\windows_runtime.json"
New-Item -ItemType Directory -Force -Path $LogRoot | Out-Null

try {
    $Runtime = $null
    if ($Mode -eq "collect") {
        # Diagnostics remain collectable even when the runtime config is missing or malformed.
        try {
            if (Test-Path -LiteralPath $RuntimeConfig -PathType Leaf) {
                $Runtime = Get-Content -LiteralPath $RuntimeConfig -Raw -Encoding UTF8 | ConvertFrom-Json
            }
        } catch {
            $Runtime = $null
        }
        $Python = if ($Runtime -and $Runtime.python_executable) {
            [string]$Runtime.python_executable
        } else {
            $PythonCommand = Get-Command python -CommandType Application -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if ($PythonCommand) { $PythonCommand.Source } else { "" }
        }
        if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
            throw "Python was not found to build the diagnostic bundle. Restore Python or set it on PATH."
        }
        & $Python -X utf8 (Join-Path $PSScriptRoot "collect_failure_bundle.py")
    } else {
        if (-not (Test-Path -LiteralPath $RuntimeConfig -PathType Leaf)) {
            throw "Windows runtime is not configured. Run scripts\Initialize_WeChat_Drafts.ps1 once."
        }
        $Runtime = Get-Content -LiteralPath $RuntimeConfig -Raw -Encoding UTF8 | ConvertFrom-Json
        $Python = [string]$Runtime.python_executable
        if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
            throw "Configured Python executable is missing: $Python. Re-run scripts\Initialize_WeChat_Drafts.ps1."
        }
        if ($Runtime.opencode_cli_path) {
            $OpenCode = [string]$Runtime.opencode_cli_path
            if (-not (Test-Path -LiteralPath $OpenCode -PathType Leaf)) {
                throw "Configured OpenCode CLI executable is missing: $OpenCode. Re-run scripts\Initialize_WeChat_Drafts.ps1."
            }
            $env:OPENCODE_CLI_PATH = $OpenCode
        }

        if ($Mode -eq "preflight") {
            & $Python -X utf8 (Join-Path $PSScriptRoot "run_autonomous.py") --preflight-only
        } else {
            & $Python -X utf8 (Join-Path $PSScriptRoot "windows_launcher.py") --mode $Mode
        }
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
