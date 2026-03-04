"""Microsoft Graph (Outlook) client.

Auth: app-only (client credentials) via MSAL.
Required env vars:
  AZURE_CLIENT_ID      – Azure AD app client ID
  AZURE_CLIENT_SECRET  – Azure AD app client secret
  AZURE_TENANT_ID      – Azure AD tenant ID
  OUTLOOK_MAILBOX      – UPN or object ID of the monitored mailbox
"""

import os

import msal
import requests

from .base import AttachmentMeta, EmailMessage

_GRAPH_BASE = "https://graph.microsoft.com/v1.0"
_SCOPES = ["https://graph.microsoft.com/.default"]


def _get_token() -> str:
    app = msal.ConfidentialClientApplication(
        client_id=os.environ["AZURE_CLIENT_ID"],
        client_credential=os.environ["AZURE_CLIENT_SECRET"],
        authority=f"https://login.microsoftonline.com/{os.environ['AZURE_TENANT_ID']}",
    )
    result = app.acquire_token_for_client(scopes=_SCOPES)
    if "access_token" not in result:
        raise RuntimeError(f"MSAL token error: {result.get('error_description', result)}")
    return result["access_token"]


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


def fetch(message_id: str, mailbox: str) -> EmailMessage:
    token = _get_token()
    headers = _auth_headers(token)

    # Fetch the message
    url = f"{_GRAPH_BASE}/users/{mailbox}/messages/{message_id}"
    resp = requests.get(url, headers=headers, timeout=15)
    resp.raise_for_status()
    msg = resp.json()

    subject = msg.get("subject", "")
    from_address = (msg.get("from", {}).get("emailAddress", {}).get("address", ""))
    received_at = msg.get("receivedDateTime", "")

    body = msg.get("body", {})
    body_html = body.get("content", "") if body.get("contentType") == "html" else ""
    body_plain = body.get("content", "") if body.get("contentType") == "text" else ""

    # Fetch attachments metadata (names + mime only; no content download yet)
    attachments: list[AttachmentMeta] = []
    if msg.get("hasAttachments"):
        att_url = f"{_GRAPH_BASE}/users/{mailbox}/messages/{message_id}/attachments"
        att_resp = requests.get(
            att_url,
            headers=headers,
            params={"$select": "name,contentType,size"},
            timeout=15,
        )
        att_resp.raise_for_status()
        for item in att_resp.json().get("value", []):
            attachments.append(
                AttachmentMeta(
                    filename=item.get("name", ""),
                    mime_type=item.get("contentType", "application/octet-stream"),
                    size=item.get("size", 0),
                )
            )

    return EmailMessage(
        message_id=message_id,
        subject=subject,
        from_address=from_address,
        received_at=received_at,
        body_plain=body_plain,
        body_html=body_html,
        attachments=attachments,
    )
