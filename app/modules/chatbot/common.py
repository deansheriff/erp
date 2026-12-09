"""Shared chat bot helpers (ADR 0038): permission keys, the settings row with its
defaults (each one to confirm), and whether the bot is ready to answer."""

import copy
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.core.errors import PermissionDenied
from app.identity.schemas import Actor
from app.modules.assistant import service as assistant
from app.modules.chatbot.models import ChatbotInbox, ChatbotSettings, KnowledgeFile
from app.modules.pos import service as pos

SWITCH = "chatbot.bot.switch"
SETTINGS = "chatbot.settings.manage"
KNOWLEDGE = "chatbot.knowledge.manage"
PLAYGROUND = "chatbot.playground.use"
REPORT = "chatbot.report.read"
CUSTOMERS = "chatbot.customer.manage"
PANEL = "chatbot.panel.use"


SWITCH_LABELS = {"on": "On", "paused": "Paused", "off": "Off"}
SWITCH_HINTS = {
    "on": "On: the bot answers pending chats.",
    "paused": "Paused: the bot does nothing; chats stay pending.",
    "off": "Off: new chats go to people.",
}
CATEGORY_LABELS = {
    "refund": "Refund",
    "complaint": "Complaint",
    "allergy": "Allergy",
    "food_poisoning": "Food poisoning",
    "legal": "Legal",
}

# bott's lists, to confirm before go-live.
DEFAULT_KEYWORDS: dict[str, list[str]] = {
    "refund": ["refund", "money back", "chargeback", "reimburse", "reimbursement"],
    "complaint": [
        "complaint",
        "complain",
        "complaining",
        "terrible service",
        "unacceptable",
        "disgusting",
    ],
    "allergy": [
        "allergy",
        "allergies",
        "allergic",
        "allergen",
        "anaphylaxis",
        "peanut",
        "nut free",
        "gluten free",
    ],
    "food_poisoning": [
        "food poisoning",
        "got sick",
        "fell sick",
        "vomit",
        "vomiting",
        "diarrhea",
        "diarrhoea",
        "stomach upset",
    ],
    "legal": [
        "lawyer",
        "sue",
        "suing",
        "legal action",
        "court",
        "solicitor",
        "consumer protection",
        "fccpc",
    ],
}
DEFAULT_PHRASES = [
    "human",
    "real person",
    "speak to someone",
    "talk to someone",
    "speak to a person",
    "talk to a person",
    "customer care",
    "customer service",
    "manager",
    "representative",
    "live agent",
    "an agent",
]
DEFAULT_GREETING = "Hi! I'm the restaurant's virtual assistant."
DEFAULT_HOLDING = (
    "Thanks for your patience. I'm passing you to a member of our team, who will reply "
    "here shortly."
)
DEFAULT_ACCEPTED = "Your order {number} is accepted and on its way to the kitchen."
DEFAULT_REJECTED = "Sorry, we couldn't take order {number}: {reason}."


def can(db: Session, user_id: uuid.UUID, permission: str) -> bool:
    return bool(engine.check(db, user_id, permission))


def require(db: Session, actor: Actor, permission: str) -> None:
    if not can(db, actor.user_id, permission):
        raise PermissionDenied()


def settings(db: Session) -> ChatbotSettings:
    row = db.get(ChatbotSettings, 1)
    if row is None:  # seeded by the migration; recreated (off) if it ever goes missing
        row = ChatbotSettings(
            id=1,
            switch="off",
            handoff_keywords=copy.deepcopy(DEFAULT_KEYWORDS),
            human_phrases=list(DEFAULT_PHRASES),
            max_turns=6,
            confidence=Decimal("0.60"),
            daily_cap_usd=Decimal("5.00"),
            keep_days=90,
            greeting=DEFAULT_GREETING,
            holding_message=DEFAULT_HOLDING,
            accepted_message=DEFAULT_ACCEPTED,
            rejected_message=DEFAULT_REJECTED,
        )
        db.add(row)
        db.flush()
    return row


def audit(
    db: Session, actor: Actor, action: str, entity_type: str, entity_id: object, **changes: object
) -> None:
    record_by(
        db,
        actor,
        f"chatbot.{action}",
        entity_type=entity_type,
        entity_id=str(entity_id),
        changes=changes or None,
    )


def ai_problem(db: Session) -> str | None:
    """None when the assistant settings let the bot call the provider; otherwise why not."""
    return assistant.customer_chats_problem(db)


@dataclass(frozen=True, slots=True)
class Readiness:
    connected: bool
    inboxes: int
    ai_accepted: bool
    knowledge_files: int
    pos_bot: bool  # the Restaurant bot service account is set up in POS (15f)

    @property
    def ready(self) -> bool:
        return self.connected and self.inboxes > 0 and self.ai_accepted and self.pos_bot


def readiness(db: Session) -> Readiness:
    row = settings(db)
    connected = bool(
        row.chatwoot_url
        and row.chatwoot_account_id
        and row.bot_token_encrypted
        and row.webhook_secret_encrypted
    )
    inboxes = int(db.scalar(select(func.count()).select_from(ChatbotInbox)) or 0)
    files = int(
        db.scalar(
            select(func.count())
            .select_from(KnowledgeFile)
            .where(KnowledgeFile.deleted_at.is_(None), KnowledgeFile.version > 0)
        )
        or 0
    )
    return Readiness(
        connected, inboxes, ai_problem(db) is None, files, pos.bot_actor(db) is not None
    )
