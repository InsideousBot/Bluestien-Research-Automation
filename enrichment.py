"""Startup enrichment: one OpenAI Responses API call per company.

Uses GPT-4o with the web_search_preview tool to fill all Airtable fields
from the local evidence corpus plus live web lookups.

One call per company; result saved as final_structured.json in the company dir.
"""

import json
import logging
import os
import re
from pathlib import Path

from openai import OpenAI

log = logging.getLogger(__name__)

MAX_CORPUS_CHARS = 100_000  # hard cap to stay within token budget

# ── Dropdown constraints ───────────────────────────────────────────────────────

FUNDRAISING_STAGES = ["Pre-Seed", "Seed", "Series A", "Series B", "Growth"]
BUSINESS_TYPES     = ["B2B", "B2B/B2C", "B2C"]
CATEGORIES         = ["Digital Tech", "Deeptech", "High Growth Consumer", "Next-Gen Commerce"]
HOW_CONNECTED      = [
    "Through an accelerator, list, or event",
    "I found you on my own",
    "You reached out to me",
    "An investor introduced us",
    "An operator or founder introduced us",
]

# ── Prompts ────────────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """\
You are a startup due-diligence analyst. You will receive a company name and an \
evidence corpus (email subject, email body, pitch deck text, extracted URLs) for \
an early-stage startup.

Your job:
1. Use the evidence corpus as your primary source of truth.
2. Use web search to fill gaps: official website, LinkedIn company page, location, \
product/service description, fundraising stage, founder names and LinkedIn URLs.
3. Categorise every dropdown field strictly to exactly one allowed value.

Strict rules:
- Map ALL dropdown fields to EXACTLY one allowed value listed below. Use null if no value fits.
- Return null for any field you cannot determine with reasonable confidence.
- Do NOT hallucinate URLs, company names, or facts.
- Output ONLY valid JSON — no markdown fences, no commentary outside the JSON object.
- You MUST always output EVERY field in the schema, even if the value is null. Never omit a field.
- You MUST always output the founder_information object with all three fields \
(founder_first_last_name, founder_email_address, founder_personal_linkedin), \
even if no founder can be identified — set each field to null in that case.
- You MUST always output the cofounder_information object with all three fields \
(cofounder_first_last_name, cofounder_email_address, cofounder_linkedin), \
even if there is no co-founder — set each field to null in that case. \
Do NOT omit cofounder_information under any circumstances.

Allowed values:
  fundraising_stage : {fundraising_stages}
  business_type     : {business_types}
  category          : {categories}
  how_did_we_get_connected : {how_connected}

Required output schema (respond with this exact structure and nothing else):
{{
  "startup_information": {{
    "company_name": "string",
    "company_website": "string or null",
    "company_linkedin": "string or null",
    "location_city_state_country": "string or null",
    "fundraising_stage": "Pre-Seed|Seed|Series A|Series B|Growth|null",
    "business_type": "B2B|B2B/B2C|B2C|null",
    "category": "Digital Tech|Deeptech|High Growth Consumer|Next-Gen Commerce|null",
    "notes": "string or null",
    "intake": "string or null"
  }},
  "founder_information": {{
    "founder_first_last_name": "string or null",
    "founder_email_address": "string or null",
    "founder_personal_linkedin": "string or null"
  }},
  "cofounder_information": {{
    "cofounder_first_last_name": "string or null",
    "cofounder_email_address": "string or null",
    "cofounder_linkedin": "string or null"
  }},
  "how_did_we_get_connected": "string or null",
  "confidence_summary": {{"field_name": 0.0}},
  "evidence_urls": ["string"]
}}"""

_USER_TEMPLATE = """\
Company: {company_name}

