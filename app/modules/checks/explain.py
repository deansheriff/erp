"""Explain (ADR 0043): why a warning is worth a look and what to check first, written by
the assistant's provider when a person asks. It gets the warning's own facts, never bank
details, people's names or receipts, and decides nothing."""

import uuid

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict
from app.identity.schemas import Actor
from app.modules.assistant import service as assistant
from app.modules.checks import common, review


def problem(db: Session) -> str | None:
    """None when warnings may be explained; otherwise why not."""
    return assistant.explain_problem(db)


def explain(db: Session, actor: Actor, warning_id: uuid.UUID) -> None:
    view = review.get(db, actor, warning_id)
    row = view.warning
    if row.status == "gone":
        raise Conflict("This warning no longer applies.")
    facts = [f"The check: {view.label}.", *row.brief]
    # A customer can be a person, so their name isn't sent.
    named = row.check not in (common.LATE, common.LIMIT)
    title = f"{view.label}: {row.subject}" if named else view.label
    row.explanation = assistant.explain_warning(
        db, actor, title=title, facts=facts, link=f"/checks/{row.id}"
    )
    row.explained_at = clock.now()
    db.flush()
