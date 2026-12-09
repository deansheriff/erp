"""Interviews and scorecards (ADR 0040, 17d).

- **Booking:** HR or the job's hiring manager books an interview for an active
  application: when, how long, in person, by video or by phone, where or the link, a
  panel of employees and a message. The panel and the candidate get an email with a
  calendar file; changing or cancelling sends an update.
- **The candidate** sees the interview through a private link and can say they can't
  make it; HR and the hiring manager are told.
- **Reminders** go the day before at 08:00 Lagos time (to confirm) to the panel and the
  candidate.
- **The panel** sees only the candidates they interview: the CV and cover letter (linked
  to the interview), the answers that aren't HR-only, and the interview. Each fills in a
  scorecard: every criterion 1 to 5 with a comment, a recommendation and notes. They see
  the others' scorecards once they've submitted their own; HR and the hiring manager see
  them all. A scorecard can be changed until the candidate moves on.
"""

import hashlib
import hmac
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.authz.engine import Resource
from app.core import clock
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files import service as files
from app.identity.schemas import Actor
from app.mail import service as mail
from app.mail.transport import Attachment
from app.modules.hr import service as people
from app.modules.recruitment import common, pipeline
from app.modules.recruitment.models import (
    INTERVIEW_MODES,
    RECOMMENDATIONS,
    Application,
    ApplicationAnswer,
    Interview,
    InterviewPanelist,
    Job,
    Scorecard,
)
from app.notifications import service as notifications

MANAGE = "recruitment.interview.manage"
SCORE = "recruitment.scorecard.submit"
LENGTHS = (30, 45, 60, 90)
MODE_LABELS = {"in_person": "In person", "video": "Video call", "phone": "Phone"}
RECOMMENDATION_LABELS = {
    "strong_no": "Strong no",
    "no": "No",
    "yes": "Yes",
    "strong_yes": "Strong yes",
}
RECOMMENDATION_TONES = {
    "strong_no": "danger",
    "no": "danger",
    "yes": "success",
    "strong_yes": "success",
}
MAX_PANEL = 8


def _zone() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def _job_resource(job: Job) -> Resource:
    return Resource(owner_employee_id=job.hiring_manager_id)


def can_manage(db: Session, actor: Actor, job: Job) -> bool:
    return bool(engine.check(db, actor.user_id, MANAGE, _job_resource(job)))


def _application(db: Session, actor: Actor, application_id: uuid.UUID) -> tuple[Application, Job]:
    row = db.get(Application, application_id)
    job = db.get(Job, row.job_id) if row else None
    if row is None or job is None or not pipeline.can(db, actor, pipeline.READ, job):
        raise NotFound()
    return row, job


# ------------------------------------------------------------------ booking


@dataclass(frozen=True, slots=True)
class InterviewInput:
    day: str  # YYYY-MM-DD
    time: str  # HH:MM
    minutes: str
    mode: str
    place: str
    video_link: str
    panel: list[str]  # employee ids
    message: str


def _clean(db: Session, data: InterviewInput) -> dict[str, Any]:
    errors: dict[str, str] = {}
    starts_at = None
    try:
        local = datetime.fromisoformat(f"{data.day}T{data.time}")
        starts_at = local.replace(tzinfo=_zone())
    except ValueError:
        errors["day"] = "Choose the date and start time."
    if starts_at is not None and starts_at <= clock.now():
        errors["day"] = "Choose a time in the future."
    minutes = int(data.minutes) if data.minutes.isdigit() else 0
    if minutes not in LENGTHS:
        errors["minutes"] = "Choose how long it lasts."
    if data.mode not in INTERVIEW_MODES:
        errors["mode"] = "Choose how it happens."
    place, link = data.place.strip()[:200], data.video_link.strip()[:500]
    if data.mode == "in_person" and not place:
        errors["place"] = "Say where."
    if data.mode == "video" and not link.startswith("https://"):
        errors["video_link"] = "Paste the video call's link (starting https://)."
    allowed = {i for i, _, _ in people.assignable_people(db)}
    panel = list(dict.fromkeys(p for raw in data.panel if (p := common.uuid_or_none(raw))))
    if not panel or any(p not in allowed for p in panel):
        errors["panel"] = "Choose who's on the panel."
    elif len(panel) > MAX_PANEL:
        errors["panel"] = f"A panel has at most {MAX_PANEL} people."
    if len(data.message) > 2000:
        errors["message"] = "Keep the message under 2,000 characters."
    if errors:
        raise ValidationFailed(field_errors=errors)
    return {
        "starts_at": starts_at,
        "minutes": minutes,
        "mode": data.mode,
        "place": place if data.mode == "in_person" else "",
        "video_link": link if data.mode == "video" else "",
        "message": data.message.strip(),
        "panel": panel,
    }


