"""Attachment-to-company matching.

Pure functions, no external dependencies (stdlib only).
"""

import re
import difflib
from collections import Counter


THRESHOLD = 0.1

DECK_KEYWORDS = {
    "founded", "team", "market", "traction", "revenue", "funding",
    "investors", "problem", "solution", "vision", "mission", "product",
    "roadmap", "go-to-market", "tam", "runway", "seed", "series", "pitch", "deck",
}

_SLIDE_MARKER_RE = re.compile(r"\[Slide \d+\]", re.IGNORECASE)

_PPTX_MIMES = {
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
}
_PDF_MIMES = {"application/pdf"}

_STOP_TOKENS = {
    "inc", "llc", "ltd", "corp", "co", "the", "a", "an", "and", "of",
    "for", "in", "on", "at", "by",
}


def _tokenize_company(name: str) -> list[str]:
    name = re.sub(r"[^\w\s]", " ", name.lower())
    return [t for t in name.split() if len(t) >= 2 and t not in _STOP_TOKENS]


def _tokenize_filename(filename: str) -> list[str]:
    # Strip extension
    stem = re.sub(r"\.[^.]+$", "", filename)
    stem = re.sub(r"[^\w]", " ", stem)
    return [t for t in stem.lower().split() if len(t) >= 2]


def _company_score(
    company_tokens: list[str],
    filename_tokens: list[str],
    text: str,
) -> float:
    if not company_tokens:
        return 0.0

    text_lower = text.lower()
    word_counts = Counter(text_lower.split())

    # token_score: how often each company token appears in text
    token_hits = [min(word_counts.get(t, 0), 3) / 3 for t in company_tokens]
    token_score = sum(token_hits) / len(company_tokens)

    # fuzzy_score: sequence match of joined tokens vs first 2000 chars of text
    joined = " ".join(company_tokens)
    fuzzy_score = difflib.SequenceMatcher(None, joined, text_lower[:2000]).ratio()

    # filename_score: token overlap between company tokens and filename tokens
    if filename_tokens:
        overlap = len(set(company_tokens) & set(filename_tokens))
        filename_score = overlap / len(company_tokens)
    else:
        filename_score = 0.0

    return 0.5 * token_score + 0.3 * fuzzy_score + 0.2 * filename_score


def _deckness_score(filename: str, mime_type: str, text: str) -> float:
    mime = (mime_type or "").lower()

    if mime in _PPTX_MIMES:
        base = 0.5
    elif mime in _PDF_MIMES:
        base = 0.3
    else:
        base = 0.0

    slide_count = len(_SLIDE_MARKER_RE.findall(text))
    slide_bonus = min(slide_count / 10, 1.0) * 0.3

    text_lower = text.lower()
    keyword_hits = sum(1 for kw in DECK_KEYWORDS if kw in text_lower)
    keyword_bonus = min(keyword_hits / len(DECK_KEYWORDS), 1.0) * 0.2

    return min(base + slide_bonus + keyword_bonus, 1.0)


def match_attachments(
    attachments,
    extracted_texts: dict[str, str],
    companies: list[str],
    threshold: float = THRESHOLD,
) -> dict:
    """Assign each attachment to its best-matching company (or NONE).

    Args:
        attachments: list of AttachmentMeta objects (must have .filename and .mime_type)
        extracted_texts: mapping of filename -> extracted text
        companies: list of company name strings from the PITCHDECK header
        threshold: minimum combined score to assign (default THRESHOLD)

    Returns:
        {
            "company_to_attachments": {company_name: [filename, ...], "NONE": [...]},
            "scores": {filename: {company_name: {company_score, deckness_score, combined_score}}},
        }
    """
    # Pre-tokenize company names
    tokenized = {c: _tokenize_company(c) for c in companies}

    company_to_attachments: dict[str, list[str]] = {c: [] for c in companies}
    company_to_attachments["NONE"] = []
    scores: dict[str, dict] = {}

    for att in attachments:
        filename = att.filename
        mime_type = att.mime_type or ""
        text = extracted_texts.get(filename, "")
        filename_tokens = _tokenize_filename(filename)

        deckness = _deckness_score(filename, mime_type, text)

        att_scores: dict[str, dict] = {}
        best_company = None
        best_combined = -1.0

        for company, c_tokens in tokenized.items():
            c_score = _company_score(c_tokens, filename_tokens, text)
            combined = c_score * (0.5 + 0.5 * deckness)
            att_scores[company] = {
                "company_score": round(c_score, 4),
                "deckness_score": round(deckness, 4),
                "combined_score": round(combined, 4),
            }
            if combined > best_combined:
                best_combined = combined
                best_company = company

        scores[filename] = att_scores

        if best_combined >= threshold and best_company is not None:
            company_to_attachments[best_company].append(filename)
        else:
            company_to_attachments["NONE"].append(filename)

    return {
        "company_to_attachments": company_to_attachments,
        "scores": scores,
    }
