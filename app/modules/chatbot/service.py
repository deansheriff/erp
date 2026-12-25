"""What other packages may use from the chat bot (ADR 0038): the listener the POS calls
when a cashier accepts or rejects one of its orders (wired in app/wiring.py); and, for
Customer conversations (ADR 0042), the Chatwoot connection and client, the bot's inboxes
and their branches, the branch a customer chose, what the bot remembers about them, and
each person's Chatwoot user and their own access token."""

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.identity.schemas import Actor
from app.modules.chatbot import chatwoot, copilot, customers, panel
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
    "AgentToken",
    "ChatwootAccount",
    "ChatwootClient",
    "ChatwootError",
    "Memory",
    "agent_client",
    "agent_token",
    "bot_inbox_branches",
    "chatwoot_account",
    "chatwoot_user_id",
    "chatwoot_user_ids",
    "chosen_branch",
    "fetch_chatwoot_file",
    "memory_of",
    "order_decided",
    "remembered_branch",
    "save_agent_token",
    "status_set_by_person",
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


@dataclass(frozen=True, slots=True)
class Memory:
    """What the bot remembers about a customer, to read."""

    language: str  # "English", or "" when unknown
    preferences: str
    notes: str
    chats: list[tuple[date | None, str]]  # summaries of past chats, newest first


def memory_of(db: Session, contact_id: int) -> Memory | None:
    """None when it remembers nothing. Callers check their own permission."""
    row = db.scalars(select(ChatbotContact).where(ChatbotContact.contact_id == contact_id)).first()
    if row is None:
        return None
    found = Memory(
        copilot.LANGUAGES.get(row.preferred_language, ""),
        row.preferences.strip(),
        row.notes.strip(),
        customers.past_chats(row.summaries),
    )
    return found if found.language or found.preferences or found.notes or found.chats else None


def chatwoot_user_id(db: Session, user_id: uuid.UUID) -> int | None:
    """The person's Chatwoot user, known once they've saved their own access token."""
    return db.scalar(
        select(ChatbotAgentToken.chatwoot_user_id).where(ChatbotAgentToken.user_id == user_id)
    )


def chatwoot_user_ids(db: Session) -> dict[uuid.UUID, int]:
    """Everyone who saved their own Chatwoot token: ERP user to Chatwoot user."""
    return {
        user_id: chatwoot_id
        for user_id, chatwoot_id in db.execute(
            select(ChatbotAgentToken.user_id, ChatbotAgentToken.chatwoot_user_id)
        )
        if chatwoot_id is not None
    }


def chatwoot_name(db: Session, user_id: uuid.UUID) -> str | None:
    """What Chatwoot calls this person, from when they saved their token."""
    return db.scalar(
        select(ChatbotAgentToken.chatwoot_name).where(ChatbotAgentToken.user_id == user_id)
    )


@dataclass(frozen=True, slots=True)
class AgentToken:
    """A person's saved Chatwoot token, without the token."""

    hint: str
    chatwoot_name: str | None


def agent_token(db: Session, actor: Actor) -> AgentToken | None:
    row = panel.agent_token(db, actor)
    return AgentToken(row.token_hint, row.chatwoot_name) if row else None


def agent_client(db: Session, actor: Actor) -> ChatwootClient:
    """Chatwoot as this person, so what they do goes out under their own name."""
    return panel.agent_client(db, actor)


def save_agent_token(db: Session, actor: Actor, token: str) -> None:
    """Check and keep the person's own token. The caller has checked they may."""
    panel.keep_token(db, actor, token)


def status_set_by_person(db: Session, conversation_id: int, status: str) -> None:
    """Staff changed a chat's status in the ERP. If the bot knows the chat, `open` means
    they took it over, so the bot stays out of it."""
    state = db.scalars(
        select(ChatbotConversation).where(ChatbotConversation.conversation_id == conversation_id)
    ).first()
    if state is not None:
        panel.note_status(state, status, "Taken over in Conversations")
        db.flush()
