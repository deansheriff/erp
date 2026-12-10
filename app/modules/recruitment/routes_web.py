"""Recruitment web routes (ADR 0040): requisitions (raise, approve or reject), jobs with
their screening questions (write, publish, close), the settings, the applicants and the
board, interviews and scorecards, and offers (draft, approve or send back, extend). Routes
translate forms and render; the services do the work."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login, screen
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.hr import service as hr_people
from app.modules.recruitment import (
    careers,
    common,
    interviews,
    jobs,
    keeping,
    offers,
    pipeline,
    reports,
    requisitions,
    setup,
)
from app.modules.recruitment.jobs import JobInput, QuestionInput
from app.modules.recruitment.models import QUESTION_KINDS, WORK_PATTERNS
from app.modules.recruitment.requisitions import RequisitionInput
from app.web.access import require_actor
from app.web.forms import all_fields, parse_day
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
DomainProblem = ValidationFailed | Conflict | PermissionDenied
BASE = "/hr/recruitment"
NOTICES = {
    "draft": "Draft saved. Send it for approval when it's ready.",
    "sent": "Sent for approval. An HR Manager will decide it in their inbox.",
    "approved": "Approved. HR can now write the job.",
    "rejected": "Rejected. Whoever raised it has been told why.",
    "cancelled": "Requisition cancelled.",
    "job": "Job saved.",
    "published": "Published. Public jobs appear on the careers page.",
    "closed": "Job closed. Its applicants are kept.",
    "question": "Question saved.",
    "removed": "Question removed.",
    "saved": "Settings saved.",
}
SETTINGS_LISTS = ("rejection_reasons", "scorecard_criteria", "employment_types")


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: DomainProblem) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _tabs(db: Session, actor: Actor, active: str) -> dict[str, Any]:
    """The sub-navigation: Jobs, Requisitions and Settings, as this person may use them."""
    shown = []
    if common.can(db, actor, common.JOBS):
        shown.append(("jobs", "Jobs", f"{BASE}/jobs"))
    if common.can(db, actor, common.RAISE):
        shown.append(("requisitions", "Requisitions", f"{BASE}/requisitions"))
    if common.can(db, actor, common.JOBS):
        shown.append(("reports", "Reports", f"{BASE}/reports"))
    if common.can(db, actor, common.SETTINGS):
        shown.append(("settings", "Settings", f"{BASE}/settings"))
    return {"subnav": shown, "subnav_active": active}


def _shell(db: Session, actor: Actor, *crumbs: str) -> Any:
    return build_shell(
        db,
        actor,
        active_module="hr",
        active_section="Recruitment",
        crumbs=["HR", "Recruitment", *crumbs],
    )


def _labels() -> dict[str, Any]:
    return {
        "kind_labels": common.KIND_LABELS,
        "req_labels": common.REQUISITION_LABELS,
        "req_tones": common.REQUISITION_TONES,
        "job_labels": common.JOB_LABELS,
        "job_tones": common.JOB_TONES,
        "pattern_labels": common.PATTERN_LABELS,
        "question_labels": common.QUESTION_LABELS,
    }


@router.get(BASE, response_class=RedirectResponse)
@requires("recruitment.requisition.raise")
def recruitment_home(db: Db, actor: CurrentActor) -> Response:
    target = "jobs" if common.can(db, actor, common.JOBS) else "requisitions"
    return _see_other(f"{BASE}/{target}")


# ------------------------------------------------------------------ requisitions


@router.get(f"{BASE}/requisitions", response_class=HTMLResponse)
@requires("recruitment.requisition.raise")
@screen("recruitment.requisitions")
def requisitions_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "waiting",
    department: str = "",
    branch: str = "",
    raised_by: str = "",
    notice: str = "",
) -> HTMLResponse:
    tab = tab if tab in requisitions.TABS else "waiting"
    rows = requisitions.list_requisitions(
        db,
        actor,
        tab=tab,
        department_id=common.uuid_or_none(department),
        branch_id=common.uuid_or_none(branch),
        raised_by=common.uuid_or_none(raised_by),
    )
    choices = requisitions.choices(db, actor)
    everyone = requisitions.list_requisitions(db, actor, tab="all")
    raisers = sorted({(r.req.raised_by, r.raised_by) for r in everyone}, key=lambda p: p[1])
    waiting_count = sum(1 for r in everyone if r.req.status == "submitted")
    context = {
        "shell": _shell(db, actor, "Requisitions"),
        "rows": rows,
        "tiles": requisitions.summary(db, actor),
        "drafts": requisitions.drafts(db, actor),
        "tab": tab,
        "waiting_count": waiting_count,
        "filters": {"department": department, "branch": branch, "raised_by": raised_by},
        "departments": choices.departments,
        "branches": choices.branches,
        "raisers": raisers,
        "notice": NOTICES.get(notice),
        "page_title": "Job requisitions",
        **_tabs(db, actor, "requisitions"),
        **_labels(),
    }
    return _render(request, "recruitment/requisitions.html", context)


def _requisition_input(f: dict[str, str]) -> RequisitionInput:
    return RequisitionInput(
        kind=f.get("kind", ""),
        position_id=f.get("position_id", ""),
        new_title=f.get("new_title", ""),
        department_id=f.get("department_id", ""),
        grade_id=f.get("grade_id", ""),
        branch_id=f.get("branch_id", ""),
        parent_id=f.get("parent_id", ""),
        title=f.get("title", ""),
        openings=f.get("openings", "1"),
        hiring_manager_id=f.get("hiring_manager_id", ""),
        reason=f.get("reason", ""),
        target_start=parse_day(f.get("target_start")),
        budget_min=f.get("budget_min", ""),
        budget_max=f.get("budget_max", ""),
    )


def _form_context(
    db: Session, actor: Actor, *, requisition: Any = None, values: dict[str, Any], **extra: Any
) -> dict[str, Any]:
    me = common.me(db, actor)
    return {
        "shell": _shell(db, actor, "Requisitions", requisition.number if requisition else "New"),
        "choices": requisitions.choices(db, actor),
        "requisition": requisition,
        "values": {
            "kind": "existing",
            "openings": "1",
            "hiring_manager_id": str(me or ""),
            **values,
        },
        "errors": {},
        "page_title": "Raise a requisition",
        **_tabs(db, actor, "requisitions"),
        **_labels(),
        **extra,
    }


@router.get(f"{BASE}/requisitions/new", response_class=HTMLResponse)
@requires("recruitment.requisition.raise")
@screen("recruitment.requisition_form")
def new_requisition(request: Request, db: Db, actor: CurrentActor) -> HTMLResponse:
    return _render(
        request, "recruitment/requisition_form.html", _form_context(db, actor, values={})
    )


@router.post(f"{BASE}/requisitions/new", response_class=HTMLResponse)
@requires("recruitment.requisition.raise")
@screen("recruitment.requisition_form")
def create_requisition(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    send = f.get("then") == "send"
    try:
        with db.begin_nested():
            rid = requisitions.save(db, actor, None, _requisition_input(f), submit=send)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _form_context(db, actor, values=f, errors=_errors(exc))
        return _render(request, "recruitment/requisition_form.html", context, 422)
    return _see_other(f"{BASE}/requisitions/{rid}?notice={'sent' if send else 'draft'}")


def _requisition_values(r: Any) -> dict[str, Any]:
    return {
        "kind": r.kind,
        "position_id": str(r.position_id or ""),
        "new_title": r.new_title or "",
        "department_id": str(r.department_id or ""),
        "grade_id": str(r.new_grade_id or ""),
        "branch_id": str(r.new_branch_id or ""),
        "parent_id": str(r.new_parent_id or ""),
        "title": r.title if r.kind == "standalone" else "",
        "openings": str(r.openings),
        "hiring_manager_id": str(r.hiring_manager_id or ""),
        "reason": r.reason,
        "target_start": r.target_start.isoformat() if r.target_start else "",
        "budget_min": f"{r.budget_min:f}" if r.budget_min is not None else "",
        "budget_max": f"{r.budget_max:f}" if r.budget_max is not None else "",
    }


@router.get(f"{BASE}/requisitions/{{requisition_id:uuid}}/edit", response_class=HTMLResponse)
@requires("recruitment.requisition.raise")
@screen("recruitment.requisition_form")
def edit_requisition(
    request: Request, db: Db, actor: CurrentActor, requisition_id: uuid.UUID
) -> HTMLResponse:
    view = requisitions.get(db, actor, requisition_id)
    if not view.can_edit:
        raise NotFound()
    context = _form_context(db, actor, requisition=view.req, values=_requisition_values(view.req))
    return _render(request, "recruitment/requisition_form.html", context)


@router.post(f"{BASE}/requisitions/{{requisition_id:uuid}}/edit", response_class=HTMLResponse)
@requires("recruitment.requisition.raise")
@screen("recruitment.requisition_form")
def update_requisition(
    request: Request, db: Db, actor: CurrentActor, requisition_id: uuid.UUID, f: Fields
) -> Response:
    view = requisitions.get(db, actor, requisition_id)
    send = f.get("then") == "send"
    try:
        with db.begin_nested():
            requisitions.save(db, actor, requisition_id, _requisition_input(f), submit=send)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _form_context(db, actor, requisition=view.req, values=f, errors=_errors(exc))
        return _render(request, "recruitment/requisition_form.html", context, 422)
    return _see_other(f"{BASE}/requisitions/{requisition_id}?notice={'sent' if send else 'draft'}")


def _requisition_context(
    db: Session, actor: Actor, requisition_id: uuid.UUID, **extra: Any
) -> dict[str, Any]:
    view = requisitions.get(db, actor, requisition_id)
    return {
        "shell": _shell(db, actor, "Requisitions", view.req.number),
        "v": view,
        "r": view.req,
        "values": {},
        "errors": {},
        "notice": None,
        "page_title": f"{view.req.number} · {view.req.title}",
        **_tabs(db, actor, "requisitions"),
        **_labels(),
        **extra,
    }


@router.get(f"{BASE}/requisitions/{{requisition_id:uuid}}", response_class=HTMLResponse)
@requires("recruitment.requisition.raise")
@screen("recruitment.requisition")
def requisition_page(
    request: Request, db: Db, actor: CurrentActor, requisition_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    context = _requisition_context(db, actor, requisition_id, notice=NOTICES.get(notice))
    return _render(request, "recruitment/requisition.html", context)


@router.post(f"{BASE}/requisitions/{{requisition_id:uuid}}/decide", response_class=HTMLResponse)
@requires("recruitment.requisition.approve")
@screen("recruitment.requisition")
def decide_requisition(
    request: Request, db: Db, actor: CurrentActor, requisition_id: uuid.UUID, f: Fields
) -> Response:
    approve = f.get("decision") == "approve"
    try:
        with db.begin_nested():
            requisitions.decide(db, actor, requisition_id, approve=approve, note=f.get("note", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _requisition_context(
            db, actor, requisition_id, values=f, errors=_errors(exc), rejecting=not approve
        )
        return _render(request, "recruitment/requisition.html", context, 422)
    notice = "approved" if approve else "rejected"
    return _see_other(f"{BASE}/requisitions/{requisition_id}?notice={notice}")


@router.post(f"{BASE}/requisitions/{{requisition_id:uuid}}/cancel", response_class=HTMLResponse)
@requires("recruitment.requisition.raise")
@screen("recruitment.requisition")
def cancel_requisition(
    request: Request, db: Db, actor: CurrentActor, requisition_id: uuid.UUID
) -> Response:
    try:
        with db.begin_nested():
            requisitions.cancel(db, actor, requisition_id)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _requisition_context(db, actor, requisition_id, errors=_errors(exc))
        return _render(request, "recruitment/requisition.html", context, 422)
    return _see_other(f"{BASE}/requisitions/{requisition_id}?notice=cancelled")


# ------------------------------------------------------------------ jobs


@router.get(f"{BASE}/jobs", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.jobs")
def jobs_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "published",
    q: str = "",
    department: str = "",
    location: str = "",
    type: str = "",
) -> HTMLResponse:
    tab = tab if tab in jobs.TABS else "published"
    context = {
        "shell": _shell(db, actor, "Jobs"),
        "rows": jobs.list_jobs(
            db,
            actor,
            tab=tab,
            search=q,
            department_id=common.uuid_or_none(department),
            location=location,
            employment_type=type,
        ),
        "counts": jobs.tab_counts(db, actor),
        "tab": tab,
        "filters": {"q": q, "department": department, "location": location, "type": type},
        "waiting_jobs": requisitions.approved_without_job(db),
        **jobs.job_choices(db),
        "page_title": "Jobs",
        **_tabs(db, actor, "jobs"),
        **_labels(),
    }
    return _render(request, "recruitment/jobs.html", context)


def _job_input(f: dict[str, str]) -> JobInput:
    return JobInput(
        title=f.get("title", ""),
        department_id=f.get("department_id", ""),
        location=f.get("location", ""),
        employment_type=f.get("employment_type", ""),
        work_pattern=f.get("work_pattern", ""),
        openings=f.get("openings", "1"),
        closing_date=parse_day(f.get("closing_date")),
        description=f.get("description", ""),
        salary_min=f.get("salary_min", ""),
        salary_max=f.get("salary_max", ""),
        show_salary=f.get("show_salary") == "on",
        internal_only=f.get("internal_only") == "on",
        criteria=f.get("criteria", ""),
    )


def _job_context(
    db: Session,
    actor: Actor,
    *,
    view: jobs.View | None,
    values: dict[str, Any],
    requisition_id: uuid.UUID | None = None,
    **extra: Any,
) -> dict[str, Any]:
    job = view.job if view else None
    can_draft = common.can(db, actor, "assistant.hiring.draft")
    return {
        "shell": _shell(db, actor, "Jobs", job.title if job else "New job"),
        "view": view,
        "job": job,
        "requisition_id": requisition_id,
        "values": values,
        "errors": {},
        "q_values": {},
        "q_errors": {},
        "editing": None,
        "notice": None,
        "assistant_link": (
            f"/assistant/hiring?position_id={job.position_id}"
            if job and job.position_id and can_draft
            else None
        ),
        "kinds": QUESTION_KINDS,
        "patterns": WORK_PATTERNS,
        **jobs.job_choices(db),
        "page_title": job.title if job else "New job",
        **_tabs(db, actor, "jobs"),
        **_labels(),
        **extra,
    }


@router.get(f"{BASE}/jobs/new", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def new_job(request: Request, db: Db, actor: CurrentActor, requisition: str = "") -> HTMLResponse:
    rid = common.uuid_or_none(requisition)
    values = jobs.defaults(db, actor, rid)
    context = _job_context(db, actor, view=None, values=values, requisition_id=rid)
    return _render(request, "recruitment/job_form.html", context)


@router.post(f"{BASE}/jobs/new", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def create_job(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    rid = common.uuid_or_none(f.get("requisition_id"))
    try:
        with db.begin_nested():
            job_id = jobs.save(db, actor, None, _job_input(f), requisition_id=rid)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _job_context(
            db, actor, view=None, values=f, requisition_id=rid, errors=_errors(exc)
        )
        return _render(request, "recruitment/job_form.html", context, 422)
    return _see_other(f"{BASE}/jobs/{job_id}?notice=job")


@router.get(f"{BASE}/jobs/{{job_id:uuid}}", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def job_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    job_id: uuid.UUID,
    notice: str = "",
    question: str = "",
) -> HTMLResponse:
    view = jobs.get(db, actor, job_id)
    editing = next((q for q in view.questions if str(q.id) == question), None)
    context = _job_context(
        db,
        actor,
        view=view,
        values=jobs.form_values(view.job),
        notice=NOTICES.get(notice),
        editing=editing,
        q_values=_question_values(editing) if editing else {},
    )
    return _render(request, "recruitment/job_form.html", context)


@router.post(f"{BASE}/jobs/{{job_id:uuid}}", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def save_job(
    request: Request, db: Db, actor: CurrentActor, job_id: uuid.UUID, f: Fields
) -> Response:
    then = f.get("then", "")
    try:
        with db.begin_nested():
            jobs.save(db, actor, job_id, _job_input(f))
            if then == "publish":
                jobs.publish(db, actor, job_id)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        view = jobs.get(db, actor, job_id)
        context = _job_context(db, actor, view=view, values=f, errors=_errors(exc))
        return _render(request, "recruitment/job_form.html", context, 422)
    return _see_other(f"{BASE}/jobs/{job_id}?notice={'published' if then == 'publish' else 'job'}")


@router.post(f"{BASE}/jobs/{{job_id:uuid}}/close", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def close_job(request: Request, db: Db, actor: CurrentActor, job_id: uuid.UUID) -> Response:
    try:
        with db.begin_nested():
            jobs.close(db, actor, job_id)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        view = jobs.get(db, actor, job_id)
        context = _job_context(
            db, actor, view=view, values=jobs.form_values(view.job), errors=_errors(exc)
        )
        return _render(request, "recruitment/job_form.html", context, 422)
    return _see_other(f"{BASE}/jobs/{job_id}?notice=closed")


def _question_input(f: dict[str, str]) -> QuestionInput:
    return QuestionInput(
        text=f.get("q_text", ""),
        kind=f.get("q_kind", ""),
        choices=f.get("q_choices", ""),
        required=f.get("q_required") == "on",
        hr_only=f.get("q_hr_only") == "on",
        knockout_answer=f.get("q_knockout_answer", ""),
        knockout_choices=f.get("q_knockout_choices", ""),
        knockout_below=f.get("q_knockout_below", ""),
    )


def _question_values(q: Any) -> dict[str, Any]:
    knockout = q.knockout or {}
    return {
        "q_text": q.text,
        "q_kind": q.kind,
        "q_choices": "\n".join(q.choices),
        "q_required": q.required,
        "q_hr_only": q.hr_only,
        "q_knockout_answer": knockout.get("answer", ""),
        "q_knockout_choices": "\n".join(knockout.get("answers", [])),
        "q_knockout_below": knockout.get("below", ""),
    }


@router.post(f"{BASE}/jobs/{{job_id:uuid}}/questions", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def save_question(
    request: Request, db: Db, actor: CurrentActor, job_id: uuid.UUID, f: Fields
) -> Response:
    question_id = common.uuid_or_none(f.get("question_id"))
    try:
        with db.begin_nested():
            jobs.save_question(db, actor, job_id, question_id, _question_input(f))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        view = jobs.get(db, actor, job_id)
        editing = next((q for q in view.questions if q.id == question_id), None)
        context = _job_context(
            db,
            actor,
            view=view,
            values=jobs.form_values(view.job),
            q_values={
                **f,
                "q_required": f.get("q_required") == "on",
                "q_hr_only": f.get("q_hr_only") == "on",
            },
            q_errors=_errors(exc),
            editing=editing,
        )
        return _render(request, "recruitment/job_form.html", context, 422)
    return _see_other(f"{BASE}/jobs/{job_id}?notice=question#questions")


@router.post(
    f"{BASE}/jobs/{{job_id:uuid}}/questions/{{question_id:uuid}}/delete",
    response_class=HTMLResponse,
)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def delete_question(
    request: Request, db: Db, actor: CurrentActor, job_id: uuid.UUID, question_id: uuid.UUID
) -> Response:
    try:
        with db.begin_nested():
            jobs.delete_question(db, actor, job_id, question_id)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        view = jobs.get(db, actor, job_id)
        context = _job_context(
            db, actor, view=view, values=jobs.form_values(view.job), q_errors=_errors(exc)
        )
        return _render(request, "recruitment/job_form.html", context, 422)
    return _see_other(f"{BASE}/jobs/{job_id}?notice=removed#questions")


@router.post(
    f"{BASE}/jobs/{{job_id:uuid}}/questions/{{question_id:uuid}}/move",
    response_class=HTMLResponse,
)
@requires("recruitment.job.manage")
@screen("recruitment.job_form")
def move_question(
    request: Request,
    db: Db,
    actor: CurrentActor,
    job_id: uuid.UUID,
    question_id: uuid.UUID,
    f: Fields,
) -> Response:
    try:
        with db.begin_nested():
            jobs.move_question(db, actor, job_id, question_id, up=f.get("direction") == "up")
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        view = jobs.get(db, actor, job_id)
        context = _job_context(
            db, actor, view=view, values=jobs.form_values(view.job), q_errors=_errors(exc)
        )
        return _render(request, "recruitment/job_form.html", context, 422)
    return _see_other(f"{BASE}/jobs/{job_id}#questions")


# ------------------------------------------------------------------ settings


def _settings_context(db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    row = setup.get(db, actor)
    return {
        "shell": _shell(db, actor, "Settings"),
        "s": row,
        "values": {},
        "errors": {},
        "section": None,
        "notice": None,
        "fixed_before": common.FIXED_BEFORE,
        "fixed_after": common.FIXED_AFTER,
        "fixed_closed": common.FIXED_CLOSED,
        "page_title": "Recruitment settings",
        **_tabs(db, actor, "settings"),
        **extra,
    }


@router.get(f"{BASE}/settings", response_class=HTMLResponse)
@requires("recruitment.settings.manage")
@screen("recruitment.settings")
def settings_page(request: Request, db: Db, actor: CurrentActor, notice: str = "") -> HTMLResponse:
    context = _settings_context(db, actor, notice=NOTICES.get(notice))
    return _render(request, "recruitment/settings.html", context)


def _rows(f: dict[str, str]) -> list[tuple[str, str]]:
    """A list setting's rows from the form: (key, text) in order, applying a remove or a
    move button and appending the new row."""
    count = int(f.get("count", "0") or 0) if (f.get("count", "0") or "0").isdigit() else 0
    rows = [(f.get(f"key_{i}", ""), f.get(f"item_{i}", "")) for i in range(min(count, 50))]
    remove = f.get("remove", "")
    if remove.isdigit() and int(remove) < len(rows):
        rows.pop(int(remove))
    move = f.get("move", "")
    if ":" in move:
        index_text, direction = move.split(":", 1)
        if index_text.isdigit():
            i = int(index_text)
            j = i - 1 if direction == "up" else i + 1
            if 0 <= i < len(rows) and 0 <= j < len(rows):
                rows[i], rows[j] = rows[j], rows[i]
    if f.get("item_new", "").strip():
        rows.append(("", f["item_new"]))
    return rows


@router.post(f"{BASE}/settings/{{section}}", response_class=HTMLResponse)
@requires("recruitment.settings.manage")
@screen("recruitment.settings")
def save_settings(
    request: Request, db: Db, actor: CurrentActor, section: str, f: Fields
) -> Response:
    try:
        with db.begin_nested():
            if section == "stages":
                setup.save_stages(db, actor, _rows(f))
            elif section in SETTINGS_LISTS:
                setup.save_list(db, actor, section, [text for _, text in _rows(f)])
            elif section == "rejection":
                setup.save_rejection_delay(db, actor, f.get("rejection_delay_days", ""))
            elif section == "offers":
                setup.save_offers(
                    db, actor, f.get("offer_expiry_days", ""), f.get("probation_months", "")
                )
            elif section == "keeping":
                setup.save_keeping(
                    db, actor, f.get("keep_months", ""), f.get("keep_pool_months", "")
                )
            elif section == "careers":
                setup.save_careers(
                    db,
                    actor,
                    intro=f.get("careers_intro", ""),
                    privacy_notice=f.get("privacy_notice", ""),
                    rate_limit=f.get("rate_limit_per_hour", ""),
                    cv_max_mb=f.get("cv_max_mb", ""),
                )
            else:
                raise NotFound()
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _settings_context(db, actor, values=f, errors=_errors(exc), section=section)
        return _render(request, "recruitment/settings.html", context, 422)
    return _see_other(f"{BASE}/settings?notice=saved#{section}")


# ------------------------------------------------------------------ the pipeline (17c)

PIPELINE_NOTICES = {
    "moved": "Moved.",
    "rejected": "Rejected. The rejection email goes after the delay unless it's held.",
    "withdrawn": "Marked withdrawn.",
    "note": "Note added.",
    "held": "Rejection email held. It won't be sent.",
    "released": "Rejection email will be sent at its time.",
    "edited": "Rejection email changed.",
    "bulk": "Applicants moved.",
    "need_reason": "Choose a reason before rejecting.",
    "erased": "Candidate erased. Only an anonymous count stays for the report.",
}


def _pipeline_labels(db: Session) -> dict[str, Any]:
    return {
        "stage_labels": pipeline.stage_labels(db),
        "status_labels": pipeline.STATUS_LABELS,
        "status_tones": pipeline.STATUS_TONES,
        "source_labels": pipeline.SOURCE_LABELS,
        "reasons": common.settings(db).rejection_reasons,
        "movable": pipeline.movable_stages(db),
    }


@router.get(f"{BASE}/jobs/{{job_id:uuid}}/applicants", response_class=HTMLResponse)
@requires("recruitment.applicant.read")
@screen("recruitment.applicants")
def applicants_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    job_id: uuid.UUID,
    view: str = "list",
    tab: str = "all",
    q: str = "",
    pool: str = "",
    notice: str = "",
) -> HTMLResponse:
    job, rows = pipeline.applicants(db, actor, job_id, tab=tab, search=q, pool_only=pool == "1")
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Jobs", job.title),
        "job": job,
        "rows": rows,
        "counts": pipeline.counts(db, job.id),
        "view": "board" if view == "board" else "list",
        "tab": tab,
        "filters": {"q": q, "pool": pool},
        "can_move": pipeline.can(db, actor, pipeline.MOVE, job),
        "can_edit_job": common.can(db, actor, common.JOBS),
        "notice": PIPELINE_NOTICES.get(notice),
        "errors": {},
        "page_title": f"{job.title} — applicants",
        **_pipeline_labels(db),
        **_labels(),
        **_tabs(db, actor, "jobs"),
    }
    if context["view"] == "board":
        _, context["columns"], context["closed"] = pipeline.board(db, actor, job_id)
    return _render(request, "recruitment/applicants.html", context)


@router.post(f"{BASE}/jobs/{{job_id:uuid}}/applicants/move", response_class=HTMLResponse)
@requires("recruitment.applicant.move")
@screen("recruitment.applicants")
def move_applicants(
    request: Request, db: Db, actor: CurrentActor, job_id: uuid.UUID, f: Fields
) -> Response:
    ids = [i for k in f if k.startswith("app_") and (i := common.uuid_or_none(k[4:]))]
    to, reason = f.get("to", ""), f.get("reason", "")
    if to == "rejected" and reason not in common.settings(db).rejection_reasons:
        return _see_other(f"{BASE}/jobs/{job_id}/applicants?notice=need_reason")
    with db.begin_nested():
        pipeline.move_many(db, actor, ids, to=to, reason=reason)
    return _see_other(f"{BASE}/jobs/{job_id}/applicants?view={f.get('view', 'list')}&notice=bulk")


def _sees_offers(db: Session, actor: Actor) -> bool:
    return common.can(db, actor, offers.DRAFT) or common.can(db, actor, offers.APPROVE)


def _candidate_context(
    db: Session, actor: Actor, application_id: uuid.UUID, **extra: Any
) -> dict[str, Any]:
    c = pipeline.candidate(db, actor, application_id)
    return {
        "shell": _shell(db, actor, "Jobs", c.job.title, f"{c.app.first_name} {c.app.last_name}"),
        "c": c,
        "a": c.app,
        "values": {},
        "errors": {},
        "notice": None,
        "editing_email": False,
        "interviews": interviews.for_application(db, actor, application_id),
        "can_book": interviews.can_manage(db, actor, c.job) and c.app.status == "active",
        "offers": offers.for_application(db, application_id) if _sees_offers(db, actor) else [],
        "can_offer": common.can(db, actor, offers.DRAFT)
        and c.app.status == "active"
        and not any(o.status in offers.OPEN for o in offers.for_application(db, application_id)),
        "offer_labels": offers.STATUS_LABELS,
        "offer_tones": offers.STATUS_TONES,
        "can_erase": common.can(db, actor, keeping.ERASE),
        "mode_labels": interviews.MODE_LABELS,
        "page_title": f"{c.app.first_name} {c.app.last_name}",
        **_pipeline_labels(db),
        **_labels(),
        **_tabs(db, actor, "jobs"),
        **extra,
    }


@router.get(f"{BASE}/applicants/{{application_id:uuid}}", response_class=HTMLResponse)
@requires("recruitment.applicant.read")
@screen("recruitment.candidate")
def candidate_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    application_id: uuid.UUID,
    notice: str = "",
    edit: str = "",
) -> HTMLResponse:
    context = _candidate_context(
        db,
        actor,
        application_id,
        notice=PIPELINE_NOTICES.get(notice),
        editing_email=edit == "email",
    )
    return _render(request, "recruitment/candidate.html", context)


def _candidate_action(
    request: Request,
    db: Session,
    actor: Actor,
    application_id: uuid.UUID,
    f: dict[str, str],
    action: Any,
    notice: str,
    **extra: Any,
) -> Response:
    try:
        with db.begin_nested():
            action()
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _candidate_context(
            db, actor, application_id, values=f, errors=_errors(exc), **extra
        )
        return _render(request, "recruitment/candidate.html", context, 422)
    return _see_other(f"{BASE}/applicants/{application_id}?notice={notice}")


@router.post(f"{BASE}/applicants/{{application_id:uuid}}/move", response_class=HTMLResponse)
@requires("recruitment.applicant.move")
@screen("recruitment.candidate")
def move_candidate(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> Response:
    to = f.get("to", "")
    notice = to if to in ("rejected", "withdrawn") else "moved"
    return _candidate_action(
        request,
        db,
        actor,
        application_id,
        f,
        lambda: pipeline.move(db, actor, application_id, to=to, reason=f.get("reason", "")),
        notice,
    )


@router.post(f"{BASE}/applicants/{{application_id:uuid}}/notes", response_class=HTMLResponse)
@requires("recruitment.applicant.read")
@screen("recruitment.candidate")
def add_candidate_note(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> Response:
    return _candidate_action(
        request,
        db,
        actor,
        application_id,
        f,
        lambda: pipeline.add_note(db, actor, application_id, f.get("note", "")),
        "note",
    )


@router.post(
    f"{BASE}/applicants/{{application_id:uuid}}/rejection-email/hold", response_class=HTMLResponse
)
@requires("recruitment.applicant.salary")
@screen("recruitment.candidate")
def hold_rejection(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> Response:
    held = f.get("held") == "1"
    return _candidate_action(
        request,
        db,
        actor,
        application_id,
        f,
        lambda: pipeline.hold(db, actor, application_id, held=held),
        "held" if held else "released",
    )


@router.post(
    f"{BASE}/applicants/{{application_id:uuid}}/rejection-email", response_class=HTMLResponse
)
@requires("recruitment.applicant.salary")
@screen("recruitment.candidate")
def edit_rejection(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> Response:
    return _candidate_action(
        request,
        db,
        actor,
        application_id,
        f,
        lambda: pipeline.edit_email(
            db, actor, application_id, subject=f.get("subject", ""), body=f.get("body", "")
        ),
        "edited",
        editing_email=True,
    )


def _template_context(db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    row = setup.get(db, actor)
    organisation = careers.page_context(db)["org_name"]
    return {
        "shell": _shell(db, actor, "Settings", "Rejection email"),
        "s": row,
        "values": {
            "rejection_subject": row.rejection_subject,
            "rejection_body": row.rejection_body,
        },
        "errors": {},
        "merge_fields": setup.MERGE_FIELDS,
        "example": {"first_name": "Ngozi", "job": "Sales Executive", "organisation": organisation},
        "page_title": "Rejection email",
        **_tabs(db, actor, "settings"),
        **extra,
    }


@router.get(f"{BASE}/settings/emails/rejection", response_class=HTMLResponse)
@requires("recruitment.settings.manage")
@screen("recruitment.rejection_template")
def rejection_template(request: Request, db: Db, actor: CurrentActor) -> HTMLResponse:
    return _render(request, "recruitment/rejection_template.html", _template_context(db, actor))


@router.post(f"{BASE}/settings/emails/rejection", response_class=HTMLResponse)
@requires("recruitment.settings.manage")
@screen("recruitment.rejection_template")
def save_rejection_template(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            setup.save_rejection_email(
                db, actor, subject=f.get("rejection_subject", ""), body=f.get("rejection_body", "")
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _template_context(db, actor, values=f, errors=_errors(exc))
        return _render(request, "recruitment/rejection_template.html", context, 422)
    return _see_other(f"{BASE}/settings?notice=saved#rejection")


# ------------------------------------------------------------------ interviews (17d)

INTERVIEW_NOTICES = {
    "booked": "Interview booked. The panel and the candidate have been emailed.",
    "changed": "Interview changed. Everyone has been sent the update.",
    "cancelled": "Interview cancelled. Everyone has been told.",
    "scored": "Scorecard saved.",
}


def _interview_input(f: dict[str, str], panel: list[str]) -> interviews.InterviewInput:
    return interviews.InterviewInput(
        day=f.get("day", ""),
        time=f.get("time", ""),
        minutes=f.get("minutes", ""),
        mode=f.get("mode", ""),
        place=f.get("place", ""),
        video_link=f.get("video_link", ""),
        panel=panel,
        message=f.get("message", ""),
    )


def _panel_from(f: dict[str, str]) -> list[str]:
    """The panel's checkboxes: panel_<employee id> = on."""
    return [k[6:] for k, v in f.items() if k.startswith("panel_") and v == "on"]


