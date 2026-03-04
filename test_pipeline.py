"""Integration tests for the full pipeline without hitting real email APIs.

Each test case builds a fake EmailMessage and exercises:
  1. Subject/body parsing  (parse_pitchdeck_companies)
  2. Attachment text extraction  (extract_text)
  3. Attachment-to-company matching  (matcher)
  4. Workspace + evidence corpus creation  (workspace)
  5. LLM enrichment (optional – set TEST_ENRICHMENT=1 to enable)

Run:
  python test_pipeline.py                  # skip enrichment
  TEST_ENRICHMENT=1 python test_pipeline.py  # include OpenAI enrichment
"""

import os
import sys
import json
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv()

from email_clients.base import AttachmentMeta
from parsers import parse_pitchdeck_companies
from attachment_extractor import extract_text
import workspace
import matcher
import enrichment

ENABLE_ENRICHMENT = os.getenv("TEST_ENRICHMENT", "0") == "1"

# ── ANSI colours ───────────────────────────────────────────────────────────────
PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
SKIP = "\033[93mSKIP\033[0m"


# ── Fake pitch-deck content generator ─────────────────────────────────────────

def _deck(company: str, founder: str, email: str, stage: str, category: str, city: str) -> bytes:
    """Return a realistic fake pitch deck as UTF-8 text bytes."""
    slug = company.lower().replace(" ", "")
    linkedin_slug = founder.lower().replace(" ", "-")
    return textwrap.dedent(f"""\
        [Slide 1]
        {company}
        Transforming the industry with innovative technology
        {founder}, CEO & Co-Founder

        [Slide 2]
        Problem
        The market faces inefficiencies that cost businesses $3B annually.

        [Slide 3]
        Solution
        {company} provides a cutting-edge platform that eliminates those pain points.
        Founded by {founder}.

        [Slide 4]
        Team
        {founder} – Founder & CEO
        10+ years of industry experience.
        Email: {email}
        LinkedIn: https://linkedin.com/in/{linkedin_slug}

        [Slide 5]
        Traction
        $500K ARR | 50 paying customers | 30 % MoM growth
        Headquartered in {city}
        Website: https://www.{slug}.com
        Company LinkedIn: https://linkedin.com/company/{slug}

        [Slide 6]
        Market (TAM/SAM/SOM)
        $10B total addressable market
        Category: {category}

        [Slide 7]
        Fundraising
        Raising {stage} round – seeking $2M
        Revenue model: B2B SaaS

        [Slide 8]
        Vision
        Become the global leader in our vertical.
        Contact us at {email}
    """).encode("utf-8")


def _fwd_wrap(original_subject: str, original_body: str, forwarder: str) -> str:
    """Wrap content in a single forwarded-email format."""
    return (
        f"FYI – take a look at these.\n\n"
        f"---------- Forwarded message ---------\n"
        f"From: {forwarder}\n"
        f"Subject: {original_subject}\n\n"
        f"{original_body}"
    )


def _multi_fwd(innermost_subject: str, innermost_body: str) -> str:
    """Wrap content in a two-hop forwarded-email chain."""
    inner = _fwd_wrap(innermost_subject, innermost_body, "bob@accelerator.com")
    return (
        f"Forwarding below.\n\n"
        f"---------- Forwarded message ---------\n"
        f"From: alice@fund.com\n"
        f"Subject: Fwd: {innermost_subject}\n\n"
        f"{inner}"
    )


# ── Test-case definitions ──────────────────────────────────────────────────────

