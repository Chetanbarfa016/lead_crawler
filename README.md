# LeadPulse AI — Autonomous Lead Generation & Deep Web Crawler

An autonomous, AI-driven B2B Lead Generation & Deep Web Crawler built with **FastAPI**, **Playwright / HTTPX**, **BeautifulSoup4**, **DuckDuckGo / Serper**, **Google Gemini / Ollama**, and a real-time WebSocket dashboard UI.

## Features

1. **AI Seed Keyword Expansion & Continuous Discovery** (`keyword_expander.py`)
   - Expands a single seed keyword (e.g., `trading`) into 10–15 high-intent niche search queries via Google Gemini (`gemini-3.8-flash`), local Ollama, or offline heuristic expansion.
   - Continuously discovers new industry sub-niches from crawled company summaries until your target website limit is reached.
2. **Autonomous Search & Deduplicated URL Queue** (`search_engine.py`, `database.py`)
   - Searches generated queries via DuckDuckGo (`ddgs` + HTML fallback) or Serper API (`SERPER_API_KEY`).
   - Enforces strict root-domain deduplication in SQLite (`leads_data.db`) and automatically skips directories, encyclopedias, and social homepages (`wikipedia.org`, `facebook.com`, `youtube.com`, `justdial.com`, etc.).
3. **Deep Multi-Page Website Crawler** (`crawler.py`)
   - Concurrent async workers fetch the homepage and automatically discover & crawl prioritized internal pages (`/contact`, `/about`, `/team`, `/support`, `/privacy-policy`, footer links).
   - Uses fast `httpx` + `BeautifulSoup4` with automatic **Playwright** headless Chromium escalation for JavaScript-heavy SPAs or protected pages, rotating User-Agents, and per-domain rate limiting.
4. **Regex + AI Structured Detail Extractor** (`extractor.py`)
   - Extracts clean emails (filtering dummy/image/asset emails), Indian (`+91`) and international phone numbers, WhatsApp numbers & `wa.me` / `api.whatsapp.com` links, Instagram, LinkedIn, Facebook, YouTube, X (Twitter), and Telegram links, plus AI-summarized business overview & location/address.
5. **Real-Time Autopilot Dashboard & Exports** (`main.py`, `index.html`)
   - Live WebSocket activity stream, keyword pipeline chips, sortable & filterable live leads table, lead detail inspector modal, Start/Pause/Resume/Stop/Reset controls, and one-click **CSV** & **Excel (.xlsx)** downloads.

## Quick Start

```powershell
cd e:\lead_crawler
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\playwright install chromium
copy .env.example .env
# Optional: add GEMINI_API_KEY or SERPER_API_KEY in .env
.\.venv\Scripts\uvicorn main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser, enter a single seed keyword, choose your target website limit, and click **Start Autopilot**.

## Running on Another System (Portable Setup)

To move and run this project on another PC/laptop:

1. **Copy the project folder** (you can skip `.venv`, `__pycache__`, `.env`, and optionally `leads_data.db` if you want a clean database).
2. **Ensure Python 3.10+** is installed on the target machine (on Windows, check **"Add python.exe to PATH"** during installation).
3. **Run the one-step launcher** from inside the folder:
   - **Windows (Double-click or CMD):**
     ```cmd
     setup_and_run.bat
     ```
   - **Windows (PowerShell):**
     ```powershell
     .\setup_and_run.ps1
     ```
   - **Linux / macOS:**
     ```bash
     chmod +x setup_and_run.sh
     ./setup_and_run.sh
     ```

The setup script automatically creates `.venv`, installs all packages from `requirements.txt`, downloads Playwright Chromium, creates `.env` from `.env.example` (if missing), and starts the server at `http://127.0.0.1:8000`.

- Pass `--setup-only` (`-SetupOnly` in PowerShell) to install without starting the server.
- Pass `--reinstall` (`-Reinstall` in PowerShell) if you update dependencies or move a folder with an old `.venv`.

## Access via URL from Another System

### Option A: Same Wi-Fi / Office Network (LAN URL)
- Run `share_on_lan.bat` (or `.\setup_and_run.ps1 -Lan` / `./setup_and_run.sh --lan`).
- It binds the server to `0.0.0.0:8000` and prints your `Network URL` (e.g. `http://192.168.x.x:8000`).
- Open that URL from any other laptop, PC, or phone on the same network.
- If Windows Firewall blocks incoming connections, run once in Administrator PowerShell:
  ```powershell
  New-NetFirewallRule -DisplayName "LeadPulse AI 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
  ```

### Option B: Over the Internet (Anywhere via Public HTTPS URL)
1. Start LeadPulse AI locally (`setup_and_run.bat`).
2. In a second terminal, expose port `8000` using Cloudflare Tunnel (`cloudflared tunnel --url http://127.0.0.1:8000`) or ngrok (`ngrok http 8000`) to get a shareable `https://...` URL.
