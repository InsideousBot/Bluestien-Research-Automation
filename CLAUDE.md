# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Bluestein-Research-Automation is an early-stage company research tool that combines:
- Advanced web/data search
- Cheap heuristics for fast filtering
- NLP for text analysis
- LLM-based reference and due diligence
- Third-party material ingestion and processing

The goal is automated, thorough due diligence on early-stage companies.

## Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Run the dev server
uvicorn main:app --reload

# Test the endpoint (replace secret accordingly)
curl -X POST http://localhost:8000/ingest \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Secret: change_me" \
  -d '{"provider":"gmail","mailbox":"sourcing-inbox","message_id":"abc123","received_at":"2026-03-03T00:00:00Z"}'
```

Set `WEBHOOK_SECRET` in a `.env` file (see `.env.example`) before running.

## Architecture (current)

```
main.py                      – FastAPI app; POST /ingest entry point
email_clients/
  __init__.py                – provider router (get_email_message)
  base.py                    – EmailMessage + AttachmentMeta (includes content bytes)
  gmail.py                   – Gmail API OAuth2 client; downloads attachment bytes inline
  graph.py                   – Microsoft Graph client (MSAL client-credentials)
parsers.py                   – parse_pitchdeck_companies(text) → list[str]
attachment_extractor.py      – MIME-routed text extraction (PDF/PPTX/DOCX/OCR/text)
workspace.py                 – creates runs/{run_id}/ on disk; saves raw + extracted files
```

`/ingest` flow:
1. Validate secret
2. Fetch email + download all attachment bytes
3. Parse PITCHDECK subject → `companies[]`
4. Create `runs/{run_id}/` workspace
5. For each attachment: save raw bytes → extract text → save `.txt` file
6. Return `{run_id, message_id, email_metadata, companies[], attachments[]}`

Attachment extractor routing:
- PDF → PyMuPDF (`fitz`), fallback pdfplumber
- PPTX → python-pptx (slide-by-slide, labelled)
- DOCX → python-docx
- Images → pytesseract OCR (requires `brew install tesseract`)
- text/* → UTF-8 decode

## Status

Email ingestion, attachment extraction, attachment-to-company matching, evidence corpus assembly,
and LLM enrichment (OpenAI Responses API + web_search_preview) complete.
Research phase (Bing/Google/Crunchbase scraping) archived to `archive/research/`.

Pipeline: ingest → parse → extract → match → workspace → evidence corpus → OpenAI enrichment → JSON

Below is a general outline of how the code will flow and work. 

# Startup Sourcing Automation – CLAUDE.md Spec (Bluestein)

## Project Description

Build an automation that activates when an email is received with a specific header:

PITCHDECK [Company: x, y, z, ...]

- The company list in the header is **variable length** (1..N).  
- For examples below we show 3 companies, but implementation must support any length.

When triggered, the system will:
1) Fetch canonical email + attachments
2) For each company listed, perform **startup research** (search APIs and/or direct site APIs)
3) Match attachments to the most likely company (or NONE)
4) Build an evidence corpus per company (local storage)
5) Extract startup fields + identify founder(s)
6) Run founder research to fill founder fields
7) Run heuristics confidence scoring per field
8) Make **one LLM call per company** to resolve **all indeterminate fields** and to map dropdown fields to allowed values
9) Return a **single JSON response** containing all companies’ outputs

IMPORTANT: Airtable write is handled by Zapier.
- This server returns structured JSON only.
- Zapier takes the JSON and maps fields into Airtable.

---

# Airtable Fields (Output Schema)

## Founder Information (per company)
- founder_first_last_name
- founder_email_address
- founder_personal_linkedin
- cofounder_first_last_name
- cofounder_email_address
- cofounder_linkedin
- how_did_we_get_connected (dropdown)

### How Did We Get Connected (Allowed Values)
- Through an accelerator, list, or event
- I found you on my own
- You reached out to me
- An investor introduced us
- An operator or founder introduced us

---

## Startup Information (per company)
- company_name
- company_website
- company_linkedin
- location_city_state_country
- fundraising_stage (dropdown)
- business_type (dropdown)
- category (dropdown)
- notes
- intake

### Fundraising Stage (Allowed Values)
- Growth
- Pre-Seed
- Seed
- Series A
- Series B

### Business Type (Allowed Values)
- B2B
- B2B/B2C
- B2C

### Category (Allowed Values)
- Digital Tech
- Deeptech
- High Growth Consumer
- Next-Gen Commerce

---

# High-Level Design Decisions (v1)

- No deduplication of emails or startups. Every qualifying email is processed.
- Header company list is authoritative; we research those names.
- Attachments are matched probabilistically; may be NONE.
- Research phase (web/API evidence collection) happens BEFORE structured extraction.
- Evidence is stored locally per company (debuggable artifacts).
- Exactly **one LLM call per company**, only after heuristics identify indeterminate fields.
- Output is JSON only; Zapier writes Airtable.

---

# Full Runtime Trace (Step-by-Step)

## 0) Zapier Trigger → Webhook

1. Email arrives or is forwarded to the monitored inbox.
2. Zapier detects the email and checks for header pattern:
   PITCHDECK [Company: ...]
3. If matched, Zapier calls webhook:

{
  "provider": "gmail",
  "mailbox": "sourcing-inbox",
  "message_id": "canonical_message_id",
  "received_at": "timestamp"
}

Attachments are NOT passed via Zapier.

---

## 1) Ingest & Canonical Email Fetch

1. Validate webhook authenticity.
2. Fetch canonical email using message_id via Gmail API / Microsoft Graph.
3. Extract:
   - raw headers
   - subject
   - body_plain + body_html
   - all attachments (bytes, filename, mime_type)
4. Parse header:
   PITCHDECK [Company: x, y, z, ...]
5. Normalize company list.
6. companies = ["x", "y", "z", ...]  // variable length

---

## 2) Attachment Processing

For each attachment:
1. Detect MIME type.
2. Route to extractor:
   - PDF → PyMuPDF (fallback: pdfplumber)
   - PPTX → python-pptx
   - Images → OCR (optional v1)
3. Produce:
   - full_text
   - chunks (optional)
   - metadata

---

## 3) Attachment-to-Company Matching

For each attachment:
1. Compute similarity vs each company.
2. Compute deck-ness score.
3. Assign to best company above threshold or NONE.

Output:
company_to_attachments
unassigned_attachments

---

## 4) Create Per-Company Local Workspace

For each company create:

runs/{run_id}/{company_slug}/
  email.txt
  attachments/
  extracted_attachments_text/
  search_results.json
  direct_api_results.json
  pages/
  evidence_corpus.txt
  startup_field_candidates.json
  founder_field_candidates.json
  final_structured.json

---

# 5) Research Phase FIRST (Search APIs + Direct APIs)

For each company:

### Search API Queries
- "CompanyName" company
- "CompanyName" funding
- "CompanyName" seed OR "Series A"
- "CompanyName" Crunchbase
- "CompanyName" LinkedIn
- site:linkedin.com/company "CompanyName"
- site:crunchbase.com "CompanyName"
- site:techcrunch.com "CompanyName"

Use:
- Google Custom Search API
- Bing Web Search API
- SerpAPI

Collect and deduplicate URLs.

### Direct API Calls
For some sources use structured APIs instead of search+scrape when available.
Store results in direct_api_results.json.

### Build Evidence Corpus
Combine:
- Email
- Attachments
- Web pages
- Direct API results

Save as evidence_corpus.txt.

---

# 6) Startup Field Extraction (Heuristics + NLP)

Fields:
- company_name
- company_website
- company_linkedin
- location_city_state_country
- fundraising_stage
- business_type
- category
- notes
- intake

For each field:
1. Extract candidates.
2. Score by source weighting + cross-validation.
3. If confidence >= threshold → accept.
4. Else mark INDETERMINATE.

---

# 7) Founder Identification + Founder Research

## Founder Identification
- Extract PERSON entities (spaCy/NER)
- Detect keywords: Founder, Co-founder, CEO, CTO, Founded, Started
- Extract LinkedIn/X/personal site links
- Match founder to company via:
  - domain match
  - deck Team/About slide
  - company site confirmation

## Founder Research Pipeline
- Material identification (PDF/PPTX/Image/Email)
- Text extraction per type
- Email normalization
- Query Search with Founder Name
- Query Search with Founder + Company
- People search:
  site:linkedin.com/in
  site:crunchbase.com/person
  site:angel.co
  site:techcrunch.com
  site:sec.gov
- Identity Confidence Scoring:
  - domain match
  - LinkedIn match
  - company page confirmation
  - multi-source agreement
- Role Confidence Scoring
- If >0.8 adopt
- 0.5–0.8 send to LLM
- <0.5 manual review

Classify founder background:
- industry expertise
- past companies
- education
- functional role

---

# 8) Determine All INDETERMINATE Fields

Combine startup + founder field candidates.
Identify:
- missing fields
- low-confidence fields
- conflicting fields

Produce:
indeterminate_fields list.

---

# 9) Single LLM Call Per Company

LLM Input:
- evidence corpus
- indeterminate fields
- dropdown constraints

LLM must:
- Resolve ALL indeterminate fields if supported
- Map dropdowns strictly to allowed values
- Return null if unsupported
- Not hallucinate
- Output strict JSON schema

Merge LLM results with accepted heuristic fields.

---

# 10) Return JSON Response (Zapier Consumes)

{
  "run_id": "uuid",
  "message_id": "canonical_message_id",
  "companies": [
    {
      "header_company_name": "x",
      "startup_information": { ... },
      "founder_information": { ... },
      "confidence_summary": { ... }
    }
  ]
}

Zapier:
- Iterates companies[]
- Writes to Airtable

---

# Summary Flow

Email →
Fetch canonical →
Parse variable-length header →
Extract attachments →
Match attachments →
Research (Search APIs + Direct APIs) →
Build evidence →
Startup extraction →
Founder research →
Identify indeterminate fields →
Single LLM resolution →
Return JSON to Zapier