def _link_documents(db: Session, actor: Actor, row: Application, interview: Interview) -> None:
    """Let the panel open the CV and cover letter through the interview."""
    for purpose in ("recruitment_cv", "recruitment_cover"):
        current = files.current_file(db, purpose_key=purpose, entity_id=str(row.id))
        if current is not None:
            files.link_existing(
                db,
                actor,
                file_id=current.id,
                purpose_key="recruitment_interview_doc",
                entity_id=str(interview.id),
            )


def book(db: Session, actor: Actor, application_id: uuid.UUID, data: InterviewInput) -> uuid.UUID:
    row, job = _application(db, actor, application_id)
    if not can_manage(db, actor, job):
        raise PermissionDenied()
    if row.status != "active":
        raise Conflict("Only a candidate still in the running can be interviewed.")
    values = _clean(db, data)
    panel = values.pop("panel")
    interview = Interview(application_id=row.id, booked_by=actor.user_id, **values)
    db.add(interview)
    db.flush()
    for employee_id in panel:
        db.add(InterviewPanelist(interview_id=interview.id, employee_id=employee_id))
    db.flush()
    _link_documents(db, actor, row, interview)
    record_by(
        db, actor, "recruitment.interview.book", entity_type="application", entity_id=str(row.id)
    )
    _send(db, interview, row, job, kind="booked")
    _tell_panel(db, interview, row, job, panel)
    return interview.id


def reschedule(db: Session, actor: Actor, interview_id: uuid.UUID, data: InterviewInput) -> None:
    interview, row, job = _interview(db, actor, interview_id)
    if not can_manage(db, actor, job):
        raise PermissionDenied()
    if interview.status != "booked":
        raise Conflict("This interview was cancelled.")
    values = _clean(db, data)
    panel = values.pop("panel")
    for key, value in values.items():
        setattr(interview, key, value)
    interview.sequence += 1
    interview.reminded_at = interview.cant_make_it_at = None
    interview.cant_make_it_note = None
    current = set(_panel_ids(db, interview.id))
    for employee_id in current - set(panel):
        seat = db.scalars(
            select(InterviewPanelist).where(
                InterviewPanelist.interview_id == interview.id,
                InterviewPanelist.employee_id == employee_id,
            )
        ).one()
        db.delete(seat)
    added = [p for p in panel if p not in current]
    for employee_id in added:
        db.add(InterviewPanelist(interview_id=interview.id, employee_id=employee_id))
    db.flush()
    record_by(
        db, actor, "recruitment.interview.change", entity_type="application", entity_id=str(row.id)
    )
    _send(db, interview, row, job, kind="updated", removed=current - set(panel))
    _tell_panel(db, interview, row, job, added)


def cancel(db: Session, actor: Actor, interview_id: uuid.UUID) -> None:
    interview, row, job = _interview(db, actor, interview_id)
    if not can_manage(db, actor, job):
        raise PermissionDenied()
    if interview.status != "booked":
        raise Conflict("This interview was already cancelled.")
    interview.status, interview.cancelled_at = "cancelled", clock.now()
    interview.sequence += 1
    db.flush()
    record_by(
        db, actor, "recruitment.interview.cancel", entity_type="application", entity_id=str(row.id)
    )
    _send(db, interview, row, job, kind="cancelled")


def _panel_ids(db: Session, interview_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(InterviewPanelist.employee_id).where(
                InterviewPanelist.interview_id == interview_id
            )
        )
    )


