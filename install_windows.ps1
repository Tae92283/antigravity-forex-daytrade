<#
.SYNOPSIS
    Installs the Antigravity Forex Daytrade Plugin on Windows (with MT5 support).
.DESCRIPTION
    1. Creates a local .venv and installs dependencies (including MetaTrader5 & FastAPI bridge).
    2. Initializes config.yaml and .env from templates if missing.
    3. Installs plugins/forex-daytrade into %USERPROFILE%\.gemini\config\plugins\forex-daytrade.
    4. Patches mcp_config.json and hooks.json to point directly to this repo's .venv\Scripts\python.exe.
#>

param(
    [string]$PythonExe = "python",
    [switch]$SkipMT5
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

Write-Host "=== Antigravity Forex Daytrade Plugin — Windows Installer ===" -ForegroundColor Cyan

# 1. Create virtualenv
$VenvDir = Join-Path $RepoRoot ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "[1/4] Creating Python virtual environment (.venv)..." -ForegroundColor Yellow
    & $PythonExe -m venv $VenvDir
}
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

# 2. Install package + dependencies
Write-Host "[2/4] Installing dependencies..." -ForegroundColor Yellow
& $VenvPip install --upgrade pip
if ($SkipMT5) {
    & $VenvPip install -e ".[bridge,dev]"
} else {
    & $VenvPip install -e ".[mt5,bridge,dev]"
}

# 3. Initialize config.yaml and .env
Write-Host "[3/4] Checking config.yaml and .env..." -ForegroundColor Yellow
$ConfigPath = Join-Path $RepoRoot "config.yaml"
if (-not (Test-Path $ConfigPath)) {
    Copy-Item (Join-Path $RepoRoot "config.example.yaml") $ConfigPath
    Write-Host "  Created config.yaml (default mode: dry_run, adapter: mock)" -ForegroundColor Green
}
$EnvPath = Join-Path $RepoRoot ".env"
if (-not (Test-Path $EnvPath)) {
    Copy-Item (Join-Path $RepoRoot ".env.example") $EnvPath
    Write-Host "  Created .env — fill in TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, and set MT5_ADAPTER=direct" -ForegroundColor Green
}

# 4. Install plugin into Antigravity global plugins directory
$PluginSrc = Join-Path $RepoRoot "plugins\forex-daytrade"
$PluginDst = Join-Path $env:USERPROFILE ".gemini\config\plugins\forex-daytrade"
Write-Host "[4/4] Installing Antigravity plugin to $PluginDst..." -ForegroundColor Yellow

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $PluginDst) | Out-Null
if (Test-Path $PluginDst) {
    Remove-Item -Recurse -Force $PluginDst
}
Copy-Item -Recurse -Force $PluginSrc $PluginDst

$DataDir = Join-Path $RepoRoot "data"
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

# Patch mcp_config.json with absolute .venv python path and config/data paths
$McpJsonPath = Join-Path $PluginDst "mcp_config.json"
$McpObj = @{
    mcpServers = @{
        "forex-daytrade" = @{
            command = $VenvPython
            args    = @("-m", "forex_daytrade.mcp_server")
            env     = @{
                PYTHONUTF8              = "1"
                FOREX_DAYTRADE_CONFIG   = $ConfigPath
                FOREX_DAYTRADE_DATA_DIR = $DataDir
            }
        }
    }
}
$McpObj | ConvertTo-Json -Depth 6 | Set-Content -Path $McpJsonPath -Encoding UTF8

# Patch hooks.json so PreToolUse runs with .venv python and shared data dir
$HooksJsonPath = Join-Path $PluginDst "hooks.json"
$HookCmd = "`"$VenvPython`" ./scripts/pre_order_guard.py --data-dir `"$DataDir`""
$HooksObj = @{
    "live-order-safety-gate" = @{
        enabled    = $true
        PreToolUse = @(
            @{
                matcher = ".*execute_order.*"
                hooks   = @(
                    @{
                        type    = "command"
                        command = $HookCmd
                        timeout = 10
                    }
                )
            }
        )
    }
}
$HooksObj | ConvertTo-Json -Depth 8 | Set-Content -Path $HooksJsonPath -Encoding UTF8

Write-Host ""
Write-Host "Installation complete!" -ForegroundColor Green
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "  1. Edit .env (set MT5_ADAPTER=direct, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)"
Write-Host "  2. Edit config.yaml (keep execution.mode=dry_run while testing, then switch to manual_confirm)"
Write-Host "  3. Restart Antigravity so it loads the 'forex-daytrade' plugin"
Write-Host "  4. Start Local Trade Guardian (0 LLM tokens) in a terminal:"
Write-Host "     & `"$VenvPython`" -m forex_daytrade.guardian" -ForegroundColor White
