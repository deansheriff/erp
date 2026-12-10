"""Employees applying for jobs (ADR 0040, 17f): the web pages under `/me/jobs` and the
phone app's `/api/v1/recruitment`. Who may apply is the service's check (employed and
not leaving); the routes translate and render."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.authz.declarations import requires, screen
from app.core.db import get_db
from app.core.errors import Conflict, PermissionDenied, ValidationFailed
from app.files.web import ReceivedUpload, upload_files
from app.identity.schemas import Actor
from app.modules.recruitment import common, staff
from app.modules.recruitment.careers import Upload
from app.modules.recruitment.files import MAX_BYTES
from app.web.access import require_actor
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)
api = APIRouter(prefix="/api/v1/recruitment", tags=["recruitment"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Form = Annotated[ReceivedUpload, Depends(upload_files(MAX_BYTES, 1))]
SUBMIT = "recruitment.application.submit"
NOTICES = {
    "applied": "Application sent. HR will be in touch.",
    "withdrawn": "Application withdrawn.",
}


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _labels() -> dict[str, Any]:
    return {"status_labels": staff.STATUS_LABELS, "status_tones": staff.STATUS_TONES}


def _jobs_context(
    db: Session, actor: Actor, *, q: str = "", department: str = "", **extra: Any
) -> dict[str, Any]:
    return {
        "shell": build_shell(
            db, actor, active_module="hr", active_section="Jobs", crumbs=["HR", "Jobs"]
        ),
        "jobs": staff.open_jobs(db, actor, search=q, department=department),
        "mine": staff.mine(db, actor),
        "departments": staff.department_choices(db),
        "q": q,
        "department": department,
        "notice": None,
        "errors": {},
        "page_title": "Jobs",
        **_labels(),
        **extra,
    }


@router.get("/me/jobs", response_class=HTMLResponse)
@requires(SUBMIT)
@screen("recruitment.my_jobs")
def my_jobs(
    request: Request,
    db: Db,
    actor: CurrentActor,
    q: str = "",
    department: str = "",
    notice: str = "",
) -> HTMLResponse:
    context = _jobs_context(db, actor, q=q, department=department, notice=NOTICES.get(notice))
    return _render(request, "recruitment/my_jobs.html", context)


@router.post("/me/jobs/applications/{application_id:uuid}/withdraw", response_class=HTMLResponse)
@requires(SUBMIT)
@screen("recruitment.my_jobs")
def withdraw_mine(
    request: Request, db: Db, actor: CurrentActor, application_id: uuid.UUID
) -> Response:
    try:
        with db.begin_nested():
            staff.withdraw(db, actor, application_id)
    except (Conflict, PermissionDenied) as exc:
        context = _jobs_context(db, actor, errors={"form": exc.message})
        return _render(request, "recruitment/my_jobs.html", context, 422)
    return RedirectResponse("/me/jobs?notice=withdrawn", status_code=303)


def _job_context(db: Session, actor: Actor, job_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    p = staff.posting(db, actor, job_id)
    return {
        "shell": build_shell(
            db, actor, active_module="hr", active_section="Jobs", crumbs=["HR", "Jobs", p.job.title]
        ),
        "p": p,
        "status_key": staff.simple_status(p.mine) if p.mine else None,
        "values": {},
        "errors": {},
        "pattern_labels": common.PATTERN_LABELS,
        "page_title": p.job.title,
        **_labels(),
        **extra,
    }


@router.get("/me/jobs/{job_id:uuid}", response_class=HTMLResponse)
@requires(SUBMIT)
@screen("recruitment.staff_job")
def staff_job(request: Request, db: Db, actor: CurrentActor, job_id: uuid.UUID) -> HTMLResponse:
    return _render(request, "recruitment/staff_job.html", _job_context(db, actor, job_id))


@router.post("/me/jobs/{job_id:uuid}", response_class=HTMLResponse)
@requires(SUBMIT)
@screen("recruitment.staff_job")
def apply_for_job(
    request: Request, db: Db, actor: CurrentActor, job_id: uuid.UUID, form: Form
) -> Response:
    if form.errors:
        context = _job_context(db, actor, job_id, values=form.fields, errors=form.errors)
        return _render(request, "recruitment/staff_job.html", context, 422)
    f = form.fields
    found = form.files.get("cv")
    cv = Upload(found[0], found[1], found[2]) if found and found[2] else None
    data = staff.StaffApplyInput(
        answers={k[2:]: v for k, v in f.items() if k.startswith("q_")},
        note=f.get("note", ""),
        cv=cv,
    )
    try:
        with db.begin_nested():
            staff.apply(db, actor, job_id, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        errors = getattr(exc, "field_errors", None) or {"form": exc.message}
        context = _job_context(db, actor, job_id, values=f, errors=errors)
        return _render(request, "recruitment/staff_job.html", context, 422)
    return RedirectResponse("/me/jobs?notice=applied", status_code=303)


# ------------------------------------------------------------------ the phone app


def _job_json(j: staff.StaffJob) -> dict[str, Any]:
    return {
        "id": str(j.job.id),
        "title": j.job.title,
        "department": j.department,
        "location": j.location,
        "employment_type": j.job.employment_type,
        "internal_only": j.job.internal_only,
        "closing_date": j.job.closing_date.isoformat() if j.job.closing_date else None,
        "applied": j.mine is not None,
    }


def _mine_json(m: staff.Mine) -> dict[str, Any]:
    return {
        "id": str(m.app.id),
        "job_title": m.job_title,
        "applied_at": m.app.created_at.isoformat(),
        "status": m.status,
        "status_label": staff.STATUS_LABELS[m.status],
        "can_withdraw": m.can_withdraw,
    }


@api.get("/jobs")
@requires(SUBMIT)
def api_jobs(db: Db, actor: CurrentActor, q: str = "") -> dict[str, Any]:
    return {
        "jobs": [_job_json(j) for j in staff.open_jobs(db, actor, search=q)],
        "applications": [_mine_json(m) for m in staff.mine(db, actor)],
    }


@api.get("/jobs/{job_id}")
@requires(SUBMIT)
def api_job(db: Db, actor: CurrentActor, job_id: uuid.UUID) -> dict[str, Any]:
    p = staff.posting(db, actor, job_id)
    return {
        "id": str(p.job.id),
        "title": p.job.title,
        "department": p.department,
        "location": p.location,
        "employment_type": p.job.employment_type,
        "work_pattern": common.PATTERN_LABELS.get(p.job.work_pattern, p.job.work_pattern),
        "internal_only": p.job.internal_only,
        "closing_date": p.job.closing_date.isoformat() if p.job.closing_date else None,
        "description": p.job.description,
        "applied": p.mine is not None,
        "can_apply": p.mine is None and not p.is_hiring_manager,
        "me": {"name": f"{p.me.first_name} {p.me.last_name}", "position": p.me.position},
        "questions": [
            {
                "id": str(q.id),
                "text": q.text,
                "kind": q.kind,
                "choices": q.choices,
                "required": q.required,
            }
            for q in p.questions
        ],
    }


class ApplyBody(BaseModel):
    answers: dict[str, str] = {}
    note: str = ""


@api.post("/jobs/{job_id}/apply")
@requires(SUBMIT)
def api_apply(db: Db, actor: CurrentActor, job_id: uuid.UUID, body: ApplyBody) -> dict[str, Any]:
    application_id = staff.apply(
        db, actor, job_id, staff.StaffApplyInput(answers=body.answers, note=body.note, cv=None)
    )
    return {"id": str(application_id)}


@api.post("/applications/{application_id}/withdraw")
@requires(SUBMIT)
def api_withdraw(db: Db, actor: CurrentActor, application_id: uuid.UUID) -> dict[str, Any]:
    staff.withdraw(db, actor, application_id)
    return {"ok": True}
