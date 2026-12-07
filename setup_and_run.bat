@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   LeadPulse AI - Portable Setup ^& Launcher (CMD)
echo ==================================================

set "FORCE_REINSTALL=0"
set "SETUP_ONLY=0"
set "BIND_HOST=127.0.0.1"
for %%A in (%*) do (
    if /I "%%~A"=="--reinstall" set "FORCE_REINSTALL=1"
    if /I "%%~A"=="--setup-only" set "SETUP_ONLY=1"
    if /I "%%~A"=="--lan" set "BIND_HOST=0.0.0.0"
)

set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 --version >nul 2>&1
    if !errorlevel!==0 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    where python >nul 2>&1
    if !errorlevel!==0 (
        python --version >nul 2>&1
        if !errorlevel!==0 set "PY_CMD=python"
    )
)

if not defined PY_CMD (
    echo [ERROR] Python 3.10+ is not installed or not in PATH.
    echo Download Python from: https://www.python.org/downloads/
    echo Tip: Check "Add python.exe to PATH" during installation.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating virtual environment .venv...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv.
        pause
        exit /b 1
    )
)

if "%FORCE_REINSTALL%"=="1" (
    if exist ".venv\.setup_done" del /f /q ".venv\.setup_done"
)

if not exist ".venv\.setup_done" (
    echo [2/4] Installing Python dependencies from requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    if errorlevel 1 (
        echo [ERROR] Failed to upgrade pip.
        pause
        exit /b 1
    )
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install requirements.
        pause
        exit /b 1
    )

    echo [3/4] Installing Playwright Chromium browser...
    ".venv\Scripts\playwright.exe" install chromium
    if errorlevel 1 (
        echo [ERROR] Failed to install Playwright Chromium.
        pause
        exit /b 1
    )
    echo ok> ".venv\.setup_done"
) else (
    echo [OK] Virtual environment and dependencies already installed.
)

if not exist ".env" (
    if exist ".env.example" (
        echo [4/4] Creating .env from .env.example...
        copy /Y ".env.example" ".env" >nul
    )
)

if "%SETUP_ONLY%"=="1" (
    echo.
    echo [DONE] Setup complete. Run setup_and_run.bat anytime to start the server.
    exit /b 0
)

echo.
if "%BIND_HOST%"=="0.0.0.0" (
    echo Starting LeadPulse AI for LAN access on port 8000...
    echo Local URL:   http://127.0.0.1:8000
    for /f "tokens=2 delims=:" %%I in ('ipconfig ^| findstr /C:"IPv4 Address"') do (
        for /f "tokens=* delims= " %%J in ("%%I") do echo Network URL: http://%%J:8000
    )
) else (
    echo Starting LeadPulse AI server at http://127.0.0.1:8000 ...
)
echo Press Ctrl+C in this window to stop the server.
echo.
".venv\Scripts\uvicorn.exe" main:app --host %BIND_HOST% --port 8000
if errorlevel 1 (
    echo [ERROR] Server stopped unexpectedly.
    pause
    exit /b 1
)
