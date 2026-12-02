"""File purpose for announcement attachments (ADR 0036): attached by the poster, and
reachable by the poster and the people the announcement was sent to."""

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz.engine import Resource
from app.files.purposes import MB, FilePurpose
from app.modules.announcements.models import Announcement, AnnouncementRecipient

ALLOWED = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/webp",
        "text/plain",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }
)


def _announcement(db: Session, entity_id: str) -> Announcement | None:
    try:
        key = uuid.UUID(entity_id)
    except ValueError:
        return None
    return db.get(Announcement, key)


def _resolve(db: Session, entity_id: str) -> Resource | None:
    """Owned by the poster, so attaching needs `announcements.announcement.post` for
    their own post."""
    row = _announcement(db, entity_id)
    return Resource(owner_user_id=row.posted_by) if row is not None else None


def _reader(db: Session, user_id: uuid.UUID, entity_id: str) -> bool:
    row = _announcement(db, entity_id)
    if row is None:
        return False
    if row.posted_by == user_id:
        return True
    if row.withdrawn_at is not None:
        return False
    return (
        db.scalar(
            select(AnnouncementRecipient.user_id).where(
                AnnouncementRecipient.announcement_id == row.id,
                AnnouncementRecipient.user_id == user_id,
            )
        )
        is not None
    )


ANNOUNCEMENT_ATTACHMENT = FilePurpose(
    key="announcement_attachment",
    label="Announcement attachment",
    entity_type="announcement",
    allowed_types=ALLOWED,
    max_bytes=25 * MB,
    attach_permission="announcements.announcement.post",
    # Viewing is decided by being the poster or a recipient (`allow`).
    view_permission=None,
    # Deleted attachments are removed after 30 days (confirm).
    retention=timedelta(days=30),
    inline=True,
    classification="directory",
    resolve=_resolve,
    allow=_reader,
)

PURPOSES = (ANNOUNCEMENT_ATTACHMENT,)