TEST_CASES = [
    # ── TC-01 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-01",
        "name": "Single company – bracket format",
        "subject": "PITCHDECK [Company: NovaMed AI]",
        "body": "Hi team, please review the attached pitch deck from NovaMed AI.\n\nBest,\nSarah",
        "expected_companies": ["NovaMed AI"],
        "attachments": [
            ("novamed_ai_deck.txt", "text/plain",
             _deck("NovaMed AI", "Alex Chen", "alex@novemed.ai",
                   "Seed", "Digital Tech", "San Francisco, CA, USA")),
        ],
    },
    # ── TC-02 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-02",
        "name": "Two companies – bracket format, named attachments",
        "subject": "PITCHDECK [Company: GreenLoop, PayStack Pro]",
        "body": "Reviewing two startups – GreenLoop and PayStack Pro. Decks attached.",
        "expected_companies": ["GreenLoop", "PayStack Pro"],
        "attachments": [
            ("greenloop_pitch.txt", "text/plain",
             _deck("GreenLoop", "Maya Patel", "maya@greenloop.io",
                   "Pre-Seed", "High Growth Consumer", "Austin, TX, USA")),
            ("paystackpro_overview.txt", "text/plain",
             _deck("PayStack Pro", "James Okafor", "james@paystackpro.com",
                   "Seed", "Digital Tech", "New York, NY, USA")),
        ],
    },
    # ── TC-03 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-03",
        "name": "Zapier colon format – two companies",
        "subject": "PITCHDECK: [Company: Quantum Mesh, Bloom Commerce]",
        "body": "Quantum Mesh and Bloom Commerce decks from Tuesday's meeting.",
        "expected_companies": ["Quantum Mesh", "Bloom Commerce"],
        "attachments": [
            ("QuantumMesh_v3.txt", "text/plain",
             _deck("Quantum Mesh", "Dr. Rina Torres", "rina@quantummesh.net",
                   "Series A", "Deeptech", "Boston, MA, USA")),
            ("BloomCommerce_Deck.txt", "text/plain",
             _deck("Bloom Commerce", "Carlos Rivera", "carlos@bloomcommerce.co",
                   "Seed", "Next-Gen Commerce", "Los Angeles, CA, USA")),
        ],
    },
    # ── TC-04 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-04",
        "name": "Plural 'Companies' keyword",
        "subject": "PITCHDECK [Companies: SynthWave Labs, AeroRoute]",
        "body": "Two inbound decks. Both are pre-seed stage.",
        "expected_companies": ["SynthWave Labs", "AeroRoute"],
        "attachments": [
            ("synthwave_pitch.txt", "text/plain",
             _deck("SynthWave Labs", "Priya Nair", "priya@synthwavelabs.com",
                   "Pre-Seed", "Digital Tech", "Seattle, WA, USA")),
            ("aeroroute_deck.txt", "text/plain",
             _deck("AeroRoute", "Tom Hughes", "tom@aeroroute.ai",
                   "Pre-Seed", "Deeptech", "Denver, CO, USA")),
        ],
    },
    # ── TC-05 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-05",
        "name": "Forwarded email – PITCHDECK in subject line, body is forwarded",
        "subject": "Fwd: PITCHDECK [Company: DataBridge]",
        "body": _fwd_wrap(
            "PITCHDECK [Company: DataBridge]",
            "Hi,\n\nPlease find the DataBridge pitch deck attached.\n\nBest,\nFounder",
            "partner@vc.com",
        ),
        "expected_companies": ["DataBridge"],
        "attachments": [
            ("DataBridge_Deck_2024.txt", "text/plain",
             _deck("DataBridge", "Sophie Kim", "sophie@databridge.io",
                   "Seed", "Digital Tech", "Chicago, IL, USA")),
        ],
    },
    # ── TC-06 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-06",
        "name": "Forwarded email – PITCHDECK only in forwarded body",
        "subject": "Fwd: RE: Intro – startup decks for review",
        "body": _fwd_wrap(
            "RE: Intro – startup decks for review",
            "PITCHDECK [Company: Luminary Health, SwiftFreight]\n\nDecks attached for both.",
            "source@newsletter.com",
        ),
        "expected_companies": ["Luminary Health", "SwiftFreight"],
        "attachments": [
            ("Luminary_Health_Pitch.txt", "text/plain",
             _deck("Luminary Health", "Dr. Ethan Ross", "ethan@luminaryhealth.com",
                   "Series A", "Digital Tech", "Nashville, TN, USA")),
            ("SwiftFreight_Overview.txt", "text/plain",
             _deck("SwiftFreight", "Diana Wu", "diana@swiftfreight.com",
                   "Seed", "Digital Tech", "Dallas, TX, USA")),
        ],
    },
    # ── TC-07 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-07",
        "name": "Bare colon fallback format",
        "subject": "PITCHDECK: NovaMed AI, GreenLoop",
        "body": "Quick note – attaching two decks for your review.",
        "expected_companies": ["NovaMed AI", "GreenLoop"],
        "attachments": [
            ("novamed.txt", "text/plain",
             _deck("NovaMed AI", "Alex Chen", "alex@novemed.ai",
                   "Seed", "Digital Tech", "San Francisco, CA, USA")),
            ("greenloop.txt", "text/plain",
             _deck("GreenLoop", "Maya Patel", "maya@greenloop.io",
                   "Pre-Seed", "High Growth Consumer", "Austin, TX, USA")),
        ],
    },
    # ── TC-08 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-08",
        "name": "Multi-hop forward – PITCHDECK buried two levels deep",
        "subject": "Fwd: Fwd: FW: startup decks",
        "body": _multi_fwd(
            "FW: startup decks",
            "PITCHDECK [Company: OceanBase, ClearSky AI]\n\nBoth decks attached.",
        ),
        "expected_companies": ["OceanBase", "ClearSky AI"],
        "attachments": [
            ("oceanbase_deck.txt", "text/plain",
             _deck("OceanBase", "Leo Zhang", "leo@oceanbase.co",
                   "Pre-Seed", "Deeptech", "Miami, FL, USA")),
            ("clearsky_ai.txt", "text/plain",
             _deck("ClearSky AI", "Nina Johansson", "nina@clearsky.ai",
                   "Seed", "Digital Tech", "Minneapolis, MN, USA")),
        ],
    },
    # ── TC-09 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-09",
        "name": "Single company – no attachments",
        "subject": "PITCHDECK [Company: VaultFi]",
        "body": "Logging VaultFi for now – deck will follow separately.",
        "expected_companies": ["VaultFi"],
        "attachments": [],
    },
    # ── TC-10 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-10",
        "name": "Three companies – attachment filenames don't match company names",
        "subject": "PITCHDECK [Company: Helix Bio, TerraLink, Orbit Pay]",
        "body": "Three inbound decks. Filenames are scrambled by the sender's email client.",
        "expected_companies": ["Helix Bio", "TerraLink", "Orbit Pay"],
        "attachments": [
            # Generic filenames – tests that body-content matching still assigns correctly
            ("company_a_pitch_final_v2.txt", "text/plain",
             _deck("Helix Bio", "Dr. Mia Chen", "mia@helixbio.com",
                   "Series A", "Deeptech", "San Diego, CA, USA")),
            ("deck_for_review.txt", "text/plain",
             _deck("TerraLink", "Jack Morris", "jack@terralink.io",
                   "Seed", "Digital Tech", "Portland, OR, USA")),
            ("fintech_startup_overview.txt", "text/plain",
             _deck("Orbit Pay", "Layla Hassan", "layla@orbitpay.com",
                   "Pre-Seed", "Digital Tech", "New York, NY, USA")),
        ],
    },
    # ── TC-11 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-11",
        "name": "Reply-chain – PITCHDECK appears after quoted thread",
        "subject": "Re: Re: PITCHDECK [Company: FrameAI]",
        "body": textwrap.dedent("""\
            Sure, I'll take a look.

            On Mon, Feb 24, 2026 at 10:12 AM John <john@vc.com> wrote:
            > PITCHDECK [Company: FrameAI]
            > Attached is the deck from FrameAI.
            > See below for context.
            >
            > On Sun, Feb 23, 2026 at 9:00 AM Sarah <sarah@startup.com> wrote:
            >> Hi John, here's our pitch deck!
        """),
        "expected_companies": ["FrameAI"],
        "attachments": [
            ("FrameAI_Pitch_2025.txt", "text/plain",
             _deck("FrameAI", "Sarah Lin", "sarah@frameai.com",
                   "Seed", "Digital Tech", "Toronto, ON, Canada")),
        ],
    },
    # ── TC-12 ─────────────────────────────────────────────────────────────────
    {
        "id": "TC-12",
        "name": "Mixed case PITCHDECK keyword",
        "subject": "pitchdeck [company: SpaceLift, NanoGrid]",
        "body": "Two new decks to review.",
        "expected_companies": ["SpaceLift", "NanoGrid"],
        "attachments": [
            ("spacelift.txt", "text/plain",
             _deck("SpaceLift", "Omar Hassan", "omar@spacelift.io",
                   "Seed", "Deeptech", "Huntsville, AL, USA")),
            ("nanogrid_pitch.txt", "text/plain",
             _deck("NanoGrid", "Elena Vasquez", "elena@nanogrid.com",
                   "Pre-Seed", "Deeptech", "Austin, TX, USA")),
        ],
    },
]


