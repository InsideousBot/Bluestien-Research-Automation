"""Integration tests for Dropbox upload.

Tests:
  TC-D01  Token exchange succeeds (refresh → access token)
  TC-D02  Upload a single small file
  TC-D03  Upload multiple files (simulates multi-attachment company)
  TC-D04  Upload with run_name subfolder (production path)
  TC-D05  Missing filename bytes → graceful False, other files still upload
  TC-D06  Full pipeline hook: upload_company_attachments with two companies

Run:
  .venv/bin/python test_dropbox.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv()

import requests as _requests
import os
import dropbox_uploader

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"


# ── helpers ────────────────────────────────────────────────────────────────────

def _fake_deck(company: str) -> bytes:
    return f"Pitch deck for {company}\n\nFounder: Jane Doe\nStage: Seed\nWebsite: https://{company.lower().replace(' ','')}.com\n".encode()


def check(label: str, condition: bool, detail: str = "") -> bool:
    tag = PASS if condition else FAIL
    line = f"  {tag}  {label}"
    if detail:
        line += f"  ({detail})"
    print(line)
    return condition


def list_dropbox_folder(token: str, path: str) -> list[str]:
    """Return filenames in a Dropbox folder (best-effort, for verification)."""
    resp = _requests.post(
        "https://api.dropboxapi.com/2/files/list_folder",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"path": path, "recursive": False},
        timeout=15,
    )
    if resp.status_code == 200:
        return [e["name"] for e in resp.json().get("entries", [])]
    return []


# ── TC-D01: token exchange ─────────────────────────────────────────────────────

def test_token_exchange() -> str | None:
    print("\n──────────────────────────────────────────────────────────────")
    print("  TC-D01  Token exchange (refresh → access token)")
    print("──────────────────────────────────────────────────────────────")
    token = dropbox_uploader._get_access_token()
    ok = token is not None and len(token) > 20
    check("Access token obtained", ok, f"length={len(token) if token else 0}")
    return token if ok else None


# ── TC-D02: single file upload ─────────────────────────────────────────────────

def test_single_upload(token: str) -> None:
    print("\n──────────────────────────────────────────────────────────────")
    print("  TC-D02  Single file upload")
    print("──────────────────────────────────────────────────────────────")
    results = dropbox_uploader.upload_company_attachments(
        company="NovaMed AI",
        filenames=["test_single_novamed.txt"],
        raw_attachments={"test_single_novamed.txt": _fake_deck("NovaMed AI")},
        run_name="test-run-d02",
    )
    check("Upload returned True", results.get("test_single_novamed.txt") is True)

    # Verify file appears in Dropbox
    folder = os.environ.get("DROPBOX_UPLOAD_FOLDER", "/PitchDecks")
    files = list_dropbox_folder(token, f"{folder}/test-run-d02")
    found = any("test_single_novamed" in f for f in files)
    check("File visible in Dropbox folder", found, f"folder contents: {files}")


# ── TC-D03: multiple files ─────────────────────────────────────────────────────

def test_multi_upload(token: str) -> None:
    print("\n──────────────────────────────────────────────────────────────")
    print("  TC-D03  Multiple files for one company")
    print("──────────────────────────────────────────────────────────────")
    filenames = ["greenloop_deck.txt", "greenloop_one_pager.txt", "greenloop_financials.txt"]
    raw = {f: _fake_deck("GreenLoop") for f in filenames}
    results = dropbox_uploader.upload_company_attachments(
        company="GreenLoop",
        filenames=filenames,
        raw_attachments=raw,
        run_name="test-run-d03",
    )
    all_ok = all(results[f] for f in filenames)
    check("All 3 files uploaded", all_ok, str(results))


# ── TC-D04: run_name subfolder ─────────────────────────────────────────────────

def test_run_subfolder(token: str) -> None:
    print("\n──────────────────────────────────────────────────────────────")
    print("  TC-D04  Upload with production-style run_name subfolder")
    print("──────────────────────────────────────────────────────────────")
    run_name = "20260304-120000_quantum-mesh_bloom-commerce"
    filenames = ["QuantumMesh_v3.txt", "BloomCommerce_Deck.txt"]
    raw = {
        "QuantumMesh_v3.txt":    _fake_deck("Quantum Mesh"),
        "BloomCommerce_Deck.txt": _fake_deck("Bloom Commerce"),
    }
    results = dropbox_uploader.upload_company_attachments(
        company="Quantum Mesh",
        filenames=filenames,
        raw_attachments=raw,
        run_name=run_name,
    )
    check("QuantumMesh_v3.txt uploaded",    results.get("QuantumMesh_v3.txt") is True)
    check("BloomCommerce_Deck.txt uploaded", results.get("BloomCommerce_Deck.txt") is True)

    folder = os.environ.get("DROPBOX_UPLOAD_FOLDER", "/PitchDecks")
    files = list_dropbox_folder(token, f"{folder}/{run_name}")
    check("Files visible in run subfolder", len(files) >= 2, f"found: {files}")


# ── TC-D05: missing bytes → graceful skip ──────────────────────────────────────

def test_missing_bytes() -> None:
    print("\n──────────────────────────────────────────────────────────────")
    print("  TC-D05  Missing bytes for one file → graceful False, others succeed")
    print("──────────────────────────────────────────────────────────────")
    filenames = ["present.txt", "missing.txt"]
    raw = {"present.txt": _fake_deck("VaultFi")}  # missing.txt intentionally absent
    results = dropbox_uploader.upload_company_attachments(
        company="VaultFi",
        filenames=filenames,
        raw_attachments=raw,
        run_name="test-run-d05",
    )
    check("present.txt uploaded successfully", results.get("present.txt") is True)
    check("missing.txt returns False (no crash)", results.get("missing.txt") is False)


# ── TC-D06: two companies, separate uploads ────────────────────────────────────

def test_two_companies() -> None:
    print("\n──────────────────────────────────────────────────────────────")
    print("  TC-D06  Two companies uploaded in same run (pipeline simulation)")
    print("──────────────────────────────────────────────────────────────")
    run_name = "test-run-d06"
    companies = {
        "Helix Bio":  ["helixbio_pitch.txt", "helixbio_financials.txt"],
        "Orbit Pay":  ["orbitpay_deck.txt"],
    }
    raw = {
        "helixbio_pitch.txt":     _fake_deck("Helix Bio"),
        "helixbio_financials.txt": _fake_deck("Helix Bio"),
        "orbitpay_deck.txt":      _fake_deck("Orbit Pay"),
    }
    all_results = {}
    for company, filenames in companies.items():
        r = dropbox_uploader.upload_company_attachments(
            company=company,
            filenames=filenames,
            raw_attachments=raw,
            run_name=run_name,
        )
        all_results.update(r)

    check("helixbio_pitch.txt uploaded",     all_results.get("helixbio_pitch.txt") is True)
    check("helixbio_financials.txt uploaded", all_results.get("helixbio_financials.txt") is True)
    check("orbitpay_deck.txt uploaded",       all_results.get("orbitpay_deck.txt") is True)


# ── main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    eq = "=" * 62
    print(eq)
    print("  Dropbox Upload – Integration Test Suite")
    print(eq)

    token = test_token_exchange()
    if not token:
        print(f"\n  {FAIL}  Cannot proceed — token exchange failed. Check credentials in .env.")
        sys.exit(1)

    test_single_upload(token)
    test_multi_upload(token)
    test_run_subfolder(token)
    test_missing_bytes()
    test_two_companies()

    print(f"\n{eq}")
    print("  All tests complete. Check your Dropbox /PitchDecks folder.")
    print(eq)


if __name__ == "__main__":
    main()
