"""SQLite persistence layer, deduplication store, and CSV/Excel exporter."""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def normalize_domain(url: str) -> str:
    """Extract normalized root host (lowercased, without leading www. or port)."""
    if not url:
        return ""
    candidate = url.strip()
    if "://" not in candidate:
        candidate = f"https://{candidate}"
    parsed = urlparse(candidate)
    host = (parsed.netloc or parsed.path.split("/")[0]).lower().strip()
    if "@" in host:
        host = host.split("@", 1)[-1]
    if ":" in host:
        host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_COUNTRY_ALIASES: Dict[str, str] = {
    "india": "India",
    "bharat": "India",
    "usa": "United States",
    "u.s.a": "United States",
    "u.s.a.": "United States",
    "u.s.": "United States",
    "united states": "United States",
    "united states of america": "United States",
    "uk": "United Kingdom",
    "u.k.": "United Kingdom",
    "united kingdom": "United Kingdom",
    "great britain": "United Kingdom",
    "england": "United Kingdom",
    "scotland": "United Kingdom",
    "wales": "United Kingdom",
    "uae": "United Arab Emirates",
    "u.a.e.": "United Arab Emirates",
    "united arab emirates": "United Arab Emirates",
    "singapore": "Singapore",
    "australia": "Australia",
    "canada": "Canada",
    "germany": "Germany",
    "deutschland": "Germany",
    "france": "France",
    "netherlands": "Netherlands",
    "japan": "Japan",
    "switzerland": "Switzerland",
    "spain": "Spain",
    "italy": "Italy",
    "brazil": "Brazil",
    "mexico": "Mexico",
    "south africa": "South Africa",
    "new zealand": "New Zealand",
    "malaysia": "Malaysia",
    "indonesia": "Indonesia",
    "philippines": "Philippines",
    "saudi arabia": "Saudi Arabia",
    "qatar": "Qatar",
    "kuwait": "Kuwait",
    "oman": "Oman",
    "bahrain": "Bahrain",
    "ireland": "Ireland",
    "poland": "Poland",
    "sweden": "Sweden",
    "norway": "Norway",
    "denmark": "Denmark",
    "israel": "Israel",
    "south korea": "South Korea",
    "hong kong": "Hong Kong",
    "taiwan": "Taiwan",
    "thailand": "Thailand",
    "vietnam": "Vietnam",
    "pakistan": "Pakistan",
    "bangladesh": "Bangladesh",
    "sri lanka": "Sri Lanka",
    "nepal": "Nepal",
    "nigeria": "Nigeria",
    "kenya": "Kenya",
}

