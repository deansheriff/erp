"""Where a project is heading (ADR 0043, 20b): its cost and its finish at the pace so far.
Progress is the share of tasks done, or of its time when it has none. Fixed sums; no AI."""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core import clock
from app.modules.forecasts import common
from app.modules.projects import service as projects

ENOUGH = Decimal("0.1")  # nothing is forecast until 10% is done


@dataclass(frozen=True, slots=True)
class Outlook:
    id: uuid.UUID
    code: str
    name: str
    manager_user_id: uuid.UUID | None
    start: date
    end: date | None
    cost: Decimal  # so far
    budget: Decimal
    tasks: int
    done: int
    overdue: tuple[tuple[uuid.UUID, str, date], ...]
    progress: Decimal  # 0 to 1
    final_cost: Decimal | None
    finish: date | None
    over_by: int  # the settings: percent, and days
    finish_by: int

    @property
    def over(self) -> Decimal | None:
        """How far over the budget it's heading, if at all."""
        if self.final_cost is None or not self.budget or self.final_cost <= self.budget:
            return None
        return self.final_cost - self.budget

    @property
    def over_percent(self) -> int:
        return int(self.over * 100 / self.budget) if self.over else 0

    @property
    def days_late(self) -> int:
        """Days after the end date; 0 when it's on time or there isn't one."""
        if self.finish is None or self.end is None:
            return 0
        return max((self.finish - self.end).days, 0)

    @property
    def warns_cost(self) -> bool:
        return self.over is not None and self.over * 100 > self.budget * self.over_by

    @property
    def warns_finish(self) -> bool:
        return self.days_late >= self.finish_by or bool(self.overdue)

    @property
    def percent(self) -> int:
        return int(self.progress * 100)

    @property
    def budget_percent(self) -> int | None:
        return int(self.cost * 100 / self.budget) if self.budget else None

    @property
    def summary(self) -> str:
        if self.final_cost is None:
            return "Too early to say. The forecast starts once a tenth of it is done."
        more, later = self.over is not None, self.days_late > 0
        if more and later:
            return "At this pace it will cost more and finish later than planned."
        if more:
            return "At this pace it will cost more than planned."
        if later:
            return "At this pace it will finish later than planned."
        return "At this pace it stays within its plan."


def _outlook(p: projects.forecasts.ProjectFacts, today: date, over: int, finish: int) -> Outlook:
    elapsed = max((today - p.start).days, 0)
    if p.tasks:
        progress = Decimal(p.done) / p.tasks
    elif p.end:
        progress = min(Decimal(elapsed) / max((p.end - p.start).days, 1), Decimal(1))
    else:
        progress = Decimal(0)
    enough = progress >= ENOUGH
    ends = None
    if p.tasks and enough and elapsed:
        # The pace so far, carried on: half done in 30 days takes 60 in all.
        ends = p.start + timedelta(days=min(round(elapsed / progress), 36_500))
    return Outlook(
        p.id,
        p.code,
        p.name,
        p.manager_user_id,
        p.start,
        p.end,
        p.cost,
        p.budget,
        p.tasks,
        p.done,
        p.overdue,
        progress,
        common.cents(p.cost / progress) if enough else None,
        ends,
        over,
        finish,
    )


def outlooks(db: Session, project_id: uuid.UUID | None = None) -> list[Outlook]:
    """Active projects only. Checks no permission."""
    s, today = common.settings(db), clock.today()
    return [
        _outlook(p, today, s.over_by, s.finish_by)
        for p in projects.forecasts.active(db, today, project_id)
    ]


def one(db: Session, project_id: uuid.UUID) -> Outlook | None:
    return next(iter(outlooks(db, project_id)), None)
