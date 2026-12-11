"""HR: people and their directory fields (ADR 0015, ADR 0017). The classed fields are in
records.py."""

import calendar
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import diff_changes, record_by
from app.authz import engine
from app.authz import service as authz
from app.core import numbering
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.core.secrets import decrypt
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.hr.models import EMPLOYEE_STATUSES, Employee, EmployeeExit
from app.modules.hr.schemas import PayrollFacts, PersonInput, PersonRow, RemittanceDetails
from app.org import service as org
from app.org.models import Branch

EMPLOYEE_SEQUENCE = "employee"


def _check_branch(db: Session, branch_id: uuid.UUID | None) -> None:
    if branch_id is None:
        return
    branch = db.get(Branch, branch_id)
    if branch is None or not branch.is_active:
        raise ValidationFailed(field_errors={"branch_id": "Choose a branch."})


def _directory(row: Employee) -> dict[str, object]:
    return {
        "name": row.full_name,
        "work_email": row.work_email,
        "user_id": row.user_id,
        "branch_id": row.branch_id,
        "status": row.status,
    }


def _check_account(db: Session, user_id: uuid.UUID | None, own_id: uuid.UUID | None) -> None:
    if user_id is None:
        return
    if db.get(User, user_id) is None:
        raise ValidationFailed(field_errors={"user_id": "Choose a sign-in account."})
    taken = db.scalar(select(Employee.id).where(Employee.user_id == user_id))
    if taken is not None and taken != own_id:
        raise ValidationFailed(
            field_errors={"user_id": "This account already belongs to another person."}
        )


def _check_email(db: Session, email: str | None, own_id: uuid.UUID | None) -> str | None:
    if email is None:
        return None
    email = email.strip().lower()
    taken = db.scalar(select(Employee.id).where(Employee.work_email == email))
    if taken is not None and taken != own_id:
        raise ValidationFailed(field_errors={"work_email": "Another person has this email."})
    return email


def add_person(db: Session, actor: Actor, data: PersonInput) -> uuid.UUID:
    authz.require(db, actor, "hr.employee.create")
    email = _check_email(db, str(data.work_email) if data.work_email else None, None)
    _check_account(db, data.user_id, None)
    _check_branch(db, data.branch_id)
    row = Employee(
        employee_number=numbering.next_number(db, EMPLOYEE_SEQUENCE),
        first_name=data.first_name,
        last_name=data.last_name,
        other_names=data.other_names,
        work_email=email,
        user_id=data.user_id,
        branch_id=data.branch_id,
        status=data.status or "active",
    )
    db.add(row)
    db.flush()
    record_by(
        db,
        actor,
        "hr.employee.create",
        entity_type="employee",
        entity_id=str(row.id),
        changes=diff_changes({}, {"employee_number": row.employee_number, **_directory(row)}),
    )
    return row.id


def update_person(db: Session, actor: Actor, employee_id: uuid.UUID, data: PersonInput) -> None:
    authz.require(db, actor, "hr.employee.update")
    row = get_person(db, actor, employee_id)
    if not engine.check(
        db, actor.user_id, "hr.employee.update", engine.Resource(owner_employee_id=row.id)
    ):
        raise NotFound()
    if row.user_id is not None and row.user_id == actor.user_id:
        raise PermissionDenied("Ask someone else in HR to change your own record.")
    email = _check_email(db, str(data.work_email) if data.work_email else None, row.id)
    _check_account(db, data.user_id, row.id)
    _check_branch(db, data.branch_id if data.branch_id != row.branch_id else None)
    if data.status is not None and row.status == "terminated":
        raise Conflict("This person has left. Their status can't be changed.")
    before = _directory(row)
    row.first_name, row.last_name, row.other_names = (
        data.first_name,
        data.last_name,
        data.other_names,
    )
    row.work_email, row.user_id, row.branch_id = email, data.user_id, data.branch_id
    if data.status is not None:
        row.status = data.status
    record_by(
        db,
        actor,
        "hr.employee.update",
        entity_type="employee",
        entity_id=str(row.id),
        changes=diff_changes(before, _directory(row)),
    )


