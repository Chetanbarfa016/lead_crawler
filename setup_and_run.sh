#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

FORCE_REINSTALL=0
SETUP_ONLY=0
PORT=8000
BIND_HOST="127.0.0.1"

for arg in "$@"; do
  case "$arg" in
    --reinstall) FORCE_REINSTALL=1 ;;
    --setup-only) SETUP_ONLY=1 ;;
    --lan) BIND_HOST="0.0.0.0" ;;
    --port=*) PORT="${arg#*=}" ;;
  esac
done

echo "=================================================="
echo "  LeadPulse AI - Portable Setup & Launcher (Unix)"
echo "=================================================="

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 (3.10+) is required."
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/4] Creating virtual environment (.venv)..."
  python3 -m venv .venv
fi

if [ "$FORCE_REINSTALL" -eq 1 ]; then
  rm -f .venv/.setup_done
fi

if [ ! -f ".venv/.setup_done" ]; then
  echo "[2/4] Installing Python dependencies..."
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt

  echo "[3/4] Installing Playwright Chromium browser..."
  .venv/bin/playwright install chromium
  echo "ok" > .venv/.setup_done
else
  echo "[OK] Dependencies already installed (pass --reinstall to force)."
fi

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  echo "[4/4] Creating .env from .env.example..."
  cp .env.example .env
fi

if [ "$SETUP_ONLY" -eq 1 ]; then
  echo "[DONE] Setup complete. Run ./setup_and_run.sh to start the server."
  exit 0
fi

echo "Starting LeadPulse AI at http://${BIND_HOST}:${PORT}"
exec .venv/bin/uvicorn main:app --host "$BIND_HOST" --port "$PORT"
