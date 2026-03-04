"""Dropbox upload helper.

Authenticates via OAuth2 refresh token (app key + app secret + refresh token)
to obtain a short-lived access token, then uploads pitch-deck attachments.

File request (web UI for external uploads):
  https://www.dropbox.com/request/W7BkCal3ikpkeVPRm9aX

Required env vars:
  DROPBOX_APP_KEY       – Dropbox app key
  DROPBOX_APP_SECRET    – Dropbox app secret
  DROPBOX_REFRESH_TOKEN – long-lived refresh token

Optional env vars:
  DROPBOX_UPLOAD_FOLDER – destination root folder (default: /PitchDecks)

Upload path: {DROPBOX_UPLOAD_FOLDER}/{run_name}/{filename}
"""

import json
import logging
import os

import requests

log = logging.getLogger(__name__)

_TOKEN_URL   = "https://api.dropboxapi.com/oauth2/token"
_UPLOAD_URL  = "https://content.dropboxapi.com/2/files/upload"
_DEFAULT_FOLDER = "/PitchDecks"


def _get_access_token() -> str | None:
    """Exchange the refresh token for a fresh short-lived access token."""
    app_key     = os.environ.get("DROPBOX_APP_KEY", "").strip()
    app_secret  = os.environ.get("DROPBOX_APP_SECRET", "").strip()
    refresh_tok = os.environ.get("DROPBOX_REFRESH_TOKEN", "").strip()

    if not (app_key and app_secret and refresh_tok):
        log.warning(
            "[dropbox] DROPBOX_APP_KEY / DROPBOX_APP_SECRET / DROPBOX_REFRESH_TOKEN "
            "not fully set — skipping upload"
        )
        return None

    try:
        resp = requests.post(
            _TOKEN_URL,
            data={
                "grant_type":    "refresh_token",
                "refresh_token": refresh_tok,
                "client_id":     app_key,
                "client_secret": app_secret,
            },
            timeout=15,
        )
        if resp.status_code == 200:
            token = resp.json().get("access_token")
            log.debug("[dropbox] access token obtained")
            return token
        log.error(
            "[dropbox] token exchange failed: HTTP %s — %s",
            resp.status_code, resp.text[:300],
        )
        return None
    except Exception as exc:
        log.error("[dropbox] token exchange error: %s", exc)
        return None


def _upload_one(filename: str, content: bytes, dest_path: str, token: str) -> bool:
    """POST a single file to the Dropbox files/upload endpoint."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/octet-stream",
        "Dropbox-API-Arg": json.dumps({
            "path":       dest_path,
            "mode":       "add",
            "autorename": True,
            "mute":       False,
        }),
    }
    try:
        resp = requests.post(_UPLOAD_URL, headers=headers, data=content, timeout=60)
        if resp.status_code == 200:
            log.info("[dropbox] uploaded %r → %s", filename, dest_path)
            return True
        log.error(
            "[dropbox] upload failed for %r: HTTP %s — %s",
            filename, resp.status_code, resp.text[:300],
        )
        return False
    except Exception as exc:
        log.error("[dropbox] upload error for %r: %s", filename, exc)
        return False


def upload_company_attachments(
    company: str,
    filenames: list[str],
    raw_attachments: dict[str, bytes],
) -> dict[str, bool]:
    """Upload all attachments assigned to *company* directly to DROPBOX_UPLOAD_FOLDER.

    Obtains a fresh access token via the refresh-token flow, then uploads each
    file flat to {DROPBOX_UPLOAD_FOLDER}/{filename} — no subfolders.

    Returns {filename: upload_success}.
    All files return False (without raising) if credentials are missing or auth fails.
    """
    if not filenames:
        return {}

    token = _get_access_token()
    if not token:
        return {f: False for f in filenames}

    folder = os.environ.get("DROPBOX_UPLOAD_FOLDER", _DEFAULT_FOLDER).rstrip("/")

    results: dict[str, bool] = {}
    for filename in filenames:
        content = raw_attachments.get(filename)
        if not content:
            log.warning("[dropbox] no bytes for %r — skipping", filename)
            results[filename] = False
            continue
        results[filename] = _upload_one(filename, content, f"{folder}/{filename}", token)

    return results
