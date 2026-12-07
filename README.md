# LeadPulse AI — Autonomous Lead Generation & Deep Web Crawler

An autonomous, AI-driven B2B Lead Generation & Deep Web Crawler built with **FastAPI**, **Playwright / HTTPX**, **BeautifulSoup4**, **DuckDuckGo / Serper**, **Google Gemini / Ollama**, and a real-time **WebSocket** dashboard UI.

Works **100% free out of the box** (DuckDuckGo + Offline Heuristic mode), and optionally integrates with **Google Gemini**, **Local Ollama**, or **Serper.dev** for AI-powered keyword expansion, business summaries, and deeper search results.

---

## How It Works (Architecture)

```text
Seed Keyword
   │
   ▼
KeywordExpander (keyword_expander.py)  ──► Gemini / Ollama / Heuristic
   │
   ▼
SearchEngine (search_engine.py)        ──► DuckDuckGo / Serper (skips social/directories)
   │
   ▼
SQLite Queue & Dedup (database.py)     ──► leads_data.db (strict root-domain dedup)
   │
   ▼
DeepCrawler (crawler.py)               ──► Async HTTPX + Playwright fallback (/contact, /about, /team...)
   │
   ▼
LeadExtractor (extractor.py)           ──► Emails, Phones, WhatsApp, Socials, Address, Country, AI Summary
   │
   ▼
FastAPI + WebSocket UI (main.py + index.html) ──► Live Dashboard + CSV / Excel (.xlsx) Export
```

---

## What's Inside (Project Structure)

| File | Purpose |
| :--- | :--- |
| `main.py` | FastAPI backend (`app`), `AutopilotEngine` orchestrator, REST APIs, and `/ws` WebSocket broadcaster |
| `index.html` | Single-page real-time dashboard UI (dark/light mode, live feed, keyword chips, filters, sortable table, detail modal) |
| `keyword_expander.py` | `KeywordExpander` — expands seed keywords into 10–15 niche queries and continuously discovers sub-niches |
| `search_engine.py` | `SearchEngine` & `is_valid_lead_url` — searches DuckDuckGo (`ddgs` + HTML fallback) or Serper API and filters out directories/social homepages |
| `crawler.py` | `DeepCrawler` — async worker crawler using `httpx` + `BeautifulSoup4` with automatic headless Chromium escalation via Playwright |
| `extractor.py` | `LeadExtractor` — regex + AI extraction for emails, phones, WhatsApp links/numbers, social profiles, address, country, and summary |
| `database.py` | `Database`, `normalize_domain`, `infer_country` — thread-safe SQLite storage (`leads_data.db`), domain deduplication, and CSV/Excel exports |
| `test_pipeline.py` | Automated verification suite covering DB, exports, URL filtering, extraction, keyword expansion, FastAPI, and multi-page crawling |
| `requirements.txt` | Python package dependencies |
| `.env.example` | Optional environment variable template |
| `setup_and_run.bat` | One-click Windows CMD setup & launcher |
| `setup_and_run.ps1` | Windows PowerShell setup & launcher (`-Lan`, `-Port`, `-SetupOnly`, `-Reinstall`) |
| `setup_and_run.sh` | Linux / macOS bash setup & launcher (`--lan`, `--port=`, `--setup-only`, `--reinstall`) |
| `share_on_lan.bat` | Windows one-click launcher to share the dashboard over your local Wi-Fi / LAN |
| `.gitignore` | Excludes `.venv/`, `__pycache__/`, `.env`, and local `leads_data.db*` from Git |

---

## Features

1. **AI Seed Keyword Expansion & Continuous Discovery** (`keyword_expander.py`)
   - Expands a single seed keyword into 10–15 high-intent commercial queries via Google Gemini (`gemini-3.8-flash`), local Ollama, or offline heuristic expansion.
   - Continuously discovers new sub-niches from crawled company summaries until your target website limit (`25` up to `10,000` / `10K`) is reached.
   - Delete unwanted keywords directly from the **Autonomous Keyword Pipeline** UI (`DELETE /api/keywords/{id}`).
2. **Autonomous Search & Deduplicated URL Queue** (`search_engine.py`, `database.py`)
   - Searches via DuckDuckGo or Serper API (`SERPER_API_KEY`).
   - Enforces strict root-domain deduplication in SQLite (`leads_data.db`) and skips directories, encyclopedias, and social platforms (`wikipedia.org`, `facebook.com`, `youtube.com`, `justdial.com`, `indiamart.com`, etc.).
3. **Deep Multi-Page Website Crawler** (`crawler.py`)
   - Concurrent async workers crawl the homepage plus prioritized internal pages (`/contact`, `/about`, `/team`, `/support`, `/privacy-policy`, footer links).
   - Uses `httpx` + `BeautifulSoup4` with automatic **Playwright** headless Chromium fallback for JS-heavy SPAs.
4. **Regex + AI Structured Detail Extractor** (`extractor.py`, `database.py`)
   - Extracts clean emails (filtering asset/dummy emails), Indian (`+91`) and international phone numbers, WhatsApp numbers & `wa.me` links, social links (Instagram, LinkedIn, Facebook, YouTube, X, Telegram), business summary, physical address, and **auto-detected Country** (from AI, address hints, domain ccTLD, or phone code).
5. **Real-Time Autopilot Dashboard & Exports** (`main.py`, `index.html`)
   - Live WebSocket activity stream, keyword pipeline chips with delete buttons, sortable leads table, **General Search**, dedicated **Filter by Address**, and **Filter by Country** dropdown, lead inspector modal, Start/Pause/Resume/Stop/Reset controls, and one-click **CSV** & **Excel (`.xlsx`)** exports.

