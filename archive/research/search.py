"""Bing Web Search API wrapper.

Primary search engine for company research.
Each call to search_company() runs all query variants,
deduplicates results by URL, and returns a flat list.
"""

import logging
import os

import requests

log = logging.getLogger(__name__)

BING_ENDPOINT = "https://api.bing.microsoft.com/v7.0/search"
RESULTS_PER_QUERY = 5


def _build_queries(company_name: str) -> list[tuple[str, str]]:
    """Return (query_string, query_source) pairs for a company."""
    n = company_name
    return [
        (f'"{n}" company', "general"),
        (f'"{n}" startup', "general"),
        (f'"{n}" funding', "funding"),
        (f'"{n}" seed OR "Series A"', "funding"),
        (f'site:linkedin.com/company "{n}"', "linkedin"),
        (f'site:crunchbase.com "{n}"', "crunchbase"),
        (f'site:techcrunch.com "{n}"', "techcrunch"),
    ]


def _bing_search(
    query: str,
    query_source: str,
    api_key: str,
    count: int = RESULTS_PER_QUERY,
) -> list[dict]:
    headers = {"Ocp-Apim-Subscription-Key": api_key}
    params = {"q": query, "count": count, "textDecorations": False, "mkt": "en-US"}
    resp = requests.get(BING_ENDPOINT, headers=headers, params=params, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    results = []
    for rank, item in enumerate(data.get("webPages", {}).get("value", []), start=1):
        results.append({
            "url": item.get("url", ""),
            "title": item.get("name", ""),
            "snippet": item.get("snippet", ""),
            "query_source": query_source,
            "rank": rank,
        })
    return results


def search_company(company_name: str) -> list[dict]:
    """Run all query variants for a company and return deduplicated SearchResults.

    Raises ValueError if BING_SEARCH_API_KEY is not set.
    """
    api_key = os.environ.get("BING_SEARCH_API_KEY", "")
    if not api_key:
        raise ValueError("BING_SEARCH_API_KEY not set in environment")

    queries = _build_queries(company_name)
    seen_urls: set[str] = set()
    results: list[dict] = []

    for query, source in queries:
        try:
            hits = _bing_search(query, source, api_key)
            for hit in hits:
                url = hit["url"]
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    results.append(hit)
            log.debug("  [search] %r → %d results", query, len(hits))
        except Exception as exc:
            log.warning("  [search] query failed %r: %s", query, exc)

    log.info("  [search] %d unique URLs for %r", len(results), company_name)
    return results
