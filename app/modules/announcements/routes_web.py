"""Announcements on the web, and as JSON for the phone app (Phase 14b, ADR 0036)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login, screen
from app.core.db import get_db
from app.core.errors import ValidationFailed
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.announcements import service
from app.modules.announcements.files import ANNOUNCEMENT_ATTACHMENT
from app.modules.announcements.models import BODY_LIMIT, TITLE_LIMIT
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)
api = APIRouter(prefix="/api/v1/announcements", tags=["announcements"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
Upload = Annotated[ReceivedUpload, Depends(upload_body(ANNOUNCEMENT_ATTACHMENT.max_bytes))]

TABS = (("all", "All"), ("to_acknowledge", "To acknowledge"), ("mine", "Posted by me"))
NOTICES = {
    "posted": "Posted. Everyone it's for can see it now.",
    "acknowledged": "Thanks, you've acknowledged it.",
    "withdrawn": "Withdrawn. Nobody else can see it now.",
}


def _shell(db: Session, actor: Actor, section: str, *crumbs: str) -> Any:
    return build_shell(
        db,
        actor,
        active_module="announcements",
        active_section=section,
        crumbs=["Announcements", *crumbs],
    )


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


# ------------------------------------------------------------------ web


@router.get("/announcements", response_class=HTMLResponse)
@requires_login
@screen("announcements.list")
def list_page(
    request: Request, db: Db, actor: CurrentActor, tab: str = "all", notice: str = ""
) -> HTMLResponse:
    tab = tab if tab in dict(TABS) else "all"
    return _render(
        request,
        "announcements/list.html",
        {
            "shell": _shell(db, actor, "Announcements"),
            "rows": service.feed(db, actor, tab),
            "tab": tab,
            "tabs": TABS,
            "to_ack": service.to_acknowledge(db, actor.user_id),
            "can_post": service.can_post(db, actor),
            "notice": NOTICES.get(notice),
            "page_title": "Announcements",
        },
    )


def _post_context(db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    return {
        "shell": _shell(db, actor, "Post", "New"),
        "choices": service.audience_choices(db, actor),
        "values": {"audience": "everyone"},
        "errors": {},
        "title_limit": TITLE_LIMIT,
        "body_limit": BODY_LIMIT,
        "page_title": "Post an announcement",
        **extra,
    }


@router.get("/announcements/new", response_class=HTMLResponse)
@requires("announcements.announcement.post")
@screen("announcements.post")
def new_page(request: Request, db: Db, actor: CurrentActor) -> HTMLResponse:
    return _render(request, "announcements/post.html", _post_context(db, actor))


def _input(fields: dict[str, str]) -> service.AnnouncementInput:
    return service.AnnouncementInput(
        title=fields.get("title", ""),
        body=fields.get("body", ""),
        audience=fields.get("audience", ""),
        department_ids=[k[11:] for k, v in fields.items() if k.startswith("department_") and v],
        branch_ids=[k[7:] for k, v in fields.items() if k.startswith("branch_") and v],
        requires_ack=fields.get("requires_ack") == "1",
    )


@router.post("/announcements/new", response_class=HTMLResponse)
@requires("announcements.announcement.post")
@screen("announcements.post")
def post(request: Request, db: Db, actor: CurrentActor, upload: Upload) -> Response:
    data = _input(upload.fields)
    try:
        if upload.errors:
            raise ValidationFailed(field_errors=upload.errors)
        with db.begin_nested():
            announcement_id = service.post(
                db,
                actor,
                data,
                [service.Upload(upload.filename, upload.content_type, upload.data)],
            )
    except ValidationFailed as exc:
        context = _post_context(
            db, actor, values=dict(upload.fields), errors=exc.field_errors or {}
        )
        return _render(request, "announcements/post.html", context, 422)
    return RedirectResponse(f"/announcements/{announcement_id}?notice=posted", status_code=303)


@router.get("/announcements/{announcement_id:uuid}", response_class=HTMLResponse)
@requires_login
@screen("announcements.detail")
def detail_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    announcement_id: uuid.UUID,
    notice: str = "",
    who: str = "waiting",
) -> HTMLResponse:
    detail = service.get(db, actor, announcement_id)
    acks = (
        service.acknowledgements(db, actor, announcement_id)
        if detail.view.mine and detail.view.requires_ack
        else None
    )
    return _render(
        request,
        "announcements/detail.html",
        {
            "shell": _shell(db, actor, "Announcements", detail.view.title),
            "a": detail,
            "acks": acks,
            "who": "done" if who == "done" else "waiting",
            "notice": NOTICES.get(notice),
            "page_title": detail.view.title,
        },
    )


@router.post("/announcements/{announcement_id:uuid}/acknowledge", response_class=HTMLResponse)
@requires_login
@screen("announcements.detail")
def acknowledge(db: Db, actor: CurrentActor, announcement_id: uuid.UUID) -> Response:
    service.acknowledge(db, actor, announcement_id)
    return RedirectResponse(
        f"/announcements/{announcement_id}?notice=acknowledged", status_code=303
    )


@router.post("/announcements/{announcement_id:uuid}/withdraw", response_class=HTMLResponse)
@requires_login
@screen("announcements.detail")
def withdraw(db: Db, actor: CurrentActor, announcement_id: uuid.UUID) -> Response:
    service.withdraw(db, actor, announcement_id)
    return RedirectResponse("/announcements?tab=mine&notice=withdrawn", status_code=303)


# ------------------------------------------------------------------ JSON for the app


class PostBody(BaseModel):
    title: str = Field(max_length=TITLE_LIMIT)
    body: str = Field(max_length=BODY_LIMIT)
    audience: str = Field(max_length=8)
    department_ids: list[str] = Field(default_factory=list, max_length=200)
    branch_ids: list[str] = Field(default_factory=list, max_length=200)
    requires_ack: bool = False


def _json(v: service.AnnouncementView) -> dict[str, Any]:
    return {
        "id": str(v.id),
        "title": v.title,
        "excerpt": v.excerpt,
        "poster": v.poster,
        "posted_at": v.posted_at.isoformat(),
        "audience": v.audience,
        "requires_ack": v.requires_ack,
        "acknowledged": v.acknowledged,
        "read": v.read,
        "mine": v.mine,
        "attachments": v.attachments,
        "acknowledged_count": v.acknowledged_count,
        "recipient_count": v.recipient_count,
        "withdrawn": v.withdrawn,
    }


@api.get("")
@requires_login
def feed(db: Db, actor: CurrentActor, tab: str = "all") -> dict[str, Any]:
    return {
        "announcements": [_json(v) for v in service.feed(db, actor, tab)],
        "to_acknowledge": service.to_acknowledge(db, actor.user_id),
        "can_post": service.can_post(db, actor),
    }


@api.get("/audience")
@requires("announcements.announcement.post")
def audience(db: Db, actor: CurrentActor) -> dict[str, Any]:
    choices = service.audience_choices(db, actor)
    return {
        "everyone": choices.everyone,
        "departments": [{"id": str(i), "name": n} for i, n in choices.departments],
        "branches": [{"id": str(i), "name": n} for i, n in choices.branches],
    }


@api.post("")
@requires("announcements.announcement.post")
def create(db: Db, actor: CurrentActor, body: PostBody) -> dict[str, str]:
    data = service.AnnouncementInput(
        body.title,
        body.body,
        body.audience,
        body.department_ids,
        body.branch_ids,
        body.requires_ack,
    )
    return {"id": str(service.post(db, actor, data))}


@api.get("/{announcement_id}")
@requires_login
def read(db: Db, actor: CurrentActor, announcement_id: uuid.UUID) -> dict[str, Any]:
    detail = service.get(db, actor, announcement_id)
    return {
        **_json(detail.view),
        "body": detail.body,
        "files": [
            {"url": f"/files/{f.file_id}", "name": f.name, "size_bytes": f.size_bytes}
            for f in detail.attachments
        ],
    }


@api.post("/{announcement_id}/acknowledge")
@requires_login
def acknowledge_api(db: Db, actor: CurrentActor, announcement_id: uuid.UUID) -> dict[str, str]:
    service.acknowledge(db, actor, announcement_id)
    return {"status": "acknowledged"}


@api.get("/{announcement_id}/acknowledgements")
@requires_login
def acknowledgements_api(db: Db, actor: CurrentActor, announcement_id: uuid.UUID) -> dict[str, Any]:
    done, waiting = service.acknowledgements(db, actor, announcement_id)
    return {
        "acknowledged": [{"name": a.name, "at": a.at.isoformat() if a.at else None} for a in done],
        "not_yet": [{"name": a.name} for a in waiting],
    }
