"""Offers and hiring (ADR 0040, 17e).

- **Drafting:** HR drafts an offer for an active candidate: the position (the job's, or a
  vacant one for a talent-pool job), start date, monthly gross salary, probation, the
  work email for their account, how many days it stays open, and extra terms.
- **Approving:** an HR Manager approves it in the inbox or on its page, never one they
  drafted, or sends it back with a note. Approving fixes the letter from the settings'
  template, moves the candidate to Offer, and emails them the letter (PDF) and a
  private link.
- **The candidate** reads it through the link and accepts or declines before it
  expires; HR can extend a sent or expired offer without another approval.
- **Accepting** moves the candidate to Hired and makes the employee through HR: the
  position from the start date, onboarding, and the CV on their record; the sign-in
  invite goes on the start date. When every opening is filled, HR is asked to close
  the job.
- **Declining** marks the candidate Withdrawn with the reason "Declined the offer".
"""

import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock, numbering
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.core.formatting import format_date, format_money
from app.identity.schemas import Actor
from app.mail import service as mail
from app.mail.transport import Attachment
from app.modules.hr import service as people
from app.modules.recruitment import common, pipeline
from app.modules.recruitment.models import Application, Job, JobRequisition, Offer
from app.modules.recruitment.pdf import offer_letter
from app.notifications import service as notifications
from app.org import service as org

DRAFT = "recruitment.offer.draft"
APPROVE = "recruitment.offer.approve"
OPEN = ("draft", "waiting", "returned", "sent")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STATUS_LABELS = {
    "draft": "Draft",
    "waiting": "Waiting for approval",
    "returned": "Sent back",
    "sent": "Sent",
    "accepted": "Accepted",
    "declined": "Declined",
    "expired": "Expired",
}
STATUS_TONES = {
    "draft": "neutral",
    "waiting": "warning",
    "returned": "warning",
    "sent": "info",
    "accepted": "success",
    "declined": "danger",
    "expired": "neutral",
}
DECLINED = "Declined the offer"


@dataclass(frozen=True, slots=True)
class OfferInput:
    position_id: str
    start_date: date | None
    salary: str
    probation_months: str
    work_email: str
    expiry_days: str
    terms: str


def _application(db: Session, actor: Actor, application_id: uuid.UUID) -> tuple[Application, Job]:
    if not (common.can(db, actor, DRAFT) or common.can(db, actor, APPROVE)):
        raise PermissionDenied()
    row = db.get(Application, application_id)
    job = db.get(Job, row.job_id) if row else None
    if row is None or job is None:
        raise NotFound()
    return row, job


def _current_email(db: Session, row: Application) -> str:
    """An internal candidate's work email now (17f): they keep their account."""
    if row.employee_id is None:
        return ""
    return people.work_emails(db, {row.employee_id}).get(row.employee_id, "")


def defaults(db: Session, actor: Actor, application_id: uuid.UUID) -> dict[str, str]:
    row, job = _application(db, actor, application_id)
    s = common.settings(db)
    req = db.get(JobRequisition, job.requisition_id) if job.requisition_id else None
    start = req.target_start if req and req.target_start else None
    return {
        "position_id": str(job.position_id or ""),
        "start_date": start.isoformat() if start else "",
        "salary": f"{job.salary_min:f}" if job.salary_min is not None else "",
        "probation_months": str(s.probation_months),
        "work_email": _current_email(db, row),
        "expiry_days": str(s.offer_expiry_days),
        "terms": "",
    }


def position_choices(db: Session, job: Job) -> list[tuple[uuid.UUID, str]]:
    """The job's position, or the vacant positions for a talent-pool job."""
    vacant = org.vacant_positions(db)
    return [
        (n.id, " — ".join(x for x in (n.title, n.department, n.branch) if x))
        for n in org.list_positions(db)
        if n.id == job.position_id or (job.position_id is None and n.id in vacant)
    ]