def _booking_context(
    db: Session,
    actor: Actor,
    application_id: uuid.UUID,
    *,
    interview: Any = None,
    values: dict[str, Any],
    **extra: Any,
) -> dict[str, Any]:
    c = pipeline.candidate(db, actor, application_id)
    if not interviews.can_manage(db, actor, c.job):
        raise PermissionDenied()
    name = f"{c.app.first_name} {c.app.last_name}"
    return {
        "shell": _shell(db, actor, "Jobs", c.job.title, name, "Interview"),
        "c": c,
        "a": c.app,
        "interview": interview,
        "values": {"minutes": "60", "mode": "video", "panel": [], **values},
        "errors": {},
        "people": [(i, n) for i, n, _ in people_choices(db)],
        "hiring_manager": c.job.hiring_manager_id,
        "lengths": interviews.LENGTHS,
        "mode_labels": interviews.MODE_LABELS,
        "page_title": f"Book an interview with {name}",
        **_pipeline_labels(db),
        **_labels(),
        **_tabs(db, actor, "jobs"),
        **extra,
    }


def people_choices(db: Session) -> list[tuple[uuid.UUID, str, str | None]]:
    return hr_people.assignable_people(db)


@router.get(
    f"{BASE}/applicants/{{application_id:uuid}}/interviews/new", response_class=HTMLResponse
)
@requires("recruitment.interview.manage")
@screen("recruitment.interview_form")
def new_interview(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID
) -> HTMLResponse:
    context = _booking_context(db, actor, application_id, values={})
    manager = context["hiring_manager"]
    if manager is not None:
        context["values"]["panel"] = [str(manager)]
    return _render(request, "recruitment/interview_form.html", context)


