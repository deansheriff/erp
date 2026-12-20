"""What other packages may use from the chat bot (ADR 0038): the listener the POS calls
when a cashier accepts or rejects one of its orders (wired in app/wiring.py); and, for
Customer conversations (ADR 0042), the Chatwoot connection and client, the bot's inboxes
and their branches, the branch a customer chose, and each person's Chatwoot user."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chatbot import chatwoot
from app.modules.chatbot.common import settings
from app.modules.chatbot.models import (
    ChatbotAgentToken,
    ChatbotContact,
    ChatbotConversation,
    ChatbotInbox,
    ChatbotInboxBranch,
)
from app.modules.chatbot.notices import order_decided

ChatwootClient = chatwoot.Client
ChatwootError = chatwoot.ChatwootError
fetch_chatwoot_file = chatwoot.fetch

__all__ = [
    "ChatwootAccount",
    "ChatwootClient",
    "ChatwootError",
    "bot_inbox_branches",
    "chatwoot_account",
    "chatwoot_user_id",
    "chosen_branch",
    "fetch_chatwoot_file",
    "order_decided",
    "remembered_branch",
]


@dataclass(frozen=True, slots=True)
class ChatwootAccount:
    """Chatwoot as set in Chat bot settings: the address the ERP calls, the address
    people's browsers use (if different), and the account number."""

    url: str
    public_url: str | None
    account_id: int


def chatwoot_account(db: Session) -> ChatwootAccount | None:
    row = settings(db)
    if not (row.chatwoot_url and row.chatwoot_account_id):
        return None
    return ChatwootAccount(row.chatwoot_url, row.chatwoot_public_url, row.chatwoot_account_id)


def bot_inbox_branches(db: Session) -> dict[int, list[uuid.UUID]]:
    """Every inbox the bot answers, by Chatwoot inbox number, with its branches in order
    (ADR 0039). An inbox with no branches yet has an empty list."""
    out: dict[int, list[uuid.UUID]] = {i: [] for i in db.scalars(select(ChatbotInbox.inbox_id))}
    for inbox_id, branch_id in db.execute(
        select(ChatbotInbox.inbox_id, ChatbotInboxBranch.branch_id)
        .join(ChatbotInboxBranch, ChatbotInboxBranch.chatbot_inbox_id == ChatbotInbox.id)
        .order_by(ChatbotInbox.inbox_id, ChatbotInboxBranch.position)
    ):
        out[inbox_id].append(branch_id)
    return out


def chosen_branch(db: Session, conversation_id: int) -> uuid.UUID | None:
    """The branch the customer chose with the bot in this Chatwoot conversation."""
    return db.scalar(
        select(ChatbotConversation.branch_id).where(
            ChatbotConversation.conversation_id == conversation_id
        )
    )


def remembered_branch(db: Session, contact_id: int) -> uuid.UUID | None:
    """The branch the bot remembers for this Chatwoot contact, from their last chat."""
    return db.scalar(
        select(ChatbotContact.last_branch_id).where(ChatbotContact.contact_id == contact_id)
    )


def chatwoot_user_id(db: Session, user_id: uuid.UUID) -> int | None:
    """The person's Chatwoot user, known once they've saved their own access token."""
    return db.scalar(
        select(ChatbotAgentToken.chatwoot_user_id).where(ChatbotAgentToken.user_id == user_id)
    )
