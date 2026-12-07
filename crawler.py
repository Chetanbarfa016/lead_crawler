"""Deep multi-page async website crawler using HTTPX + BeautifulSoup4 with Playwright escalation."""

from __future__ import annotations

import asyncio
import random
import re
from dataclasses import dataclass, field
from typing import Callable, Coroutine, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from database import normalize_domain
from search_engine import USER_AGENTS

try:
    from playwright.async_api import async_playwright
except ImportError:  # pragma: no cover
    async_playwright = None  # type: ignore


PRIORITY_PATH_RULES: List[Tuple[int, Tuple[str, ...]]] = [
    (100, ("contact", "contact-us", "contactus", "get-in-touch", "reach-us", "connect", "enquiry", "inquiry")),
    (85, ("about", "about-us", "aboutus", "who-we-are", "company", "our-story", "profile")),
    (75, ("team", "our-team", "leadership", "founders", "management", "people", "advisors")),
    (65, ("support", "help", "customer-care", "locations", "offices", "branches", "find-us")),
    (50, ("privacy", "privacy-policy", "terms", "legal", "imprint", "disclaimer")),
]

SKIP_SUBPAGE_TERMS = (
    "/blog/",
    "/tag/",
    "/category/",
    "/wp-json",
    "/wp-content",
    "/feed",
    "/cart",
    "/checkout",
    "/login",
    "/signup",
    "/register",
    "/search",
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".zip",
    ".mp4",
)

SPA_MARKERS = (
    "enable javascript",
    "you need to enable javascript",
    "loading...",
    "__next_data__",
    "id=\"root\"></div>",
    "id=\"app\"></div>",
    "id='root'></div>",
    "id='app'></div>",
)


@dataclass
class CrawledSiteData:
    """Aggregated text, titles, links, and metadata across all crawled pages of a website."""

    domain: str
    root_url: str
    site_title: str = ""
    meta_description: str = ""
    combined_text: str = ""
    pages_crawled: int = 0
    crawled_urls: List[str] = field(default_factory=list)
    mailto_links: Set[str] = field(default_factory=set)
    tel_links: Set[str] = field(default_factory=set)
    whatsapp_links: Set[str] = field(default_factory=set)
    all_hrefs: Set[str] = field(default_factory=set)
    page_texts: List[str] = field(default_factory=list)
    used_playwright: bool = False


def _clean_visible_text(soup: BeautifulSoup) -> str:
    """Extract readable text from parsed HTML, stripping scripts, styles, and excessive whitespace."""
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    raw = soup.get_text(separator="\n")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines()]
    non_empty = [ln for ln in lines if ln]
    return "\n".join(non_empty)


def _score_internal_link(url: str, anchor_text: str, in_footer: bool) -> int:
    parsed = urlparse(url)
    path = parsed.path.lower().strip("/")
    if not path:
        return 0
    if any(term in url.lower() for term in SKIP_SUBPAGE_TERMS):
        return -1

    text_lower = anchor_text.lower().strip()
    best_score = 0
    for weight, keywords in PRIORITY_PATH_RULES:
        for kw in keywords:
            if kw in path or kw == text_lower or f" {kw} " in f" {text_lower} ":
                best_score = max(best_score, weight)

    if best_score == 0 and in_footer and len(path.split("/")) <= 2:
        best_score = 30

    # Slightly prefer shorter clean paths (e.g. /contact over /en/2024/01/contact-faq)
    depth_penalty = max(0, (len(path.split("/")) - 1) * 5)
    return max(0, best_score - depth_penalty) if best_score > 0 else 0