def _clean(db: Session, row: Application, job: Job, data: OfferInput) -> dict[str, object]:
    errors: dict[str, str] = {}
    position = common.uuid_or_none(data.position_id)
    if position is None or position not in {p for p, _ in position_choices(db, job)}:
        errors["position_id"] = "Choose the position."
    if data.start_date is None or data.start_date < clock.today():
        errors["start_date"] = "Choose a start date from today on."
    salary = common.parse_money(data.salary, "salary", errors, label="the monthly gross salary")
    if salary is None and "salary" not in errors:
        errors["salary"] = "Enter the monthly gross salary in naira."
    probation = common.parse_count(
        data.probation_months, "probation_months", errors, low=0, high=24
    )
    expiry = common.parse_count(data.expiry_days, "expiry_days", errors, low=1, high=90)
    email = data.work_email.strip().lower()
    if row.employee_id is not None:
        email = _current_email(db, row)  # they keep their account and email
    elif not EMAIL.match(email):
        errors["work_email"] = "Enter their work email, like name@yourcompany.ng."
    elif people.work_email_in_use(db, email):
        errors["work_email"] = "Someone already has this email."
    if len(data.terms) > 5000:
        errors["terms"] = "Keep the terms under 5,000 characters."
    if errors:
        raise ValidationFailed(field_errors=errors)
    return {
        "position_id": position,
        "start_date": data.start_date,
        "salary": salary or Decimal(0),
        "probation_months": probation,
        "work_email": email,
        "expiry_days": expiry,
        "terms": data.terms.strip(),
    }


def save(
    db: Session,
    actor: Actor,
    application_id: uuid.UUID,
    offer_id: uuid.UUID | None,
    data: OfferInput,
    *,
    submit: bool,
) -> uuid.UUID:
    """Save a draft, or send it for approval."""
    if not common.can(db, actor, DRAFT):
        raise PermissionDenied()
    row, job = _application(db, actor, application_id)
    if row.status != "active":
        raise Conflict("Only a candidate still in the running can get an offer.")
    if offer_id is None:
        if db.scalar(
            select(Offer.id).where(Offer.application_id == row.id, Offer.status.in_(OPEN))
        ):
            raise Conflict("This candidate already has an offer under way.")
        clean = _clean(db, row, job, data)
        offer = Offer(
            number=numbering.next_number(db, "offer"),
            application_id=row.id,
            drafted_by=actor.user_id,
            **clean,
        )
        db.add(offer)
    else:
        offer = _offer(db, offer_id, lock=True)
        if offer.application_id != row.id:
            raise NotFound()
        if offer.status not in ("draft", "returned"):
            raise Conflict("Only a draft or an offer sent back can be changed.")
        for key, value in _clean(db, row, job, data).items():
            setattr(offer, key, value)
    if submit:
        offer.status, offer.submitted_at = "waiting", clock.now()
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.offer." + ("submit" if submit else "save"),
        entity_type="offer",
        entity_id=str(offer.id),
    )
    if submit:
        _tell_approvers(db, offer, row, job, exclude=actor.user_id)
    return offer.id


def _offer(db: Session, offer_id: uuid.UUID, *, lock: bool = False) -> Offer:
    query = select(Offer).where(Offer.id == offer_id)
    offer = db.scalars(query.with_for_update() if lock else query).first()
    if offer is None:
        raise NotFound()
    return offer


def _may_decide(db: Session, actor: Actor, offer: Offer) -> bool:
    return (
        offer.status == "waiting"
        and offer.drafted_by != actor.user_id
        and common.can(db, actor, APPROVE)
    )


def _tell_approvers(
    db: Session, offer: Offer, row: Application, job: Job, *, exclude: uuid.UUID
) -> None:
    who = notifications.deciders(db, lambda a: _may_decide(db, a, offer), exclude=exclude)
    notifications.notify(
        db,
        who,
        "approval",
        f"Offer for {row.first_name} {row.last_name}",
        context=f"{offer.number} · {job.title}",
        link=f"/hr/recruitment/offers/{offer.id}",
        entity_type="offer",
        entity_id=str(offer.id),
    )