def list_people(
    db: Session,
    actor: Actor,
    *,
    query: str | None = None,
    status: str | None = None,
    without_position: bool = False,
) -> list[PersonRow]:
    """People the actor may see (hr.employee.read, scoped), directory fields only."""
    stmt = select(Employee).where(
        engine.scope_filter(db, actor.user_id, "hr.employee.read", Employee)
    )
    if status in EMPLOYEE_STATUSES:
        stmt = stmt.where(Employee.status == status)
    if query and query.strip():
        like = f"%{query.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Employee.first_name + " " + Employee.last_name).like(like),
                func.lower(func.coalesce(Employee.other_names, "")).like(like),
                func.lower(func.coalesce(Employee.work_email, "")).like(like),
                func.lower(func.coalesce(Employee.employee_number, "")).like(like),
            )
        )
    rows = list(db.scalars(stmt.order_by(Employee.last_name, Employee.first_name).limit(1000)))
    held = org.positions_held(db, [r.id for r in rows])
    branches = branch_names(db)
    people = [
        PersonRow(
            id=r.id,
            full_name=r.full_name,
            first_name=r.first_name,
            last_name=r.last_name,
            work_email=r.work_email,
            status=r.status,
            has_account=r.user_id is not None,
            positions=held.get(r.id, []),
            employee_number=r.employee_number,
            branch=branches.get(r.branch_id) if r.branch_id else None,
        )
        for r in rows
    ]
    return [p for p in people if not p.positions] if without_position else people


def branch_names(db: Session) -> dict[uuid.UUID, str]:
    return dict(db.execute(select(Branch.id, Branch.name)).all())


def branch_choices(db: Session, keep: uuid.UUID | None = None) -> list[tuple[uuid.UUID, str]]:
    return [
        (b.id, b.name)
        for b in db.scalars(
            select(Branch).where(or_(Branch.is_active, Branch.id == keep)).order_by(Branch.name)
        )
    ]


