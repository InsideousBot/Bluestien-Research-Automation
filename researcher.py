"""Research orchestration: search → fetch → corpus for each company.

Called after attachment matching.  For each company:
  1. Run Bing search queries
  2. Fetch & extract top URLs
  3. Optionally call Crunchbase API directly
  4. Build evidence_corpus.txt
  5. Return JSON summary
"""

import json
import logging
import os
from pathlib import Path

import requests

import search as search_mod
import page_fetcher

log = logging.getLogger(__name__)

MAX_URLS_PER_COMPANY = 12
MAX_CORPUS_CHARS = 200_000

_SOURCE_ORDER = ["official_site", "linkedin", "crunchbase", "techcrunch", "news", "other"]
_SOURCE_LABELS = {
    "official_site": "Official Site",
    "linkedin": "LinkedIn",
    "crunchbase": "Crunchbase",
    "techcrunch": "TechCrunch",
    "news": "News",
    "other": "Other",
}


# ── Evidence corpus builder ────────────────────────────────────────────────────

def _build_evidence_corpus(
    email_body: str,
    attachment_texts: dict[str, str],
    pages: list[dict],
) -> str:
    parts: list[str] = []

    parts.append("=== EMAIL ===")
    parts.append(email_body.strip() if email_body else "(no email body)")

    parts.append("\n=== ATTACHMENTS ===")
    if attachment_texts:
        for filename, text in attachment_texts.items():
            parts.append(f"--- {filename} ---")
            parts.append(text.strip() if text else "(no text extracted)")
    else:
        parts.append("(no attachments)")

    # Group pages by source type, preserving source_order
    grouped: dict[str, list[dict]] = {k: [] for k in _SOURCE_ORDER}
    for page in pages:
        st = page["source_type"]
        if st not in grouped:
            grouped[st] = []
        grouped[st].append(page)

    for source_type in _SOURCE_ORDER:
        group = grouped.get(source_type, [])
        if not group:
            continue
        label = _SOURCE_LABELS.get(source_type, source_type)
        parts.append(f"\n=== WEB: {label} ===")
        for page in group:
            parts.append(f"URL: {page['url']}")
            parts.append(page["text"])

    return "\n\n".join(parts)


# ── Crunchbase direct API ──────────────────────────────────────────────────────

def _fetch_crunchbase_api(company_name: str, api_key: str) -> dict:
    """Call Crunchbase v4 search API and return raw JSON for the top match."""
    resp = requests.post(
        "https://api.crunchbase.com/api/v4/searches/organizations",
        headers={"X-cb-user-key": api_key, "Content-Type": "application/json"},
        json={
            "field_ids": [
                "short_description", "website_url", "linkedin",
                "funding_total", "last_funding_type",
                "location_identifiers", "founded_on",
            ],
            "query": [
                {
                    "type": "predicate",
                    "field_id": "facet_ids",
                    "operator_id": "includes",
                    "values": ["company"],
                },
                {
                    "type": "predicate",
                    "field_id": "name",
                    "operator_id": "contains",
                    "values": [company_name],
                },
            ],
            "limit": 1,
        },
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()


# ── Per-company research ───────────────────────────────────────────────────────

def research_company(
    company_name: str,
    company_dir: Path,
    email_body: str,
    attachment_texts: dict[str, str],
) -> dict:
    """Run the full research pipeline for one company.

    Returns a summary dict:
      {company, urls_fetched, total_corpus_characters,
       search_results_file, evidence_corpus_file}
    """
    log.info("  [research] %s", company_name)

    # STEP 1+2 — Search
    try:
        search_results = search_mod.search_company(company_name)
    except Exception as exc:
        log.error("  [research] search failed for %r: %s", company_name, exc)
        search_results = []

    search_results_path = company_dir / "search_results.json"
    search_results_path.write_text(json.dumps(search_results, indent=2), encoding="utf-8")
    log.info("  [research] %d search results saved", len(search_results))

    # STEP 3 — Fetch & extract pages
    (company_dir / "pages").mkdir(exist_ok=True)
    fetched_pages: list[dict] = []
    seen_text_hashes: set[int] = set()

    for result in search_results[:MAX_URLS_PER_COMPANY]:
        url = result["url"]
        query_source = result.get("query_source", "general")
        try:
            page = page_fetcher.fetch_and_extract(url, query_source)
            if page is None:
                continue
            # Deduplicate by content fingerprint (first 500 chars)
            content_hash = hash(page["text"][:500])
            if content_hash in seen_text_hashes:
                log.debug("  [research] duplicate content skipped: %s", url)
                continue
            seen_text_hashes.add(content_hash)
            page_fetcher.save_page(company_dir, page)
            fetched_pages.append(page)
            log.info("  [research] fetched %s (%d chars)", url, page["char_count"])
        except Exception as exc:
            log.warning("  [research] fetch error %s: %s", url, exc)

    log.info("  [research] %d pages fetched for %r", len(fetched_pages), company_name)

    # STEP 4 — Crunchbase direct API (optional)
    crunchbase_key = os.environ.get("CRUNCHBASE_API_KEY", "")
    if crunchbase_key:
        try:
            cb_data = _fetch_crunchbase_api(company_name, crunchbase_key)
            direct_api_path = company_dir / "direct_api_results.json"
            direct_api_path.write_text(json.dumps(cb_data, indent=2), encoding="utf-8")
            log.info("  [research] Crunchbase API result saved for %r", company_name)
        except Exception as exc:
            log.warning("  [research] Crunchbase API failed for %r: %s", company_name, exc)

    # STEP 5 — Build evidence corpus
    corpus = _build_evidence_corpus(email_body, attachment_texts, fetched_pages)
    corpus = corpus[:MAX_CORPUS_CHARS]
    corpus_path = company_dir / "evidence_corpus.txt"
    corpus_path.write_text(corpus, encoding="utf-8")
    log.info("  [research] corpus: %d chars → %s", len(corpus), corpus_path)

    return {
        "company": company_name,
        "urls_fetched": len(fetched_pages),
        "total_corpus_characters": len(corpus),
        "search_results_file": str(search_results_path),
        "evidence_corpus_file": str(corpus_path),
    }


# ── Multi-company orchestration ────────────────────────────────────────────────

def research_all_companies(
    companies: list[str],
    run_dir: Path,
    company_slugs: dict[str, str],
    email_body: str,
    all_attachment_texts: dict[str, str],
    company_to_attachments: dict[str, list[str]],
) -> list[dict]:
    """Research every company in the list, never crashing the whole run on a single failure."""
    summaries: list[dict] = []
    for company in companies:
        slug = company_slugs[company]
        company_dir = run_dir / slug
        # Only pass attachment texts assigned to this company
        assigned_files = company_to_attachments.get(company, [])
        attachment_texts = {f: all_attachment_texts[f] for f in assigned_files if f in all_attachment_texts}
        try:
            summary = research_company(company, company_dir, email_body, attachment_texts)
        except Exception as exc:
            log.error("[research] company %r failed entirely: %s", company, exc, exc_info=True)
            summary = {
                "company": company,
                "error": str(exc),
                "urls_fetched": 0,
                "total_corpus_characters": 0,
            }
        summaries.append(summary)
    return summaries