def render_letter(db: Session, offer: Offer, row: Application, job: Job) -> str:
    s = common.settings(db)
    expiry = clock.local_date(clock.now() + timedelta(days=offer.expiry_days))
    position = next(
        (label for p, label in position_choices(db, job) if p == offer.position_id), job.title
    )
    values = {
        "first_name": row.first_name,
        "last_name": row.last_name,
        "job": job.title,
        "position": position,
        "organisation": pipeline.organisation_name(db),
        "start_date": format_date(offer.start_date),
        "salary": format_money(offer.salary),
        "probation": f"{offer.probation_months} month{'s' if offer.probation_months != 1 else ''}",
        "expiry_date": format_date(expiry),
        "terms": offer.terms or "",
        "today": format_date(clock.today()),
    }
    text = s.offer_letter
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text.strip()


def preview(db: Session, actor: Actor, application_id: uuid.UUID, data: OfferInput) -> str:
    """The letter as the form stands, for the form's live preview. Nothing is checked or
    saved; what can't be read yet shows as a gap."""
    row, job = _application(db, actor, application_id)
    errors: dict[str, str] = {}
    draft = Offer(
        number="",
        application_id=row.id,
        position_id=common.uuid_or_none(data.position_id),
        start_date=data.start_date or clock.today(),
        salary=common.parse_money(data.salary, "salary", errors, label="salary") or Decimal(0),
        probation_months=common.parse_count(data.probation_months, "p", errors, low=0, high=24),
        work_email="",
        expiry_days=common.parse_count(data.expiry_days, "e", errors, low=1, high=90),
        terms=data.terms.strip()[:5000],
    )
    return render_letter(db, draft, row, job)


def decide(db: Session, actor: Actor, offer_id: uuid.UUID, *, approve: bool, note: str) -> None:
    if not common.can(db, actor, APPROVE):
        raise PermissionDenied()
    offer = _offer(db, offer_id, lock=True)
    if offer.status != "waiting":
        raise Conflict("This offer isn't waiting for approval.")
    if offer.drafted_by == actor.user_id:
        raise PermissionDenied("You can't approve an offer you drafted.")
    note = note.strip()
    if not approve and not note:
        raise ValidationFailed(field_errors={"note": "Say what needs changing."})
    row = db.get(Application, offer.application_id)
    job = db.get(Job, row.job_id) if row else None
    if row is None or job is None:
        raise NotFound()
    if approve and row.status != "active":
        raise Conflict("The candidate is no longer in the running.")
    offer.decided_by, offer.decided_at, offer.decision_note = (
        actor.user_id,
        clock.now(),
        note or None,
    )
    if approve:
        offer.letter = render_letter(db, offer, row, job)
        offer.status, offer.sent_at = "sent", clock.now()
        offer.expires_at = clock.now() + timedelta(days=offer.expiry_days)
        if row.stage != "offer":
            pipeline.record_move(db, row, "offer", "active", reason=None, by=actor.user_id)
        _email(db, offer, row, job, kind="sent")
    else:
        offer.status = "returned"
        notifications.notify(
            db,
            [offer.drafted_by],
            "decision",
            f"Offer {offer.number} was sent back",
            context=note,
            link=f"/hr/recruitment/offers/{offer.id}",
            entity_type="offer",
            entity_id=str(offer.id),
        )
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.offer." + ("approve" if approve else "return"),
        entity_type="offer",
        entity_id=str(offer.id),
    )