def employee_of_user(db: Session, user_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(select(Employee.id).where(Employee.user_id == user_id))


def get_person(db: Session, actor: Actor, employee_id: uuid.UUID) -> Employee:
    """One person, if the actor may read them; otherwise not found (out of scope = 404)."""
    row = db.scalars(
        select(Employee).where(
            Employee.id == employee_id,
            engine.scope_filter(db, actor.user_id, "hr.employee.read", Employee),
        )
    ).one_or_none()
    if row is None:
        raise NotFound()
    return row


def names(db: Session, employee_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Display names for the org chart (directory class, visible to chart readers)."""
    if not employee_ids:
        return {}
    return {
        e.id: e.full_name for e in db.scalars(select(Employee).where(Employee.id.in_(employee_ids)))
    }


def work_emails(db: Session, employee_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Work email addresses (directory class), for emails such as interview invitations
    (ADR 0040)."""
    if not employee_ids:
        return {}
    return {
        e.id: e.work_email
        for e in db.scalars(select(Employee).where(Employee.id.in_(employee_ids)))
        if e.work_email
    }


def assignable_people(db: Session) -> list[tuple[uuid.UUID, str, str | None]]:
    """People who can be put in a position (not terminated)."""
    return [
        (e.id, e.full_name, e.work_email)
        for e in db.scalars(
            select(Employee)
            .where(Employee.status != "terminated")
            .order_by(Employee.last_name, Employee.first_name)
        )
    ]


def accounts_without_person(
    db: Session, *, keep: uuid.UUID | None = None
) -> list[tuple[uuid.UUID, str, str]]:
    """Sign-in accounts not yet linked to a person (plus `keep`, the account of the person
    being edited), for the person form."""
    linked = select(Employee.user_id).where(Employee.user_id.is_not(None))
    if keep is not None:
        linked = linked.where(Employee.user_id != keep)
    return [
        (u.id, u.full_name, u.email)
        for u in db.scalars(select(User).where(User.id.not_in(linked)).order_by(User.full_name))
    ]


def assign_to_position(
    db: Session,
    actor: Actor,
    *,
    position_id: uuid.UUID,
    employee_id: uuid.UUID,
    kind: str,
    start_date: date,
    end_date: date | None,
    reason: str,
) -> uuid.UUID:
    employee = db.get(Employee, employee_id)
    if employee is None:
        raise ValidationFailed(field_errors={"employee_id": "Choose a person."})
    if employee.status == "terminated":
        raise Conflict("This person has left the organisation.")
    return org.assign(
        db,
        actor,
        position_id=position_id,
        employee_id=employee_id,
        kind=kind,
        start_date=start_date,
        end_date=end_date,
        reason=reason,
    )


# ------------------------------------------------------------------ for other modules


def hire_dates(db: Session, employee_ids: list[uuid.UUID]) -> dict[uuid.UUID, date | None]:
    """Hire dates for entitlement and service calculations (not for display)."""
    if not employee_ids:
        return {}
    return dict(
        db.execute(
            select(Employee.id, Employee.hire_date).where(Employee.id.in_(employee_ids))
        ).all()
    )


def status_and_account(db: Session, employee_id: uuid.UUID) -> tuple[str, uuid.UUID | None] | None:
    row = db.execute(
        select(Employee.status, Employee.user_id).where(Employee.id == employee_id)
    ).first()
    return (row[0], row[1]) if row else None


def current_ids(db: Session) -> list[uuid.UUID]:
    """Everyone who hasn't left."""
    return list(db.scalars(select(Employee.id).where(Employee.status != "terminated")))


def page_in_scope(
    db: Session, actor: Actor, permission: str, *, q: str = "", page: int = 1, size: int = 50
) -> tuple[list[Employee], int]:
    """Current people within the actor's scope of `permission`, searchable by name or
    number, one page at a time. Returns the page and the number of pages."""
    stmt = select(Employee).where(
        Employee.status != "terminated",
        engine.scope_filter(db, actor.user_id, permission, Employee),
    )
    if q.strip():
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Employee.first_name + " " + Employee.last_name).like(like),
                func.lower(func.coalesce(Employee.employee_number, "")).like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    pages = max(1, -(-total // size))
    rows = list(
        db.scalars(
            stmt.order_by(Employee.first_name, Employee.last_name)
            .offset((min(page, pages) - 1) * size)
            .limit(size)
        )
    )
    return rows, pages


def person_in_scope(
    db: Session, actor: Actor, permission: str, employee_id: uuid.UUID
) -> Employee | None:
    """The person if they're within the actor's scope of `permission`."""
    return db.scalars(
        select(Employee).where(
            Employee.id == employee_id,
            engine.scope_filter(db, actor.user_id, permission, Employee),
        )
    ).one_or_none()


def branches_of(db: Session, employee_ids: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID | None]:
    """Each person's branch (for clocking rules)."""
    if not employee_ids:
        return {}
    return dict(
        db.execute(
            select(Employee.id, Employee.branch_id).where(Employee.id.in_(employee_ids))
        ).all()
    )


def accounts_of(db: Session, employee_ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """The sign-in account of each person who has one."""
    if not employee_ids:
        return {}
    rows = db.execute(
        select(Employee.id, Employee.user_id).where(
            Employee.id.in_(employee_ids), Employee.user_id.is_not(None)
        )
    ).all()
    return {employee_id: user_id for employee_id, user_id in rows if user_id is not None}


def employees_of_users(db: Session, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """The person record of each account that has one, by account."""
    if not user_ids:
        return {}
    rows = db.execute(
        select(Employee.user_id, Employee.id).where(Employee.user_id.in_(user_ids))
    ).all()
    return {user_id: employee_id for user_id, employee_id in rows if user_id is not None}


def payroll_facts(db: Session, employee_ids: list[uuid.UUID]) -> dict[uuid.UUID, PayrollFacts]:
    """What payroll needs about each person: name and number for the payslip, the dates
    their employment starts and ends (for proration), and their PFA."""
    if not employee_ids:
        return {}
    leaving = dict(
        db.execute(
            select(EmployeeExit.employee_id, func.min(EmployeeExit.last_working_day))
            .where(
                EmployeeExit.employee_id.in_(employee_ids),
                EmployeeExit.status != "cancelled",
            )
            .group_by(EmployeeExit.employee_id)
        ).all()
    )
    return {
        e.id: PayrollFacts(
            name=e.full_name,
            number=e.employee_number,
            hire_date=e.hire_date,
            last_day=leaving.get(e.id),
            pfa=e.pension_pfa,
            state=e.state_of_residence,
        )
        for e in db.scalars(select(Employee).where(Employee.id.in_(employee_ids)))
    }


def remittance_details(
    db: Session, employee_ids: list[uuid.UUID]
) -> dict[uuid.UUID, RemittanceDetails]:
    """Decrypted identifiers for bank and statutory remittance files. Payroll checks
    `payroll.remittance.export` and audits each download (ADR 0022)."""
    if not employee_ids:
        return {}

    def plain(value: str | None) -> str | None:
        return decrypt(value) if value else None

    return {
        e.id: RemittanceDetails(
            tin=plain(e.tin_encrypted),
            rsa_pin=plain(e.rsa_pin_encrypted),
            nhf_number=plain(e.nhf_number_encrypted),
            bank_name=e.bank_name,
            account_number=plain(e.account_number_encrypted),
            account_name=e.account_name,
        )
        for e in db.scalars(select(Employee).where(Employee.id.in_(employee_ids)))
    }


# ------------------------------------------------------------------ hiring (ADR 0040)


@dataclass(frozen=True, slots=True)
class HireInput:
    """A candidate who accepted an offer an HR Manager approved."""

    first_name: str
    last_name: str
    work_email: str
    personal_email: str
    phone: str
    position_id: uuid.UUID | None
    start_date: date
    probation_months: int
    cv_file_id: uuid.UUID | None
    reference: str  # the offer's number, for the audit trail


@dataclass(frozen=True, slots=True)
class HireResult:
    employee_id: uuid.UUID
    position_assigned: bool
    onboarding_started: bool
    problems: list[str] = field(default_factory=list)


def hire_from_recruitment(db: Session, data: HireInput) -> HireResult:
    """Make the new employee (recruitment calls this when the candidate accepts; no person
    acts, the approved offer authorises it). Their position from the start date and
    onboarding are best efforts: if the position has a holder by then, or there's no
    onboarding template, the hire is still made and the problems are returned for HR."""
    from app.modules.hr import checklists  # noqa: PLC0415  (checklists import this module)

    problems: list[str] = []
    email: str | None = (data.work_email or "").strip().lower() or None
    if email is not None and work_email_in_use(db, email):
        problems.append(f"Work email not set: {email} already belongs to someone.")
        email = None
    probation_end = None
    if data.probation_months:
        index = data.start_date.month - 1 + data.probation_months
        year, month = data.start_date.year + index // 12, index % 12 + 1
        last_day = calendar.monthrange(year, month)[1]
        probation_end = date(year, month, min(data.start_date.day, last_day))
    row = Employee(
        employee_number=numbering.next_number(db, EMPLOYEE_SEQUENCE),
        first_name=data.first_name.strip()[:80],
        last_name=data.last_name.strip()[:80],
        work_email=email,
        personal_email=data.personal_email or None,
        phone=data.phone or None,
        hire_date=data.start_date,
        probation_end=probation_end,
        status="active",
    )
    db.add(row)
    db.flush()
    record_by(
        db,
        None,
        "hr.employee.create",
        entity_type="employee",
        entity_id=str(row.id),
        reason=f"Hired through recruitment ({data.reference})",
        changes=diff_changes({}, {"employee_number": row.employee_number, **_directory(row)}),
    )
    assigned = False
    if data.position_id is not None:
        try:
            with db.begin_nested():
                org.assign_for_hire(
                    db,
                    position_id=data.position_id,
                    employee_id=row.id,
                    start_date=data.start_date,
                    reason=f"Hired ({data.reference})",
                )
            assigned = True
        except (Conflict, NotFound, ValidationFailed) as exc:
            problems.append(f"Position not assigned: {exc.message}")
    started = False
    try:
        with db.begin_nested():
            checklists.start(db, None, row.id, kind="onboarding", anchor_date=data.start_date)
        started = True
    except Conflict as exc:
        problems.append(f"Onboarding not started: {exc.message}")
    if data.cv_file_id is not None:
        file_cv(db, row.id, data.cv_file_id, title="CV (from their application)")
    return HireResult(row.id, assigned, started, problems)


def move_internal_hire(
    db: Session,
    employee_id: uuid.UUID,
    *,
    position_id: uuid.UUID | None,
    start_date: date,
    reference: str,
) -> list[str]:
    """An employee accepted an internal offer (ADR 0040, 17f): they move to the new
    position from the start date. No new record, onboarding or invite. Returns what HR
    needs to look at, such as a position that's taken by then."""
    row = db.get(Employee, employee_id)
    if row is None or row.status == "terminated":
        return ["Not moved: they've left the organisation."]
    if position_id is None:
        return []
    try:
        with db.begin_nested():
            org.move_for_internal_hire(
                db,
                position_id=position_id,
                employee_id=employee_id,
                start_date=start_date,
                reason=f"Internal hire ({reference})",
            )
    except (Conflict, NotFound, ValidationFailed) as exc:
        return [f"Position not changed: {exc.message}"]
    return []


def file_cv(db: Session, employee_id: uuid.UUID, file_id: uuid.UUID, *, title: str) -> bool:
    """File a CV on someone's record under the HR document category "CV", without a
    person (recruitment's hire, ADR 0040; an agent's confirmed draft, ADR 0041). False
    when there's no active "CV" category."""
    from app.files import service as files  # noqa: PLC0415
    from app.modules.hr.files import DOCUMENT_PURPOSES  # noqa: PLC0415
    from app.modules.hr.models import DocumentCategory, EmployeeDocument  # noqa: PLC0415

    category = db.scalars(
        select(DocumentCategory).where(DocumentCategory.name == "CV", DocumentCategory.is_active)
    ).first()
    if category is None:
        return False
    purpose = DOCUMENT_PURPOSES[category.field_class]
    files.link_by_system(db, file_id=file_id, purpose_key=purpose.key, entity_id=str(employee_id))
    group_id = files.group_of(db, file_id)
    if group_id is not None:
        db.add(
            EmployeeDocument(
                employee_id=employee_id,
                category_id=category.id,
                title=title[:160],
                field_class=category.field_class,
                version_group_id=group_id,
                added_by=None,
            )
        )
        db.flush()
    return True


def invite_hire(db: Session, employee_id: uuid.UUID) -> uuid.UUID | None:
    """Send a new hire's sign-in invite on their start date (no person acts) and give the
    account the Employee role. None when there's nothing to do (already invited, left,
    or no work email)."""
    from app.identity import service as identity  # noqa: PLC0415  (only hiring needs it)
    from app.identity.schemas import InviteInput  # noqa: PLC0415

    row = db.get(Employee, employee_id)
    if row is None or row.status == "terminated" or row.user_id or not row.work_email:
        return None
    user_id = identity.invite_user(
        db, None, InviteInput(full_name=row.full_name, email=row.work_email)
    )
    row.user_id = user_id
    authz.give_employee_role(db, None, user_id)
    record_by(
        db,
        None,
        "hr.employee.invite",
        entity_type="employee",
        entity_id=str(row.id),
        changes={"user_id": {"from": None, "to": str(user_id)}},
    )
    return user_id


def work_email_in_use(db: Session, email: str) -> bool:
    """Whether a work email already belongs to someone (ADR 0040: checked when an offer is
    drafted, so the hire can't fail on it later)."""
    wanted = email.strip().lower()
    return (
        db.scalar(select(Employee.id).where(func.lower(Employee.work_email) == wanted)) is not None
        or db.scalar(select(User.id).where(func.lower(User.email) == wanted)) is not None
    )


@dataclass(frozen=True, slots=True)
class InternalApplicant:
    """An employee applying for an internal job (ADR 0040, 17f): their details come from
    their record."""

    employee_id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    phone: str
    position: str | None  # their primary position now


def internal_applicant(db: Session, user_id: uuid.UUID) -> InternalApplicant | None:
    """The person behind this account, if they may apply: employed (active or on leave)
    and not leaving. None otherwise."""
    row = db.scalars(select(Employee).where(Employee.user_id == user_id)).first()
    if row is None or row.status not in ("active", "on_leave"):
        return None
    leaving = db.scalar(
        select(EmployeeExit.id).where(
            EmployeeExit.employee_id == row.id, EmployeeExit.status.in_(("scheduled", "revoked"))
        )
    )
    if leaving is not None:
        return None
    held = org.primary_position(db, row.id)
    title = None
    if held is not None:
        node = next((n for n in org.list_positions(db) if n.id == held[0]), None)
        title = " — ".join(x for x in (node.title, node.department) if x) if node else None
    return InternalApplicant(
        employee_id=row.id,
        first_name=row.first_name,
        last_name=row.last_name,
        email=row.work_email or row.personal_email or "",
        phone=row.phone or "",
        position=title,
    )


def directory_search(db: Session, actor: Actor, q: str) -> list[Any]:
    """The colleague directory's first page for a search, as the person may see it (ADR
    0041: an agent's lookup). Entries carry no pay, bank or statutory fields."""
    from app.modules.hr import directory  # noqa: PLC0415  (directory imports this module)

    return list(directory.search(db, actor, q=q).entries)


# ------------------------------------------------------------------ agents' drafts (ADR 0041)


def _person_input(values: Mapping[str, Any]) -> PersonInput:
    from pydantic import ValidationError  # noqa: PLC0415

    try:
        return PersonInput(
            first_name=str(values.get("first_name") or ""),
            last_name=str(values.get("last_name") or ""),
            other_names=values.get("other_names") or None,
            work_email=values.get("work_email") or None,
            branch_id=values.get("branch_id") or None,
            status=values.get("status") or None,
        )
    except ValidationError as exc:
        errors = {}
        for problem in exc.errors():
            field = str(problem["loc"][0]) if problem["loc"] else "form"
            errors[field] = (
                "Enter a valid email address." if field == "work_email" else "This is required."
            )
        raise ValidationFailed(field_errors=errors) from None


DIRECTORY_FIELDS = ("first_name", "last_name", "other_names", "work_email", "branch_id", "status")


def create_from_draft(db: Session, actor: Actor, values: Mapping[str, Any]) -> uuid.UUID:
    """A new employee an agent drafted and the person confirmed (ADR 0041): the person
    form's fields, then the classed fields filled in (personal, and any statutory or bank
    fields the person typed). Runs as the person, with their permissions."""
    from app.modules.hr import records  # noqa: PLC0415  (records imports this module)

    employee_id = add_person(db, actor, _person_input(values))
    classed = {
        k: str(v) for k, v in values.items() if k not in DIRECTORY_FIELDS and v not in (None, "")
    }
    if classed:
        records.update_fields(db, actor, employee_id, classed)
    return employee_id


def update_from_draft(
    db: Session, actor: Actor, employee_id: uuid.UUID, values: Mapping[str, Any]
) -> None:
    """Changes an agent drafted to someone's record and the person confirmed."""
    from app.modules.hr import records  # noqa: PLC0415

    row = get_person(db, actor, employee_id)
    directory = {k: v for k, v in values.items() if k in DIRECTORY_FIELDS}
    if directory:
        current = {
            "first_name": row.first_name,
            "last_name": row.last_name,
            "other_names": row.other_names,
            "work_email": row.work_email,
            "branch_id": str(row.branch_id) if row.branch_id else None,
        }
        update_person(db, actor, employee_id, _person_input({**current, **directory}))
    classed = {k: str(v) for k, v in values.items() if k not in DIRECTORY_FIELDS}
    if classed:
        records.update_fields(db, actor, employee_id, classed)


def start_onboarding_for(db: Session, actor: Actor, employee_id: uuid.UUID) -> uuid.UUID:
    """Start someone's onboarding checklist, as HR would from their record."""
    from app.modules.hr import checklists  # noqa: PLC0415

    return checklists.start_onboarding(db, actor, employee_id)


@dataclass(frozen=True, slots=True)
class ClassedField:
    name: str
    label: str
    field_class: str  # personal, statutory, banking
    kind: str  # text, textarea, date, select, email, phone
    choices: tuple[tuple[str, str], ...]


def classed_fields() -> list[ClassedField]:
    """The record's classed fields, for forms built elsewhere (ADR 0041: agents' drafts)."""
    from app.modules.hr import fields  # noqa: PLC0415

    return [
        ClassedField(f.name, f.label, f.field_class.value, f.kind, tuple(f.choices))
        for f in fields.FIELDS
    ]
