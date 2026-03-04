"""Gmail API client.

Auth: OAuth2 user credentials (installed-app flow).
Credentials are stored in two gitignored files:
  gmail_token.json       – access + refresh token (auto-updated on expiry)
  gmail_credentials.json – client ID / secret (used if a fresh OAuth flow is needed)

Required env var:
  GMAIL_TOKEN_FILE        – path to token JSON (default: gmail_token.json)
"""

import base64
import json
import os

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from .base import AttachmentMeta, EmailMessage

_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def _build_service():
    token_file = os.environ.get("GMAIL_TOKEN_FILE", "gmail_token.json")

    with open(token_file) as f:
        token_data = json.load(f)

    creds = Credentials(
        token=token_data.get("token"),
        refresh_token=token_data.get("refresh_token"),
        token_uri=token_data.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=token_data.get("client_id"),
        client_secret=token_data.get("client_secret"),
        scopes=token_data.get("scopes", _SCOPES),
    )

    # Token is expired – refresh automatically using the refresh_token
    if not creds.valid:
        creds.refresh(Request())
        # Persist the new access token so the next call doesn't re-refresh
        token_data["token"] = creds.token
        token_data["expiry"] = creds.expiry.isoformat() if creds.expiry else None
        with open(token_file, "w") as f:
            json.dump(token_data, f, indent=2)

    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _decode_b64(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")


def _extract_body(payload: dict) -> tuple[str, str]:
    """Recursively walk MIME parts and return (plain, html)."""
    mime = payload.get("mimeType", "")
    plain = ""
    html = ""

    if mime == "text/plain":
        data = payload.get("body", {}).get("data", "")
        plain = _decode_b64(data) if data else ""
    elif mime == "text/html":
        data = payload.get("body", {}).get("data", "")
        html = _decode_b64(data) if data else ""
    elif "parts" in payload:
        for part in payload["parts"]:
            p, h = _extract_body(part)
            plain = plain or p
            html = html or h

    return plain, html


def _decode_b64_bytes(data: str) -> bytes:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded)


def _download_part_content(service, message_id: str, part: dict) -> bytes:
    """Return raw bytes for a MIME part.

    Small attachments arrive inline in body.data; large ones require a
    separate API call using the body.attachmentId.
    """
    body = part.get("body", {})
    data = body.get("data", "")
    if data:
        return _decode_b64_bytes(data)

    attachment_id = body.get("attachmentId")
    if attachment_id:
        att = (
            service.users()
            .messages()
            .attachments()
            .get(userId="me", messageId=message_id, id=attachment_id)
            .execute()
        )
        return _decode_b64_bytes(att.get("data", ""))

    return b""


def _collect_attachments(service, message_id: str, payload: dict) -> list[AttachmentMeta]:
    result: list[AttachmentMeta] = []
    for part in payload.get("parts", []):
        filename = part.get("filename", "")
        if filename:
            content = _download_part_content(service, message_id, part)
            result.append(
                AttachmentMeta(
                    filename=filename,
                    mime_type=part.get("mimeType", "application/octet-stream"),
                    size=part.get("body", {}).get("size", len(content)),
                    content=content,
                )
            )
        # recurse for nested multipart
        result.extend(_collect_attachments(service, message_id, part))
    return result


def fetch(message_id: str, mailbox: str) -> EmailMessage:
    # With user OAuth2 creds the authenticated user IS the mailbox; userId="me" always.
    service = _build_service()
    msg = (
        service.users()
        .messages()
        .get(userId="me", id=message_id, format="full")
        .execute()
    )

    headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}

    subject = headers.get("subject", "")
    from_address = headers.get("from", "")
    received_at = headers.get("date", "")

    plain, html = _extract_body(msg["payload"])
    attachments = _collect_attachments(service, message_id, msg["payload"])

    return EmailMessage(
        message_id=message_id,
        subject=subject,
        from_address=from_address,
        received_at=received_at,
        body_plain=plain,
        body_html=html,
        attachments=attachments,
    )