_LOCATION_HINTS: List[Tuple[str, str]] = [
    ("india", "India"),
    ("mumbai", "India"),
    ("bengaluru", "India"),
    ("bangalore", "India"),
    ("new delhi", "India"),
    ("delhi", "India"),
    ("gurugram", "India"),
    ("gurgaon", "India"),
    ("noida", "India"),
    ("hyderabad", "India"),
    ("chennai", "India"),
    ("pune", "India"),
    ("kolkata", "India"),
    ("ahmedabad", "India"),
    ("surat", "India"),
    ("jaipur", "India"),
    ("chandigarh", "India"),
    ("kochi", "India"),
    ("indore", "India"),
    ("lucknow", "India"),
    ("maharashtra", "India"),
    ("karnataka", "India"),
    ("tamil nadu", "India"),
    ("telangana", "India"),
    ("gujarat", "India"),
    ("haryana", "India"),
    ("uttar pradesh", "India"),
    ("west bengal", "India"),
    ("rajasthan", "India"),
    ("kerala", "India"),
    ("united states", "United States"),
    ("u.s.a", "United States"),
    ("usa", "United States"),
    ("new york", "United States"),
    ("california", "United States"),
    ("san francisco", "United States"),
    ("los angeles", "United States"),
    ("texas", "United States"),
    ("florida", "United States"),
    ("chicago", "United States"),
    ("seattle", "United States"),
    ("boston", "United States"),
    ("austin", "United States"),
    ("united kingdom", "United Kingdom"),
    ("london", "United Kingdom"),
    ("manchester", "United Kingdom"),
    ("birmingham", "United Kingdom"),
    ("edinburgh", "United Kingdom"),
    ("united arab emirates", "United Arab Emirates"),
    ("dubai", "United Arab Emirates"),
    ("abu dhabi", "United Arab Emirates"),
    ("sharjah", "United Arab Emirates"),
    ("uae", "United Arab Emirates"),
    ("singapore", "Singapore"),
    ("australia", "Australia"),
    ("sydney", "Australia"),
    ("melbourne", "Australia"),
    ("brisbane", "Australia"),
    ("canada", "Canada"),
    ("toronto", "Canada"),
    ("vancouver", "Canada"),
    ("montreal", "Canada"),
    ("germany", "Germany"),
    ("berlin", "Germany"),
    ("munich", "Germany"),
    ("frankfurt", "Germany"),
    ("france", "France"),
    ("paris", "France"),
    ("netherlands", "Netherlands"),
    ("amsterdam", "Netherlands"),
    ("japan", "Japan"),
    ("tokyo", "Japan"),
    ("switzerland", "Switzerland"),
    ("zurich", "Switzerland"),
    ("spain", "Spain"),
    ("madrid", "Spain"),
    ("barcelona", "Spain"),
    ("italy", "Italy"),
    ("milan", "Italy"),
    ("rome", "Italy"),
    ("hong kong", "Hong Kong"),
    ("malaysia", "Malaysia"),
    ("kuala lumpur", "Malaysia"),
    ("indonesia", "Indonesia"),
    ("jakarta", "Indonesia"),
    ("saudi arabia", "Saudi Arabia"),
    ("riyadh", "Saudi Arabia"),
    ("qatar", "Qatar"),
    ("doha", "Qatar"),
    ("ireland", "Ireland"),
    ("dublin", "Ireland"),
    ("new zealand", "New Zealand"),
    ("auckland", "New Zealand"),
    ("south africa", "South Africa"),
    ("johannesburg", "South Africa"),
    ("cape town", "South Africa"),
]

_CCTLD_COUNTRIES: List[Tuple[str, str]] = [
    (".co.in", "India"),
    (".org.in", "India"),
    (".net.in", "India"),
    (".firm.in", "India"),
    (".in", "India"),
    (".co.uk", "United Kingdom"),
    (".org.uk", "United Kingdom"),
    (".me.uk", "United Kingdom"),
    (".uk", "United Kingdom"),
    (".com.au", "Australia"),
    (".net.au", "Australia"),
    (".au", "Australia"),
    (".us", "United States"),
    (".ca", "Canada"),
    (".ae", "United Arab Emirates"),
    (".com.sg", "Singapore"),
    (".sg", "Singapore"),
    (".de", "Germany"),
    (".fr", "France"),
    (".nl", "Netherlands"),
    (".co.jp", "Japan"),
    (".jp", "Japan"),
    (".ch", "Switzerland"),
    (".es", "Spain"),
    (".it", "Italy"),
    (".com.br", "Brazil"),
    (".br", "Brazil"),
    (".com.mx", "Mexico"),
    (".mx", "Mexico"),
    (".co.za", "South Africa"),
    (".za", "South Africa"),
    (".co.nz", "New Zealand"),
    (".nz", "New Zealand"),
    (".com.my", "Malaysia"),
    (".my", "Malaysia"),
    (".co.id", "Indonesia"),
    (".id", "Indonesia"),
    (".com.ph", "Philippines"),
    (".ph", "Philippines"),
    (".com.sa", "Saudi Arabia"),
    (".sa", "Saudi Arabia"),
    (".qa", "Qatar"),
    (".com.pk", "Pakistan"),
    (".pk", "Pakistan"),
    (".com.bd", "Bangladesh"),
    (".bd", "Bangladesh"),
    (".com.np", "Nepal"),
    (".np", "Nepal"),
    (".lk", "Sri Lanka"),
    (".ie", "Ireland"),
    (".com.hk", "Hong Kong"),
    (".hk", "Hong Kong"),
    (".co.kr", "South Korea"),
    (".kr", "South Korea"),
    (".se", "Sweden"),
    (".no", "Norway"),
    (".dk", "Denmark"),
    (".pl", "Poland"),
    (".il", "Israel"),
    (".th", "Thailand"),
    (".vn", "Vietnam"),
    (".ng", "Nigeria"),
    (".ke", "Kenya"),
]

