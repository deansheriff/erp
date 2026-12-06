"""What other modules may use from the AI assistant (ADR 0035). The restaurant chat bot
(ADR 0038) shares the assistant's provider, model and key, and may only send what's been
accepted to leave: the *Customer chats* kind."""

from sqlalchemy.orm import Session

from app.modules.assistant import common

__all__ = ["CUSTOMER_CHATS", "customer_chats_problem"]

CUSTOMER_CHATS = "customer_chats"


def customer_chats_problem(db: Session) -> str | None:
    """None when customer chats may go to the provider; otherwise why not."""
    row = common.settings(db)
    if not row.enabled:
        return "The AI assistant is off. A Super Administrator turns it on in Assistant settings."
    if CUSTOMER_CHATS not in (row.accepted_kinds or []):
        return "Customer chats haven't been accepted to go to the AI provider."
    return None
