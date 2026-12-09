"""Job requisitions (ADR 0040): a request to hire. A line manager raises one for a vacant
or new position in their team, HR for any position or a standalone one. An HR Manager
approves it (never one they raised); approving a requisition for a new position creates
the position, vacant."""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock, numbering
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.core.formatting import format_date
from app.identity.schemas import Actor
from app.modules.hr import service as people
from app.modules.recruitment import common
from app.modules.recruitment.models import Job, JobRequisition
from app.notifications import service as notifications
from app.org import service as org

TABS = ("waiting", "approved", "rejected", "all")
TAB_STATUSES = {
    "waiting": ("submitted",),
    "approved": ("approved",),
    "rejected": ("rejected",),
}


@dataclass(frozen=True, slots=True)
class RequisitionInput:
    kind: str
    position_id: str = ""
    new_title: str = ""
    department_id: str = ""
    grade_id: str = ""
    branch_id: str = ""
    parent_id: str = ""
    title: str = ""  # standalone
    openings: str = "1"
    hiring_manager_id: str = ""
    reason: str = ""
    target_start: date | None = None
    budget_min: str = ""
    budget_max: str = ""


def sees_budget(db: Session, actor: Actor) -> bool:
    return common.can(db, actor, common.APPROVE) or common.can(db, actor, common.JOBS)


def sees_all(db: Session, actor: Actor) -> bool:
    return sees_budget(db, actor)


def _allowed_positions(db: Session, actor: Actor) -> set[uuid.UUID] | None:
    """Positions this person may raise for (None: any): a line manager's own positions and
    everything below them. Their own aren't vacant, so they never fill them."""
    if common.raises_for_everyone(db, actor):
        return None
    me = common.me(db, actor)
    if me is None:
        return set()
    return org.team_positions(db, me)


@dataclass(frozen=True, slots=True)
class Choices:
    vacant: list[tuple[uuid.UUID, str, str]]  # id, label, reports-to line
    parents: list[tuple[uuid.UUID, str]]
    departments: list[tuple[uuid.UUID, str]]
    grades: list[tuple[uuid.UUID, str]]
    branches: list[tuple[uuid.UUID, str]]
    people: list[tuple[uuid.UUID, str]]
    standalone: bool
    budget: bool


def choices(db: Session, actor: Actor) -> Choices:
    common.require(db, actor, common.RAISE)
    allowed = _allowed_positions(db, actor)
    vacant_ids = org.vacant_positions(db)
    nodes = org.list_positions(db)
    by_id = {n.id: n for n in nodes}
    vacant: list[tuple[uuid.UUID, str, str]] = []
    parents: list[tuple[uuid.UUID, str]] = []
    for n in nodes:
        in_scope = allowed is None or n.id in allowed
        label = " — ".join(x for x in (n.title, n.department, n.grade, n.branch) if x)
        if in_scope:
            parents.append((n.id, label))
        if in_scope and n.id in vacant_ids:
            parent = by_id.get(n.parent_id) if n.parent_id else None
            line = ""
            if parent is not None:
                holder = parent.holder.employee_id if parent.holder else None
                name = common.employee_names(db, {holder}).get(holder) if holder else None
                line = f"Reports to: {parent.title}" + (f" ({name})" if name else "")
            vacant.append((n.id, label, line))
    return Choices(
        vacant=vacant,
        parents=parents,
        departments=[(d.id, d.name) for d in org.list_departments(db)],
        grades=[
            (g.id, f"{g.code} · {g.name}") for g in org.list_reference(db, "grades") if g.is_active
        ],
        branches=[(b.id, b.name) for b in org.list_reference(db, "branches") if b.is_active],
        people=[(i, name) for i, name, _ in people.assignable_people(db)],
        standalone=allowed is None,
        budget=sees_budget(db, actor),
    )


def _clean_existing(
    db: Session, data: RequisitionInput, allowed: set[uuid.UUID] | None, errors: dict[str, str]
) -> dict[str, object]:
    pid = common.uuid_or_none(data.position_id)
    detail = None
    if pid is not None:
        try:
            detail = org.position_detail(db, pid)
        except NotFound:
            detail = None
    if detail is None or not detail.node.is_active:
        errors["position_id"] = "Choose a vacant position."
    elif allowed is not None and pid not in allowed:
        errors["position_id"] = "Choose a position in your team."
    elif detail.node.holder is not None:
        errors["position_id"] = "This position has a holder. Choose a vacant one."
    if detail is None or "position_id" in errors:
        return {}
    return {
        "position_id": pid,
        "title": detail.node.title,
        "department_id": detail.node.department_id,
        "branch_id": detail.branch_id,
    }


