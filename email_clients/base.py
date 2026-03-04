from dataclasses import dataclass, field


@dataclass
class AttachmentMeta:
    filename: str
    mime_type: str
    size: int = 0
    content: bytes = b""  # raw bytes; populated during email fetch


@dataclass
class EmailMessage:
    message_id: str
    subject: str
    from_address: str
    received_at: str
    body_plain: str
    body_html: str
    attachments: list[AttachmentMeta] = field(default_factory=list)