def _interview(
    db: Session, actor: Actor, interview_id: uuid.UUID
) -> tuple[Interview, Application, Job]:
    interview = db.get(Interview, interview_id)
    if interview is None:
        raise NotFound()
    row = db.get(Application, interview.application_id)
    job = db.get(Job, row.job_id) if row else None
    if row is None or job is None:
        raise NotFound()
    me = common.me(db, actor)
    on_panel = me is not None and me in _panel_ids(db, interview.id)
    if not (on_panel or pipeline.can(db, actor, pipeline.READ, job)):
        raise NotFound()
    return interview, row, job


# ------------------------------------------------------------------ calendar files and emails


def _ics_time(moment: datetime) -> str:
    return moment.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def calendar_file(interview: Interview, *, title: str, organisation: str) -> bytes:
    """An iCalendar event (RFC 5545). PUBLISH, so calendars add or update it without
    asking for a reply; a cancelled interview keeps its UID with STATUS:CANCELLED."""
    where = interview.place or interview.video_link or MODE_LABELS[interview.mode]
    description = organisation + (f"\n{interview.message}" if interview.message else "")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Kxmeleon//Recruitment//EN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{interview.id}@kxmeleon",
        f"SEQUENCE:{interview.sequence}",
        f"DTSTAMP:{_ics_time(clock.now())}",
        f"DTSTART:{_ics_time(interview.starts_at)}",
        f"DTEND:{_ics_time(interview.starts_at + timedelta(minutes=interview.minutes))}",
        f"SUMMARY:{_escape(title)}",
        f"LOCATION:{_escape(where)}",
        f"DESCRIPTION:{_escape(description)}",
        f"STATUS:{'CANCELLED' if interview.status == 'cancelled' else 'CONFIRMED'}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _when(interview: Interview) -> str:
    start = interview.starts_at.astimezone(_zone())
    end = start + timedelta(minutes=interview.minutes)
    return f"{start:%A} {start.day} {start:%B %Y}, {start:%H:%M}–{end:%H:%M} (Lagos time)"  # noqa: RUF001


def _send(
    db: Session,
    interview: Interview,
    row: Application,
    job: Job,
    *,
    kind: str,
    removed: set[uuid.UUID] | None = None,
) -> None:
    """Email the candidate and the panel, each with the calendar file."""
    organisation = pipeline.organisation_name(db)
    names = common.employee_names(db, set(_panel_ids(db, interview.id)))
    base = {
        "kind": kind,
        "job": job.title,
        "organisation": organisation,
        "when": _when(interview),
        "mode": MODE_LABELS[interview.mode],
        "place": interview.place,
        "video_link": interview.video_link,
        "message": interview.message,
        "panel": ", ".join(sorted(names.values())),
    }
    subjects = {
        "booked": f"Interview: {row.first_name} {row.last_name} for {job.title}",
        "updated": f"Interview changed: {row.first_name} {row.last_name} for {job.title}",
        "cancelled": f"Interview cancelled: {row.first_name} {row.last_name} for {job.title}",
        "reminder": f"Tomorrow: interview with {row.first_name} {row.last_name}",
    }
    candidate_subjects = {
        "booked": f"Your interview for {job.title} at {organisation}",
        "updated": f"Your interview for {job.title} has changed",
        "cancelled": f"Your interview for {job.title} is cancelled",
        "reminder": f"Reminder: your interview for {job.title} tomorrow",
    }
    ics = Attachment(
        "interview.ics",
        "text/calendar",
        calendar_file(interview, title=f"Interview for {job.title}", organisation=organisation),
    )
    link = (
        f"{get_settings().base_url.rstrip('/')}/careers/interview/{interview_token(interview.id)}"
    )
    mail.queue(
        db,
        to=row.email,
        template="recruitment_interview",
        context={
            **base,
            "email_subject": candidate_subjects[kind],
            "name": row.first_name,
            "for_candidate": True,
            "link": link,
        },
        attachment=ics,
    )
    panel_ics = Attachment(
        "interview.ics",
        "text/calendar",
        calendar_file(
            interview,
            title=f"Interview: {row.first_name} {row.last_name} ({job.title})",
            organisation=organisation,
        ),
    )
    staff_link = f"{get_settings().base_url.rstrip('/')}/hr/recruitment/interviews/{interview.id}"
    emails = _work_emails(db, set(_panel_ids(db, interview.id)) | (removed or set()))
    for employee_id, (name, email) in emails.items():
        cancelled_for_them = removed is not None and employee_id in removed
        mail.queue(
            db,
            to=email,
            template="recruitment_interview",
            context={
                **base,
                "kind": "cancelled" if cancelled_for_them else kind,
                "email_subject": subjects["cancelled" if cancelled_for_them else kind],
                "name": name.split(" ")[0],
                "for_candidate": False,
                "link": staff_link,
            },
            attachment=panel_ics,
        )


