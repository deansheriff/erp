"""The recruitment report (ADR 0040, 17f): everyone who applied in a period and how far
they got, by job and by source, with the time to hire.

Counted by the date they applied, so each row follows the same people through:
applications, interviewed (an interview that wasn't cancelled), offered (an offer sent),
hired (accepted), and the average days from applying to accepting. Applications since
deleted under the keeping rules, or erased on request, still count through their
anonymous rows. HR (`recruitment.job.manage`) sees it.
"""

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import PermissionDenied
from app.identity.schemas import Actor
from app.modules.recruitment import common
from app.modules.recruitment.models import Application, ApplicationCount, Interview, Job, Offer

PERIODS = {
    "this_quarter": "This quarter",
    "last_quarter": "Last quarter",
    "this_year": "This year",
    "custom": "Custom dates",
}
SOURCE_LABELS = {"careers": "Careers page", "internal": "Staff"}


def period_dates(key: str, start: date | None, end: date | None) -> tuple[date, date]:
    today = clock.today()
    first_month = 3 * ((today.month - 1) // 3) + 1
    quarter_start = date(today.year, first_month, 1)
    if key == "last_quarter":
        end_ = quarter_start - timedelta(days=1)
        return date(end_.year, 3 * ((end_.month - 1) // 3) + 1, 1), end_
    if key == "this_year":
        return date(today.year, 1, 1), today
    if key == "custom" and start and end and start <= end:
        return start, end
    return quarter_start, today


@dataclass
class Line:
    applications: int = 0
    internal: int = 0
    interviewed: int = 0
    offered: int = 0
    hired: int = 0
    days_to_hire: list[int] = field(default_factory=list)

    def add(
        self, *, internal: bool, interviewed: bool, offered: bool, hired_days: int | None
    ) -> None:
        self.applications += 1
        self.internal += internal
        self.interviewed += interviewed
        self.offered += offered
        if hired_days is not None:
            self.hired += 1
            self.days_to_hire.append(hired_days)

    @property
    def average_days(self) -> Decimal | None:
        if not self.days_to_hire:
            return None
        return (Decimal(sum(self.days_to_hire)) / len(self.days_to_hire)).quantize(Decimal("0.1"))

    @property
    def acceptance(self) -> int | None:
        """Hired as a share of those offered, in whole percent."""
        return round(100 * self.hired / self.offered) if self.offered else None


@dataclass(frozen=True, slots=True)
class JobLine:
    job: Job
    line: Line


@dataclass(frozen=True, slots=True)
class Report:
    start: date
    end: date
    total: Line
    jobs: list[JobLine]
    by_source: dict[str, int]
    erased: int  # how many of the applications are anonymous counts now


def _days(applied: datetime, accepted: datetime | None) -> int | None:
    if accepted is None:
        return None
    return max(0, (clock.local_date(accepted) - clock.local_date(applied)).days)


def build(db: Session, actor: Actor, start: date, end: date) -> Report:
    if not common.can(db, actor, common.JOBS):
        raise PermissionDenied()
    lines: dict[uuid.UUID, Line] = {}
    total = Line()
    sources = dict.fromkeys(SOURCE_LABELS, 0)
    # A day either side in UTC, then each date is checked in local time.
    window = (
        datetime.combine(start - timedelta(days=1), time.min, tzinfo=UTC),
        datetime.combine(end + timedelta(days=2), time.min, tzinfo=UTC),
    )

    def count(
        job_id: uuid.UUID, source: str, interviewed: bool, offered: bool, days: int | None
    ) -> None:
        for line in (lines.setdefault(job_id, Line()), total):
            line.add(
                internal=source == "internal",
                interviewed=interviewed,
                offered=offered,
                hired_days=days,
            )
        sources[source] = sources.get(source, 0) + 1

    live = [
        a
        for a in db.scalars(select(Application).where(Application.created_at.between(*window)))
        if start <= clock.local_date(a.created_at) <= end
    ]
    ids = [a.id for a in live]
    interviewed = set(
        db.scalars(
            select(Interview.application_id).where(
                Interview.application_id.in_(ids), Interview.status != "cancelled"
            )
        )
    )
    offers: dict[uuid.UUID, list[Offer]] = {}
    for o in db.scalars(select(Offer).where(Offer.application_id.in_(ids))):
        offers.setdefault(o.application_id, []).append(o)
    for a in live:
        mine = offers.get(a.id, [])
        accepted = next((o.answered_at for o in mine if o.status == "accepted"), None)
        count(
            a.job_id,
            a.source,
            a.id in interviewed,
            any(o.status in ("sent", "accepted", "declined", "expired") for o in mine),
            _days(a.created_at, accepted),
        )
    erased = 0
    for c in db.scalars(
        select(ApplicationCount).where(ApplicationCount.applied_at.between(*window))
    ):
        if start <= clock.local_date(c.applied_at) <= end:
            count(c.job_id, c.source, c.interviewed, c.offered, _days(c.applied_at, c.hired_at))
            erased += 1
    jobs = {j.id: j for j in db.scalars(select(Job).where(Job.id.in_(list(lines))))}
    rows = sorted(
        (JobLine(jobs[k], v) for k, v in lines.items() if k in jobs),
        key=lambda r: (-r.line.applications, r.job.title),
    )
    return Report(start, end, total, rows, sources, erased)


def to_csv(report: Report) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "Job",
            "Status",
            "Applications",
            "From staff",
            "Interviewed",
            "Offered",
            "Hired",
            "Average days to hire",
        ]
    )
    for r in [*report.jobs, None]:
        line = r.line if r else report.total
        writer.writerow(
            [
                r.job.title if r else "Total",
                r.job.status if r else "",
                line.applications,
                line.internal,
                line.interviewed,
                line.offered,
                line.hired,
                line.average_days if line.average_days is not None else "",
            ]
        )
    return out.getvalue()