def _clean_new(
    db: Session, data: RequisitionInput, allowed: set[uuid.UUID] | None, errors: dict[str, str]
) -> dict[str, object]:
    department = common.uuid_or_none(data.department_id)
    parent = common.uuid_or_none(data.parent_id)
    grade = common.uuid_or_none(data.grade_id)
    branch = common.uuid_or_none(data.branch_id)
    title = data.new_title.strip()
    try:
        org.check_position_fields(
            db,
            title=title,
            department_id=department,
            parent_id=parent,
            grade_id=grade,
            branch_id=branch,
        )
    except ValidationFailed as exc:
        for key, message in (exc.field_errors or {}).items():
            errors["new_title" if key == "title" else key] = message
    if allowed is not None and (parent is None or parent not in allowed):
        errors["parent_id"] = "Choose who it reports to: a position in your team."
    return {
        "new_title": title[:120],
        "title": title[:120],
        "department_id": department,
        "new_grade_id": grade,
        "new_branch_id": branch,
        "branch_id": branch,
        "new_parent_id": parent,
    }


def _clean_standalone(data: RequisitionInput, errors: dict[str, str]) -> dict[str, object]:
    title = data.title.strip()
    if not title:
        errors["title"] = "Name it, e.g. General applications — Finance."
    # HR sets the department and location on the job.
    return {"title": title[:120], "department_id": None, "branch_id": None}


def _clean(db: Session, actor: Actor, data: RequisitionInput, *, submit: bool) -> dict[str, object]:
    errors: dict[str, str] = {}
    allowed = _allowed_positions(db, actor)
    if data.kind not in ("existing", "new", "standalone"):
        raise ValidationFailed(field_errors={"kind": "Choose what this is for."})
    if data.kind == "standalone" and allowed is not None:
        raise PermissionDenied()
    values: dict[str, object] = {"kind": data.kind}
    if data.kind == "existing":
        values.update(_clean_existing(db, data, allowed, errors))
    elif data.kind == "new":
        values.update(_clean_new(db, data, allowed, errors))
    else:
        values.update(_clean_standalone(data, errors))
    values["openings"] = common.parse_count(data.openings, "openings", errors, low=1, high=100)
    manager = common.uuid_or_none(data.hiring_manager_id) or common.me(db, actor)
    if manager is None or manager not in {i for i, _, _ in people.assignable_people(db)}:
        errors["hiring_manager_id"] = "Choose the hiring manager."
    values["hiring_manager_id"] = manager
    reason = data.reason.strip()
    if submit and not reason:
        errors["reason"] = "Say why this is needed."
    values["reason"] = reason
    if data.target_start is not None and data.target_start < clock.today():
        errors["target_start"] = "The start date can't be in the past."
    values["target_start"] = data.target_start
    if sees_budget(db, actor):
        low = common.parse_money(data.budget_min, "budget_min", errors, label="the lowest pay")
        high = common.parse_money(data.budget_max, "budget_max", errors, label="the highest pay")
        if low is not None and high is not None and high < low:
            errors["budget_max"] = "The highest can't be below the lowest."
        values.update(budget_min=low, budget_max=high)
    if errors:
        raise ValidationFailed(field_errors=errors)
    return values


def _clear_kind_fields(row: JobRequisition) -> None:
    row.position_id = row.new_title = row.new_grade_id = None
    row.new_branch_id = row.new_parent_id = None


def save(
    db: Session,
    actor: Actor,
    requisition_id: uuid.UUID | None,
    data: RequisitionInput,
    *,
    submit: bool,
) -> uuid.UUID:
    """Save a draft, or send it for approval."""
    common.require(db, actor, common.RAISE)
    if requisition_id is None:
        row = JobRequisition(
            number=numbering.next_number(db, "requisition"),
            kind=data.kind,
            raised_by=actor.user_id,
            title="",
        )
        db.add(row)
    else:
        row = _row(db, requisition_id, lock=True)
        if row.raised_by != actor.user_id:
            raise NotFound()
        if row.status != "draft":
            raise Conflict("Only a draft can be changed.")
    values = _clean(db, actor, data, submit=submit)
    budget_before = (row.budget_min, row.budget_max)
    _clear_kind_fields(row)
    for key, value in values.items():
        setattr(row, key, value)
    if not sees_budget(db, actor):
        row.budget_min, row.budget_max = budget_before
    if submit:
        row.status, row.submitted_at = "submitted", clock.now()
    db.flush()
    action = "submit" if submit else ("create" if requisition_id is None else "update")
    record_by(
        db,
        actor,
        f"recruitment.requisition.{action}",
        entity_type="requisition",
        entity_id=str(row.id),
    )
    if submit:
        _tell_approvers(db, row, exclude=actor.user_id)
    return row.id