def _work_emails(db: Session, employee_ids: set[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str]]:
    names = common.employee_names(db, set(employee_ids))
    emails = people.work_emails(db, employee_ids)
    return {e: (names.get(e, ""), emails[e]) for e in employee_ids if emails.get(e)}


def _tell_panel(
    db: Session, interview: Interview, row: Application, job: Job, employee_ids: list[uuid.UUID]
) -> None:
    accounts = people.accounts_of(db, set(employee_ids))
    notifications.notify(
        db,
        list(accounts.values()),
        "approval",
        f"You're interviewing {row.first_name} {row.last_name}",
        context=f"{job.title} · {_when(interview)}",
        link=f"/hr/recruitment/interviews/{interview.id}",
        entity_type="interview",
        entity_id=str(interview.id),
    )


def remind_due(db: Session) -> int:
    """The day-before reminders: interviews starting tomorrow (Lagos time)."""
    tomorrow = clock.today() + timedelta(days=1)
    start = datetime.combine(tomorrow, datetime.min.time(), tzinfo=_zone())
    rows = list(
        db.scalars(
            select(Interview)
            .where(
                Interview.status == "booked",
                Interview.reminded_at.is_(None),
                Interview.starts_at >= start,
                Interview.starts_at < start + timedelta(days=1),
            )
            .with_for_update(skip_locked=True)
        )
    )
    sent = 0
    for interview in rows:
        row = db.get(Application, interview.application_id)
        job = db.get(Job, row.job_id) if row else None
        if row is None or job is None or row.status != "active":
            continue
        _send(db, interview, row, job, kind="reminder")
        interview.reminded_at = clock.now()
        sent += 1
    db.flush()
    return sent


# ------------------------------------------------------------------ the candidate's link


def _signature(interview_id: uuid.UUID) -> str:
    key = get_settings().secret_key.get_secret_value().encode()
    return hmac.new(
        key, b"recruitment.interview:" + interview_id.bytes, hashlib.sha256
    ).hexdigest()[:32]


def interview_token(interview_id: uuid.UUID) -> str:
    return f"{interview_id.hex}.{_signature(interview_id)}"


def _from_token(db: Session, token: str) -> Interview:
    head, _, sig = token.partition(".")
    try:
        interview_id = uuid.UUID(hex=head)
    except ValueError:
        raise NotFound() from None
    if not hmac.compare_digest(sig, _signature(interview_id)):
        raise NotFound()
    interview = db.get(Interview, interview_id)
    if interview is None:
        raise NotFound()
    return interview


@dataclass(frozen=True, slots=True)
class ForCandidate:
    interview: Interview
    job_title: str
    when: str
    panel: str


def for_candidate(db: Session, token: str) -> ForCandidate:
    interview = _from_token(db, token)
    row = db.get(Application, interview.application_id)
    job = db.get(Job, row.job_id) if row else None
    names = common.employee_names(db, set(_panel_ids(db, interview.id)))
    return ForCandidate(
        interview, job.title if job else "", _when(interview), " and ".join(sorted(names.values()))
    )


