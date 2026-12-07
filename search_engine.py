"""Autonomous web search engine wrapper (DuckDuckGo / Serper) with URL filtering & deduplication."""

from __future__ import annotations

import asyncio
import os
import random
import re
from typing import Callable, Coroutine, Dict, List, Optional, Set
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from database import normalize_domain

try:
    from ddgs import DDGS
except ImportError:  # pragma: no cover
    try:
        from duckduckgo_search import DDGS  # type: ignore
    except ImportError:  # pragma: no cover
        DDGS = None  # type: ignore


USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:136.0) Gecko/20100101 Firefox/136.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.3 Safari/605.1.15",
]

BLOCKED_DOMAINS = {
    "wikipedia.org",
    "wikimedia.org",
    "wikidata.org",
    "grokipedia.com",
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "fb.com",
    "instagram.com",
    "linkedin.com",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "pinterest.com",
    "reddit.com",
    "quora.com",
    "medium.com",
    "substack.com",
    "tumblr.com",
    "vimeo.com",
    "dailymotion.com",
    "amazon.com",
    "amazon.in",
    "amazon.co.uk",
    "flipkart.com",
    "ebay.com",
    "aliexpress.com",
    "play.google.com",
    "apps.apple.com",
    "github.com",
    "gitlab.com",
    "stackoverflow.com",
    "justdial.com",
    "indiamart.com",
    "sulekha.com",
    "yelp.com",
    "tripadvisor.com",
    "glassdoor.com",
    "glassdoor.co.in",
    "indeed.com",
    "naukri.com",
    "crunchbase.com",
    "merriam-webster.com",
    "dictionary.com",
    "britannica.com",
    "investopedia.com",
    "scribd.com",
    "slideshare.net",
    "duckduckgo.com",
    "google.com",
    "bing.com",
    "yahoo.com",
}

SKIP_EXTENSIONS = (
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".mp4",
    ".mp3",
    ".avi",
    ".mov",
    ".xml",
    ".json",
)


def is_valid_lead_url(url: str) -> bool:
    """Return True if URL is an HTTP(S) webpage on a non-directory, non-social domain."""
    if not url or not url.startswith(("http://", "https://")):
        return False
    parsed = urlparse(url)
    path_lower = parsed.path.lower()
    if any(path_lower.endswith(ext) for ext in SKIP_EXTENSIONS):
        return False
    domain = normalize_domain(url)
    if not domain or "." not in domain:
        return False
    # Check exact domain and parent domains (e.g. en.wikipedia.org -> wikipedia.org)
    parts = domain.split(".")
    for i in range(len(parts) - 1):
        candidate = ".".join(parts[i:])
        if candidate in BLOCKED_DOMAINS:
            return False
    # Skip government/academic portals that are not commercial leads
    if domain.endswith((".gov", ".gov.in", ".nic.in", ".edu", ".ac.in")):
        return False
    return True


def _clean_ddg_redirect(href: str) -> str:
    """Unwrap DuckDuckGo HTML redirect URLs (/l/?uddg=...)."""
    if "duckduckgo.com/l/?" in href or href.startswith("/l/?"):
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    return href


class SearchEngine:
    """Discovers relevant company websites for keywords via Serper API or DuckDuckGo."""

    def __init__(self, serper_api_key: Optional[str] = None) -> None:
        self.serper_api_key = (serper_api_key or os.getenv("SERPER_API_KEY") or "").strip()
        self._last_search_ts = 0.0
        self._rate_lock = asyncio.Lock()

    async def _respect_rate_limit(self, min_delay: float = 1.2) -> None:
        async with self._rate_lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            elapsed = now - self._last_search_ts
            if elapsed < min_delay:
                await asyncio.sleep(min_delay - elapsed + random.uniform(0.15, 0.55))
            self._last_search_ts = loop.time()

    async def _search_serper(self, query: str, max_results: int = 25) -> List[str]:
        if not self.serper_api_key:
            return []
        urls: List[str] = []
        pages = max(1, min(3, (max_results + 9) // 10))
        async with httpx.AsyncClient(timeout=15.0) as client:
            for page in range(1, pages + 1):
                try:
                    resp = await client.post(
                        "https://google.serper.dev/search",
                        headers={
                            "X-API-KEY": self.serper_api_key,
                            "Content-Type": "application/json",
                        },
                        json={"q": query, "num": 10, "page": page},
                    )
                    if resp.status_code != 200:
                        break
                    data = resp.json()
                    for item in data.get("organic", []):
                        link = item.get("link")
                        if link:
                            urls.append(link)
                except Exception:
                    break
        return urls

    def _search_ddgs_sync(self, query: str, max_results: int = 25) -> List[str]:
        if DDGS is None:
            return []
        urls: List[str] = []
        try:
            with DDGS() as ddgs:
                results = ddgs.text(query, max_results=max_results)
                if results:
                    for item in results:
                        href = item.get("href") or item.get("link") or item.get("url")
                        if href:
                            urls.append(str(href))
        except Exception:
            return []
        return urls

    async def _search_ddg_html_fallback(self, query: str) -> List[str]:
        urls: List[str] = []
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.post(
                    "https://html.duckduckgo.com/html/",
                    data={"q": query},
                    headers=headers,
                )
                if resp.status_code != 200:
                    return []
                soup = BeautifulSoup(resp.text, "lxml")
                for a in soup.select("a.result__a, a.result__url"):
                    href = a.get("href", "")
                    if href:
                        cleaned = _clean_ddg_redirect(href)
                        if cleaned.startswith(("http://", "https://")):
                            urls.append(cleaned)
        except Exception:
            return []
        return urls

    async def search_keyword(
        self,
        keyword: str,
        known_domains: Set[str],
        max_results: int = 25,
        log_cb: Optional[Callable[[str, str], Coroutine]] = None,
    ) -> List[Dict[str, str]]:
        """Search a keyword and return deduplicated valid URL items."""
        await self._respect_rate_limit()
        raw_urls: List[str] = []
        engine_used = "DuckDuckGo"

        if self.serper_api_key:
            raw_urls = await self._search_serper(keyword, max_results=max_results)
            if raw_urls:
                engine_used = "Serper"

        if not raw_urls:
            raw_urls = await asyncio.to_thread(self._search_ddgs_sync, keyword, max_results)
            engine_used = "DuckDuckGo"

        if not raw_urls:
            raw_urls = await self._search_ddg_html_fallback(keyword)
            engine_used = "DuckDuckGo-HTML"

        discovered: List[Dict[str, str]] = []
        for url in raw_urls:
            url = url.strip()
            if not is_valid_lead_url(url):
                continue
            domain = normalize_domain(url)
            if not domain or domain in known_domains:
                continue
            known_domains.add(domain)
            discovered.append({"url": url, "domain": domain, "source_keyword": keyword})

        if log_cb:
            await log_cb(
                "info",
                f"[{engine_used}] '{keyword}' -> {len(discovered)} new unique websites queued (from {len(raw_urls)} results)",
            )
        return discovered
