"""Hybrid Regex + AI structured detail extractor for crawled websites."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from pydantic import BaseModel, Field

from crawler import CrawledSiteData
from database import infer_country
from keyword_expander import DEFAULT_GEMINI_MODEL

try:
    from google import genai
except ImportError:  # pragma: no cover
    genai = None  # type: ignore


class AIEnrichmentSchema(BaseModel):
    """Structured AI extraction schema for business profile & location."""

    business_name: str = Field(
        description="Clean official company/brand name without tagline clutter."
    )
    business_summary: str = Field(
        description="Concise 1-2 sentence summary of what the business offers."
    )
    location_address: str = Field(
        description="Physical street address, city, state, or country if mentioned; otherwise empty string."
    )
    country: str = Field(
        description="Canonical country name of the business (e.g., India, United States, United Kingdom); otherwise empty string."
    )
    discovered_keywords: List[str] = Field(
        description="2 to 4 specific industry sub-niche search queries inspired by this website."
    )


# ------------------------------------------------------------------
# Email Regex & Filtering
# ------------------------------------------------------------------
EMAIL_REGEX = re.compile(
    r"\b[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,10}\b"
)
OBFUSCATED_EMAIL_REGEX = re.compile(
    r"\b([a-zA-Z0-9._%+\-]+)\s*(?:\[at\]|\(at\)|\{at\}|\s+at\s+)\s*([a-zA-Z0-9.\-]+)\s*(?:\[dot\]|\(dot\)|\{dot\}|\s+dot\s+)\s*([a-zA-Z]{2,10})\b",
    re.IGNORECASE,
)

EMAIL_BAD_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".bmp",
    ".css",
    ".js",
    ".woff",
    ".woff2",
    ".ttf",
    ".map",
)

EMAIL_BAD_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "domain.com",
    "yourdomain.com",
    "email.com",
    "test.com",
    "sentry.io",
    "sentry.wixpress.com",
    "wixpress.com",
    "wix.com",
    "squarespace.com",
    "schema.org",
    "w3.org",
    "googleapis.com",
    "googleusercontent.com",
}

EMAIL_BAD_LOCAL_PREFIXES = (
    "yourname",
    "username",
    "email",
    "name@",
    "example",
    "sample",
    "test@",
    "u003e",
)

# ------------------------------------------------------------------
# Phone & WhatsApp Regex
# ------------------------------------------------------------------
PHONE_CANDIDATE_REGEX = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s.\-]?)?(?:\(?\d{2,5}\)?[\s.\-]?){2,4}\d{3,5}(?!\d)"
)
INDIAN_MOBILE_REGEX = re.compile(
    r"(?<!\d)(?:\+?91[\s.\-]?|0)?([6-9]\d{4}[\s.\-]?\d{5}|[6-9]\d{9})(?!\d)"
)
WHATSAPP_CONTEXT_REGEX = re.compile(
    r"(?:whatsapp|whats\s*app|wa\.me|wa\s*number|chat\s*on\s*wa)[^0-9\+]{0,35}(\+?\d[\d\s.\-()]{7,18}\d)",
    re.IGNORECASE,
)
WHATSAPP_URL_REGEX = re.compile(
    r"https?://(?:wa\.me|api\.whatsapp\.com|chat\.whatsapp\.com|web\.whatsapp\.com)[^\s\"'<>)]+",
    re.IGNORECASE,
)

# ------------------------------------------------------------------
# Social Media Regexes
# ------------------------------------------------------------------
INSTAGRAM_REGEX = re.compile(
    r"https?://(?:www\.)?instagram\.com/([a-zA-Z0-9_.]{2,40})/?",
    re.IGNORECASE,
)
LINKEDIN_REGEX = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(?:company|in|school|showcase)/[a-zA-Z0-9\-_%]+/?",
    re.IGNORECASE,
)
FACEBOOK_REGEX = re.compile(
    r"https?://(?:www\.|m\.)?facebook\.com/(?!sharer|share\.php|dialog|plugins|tr\?)[a-zA-Z0-9.\-_/?=]+",
    re.IGNORECASE,
)
YOUTUBE_REGEX = re.compile(
    r"https?://(?:www\.)?youtube\.com/(?:@[a-zA-Z0-9.\-_]+|channel/[a-zA-Z0-9\-_]+|c/[a-zA-Z0-9.\-_]+|user/[a-zA-Z0-9.\-_]+)",
    re.IGNORECASE,
)
TWITTER_X_REGEX = re.compile(
    r"https?://(?:www\.)?(?:twitter\.com|x\.com)/(?!intent|share|home|search|explore|i/)[a-zA-Z0-9_]{2,30}/?",
    re.IGNORECASE,
)
TELEGRAM_REGEX = re.compile(
    r"https?://(?:t\.me|telegram\.me|telegram\.dog)/(?!share/)[a-zA-Z0-9_+/]{3,50}",
    re.IGNORECASE,
)

ADDRESS_FALLBACK_REGEX = re.compile(
    r"(?:address|head\s*office|registered\s*office|location|office)\s*[:\-]\s*([^\n]{12,160})",
    re.IGNORECASE,
)


def _clean_email(raw: str) -> Optional[str]:
    email = unquote(raw).strip().strip(".,;:!?\"'<>()[]{}").lower()
    if "@" not in email:
        return None
    if email.startswith(EMAIL_BAD_LOCAL_PREFIXES):
        return None
    local, domain = email.rsplit("@", 1)
    if not local or not domain or "." not in domain:
        return None
    if any(email.endswith(ext) for ext in EMAIL_BAD_EXTENSIONS):
        return None
    if any(domain == bd or domain.endswith(f".{bd}") for bd in EMAIL_BAD_DOMAINS):
        return None
    if re.search(r"@\d+x\.", email):  # retina asset filenames like logo@2x.png
        return None
    if len(local) > 64 or len(domain) > 100:
        return None
    return email


def _normalize_phone(raw: str) -> Optional[str]:
    cleaned = re.sub(r"[^\d+]", "", raw.strip())
    digits_only = cleaned.lstrip("+")
    if len(digits_only) < 10 or len(digits_only) > 14:
        return None
    # Reject dummy repeating digits or sequential patterns
    if len(set(digits_only)) <= 2:
        return None
    if digits_only in ("1234567890", "0123456789", "9876543210"):
        return None
    # Reject obvious date-like patterns (e.g., 20240101 or 20202025)
    if digits_only.startswith(("19", "20")) and len(digits_only) == 8:
        return None
    # If 10-digit Indian mobile number, format consistently with +91
    if len(digits_only) == 10 and digits_only[0] in "6789" and not cleaned.startswith("+"):
        return f"+91 {digits_only[:5]} {digits_only[5:]}"
    if digits_only.startswith("91") and len(digits_only) == 12:
        return f"+91 {digits_only[2:7]} {digits_only[7:]}"
    if cleaned.startswith("+"):
        return f"+{digits_only}"
    return digits_only


def _extract_whatsapp_phone_from_url(url: str) -> Optional[str]:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    if "phone" in qs and qs["phone"]:
        return _normalize_phone(qs["phone"][0])
    path_digits = re.sub(r"\D", "", parsed.path)
    if 10 <= len(path_digits) <= 14:
        return _normalize_phone(f"+{path_digits}" if len(path_digits) > 10 else path_digits)
    return None


def _clean_social_list(items: List[str], limit: int = 5) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for item in items:
        norm = item.strip().rstrip("/")
        key = norm.lower()
        if norm and key not in seen:
            seen.add(key)
            out.append(norm)
            if len(out) >= limit:
                break
    return out


class LeadExtractor:
    """Extracts contact, social, summary, and location data using Regex + Gemini/Ollama."""

    def __init__(
        self,
        gemini_api_key: Optional[str] = None,
        gemini_model: Optional[str] = None,
        ollama_url: Optional[str] = None,
        ollama_model: Optional[str] = None,
    ) -> None:
        self.gemini_api_key = (gemini_api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        self.gemini_model = (
            gemini_model or os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        ).strip()
        self.ollama_url = (
            ollama_url or os.getenv("OLLAMA_BASE_URL") or "http://localhost:11434"
        ).rstrip("/")
        self.ollama_model = (ollama_model or os.getenv("OLLAMA_MODEL") or "llama3.2").strip()
        self._gemini_client = None

    def _get_gemini_client(self):
        if genai is None or not self.gemini_api_key:
            return None
        if self._gemini_client is None:
            self._gemini_client = genai.Client(api_key=self.gemini_api_key)
        return self._gemini_client

    def extract_deterministic(self, site: CrawledSiteData) -> Dict[str, Any]:
        """Extract emails, phones, WhatsApp, and social URLs via regex & parsed hrefs."""
        text = site.combined_text
        all_links_blob = "\n".join(sorted(site.all_hrefs))

        # 1. Emails
        emails_set: Set[str] = set()
        for raw in site.mailto_links:
            cleaned = _clean_email(raw)
            if cleaned:
                emails_set.add(cleaned)
        for match in EMAIL_REGEX.findall(text):
            cleaned = _clean_email(match)
            if cleaned:
                emails_set.add(cleaned)
        for local, dom, tld in OBFUSCATED_EMAIL_REGEX.findall(text):
            cleaned = _clean_email(f"{local}@{dom}.{tld}")
            if cleaned:
                emails_set.add(cleaned)

        # 2. WhatsApp links & numbers
        wa_links_set: Set[str] = set(site.whatsapp_links)
        for match in WHATSAPP_URL_REGEX.findall(text + "\n" + all_links_blob):
            wa_links_set.add(match.strip())

        wa_numbers_set: Set[str] = set()
        for w_url in wa_links_set:
            num = _extract_whatsapp_phone_from_url(w_url)
            if num:
                wa_numbers_set.add(num)
        for match in WHATSAPP_CONTEXT_REGEX.findall(text):
            num = _normalize_phone(match)
            if num:
                wa_numbers_set.add(num)

        # 3. Phones
        phones_set: Set[str] = set()
        for raw_tel in site.tel_links:
            num = _normalize_phone(raw_tel)
            if num:
                phones_set.add(num)
        for match in INDIAN_MOBILE_REGEX.findall(text):
            num = _normalize_phone(match)
            if num:
                phones_set.add(num)
        for match in PHONE_CANDIDATE_REGEX.findall(text):
            # Require at least one separator or leading + so plain 10-digit IDs don't false-trigger
            if "+" in match or any(sep in match for sep in (" ", "-", "(", ")")):
                num = _normalize_phone(match)
                if num:
                    phones_set.add(num)
        phones_set.update(wa_numbers_set)

        # 4. Social profiles
        search_surface = all_links_blob + "\n" + text
        ig_list: List[str] = []
        ig_skip = {"p", "reel", "reels", "explore", "accounts", "stories", "tv", "about", "legal"}
        for handle in INSTAGRAM_REGEX.findall(search_surface):
            if handle.lower() not in ig_skip:
                ig_list.append(f"https://instagram.com/{handle} (@{handle})")

        li_list = LINKEDIN_REGEX.findall(search_surface)
        fb_list = [
            u
            for u in FACEBOOK_REGEX.findall(search_surface)
            if not u.lower().endswith(("facebook.com", "facebook.com/"))
        ]
        yt_list = YOUTUBE_REGEX.findall(search_surface)
        tx_list = TWITTER_X_REGEX.findall(search_surface)
        tg_list = TELEGRAM_REGEX.findall(search_surface)

        return {
            "emails": sorted(emails_set)[:10],
            "phones": sorted(phones_set)[:10],
            "whatsapp_numbers": sorted(wa_numbers_set)[:6],
            "whatsapp_links": sorted(wa_links_set)[:6],
            "instagram": _clean_social_list(ig_list),
            "linkedin": _clean_social_list(li_list),
            "facebook": _clean_social_list(fb_list),
            "youtube": _clean_social_list(yt_list),
            "twitter_x": _clean_social_list(tx_list),
            "telegram": _clean_social_list(tg_list),
        }

    def _heuristic_enrichment(self, site: CrawledSiteData) -> Dict[str, Any]:
        raw_title = (site.site_title or site.domain).strip()
        clean_name = re.split(r"\s*[\|\-–—:]\s*", raw_title)[0].strip() or site.domain
        summary = site.meta_description.strip()
        if not summary:
            lines = [
                ln.strip()
                for ln in site.combined_text.splitlines()
                if len(ln.strip()) > 45 and not ln.startswith("[PAGE:")
            ]
            summary = " ".join(lines[:2])[:260] if lines else f"Website at {site.domain}"

        location = ""
        loc_match = ADDRESS_FALLBACK_REGEX.search(site.combined_text)
        if loc_match:
            location = re.sub(r"\s+", " ", loc_match.group(1)).strip(" ,.;")

        return {
            "business_name": clean_name[:140],
            "business_summary": summary[:320],
            "location_address": location[:180],
            "country": infer_country(location_address=location, domain=site.domain),
            "discovered_keywords": [],
        }

    async def _enrich_with_ai(
        self,
        site: CrawledSiteData,
        source_keyword: str,
        provider: str = "auto",
    ) -> Dict[str, Any]:
        snippet = site.combined_text[:7000]
        prompt = (
            f"Analyze the following website text crawled from {site.root_url} "
            f"(title: '{site.site_title}', meta: '{site.meta_description}', seed query: '{source_keyword}').\n"
            f"Extract:\n"
            f"1. business_name: Clean official company or brand name.\n"
            f"2. business_summary: Clear 1-2 sentence summary of products/services.\n"
            f"3. location_address: City, state, country, or street address found on the site (empty if unknown).\n"
            f"4. country: Canonical country name for this business (e.g. India, United States, United Kingdom; empty if unknown).\n"
            f"5. discovered_keywords: 2 to 4 new B2B sub-niche search queries related to this company's exact niche.\n\n"
            f"Website Content:\n{snippet}"
        )

        raw_json = ""
        if provider in ("auto", "gemini") and self.gemini_api_key:
            client = self._get_gemini_client()
            if client is not None:
                try:
                    if hasattr(client, "aio") and hasattr(client.aio, "interactions"):
                        interaction = await client.aio.interactions.create(
                            model=self.gemini_model,
                            input=prompt,
                            response_format={
                                "type": "text",
                                "mime_type": "application/json",
                                "schema": AIEnrichmentSchema.model_json_schema(),
                            },
                            store=False,
                        )
                        raw_json = interaction.output_text or ""
                except Exception:
                    try:
                        from google.genai import types

                        resp = await client.aio.models.generate_content(
                            model=self.gemini_model,
                            contents=prompt,
                            config=types.GenerateContentConfig(
                                response_mime_type="application/json",
                                response_json_schema=AIEnrichmentSchema.model_json_schema(),
                                temperature=0.2,
                            ),
                        )
                        raw_json = resp.text or ""
                    except Exception:
                        raw_json = ""

        if not raw_json and provider in ("auto", "ollama"):
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    resp = await client.post(
                        f"{self.ollama_url}/api/chat",
                        json={
                            "model": self.ollama_model,
                            "messages": [
                                {
                                    "role": "system",
                                    "content": "Respond ONLY with valid JSON containing keys: business_name, business_summary, location_address, country, discovered_keywords (array of strings).",
                                },
                                {"role": "user", "content": prompt},
                            ],
                            "format": "json",
                            "stream": False,
                        },
                    )
                    if resp.status_code == 200:
                        raw_json = resp.json().get("message", {}).get("content", "")
            except Exception:
                raw_json = ""

        if raw_json:
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json.strip(), flags=re.DOTALL)
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    heuristic = self._heuristic_enrichment(site)
                    loc = str(parsed.get("location_address") or heuristic["location_address"])[:220]
                    return {
                        "business_name": str(parsed.get("business_name") or heuristic["business_name"])[:140],
                        "business_summary": str(parsed.get("business_summary") or heuristic["business_summary"])[:400],
                        "location_address": loc,
                        "country": infer_country(
                            location_address=loc,
                            domain=site.domain,
                            explicit_country=str(parsed.get("country") or ""),
                        ),
                        "discovered_keywords": [
                            str(k).strip()
                            for k in (parsed.get("discovered_keywords") or [])
                            if str(k).strip()
                        ][:4],
                    }
            except json.JSONDecodeError:
                pass

        return self._heuristic_enrichment(site)

    async def extract_lead(
        self,
        site: CrawledSiteData,
        source_keyword: str,
        provider: str = "auto",
    ) -> Dict[str, Any]:
        """Combine deterministic regex extraction and AI enrichment into a complete lead record."""
        det = self.extract_deterministic(site)
        ai_info = await self._enrich_with_ai(site, source_keyword=source_keyword, provider=provider)

        country = infer_country(
            location_address=ai_info["location_address"],
            phones=det.get("phones") or [],
            domain=site.domain,
            explicit_country=ai_info.get("country", ""),
        )

        return {
            "website_name": ai_info["business_name"] or site.domain,
            "website_url": site.root_url,
            "domain": site.domain,
            "source_keyword": source_keyword,
            **det,
            "business_summary": ai_info["business_summary"],
            "location_address": ai_info["location_address"],
            "country": country,
            "pages_crawled": site.pages_crawled,
            "discovered_keywords": ai_info["discovered_keywords"],
        }