_PHONE_PREFIX_COUNTRIES: List[Tuple[str, str]] = [
    ("+971", "United Arab Emirates"),
    ("+966", "Saudi Arabia"),
    ("+974", "Qatar"),
    ("+977", "Nepal"),
    ("+880", "Bangladesh"),
    ("+353", "Ireland"),
    ("+91", "India"),
    ("+44", "United Kingdom"),
    ("+65", "Singapore"),
    ("+61", "Australia"),
    ("+49", "Germany"),
    ("+33", "France"),
    ("+81", "Japan"),
    ("+41", "Switzerland"),
    ("+31", "Netherlands"),
    ("+34", "Spain"),
    ("+39", "Italy"),
    ("+55", "Brazil"),
    ("+52", "Mexico"),
    ("+60", "Malaysia"),
    ("+62", "Indonesia"),
    ("+63", "Philippines"),
    ("+92", "Pakistan"),
    ("+94", "Sri Lanka"),
    ("+27", "South Africa"),
    ("+64", "New Zealand"),
    ("+82", "South Korea"),
    ("+86", "China"),
    ("+1", "United States / Canada"),
]


def normalize_country_name(raw: str) -> str:
    """Normalize common country abbreviations and capitalization."""
    cleaned = " ".join(str(raw or "").strip().split())
    if not cleaned:
        return ""
    lowered = cleaned.lower().strip(".,")
    if lowered in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[lowered]
    return cleaned[:80]