def _may_decide(db: Session, actor: Actor, row: JobRequisition) -> bool:
    return (
        row.status == "submitted"
        and row.raised_by != actor.user_id
        and common.can(db, actor, common.APPROVE)
    )


def _tell_approvers(db: Session, row: JobRequisition, *, exclude: uuid.UUID) -> None:
    who = notifications.deciders(db, lambda a: _may_decide(db, a, row), exclude=exclude)
    by = common.user_names(db, {row.raised_by}).get(row.raised_by, "Someone")
    notifications.notify(
        db,
        who,
        "approval",
        f"JobRequisition from {by}",
        context=f"{row.number} · {row.title} · {row.openings} opening"
        + ("s" if row.openings != 1 else ""),
        link=f"/hr/recruitment/requisitions/{row.id}",
        entity_type="requisition",
        entity_id=str(row.id),
    )


def cancel(db: Session, actor: Actor, requisition_id: uuid.UUID) -> None:
    row = _row(db, requisition_id, lock=True)
    if row.raised_by != actor.user_id:
        raise NotFound()
    if row.status not in ("draft", "submitted"):
        raise Conflict("Only a draft or a requisition waiting for approval can be cancelled.")
    row.status = "cancelled"
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.requisition.cancel",
        entity_type="requisition",
        entity_id=str(row.id),
    )


def decide(
    db: Session, actor: Actor, requisition_id: uuid.UUID, *, approve: bool, note: str
) -> None:
    """Approve or reject. Approving a requisition for a new position creates it, vacant."""
    common.require(db, actor, common.APPROVE)
    row = _row(db, requisition_id, lock=True)
    if row.status != "submitted":
        raise Conflict("This requisition has already been decided.")
    if row.raised_by == actor.user_id:
        raise PermissionDenied("You can't approve a requisition you raised.")
    note = note.strip()
    if not approve and not note:
        raise ValidationFailed(field_errors={"note": "Say why it's rejected."})
    if approve and row.kind == "existing" and row.position_id is not None:
        detail = org.position_detail(db, row.position_id)
        if not detail.node.is_active or detail.node.holder is not None:
            raise Conflict("The position has been filled or closed since. Reject this one.")
    if approve and row.kind == "new":
        row.position_id = org.create_position_for_hire(
            db,
            actor,
            title=row.new_title or row.title,
            department_id=row.department_id,
            parent_id=row.new_parent_id,
            grade_id=row.new_grade_id,
            branch_id=row.new_branch_id,
        )
    row.status = "approved" if approve else "rejected"
    row.decided_by, row.decided_at, row.decision_note = actor.user_id, clock.now(), note or None
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.requisition." + ("approve" if approve else "reject"),
        entity_type="requisition",
        entity_id=str(row.id),
        changes={"note": note} if note else None,
    )
    notifications.notify(
        db,
        [row.raised_by],
        "decision",
        f"Your requisition {row.number} was {row.status}",
        context=row.title + (f" · {note}" if note else ""),
        link=f"/hr/recruitment/requisitions/{row.id}",
        entity_type="requisition",
        entity_id=str(row.id),
        exclude=actor.user_id,
    )


def _row(db: Session, requisition_id: uuid.UUID, *, lock: bool = False) -> JobRequisition:
    query = select(JobRequisition).where(JobRequisition.id == requisition_id)
    row = db.scalars(query.with_for_update() if lock else query).first()
    if row is None:
        raise NotFound()
    return row


# ------------------------------------------------------------------ reading


@dataclass(frozen=True, slots=True)
class Row:
    req: JobRequisition
    department: str | None
    branch: str | None
    hiring_manager: str | None
    raised_by: str
    job_status: str | None
    own: bool


def _visible(db: Session, actor: Actor) -> list[ColumnElement[bool]]:
    """HR sees every requisition; others see the ones they raised or are hiring for."""
    if sees_all(db, actor):
        return []
    me = common.me(db, actor)
    clauses: list[ColumnElement[bool]] = [JobRequisition.raised_by == actor.user_id]
    if me is not None:
        clauses.append(JobRequisition.hiring_manager_id == me)
    return [or_(*clauses)]


