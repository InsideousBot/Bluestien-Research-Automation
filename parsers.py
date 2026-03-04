"""Parsers for structured fields embedded in email subjects/bodies."""

import re

# Handles all observed variants, tried in order (most specific first):
#   PITCHDECK [Company: Acme, Widget]       – no colon, bracket form
#   PITCHDECK: [Company: Acme, Widget]      – colon then bracket form  ← actual Zapier format
#   PITCHDECK [Companies: Acme, Widget]     – plural, no colon
#   PITCHDECK: [Companies: Acme, Widget]    – plural, colon
#   PITCHDECK Company: Acme, Widget         – no brackets at all
#   PITCHDECK: Acme, Widget                 – bare colon fallback
# All case-insensitive.
_PATTERNS = [
    re.compile(r"PITCHDECK:?\s*\[Compan(?:y|ies):\s*(.+?)\]", re.IGNORECASE),
    re.compile(r"PITCHDECK\s+Compan(?:y|ies):\s*(.+)", re.IGNORECASE),
    re.compile(r"PITCHDECK:\s*(.+)", re.IGNORECASE),
]


def parse_pitchdeck_companies(text: str) -> list[str]:
    """Return the company list from a PITCHDECK header, or [] if not found.

    Searches `text` (typically the email subject, optionally the body)
    and returns each company name stripped of leading/trailing whitespace.
    Tries multiple pattern variants to handle different formats.
    """
    if not text:
        return []
    for pattern in _PATTERNS:
        match = pattern.search(text)
        if match:
            raw = match.group(1).strip().rstrip("]")
            companies = [name.strip() for name in raw.split(",") if name.strip()]
            if companies:
                return companies
    return []
