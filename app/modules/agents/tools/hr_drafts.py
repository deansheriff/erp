"""HR drafts (ADR 0041, 18b): a new employee, changes to someone's record, a position,
onboarding, a requisition and a job post. Each is only drafted; the person confirms it,
and it runs as them. Bank and statutory fields are blanks the agent never sees."""

import uuid
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ValidationFailed
from app.identity.schemas import Actor
from app.modules.agents.tools import Context, Tool, register
from app.modules.agents.tools.drafting import (
    Choices,
    DraftKind,
    FormField,
    Resolve,
    draft_kind,
    parse_date,
    resolve_choice,
)
from app.modules.hr import service as people
from app.modules.recruitment import service as recruitment
from app.org import service as org

SENSITIVE = {"statutory", "banking"}
DIRECTORY = (
    FormField("first_name", "First name", required=True),
    FormField("last_name", "Last name", required=True),
    FormField("other_names", "Other names"),
    FormField("work_email", "Work email", "email", description="Their work email, if known"),
)


def branches(db: Session) -> list[tuple[str, str]]:
    return [(str(i), name) for i, name in people.branch_choices(db)]


def positions(db: Session) -> list[tuple[str, str]]:
    return [(str(i), label.lstrip("— ")) for i, label in org.position_choices(db)]


def employees(db: Session) -> list[tuple[str, str]]:
    return [(str(i), name) for i, name, _ in people.assignable_people(db)]


def grades(db: Session) -> list[tuple[str, str]]:
    return [(str(g.id), g.name) for g in org.list_reference(db, "grades")]


def departments(db: Session) -> list[tuple[str, str]]:
    return [(str(d.id), d.name) for d in org.list_departments(db)]


def _fixed(choices: tuple[tuple[str, str], ...]) -> Choices:
    def fixed(db: Session) -> list[tuple[str, str]]:
        return list(choices)

    return fixed


def _classed(*, blanks: bool) -> tuple[FormField, ...]:
    out = []
    for f in people.classed_fields():
        sensitive = f.field_class in SENSITIVE
        if sensitive and not blanks:
            continue
        kind = {"phone": "text", "select": "select"}.get(f.kind, f.kind)
        out.append(
            FormField(
                f.name,
                f.label
                if not f.name.startswith("next_of_kin_")
                else f"Next of kin: {f.label.lower()}",
                kind,
                choices=_fixed(f.choices) if f.choices else None,
                blank=sensitive,
                description=(
                    f"{f.label}; one of: {', '.join(label for _, label in f.choices)}"
                    if f.choices
                    else (f"{f.label} (YYYY-MM-DD)" if f.kind == "date" else f.label)
                ),
            )
        )
    return tuple(out)


def _prepare_person(db: Session, values: dict[str, str]) -> list[str]:
    notes = resolve_choice(db, values, "employee_id", employees, "person")
    notes += resolve_choice(db, values, "branch_id", branches, "branch")
    for f in people.classed_fields():
        if f.choices and values.get(f.name):
            notes += resolve_choice(db, values, f.name, _fixed(f.choices), f.label.lower())
    return notes


def _nonblank(values: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in values.items() if v not in (None, "")}


# ------------------------------------------------------------------ a new employee