def cant_make_it(db: Session, token: str, note: str) -> ForCandidate:
    """The candidate says they can't come: HR (whoever booked it) and the hiring manager
    are told, to rebook."""
    interview = _from_token(db, token)
    if interview.status == "booked" and interview.cant_make_it_at is None:
        interview.cant_make_it_at = clock.now()
        interview.cant_make_it_note = note.strip()[:1000] or None
        row = db.get(Application, interview.application_id)
        job = db.get(Job, row.job_id) if row else None
        if row is not None and job is not None:
            who = {interview.booked_by}
            if job.hiring_manager_id is not None:
                manager = people.accounts_of(db, {job.hiring_manager_id}).get(job.hiring_manager_id)
                if manager is not None:
                    who.add(manager)
            notifications.notify(
                db,
                list(who),
                "approval",
                f"{row.first_name} {row.last_name} can't make their interview",
                context=f"{job.title} · {_when(interview)}"
                + (f" · “{interview.cant_make_it_note}”" if interview.cant_make_it_note else ""),
                link=f"/hr/recruitment/interviews/{interview.id}",
                entity_type="interview",
                entity_id=str(interview.id),
            )
        db.flush()
        record_by(
            db,
            None,
            "recruitment.interview.cant_make_it",
            entity_type="interview",
            entity_id=str(interview.id),
        )
    return for_candidate(db, token)


# ------------------------------------------------------------------ the interview page, scorecards


@dataclass(frozen=True, slots=True)
class CardView:
    card: Scorecard
    name: str


@dataclass(frozen=True, slots=True)
class PanelSeat:
    employee_id: uuid.UUID
    name: str
    submitted: bool


@dataclass(frozen=True, slots=True)
class InterviewView:
    interview: Interview
    app: Application
    job: Job
    when: str
    panel: list[PanelSeat]
    answers: list[ApplicationAnswer]
    documents: list[pipeline.FileLink]
    criteria: list[str]
    mine: Scorecard | None
    on_panel: bool
    can_score: bool
    sees_all: bool  # HR or the hiring manager, or a panel member who has submitted
    can_manage: bool
    cards: list[CardView] = field(default_factory=list)
    averages: list[tuple[str, float]] = field(default_factory=list)
    tally: dict[str, int] = field(default_factory=dict)


def _criteria(db: Session, job: Job) -> list[str]:
    return list(job.criteria) or list(common.settings(db).scorecard_criteria)


def _open(row: Application) -> bool:
    return row.status == "active" and row.stage not in ("offer", "hired")


def view(db: Session, actor: Actor, interview_id: uuid.UUID) -> InterviewView:
    interview, row, job = _interview(db, actor, interview_id)
    me = common.me(db, actor)
    panel_ids = _panel_ids(db, interview.id)
    on_panel = me is not None and me in panel_ids
    reader = pipeline.can(db, actor, pipeline.READ, job)
    cards = list(db.scalars(select(Scorecard).where(Scorecard.interview_id == interview.id)))
    mine = next((c for c in cards if c.employee_id == me), None)
    sees_all = reader or mine is not None
    wanted: set[uuid.UUID | None] = set(panel_ids)
    wanted.update(c.employee_id for c in cards)
    names = common.employee_names(db, wanted)
    submitted = {c.employee_id for c in cards}
    answers = [
        a
        for a in pipeline.answers_of(db, row.id)
        if not a.hr_only or bool(engine.check(db, actor.user_id, pipeline.SALARY))
    ]
    documents = [
        pipeline.FileLink(f.id, f.original_filename, f.size_bytes)
        for purpose in ("recruitment_cv", "recruitment_cover")
        if (f := files.current_file(db, purpose_key=purpose, entity_id=str(row.id))) is not None
    ]
    criteria = _criteria(db, job)
    shown = cards if sees_all else []
    averages = []
    for criterion in criteria:
        scores = [r["score"] for c in shown for r in c.ratings if r.get("criterion") == criterion]
        if scores:
            averages.append((criterion, round(sum(scores) / len(scores), 1)))
    tally = {k: sum(1 for c in shown if c.recommendation == k) for k in RECOMMENDATIONS}
    can_score = (
        on_panel
        and interview.status == "booked"
        and _open(row)
        and (mine is None or mine.stage == row.stage)
    )
    return InterviewView(
        interview=interview,
        app=row,
        job=job,
        when=_when(interview),
        panel=[PanelSeat(e, names.get(e, "—"), e in submitted) for e in panel_ids],
        answers=answers,
        documents=documents,
        criteria=criteria,
        mine=mine,
        on_panel=on_panel,
        can_score=can_score,
        sees_all=sees_all,
        can_manage=can_manage(db, actor, job),
        cards=[CardView(c, names.get(c.employee_id, "—")) for c in shown],
        averages=averages,
        tally=tally,
    )


