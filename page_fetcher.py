"""Fetch and extract readable content from web pages.

Uses trafilatura for boilerplate removal.
Falls back to basic HTML tag stripping when trafilatura is unavailable or fails.
"""

import hashlib
import logging
import re
from pathlib import Path

import requests

try:
    import trafilatura
    _HAS_TRAFILATURA = True
except ImportError:
    _HAS_TRAFILATURA = False

log = logging.getLogger(__name__)

MIN_CHARS = 300
MAX_PAGE_CHARS = 50_000

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_NEWS_DOMAINS = {
    "forbes", "businesswire", "prnewswire", "venturebeat", "reuters",
    "bloomberg", "wsj", "ft.com", "inc.com", "entrepreneur", "fastcompany",
    "wired", "axios", "theinformation", "sifted",
}


def _detect_source_type(url: str, query_source: str = "general") -> str:
    u = url.lower()
    if "linkedin.com/company" in u or "linkedin.com/in/" in u:
        return "linkedin"
    if "crunchbase.com" in u:
        return "crunchbase"
    if "techcrunch.com" in u:
        return "techcrunch"
    # Classify remaining by query intent or domain
    try:
        domain = u.split("//")[1].split("/")[0].replace("www.", "")
        if any(nd in domain for nd in _NEWS_DOMAINS):
            return "news"
    except Exception:
        pass
    if query_source in ("funding", "techcrunch"):
        return "news"
    return "official_site"


def _extract_text(html: str) -> str:
    if _HAS_TRAFILATURA:
        text = trafilatura.extract(html, include_tables=False, include_comments=False)
        if text:
            return text
    # Fallback: strip tags, collapse whitespace
    text = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&[a-z]+;", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def fetch_and_extract(url: str, query_source: str = "general") -> dict | None:
    """Fetch a URL and return an ExtractedPage dict, or None if unusable.

    Returns:
        {url, source_type, text, char_count} or None
    """
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=15, allow_redirects=True)
        if resp.status_code != 200:
            log.debug("  [fetch] %s → HTTP %d", url, resp.status_code)
            return None
        content_type = resp.headers.get("Content-Type", "")
        if "text/html" not in content_type and "text/plain" not in content_type:
            log.debug("  [fetch] %s skipped — content-type: %s", url, content_type)
            return None
        text = _extract_text(resp.text)
        if len(text) < MIN_CHARS:
            log.debug("  [fetch] %s skipped — only %d chars", url, len(text))
            return None
        text = text[:MAX_PAGE_CHARS]
        source_type = _detect_source_type(url, query_source)
        return {
            "url": url,
            "source_type": source_type,
            "text": text,
            "char_count": len(text),
        }
    except requests.exceptions.Timeout:
        log.warning("  [fetch] timeout: %s", url)
        return None
    except Exception as exc:
        log.warning("  [fetch] error %s: %s", url, exc)
        return None


def save_page(company_dir: Path, page: dict) -> Path:
    """Write a fetched page to {company_dir}/pages/{source_type}_{hash}.txt."""
    pages_dir = company_dir / "pages"
    pages_dir.mkdir(exist_ok=True)
    url_hash = hashlib.md5(page["url"].encode()).hexdigest()[:10]
    dest = pages_dir / f"{page['source_type']}_{url_hash}.txt"
    dest.write_text(f"URL: {page['url']}\n\n{page['text']}", encoding="utf-8")
    return dest