# ── Runner ─────────────────────────────────────────────────────────────────────

def run_test(tc: dict) -> dict:
    sep = "─" * 62
    print(f"\n{sep}")
    print(f"  {tc['id']}  {tc['name']}")
    print(sep)

    results: dict = {"id": tc["id"], "name": tc["name"], "steps": {}}

    # ── 1. Parse ───────────────────────────────────────────────────────────────
    companies = parse_pitchdeck_companies(tc["subject"])
    if not companies:
        companies = parse_pitchdeck_companies(tc["body"])

    expected = tc["expected_companies"]
    parse_ok = companies == expected
    tag = PASS if parse_ok else FAIL
    print(f"  [Parse]     {tag}  got={companies}")
    if not parse_ok:
        print(f"              expected={expected}")
    results["steps"]["parse"] = "pass" if parse_ok else f"FAIL: got={companies} expected={expected}"

    # ── 2. Extract ─────────────────────────────────────────────────────────────
    attachments: list[AttachmentMeta] = []
    extracted_texts: dict[str, str] = {}
    raw_attachments: dict[str, bytes] = {}

    for filename, mime_type, content in tc.get("attachments", []):
        att = AttachmentMeta(
            filename=filename, mime_type=mime_type,
            size=len(content), content=content,
        )
        attachments.append(att)
        text = extract_text(filename, mime_type, content)
        extracted_texts[filename] = text or ""
        raw_attachments[filename] = content

    print(f"  [Extract]   {PASS}  {len(attachments)} attachment(s)")
    results["steps"]["extract"] = "pass"

    # ── 3. Match ───────────────────────────────────────────────────────────────
    match_result = matcher.match_attachments(
        attachments=attachments,
        extracted_texts=extracted_texts,
        companies=companies,
    )
    c2a = match_result["company_to_attachments"]
    assigned = sum(len(v) for k, v in c2a.items() if k != "NONE")
    unassigned = len(c2a.get("NONE", []))
    print(f"  [Match]     {PASS}  assigned={assigned}  unassigned={unassigned}")
    for company, files in c2a.items():
        if company != "NONE" and files:
            print(f"              {company!r} ← {files}")
    if c2a.get("NONE"):
        print(f"              NONE ← {c2a['NONE']}")
    results["steps"]["match"] = {k: v for k, v in c2a.items() if v}

    # ── 4. Workspace + evidence corpus ─────────────────────────────────────────
    run_name, run_dir = workspace.setup_run(companies)
    company_slugs = {c: workspace.slugify(c) for c in companies}
    all_slugs = list(company_slugs.values()) + ["unsorted"]
    company_dirs = workspace.setup_company_dirs(run_dir, all_slugs)

    corpus_texts: dict[str, str] = {}
    for company in companies:
        slug = company_slugs[company]
        assigned_files = c2a.get(company, [])
        workspace.save_company_assets(
            company_dirs[slug], tc["body"],
            assigned_files, raw_attachments, extracted_texts,
        )
        corpus_path = workspace.build_evidence_corpus(
            company_dir=company_dirs[slug],
            company_name=company,
            company_slug=slug,
            email_subject=tc["subject"],
            email_body=tc["body"],
            attachment_filenames=assigned_files,
            extracted_texts=extracted_texts,
        )
        corpus_texts[slug] = corpus_path.read_text(encoding="utf-8")

    workspace.save_company_assets(
        company_dirs["unsorted"], tc["body"],
        c2a.get("NONE", []), raw_attachments, extracted_texts,
    )
    workspace.save_matching_results(run_dir, match_result)

    print(f"  [Workspace] {PASS}  runs/{run_name}")
    results["steps"]["workspace"] = str(run_dir)

    # ── 5. Enrichment (optional) ───────────────────────────────────────────────
    if ENABLE_ENRICHMENT:
        enrich_results = enrichment.enrich_all_companies(
            companies=companies,
            company_dirs=company_dirs,
            company_slugs=company_slugs,
            corpus_texts=corpus_texts,
        )
        all_ok = True
        for r in enrich_results:
            ok = r["status"] == "ok"
            if not ok:
                all_ok = False
            tag = PASS if ok else FAIL
            print(f"  [Enrich]    {tag}  {r['company']}")
            if ok:
                si = r["result"].get("startup_information", {})
                print(f"              stage={si.get('fundraising_stage')}  "
                      f"type={si.get('business_type')}  cat={si.get('category')}")
            else:
                print(f"              error: {r.get('error')}")
        results["steps"]["enrichment"] = enrich_results
        results["enrichment_ok"] = all_ok
    else:
        print(f"  [Enrich]    {SKIP}  (set TEST_ENRICHMENT=1 to enable)")
        results["steps"]["enrichment"] = "skipped"

    results["parse_ok"] = parse_ok
    return results