def extend(db: Session, actor: Actor, offer_id: uuid.UUID, days: str) -> None:
    """Give the candidate more time; no new approval as nothing else changes."""
    if not common.can(db, actor, DRAFT):
        raise PermissionDenied()
    offer = _offer(db, offer_id, lock=True)
    if offer.status not in ("sent", "expired"):
        raise Conflict("Only a sent or expired offer can be extended.")
    errors: dict[str, str] = {}
    count = common.parse_count(days, "days", errors, low=1, high=90)
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = db.get(Application, offer.application_id)
    job = db.get(Job, row.job_id) if row else None
    if row is None or job is None or row.status != "active":
        raise Conflict("The candidate is no longer in the running.")
    offer.status, offer.expires_at = "sent", clock.now() + timedelta(days=count)
    db.flush()
    record_by(db, actor, "recruitment.offer.extend", entity_type="offer", entity_id=str(offer.id))
    _email(db, offer, row, job, kind="extended")


def expire_due(db: Session) -> int:
    rows = list(
        db.scalars(
            select(Offer)
            .where(Offer.status == "sent", Offer.expires_at < clock.now())
            .with_for_update(skip_locked=True)
        )
    )
    for offer in rows:
        offer.status = "expired"
        notifications.notify(
            db,
            [offer.drafted_by],
            "decision",
            f"Offer {offer.number} expired unanswered",
            context="You can extend it or draft a new one.",
            link=f"/hr/recruitment/offers/{offer.id}",
            entity_type="offer",
            entity_id=str(offer.id),
        )
    db.flush()
    return len(rows)


# ------------------------------------------------------------------ emails and the PDF


def pdf_bytes(db: Session, offer: Offer, *, letter: str | None = None) -> bytes:
    """The letter as a PDF: the fixed one, or `letter` (a preview before approval)."""
    dated = (
        format_date(clock.local_date(offer.sent_at))
        if offer.sent_at
        else format_date(clock.today())
    )
    return offer_letter(
        organisation=pipeline.organisation_name(db),
        number=offer.number,
        dated=dated,
        letter=letter if letter is not None else offer.letter,
    )


def _email(db: Session, offer: Offer, row: Application, job: Job, *, kind: str) -> None:
    link = f"{get_settings().base_url.rstrip('/')}/careers/offer/{offer_token(offer.id)}"
    expires = format_date(clock.local_date(offer.expires_at)) if offer.expires_at else ""
    mail.queue(
        db,
        to=row.email,
        template="recruitment_offer",
        context={
            "email_subject": (
                f"Your offer for {job.title} at {pipeline.organisation_name(db)}"
                if kind == "sent"
                else f"More time to answer your offer for {job.title}"
            ),
            "kind": kind,
            "name": row.first_name,
            "job": job.title,
            "organisation": pipeline.organisation_name(db),
            "expires": expires,
            "link": link,
        },
        attachment=Attachment(f"offer-{offer.number}.pdf", "application/pdf", pdf_bytes(db, offer)),
    )


# ------------------------------------------------------------------ the candidate's link


def _signature(offer_id: uuid.UUID) -> str:
    key = get_settings().secret_key.get_secret_value().encode()
    return hmac.new(key, b"recruitment.offer:" + offer_id.bytes, hashlib.sha256).hexdigest()[:32]


def offer_token(offer_id: uuid.UUID) -> str:
    return f"{offer_id.hex}.{_signature(offer_id)}"


def _from_token(db: Session, token: str, *, lock: bool = False) -> Offer:
    head, _, sig = token.partition(".")
    try:
        offer_id = uuid.UUID(hex=head)
    except ValueError:
        raise NotFound() from None
    if not hmac.compare_digest(sig, _signature(offer_id)):
        raise NotFound()
    offer = _offer(db, offer_id, lock=lock)
    if offer.status in ("draft", "waiting", "returned"):
        raise NotFound()  # not sent yet
    return offer


@dataclass(frozen=True, slots=True)
class ForCandidate:
    offer: Offer
    job_title: str
    first_name: str
    expires: str
    open: bool
    internal: bool  # an employee moving (17f): no new account


