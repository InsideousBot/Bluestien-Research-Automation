from .base import EmailMessage
from . import gmail, graph


def get_email_message(provider: str, mailbox: str, message_id: str) -> EmailMessage:
    """Route to the correct provider client and return a normalised EmailMessage."""
    if provider == "gmail":
        return gmail.fetch(message_id=message_id, mailbox=mailbox)
    elif provider in ("graph", "outlook"):
        return graph.fetch(message_id=message_id, mailbox=mailbox)
    else:
        raise ValueError(f"Unsupported provider: {provider!r}. Expected 'gmail' or 'graph'.")
