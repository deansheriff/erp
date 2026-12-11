"""Files attached to an agent's task (ADR 0041, 18c): PDF, Word, Excel, CSV and photos,
up to 10 MB each. Only the person who gave the task attaches or opens them; the agent
reads them as that person. They're deleted 30 days after the task ends (to confirm),
unless a confirmed draft filed one elsewhere (a CV on an employee's record)."""

import uuid
from datetime import timedelta

from sqlalchemy.orm import Session

from app.authz.engine import Resource
from app.files.purposes import MB, FilePurpose
from app.modules.agents.models import AgentTask

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ALLOWED = frozenset({"application/pdf", DOCX, XLSX, "text/plain", "image/jpeg", "image/png"})
MAX_BYTES = 10 * MB
MAX_FILES = 5


def _task(db: Session, entity_id: str) -> AgentTask | None:
    try:
        return db.get(AgentTask, uuid.UUID(entity_id))
    except ValueError:
        return None


def _resolve(db: Session, entity_id: str) -> Resource | None:
    task = _task(db, entity_id)
    return Resource(owner_user_id=task.given_by) if task else None


def _giver_only(db: Session, user_id: uuid.UUID, entity_id: str) -> bool:
    task = _task(db, entity_id)
    return task is not None and task.given_by == user_id


AGENT_ATTACHMENT = FilePurpose(
    key="agent_attachment",
    label="File for an agent",
    entity_type="agent_task",
    allowed_types=ALLOWED,
    max_bytes=MAX_BYTES,
    attach_permission="agents.task.give",
    view_permission="agents.task.give",
    retention=timedelta(days=30),
    inline=False,
    classification="personal",
    resolve=_resolve,
    allow=_giver_only,
)

PURPOSES = (AGENT_ATTACHMENT,)