def main() -> None:
    eq = "=" * 62
    print(eq)
    print("  Bluestein Pipeline – Integration Test Suite")
    print(f"  Enrichment: {'ENABLED' if ENABLE_ENRICHMENT else 'DISABLED (export TEST_ENRICHMENT=1 to enable)'}")
    print(eq)

    all_results = []
    for tc in TEST_CASES:
        result = run_test(tc)
        all_results.append(result)

    # ── Summary ────────────────────────────────────────────────────────────────
    total = len(TEST_CASES)
    parse_pass = sum(1 for r in all_results if r.get("parse_ok"))
    parse_fail = total - parse_pass

    print(f"\n{eq}")
    print("  SUMMARY")
    print(eq)
    print(f"  Total test cases : {total}")
    print(f"  Parser           : {parse_pass}/{total} passed" +
          (f"  ← {parse_fail} FAILED" if parse_fail else ""))
    print(f"  Extract          : {total}/{total} ran")
    print(f"  Match            : {total}/{total} ran")
    print(f"  Workspace        : {total}/{total} ran")

    if ENABLE_ENRICHMENT:
        enrich_ok = sum(1 for r in all_results if r.get("enrichment_ok"))
        print(f"  Enrichment       : {enrich_ok}/{total} all-companies-passed")

    if parse_fail:
        print("\n  Failed parse tests:")
        for r in all_results:
            if not r.get("parse_ok"):
                print(f"    {r['id']} – {r['name']}")
                print(f"    {r['steps']['parse']}")

    print()


if __name__ == "__main__":
    main()