@router.post(
    f"{BASE}/applicants/{{application_id:uuid}}/interviews/new", response_class=HTMLResponse
)
@requires("recruitment.interview.manage")
@screen("recruitment.interview_form")
def book_interview(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> Response:
    panel = _panel_from(f)
    try:
        with db.begin_nested():
            interview_id = interviews.book(db, actor, application_id, _interview_input(f, panel))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _booking_context(
            db, actor, application_id, values={**f, "panel": panel}, errors=_errors(exc)
        )
        return _render(request, "recruitment/interview_form.html", context, 422)
    return _see_other(f"{BASE}/interviews/{interview_id}?notice=booked")


@router.get(f"{BASE}/interviews/{{interview_id:uuid}}/edit", response_class=HTMLResponse)
@requires("recruitment.interview.manage")
@screen("recruitment.interview_form")
def edit_interview(
    request: Request, db: Db, actor: CurrentActor, interview_id: uuid.UUID
) -> HTMLResponse:
    v = interviews.view(db, actor, interview_id)
    values = interviews.form_values(v.interview, interviews.panel_of(db, interview_id))
    context = _booking_context(db, actor, v.app.id, interview=v.interview, values=values)
    return _render(request, "recruitment/interview_form.html", context)


@router.post(f"{BASE}/interviews/{{interview_id:uuid}}/edit", response_class=HTMLResponse)
@requires("recruitment.interview.manage")
@screen("recruitment.interview_form")
def change_interview(
    request: Request, db: Db, actor: CurrentActor, interview_id: uuid.UUID, f: Fields
) -> Response:
    v = interviews.view(db, actor, interview_id)
    panel = _panel_from(f)
    try:
        with db.begin_nested():
            interviews.reschedule(db, actor, interview_id, _interview_input(f, panel))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _booking_context(
            db,
            actor,
            v.app.id,
            interview=v.interview,
            values={**f, "panel": panel},
            errors=_errors(exc),
        )
        return _render(request, "recruitment/interview_form.html", context, 422)
    return _see_other(f"{BASE}/interviews/{interview_id}?notice=changed")


def _interview_context(
    db: Session, actor: Actor, interview_id: uuid.UUID, **extra: Any
) -> dict[str, Any]:
    v = interviews.view(db, actor, interview_id)
    name = f"{v.app.first_name} {v.app.last_name}"
    return {
        "shell": _shell(db, actor, "Jobs", v.job.title, name, "Interview"),
        "v": v,
        "a": v.app,
        "values": {},
        "errors": {},
        "notice": None,
        "mode_labels": interviews.MODE_LABELS,
        "recommendation_labels": interviews.RECOMMENDATION_LABELS,
        "recommendation_tones": interviews.RECOMMENDATION_TONES,
        "page_title": f"Interview: {name}",
        **_pipeline_labels(db),
        **_labels(),
        **_tabs(db, actor, "jobs"),
        **extra,
    }


@router.get(f"{BASE}/interviews/{{interview_id:uuid}}", response_class=HTMLResponse)
@requires("recruitment.scorecard.submit")
@screen("recruitment.interview")
def interview_page(
    request: Request, db: Db, actor: CurrentActor, interview_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    context = _interview_context(db, actor, interview_id, notice=INTERVIEW_NOTICES.get(notice))
    return _render(request, "recruitment/interview.html", context)


@router.post(f"{BASE}/interviews/{{interview_id:uuid}}/cancel", response_class=HTMLResponse)
@requires("recruitment.interview.manage")
@screen("recruitment.interview")
def cancel_interview(
    request: Request, db: Db, actor: CurrentActor, interview_id: uuid.UUID
) -> Response:
    try:
        with db.begin_nested():
            interviews.cancel(db, actor, interview_id)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _interview_context(db, actor, interview_id, errors=_errors(exc))
        return _render(request, "recruitment/interview.html", context, 422)
    return _see_other(f"{BASE}/interviews/{interview_id}?notice=cancelled")


@router.post(f"{BASE}/interviews/{{interview_id:uuid}}/scorecard", response_class=HTMLResponse)
@requires("recruitment.scorecard.submit")
@screen("recruitment.interview")
def submit_scorecard(
    request: Request, db: Db, actor: CurrentActor, interview_id: uuid.UUID, f: Fields
) -> Response:
    v = interviews.view(db, actor, interview_id)
    data = interviews.ScorecardInput(
        scores={c: f.get(f"score_{i}", "") for i, c in enumerate(v.criteria)},
        comments={c: f.get(f"comment_{i}", "") for i, c in enumerate(v.criteria)},
        recommendation=f.get("recommendation", ""),
        notes=f.get("notes", ""),
    )
    try:
        with db.begin_nested():
            interviews.submit(db, actor, interview_id, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _interview_context(db, actor, interview_id, values=f, errors=_errors(exc))
        return _render(request, "recruitment/interview.html", context, 422)
    return _see_other(f"{BASE}/interviews/{interview_id}?notice=scored")


@router.get(f"{BASE}/interviews/mine", response_class=HTMLResponse)
@requires_login
@screen("recruitment.my_interviews")
def my_interviews(request: Request, db: Db, actor: CurrentActor) -> HTMLResponse:
    """A fragment for the profile page (/me): the interviews this person is on. Empty,
    never an error, for anyone who can't be on a panel."""
    allowed = common.can(db, actor, "recruitment.scorecard.submit")
    context = {"rows": interviews.mine_upcoming(db, actor) if allowed else []}
    return _render(request, "recruitment/_my_interviews.html", context)


# ------------------------------------------------------------------ offers (17e)

OFFER_NOTICES = {
    "saved": "Draft saved. Send it for approval when it's ready.",
    "sent": "Sent for approval. An HR Manager will decide it in their inbox.",
    "approved": "Approved and sent. The candidate has the letter and a private link.",
    "returned": "Sent back. Whoever drafted it has been told what to change.",
    "extended": "Extended. The candidate has been emailed the new date.",
}


def _offer_input(f: dict[str, str]) -> offers.OfferInput:
    return offers.OfferInput(
        position_id=f.get("position_id", ""),
        start_date=parse_day(f.get("start_date", "")),
        salary=f.get("salary", ""),
        probation_months=f.get("probation_months", ""),
        work_email=f.get("work_email", ""),
        expiry_days=f.get("expiry_days", ""),
        terms=f.get("terms", ""),
    )


def _offer_form_context(
    db: Session,
    actor: Actor,
    application_id: uuid.UUID,
    *,
    offer: Any = None,
    values: dict[str, Any],
    **extra: Any,
) -> dict[str, Any]:
    c = pipeline.candidate(db, actor, application_id)
    name = f"{c.app.first_name} {c.app.last_name}"
    return {
        "shell": _shell(db, actor, "Jobs", c.job.title, name, "Offer"),
        "c": c,
        "a": c.app,
        "offer": offer,
        "values": values,
        "errors": {},
        "positions": offers.position_choices(db, c.job),
        "can_edit_template": common.can(db, actor, common.SETTINGS),
        "page_title": f"Offer for {name}",
        **_pipeline_labels(db),
        **_labels(),
        **_tabs(db, actor, "jobs"),
        **extra,
    }


@router.get(f"{BASE}/applicants/{{application_id:uuid}}/offers/new", response_class=HTMLResponse)
@requires("recruitment.offer.draft")
@screen("recruitment.offer_form")
def new_offer(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID
) -> HTMLResponse:
    values = offers.defaults(db, actor, application_id)
    context = _offer_form_context(db, actor, application_id, values=values)
    return _render(request, "recruitment/offer_form.html", context)


@router.post(f"{BASE}/applicants/{{application_id:uuid}}/offers/new", response_class=HTMLResponse)
@requires("recruitment.offer.draft")
@screen("recruitment.offer_form")
def create_offer(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> Response:
    submit = f.get("action") == "submit"
    try:
        with db.begin_nested():
            offer_id = offers.save(db, actor, application_id, None, _offer_input(f), submit=submit)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _offer_form_context(db, actor, application_id, values=f, errors=_errors(exc))
        return _render(request, "recruitment/offer_form.html", context, 422)
    return _see_other(f"{BASE}/offers/{offer_id}?notice={'sent' if submit else 'saved'}")


@router.post(
    f"{BASE}/applicants/{{application_id:uuid}}/offers/preview", response_class=HTMLResponse
)
@requires("recruitment.offer.draft")
@screen("recruitment.offer_form")
def preview_offer(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> HTMLResponse:
    """The form's letter preview (htmx)."""
    letter = offers.preview(db, actor, application_id, _offer_input(f))  # never saved
    context = {"letter": letter, "organisation": pipeline.organisation_name(db)}
    return _render(request, "recruitment/_offer_preview.html", context)


@router.get(f"{BASE}/offers/{{offer_id:uuid}}/edit", response_class=HTMLResponse)
@requires("recruitment.offer.draft")
@screen("recruitment.offer_form")
def edit_offer(request: Request, db: Db, actor: CurrentActor, offer_id: uuid.UUID) -> Response:
    v = offers.get(db, actor, offer_id)
    if not v.can_edit:
        return _see_other(f"{BASE}/offers/{offer_id}")
    context = _offer_form_context(
        db, actor, v.app.id, offer=v.offer, values=offers.form_values(v.offer)
    )
    return _render(request, "recruitment/offer_form.html", context)


@router.post(f"{BASE}/offers/{{offer_id:uuid}}/edit", response_class=HTMLResponse)
@requires("recruitment.offer.draft")
@screen("recruitment.offer_form")
def change_offer(
    request: Request, db: Db, actor: CurrentActor, offer_id: uuid.UUID, f: Fields
) -> Response:
    v = offers.get(db, actor, offer_id)
    submit = f.get("action") == "submit"
    try:
        with db.begin_nested():
            offers.save(db, actor, v.app.id, offer_id, _offer_input(f), submit=submit)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _offer_form_context(
            db, actor, v.app.id, offer=v.offer, values=f, errors=_errors(exc)
        )
        return _render(request, "recruitment/offer_form.html", context, 422)
    return _see_other(f"{BASE}/offers/{offer_id}?notice={'sent' if submit else 'saved'}")


def _offer_context(db: Session, actor: Actor, offer_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    v = offers.get(db, actor, offer_id)
    name = f"{v.app.first_name} {v.app.last_name}"
    return {
        "shell": _shell(db, actor, "Jobs", v.job.title, name, "Offer"),
        "v": v,
        "o": v.offer,
        "a": v.app,
        "values": {},
        "errors": {},
        "notice": None,
        "offer_labels": offers.STATUS_LABELS,
        "offer_tones": offers.STATUS_TONES,
        "organisation": pipeline.organisation_name(db),
        "page_title": f"Offer {v.offer.number}",
        **_pipeline_labels(db),
        **_labels(),
        **_tabs(db, actor, "jobs"),
        **extra,
    }


@router.get(f"{BASE}/offers/{{offer_id:uuid}}", response_class=HTMLResponse)
@requires_login
@screen("recruitment.offer")
def offer_page(
    request: Request, db: Db, actor: CurrentActor, offer_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    """Drafters and approvers (the service checks either permission)."""
    context = _offer_context(db, actor, offer_id, notice=OFFER_NOTICES.get(notice))
    return _render(request, "recruitment/offer.html", context)


@router.post(f"{BASE}/offers/{{offer_id:uuid}}/decide", response_class=HTMLResponse)
@requires("recruitment.offer.approve")
@screen("recruitment.offer")
def decide_offer(
    request: Request, db: Db, actor: CurrentActor, offer_id: uuid.UUID, f: Fields
) -> Response:
    approve = f.get("decision") == "approve"
    try:
        with db.begin_nested():
            offers.decide(db, actor, offer_id, approve=approve, note=f.get("note", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _offer_context(db, actor, offer_id, values=f, errors=_errors(exc))
        return _render(request, "recruitment/offer.html", context, 422)
    return _see_other(f"{BASE}/offers/{offer_id}?notice={'approved' if approve else 'returned'}")


@router.post(f"{BASE}/offers/{{offer_id:uuid}}/extend", response_class=HTMLResponse)
@requires("recruitment.offer.draft")
@screen("recruitment.offer")
def extend_offer(
    request: Request, db: Db, actor: CurrentActor, offer_id: uuid.UUID, f: Fields
) -> Response:
    try:
        with db.begin_nested():
            offers.extend(db, actor, offer_id, f.get("days", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _offer_context(db, actor, offer_id, values=f, errors=_errors(exc))
        return _render(request, "recruitment/offer.html", context, 422)
    return _see_other(f"{BASE}/offers/{offer_id}?notice=extended")


@router.get(f"{BASE}/offers/{{offer_id:uuid}}/letter.pdf")
@requires_login
def offer_letter_pdf(db: Db, actor: CurrentActor, offer_id: uuid.UUID) -> Response:
    """The letter as sent, or a preview of it before approval."""
    v = offers.get(db, actor, offer_id)
    data = offers.pdf_bytes(db, v.offer, letter=v.letter)
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="offer-{v.offer.number}.pdf"'},
    )


def _letter_context(db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    row = setup.get(db, actor)
    organisation = careers.page_context(db)["org_name"]
    return {
        "shell": _shell(db, actor, "Settings", "Offer letter"),
        "s": row,
        "values": {"offer_letter": row.offer_letter},
        "errors": {},
        "merge_fields": setup.OFFER_FIELDS,
        "example": {
            "first_name": "Ngozi",
            "last_name": "Okafor",
            "job": "Sales Executive",
            "position": "Sales Executive — Sales — Lekki",
            "organisation": organisation,
            "start_date": "Mon 4 Jan 2027",
            "salary": "₦450,000.00",
            "probation": "6 months",
            "expiry_date": "Fri 18 Dec 2026",
            "terms": "",
            "today": "Fri 11 Dec 2026",
        },
        "page_title": "Offer letter",
        **_tabs(db, actor, "settings"),
        **extra,
    }


@router.get(f"{BASE}/settings/letters/offer", response_class=HTMLResponse)
@requires("recruitment.settings.manage")
@screen("recruitment.offer_template")
def offer_template(request: Request, db: Db, actor: CurrentActor) -> HTMLResponse:
    return _render(request, "recruitment/offer_template.html", _letter_context(db, actor))


@router.post(f"{BASE}/settings/letters/offer", response_class=HTMLResponse)
@requires("recruitment.settings.manage")
@screen("recruitment.offer_template")
def save_offer_template(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            setup.save_offer_letter(db, actor, f.get("offer_letter", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _letter_context(db, actor, values=f, errors=_errors(exc))
        return _render(request, "recruitment/offer_template.html", context, 422)
    return _see_other(f"{BASE}/settings?notice=saved#offers")


# ------------------------------------------------------------------ keeping and the report (17f)


@router.post(f"{BASE}/applicants/{{application_id:uuid}}/erase", response_class=HTMLResponse)
@requires("recruitment.applicant.erase")
@screen("recruitment.candidate")
def erase_candidate(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID, f: Fields
) -> Response:
    c = pipeline.candidate(db, actor, application_id)
    job_id = c.job.id
    if f.get("confirm") != "erase":
        context = _candidate_context(
            db, actor, application_id, errors={"erase": "Type erase to confirm."}
        )
        return _render(request, "recruitment/candidate.html", context, 422)
    try:
        with db.begin_nested():
            keeping.erase(db, actor, application_id)
    except (Conflict, PermissionDenied) as exc:
        context = _candidate_context(db, actor, application_id, errors={"erase": exc.message})
        return _render(request, "recruitment/candidate.html", context, 422)
    return _see_other(f"{BASE}/jobs/{job_id}/applicants?notice=erased")


@router.get(f"{BASE}/reports", response_class=HTMLResponse)
@requires("recruitment.job.manage")
@screen("recruitment.reports")
def reports_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    period: str = "this_quarter",
    start: str = "",
    end: str = "",
    format: str = "",
) -> Response:
    first, last = reports.period_dates(period, parse_day(start), parse_day(end))
    report = reports.build(db, actor, first, last)
    if format == "csv":
        return Response(
            reports.to_csv(report),
            media_type="text/csv",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="recruitment-{first.isoformat()}-{last.isoformat()}.csv"'
                )
            },
        )
    context = {
        "shell": _shell(db, actor, "Reports"),
        "r": report,
        "period": period if period in reports.PERIODS else "this_quarter",
        "periods": reports.PERIODS,
        "source_labels_report": reports.SOURCE_LABELS,
        "page_title": "Recruitment report",
        **_labels(),
        **_tabs(db, actor, "reports"),
    }
    return _render(request, "recruitment/reports.html", context)