def infer_country(
    location_address: str = "",
    phones: Optional[List[str]] = None,
    domain: str = "",
    explicit_country: str = "",
) -> str:
    """Infer canonical country from explicit field, address text, domain ccTLD, or phone prefix."""
    explicit = normalize_country_name(explicit_country)
    if explicit:
        return explicit

    addr_lower = f" {str(location_address or '').lower()} "
    if addr_lower.strip():
        for phrase, country in _LOCATION_HINTS:
            if re.search(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", addr_lower):
                return country

    dom = normalize_domain(domain)
    if dom:
        for suffix, country in _CCTLD_COUNTRIES:
            if dom.endswith(suffix):
                return country

    for phone in phones or []:
        compact = re.sub(r"[\s.\-()]", "", str(phone))
        for prefix, country in _PHONE_PREFIX_COUNTRIES:
            if compact.startswith(prefix):
                return country

    return ""


class Database:
    """Thread-safe SQLite database for leads, URL queue, keywords, and job state."""

    def __init__(self, db_path: str | Path = "leads_data.db") -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS keywords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    keyword TEXT UNIQUE NOT NULL,
                    origin TEXT NOT NULL DEFAULT 'seed',
                    status TEXT NOT NULL DEFAULT 'pending',
                    urls_found INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS url_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT UNIQUE NOT NULL,
                    url TEXT NOT NULL,
                    source_keyword TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT UNIQUE NOT NULL,
                    website_name TEXT NOT NULL,
                    website_url TEXT NOT NULL,
                    source_keyword TEXT NOT NULL,
                    emails TEXT NOT NULL DEFAULT '[]',
                    phones TEXT NOT NULL DEFAULT '[]',
                    whatsapp_numbers TEXT NOT NULL DEFAULT '[]',
                    whatsapp_links TEXT NOT NULL DEFAULT '[]',
                    instagram TEXT NOT NULL DEFAULT '[]',
                    linkedin TEXT NOT NULL DEFAULT '[]',
                    facebook TEXT NOT NULL DEFAULT '[]',
                    youtube TEXT NOT NULL DEFAULT '[]',
                    twitter_x TEXT NOT NULL DEFAULT '[]',
                    telegram TEXT NOT NULL DEFAULT '[]',
                    business_summary TEXT DEFAULT '',
                    location_address TEXT DEFAULT '',
                    country TEXT DEFAULT '',
                    pages_crawled INTEGER NOT NULL DEFAULT 1,
                    discovered_keywords TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                """
            )
            cols = {
                row["name"]
                for row in cur.execute("PRAGMA table_info(leads);").fetchall()
            }
            if "country" not in cols:
                cur.execute("ALTER TABLE leads ADD COLUMN country TEXT DEFAULT '';")
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_url_queue_status
                ON url_queue(status, id);
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_leads_created
                ON leads(id DESC);
                """
            )
            self._conn.commit()

    def reset_all(self) -> None:
        """Clear all crawl data (keywords, URL queue, and leads) for a fresh run."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM leads;")
            cur.execute("DELETE FROM url_queue;")
            cur.execute("DELETE FROM keywords;")
            self._conn.commit()

    def requeue_in_progress(self) -> int:
        """Reset any interrupted 'processing' queue entries back to 'queued'."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                UPDATE url_queue
                SET status = 'queued', updated_at = ?
                WHERE status = 'processing';
                """,
                (utc_now_iso(),),
            )
            cur.execute(
                """
                UPDATE keywords
                SET status = 'pending'
                WHERE status = 'searching';
                """
            )
            self._conn.commit()
            return cur.rowcount

    # ------------------------------------------------------------------
    # Keywords
    # ------------------------------------------------------------------
    def add_keyword(self, keyword: str, origin: str = "expanded") -> bool:
        cleaned = " ".join(keyword.strip().split())
        if not cleaned or len(cleaned) < 2:
            return False
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO keywords (keyword, origin, status, created_at)
                    VALUES (?, ?, 'pending', ?)
                    """,
                    (cleaned.lower(), origin, utc_now_iso()),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def add_keywords_bulk(self, keywords: List[str], origin: str = "expanded") -> List[str]:
        added: List[str] = []
        for kw in keywords:
            if self.add_keyword(kw, origin=origin):
                added.append(" ".join(kw.strip().split()).lower())
        return added

    def claim_next_keyword(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            row = cur.execute(
                """
                SELECT id, keyword, origin, status, urls_found, created_at
                FROM keywords
                WHERE status = 'pending'
                ORDER BY id ASC
                LIMIT 1;
                """
            ).fetchone()
            if not row:
                return None
            cur.execute(
                "UPDATE keywords SET status = 'searching' WHERE id = ?;",
                (row["id"],),
            )
            self._conn.commit()
            return dict(row)

    def mark_keyword_done(self, keyword_id: int, urls_found: int) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                UPDATE keywords
                SET status = 'done', urls_found = ?
                WHERE id = ?;
                """,
                (urls_found, keyword_id),
            )
            self._conn.commit()

    def list_keywords(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, keyword, origin, status, urls_found, created_at FROM keywords ORDER BY id ASC;"
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_keyword(self, keyword_id: int) -> Optional[Dict[str, Any]]:
        """Delete a keyword from the pipeline by ID and return the deleted record."""
        with self._lock:
            cur = self._conn.cursor()
            row = cur.execute(
                "SELECT id, keyword, origin, status, urls_found, created_at FROM keywords WHERE id = ?;",
                (keyword_id,),
            ).fetchone()
            if not row:
                return None
            cur.execute("DELETE FROM keywords WHERE id = ?;", (keyword_id,))
            self._conn.commit()
            return dict(row)

    # ------------------------------------------------------------------
    # URL Queue
    # ------------------------------------------------------------------
    def get_known_domains(self) -> Set[str]:
        with self._lock:
            q_rows = self._conn.execute("SELECT domain FROM url_queue;").fetchall()
            l_rows = self._conn.execute("SELECT domain FROM leads;").fetchall()
            return {r["domain"] for r in q_rows} | {r["domain"] for r in l_rows}

    def enqueue_urls(self, items: List[Dict[str, str]]) -> int:
        """Insert unique-domain URLs into queue. Returns count inserted."""
        now = utc_now_iso()
        inserted = 0
        with self._lock:
            cur = self._conn.cursor()
            for item in items:
                url = item.get("url", "").strip()
                domain = normalize_domain(url)
                if not domain:
                    continue
                source_kw = item.get("source_keyword", "").strip()
                try:
                    cur.execute(
                        """
                        INSERT INTO url_queue (domain, url, source_keyword, status, created_at, updated_at)
                        VALUES (?, ?, ?, 'queued', ?, ?);
                        """,
                        (domain, url, source_kw, now, now),
                    )
                    inserted += 1
                except sqlite3.IntegrityError:
                    continue
            self._conn.commit()
        return inserted

    def claim_next_url(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            row = cur.execute(
                """
                SELECT id, domain, url, source_keyword
                FROM url_queue
                WHERE status = 'queued'
                ORDER BY id ASC
                LIMIT 1;
                """
            ).fetchone()
            if not row:
                return None
            cur.execute(
                "UPDATE url_queue SET status = 'processing', updated_at = ? WHERE id = ?;",
                (utc_now_iso(), row["id"]),
            )
            self._conn.commit()
            return dict(row)

    def mark_url_status(self, queue_id: int, status: str, error_message: str = "") -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                UPDATE url_queue
                SET status = ?, error_message = ?, updated_at = ?
                WHERE id = ?;
                """,
                (status, error_message[:500], utc_now_iso(), queue_id),
            )
            self._conn.commit()

    def count_queued_urls(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM url_queue WHERE status = 'queued';"
            ).fetchone()
            return int(row["cnt"]) if row else 0

    # ------------------------------------------------------------------
    # Leads
    # ------------------------------------------------------------------
    def save_lead(self, lead: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        domain = normalize_domain(lead.get("website_url", ""))
        if not domain:
            return None

        location_address = str(lead.get("location_address") or "")
        phones_list = lead.get("phones") or []
        country = infer_country(
            location_address=location_address,
            phones=phones_list,
            domain=domain,
            explicit_country=str(lead.get("country") or ""),
        )

        payload = {
            "domain": domain,
            "website_name": str(lead.get("website_name") or domain)[:200],
            "website_url": str(lead.get("website_url") or ""),
            "source_keyword": str(lead.get("source_keyword") or ""),
            "emails": json.dumps(lead.get("emails") or [], ensure_ascii=False),
            "phones": json.dumps(phones_list, ensure_ascii=False),
            "whatsapp_numbers": json.dumps(lead.get("whatsapp_numbers") or [], ensure_ascii=False),
            "whatsapp_links": json.dumps(lead.get("whatsapp_links") or [], ensure_ascii=False),
            "instagram": json.dumps(lead.get("instagram") or [], ensure_ascii=False),
            "linkedin": json.dumps(lead.get("linkedin") or [], ensure_ascii=False),
            "facebook": json.dumps(lead.get("facebook") or [], ensure_ascii=False),
            "youtube": json.dumps(lead.get("youtube") or [], ensure_ascii=False),
            "twitter_x": json.dumps(lead.get("twitter_x") or [], ensure_ascii=False),
            "telegram": json.dumps(lead.get("telegram") or [], ensure_ascii=False),
            "business_summary": str(lead.get("business_summary") or ""),
            "location_address": location_address,
            "country": country,
            "pages_crawled": int(lead.get("pages_crawled") or 1),
            "discovered_keywords": json.dumps(
                lead.get("discovered_keywords") or [], ensure_ascii=False
            ),
            "created_at": utc_now_iso(),
        }

        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO leads (
                        domain, website_name, website_url, source_keyword,
                        emails, phones, whatsapp_numbers, whatsapp_links,
                        instagram, linkedin, facebook, youtube, twitter_x, telegram,
                        business_summary, location_address, country, pages_crawled,
                        discovered_keywords, created_at
                    ) VALUES (
                        :domain, :website_name, :website_url, :source_keyword,
                        :emails, :phones, :whatsapp_numbers, :whatsapp_links,
                        :instagram, :linkedin, :facebook, :youtube, :twitter_x, :telegram,
                        :business_summary, :location_address, :country, :pages_crawled,
                        :discovered_keywords, :created_at
                    );
                    """,
                    payload,
                )
                lead_id = cur.lastrowid
                self._conn.commit()
                row = cur.execute("SELECT * FROM leads WHERE id = ?;", (lead_id,)).fetchone()
                return self._deserialize_lead(row) if row else None
            except sqlite3.IntegrityError:
                return None

    def _deserialize_lead(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        for field in (
            "emails",
            "phones",
            "whatsapp_numbers",
            "whatsapp_links",
            "instagram",
            "linkedin",
            "facebook",
            "youtube",
            "twitter_x",
            "telegram",
            "discovered_keywords",
        ):
            try:
                d[field] = json.loads(d.get(field) or "[]")
            except json.JSONDecodeError:
                d[field] = []
        if not d.get("country"):
            d["country"] = infer_country(
                location_address=d.get("location_address", ""),
                phones=d.get("phones") or [],
                domain=d.get("domain", ""),
            )
        return d

    def list_leads(self, limit: int = 1000) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM leads ORDER BY id DESC LIMIT ?;",
                (limit,),
            ).fetchall()
            return [self._deserialize_lead(r) for r in rows]

    def get_stats(self) -> Dict[str, int]:
        with self._lock:
            cur = self._conn.cursor()
            leads_count = cur.execute("SELECT COUNT(*) FROM leads;").fetchone()[0]
            queued_count = cur.execute(
                "SELECT COUNT(*) FROM url_queue WHERE status = 'queued';"
            ).fetchone()[0]
            processing_count = cur.execute(
                "SELECT COUNT(*) FROM url_queue WHERE status = 'processing';"
            ).fetchone()[0]
            visited_count = cur.execute(
                "SELECT COUNT(*) FROM url_queue WHERE status IN ('done', 'failed');"
            ).fetchone()[0]
            keywords_total = cur.execute("SELECT COUNT(*) FROM keywords;").fetchone()[0]
            keywords_pending = cur.execute(
                "SELECT COUNT(*) FROM keywords WHERE status = 'pending';"
            ).fetchone()[0]

            rows = cur.execute(
                "SELECT emails, phones, whatsapp_numbers, whatsapp_links FROM leads;"
            ).fetchall()
            emails_total = 0
            phones_total = 0
            whatsapp_total = 0
            for r in rows:
                emails_total += len(json.loads(r["emails"] or "[]"))
                phones_total += len(json.loads(r["phones"] or "[]"))
                whatsapp_total += max(
                    len(json.loads(r["whatsapp_numbers"] or "[]")),
                    len(json.loads(r["whatsapp_links"] or "[]")),
                )

            return {
                "leads_count": int(leads_count),
                "queued_urls": int(queued_count),
                "processing_urls": int(processing_count),
                "visited_urls": int(visited_count),
                "keywords_total": int(keywords_total),
                "keywords_pending": int(keywords_pending),
                "emails_found": emails_total,
                "phones_found": phones_total,
                "whatsapp_found": whatsapp_total,
            }

    # ------------------------------------------------------------------
    # Exports
    # ------------------------------------------------------------------
    EXPORT_HEADERS = [
        "ID",
        "Website Name",
        "Website URL",
        "Domain",
        "Source Keyword",
        "Emails",
        "Phone Numbers",
        "WhatsApp Numbers",
        "WhatsApp Links",
        "Instagram",
        "LinkedIn",
        "Facebook",
        "YouTube",
        "X (Twitter)",
        "Telegram",
        "Location / Address",
        "Country",
        "Business Summary",
        "Pages Crawled",
        "Discovered Keywords",
        "Scraped At (UTC)",
    ]

    def _lead_to_row(self, lead: Dict[str, Any]) -> List[Any]:
        return [
            lead["id"],
            lead["website_name"],
            lead["website_url"],
            lead["domain"],
            lead["source_keyword"],
            ", ".join(lead["emails"]),
            ", ".join(lead["phones"]),
            ", ".join(lead["whatsapp_numbers"]),
            ", ".join(lead["whatsapp_links"]),
            ", ".join(lead["instagram"]),
            ", ".join(lead["linkedin"]),
            ", ".join(lead["facebook"]),
            ", ".join(lead["youtube"]),
            ", ".join(lead["twitter_x"]),
            ", ".join(lead["telegram"]),
            lead["location_address"],
            lead.get("country", ""),
            lead["business_summary"],
            lead["pages_crawled"],
            ", ".join(lead["discovered_keywords"]),
            lead["created_at"],
        ]

    def export_csv_bytes(self) -> bytes:
        leads = list(reversed(self.list_leads(limit=50000)))
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(self.EXPORT_HEADERS)
        for lead in leads:
            writer.writerow(self._lead_to_row(lead))
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    def export_excel_bytes(self) -> bytes:
        leads = list(reversed(self.list_leads(limit=50000)))
        wb = Workbook()
        ws = wb.active
        ws.title = "Leads"

        header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        ws.append(self.EXPORT_HEADERS)
        for col_idx in range(1, len(self.EXPORT_HEADERS) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="left", vertical="center")

        for lead in leads:
            ws.append(self._lead_to_row(lead))

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(self.EXPORT_HEADERS))}{max(1, len(leads) + 1)}"

        for col_idx, header in enumerate(self.EXPORT_HEADERS, start=1):
            max_len = len(header)
            for row_idx in range(2, len(leads) + 2):
                val = str(ws.cell(row=row_idx, column=col_idx).value or "")
                max_len = max(max_len, min(len(val), 60))
            ws.column_dimensions[get_column_letter(col_idx)].width = max_len + 4

        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
