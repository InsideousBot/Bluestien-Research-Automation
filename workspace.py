"""Run workspace management.

Disk layout:
  runs/{YYYYMMDD-HHMMSS}_{company-slug(s)}/
    company_to_attachments.json
    {company-slug}/            ← one per company (flat)
      email.txt
      {attachment}             ← raw file
      {attachment}.txt         ← extracted text
    unsorted/                  ← attachments not matched to any company
      email.txt
      {attachment}
      {attachment}.txt
"""

import datetime
import json
import re
from pathlib import Path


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


def save_matching_results(run_dir: Path, match_result: dict) -> Path:
    """Write the full attachment-to-company match result as JSON."""
    dest = run_dir / "company_to_attachments.json"
    dest.write_text(json.dumps(match_result, indent=2), encoding="utf-8")
    return dest
