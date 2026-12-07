"""AI-powered seed keyword expansion and continuous niche keyword discovery."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from typing import Iterable, List, Optional, Set

import httpx
from pydantic import BaseModel, Field

try:
    from google import genai
except ImportError:  # pragma: no cover
    genai = None  # type: ignore


class KeywordListSchema(BaseModel):
    """Structured output schema for keyword expansion and discovery."""

    keywords: List[str] = Field(
        description="List of 10-15 concise, high-intent commercial search queries."
    )


DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
STOPWORDS = {
    "about",
    "above",
    "after",
    "again",
    "against",
    "also",
    "among",
    "another",
    "around",
    "because",
    "before",
    "being",
    "below",
    "between",
    "business",
    "company",
    "contact",
    "cookie",
    "cookies",
    "copyright",
    "email",
    "every",
    "facebook",
    "follow",
    "from",
    "have",
    "hello",
    "here",
    "home",
    "homepage",
    "https",
    "index",
    "india",
    "information",
    "instagram",
    "learn",
    "linkedin",
    "login",
    "more",
    "most",
    "name",
    "news",
    "office",
    "other",
    "our",
    "page",
    "pages",
    "phone",
    "please",
    "policy",
    "privacy",
    "read",
    "reserved",
    "rights",
    "search",
    "service",
    "services",
    "share",
    "should",
    "since",
    "site",
    "support",
    "team",
    "terms",
    "their",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "twitter",
    "under",
    "using",
    "website",
    "welcome",
    "what",
    "when",
    "where",
    "which",
    "while",
    "with",
    "your",
    "youtube",
}


def _dedupe_keywords(
    candidates: Iterable[str],
    existing: Optional[Set[str]] = None,
    limit: int = 15,
) -> List[str]:
    seen = {k.strip().lower() for k in (existing or set()) if k.strip()}
    result: List[str] = []
    for raw in candidates:
        cleaned = re.sub(r"\s+", " ", str(raw or "")).strip(" -•*\t\n\"'")
        lowered = cleaned.lower()
        if not lowered or len(lowered) < 3 or len(lowered) > 70:
            continue
        if lowered in seen:
            continue
        seen.add(lowered)
        result.append(cleaned)
        if len(result) >= limit:
            break
    return result


def _parse_json_keywords(raw_text: str) -> List[str]:
    if not raw_text:
        return []
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict) and isinstance(parsed.get("keywords"), list):
            return [str(x) for x in parsed["keywords"]]
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except json.JSONDecodeError:
        pass
    # Fallback line extraction if model did not strictly emit JSON
    lines = [
        re.sub(r"^[\d\.\)\-\*\s]+", "", line).strip()
        for line in text.splitlines()
        if line.strip()
    ]
    return [ln for ln in lines if 3 <= len(ln) <= 70]


class KeywordExpander:
    """Expands a single seed keyword into high-intent search queries via Gemini, Ollama, or heuristic fallback."""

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

    async def _call_gemini(self, prompt: str) -> List[str]:
        client = self._get_gemini_client()
        if client is None:
            return []
        try:
            # Prefer current Interactions API with structured output
            if hasattr(client, "aio") and hasattr(client.aio, "interactions"):
                interaction = await client.aio.interactions.create(
                    model=self.gemini_model,
                    input=prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": KeywordListSchema.model_json_schema(),
                    },
                    store=False,
                )
                return _parse_json_keywords(interaction.output_text or "")
        except Exception:
            pass

        # Fallback to generate_content if Interactions endpoint/SDK version differs
        try:
            from google.genai import types

            resp = await client.aio.models.generate_content(
                model=self.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=KeywordListSchema.model_json_schema(),
                    temperature=0.5,
                ),
            )
            return _parse_json_keywords(resp.text or "")
        except Exception:
            return []

    async def _call_ollama(self, prompt: str) -> List[str]:
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{self.ollama_url}/api/chat",
                    json={
                        "model": self.ollama_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "format": "json",
                        "stream": False,
                    },
                )
                if resp.status_code != 200:
                    return []
                data = resp.json()
                content = data.get("message", {}).get("content", "")
                return _parse_json_keywords(content)
        except Exception:
            return []

    def _heuristic_expand(self, seed: str, count: int = 14) -> List[str]:
        base = seed.strip()
        templates = [
            f"{base} company",
            f"{base} agency",
            f"{base} firms",
            f"{base} consultants",
            f"{base} advisory services",
            f"{base} platform",
            f"{base} software solutions",
            f"{base} courses and academy",
            f"{base} brokers",
            f"{base} service providers",
            f"{base} enterprise solutions",
            f"best {base} companies",
            f"top {base} startups",
            f"{base} training institute",
            f"{base} managed services",
        ]
        return templates[:count]

    def _heuristic_discover(
        self,
        seed: str,
        summaries: List[str],
        existing_keywords: Set[str],
        count: int = 8,
    ) -> List[str]:
        """Extract frequent 2-word industry phrases from scraped site summaries."""
        bigrams: Counter[str] = Counter()
        for text in summaries:
            tokens = re.findall(r"[a-zA-Z]{3,18}", text.lower())
            filtered = [t for t in tokens if t not in STOPWORDS]
            for i in range(len(filtered) - 1):
                w1, w2 = filtered[i], filtered[i + 1]
                if w1 == w2:
                    continue
                phrase = f"{w1} {w2}"
                bigrams[phrase] += 1

        candidates = [f"{phrase} companies" for phrase, _ in bigrams.most_common(count * 3)]
        if len(candidates) < count:
            candidates.extend(
                [
                    f"{seed} specialists",
                    f"{seed} boutique firms",
                    f"{seed} B2B solutions",
                    f"{seed} vendor directory",
                    f"{seed} experts contact",
                ]
            )
        return _dedupe_keywords(candidates, existing=existing_keywords, limit=count)

    async def expand_seed(
        self,
        seed_keyword: str,
        provider: str = "auto",
        target_count: int = 12,
    ) -> tuple[List[str], str]:
        """Expand a single seed keyword into 10-15 high-intent related queries."""
        seed = seed_keyword.strip()
        prompt = (
            f"You are a B2B lead generation strategist.\n"
            f"Given the single seed keyword '{seed}', generate {target_count} high-intent "
            f"search queries and sub-niches that will surface official company websites, "
            f"service providers, agencies, platforms, firms, or institutes in this industry "
            f"(so we can find real business contact details like emails, phones, WhatsApp, LinkedIn).\n"
            f"Avoid generic dictionary/Wikipedia queries.\n"
            f"Return JSON matching the schema with a 'keywords' array of strings."
        )

        used_provider = "heuristic"
        raw_keywords: List[str] = []

        if provider in ("auto", "gemini") and self.gemini_api_key:
            raw_keywords = await self._call_gemini(prompt)
            if raw_keywords:
                used_provider = f"gemini ({self.gemini_model})"

        if not raw_keywords and provider in ("auto", "ollama"):
            raw_keywords = await self._call_ollama(prompt)
            if raw_keywords:
                used_provider = f"ollama ({self.ollama_model})"

        if not raw_keywords:
            raw_keywords = self._heuristic_expand(seed, count=target_count)
            used_provider = "heuristic"

        cleaned = _dedupe_keywords(raw_keywords, existing={seed.lower()}, limit=15)
        return cleaned, used_provider

    async def discover_from_context(
        self,
        seed_keyword: str,
        recent_summaries: List[str],
        existing_keywords: Set[str],
        provider: str = "auto",
        target_count: int = 8,
    ) -> tuple[List[str], str]:
        """Continuously discover fresh niche keywords from already-crawled websites."""
        if not recent_summaries:
            return [], "none"

        context_blob = "\n".join(f"- {s[:280]}" for s in recent_summaries[:12])
        existing_sample = ", ".join(sorted(existing_keywords)[:25])
        prompt = (
            f"We are running an autonomous B2B lead crawler starting from seed '{seed_keyword}'.\n"
            f"Already searched keywords (DO NOT repeat these): {existing_sample}\n\n"
            f"Based on these recently discovered businesses:\n{context_blob}\n\n"
            f"Generate {target_count} NEW, distinct sub-niche search queries to uncover more "
            f"companies and organizations in adjacent or deeper niches of '{seed_keyword}'.\n"
            f"Return JSON with a 'keywords' array."
        )

        used_provider = "heuristic"
        raw_keywords: List[str] = []

        if provider in ("auto", "gemini") and self.gemini_api_key:
            raw_keywords = await self._call_gemini(prompt)
            if raw_keywords:
                used_provider = f"gemini ({self.gemini_model})"

        if not raw_keywords and provider in ("auto", "ollama"):
            raw_keywords = await self._call_ollama(prompt)
            if raw_keywords:
                used_provider = f"ollama ({self.ollama_model})"

        if not raw_keywords:
            raw_keywords = self._heuristic_discover(
                seed_keyword, recent_summaries, existing_keywords, count=target_count
            )
            used_provider = "heuristic"

        cleaned = _dedupe_keywords(raw_keywords, existing=existing_keywords, limit=target_count)
        return cleaned, used_provider
