import os
import logging
import traceback
from typing import Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from dotenv import load_dotenv

from email_clients import get_email_message
from parsers import parse_pitchdeck_companies
from attachment_extractor import extract_text
import workspace
import matcher
import enrichment
import dropbox_uploader

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")

app = FastAPI()


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    tb = traceback.format_exc()
    log.error("Unhandled exception on %s %s\n%s", request.method, request.url.path, tb)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": str(exc), "traceback": tb},
    )


class ZapierWebhookPayload(BaseModel):
    provider: Literal["gmail", "graph", "outlook"]
    mailbox: str
    message_id: str
    received_at: str
    subject: Optional[str] = None  # Zapier can pass the subject directly for reliable parsing


@app.post("/ingest")
def ingest(
    payload: ZapierWebhookPayload,
    x_webhook_secret: str = Header(default=None),
):
    log.info("POST /ingest — provider=%s mailbox=%s message_id=%s",
             payload.provider, payload.mailbox, payload.message_id)

    if not WEBHOOK_SECRET:
        log.error("WEBHOOK_SECRET not set in environment")
        raise HTTPException(status_code=500, detail="Server misconfigured: WEBHOOK_SECRET not set")

    if x_webhook_secret is None:
        log.warning("Request missing x-webhook-secret header")
        raise HTTPException(status_code=401, detail="Unauthorized: x-webhook-secret header missing")

    if x_webhook_secret != WEBHOOK_SECRET:
        log.warning("Request has wrong webhook secret")
        raise HTTPException(status_code=401, detail="Unauthorized: wrong webhook secret")

    # ── 1. Fetch email (including attachment bytes) ────────────────────────────
    log.info("Fetching email from %s provider", payload.provider)
    try:
        email_msg = get_email_message(
            provider=payload.provider,
            mailbox=payload.mailbox,
            message_id=payload.message_id,
        )
    except ValueError as exc:
        log.error("Bad request fetching email: %s", exc)
        raise HTTPException(status_code=400, detail=f"Bad request: {exc}")
    except Exception as exc:
        log.error("Email fetch failed: %s\n%s", exc, traceback.format_exc())
        raise HTTPException(status_code=502, detail=f"Email fetch failed: {exc}")

    # ── 2. Parse PITCHDECK company list ────────────────────────────────────────
    # Prefer subject passed directly by Zapier (most reliable), then fetched subject, then body.
    zapier_subject = payload.subject or ""
    fetched_subject = email_msg.subject or ""
    log.info("Zapier subject:  %r", zapier_subject)
    log.info("Fetched subject: %r", fetched_subject)

    companies = parse_pitchdeck_companies(zapier_subject)
    if not companies:
        companies = parse_pitchdeck_companies(fetched_subject)
    if not companies:
        log.info("No companies in subject(s), trying body")
        companies = parse_pitchdeck_companies(email_msg.body_plain or "")
    if not companies:
        log.warning("No PITCHDECK company list found — subject was: %r",
                    fetched_subject or zapier_subject)
    log.info("Parsed companies: %s", companies)

    # ── 3. Set up run workspace (named after companies) ────────────────────────
    run_name, run_dir = workspace.setup_run(companies)
    log.info("Run workspace: %s", run_name)

    # ── 4. Extract each attachment (accumulate in memory for matching) ─────────
    log.info("Processing %d attachment(s)", len(email_msg.attachments))
    attachment_results = []
    extracted_texts: dict[str, str] = {}
    raw_attachments: dict[str, bytes] = {}

    for att in email_msg.attachments:
        log.info("  attachment: %s (%s, %s bytes)", att.filename, att.mime_type, att.size)

        if att.content:
            raw_attachments[att.filename] = att.content

        try:
            text = extract_text(att.filename, att.mime_type, att.content)
        except Exception as exc:
            log.error("  extraction failed for %s: %s", att.filename, exc)
            text = None

        extracted_texts[att.filename] = text or ""
        if not text:
            log.warning("  no text extracted from %s", att.filename)

        attachment_results.append({
            "filename": att.filename,
            "mime_type": att.mime_type,
            "size": att.size,
            "char_count": len(text) if text else 0,
        })

    # ── 5. Match attachments to companies ─────────────────────────────────────
    log.info("Matching %d attachment(s) to %d companies", len(email_msg.attachments), len(companies))
    match_result = matcher.match_attachments(
        attachments=email_msg.attachments,
        extracted_texts=extracted_texts,
        companies=companies,
    )
    company_to_attachments = match_result["company_to_attachments"]
    log.info("Match result: %s", {k: len(v) for k, v in company_to_attachments.items()})

    # Annotate each attachment result with its assigned company
    filename_to_company: dict[str, str | None] = {}
    for company, filenames in company_to_attachments.items():
        for fn in filenames:
            filename_to_company[fn] = company if company != "NONE" else None
    for att_result in attachment_results:
        att_result["assigned_company"] = filename_to_company.get(att_result["filename"])

    # ── 6. Upload matched attachments to Dropbox ──────────────────────────────
    log.info("Uploading matched attachments to Dropbox")
    for company in companies:
        assigned = company_to_attachments.get(company, [])
        if assigned:
            upload_results = dropbox_uploader.upload_company_attachments(
                company=company,
                filenames=assigned,
                raw_attachments=raw_attachments,
            )
            log.info("  Dropbox upload results for %r: %s", company, upload_results)

    # ── 7. Build per-company workspace dirs and save assets ──────────────────
    company_slugs = {c: workspace.slugify(c) for c in companies}
    all_slugs = list(company_slugs.values()) + ["unsorted"]
    company_dirs = workspace.setup_company_dirs(run_dir, all_slugs)
    email_body = email_msg.body_plain or ""

    corpus_texts: dict[str, str] = {}
    for company in companies:
        slug = company_slugs[company]
        assigned = company_to_attachments.get(company, [])
        workspace.save_company_assets(
            company_dirs[slug],
            email_body,
            assigned,
            raw_attachments,
            extracted_texts,
        )
        corpus_path = workspace.build_evidence_corpus(
            company_dir=company_dirs[slug],
            company_name=company,
            company_slug=slug,
            email_subject=email_msg.subject or "",
            email_body=email_body,
            attachment_filenames=assigned,
            extracted_texts=extracted_texts,
        )
        corpus_texts[slug] = corpus_path.read_text(encoding="utf-8")
        log.info("Evidence corpus written: %s (%d chars)", corpus_path, len(corpus_texts[slug]))

    workspace.save_company_assets(
        company_dirs["unsorted"],
        email_body,
        company_to_attachments.get("NONE", []),
        raw_attachments,
        extracted_texts,
    )
    workspace.save_matching_results(run_dir, match_result)

    # ── 7. LLM enrichment (OpenAI + web search, one call per company) ─────────
    log.info("Starting enrichment for %d company/companies", len(companies))
    enrichment_results = enrichment.enrich_all_companies(
        companies=companies,
        company_dirs=company_dirs,
        company_slugs=company_slugs,
        corpus_texts=corpus_texts,
    )
    log.info("Enrichment complete: %s", [r["company"] for r in enrichment_results])

    # Shape enrichment into the top-level companies array Zapier will iterate
    companies_output = []
    for r in enrichment_results:
        entry = {"header_company_name": r["company"]}
        if r["status"] == "ok":
            entry.update(r["result"])
        else:
            entry["error"] = r.get("error")
        companies_output.append(entry)

    return {
        "run_name": run_name,
        "message_id": payload.message_id,
        "companies": companies_output,
    }