def _names(db: Session) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
    departments = {d.id: d.name for d in org.list_departments(db, include_inactive=True)}
    branches = {b.id: b.name for b in org.list_reference(db, "branches")}
    return departments, branches


def list_requisitions(
    db: Session,
    actor: Actor,
    *,
    tab: str = "waiting",
    department_id: uuid.UUID | None = None,
    branch_id: uuid.UUID | None = None,
    raised_by: uuid.UUID | None = None,
) -> list[Row]:
    common.require(db, actor, common.RAISE)
    query = select(JobRequisition).where(*_visible(db, actor))
    if tab in TAB_STATUSES:
        query = query.where(JobRequisition.status.in_(TAB_STATUSES[tab]))
    else:
        query = query.where(
            or_(JobRequisition.status != "draft", JobRequisition.raised_by == actor.user_id)
        )
    if department_id is not None:
        query = query.where(JobRequisition.department_id == department_id)
    if branch_id is not None:
        query = query.where(JobRequisition.branch_id == branch_id)
    if raised_by is not None:
        query = query.where(JobRequisition.raised_by == raised_by)
    rows = list(db.scalars(query.order_by(JobRequisition.created_at.desc()).limit(500)))
    departments, branches = _names(db)
    managers = common.employee_names(db, {r.hiring_manager_id for r in rows})
    raisers = common.user_names(db, {r.raised_by for r in rows})
    jobs = dict(
        db.execute(
            select(Job.requisition_id, Job.status).where(
                Job.requisition_id.in_([r.id for r in rows])
            )
        ).all()
    )
    return [
        Row(
            r,
            departments.get(r.department_id) if r.department_id else None,
            branches.get(r.branch_id) if r.branch_id else None,
            managers.get(r.hiring_manager_id) if r.hiring_manager_id else None,
            raisers.get(r.raised_by, "—"),
            jobs.get(r.id),
            r.raised_by == actor.user_id,
        )
        for r in rows
    ]


def drafts(db: Session, actor: Actor) -> list[JobRequisition]:
    return list(
        db.scalars(
            select(JobRequisition)
            .where(JobRequisition.raised_by == actor.user_id, JobRequisition.status == "draft")
            .order_by(JobRequisition.created_at.desc())
        )
    )


def summary(db: Session, actor: Actor) -> list[dict[str, object]]:
    visible = _visible(db, actor)
    open_count = db.scalar(
        select(func.count())
        .select_from(JobRequisition)
        .where(*visible, JobRequisition.status.in_(("submitted", "approved")))
        .where(~JobRequisition.id.in_(_published_requisitions()))
    )
    month_start = clock.today().replace(day=1)
    approved_dates = db.scalars(
        select(JobRequisition.decided_at).where(
            *visible,
            JobRequisition.status == "approved",
            JobRequisition.decided_at >= clock.now() - timedelta(days=32),
        )
    )
    approved = sum(1 for d in approved_dates if d and clock.local_date(d) >= month_start)
    since = clock.now() - timedelta(days=90)
    spans = db.execute(
        select(JobRequisition.submitted_at, JobRequisition.decided_at).where(
            *visible,
            JobRequisition.status.in_(("approved", "rejected")),
            JobRequisition.decided_at >= since,
            JobRequisition.submitted_at.is_not(None),
        )
    ).all()
    days = [
        (decided - submitted).total_seconds() / 86400
        for submitted, decided in spans
        if submitted and decided
    ]
    average = f"{sum(days) / len(days):.1f}" if days else None
    return [
        {"label": "Open requisitions", "value": open_count or 0},
        {"label": "Approved this month", "value": approved},
        {"label": "Average days to approve", "value": average, "kind": "text"},
    ]


def _published_requisitions() -> "Select[Any]":
    return select(Job.requisition_id).where(Job.requisition_id.is_not(None), Job.status != "draft")


@dataclass(frozen=True, slots=True)
class Step:
    label: str
    note: str
    state: str  # done, current, todo


@dataclass(frozen=True, slots=True)
class View:
    req: JobRequisition
    department: str | None
    branch: str | None
    grade: str | None
    parent: str | None  # "Sales Manager — Lekki (Chioma Okafor)"
    hiring_manager: str | None
    raised_by: str
    decided_by: str | None
    job_id: uuid.UUID | None
    job_status: str | None
    budget: bool
    can_decide: bool
    own_waiting: bool  # raised by me and waiting: someone else must approve
    can_edit: bool
    can_cancel: bool
    can_write_job: bool
    steps: list[Step] = field(default_factory=list)


