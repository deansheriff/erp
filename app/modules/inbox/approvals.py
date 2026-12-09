"""Everything waiting for this person's decision, across modules (brief section 9.15).

Listed live from each module's own "waiting for me" check, never copied, so a request
someone else has already decided disappears at once. Used by the web approvals page, the
app's approvals list and its Today screen.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFound
from app.core.formatting import format_clock, format_date, format_days, format_money
from app.identity.schemas import Actor
from app.modules.attendance import service as attendance
from app.modules.expenses import service as expenses
from app.modules.leave import service as leave
from app.modules.projects import service as projects
from app.modules.recruitment import service as recruitment

KIND_LABELS = {
    "leave": "Leave",
    "expense": "Expenses",
    "timesheet": "Timesheets",
    "correction": "Attendance",
    "requisition": "Hiring",
    "offer": "Offers",
}


@dataclass(frozen=True, slots=True)
class Waiting:
    kind: str  # leave, expense, timesheet, correction, requisition, offer
    id: uuid.UUID
    person: str
    summary: str
    link: str
    since: datetime | date | None


def waiting_for(db: Session, actor: Actor) -> list[Waiting]:
    items: list[Waiting] = []
    for r in leave.inbox(db, actor):
        items.append(
            Waiting(
                "leave",
                r.id,
                r.employee_name,
                f"{r.type_name} · {_span(r.start_date, r.end_date)} · {format_days(r.days)} days",
                f"/leave/approvals?selected={r.id}",
                r.created_at,
            )
        )
    for d in expenses.inbox(db, actor):
        items.append(
            Waiting(
                "expense",
                d.id,
                d.employee_name,
                f"{d.number} · {d.title} · {format_money(d.total)}",
                f"/expenses/approvals?selected={d.id}",
                d.submitted_at,
            )
        )
    for p in projects.timesheets_waiting(db, actor):
        items.append(
            Waiting(
                "timesheet",
                p.sheet.id,
                p.person,
                f"{p.project} · week of {_day(p.sheet.week_start)} · {p.hours.normalize():f} h",
                "/projects/approvals",
                p.sheet.submitted_at,
            )
        )
    for c in attendance.corrections_waiting(db, actor):
        items.append(
            Waiting(
                "correction",
                c.id,
                c.employee_name,
                f"Correction · {c.work_date.strftime('%a')} {_day(c.work_date)}",
                "/attendance/team",
                c.created_at,
            )
        )
    for q in recruitment.requisitions_waiting(db, actor):
        items.append(
            Waiting(
                "requisition",
                q.id,
                recruitment.raised_by_name(db, q),
                f"{q.number} · {q.title} · {q.openings} opening{'s' if q.openings != 1 else ''}",
                f"/hr/recruitment/requisitions/{q.id}",
                q.submitted_at,
            )
        )
    for o in recruitment.offers_waiting(db, actor):
        name, job = recruitment.offer_candidate(db, o)
        items.append(
            Waiting(
                "offer",
                o.id,
                name,
                f"{o.number} · {job} · {format_money(o.salary)} a month",
                f"/hr/recruitment/offers/{o.id}",
                o.submitted_at,
            )
        )
    return items


def counts(items: list[Waiting]) -> dict[str, int]:
    out = dict.fromkeys(KIND_LABELS, 0)
    for item in items:
        out[item.kind] += 1
    return out


def _day(value: date) -> str:
    return f"{value.day} {value.strftime('%b')}"


def _span(start: date, end: date) -> str:
    return _day(start) if start == end else f"{_day(start)} – {_day(end)}"  # noqa: RUF001


# ------------------------------------------------------------------ one request, and deciding


@dataclass(frozen=True, slots=True)
class Line:
    title: str
    subtitle: str | None = None
    amount: str | None = None
    file_url: str | None = None


@dataclass(frozen=True, slots=True)
class Detail:
    """A request waiting for a decision, in a shape every kind shares (for the app)."""

    kind: str
    id: uuid.UUID
    person: str
    title: str
    facts: list[tuple[str, str]]
    text: str | None
    lines: list[Line] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    history: list[tuple[str, str]] = field(default_factory=list)
    decisions: tuple[str, ...] = ("approve", "reject")
    can_decide: bool = False


def _clock(value: datetime) -> str:
    return format_clock(value, get_settings().timezone)


def _leave(db: Session, actor: Actor, item_id: uuid.UUID) -> Detail:
    r = leave.get_request(db, actor, item_id)
    dates = _span(r.start_date, r.end_date)
    halves = [
        w for w, on in (("first day half", r.start_half), ("last day half", r.end_half)) if on
    ]
    facts = [
        ("Dates", dates + (f" ({', '.join(halves)})" if halves else "")),
        ("Days", format_days(r.days)),
        ("Step", "Manager" if r.step == "manager" else "HR"),
    ]
    if r.certificate_needed:
        facts.append(("Medical certificate", "Attached" if r.certificate_file_id else "Not yet"))
    return Detail(
        "leave",
        r.id,
        r.employee_name,
        r.type_name,
        facts,
        r.reason,
        history=[
            (f"{d.decision.capitalize()} by {d.by or 'someone'}", d.note or "") for d in r.decisions
        ],
        can_decide=r.can_decide,
    )


def _expense(db: Session, actor: Actor, item_id: uuid.UUID) -> Detail:
    d = expenses.get(db, actor, item_id)
    facts = [
        ("Number", d.number),
        ("Total", format_money(d.total)),
        ("Kind", "Cash advance" if d.kind == "advance" else "Claim"),
    ]
    if d.current_step:
        facts.append(("Step", d.current_step))
    if d.submitted_at:
        facts.append(("Sent", format_date(d.submitted_at.date())))
    return Detail(
        "expense",
        d.id,
        d.employee_name,
        d.title,
        facts,
        None,
        lines=[
            Line(
                f"{line.category}: {line.description}",
                format_date(line.day)
                + (f" · no receipt: {line.no_receipt_reason}" if line.no_receipt_reason else ""),
                format_money(line.amount),
                f"/files/{line.receipt_file_id}" if line.receipt_file_id else None,
            )
            for line in d.lines
        ],
        flags=d.flags,
        history=[
            (f"{s.status.capitalize()} by {s.decided_by}", s.note or "")
            for s in d.steps
            if s.decided_by
        ],
        decisions=("approve", "return", "reject"),
        can_decide=d.can_decide,
    )


def _timesheet(db: Session, actor: Actor, item_id: uuid.UUID) -> Detail:
    p = next((p for p in projects.timesheets_waiting(db, actor) if p.sheet.id == item_id), None)
    if p is None:
        raise NotFound()
    return Detail(
        "timesheet",
        p.sheet.id,
        p.person,
        p.project,
        [("Week of", format_date(p.sheet.week_start)), ("Hours", f"{p.hours.normalize():f}")],
        None,
        lines=[
            Line(format_date(day), note, f"{hours.normalize():f} h")
            for day, note, hours in p.entries
        ],
        can_decide=True,
    )


def _correction(db: Session, actor: Actor, item_id: uuid.UUID) -> Detail:
    c = next((c for c in attendance.corrections_waiting(db, actor) if c.id == item_id), None)
    if c is None:
        raise NotFound()
    recorded = (
        f"{_clock(c.recorded_in)} – {_clock(c.recorded_out) if c.recorded_out else 'no clock-out'}"  # noqa: RUF001
        if c.recorded_in
        else "Not clocked in"
    )
    return Detail(
        "correction",
        c.id,
        c.employee_name,
        f"Attendance correction for {c.work_date.strftime('%a')} {_day(c.work_date)}",
        [
            ("Asked for", f"{_clock(c.clock_in)} – {_clock(c.clock_out)}"),  # noqa: RUF001
            ("Recorded", recorded),
        ],
        c.reason,
        can_decide=c.can_decide,
    )


def _requisition(db: Session, actor: Actor, item_id: uuid.UUID) -> Detail:
    v = recruitment.get_requisition(db, actor, item_id)
    r = v.req
    facts = [
        ("Number", r.number),
        ("For", recruitment.KIND_LABELS[r.kind]),
        ("Openings", str(r.openings)),
    ]
    facts += [
        (label, value)
        for label, value in (
            ("Department", v.department),
            ("Branch", v.branch),
            ("Grade", v.grade),
            ("Reports to", v.parent),
            ("Hiring manager", v.hiring_manager),
        )
        if value
    ]
    if r.target_start:
        facts.append(("Target start", format_date(r.target_start)))
    if v.budget and (r.budget_min is not None or r.budget_max is not None):
        low = format_money(r.budget_min) if r.budget_min is not None else "—"
        high = format_money(r.budget_max) if r.budget_max is not None else "—"
        facts.append(("Budget (HR only)", f"{low} – {high} a month"))  # noqa: RUF001
    return Detail(
        "requisition",
        r.id,
        v.raised_by,
        r.title,
        facts,
        r.reason or None,
        can_decide=v.can_decide,
    )


def _offer(db: Session, actor: Actor, item_id: uuid.UUID) -> Detail:
    v = recruitment.get_offer(db, actor, item_id)
    o = v.offer
    facts = [
        ("Number", o.number),
        ("Job", v.job.title),
        ("Position", v.position),
        ("Start date", format_date(o.start_date)),
        ("Monthly gross salary", format_money(o.salary)),
        ("Probation", f"{o.probation_months} month{'s' if o.probation_months != 1 else ''}"),
        ("Work email", o.work_email),
        ("Open for", f"{o.expiry_days} day{'s' if o.expiry_days != 1 else ''} once sent"),
        ("Drafted by", v.drafted_by),
    ]
    return Detail(
        "offer",
        o.id,
        f"{v.app.first_name} {v.app.last_name}",
        f"Offer for {v.job.title}",
        facts,
        o.terms or None,
        decisions=("approve", "return"),
        can_decide=v.can_decide,
    )


_DETAILS = {
    "leave": _leave,
    "expense": _expense,
    "timesheet": _timesheet,
    "correction": _correction,
    "requisition": _requisition,
    "offer": _offer,
}


def detail(db: Session, actor: Actor, kind: str, item_id: uuid.UUID) -> Detail:
    load = _DETAILS.get(kind)
    if load is None:
        raise NotFound()
    return load(db, actor, item_id)


def decide(
    db: Session, actor: Actor, kind: str, item_id: uuid.UUID, *, decision: str, note: str
) -> None:
    """Approve or reject (or, for expenses, return) with each module's own rules."""
    if decision not in detail(db, actor, kind, item_id).decisions:
        raise NotFound()
    approve = decision == "approve"
    if kind == "leave":
        leave.decide(db, actor, item_id, approve=approve, note=note)
    elif kind == "expense":
        expenses.decide(db, actor, item_id, decision=decision, note=note)
    elif kind == "timesheet":
        projects.decide_timesheet(db, actor, item_id, approve=approve, note=note)
    elif kind == "requisition":
        recruitment.decide_requisition(db, actor, item_id, approve=approve, note=note)
    elif kind == "offer":
        recruitment.decide_offer(db, actor, item_id, approve=approve, note=note)
    else:
        attendance.decide_correction(db, actor, item_id, approve=approve, note=note)