@dataclass(frozen=True, slots=True)
class ScorecardInput:
    scores: dict[str, str]  # criterion: "1".."5"
    comments: dict[str, str]
    recommendation: str
    notes: str


def submit(db: Session, actor: Actor, interview_id: uuid.UUID, data: ScorecardInput) -> None:
    v = view(db, actor, interview_id)
    if not v.on_panel:
        raise PermissionDenied()
    if not v.can_score:
        raise Conflict("This scorecard is locked: the candidate has moved on.")
    errors: dict[str, str] = {}
    ratings = []
    for i, criterion in enumerate(v.criteria):
        raw = data.scores.get(criterion, "")
        if raw not in ("1", "2", "3", "4", "5"):
            errors[f"score_{i}"] = "Rate this from 1 to 5."
            continue
        ratings.append(
            {
                "criterion": criterion,
                "score": int(raw),
                "comment": data.comments.get(criterion, "").strip()[:500],
            }
        )
    if data.recommendation not in RECOMMENDATIONS:
        errors["recommendation"] = "Choose your recommendation."
    if errors:
        raise ValidationFailed(field_errors=errors)
    me = common.me(db, actor)
    assert me is not None  # noqa: S101  (on the panel, so an employee)
    card = v.mine
    if card is None:
        card = Scorecard(
            interview_id=v.interview.id, employee_id=me, stage=v.app.stage, recommendation=""
        )
        db.add(card)
    card.ratings, card.recommendation = ratings, data.recommendation
    card.notes, card.updated_at = data.notes.strip()[:2000], clock.now()
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.scorecard." + ("update" if v.mine else "submit"),
        entity_type="interview",
        entity_id=str(v.interview.id),
    )


# ------------------------------------------------------------------ lists


@dataclass(frozen=True, slots=True)
class Upcoming:
    interview: Interview
    candidate: str
    job_title: str
    when: str


def mine_upcoming(db: Session, actor: Actor) -> list[Upcoming]:
    """Interviews this person is on the panel for, from today on (for /me)."""
    me = common.me(db, actor)
    if me is None:
        return []
    start = datetime.combine(clock.today(), datetime.min.time(), tzinfo=_zone())
    rows = db.execute(
        select(Interview, Application.first_name, Application.last_name, Job.title)
        .join(InterviewPanelist, InterviewPanelist.interview_id == Interview.id)
        .join(Application, Application.id == Interview.application_id)
        .join(Job, Job.id == Application.job_id)
        .where(
            InterviewPanelist.employee_id == me,
            Interview.status == "booked",
            Interview.starts_at >= start,
        )
        .order_by(Interview.starts_at)
        .limit(20)
    ).all()
    return [Upcoming(i, f"{f} {last}", t, _when(i)) for i, f, last, t in rows]


@dataclass(frozen=True, slots=True)
class ForApplication:
    interview: Interview
    when: str
    panel: str
    submitted: int
    seats: int


def for_application(db: Session, actor: Actor, application_id: uuid.UUID) -> list[ForApplication]:
    row, _ = _application(db, actor, application_id)
    out = []
    for interview in db.scalars(
        select(Interview).where(Interview.application_id == row.id).order_by(Interview.starts_at)
    ):
        ids = _panel_ids(db, interview.id)
        names = common.employee_names(db, set(ids))
        cards = db.scalars(
            select(Scorecard.employee_id).where(Scorecard.interview_id == interview.id)
        ).all()
        out.append(
            ForApplication(
                interview, _when(interview), ", ".join(sorted(names.values())), len(cards), len(ids)
            )
        )
    return out


def form_values(interview: Interview, panel: list[uuid.UUID]) -> dict[str, Any]:
    local = interview.starts_at.astimezone(_zone())
    return {
        "day": local.date().isoformat(),
        "time": f"{local:%H:%M}",
        "minutes": str(interview.minutes),
        "mode": interview.mode,
        "place": interview.place,
        "video_link": interview.video_link,
        "panel": [str(p) for p in panel],
        "message": interview.message,
    }


def panel_of(db: Session, interview_id: uuid.UUID) -> list[uuid.UUID]:
    return _panel_ids(db, interview_id)
