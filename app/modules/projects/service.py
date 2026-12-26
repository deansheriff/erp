"""What other modules may use from projects (ADR 0031): the link finance names projects
through, and facts for the assistant's appraisal evidence (ADR 0035), and the timesheets waiting
for someone's decision (ADR 0036). `app/wiring.py`
hands `LINK` to finance at start-up."""

import uuid
from datetime import date

from sqlalchemy.orm import Session

from app.identity.schemas import Actor
from app.modules.projects import evidence, timesheets
from app.modules.projects import forecast_link as forecasts
from app.modules.projects.projects import Link

LINK = Link()


def evidence_facts(
    db: Session, employee_id: uuid.UUID, start: date, end: date
) -> list[tuple[str, str]]:
    """Plain facts for the assistant's appraisal evidence (ADR 0035)."""
    return evidence.facts(db, employee_id, start, end)


def timesheets_waiting(db: Session, actor: Actor) -> list[timesheets.Pending]:
    """Submitted timesheets the actor may decide, for the approvals inbox (ADR 0036)."""
    return timesheets.pending(db, actor)


def decide_timesheet(
    db: Session, actor: Actor, sheet_id: uuid.UUID, *, approve: bool, note: str
) -> None:
    """Approve or reject a submitted timesheet (the phone app's approvals, ADR 0036)."""
    timesheets.decide(db, actor, sheet_id, approve=approve, note=note)


__all__ = ["LINK", "decide_timesheet", "evidence_facts", "forecasts", "timesheets_waiting"]