def for_candidate(db: Session, token: str) -> ForCandidate:
    offer = _from_token(db, token)
    if offer.status == "sent" and offer.expires_at and offer.expires_at < clock.now():
        offer.status = "expired"
        db.flush()
    row = db.get(Application, offer.application_id)
    job = db.get(Job, row.job_id) if row else None
    expires = format_date(clock.local_date(offer.expires_at)) if offer.expires_at else ""
    return ForCandidate(
        offer,
        job.title if job else "",
        row.first_name if row else "",
        expires,
        # Not if HR has since rejected them or marked them withdrawn.
        offer.status == "sent" and row is not None and row.status == "active",
        row is not None and row.employee_id is not None,
    )


def answer(db: Session, token: str, *, accept: bool, note: str) -> ForCandidate:
    offer = _from_token(db, token, lock=True)
    view = for_candidate(db, token)
    if not view.open:
        return view
    row = db.get(Application, offer.application_id)
    job = db.get(Job, row.job_id) if row else None
    if row is None or job is None:
        raise NotFound()
    offer.answered_at, offer.answer_note = clock.now(), note.strip()[:1000] or None
    tell = {offer.drafted_by}
    if job.hiring_manager_id is not None:
        manager = people.accounts_of(db, {job.hiring_manager_id}).get(job.hiring_manager_id)
        if manager is not None:
            tell.add(manager)
    name = f"{row.first_name} {row.last_name}"
    if accept:
        offer.status = "accepted"
        pipeline.record_move(db, row, "hired", "hired", reason=None, by=None)
        if row.employee_id is not None:  # an employee moving (17f)
            problems = people.move_internal_hire(
                db,
                row.employee_id,
                position_id=offer.position_id,
                start_date=offer.start_date,
                reference=offer.number,
            )
            problems.append(
                f"Apply the new pay ({format_money(offer.salary)} a month) and probation "
                f"from {format_date(offer.start_date)} in HR and payroll."
            )
            offer.employee_id, offer.hire_problems = row.employee_id, problems
            offer.invited_at = clock.now()  # they already sign in
        else:
            result = people.hire_from_recruitment(
                db,
                people.HireInput(
                    first_name=row.first_name,
                    last_name=row.last_name,
                    work_email=offer.work_email,
                    personal_email=row.email,
                    phone=row.phone,
                    position_id=offer.position_id,
                    start_date=offer.start_date,
                    probation_months=offer.probation_months,
                    cv_file_id=row.cv_file_id,
                    reference=offer.number,
                ),
            )
            offer.employee_id, offer.hire_problems = result.employee_id, result.problems
        notifications.notify(
            db,
            list(tell),
            "decision",
            f"{name} accepted the offer for {job.title}",
            context=f"Starts {format_date(offer.start_date)}"
            + (
                f" · Needs attention: {'; '.join(offer.hire_problems)}"
                if offer.hire_problems
                else ""
            ),
            link=f"/hr/recruitment/offers/{offer.id}",
            entity_type="offer",
            entity_id=str(offer.id),
        )
        _maybe_filled(db, job, offer)
    else:
        offer.status = "declined"
        pipeline.record_move(db, row, row.stage, "withdrawn", reason=DECLINED, by=None)
        row.withdrawn_note = offer.answer_note
        notifications.notify(
            db,
            list(tell),
            "decision",
            f"{name} declined the offer for {job.title}",
            context=offer.answer_note or "No reason given.",
            link=f"/hr/recruitment/offers/{offer.id}",
            entity_type="offer",
            entity_id=str(offer.id),
        )
    db.flush()
    record_by(
        db,
        None,
        "recruitment.offer." + ("accept" if accept else "decline"),
        entity_type="offer",
        entity_id=str(offer.id),
    )
    return for_candidate(db, token)


