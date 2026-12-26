"""What the forecasts look at in projects (ADR 0043, 20b): cost, budget, tasks done and
overdue milestones. Facts only: the caller decides who sees them."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.identity.schemas import Actor
from app.modules.hr import service as people
from app.modules.projects import common
from app.modules.projects.figures import figures
from app.modules.projects.models import Milestone, Project, Task


@dataclass(frozen=True, slots=True)
class ProjectFacts:
    id: uuid.UUID
    code: str
    name: str
    manager_user_id: uuid.UUID | None
    start: date
    end: date | None
    cost: Decimal
    budget: Decimal
    tasks: int
    done: int
    overdue: tuple[tuple[uuid.UUID, str, date], ...]  # milestones past their date, not done


def active(db: Session, today: date, project_id: uuid.UUID | None = None) -> list[ProjectFacts]:
    query = select(Project).where(Project.status == "active").order_by(Project.code)
    if project_id is not None:
        query = query.where(Project.id == project_id)
    projects = list(db.scalars(query))
    ids = {p.id for p in projects}
    if not ids:
        return []
    numbers = figures(db, ids)
    accounts = people.accounts_of(db, {p.manager_employee_id for p in projects})
    tasks: dict[uuid.UUID, dict[str, int]] = defaultdict(dict)
    for owner, status, count in db.execute(
        select(Task.project_id, Task.status, func.count())
        .where(Task.project_id.in_(ids))
        .group_by(Task.project_id, Task.status)
    ).all():
        tasks[owner][status] = count
    late: dict[uuid.UUID, list[tuple[uuid.UUID, str, date]]] = defaultdict(list)
    for m in db.scalars(
        select(Milestone)
        .where(
            Milestone.project_id.in_(ids), Milestone.done_at.is_(None), Milestone.due_date < today
        )
        .order_by(Milestone.due_date, Milestone.name)
    ):
        if m.due_date:
            late[m.project_id].append((m.id, m.name, m.due_date))
    return [
        ProjectFacts(
            p.id,
            p.code,
            p.name,
            accounts.get(p.manager_employee_id),
            p.start_date,
            p.end_date,
            numbers[p.id].cost,
            numbers[p.id].budget_total,
            sum(tasks[p.id].values()),
            tasks[p.id].get("done", 0),
            tuple(late[p.id]),
        )
        for p in projects
    ]


def may_review(db: Session, actor: Actor) -> tuple[bool, bool]:
    """(their own projects' warnings, every project's): the same people who may manage
    them (`common.can_manage`)."""
    own = common.can(db, actor, common.CREATE)
    return own, own and common.can(db, actor, common.READ)