class DeepCrawler:
    """Fetches a target website's homepage and prioritized internal pages asynchronously."""

    def __init__(self, max_subpages: int = 5, scraper_mode: str = "hybrid") -> None:
        self.max_subpages = max_subpages
        self.scraper_mode = scraper_mode  # "hybrid" (httpx + playwright fallback) | "playwright" | "httpx"
        self._domain_last_hit: Dict[str, float] = {}
        self._domain_lock = asyncio.Lock()
        self._pw = None
        self._browser = None
        self._pw_init_lock = asyncio.Lock()
        self._pw_available = True
        self._pw_sem = asyncio.Semaphore(3)
        self._http_client: Optional[httpx.AsyncClient] = None

    async def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            limits = httpx.Limits(max_keepalive_connections=20, max_connections=40)
            self._http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(15.0, connect=8.0),
                follow_redirects=True,
                limits=limits,
                verify=False,  # Some SMB websites have misconfigured/expired SSL chains
            )
        return self._http_client

    async def _ensure_browser(self):
        if not self._pw_available or async_playwright is None:
            return None
        if self._browser is not None:
            return self._browser
        async with self._pw_init_lock:
            if self._browser is not None:
                return self._browser
            try:
                self._pw = await async_playwright().start()
                self._browser = await self._pw.chromium.launch(
                    headless=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                    ],
                )
                return self._browser
            except Exception:
                self._pw_available = False
                return None

    async def close(self) -> None:
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
            self._http_client = None
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

    async def _rate_limit_domain(self, domain: str, delay: float = 0.45) -> None:
        async with self._domain_lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            last = self._domain_last_hit.get(domain, 0.0)
            if now - last < delay:
                await asyncio.sleep(delay - (now - last) + random.uniform(0.05, 0.25))
            self._domain_last_hit[domain] = loop.time()

    async def _fetch_with_httpx(self, url: str) -> Tuple[int, str, str]:
        client = await self._get_http_client()
        for attempt in range(2):
            headers = {
                "User-Agent": random.choice(USER_AGENTS),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Cache-Control": "no-cache",
            }
            try:
                resp = await client.get(url, headers=headers)
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and "html" not in ctype and "text" not in ctype and "xml" not in ctype:
                    return resp.status_code, str(resp.url), ""
                if resp.status_code in (429, 502, 503, 504) and attempt == 0:
                    await asyncio.sleep(1.5)
                    continue
                return resp.status_code, str(resp.url), resp.text
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt == 0:
                    await asyncio.sleep(0.8)
                    continue
                return 0, url, ""
        return 0, url, ""

    async def _fetch_with_playwright(self, url: str) -> Tuple[int, str, str]:
        browser = await self._ensure_browser()
        if browser is None:
            return 0, url, ""
        async with self._pw_sem:
            context = None
            page = None
            try:
                context = await browser.new_context(
                    user_agent=random.choice(USER_AGENTS),
                    viewport={"width": 1280, "height": 800},
                    ignore_https_errors=True,
                )
                page = await context.new_page()
                # Block heavy media/fonts to speed up crawling
                await page.route(
                    "**/*",
                    lambda route: route.abort()
                    if route.request.resource_type in ("image", "media", "font")
                    else route.continue_(),
                )
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=18000)
                try:
                    await page.wait_for_load_state("networkidle", timeout=4000)
                except Exception:
                    pass
                html = await page.content()
                status = resp.status if resp else 200
                return status, page.url, html
            except Exception:
                return 0, url, ""
            finally:
                if page:
                    try:
                        await page.close()
                    except Exception:
                        pass
                if context:
                    try:
                        await context.close()
                    except Exception:
                        pass

    def _needs_playwright(self, status: int, html: str) -> bool:
        if self.scraper_mode == "httpx":
            return False
        if self.scraper_mode == "playwright":
            return True
        if status in (403, 429, 503) or not html:
            return True
        lower = html.lower()
        if len(html) < 1200 and any(m in lower for m in SPA_MARKERS):
            return True
        soup = BeautifulSoup(html, "lxml")
        text = _clean_visible_text(soup)
        if len(text) < 200 and ("<script" in lower or any(m in lower for m in SPA_MARKERS)):
            return True
        return False

    async def _fetch_page(self, url: str, domain: str) -> Tuple[str, str, bool]:
        """Fetch a single URL, returning (final_url, html, used_playwright)."""
        await self._rate_limit_domain(domain)
        if self.scraper_mode == "playwright":
            status, final_url, html = await self._fetch_with_playwright(url)
            if html:
                return final_url, html, True
            status, final_url, html = await self._fetch_with_httpx(url)
            return final_url, html, False

        status, final_url, html = await self._fetch_with_httpx(url)
        if self._needs_playwright(status, html) and self._pw_available:
            pw_status, pw_url, pw_html = await self._fetch_with_playwright(url)
            if pw_html and len(pw_html) > len(html):
                return pw_url, pw_html, True
        return final_url, html, False

    def _parse_page_links_and_text(
        self,
        base_url: str,
        target_domain: str,
        html: str,
        site_data: CrawledSiteData,
    ) -> List[Tuple[int, str]]:
        soup = BeautifulSoup(html, "lxml")

        if not site_data.site_title:
            og_site = soup.find("meta", attrs={"property": "og:site_name"})
            if og_site and og_site.get("content"):
                site_data.site_title = str(og_site["content"]).strip()
            elif soup.title and soup.title.string:
                site_data.site_title = soup.title.string.strip()

        if not site_data.meta_description:
            meta_desc = soup.find("meta", attrs={"name": "description"}) or soup.find(
                "meta", attrs={"property": "og:description"}
            )
            if meta_desc and meta_desc.get("content"):
                site_data.meta_description = str(meta_desc["content"]).strip()

        candidate_internal: List[Tuple[int, str]] = []
        for a in soup.find_all("a", href=True):
            href = str(a["href"]).strip()
            if not href or href.startswith(("#", "javascript:")):
                continue

            lower_href = href.lower()
            if lower_href.startswith("mailto:"):
                site_data.mailto_links.add(href[7:].split("?")[0].strip())
                continue
            if lower_href.startswith("tel:"):
                site_data.tel_links.add(href[4:].strip())
                continue
            if "wa.me/" in lower_href or "whatsapp.com" in lower_href or lower_href.startswith("whatsapp://"):
                site_data.whatsapp_links.add(href)
                site_data.all_hrefs.add(href)
                continue

            abs_url = urljoin(base_url, href)
            parsed = urlparse(abs_url)
            if parsed.scheme not in ("http", "https"):
                continue

            clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            if parsed.query and "whatsapp" in lower_href:
                clean_url = abs_url
            site_data.all_hrefs.add(abs_url)

            link_domain = normalize_domain(clean_url)
            if link_domain == target_domain:
                in_footer = a.find_parent("footer") is not None
                score = _score_internal_link(clean_url, a.get_text(" ", strip=True), in_footer)
                if score > 0:
                    candidate_internal.append((score, clean_url))

        visible_text = _clean_visible_text(soup)
        if visible_text:
            site_data.page_texts.append(f"[PAGE: {base_url}]\n{visible_text[:8000]}")

        return candidate_internal

    async def crawl_website(
        self,
        start_url: str,
        progress_cb: Optional[Callable[[str], Coroutine]] = None,
    ) -> Optional[CrawledSiteData]:
        """Crawl a website's landing/homepage + prioritized internal contact/about/team pages."""
        domain = normalize_domain(start_url)
        if not domain:
            return None

        parsed_start = urlparse(start_url)
        homepage_url = f"{parsed_start.scheme}://{parsed_start.netloc}/"
        site_data = CrawledSiteData(domain=domain, root_url=homepage_url)

        visited: Set[str] = set()
        candidates: Dict[str, int] = {}

        # Always start with the discovered URL, plus homepage if discovered URL was a subpage
        initial_urls = [start_url]
        if start_url.rstrip("/") != homepage_url.rstrip("/"):
            initial_urls.append(homepage_url)

        for entry_url in initial_urls:
            norm_entry = entry_url.rstrip("/")
            if norm_entry in visited:
                continue
            if progress_cb:
                await progress_cb(f"Scanning {domain}{urlparse(entry_url).path or '/'}...")
            final_url, html, used_pw = await self._fetch_page(entry_url, domain)
            site_data.used_playwright = site_data.used_playwright or used_pw
            visited.add(norm_entry)
            visited.add(final_url.rstrip("/"))
            if not html:
                continue
            site_data.pages_crawled += 1
            site_data.crawled_urls.append(final_url)
            if entry_url == homepage_url or site_data.root_url == homepage_url:
                p_final = urlparse(final_url)
                site_data.root_url = f"{p_final.scheme}://{p_final.netloc}/"
            for score, link_url in self._parse_page_links_and_text(final_url, domain, html, site_data):
                norm_link = link_url.rstrip("/")
                if norm_link not in visited:
                    candidates[norm_link] = max(candidates.get(norm_link, 0), score)

        if site_data.pages_crawled == 0:
            return None

        # Sort discovered internal pages by priority and crawl top N
        ranked_subpages = sorted(candidates.items(), key=lambda x: x[1], reverse=True)
        for sub_url, _score in ranked_subpages[: self.max_subpages]:
            if sub_url in visited:
                continue
            visited.add(sub_url)
            path_label = urlparse(sub_url).path or "/"
            if progress_cb:
                await progress_cb(f"Scanning {domain}{path_label}...")
            final_url, html, used_pw = await self._fetch_page(sub_url, domain)
            site_data.used_playwright = site_data.used_playwright or used_pw
            if not html:
                continue
            site_data.pages_crawled += 1
            site_data.crawled_urls.append(final_url)
            self._parse_page_links_and_text(final_url, domain, html, site_data)

        site_data.combined_text = "\n\n".join(site_data.page_texts)
        return site_data
