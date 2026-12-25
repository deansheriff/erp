"""What other modules may use from the AI assistant (ADR 0035). The restaurant chat bot
(ADR 0038) shares the assistant's provider, model and key, and may only send what's been
accepted to leave: the *Customer chats* kind. Agents (ADR 0041) share them too, and send
only the kinds accepted."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.identity.schemas import Actor
from app.modules.assistant import common
from app.modules.assistant.providers import (
    Message,
    Provider,
    ProviderError,
    ToolCall,
    ToolSpec,
    Turn,
)
from app.modules.assistant.run import provider_for

__all__ = [
    "CUSTOMER_CHATS",
    "BotProvider",
    "Message",
    "ProviderError",
    "ToolCall",
    "ToolSpec",
    "Turn",
    "agents_problem",
    "agents_provider",
    "customer_chats_problem",
    "customer_chats_provider",
    "document_text",
    "explain_problem",
    "explain_warning",
    "kind_labels",
]

CUSTOMER_CHATS = "customer_chats"


def customer_chats_problem(db: Session) -> str | None:
    """None when customer chats may go to the provider; otherwise why not."""
    row = common.settings(db)
    if not row.enabled:
        return "The AI assistant is off. A Super Administrator turns it on in Assistant settings."
    if CUSTOMER_CHATS not in (row.accepted_kinds or []):
        return "Customer chats haven't been accepted to go to the AI provider."
    return None


@dataclass(frozen=True, slots=True)
class BotProvider:
    provider: Provider
    name: str  # anthropic, openai or gemini
    model: str


def customer_chats_provider(db: Session) -> BotProvider:
    """The provider the chat bot may use. Raises Conflict when customer chats may not
    leave, or the key can't be read."""
    problem = customer_chats_problem(db)
    if problem:
        raise Conflict(problem)
    row = common.settings(db)
    return BotProvider(provider_for(db), row.provider, row.model)


def agents_problem(db: Session) -> str | None:
    """None when agents may run; otherwise why not (ADR 0041)."""
    row = common.settings(db)
    if not row.enabled:
        return "The AI assistant is off. A Super Administrator turns it on in Assistant settings."
    return None


def agents_provider(db: Session) -> tuple[BotProvider, frozenset[str]]:
    """The provider agents use, and the data kinds accepted to leave. Raises Conflict when
    the assistant is off or the key can't be read."""
    problem = agents_problem(db)
    if problem:
        raise Conflict(problem)
    row = common.settings(db)
    return BotProvider(provider_for(db), row.provider, row.model), frozenset(
        row.accepted_kinds or []
    )


def explain_problem(db: Session) -> str | None:
    """None when a warning from Checks may be explained; otherwise why not (ADR 0043)."""
    return common.available(db, "check")


def explain_warning(db: Session, actor: Actor, *, title: str, facts: list[str], link: str) -> str:
    """Plain words on why a warning is worth a look, kept in the person's history. Raises
    Conflict when it can't be had."""
    from app.modules.assistant import features, history  # noqa: PLC0415  (features read modules)

    row = history.get(
        db, actor, features.explain_warning(db, actor, title=title, facts=facts, link=link)
    )
    if row.status == "refused":
        raise Conflict(str(row.reply.get("message") or "The provider declined to answer."))
    return str(row.reply["explanation"])


def kind_labels() -> dict[str, str]:
    return dict(common.KIND_LABELS)


def document_text(data: bytes) -> str | None:
    """The text of a PDF, Word or text file (ADR 0041: files attached to an agent's task);
    None when there's no text to read (a scanned PDF) or it isn't one of those."""
    from app.core.errors import ValidationFailed  # noqa: PLC0415
    from app.modules.assistant import library  # noqa: PLC0415

    try:
        return library.extract(data)
    except ValidationFailed:
        return None
