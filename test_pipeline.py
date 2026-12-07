"""Automated verification suite for database, keyword expander, search, crawler, extractor, and FastAPI."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from crawler import CrawledSiteData, DeepCrawler
from database import Database, infer_country, normalize_domain
from extractor import LeadExtractor
from keyword_expander import KeywordExpander
from main import StartCrawlRequest, app
from search_engine import SearchEngine, is_valid_lead_url


def test_database_and_exports() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "test.db")
        assert normalize_domain("https://www.ExampleTrading.com/contact?ref=1") == "exampletrading.com"

        added = db.add_keywords_bulk(["trading courses", "forex brokers", "trading courses"], origin="expanded")
        assert added == ["trading courses", "forex brokers"]
        kws = db.list_keywords()
        assert len(kws) == 2
        deleted = db.delete_keyword(kws[1]["id"])
        assert deleted is not None and deleted["keyword"] == "forex brokers"
        assert len(db.list_keywords()) == 1

        enqueued = db.enqueue_urls(
            [
                {"url": "https://www.alphatrade.in/about", "source_keyword": "trading courses"},
                {"url": "https://alphatrade.in/contact", "source_keyword": "forex brokers"},
                {"url": "https://betafirm.com", "source_keyword": "forex brokers"},
            ]
        )
        assert enqueued == 2  # Strict domain deduplication

        saved = db.save_lead(
            {
                "website_name": "Alpha Trade Academy",
                "website_url": "https://www.alphatrade.in/",
                "source_keyword": "trading courses",
                "emails": ["hello@alphatrade.in"],
                "phones": ["+91 98765 43210"],
                "whatsapp_numbers": ["+91 98765 43210"],
                "whatsapp_links": ["https://wa.me/919876543210"],
                "instagram": ["https://instagram.com/alphatrade"],
                "linkedin": ["https://linkedin.com/company/alpha-trade"],
                "facebook": [],
                "youtube": [],
                "twitter_x": [],
                "telegram": ["https://t.me/alphatrade"],
                "business_summary": "Stock and options trading education platform.",
                "location_address": "Mumbai, Maharashtra, India",
                "pages_crawled": 4,
                "discovered_keywords": ["options trading institute"],
            }
        )
        assert saved is not None
        assert saved["domain"] == "alphatrade.in"
        assert saved["country"] == "India"
        assert infer_country(location_address="Austin, Texas", domain="acme.com") == "United States"
        assert db.save_lead({"website_url": "https://alphatrade.in"}) is None

        csv_bytes = db.export_csv_bytes()
        assert b"Alpha Trade Academy" in csv_bytes
        assert b"hello@alphatrade.in" in csv_bytes
        assert b"India" in csv_bytes

        xlsx_bytes = db.export_excel_bytes()
        assert xlsx_bytes[:2] == b"PK"  # Valid ZIP/XLSX container
        db.close()
    print("[PASS] test_database_and_exports")


def test_url_filtering_and_extractor() -> None:
    assert is_valid_lead_url("https://acme-trading.in/contact") is True
    assert is_valid_lead_url("https://en.wikipedia.org/wiki/Trading") is False
    assert is_valid_lead_url("https://www.facebook.com/acmetrading") is False
    assert is_valid_lead_url("https://www.youtube.com/watch?v=123") is False
    assert is_valid_lead_url("https://acme.com/brochure.pdf") is False

    sample_html_home = """
    <html>
      <head>
        <title>Apex Prop Trading | Institutional Desk</title>
        <meta name="description" content="Proprietary trading firm & algo desk based in Bengaluru." />
      </head>
      <body>
        <header><a href="/contact">Contact Us</a> <a href="/about-us">About</a></header>
        <main>
          <p>Reach us at support@apextraders.in or sales [at] apextraders [dot] in.</p>
          <p>Ignore dummy logo@2x.png and test@example.com.</p>
          <p>Call India Desk: +91 98201 55443 or US Desk: +1 (415) 555-0192.</p>
          <p>WhatsApp Advisory: +91 98201 55444</p>
          <p>Office Address: 42 MG Road, Indiranagar, Bengaluru, Karnataka 560038</p>
        </main>
        <footer>
          <a href="https://wa.me/919820155444">Chat on WhatsApp</a>
          <a href="https://instagram.com/apextraders_in">Instagram</a>
          <a href="https://www.linkedin.com/company/apex-prop-traders">LinkedIn</a>
          <a href="https://x.com/apextraders">X</a>
          <a href="https://t.me/apextraders_channel">Telegram</a>
          <a href="/privacy-policy">Privacy Policy</a>
        </footer>
      </body>
    </html>
    """
    site = CrawledSiteData(domain="apextraders.in", root_url="https://apextraders.in/")
    crawler = DeepCrawler(scraper_mode="httpx")
    candidates = crawler._parse_page_links_and_text(
        "https://apextraders.in/", "apextraders.in", sample_html_home, site
    )
    site.pages_crawled = 1
    site.combined_text = "\n".join(site.page_texts)

    # Verify /contact is highest-priority internal link discovered
    assert any("contact" in url and score >= 95 for score, url in candidates)

    extractor = LeadExtractor(gemini_api_key="")
    lead = asyncio.run(extractor.extract_lead(site, source_keyword="proprietary trading firms", provider="heuristic"))

    assert "support@apextraders.in" in lead["emails"]
    assert "sales@apextraders.in" in lead["emails"]
    assert all("example.com" not in e and "2x.png" not in e for e in lead["emails"])
    assert "+91 98201 55443" in lead["phones"]
    assert "+14155550192" in lead["phones"]
    assert "+91 98201 55444" in lead["whatsapp_numbers"]
    assert "https://wa.me/919820155444" in lead["whatsapp_links"]
    assert any("apextraders_in" in ig for ig in lead["instagram"])
    assert any("apex-prop-traders" in li for li in lead["linkedin"])
    assert any("apextraders" in x for x in lead["twitter_x"])
    assert any("apextraders_channel" in tg for tg in lead["telegram"])
    assert "Bengaluru" in lead["location_address"]
    print("[PASS] test_url_filtering_and_extractor")


def test_keyword_expander_and_fastapi() -> None:
    expander = KeywordExpander(gemini_api_key="")
    kws, used = asyncio.run(expander.expand_seed("trading", provider="heuristic", target_count=12))
    assert len(kws) == 12
    assert used == "heuristic"

    discovered, _ = asyncio.run(
        expander.discover_from_context(
            "trading",
            ["Options advisory desk offering algorithmic execution and quantitative portfolio management."],
            set(k.lower() for k in kws),
            provider="heuristic",
            target_count=5,
        )
    )
    assert len(discovered) >= 1

    with TestClient(app) as client:
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "LeadPulse AI" in r_home.text
        assert 'value="1000"' in r_home.text
        assert 'value="5000"' in r_home.text
        assert 'value="10000"' in r_home.text
        assert 'id="address-filter"' in r_home.text
        assert 'id="country-filter"' in r_home.text
        assert StartCrawlRequest(seed_keyword="trading", target_limit=10000).target_limit == 10000

        r_del_missing = client.delete("/api/keywords/999999")
        assert r_del_missing.status_code == 404

        r_state = client.get("/api/state")
        assert r_state.status_code == 200
        assert "status" in r_state.json()

        r_csv = client.get("/api/export/csv")
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers["content-type"]

        r_xlsx = client.get("/api/export/excel")
        assert r_xlsx.status_code == 200
        assert r_xlsx.content[:2] == b"PK"

        with client.websocket_connect("/ws") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "init"
    print("[PASS] test_keyword_expander_and_fastapi")


def test_end_to_end_multipage_crawl() -> None:
    """Spin up a local HTTP server with / and /contact and verify full crawler + extractor pipeline."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    pages = {
        "/": (
            "<html><head><title>Zenith Quant Trading</title>"
            "<meta name='description' content='Algorithmic trading systems & advisory.'></head>"
            "<body><h1>Zenith Quant</h1><a href='/contact'>Contact Us</a></body></html>"
        ),
        "/contact": (
            "<html><head><title>Contact Zenith Quant</title></head>"
            "<body><p>Email: desk@zenithquant.io</p>"
            "<p>Phone: +91 99887 76655</p>"
            "<a href='https://wa.me/919988776655'>WhatsApp</a>"
            "<a href='https://linkedin.com/company/zenith-quant'>LinkedIn</a>"
            "<p>Address: CyberHub Tower B, Gurugram, Haryana</p></body></html>"
        ),
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = pages.get(self.path, "").encode("utf-8")
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        async def run_crawl():
            crawler = DeepCrawler(max_subpages=3, scraper_mode="httpx")
            try:
                site = await crawler.crawl_website(f"http://127.0.0.1:{port}/")
                assert site is not None
                assert site.pages_crawled == 2
                extractor = LeadExtractor(gemini_api_key="")
                return await extractor.extract_lead(site, source_keyword="algo trading", provider="heuristic")
            finally:
                await crawler.close()

        lead = asyncio.run(run_crawl())
        assert "desk@zenithquant.io" in lead["emails"]
        assert "+91 99887 76655" in lead["phones"]
        assert "https://wa.me/919988776655" in lead["whatsapp_links"]
        assert any("zenith-quant" in x for x in lead["linkedin"])
        assert "Gurugram" in lead["location_address"]
    finally:
        server.shutdown()
        server.server_close()

    print("[PASS] test_end_to_end_multipage_crawl")


if __name__ == "__main__":
    test_database_and_exports()
    test_url_filtering_and_extractor()
    test_keyword_expander_and_fastapi()
    test_end_to_end_multipage_crawl()
    print("ALL VERIFICATION TESTS PASSED!")
