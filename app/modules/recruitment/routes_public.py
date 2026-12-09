"""The public careers page (ADR 0040): no sign-in. The jobs, one job with its form,
applying (the confirmation shows on the page, as no email is sent), the privacy notice,
and the candidate's private links: withdrawing, their interview, and their offer."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import public, screen
from app.core.db import get_db
from app.core.errors import Conflict, ValidationFailed
from app.files import service as files
from app.files.web import ReceivedUpload, upload_files
from app.modules.recruitment import careers, common, interviews, offers, pipeline
from app.modules.recruitment.careers import ApplyInput, Upload
from app.modules.recruitment.files import MAX_BYTES
from app.web.access import client_ip
from app.web.forms import all_fields
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
Form = Annotated[ReceivedUpload, Depends(upload_files(MAX_BYTES, 2))]
Fields = Annotated[dict[str, str], Depends(all_fields)]


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _base(db: Session, **extra: Any) -> dict[str, Any]:
    return {**careers.page_context(db), "pattern_labels": common.PATTERN_LABELS, **extra}


@router.get("/careers", response_class=HTMLResponse)
@public
@screen("careers.list")
def careers_list(
    request: Request,
    db: Db,
    q: str = "",
    department: str = "",
    location: str = "",
    type: str = "",
) -> HTMLResponse:
    context = _base(
        db,
        jobs=careers.open_jobs(
            db,
            search=q,
            department_id=common.uuid_or_none(department),
            location=location,
            employment_type=type,
        ),
        options=careers.filters(db),
        filters={"q": q, "department": department, "location": location, "type": type},
        page_title="Careers",
    )
    return _render(request, "careers/list.html", context)


@router.get("/careers/privacy", response_class=HTMLResponse)
@public
@screen("careers.privacy")
def privacy(request: Request, db: Db) -> HTMLResponse:
    return _render(request, "careers/privacy.html", _base(db, page_title="Privacy notice"))


def _job_context(db: Session, slug: str, **extra: Any) -> dict[str, Any]:
    p = careers.posting(db, slug)
    context: dict[str, Any] = {
        "p": p,
        "job": p.job,
        "values": {},
        "errors": {},
        "trap": careers.TRAP_FIELD,
        "page_title": p.job.title,
    }
    return _base(db, **{**context, **extra})


@router.get("/careers/withdraw/{token}", response_class=HTMLResponse)
@public
@screen("careers.withdraw")
def withdraw_page(request: Request, db: Db, token: str) -> HTMLResponse:
    w = pipeline.withdrawal(db, token)
    return _render(
        request, "careers/withdraw.html", _base(db, w=w, token=token, page_title="Withdraw")
    )


@router.post("/careers/withdraw/{token}", response_class=HTMLResponse)
@public
@screen("careers.withdraw")
def withdraw(request: Request, db: Db, token: str, f: Fields) -> HTMLResponse:
    with db.begin_nested():
        w = pipeline.withdraw_by_candidate(db, token, f.get("note", ""))
    context = _base(db, w=w, token=token, done=True, page_title="Application withdrawn")
    return _render(request, "careers/withdraw.html", context)


@router.get("/careers/interview/{token}", response_class=HTMLResponse)
@public
@screen("careers.interview")
def interview_page(request: Request, db: Db, token: str) -> HTMLResponse:
    view = interviews.for_candidate(db, token)
    context = _base(db, iv=view, token=token, mode_labels=interviews.MODE_LABELS)
    return _render(request, "careers/interview.html", {**context, "page_title": "Your interview"})


@router.get("/careers/interview/{token}/calendar.ics")
@public
def interview_calendar(db: Db, token: str) -> Response:
    view = interviews.for_candidate(db, token)
    data = interviews.calendar_file(
        view.interview,
        title=f"Interview for {view.job_title}",
        organisation=careers.page_context(db)["org_name"],  # type: ignore[arg-type]
    )
    return Response(
        data,
        media_type="text/calendar",
        headers={"Content-Disposition": 'attachment; filename="interview.ics"'},
    )


@router.post("/careers/interview/{token}", response_class=HTMLResponse)
@public
@screen("careers.interview")
def cant_make_it(request: Request, db: Db, token: str, f: Fields) -> HTMLResponse:
    with db.begin_nested():
        view = interviews.cant_make_it(db, token, f.get("note", ""))
    context = _base(db, iv=view, token=token, told=True, mode_labels=interviews.MODE_LABELS)
    return _render(request, "careers/interview.html", {**context, "page_title": "Your interview"})


@router.get("/careers/offer/{token}", response_class=HTMLResponse)
@public
@screen("careers.offer")
def offer_page(request: Request, db: Db, token: str) -> HTMLResponse:
    view = offers.for_candidate(db, token)
    context = _base(db, of=view, token=token, errors={})
    return _render(request, "careers/offer.html", {**context, "page_title": "Your offer"})


@router.get("/careers/offer/{token}/letter.pdf")
@public
def offer_letter(db: Db, token: str) -> Response:
    view = offers.for_candidate(db, token)
    return Response(
        offers.pdf_bytes(db, view.offer),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="offer-{view.offer.number}.pdf"'},
    )


@router.post("/careers/offer/{token}", response_class=HTMLResponse)
@public
@screen("careers.offer")
def answer_offer(request: Request, db: Db, token: str, f: Fields) -> HTMLResponse:
    accept = f.get("answer") == "accept"
    if accept and f.get("agree") != "on":
        view = offers.for_candidate(db, token)
        errors = {"agree": "Tick the box to confirm you accept."}
        context = _base(db, of=view, token=token, errors=errors)
        return _render(request, "careers/offer.html", {**context, "page_title": "Your offer"}, 422)
    with db.begin_nested():
        view = offers.answer(db, token, accept=accept, note=f.get("note", ""))
    context = _base(db, of=view, token=token, errors={}, answered=True)
    return _render(request, "careers/offer.html", {**context, "page_title": "Your offer"})


@router.get("/careers/{slug}", response_class=HTMLResponse)
@public
@screen("careers.job")
def job_page(request: Request, db: Db, slug: str) -> HTMLResponse:
    return _render(request, "careers/job.html", _job_context(db, slug))


def _upload(form: ReceivedUpload, name: str) -> Upload | None:
    found = form.files.get(name)
    if found is None or not found[2]:
        return None
    return Upload(found[0], found[1], found[2])


@router.post("/careers/{slug}", response_class=HTMLResponse)
@public
@screen("careers.job")
def apply(request: Request, db: Db, slug: str, form: Form) -> HTMLResponse:
    f = form.fields
    data = ApplyInput(
        first_name=f.get("first_name", ""),
        last_name=f.get("last_name", ""),
        email=f.get("email", ""),
        phone=f.get("phone", ""),
        location=f.get("location", ""),
        cover_letter=f.get("cover_letter", ""),
        answers={k[2:]: v for k, v in f.items() if k.startswith("q_")},
        consent=f.get("consent") == "on",
        talent_pool=f.get("talent_pool") == "on",
        cv=_upload(form, "cv"),
        cover_file=_upload(form, "cover_file"),
        trap=f.get(careers.TRAP_FIELD, ""),
    )
    try:
        if form.errors:
            raise ValidationFailed(field_errors={"cv": next(iter(form.errors.values()))})
        with db.begin_nested():
            received = careers.apply(db, slug, data, address=client_ip(request))
    except (ValidationFailed, Conflict) as exc:
        errors = getattr(exc, "field_errors", None) or {"form": exc.message}
        context = _job_context(db, slug, values=f, errors=errors)
        return _render(request, "careers/job.html", context, 422)
    files.request_scan()
    context = _base(
        db,
        received=received,
        first_name=data.first_name.strip(),
        page_title="Application sent",
    )
    return _render(request, "careers/applied.html", context)
