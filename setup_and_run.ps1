param(
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1",
    [switch]$Lan,
    [switch]$Reinstall,
    [switch]$SetupOnly
)

if ($Lan) {
    $BindHost = "0.0.0.0"
}

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  LeadPulse AI - Portable Setup & Launcher (PS)" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan

function Resolve-Python {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            & py -3 --version *> $null
            if ($LASTEXITCODE -eq 0) { return @("py", "-3") }
        } catch {}
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        try {
            & python --version *> $null
            if ($LASTEXITCODE -eq 0) { return @("python") }
        } catch {}
    }
    throw "Python 3.10+ is not installed or not in PATH. Install from https://www.python.org/downloads/ and check 'Add python.exe to PATH'."
}

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$venvPip = Join-Path $PSScriptRoot ".venv\Scripts\pip.exe"
$venvPlaywright = Join-Path $PSScriptRoot ".venv\Scripts\playwright.exe"
$venvUvicorn = Join-Path $PSScriptRoot ".venv\Scripts\uvicorn.exe"
$setupMarker = Join-Path $PSScriptRoot ".venv\.setup_done"

if (-not (Test-Path $venvPython)) {
    $pyCmd = Resolve-Python
    Write-Host "[1/4] Creating virtual environment (.venv)..." -ForegroundColor Yellow
    if ($pyCmd.Count -eq 2) {
        & $pyCmd[0] $pyCmd[1] -m venv .venv
    } else {
        & $pyCmd[0] -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
}

if ($Reinstall -and (Test-Path $setupMarker)) {
    Remove-Item -Force $setupMarker
}

if (-not (Test-Path $setupMarker)) {
    Write-Host "[2/4] Installing Python dependencies..." -ForegroundColor Yellow
    & $venvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }

    & $venvPip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Failed to install requirements.txt." }

    Write-Host "[3/4] Installing Playwright Chromium browser..." -ForegroundColor Yellow
    & $venvPlaywright install chromium
    if ($LASTEXITCODE -ne 0) { throw "Failed to install Playwright Chromium." }

    "ok" | Set-Content -Path $setupMarker -Encoding ASCII
} else {
    Write-Host "[OK] Dependencies already installed (use -Reinstall to force)." -ForegroundColor Green
}

if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
    Write-Host "[4/4] Creating .env from .env.example..." -ForegroundColor Yellow
    Copy-Item ".env.example" ".env"
}

if ($SetupOnly) {
    Write-Host "`n[DONE] Setup complete. Run .\setup_and_run.ps1 to start the server." -ForegroundColor Green
    exit 0
}

if ($BindHost -eq "0.0.0.0") {
    Write-Host "`nStarting LeadPulse AI for LAN access (port $Port)" -ForegroundColor Green
    Write-Host "  Local URL:   http://127.0.0.1:${Port}" -ForegroundColor Cyan
    $lanIps = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -ne "127.0.0.1" -and $_.PrefixOrigin -ne "WellKnown" } |
        Select-Object -ExpandProperty IPAddress
    foreach ($ip in $lanIps) {
        Write-Host "  Network URL: http://${ip}:${Port}" -ForegroundColor Cyan
    }
} else {
    Write-Host "`nStarting LeadPulse AI at http://${BindHost}:${Port}" -ForegroundColor Green
}
Write-Host "Press Ctrl+C to stop the server.`n" -ForegroundColor DarkGray
& $venvUvicorn main:app --host $BindHost --port $Port