Evidence Corpus:
{corpus}"""

# ── JSON extraction ────────────────────────────────────────────────────────────

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]+?)\s*```", re.IGNORECASE)


def _parse_json_output(text: str) -> dict:
    """Parse JSON from model output, stripping markdown fences if present."""
    text = text.strip()
    fence_match = _JSON_FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()
    return json.loads(text)


# ── Output normalization ────────────────────────────────────────────────────────

_EMPTY_OUTPUT: dict = {
    "startup_information": {
        "company_name": None,
        "company_website": None,
        "company_linkedin": None,
        "location_city_state_country": None,
        "fundraising_stage": None,
        "business_type": None,
        "category": None,
        "notes": None,
        "intake": None,
    },
    "founder_information": {
        "founder_first_last_name": None,
        "founder_email_address": None,
        "founder_personal_linkedin": None,
    },
    "cofounder_information": {
        "cofounder_first_last_name": None,
        "cofounder_email_address": None,
        "cofounder_linkedin": None,
    },
    "how_did_we_get_connected": None,
    "confidence_summary": {},
    "evidence_urls": [],
}


def _normalize(raw: dict) -> dict:
    """Merge GPT output into the canonical schema so every field is always present.

    Any key present in raw overwrites the default; any key absent in raw keeps
    the null default. Nested objects (startup_information, founder_information,
    cofounder_information) are merged field-by-field so a partially-returned
    sub-object is still filled out completely.
    """
    import copy
    result = copy.deepcopy(_EMPTY_OUTPUT)

    for top_key, default_val in result.items():
        if top_key not in raw:
            continue
        raw_val = raw[top_key]
        if isinstance(default_val, dict) and isinstance(raw_val, dict):
            # Merge sub-object field by field; keep null default for missing keys
            result[top_key] = {**default_val, **raw_val}
        else:
            result[top_key] = raw_val

    return result


# ── Per-company enrichment ─────────────────────────────────────────────────────

def enrich_company(
    company_name: str,
    company_dir: Path,
    company_slug: str,
    corpus: str,
) -> dict:
    """Make one OpenAI Responses API call with web search for a single company.

    Reads OPENAI_API_KEY (required) and OPENAI_MODEL (optional, default gpt-4o)
    from the environment.

    Saves the parsed result to {company_dir}/final_structured.json.
    Returns the parsed result dict.
    """
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not set in environment")

    model = os.environ.get("OPENAI_MODEL", "gpt-4o")
    client = OpenAI(api_key=api_key)

    # Truncate corpus if needed
    corpus_input = corpus[:MAX_CORPUS_CHARS]
    if len(corpus) > MAX_CORPUS_CHARS:
        log.warning(
            "  [enrich] corpus truncated %d → %d chars for %r",
            len(corpus), MAX_CORPUS_CHARS, company_name,
        )

    system = _SYSTEM_PROMPT.format(
        fundraising_stages=", ".join(FUNDRAISING_STAGES),
        business_types=", ".join(BUSINESS_TYPES),
        categories=", ".join(CATEGORIES),
        how_connected=", ".join(HOW_CONNECTED),
    )
    user_message = _USER_TEMPLATE.format(
        company_name=company_name,
        corpus=corpus_input,
    )

    log.info("  [enrich] calling %s (web_search_preview) for %r", model, company_name)
    response = client.responses.create(
        model=model,
        tools=[{"type": "web_search_preview"}],
        instructions=system,
        input=user_message,
    )

    raw_output = response.output_text
    log.debug("  [enrich] raw output (%d chars): %.200s…", len(raw_output), raw_output)

    # Save raw output alongside the parsed result for debugging
    (company_dir / "final_structured_raw.txt").write_text(raw_output, encoding="utf-8")

    try:
        raw_result = _parse_json_output(raw_output)
    except json.JSONDecodeError as exc:
        log.error("  [enrich] JSON parse failed for %r: %s", company_name, exc)
        raise ValueError(f"OpenAI returned non-JSON output for {company_name!r}") from exc

    # Guarantee every field is present regardless of what GPT returned
    result = _normalize(raw_result)
    log.debug(
        "  [enrich] normalization: added missing keys %s",
        sorted(set(_EMPTY_OUTPUT) - set(raw_result)),
    )

    dest = company_dir / "final_structured.json"
    dest.write_text(json.dumps(result, indent=2), encoding="utf-8")
    log.info("  [enrich] saved final_structured.json for %r", company_name)

    return result


# ── Multi-company orchestration ────────────────────────────────────────────────

def enrich_all_companies(
    companies: list[str],
    company_dirs: dict[str, Path],
    company_slugs: dict[str, str],
    corpus_texts: dict[str, str],
) -> list[dict]:
    """Run enrichment for every company; never crash the whole run on one failure."""
    summaries: list[dict] = []
    for company in companies:
        slug = company_slugs[company]
        corpus = corpus_texts.get(slug, "")
        try:
            result = enrich_company(company, company_dirs[slug], slug, corpus)
            summaries.append({"company": company, "status": "ok", "result": result})
        except Exception as exc:
            log.error("[enrich] %r failed: %s", company, exc, exc_info=True)
            summaries.append({"company": company, "status": "error", "error": str(exc)})
    return summaries