def _maybe_filled(db: Session, job: Job, offer: Offer) -> None:
    hired = db.scalar(
        select(func.count())
        .select_from(Application)
        .where(Application.job_id == job.id, Application.status == "hired")
    )
    if job.status == "published" and (hired or 0) >= job.openings:
        notifications.notify(
            db,
            [offer.drafted_by],
            "approval",
            f"Every opening for {job.title} is filled",
            context="Close the job so it comes off the careers page.",
            link=f"/hr/recruitment/jobs/{job.id}",
            entity_type="job",
            entity_id=str(job.id),
        )


def invite_due(db: Session) -> int:
    """Send accepted hires their sign-in invite on their start date (the daily task). If
    it can't go (mail isn't set up, say), the offer shows why and it's tried again the
    next day."""
    rows = list(
        db.scalars(
            select(Offer)
            .where(
                Offer.status == "accepted",
                Offer.employee_id.is_not(None),
                Offer.invited_at.is_(None),
                Offer.start_date <= clock.today(),
            )
            .with_for_update(skip_locked=True)
        )
    )
    sent = 0
    for offer in rows:
        assert offer.employee_id is not None  # noqa: S101  (filtered above)
        try:
            with db.begin_nested():
                people.invite_hire(db, offer.employee_id)
        except (Conflict, ValidationFailed) as exc:
            problem = f"Invite not sent: {exc.message}"
            if problem not in offer.hire_problems:
                offer.hire_problems = [*offer.hire_problems, problem]
            continue
        offer.invited_at = clock.now()
        offer.hire_problems = [p for p in offer.hire_problems if not p.startswith("Invite ")]
        sent += 1
    db.flush()
    return sent


# ------------------------------------------------------------------ reading


@dataclass(frozen=True, slots=True)
class View:
    offer: Offer
    app: Application
    job: Job
    position: str
    drafted_by: str
    decided_by: str | None
    can_edit: bool
    can_decide: bool
    own_waiting: bool
    can_extend: bool
    letter: str  # the fixed letter once sent; a preview before


def get(db: Session, actor: Actor, offer_id: uuid.UUID) -> View:
    offer = _offer(db, offer_id)
    row, job = _application(db, actor, offer.application_id)
    if offer.status == "sent" and offer.expires_at and offer.expires_at < clock.now():
        offer.status = "expired"
        db.flush()
    names = common.user_names(db, {offer.drafted_by, offer.decided_by})
    position = next(
        (label for p, label in position_choices(db, job) if p == offer.position_id),
        "—" if offer.position_id is None else job.title,
    )
    return View(
        offer=offer,
        app=row,
        job=job,
        position=position,
        drafted_by=names.get(offer.drafted_by, "—"),
        decided_by=names.get(offer.decided_by) if offer.decided_by else None,
        can_edit=offer.status in ("draft", "returned") and common.can(db, actor, DRAFT),
        can_decide=_may_decide(db, actor, offer),
        own_waiting=offer.status == "waiting" and offer.drafted_by == actor.user_id,
        can_extend=offer.status in ("sent", "expired") and common.can(db, actor, DRAFT),
        letter=offer.letter or render_letter(db, offer, row, job),
    )


def for_application(db: Session, application_id: uuid.UUID) -> list[Offer]:
    return list(
        db.scalars(
            select(Offer).where(Offer.application_id == application_id).order_by(Offer.created_at)
        )
    )


def waiting(db: Session, actor: Actor) -> list[Offer]:
    """Offers this person may decide now (for the inbox)."""
    if not common.can(db, actor, APPROVE):
        return []
    return list(
        db.scalars(
            select(Offer)
            .where(Offer.status == "waiting", Offer.drafted_by != actor.user_id)
            .order_by(Offer.submitted_at)
        )
    )


def form_values(offer: Offer) -> dict[str, str]:
    return {
        "position_id": str(offer.position_id or ""),
        "start_date": offer.start_date.isoformat(),
        "salary": f"{offer.salary:f}",
        "probation_months": str(offer.probation_months),
        "work_email": offer.work_email,
        "expiry_days": str(offer.expiry_days),
        "terms": offer.terms,
    }
