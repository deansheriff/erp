"""Everything waiting for this person's decision, across modules (brief section 9.15).

Listed live from each module's own "waiting for me" check, never copied, so a request
someone else has already decided disappears at once. Used by the web approvals page, the
app's approvals list and its Today screen.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.core.formatting import format_days, format_money
from app.identity.schemas import Actor
from app.modules.attendance import service as attendance
from app.modules.expenses import service as expenses
from app.modules.leave import service as leave
from app.modules.projects import service as projects

KIND_LABELS = {
    "leave": "Leave",
    "expense": "Expenses",
    "timesheet": "Timesheets",
    "correction": "Attendance",
}


@dataclass(frozen=True, slots=True)
class Waiting:
    kind: str  # leave, expense, timesheet, correction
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