def _apply_new(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    values = dict(values)
    cv = values.pop("cv_attachment", "")
    cv_file = resolve(cv) if cv else None
    employee_id = people.create_from_draft(db, actor, _nonblank(values))
    if cv_file is not None:
        people.file_cv(db, employee_id, cv_file, title="CV (from an agent's task)")
    return str(employee_id), f"/hr/people/{employee_id}"


NEW_EMPLOYEE = draft_kind(
    DraftKind(
        tool="draft_new_employee",
        noun="New employee",
        fields=(
            *DIRECTORY,
            FormField("branch_id", "Branch", "select", choices=branches, description="Branch name"),
            FormField(
                "cv_attachment",
                "CV to file on their record",
                "attachment",
                description="If a CV was attached to the task, that file's name",
            ),
            *_classed(blanks=True),
        ),
        title=lambda v: f"New employee: {v.get('first_name', '')} {v.get('last_name', '')}".strip(),
        apply=_apply_new,
        prepare=_prepare_person,
        icon="user-plus",
    ),
    description=(
        "Draft a new employee record from details the person gave. Fill only what you were "
        "told; leave the rest empty. Bank and statutory numbers aren't fields here: the "
        "person adds them before confirming. Returns a reference like draft:1 for later drafts."
    ),
    permission="hr.employee.create",
    data_kind="personal_details",
    area="New employees",
)


# ------------------------------------------------------------------ changes to a record

CHANGE_FIELDS = (
    FormField(
        "employee_id",
        "Employee",
        "select",
        required=True,
        choices=employees,
        description="The employee's id from find_people",
    ),
    *(replace(f, required=False) for f in DIRECTORY),
    FormField("branch_id", "Branch", "select", choices=branches, description="Branch name"),
    *_classed(blanks=False),
)


def _apply_changes(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    employee_id = resolve(values.get("employee_id", ""))
    changes = {k: v for k, v in _nonblank(values).items() if k != "employee_id"}
    if not changes:
        raise ValidationFailed(field_errors={"form": "There's nothing to change."})
    people.update_from_draft(db, actor, employee_id, changes)
    return str(employee_id), f"/hr/people/{employee_id}"


def _change_title(values: dict[str, str]) -> str:
    changed = [k for k, v in values.items() if v and k != "employee_id"]
    return f"Change {len(changed)} detail{'s' if len(changed) != 1 else ''} on a record"


EMPLOYEE_CHANGES = draft_kind(
    DraftKind(
        tool="draft_employee_changes",
        noun="Record changes",
        fields=CHANGE_FIELDS,
        title=_change_title,
        apply=_apply_changes,
        prepare=_prepare_person,
        icon="pencil",
    ),
    description=(
        "Draft changes to an employee's record (find them with find_people first). Give "
        "only the fields to change. Pay, bank and statutory details can't be changed here."
    ),
    permission="hr.employee.update",
    data_kind="personal_details",
    area="Employee records",
)


# ------------------------------------------------------------------ a position and onboarding


def _apply_position(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    errors: dict[str, str] = {}
    start = parse_date(values, "start_date", errors) or clock.today()
    if not values.get("position_id"):
        errors["position_id"] = "Choose the position."
    if errors:
        raise ValidationFailed(field_errors=errors)
    employee_id = resolve(values.get("employee_id", ""))
    people.assign_to_position(
        db,
        actor,
        position_id=uuid.UUID(values["position_id"]),
        employee_id=employee_id,
        kind="primary",
        start_date=start,
        end_date=None,
        reason=values.get("reason") or "Drafted by an agent and confirmed",
    )
    return str(employee_id), f"/hr/people/{employee_id}"


POSITION = draft_kind(
    DraftKind(
        tool="draft_position",
        noun="Position",
        fields=(
            FormField(
                "employee_id",
                "Employee",
                "select",
                required=True,
                choices=employees,
                description="An employee id, or draft:N for a new employee drafted earlier",
            ),
            FormField(
                "position_id",
                "Position",
                "select",
                required=True,
                choices=positions,
                description="Position title (see find_positions)",
            ),
            FormField("start_date", "From", "date", description="Start date (YYYY-MM-DD)"),
            FormField("reason", "Reason", description="Why, in a few words"),
        ),
        title=lambda v: "Assign a position",
        apply=_apply_position,
        prepare=lambda db, v: [
            *resolve_choice(db, v, "employee_id", employees, "person"),
            *resolve_choice(db, v, "position_id", positions, "position"),
        ],
        icon="network",
    ),
    description="Draft giving someone their primary position from a date.",
    permission="org.assignment.manage",
    data_kind="directory",
    area="Positions",
)


def _apply_onboarding(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    employee_id = resolve(values.get("employee_id", ""))
    checklist = people.start_onboarding_for(db, actor, employee_id)
    return str(checklist), f"/hr/people/{employee_id}"


ONBOARDING = draft_kind(
    DraftKind(
        tool="draft_onboarding",
        noun="Onboarding",
        fields=(
            FormField(
                "employee_id",
                "Employee",
                "select",
                required=True,
                choices=employees,
                description="An employee id, or draft:N for a new employee drafted earlier",
            ),
        ),
        title=lambda v: "Start onboarding",
        apply=_apply_onboarding,
        prepare=lambda db, v: resolve_choice(db, v, "employee_id", employees, "person"),
        icon="list-checks",
    ),
    description="Draft starting someone's onboarding checklist (from their hire date).",
    permission="hr.checklist.manage",
    data_kind="directory",
    area="Onboarding",
)


# ------------------------------------------------------------------ a requisition and a job post


def _money(values: dict[str, str], key: str, errors: dict[str, str]) -> str:
    text = values.get(key, "").replace(",", "").replace("₦", "").strip()
    if not text:
        return ""
    try:
        Decimal(text)
    except InvalidOperation:
        errors[key] = "Enter an amount in naira."
    return text


def _apply_requisition(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    errors: dict[str, str] = {}
    target = parse_date(values, "target_start", errors)
    low, high = _money(values, "budget_min", errors), _money(values, "budget_max", errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    kind = (
        "existing"
        if values.get("position_id")
        else ("new" if values.get("new_title") else "standalone")
    )
    data = recruitment.RequisitionInput(
        kind=kind,
        position_id=values.get("position_id", ""),
        new_title=values.get("new_title", ""),
        department_id=values.get("department_id", ""),
        grade_id=values.get("grade_id", ""),
        branch_id=values.get("branch_id", ""),
        parent_id=values.get("parent_id", ""),
        title=values.get("title", ""),
        openings=values.get("openings") or "1",
        hiring_manager_id=values.get("hiring_manager_id", ""),
        reason=values.get("reason", ""),
        target_start=target,
        budget_min=low,
        budget_max=high,
    )
    requisition_id = recruitment.raise_requisition(db, actor, data)
    return str(requisition_id), f"/hr/recruitment/requisitions/{requisition_id}"


REQUISITION = draft_kind(
    DraftKind(
        tool="draft_requisition",
        noun="Requisition",
        fields=(
            FormField(
                "position_id",
                "Vacant position",
                "select",
                choices=positions,
                description="A vacant position's title, when hiring into one",
            ),
            FormField(
                "new_title",
                "New position: title",
                description="For a position that doesn't exist yet: its title",
            ),
            FormField(
                "department_id",
                "New position: department",
                "select",
                choices=departments,
                description="The new position's department",
            ),
            FormField(
                "grade_id",
                "New position: grade",
                "select",
                choices=grades,
                description="The new position's grade (look at similar positions)",
            ),
            FormField(
                "branch_id",
                "New position: branch",
                "select",
                choices=branches,
                description="The new position's branch",
            ),
            FormField(
                "parent_id",
                "New position: reports to",
                "select",
                choices=positions,
                description="The position the new one reports to",
            ),
            FormField(
                "title",
                "Title (standalone only)",
                description="Only for a standalone requisition with no position",
            ),
            FormField("openings", "Openings", "number"),
            FormField(
                "hiring_manager_id",
                "Hiring manager",
                "select",
                choices=employees,
                description="The hiring manager's name",
            ),
            FormField("reason", "Reason", "textarea", required=True),
            FormField("target_start", "Target start", "date", description="YYYY-MM-DD"),
            FormField("budget_min", "Budget from (a month)", "number"),
            FormField("budget_max", "Budget to (a month)", "number"),
        ),
        title=lambda v: (
            f"Requisition: {v.get('new_title') or v.get('title') or 'a vacant position'}"
            + (" (new position)" if v.get("new_title") else "")
        ),
        apply=_apply_requisition,
        prepare=lambda db, v: [
            *resolve_choice(db, v, "position_id", positions, "position"),
            *resolve_choice(db, v, "department_id", departments, "department"),
            *resolve_choice(db, v, "grade_id", grades, "grade"),
            *resolve_choice(db, v, "branch_id", branches, "branch"),
            *resolve_choice(db, v, "parent_id", positions, "position it reports to"),
            *resolve_choice(db, v, "hiring_manager_id", employees, "hiring manager"),
        ],
        icon="briefcase",
    ),
    description=(
        "Draft a requisition (a request to hire): into a vacant position, for a new position "
        "(give new_title with its department, grade, branch and who it reports to; approving "
        "creates the position), or standalone. Confirming sends it for an HR Manager's "
        "approval. Put the monthly pay the person gave in budget_min/budget_max."
    ),
    permission="recruitment.requisition.raise",
    data_kind="business_records",
    area="Requisitions",
)


def _apply_job(
    db: Session, actor: Actor, values: dict[str, str], resolve: Resolve
) -> tuple[str | None, str | None]:
    errors: dict[str, str] = {}
    closing = parse_date(values, "closing_date", errors)
    low, high = _money(values, "salary_min", errors), _money(values, "salary_max", errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    data = recruitment.JobInput(
        title=values.get("title", ""),
        department_id=values.get("department_id", ""),
        location=values.get("location", "") or "remote",
        employment_type=values.get("employment_type") or "Full-time",
        work_pattern=values.get("work_pattern") or "on_site",
        openings=values.get("openings") or "1",
        closing_date=closing,
        description=values.get("description", ""),
        salary_min=low,
        salary_max=high,
        show_salary=False,
        internal_only=values.get("internal_only", "").lower() in ("yes", "true", "1"),
        criteria=values.get("criteria", ""),
    )
    job_id = recruitment.save_job_draft(db, actor, data)
    return str(job_id), f"/hr/recruitment/jobs/{job_id}"


def _locations(db: Session) -> list[tuple[str, str]]:
    return [*branches(db), ("remote", "Remote")]


JOB_POST = draft_kind(
    DraftKind(
        tool="draft_job_post",
        noun="Job post",
        fields=(
            FormField("title", "Job title", required=True),
            FormField(
                "department_id",
                "Department",
                "select",
                choices=departments,
                description="Department name",
            ),
            FormField(
                "location",
                "Location",
                "select",
                choices=_locations,
                description="Branch name, or Remote",
            ),
            FormField("employment_type", "Employment type", description="e.g. Full-time"),
            FormField(
                "work_pattern",
                "Work pattern",
                "select",
                choices=lambda db: [
                    ("on_site", "On-site"),
                    ("hybrid", "Hybrid"),
                    ("remote", "Remote"),
                ],
            ),
            FormField("openings", "Openings", "number"),
            FormField("closing_date", "Closing date", "date", description="YYYY-MM-DD"),
            FormField(
                "description",
                "Description",
                "textarea",
                required=True,
                description=(
                    "The job description in Markdown: about the role, responsibilities, "
                    "requirements. Never age, sex, religion, ethnicity, state of origin, "
                    "marital status or disability."
                ),
            ),
            FormField("salary_min", "Salary from (a month)", "number"),
            FormField("salary_max", "Salary to (a month)", "number"),
            FormField("internal_only", "Staff only (yes/no)"),
            FormField("criteria", "Scorecard criteria (one a line)", "textarea"),
        ),
        title=lambda v: f"Job post: {v.get('title', '')}",
        apply=_apply_job,
        prepare=lambda db, v: [
            *resolve_choice(db, v, "department_id", departments, "department"),
            *resolve_choice(db, v, "location", _locations, "location"),
            *resolve_choice(
                db,
                v,
                "work_pattern",
                lambda _db: [("on_site", "On-site"), ("hybrid", "Hybrid"), ("remote", "Remote")],
                "work pattern",
            ),
        ],
        icon="megaphone",
    ),
    description=(
        "Draft a job post. Confirming saves it as a draft job; HR adds screening questions "
        "and publishes it."
    ),
    permission="recruitment.job.manage",
    data_kind="business_records",
    area="Job posts",
)


# ------------------------------------------------------------------ finding positions


def _find_positions(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    wanted = str(args.get("query") or "").strip().lower()
    vacant = org.vacant_positions(ctx.db)
    nodes = org.list_positions(ctx.db)
    holders = people.names(ctx.db, {n.holder.employee_id for n in nodes if n.holder})
    rows = []
    for n in nodes:
        label = " ".join(x for x in (n.title, n.department, n.branch) if x)
        if wanted and wanted not in label.lower():
            continue
        rows.append(
            {
                "id": str(n.id),
                "title": n.title,
                "department": n.department,
                "branch": n.branch,
                "vacant": n.id in vacant,
                "holder": holders.get(n.holder.employee_id) if n.holder else None,
            }
        )
    return {"positions": rows[:40], "today": clock.today().isoformat()}


register(
    Tool(
        name="find_positions",
        description=(
            "Search positions in the org chart by title, department or branch; shows "
            "whether each is vacant."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Words to search for; empty for all."}
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        permission="org.structure.read",
        kind="directory",
        area="Positions",
        label=lambda a: (
            f"Searched positions for “{a.get('query', '')}”"
            if a.get("query")
            else "Listed positions"
        ),
        run=_find_positions,
    )
)