---

## System Prerequisites

Before setting up on a fresh machine, make sure you have:

- **Python 3.10 or higher** ([python.org/downloads](https://www.python.org/downloads/))
  - On **Windows**, check **"Add python.exe to PATH"** during installation.
- **Git** (if cloning from GitHub)
- **Internet connection** for the initial setup (`pip` packages + Playwright Chromium download)

---

## Setup & Run (Fresh System)

### 1. Clone the Repository

```bash
git clone https://github.com/Chetanbarfa016/lead_crawler.git
cd lead_crawler
```

### 2. Automatic One-Step Setup (Recommended)

- **Windows (Double-click or Command Prompt):**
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

On the first run, the script automatically:
1. Creates a `.venv` virtual environment
2. Installs all packages from `requirements.txt`
3. Downloads Playwright's Chromium browser
4. Copies `.env.example` to `.env` (if `.env` does not exist)
5. Starts the server at **`http://127.0.0.1:8000`**

**Useful launcher flags:**
- Setup only (without starting the server): `--setup-only` (`.bat`/`.sh`) or `-SetupOnly` (`.ps1`)
- Force reinstall dependencies: `--reinstall` (`.bat`/`.sh`) or `-Reinstall` (`.ps1`)
- Custom port (PowerShell / Bash): `.\setup_and_run.ps1 -Port 8080` or `./setup_and_run.sh --port=8080`

### 3. Manual Setup (Step-by-Step)

<details>
<summary>Windows (PowerShell) Manual Setup</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\playwright.exe install chromium
copy .env.example .env
.\.venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8000
```

</details>

<details>
<summary>Linux / macOS Manual Setup</summary>

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
# On headless Linux servers, you may also need system browser dependencies:
# sudo .venv/bin/playwright install-deps chromium
cp .env.example .env
.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000
```

</details>

Open **`http://127.0.0.1:8000`** in your browser, enter a **Seed Keyword**, choose your **Target Websites** limit (`25` to `10,000`), and click **Start Autopilot**.

---

## Optional Environment Configuration (`.env`)

All keys are optional — if omitted, LeadPulse AI runs free using DuckDuckGo search and offline heuristic / local Ollama extraction. Keys can also be entered directly in the dashboard UI.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | *(empty)* | Google Gemini API key for AI keyword expansion, business summary, and location extraction |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini model ID |
| `SERPER_API_KEY` | *(empty)* | Serper.dev Google Search API key (falls back to DuckDuckGo if blank) |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local Ollama server URL (auto-used if Gemini key is empty and Ollama is running) |
| `OLLAMA_MODEL` | `llama3.2` | Ollama model name |

---

## Access via URL from Another System

### Option A: Same Wi-Fi / Office Network (LAN URL)

- Run `share_on_lan.bat` (Windows), `.\setup_and_run.ps1 -Lan` (PowerShell), or `./setup_and_run.sh --lan` (Linux/macOS).
- This binds the server to `0.0.0.0:8000` and prints your `Network URL` (e.g., `http://192.168.x.x:8000`).
- Open that URL from any other laptop, PC, or mobile device on the same network.
- If Windows Firewall blocks incoming connections, allow port `8000` once in Administrator PowerShell:
  ```powershell
  New-NetFirewallRule -DisplayName "LeadPulse AI 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
  ```

### Option B: Over the Internet (Public HTTPS URL)

1. Start LeadPulse AI locally (`setup_and_run.bat` or `setup_and_run.sh`).
2. In another terminal, expose port `8000` with Cloudflare Tunnel or ngrok:
   ```bash
   cloudflared tunnel --url http://127.0.0.1:8000
   # or
   ngrok http 8000
   ```
3. Open the generated `https://...` URL on any device anywhere.

---

## API Endpoints Overview

| Method & Path | Description |
| :--- | :--- |
| `GET /` | Serves the live dashboard (`index.html`) |
| `WS /ws` | Real-time WebSocket stream (`init`, `status`, `activity`, `lead` events) |
| `GET /api/state` | Current engine status, stats, keywords, activity log, and leads snapshot |
| `POST /api/start` | Starts autopilot crawl (`seed_keyword`, `target_limit` 1–10000, `ai_provider`, `scraper_mode`, `concurrency`, `max_subpages`) |
| `POST /api/pause` / `POST /api/resume` | Pauses or resumes active crawl workers |
| `POST /api/stop` / `POST /api/reset` | Stops active tasks or resets database & queue |
| `DELETE /api/keywords/{keyword_id}` | Deletes a keyword from the pipeline |
| `GET /api/export/csv` / `GET /api/export/excel` | Downloads extracted leads as `.csv` or formatted `.xlsx` |

---

## Running Verification Tests

Run the automated test suite anytime after setup:

- **Windows:** `.\.venv\Scripts\python.exe test_pipeline.py`
- **Linux / macOS:** `.venv/bin/python test_pipeline.py`

---

## Troubleshooting

- **`python` is not recognized (Windows):** Reinstall Python 3.10+ and make sure **"Add python.exe to PATH"** is checked, then reopen your terminal.
- **PowerShell script execution blocked:** Run with bypass:
  `powershell -ExecutionPolicy Bypass -File .\setup_and_run.ps1`
- **Playwright browser missing on Linux:** Run `.venv/bin/playwright install chromium` and `sudo .venv/bin/playwright install-deps chromium`.
- **Port `8000` already in use:** Stop the existing process or run on another port (e.g. `.\setup_and_run.ps1 -Port 8080` or `.\.venv\Scripts\uvicorn.exe main:app --port 8080`).