def get(db: Session, actor: Actor, requisition_id: uuid.UUID) -> View:
    common.require(db, actor, common.RAISE)
    row = _row(db, requisition_id)
    me = common.me(db, actor)
    if not (sees_all(db, actor) or row.raised_by == actor.user_id or row.hiring_manager_id == me):
        raise NotFound()
    departments, branches = _names(db)
    grades = {g.id: g.code for g in org.list_reference(db, "grades")}
    grade_id = row.new_grade_id
    parent_label = None
    parent_id = row.new_parent_id
    if row.kind == "existing" and row.position_id is not None:
        detail = org.position_detail(db, row.position_id)
        grade_id = detail.grade_id
        parent_id = None
        if detail.chain:
            title, holder = detail.chain[0]
            name = common.employee_names(db, {holder}).get(holder) if holder else None
            parent_label = title + (f" ({name})" if name else "")
    if parent_id is not None:
        detail = org.position_detail(db, parent_id)
        holder = detail.node.holder.employee_id if detail.node.holder else None
        name = common.employee_names(db, {holder}).get(holder) if holder else None
        parent_label = " — ".join(x for x in (detail.node.title, detail.node.branch) if x) + (
            f" ({name})" if name else ""
        )
    job = db.execute(select(Job.id, Job.status).where(Job.requisition_id == row.id)).first()
    users = common.user_names(db, {row.raised_by, row.decided_by})
    decided = row.status in ("approved", "rejected")
    steps = [
        Step("Raised", _when(row.submitted_at or row.created_at, users.get(row.raised_by)), "done"),
        Step(
            "Approval",
            (
                _when(row.decided_at, users.get(row.decided_by) if row.decided_by else None)
                if decided
                else ("Waiting for an HR Manager" if row.status == "submitted" else "Not sent")
            ),
            "done" if decided else ("current" if row.status == "submitted" else "todo"),
        ),
        Step(
            "Job written",
            "Done" if job else "Pending",
            "done" if job else ("current" if row.status == "approved" else "todo"),
        ),
        Step(
            "Published",
            "Done" if job and job.status != "draft" else "Pending",
            "done" if job and job.status != "draft" else ("current" if job else "todo"),
        ),
        Step(f"Filled 0 of {row.openings}", "Pending", "todo"),
    ]
    return View(
        req=row,
        department=departments.get(row.department_id) if row.department_id else None,
        branch=branches.get(row.branch_id) if row.branch_id else None,
        grade=grades.get(grade_id) if grade_id else None,
        parent=parent_label,
        hiring_manager=common.employee_names(db, {row.hiring_manager_id}).get(row.hiring_manager_id)
        if row.hiring_manager_id
        else None,
        raised_by=users.get(row.raised_by, "—"),
        decided_by=users.get(row.decided_by) if row.decided_by else None,
        job_id=job.id if job else None,
        job_status=job.status if job else None,
        budget=sees_budget(db, actor),
        can_decide=_may_decide(db, actor, row),
        own_waiting=row.status == "submitted" and row.raised_by == actor.user_id,
        can_edit=row.status == "draft" and row.raised_by == actor.user_id,
        can_cancel=row.status in ("draft", "submitted") and row.raised_by == actor.user_id,
        can_write_job=row.status == "approved"
        and job is None
        and common.can(db, actor, common.JOBS),
        steps=steps,
    )


def _when(moment: datetime | None, who: str | None) -> str:
    if moment is None:
        return who or ""
    text = format_date(clock.local_date(moment))
    return f"{text} · {who}" if who else text


def waiting(db: Session, actor: Actor) -> list[JobRequisition]:
    """Requisitions this person may decide now (for the inbox)."""
    if not common.can(db, actor, common.APPROVE):
        return []
    return list(
        db.scalars(
            select(JobRequisition)
            .where(JobRequisition.status == "submitted", JobRequisition.raised_by != actor.user_id)
            .order_by(JobRequisition.submitted_at)
        )
    )


def approved_without_job(db: Session) -> list[JobRequisition]:
    return list(
        db.scalars(
            select(JobRequisition)
            .where(
                JobRequisition.status == "approved",
                ~JobRequisition.id.in_(
                    select(Job.requisition_id).where(Job.requisition_id.is_not(None))
                ),
            )
            .order_by(JobRequisition.decided_at)
        )
    )
