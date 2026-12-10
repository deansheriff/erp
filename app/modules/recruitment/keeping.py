"""Keeping and erasing candidates' data (ADR 0040, 17f).

- **The nightly clean-up** deletes every application of a closed job once the keeping
  period has passed since it closed: 6 months, or 12 for talent-pool opt-ins (both
  editable, to confirm). Hired candidates' data lives on in HR.
- **On request**, HR erases one candidate at once (`recruitment.applicant.erase`), unless
  an offer to them is waiting or open.
- **What goes:** the application with its answers, notes, stage history, rejection
  email, interviews with their panels and scorecards, and offers; its files (a hire's CV
  stays on their HR record); the inbox notes about it; and the outbox's copies of the
  emails to the candidate. An anonymous count stays for the report. The audit log
  records that it was done, never what was erased.
"""

import calendar
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied
from app.files import service as files
from app.identity.schemas import Actor
from app.mail import service as mail
from app.modules.recruitment import common
from app.modules.recruitment.models import (
    Application,
    ApplicationCount,
    Interview,
    Job,
    Offer,
)
from app.notifications import service as notifications

ERASE = "recruitment.applicant.erase"
TEMPLATES = ("recruitment_rejection", "recruitment_interview", "recruitment_offer")
REASON = "Recruitment: candidate data deleted"


def _months_later(moment: datetime, months: int) -> datetime:
    index = moment.month - 1 + months
    year, month = moment.year + index // 12, index % 12 + 1
    return moment.replace(
        year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1])
    )


def _remove(db: Session, row: Application, why: str) -> None:
    booked = list(db.scalars(select(Interview).where(Interview.application_id == row.id)))
    interviews = [str(i.id) for i in booked]
    offers = list(db.scalars(select(Offer).where(Offer.application_id == row.id)))
    accepted = next((o.answered_at for o in offers if o.status == "accepted"), None)
    db.add(
        ApplicationCount(
            job_id=row.job_id,
            source=row.source,
            status=row.status,
            applied_at=row.created_at,
            interviewed=any(i.status != "cancelled" for i in booked),
            offered=any(o.status in ("sent", "accepted", "declined", "expired") for o in offers),
            hired_at=accepted,
            why=why,
        )
    )
    files.unlink_by_system(db, entity_type="application", entity_ids=[str(row.id)], reason=REASON)
    files.unlink_by_system(db, entity_type="interview", entity_ids=interviews, reason=REASON)
    notifications.forget(db, "application", [str(row.id)])
    notifications.forget(db, "interview", interviews)
    notifications.forget(db, "offer", [str(o.id) for o in offers])
    mail.forget(db, to=row.email, templates=TEMPLATES)
    db.delete(row)  # its answers, notes, history, emails, interviews and offers cascade
    db.flush()


def erase(db: Session, actor: Actor, application_id: uuid.UUID) -> None:
    """Erase a candidate on request."""
    if not common.can(db, actor, ERASE):
        raise PermissionDenied()
    row = db.scalars(
        select(Application).where(Application.id == application_id).with_for_update()
    ).first()
    if row is None:
        raise NotFound()
    if db.scalar(
        select(Offer.id).where(
            Offer.application_id == row.id, Offer.status.in_(("waiting", "sent"))
        )
    ):
        raise Conflict(
            "An offer to this candidate is waiting or open. Withdraw them first, or wait "
            "until it's answered or expires."
        )
    job_id = row.job_id
    _remove(db, row, "request")
    record_by(
        db,
        actor,
        "recruitment.applicant.erase",
        entity_type="job",
        entity_id=str(job_id),
    )


def clean_up_due(db: Session) -> int:
    """The nightly task: applications of jobs closed longer ago than the keeping period."""
    s = common.settings(db)
    now = clock.now()
    erased = 0
    closed = db.scalars(select(Job).where(Job.status == "closed", Job.closed_at.is_not(None))).all()
    for job in closed:
        assert job.closed_at is not None  # noqa: S101  (filtered above)
        short, long = (
            _months_later(job.closed_at, s.keep_months),
            _months_later(job.closed_at, s.keep_pool_months),
        )
        if short > now:
            continue
        rows = db.scalars(
            select(Application)
            .where(Application.job_id == job.id)
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            if row.talent_pool and long > now:
                continue
            if row.status == "active" and db.scalar(
                select(Offer.id).where(
                    Offer.application_id == row.id, Offer.status.in_(("waiting", "sent"))
                )
            ):
                continue  # never mid-offer
            _remove(db, row, "kept")
            erased += 1
    if erased:
        record_by(
            db,
            None,
            "recruitment.applicant.clean_up",
            entity_type="recruitment_settings",
            entity_id="1",
            changes={"deleted": erased},
        )
    return erased
