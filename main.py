"""FastAPI backend, WebSocket real-time broadcaster, and autonomous Lead-Gen Orchestrator."""

from __future__ import annotations

import asyncio
import os
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set

from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from crawler import DeepCrawler
from database import Database
from extractor import LeadExtractor
from keyword_expander import KeywordExpander
from search_engine import SearchEngine

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class StartCrawlRequest(BaseModel):
    seed_keyword: str = Field(..., min_length=1, max_length=120)
    target_limit: int = Field(default=50, ge=1, le=10000)
    ai_provider: str = Field(default="auto")  # auto | gemini | ollama | heuristic
    scraper_mode: str = Field(default="hybrid")  # hybrid | playwright | httpx
    concurrency: int = Field(default=4, ge=1, le=12)
    max_subpages: int = Field(default=5, ge=0, le=12)
    fresh_start: bool = Field(default=True)
    gemini_api_key: Optional[str] = None
    serper_api_key: Optional[str] = None
    ollama_model: Optional[str] = None


class ConnectionManager:
    """Broadcasts live JSON events to all connected dashboard WebSocket clients."""

    def __init__(self) -> None:
        self._connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._connections.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(ws)

    async def broadcast(self, message: Dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._connections)
        dead: List[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)


class AutopilotEngine:
    """Coordinates AI keyword expansion, search discovery, deep crawling, and extraction."""

    def __init__(self, db: Database, ws_manager: ConnectionManager) -> None:
        self.db = db
        self.ws = ws_manager

        self.status: str = "idle"  # idle | running | paused | completed | stopped | error
        self.seed_keyword: str = ""
        self.target_limit: int = 50
        self.ai_provider: str = "auto"
        self.scraper_mode: str = "hybrid"
        self.concurrency: int = 4
        self.active_workers: int = 0

        self._pause_event = asyncio.Event()
        self._pause_event.set()
        self._stop_requested = False
        self._lead_save_lock = asyncio.Lock()
        self._discovery_lock = asyncio.Lock()

        self._tasks: List[asyncio.Task] = []
        self._known_domains: Set[str] = set()
        self._activity_log: Deque[Dict[str, str]] = deque(maxlen=250)

        self._expander = KeywordExpander()
        self._search_engine = SearchEngine()
        self._crawler = DeepCrawler()
        self._extractor = LeadExtractor()

    async def log(self, level: str, message: str) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%H:%M:%S"),
            "level": level,
            "message": message,
        }
        self._activity_log.appendleft(entry)
        await self.ws.broadcast({"type": "activity", "entry": entry})

    def snapshot(self) -> Dict[str, Any]:
        stats = self.db.get_stats()
        stats["active_workers"] = self.active_workers
        return {
            "status": self.status,
            "seed_keyword": self.seed_keyword,
            "target_limit": self.target_limit,
            "ai_provider": self.ai_provider,
            "scraper_mode": self.scraper_mode,
            "concurrency": self.concurrency,
            "stats": stats,
            "keywords": self.db.list_keywords(),
            "activity": list(self._activity_log)[:100],
            "leads": self.db.list_leads(limit=10000),
            "env_has_gemini": bool(os.getenv("GEMINI_API_KEY", "").strip()),
            "env_has_serper": bool(os.getenv("SERPER_API_KEY", "").strip()),
        }

    async def _broadcast_state_update(self) -> None:
        stats = self.db.get_stats()
        stats["active_workers"] = self.active_workers
        await self.ws.broadcast(
            {
                "type": "status",
                "status": self.status,
                "seed_keyword": self.seed_keyword,
                "target_limit": self.target_limit,
                "stats": stats,
                "keywords": self.db.list_keywords(),
            }
        )

    async def start(self, req: StartCrawlRequest) -> Dict[str, Any]:
        if self.status in ("running", "paused"):
            await self.stop()

        if req.fresh_start:
            self.db.reset_all()
            self._activity_log.clear()
        else:
            self.db.requeue_in_progress()

        self.seed_keyword = req.seed_keyword.strip()
        self.target_limit = req.target_limit
        self.ai_provider = req.ai_provider
        self.scraper_mode = req.scraper_mode
        self.concurrency = req.concurrency
        self._stop_requested = False
        self._pause_event.set()
        self.active_workers = 0

        gemini_key = (req.gemini_api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        serper_key = (req.serper_api_key or os.getenv("SERPER_API_KEY") or "").strip()
        ollama_model = (req.ollama_model or os.getenv("OLLAMA_MODEL") or "llama3.2").strip()

        self._expander = KeywordExpander(gemini_api_key=gemini_key, ollama_model=ollama_model)
        self._search_engine = SearchEngine(serper_api_key=serper_key)
        self._crawler = DeepCrawler(max_subpages=req.max_subpages, scraper_mode=req.scraper_mode)
        self._extractor = LeadExtractor(gemini_api_key=gemini_key, ollama_model=ollama_model)

        self._known_domains = self.db.get_known_domains()
        self.status = "running"

        await self.log(
            "system",
            f"Autopilot started for seed '{self.seed_keyword}' (Target: {self.target_limit} websites, Mode: {self.scraper_mode}).",
        )
        await self._broadcast_state_update()

        orchestrator = asyncio.create_task(self._run_autopilot(), name="autopilot-main")
        self._tasks = [orchestrator]
        return {"ok": True, "status": self.status}

    async def _run_autopilot(self) -> None:
        try:
            # Step 1: Seed + AI Keyword Expansion
            self.db.add_keyword(self.seed_keyword, origin="seed")
            await self.log("ai", f"Expanding seed keyword '{self.seed_keyword}' into high-intent niches...")
            expanded, provider_used = await self._expander.expand_seed(
                self.seed_keyword, provider=self.ai_provider, target_count=12
            )
            added = self.db.add_keywords_bulk(expanded, origin="expanded")
            await self.log(
                "ai",
                f"Generated {len(added)} related keywords via {provider_used}: {', '.join(added[:6])}{'...' if len(added) > 6 else ''}",
            )
            await self._broadcast_state_update()

            # Step 2: Launch Search Feeder + Concurrent Deep Crawler Workers
            feeder_task = asyncio.create_task(self._search_feeder_loop(), name="search-feeder")
            worker_tasks = [
                asyncio.create_task(self._crawler_worker_loop(i + 1), name=f"worker-{i + 1}")
                for i in range(self.concurrency)
            ]
            self._tasks.extend([feeder_task, *worker_tasks])

            await asyncio.gather(feeder_task, *worker_tasks, return_exceptions=True)

            if self._stop_requested:
                self.status = "stopped"
                await self.log("warn", "Crawler stopped by user.")
            else:
                stats = self.db.get_stats()
                self.status = "completed"
                await self.log(
                    "success",
                    f"Autopilot finished! Collected {stats['leads_count']}/{self.target_limit} leads ({stats['emails_found']} emails, {stats['whatsapp_found']} WhatsApp).",
                )
        except asyncio.CancelledError:
            self.status = "stopped"
        except Exception as exc:
            self.status = "error"
            await self.log("error", f"Autopilot error: {exc}")
        finally:
            self.active_workers = 0
            await self._crawler.close()
            await self._broadcast_state_update()

    async def _search_feeder_loop(self) -> None:
        consecutive_empty = 0
        while not self._stop_requested:
            await self._pause_event.wait()
            if self._stop_requested:
                break

            stats = self.db.get_stats()
            if stats["leads_count"] >= self.target_limit:
                break

            remaining_needed = self.target_limit - stats["leads_count"]
            queued_now = stats["queued_urls"]

            # Keep buffer of queued URLs ahead of workers
            if queued_now >= max(20, min(500, remaining_needed * 2)):
                await asyncio.sleep(1.5)
                continue

            kw_row = self.db.claim_next_keyword()
            if kw_row is None:
                # Continuous Keyword Discovery when queue gets low
                async with self._discovery_lock:
                    kw_row = self.db.claim_next_keyword()
                    if kw_row is None:
                        existing = {k["keyword"] for k in self.db.list_keywords()}
                        recent_leads = self.db.list_leads(limit=15)
                        summaries = [
                            f"{ld['website_name']}: {ld['business_summary']}"
                            for ld in recent_leads
                            if ld.get("business_summary")
                        ]
                        if not summaries:
                            summaries = [self.seed_keyword]
                        new_kws, provider_used = await self._expander.discover_from_context(
                            self.seed_keyword,
                            summaries,
                            existing,
                            provider=self.ai_provider,
                            target_count=8,
                        )
                        added = self.db.add_keywords_bulk(new_kws, origin="discovered")
                        if added:
                            await self.log(
                                "ai",
                                f"Continuous discovery ({provider_used}) added {len(added)} fresh keywords: {', '.join(added[:4])}...",
                            )
                            await self._broadcast_state_update()
                            kw_row = self.db.claim_next_keyword()

            if kw_row is None:
                consecutive_empty += 1
                if consecutive_empty >= 5 and self.db.count_queued_urls() == 0:
                    await self.log("warn", "No further keywords or URLs to discover.")
                    break
                await asyncio.sleep(2.0)
                continue

            consecutive_empty = 0
            kw_text = kw_row["keyword"]
            await self.log("search", f"Searching web for '{kw_text}'...")
            items = await self._search_engine.search_keyword(
                kw_text,
                self._known_domains,
                max_results=25,
                log_cb=self.log,
            )
            inserted = self.db.enqueue_urls(items)
            self.db.mark_keyword_done(kw_row["id"], inserted)
            await self._broadcast_state_update()

    async def _crawler_worker_loop(self, worker_id: int) -> None:
        idle_ticks = 0
        while not self._stop_requested:
            await self._pause_event.wait()
            if self._stop_requested:
                break

            stats = self.db.get_stats()
            if stats["leads_count"] >= self.target_limit:
                break

            item = self.db.claim_next_url()
            if item is None:
                idle_ticks += 1
                # Exit if search feeder has also finished and queue is empty
                feeder_done = any(
                    t.get_name() == "search-feeder" and t.done() for t in self._tasks
                )
                if feeder_done and self.db.count_queued_urls() == 0:
                    break
                if idle_ticks > 60 and self.db.count_queued_urls() == 0:
                    break
                await asyncio.sleep(0.8)
                continue

            idle_ticks = 0
            self.active_workers += 1
            await self._broadcast_state_update()

            queue_id = item["id"]
            url = item["url"]
            domain = item["domain"]
            source_kw = item["source_keyword"]

            try:
                async def on_subpage(msg: str) -> None:
                    await self.log("crawl", msg)

                site_data = await self._crawler.crawl_website(url, progress_cb=on_subpage)
                if site_data is None or not site_data.combined_text:
                    self.db.mark_url_status(queue_id, "failed", "Empty or unreachable site")
                    await self.log("warn", f"Skipped {domain} (unreachable or empty content)")
                    continue

                lead_payload = await self._extractor.extract_lead(
                    site_data, source_keyword=source_kw, provider=self.ai_provider
                )

                # Save lead atomically while respecting target_limit
                saved_lead: Optional[Dict[str, Any]] = None
                async with self._lead_save_lock:
                    current_stats = self.db.get_stats()
                    if current_stats["leads_count"] < self.target_limit and not self._stop_requested:
                        saved_lead = self.db.save_lead(lead_payload)

                if saved_lead:
                    self.db.mark_url_status(queue_id, "done")
                    # Feed any AI-discovered keywords into continuous discovery queue
                    disc = saved_lead.get("discovered_keywords") or []
                    if disc:
                        self.db.add_keywords_bulk(disc, origin="discovered")

                    e_cnt = len(saved_lead["emails"])
                    p_cnt = len(saved_lead["phones"])
                    w_cnt = max(
                        len(saved_lead["whatsapp_numbers"]),
                        len(saved_lead["whatsapp_links"]),
                    )
                    await self.log(
                        "success",
                        f"[{domain}] Found {e_cnt} email(s), {p_cnt} phone(s), {w_cnt} WhatsApp ({saved_lead['pages_crawled']} pages).",
                    )

                    new_stats = self.db.get_stats()
                    new_stats["active_workers"] = self.active_workers
                    await self.ws.broadcast(
                        {
                            "type": "lead",
                            "lead": saved_lead,
                            "stats": new_stats,
                            "keywords": self.db.list_keywords(),
                        }
                    )
                else:
                    self.db.mark_url_status(queue_id, "done")
            except Exception as exc:
                self.db.mark_url_status(queue_id, "failed", str(exc))
                await self.log("error", f"Error crawling {domain}: {exc}")
            finally:
                self.active_workers = max(0, self.active_workers - 1)
                await self._broadcast_state_update()

    async def pause(self) -> Dict[str, Any]:
        if self.status == "running":
            self._pause_event.clear()
            self.status = "paused"
            await self.log("warn", "Crawler paused by user.")
            await self._broadcast_state_update()
        return {"ok": True, "status": self.status}

    async def resume(self) -> Dict[str, Any]:
        if self.status == "paused":
            self._pause_event.set()
            self.status = "running"
            await self.log("system", "Crawler resumed.")
            await self._broadcast_state_update()
        return {"ok": True, "status": self.status}

    async def stop(self) -> Dict[str, Any]:
        self._stop_requested = True
        self._pause_event.set()
        for task in self._tasks:
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await self._crawler.close()
        if self.status in ("running", "paused"):
            self.status = "stopped"
        self.active_workers = 0
        await self._broadcast_state_update()
        return {"ok": True, "status": self.status}

    async def delete_keyword(self, keyword_id: int) -> Dict[str, Any]:
        deleted = self.db.delete_keyword(keyword_id)
        if not deleted:
            return {"ok": False, "error": "Keyword not found"}
        await self.log("warn", f"Deleted keyword '{deleted['keyword']}' from pipeline.")
        await self._broadcast_state_update()
        return {"ok": True, "deleted": deleted}

    async def reset(self) -> Dict[str, Any]:
        await self.stop()
        self.db.reset_all()
        self._known_domains.clear()
        self._activity_log.clear()
        self.seed_keyword = ""
        self.status = "idle"
        await self._broadcast_state_update()
        return {"ok": True, "status": self.status}


db = Database(BASE_DIR / "leads_data.db")
ws_manager = ConnectionManager()
engine = AutopilotEngine(db=db, ws_manager=ws_manager)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await engine.stop()
    db.close()


app = FastAPI(title="AI LeadGen & Deep Web Crawler", version="1.0.0", lifespan=lifespan)


@app.get("/")
async def serve_dashboard():
    return FileResponse(BASE_DIR / "index.html")


@app.get("/api/state")
async def get_state():
    return JSONResponse(engine.snapshot())


@app.post("/api/start")
async def start_crawl(req: StartCrawlRequest):
    return JSONResponse(await engine.start(req))


@app.post("/api/pause")
async def pause_crawl():
    return JSONResponse(await engine.pause())


@app.post("/api/resume")
async def resume_crawl():
    return JSONResponse(await engine.resume())


@app.post("/api/stop")
async def stop_crawl():
    return JSONResponse(await engine.stop())


@app.post("/api/reset")
async def reset_crawl():
    return JSONResponse(await engine.reset())


@app.delete("/api/keywords/{keyword_id}")
async def delete_keyword(keyword_id: int):
    result = await engine.delete_keyword(keyword_id)
    status_code = 200 if result.get("ok") else 404
    return JSONResponse(result, status_code=status_code)


@app.get("/api/export/csv")
async def export_csv():
    data = db.export_csv_bytes()
    slug = (engine.seed_keyword or "leads").replace(" ", "_")[:30]
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="leads_{slug}.csv"'},
    )


@app.get("/api/export/excel")
async def export_excel():
    data = db.export_excel_bytes()
    slug = (engine.seed_keyword or "leads").replace(" ", "_")[:30]
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="leads_{slug}.xlsx"'},
    )


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws_manager.connect(ws)
    try:
        await ws.send_json({"type": "init", **engine.snapshot()})
        while True:
            # Keep socket alive; ignore client pings or receive text safely
            await ws.receive_text()
    except WebSocketDisconnect:
        await ws_manager.disconnect(ws)
    except Exception:
        await ws_manager.disconnect(ws)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
