"""Run workspace management.

Disk layout:
  runs/{YYYYMMDD-HHMMSS}_{company-slug(s)}/
    company_to_attachments.json
    {company-slug}/            ← one per company (flat)
      email.txt
      {attachment}             ← raw file
      {attachment}.txt         ← extracted text
      evidence_corpus_{slug}.txt  ← assembled context for LLM calls
    unsorted/                  ← attachments not matched to any company
      email.txt
      {attachment}
      {attachment}.txt
"""

import datetime
import json
import re
from pathlib import Path

_URL_RE = re.compile(
    r"https?://[^\s\"'<>\)\]]+",
    re.IGNORECASE,
)


_RUNS_DIR = Path("runs")


def slugify(name: str) -> str:
    """Convert a company name to a filesystem-safe slug."""
    slug = name.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "-", slug)
    return slug.strip("-") or "unknown"


def setup_run(companies: list[str]) -> tuple[str, Path]:
    """Create the run directory and return (run_name, run_dir).

    The directory is named {timestamp}_{company-slugs} so it's human-readable.
    """
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    if companies:
        slug_parts = [slugify(c) for c in companies[:3]]  # cap at 3 for path length
        name = timestamp + "_" + "_".join(slug_parts)
    else:
        name = timestamp + "_unknown"
    run_dir = _RUNS_DIR / name
    run_dir.mkdir(parents=True, exist_ok=True)
    return name, run_dir


def setup_company_dirs(run_dir: Path, slugs: list[str]) -> dict[str, Path]:
    """Create a flat subdirectory for each slug and return a slug → Path map."""
    dirs: dict[str, Path] = {}
    for slug in slugs:
        company_dir = run_dir / slug
        company_dir.mkdir(parents=True, exist_ok=True)
        dirs[slug] = company_dir
    return dirs


def save_company_assets(
    company_dir: Path,
    email_body: str,
    filenames: list[str],
    raw_attachments: dict[str, bytes],
    extracted_texts: dict[str, str],
) -> None:
    """Write email body, raw attachments, and extracted text flat into a company dir."""
    (company_dir / "email.txt").write_text(email_body or "", encoding="utf-8")
    for filename in filenames:
        if filename in raw_attachments:
            (company_dir / filename).write_bytes(raw_attachments[filename])
        if extracted_texts.get(filename):
            (company_dir / (filename + ".txt")).write_text(
                extracted_texts[filename], encoding="utf-8"
            )


def build_evidence_corpus(
    company_dir: Path,
    company_name: str,
    company_slug: str,
    email_subject: str,
    email_body: str,
    attachment_filenames: list[str],
    extracted_texts: dict[str, str],
) -> Path:
    """Assemble a context pack from local evidence and save as evidence_corpus_{slug}.txt.

    Sections included:
      1. Email (subject + body)
      2. Attachments (extracted text per file)
      3. Extracted URLs (deduplicated, from email + all attachment texts)
    """
    parts: list[str] = []

    # ── 1. Email ──────────────────────────────────────────────────────────────
    parts.append("=== EMAIL ===")
    if email_subject:
        parts.append(f"Subject: {email_subject.strip()}")
    parts.append("")
    parts.append(email_body.strip() if email_body else "(no email body)")

    # ── 2. Attachments ────────────────────────────────────────────────────────
    parts.append("\n=== ATTACHMENTS ===")
    if attachment_filenames:
        for filename in attachment_filenames:
            text = extracted_texts.get(filename, "").strip()
            parts.append(f"--- {filename} ---")
            parts.append(text if text else "(no text extracted)")
    else:
        parts.append("(no attachments assigned to this company)")

    # ── 3. Extracted URLs ─────────────────────────────────────────────────────
    all_text_sources = [email_body or ""] + [
        extracted_texts.get(f, "") for f in attachment_filenames
    ]
    seen_urls: set[str] = set()
    ordered_urls: list[str] = []
    for source in all_text_sources:
        for url in _URL_RE.findall(source):
            url = url.rstrip(".,;)")  # strip trailing punctuation
            if url not in seen_urls:
                seen_urls.add(url)
                ordered_urls.append(url)

    parts.append("\n=== EXTRACTED URLS ===")
    if ordered_urls:
        parts.extend(ordered_urls)
    else:
        parts.append("(none found)")

    corpus = "\n\n".join(parts)
    dest = company_dir / f"evidence_corpus_{company_slug}.txt"
    dest.write_text(corpus, encoding="utf-8")
    return dest


def save_matching_results(run_dir: Path, match_result: dict) -> Path:
    """Write the full attachment-to-company match result as JSON."""
    dest = run_dir / "company_to_attachments.json"
    dest.write_text(json.dumps(match_result, indent=2), encoding="utf-8")
    return dest
