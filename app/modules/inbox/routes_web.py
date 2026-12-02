"""The notifications inbox and the approvals inbox (brief section 9.15, ADR 0036), on the
web and as JSON for the phone app."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires_login, screen
from app.core.db import get_db
from app.identity.schemas import Actor
from app.modules.inbox import approvals
from app.notifications import service as notifications
from app.notifications.models import KINDS
from app.web.access import require_actor, safe_next
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)
api = APIRouter(prefix="/api/v1", tags=["inbox"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]

KIND_TABS = (
    ("", "All"),
    ("approval", "Approvals"),
    ("message", "Messages"),
    ("announcement", "Announcements"),
    ("decision", "My requests"),
    ("reminder", "Reminders"),
)


# ------------------------------------------------------------------ web


@router.get("/notifications", response_class=HTMLResponse)
@requires_login
@screen("core.inbox")
def inbox_page(
    request: Request, db: Db, actor: CurrentActor, kind: str = "", unread: str = ""
) -> HTMLResponse:
    kind = kind if kind in KINDS else ""
    waiting = approvals.waiting_for(db, actor)
    return templates.TemplateResponse(
        request,
        "inbox/notifications.html",
        {
            "shell": build_shell(db, actor, active_module="home", crumbs=["Inbox"]),
            "rows": notifications.inbox(db, actor, kind=kind, unread_only=bool(unread)),
            "kind": kind,
            "unread_only": bool(unread),
            "tabs": KIND_TABS,
            "unread": notifications.unread_by_kind(db, actor.user_id),
            "waiting": approvals.counts(waiting),
            "waiting_labels": approvals.KIND_LABELS,
            "page_title": "Inbox",
        },
    )


@router.post("/notifications/{notification_id:uuid}/open", response_class=HTMLResponse)
@requires_login
@screen("core.inbox")
def open_notification(db: Db, actor: CurrentActor, notification_id: uuid.UUID) -> Response:
    link = notifications.mark_read(db, actor, notification_id)
    return RedirectResponse(safe_next(link) if link else "/notifications", status_code=303)


@router.post("/notifications/read-all", response_class=HTMLResponse)
@requires_login
@screen("core.inbox")
def read_all(db: Db, actor: CurrentActor, kind: Annotated[str, Form()] = "") -> Response:
    notifications.mark_all_read(db, actor, kind=kind)
    return RedirectResponse(f"/notifications?kind={kind}" if kind else "/notifications", 303)


@router.get("/approvals", response_class=HTMLResponse)
@requires_login
@screen("core.approvals")
def approvals_page(request: Request, db: Db, actor: CurrentActor, kind: str = "") -> HTMLResponse:
    items = approvals.waiting_for(db, actor)
    kind = kind if kind in approvals.KIND_LABELS else ""
    return templates.TemplateResponse(
        request,
        "inbox/approvals.html",
        {
            "shell": build_shell(db, actor, active_module="home", crumbs=["Approvals"]),
            "items": [i for i in items if not kind or i.kind == kind],
            "counts": approvals.counts(items),
            "total": len(items),
            "labels": approvals.KIND_LABELS,
            "kind": kind,
            "page_title": "Approvals",
        },
    )


# ------------------------------------------------------------------ JSON for the app


class QuietHours(BaseModel):
    quiet_enabled: bool = False
    quiet_start: str = Field(default="", max_length=5)
    quiet_end: str = Field(default="", max_length=5)


def _row(n: notifications.NotificationView) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "kind": n.kind,
        "title": n.title,
        "context": n.context,
        "link": n.link,
        "created_at": n.created_at.isoformat(),
        "read": n.read,
    }


@api.get("/notifications")
@requires_login
def list_notifications(
    db: Db,
    actor: CurrentActor,
    kind: str = "",
    unread: bool = False,
    before: datetime | None = None,
) -> dict[str, Any]:
    rows = notifications.inbox(db, actor, kind=kind, unread_only=unread, before=before)
    return {"notifications": [_row(n) for n in rows]}


@api.get("/notifications/summary")
@requires_login
def summary(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """The badges: unread notifications by kind and decisions waiting."""
    by_kind = notifications.unread_by_kind(db, actor.user_id)
    return {
        "unread": sum(by_kind.values()),
        "unread_by_kind": by_kind,
        "approvals_waiting": len(approvals.waiting_for(db, actor)),
    }


@api.post("/notifications/{notification_id}/read")
@requires_login
def read_one(db: Db, actor: CurrentActor, notification_id: uuid.UUID) -> dict[str, str | None]:
    return {"link": notifications.mark_read(db, actor, notification_id)}


@api.post("/notifications/read-all")
@requires_login
def read_all_api(db: Db, actor: CurrentActor, kind: str = "") -> dict[str, int]:
    return {"marked": notifications.mark_all_read(db, actor, kind=kind)}


@api.get("/me/notification-settings")
@requires_login
def get_settings(db: Db, actor: CurrentActor) -> dict[str, Any]:
    prefs = notifications.preferences(db, actor.user_id)
    return {
        "quiet_enabled": prefs.quiet_enabled,
        "quiet_start": prefs.quiet_start.strftime("%H:%M") if prefs.quiet_start else "",
        "quiet_end": prefs.quiet_end.strftime("%H:%M") if prefs.quiet_end else "",
    }


@api.put("/me/notification-settings")
@requires_login
def put_settings(db: Db, actor: CurrentActor, body: QuietHours) -> dict[str, str]:
    notifications.save_preferences(
        db, actor, enabled=body.quiet_enabled, start=body.quiet_start, end=body.quiet_end
    )
    return {"status": "saved"}


class Decision(BaseModel):
    decision: str = Field(max_length=10)
    note: str = Field(default="", max_length=2000)


def _detail(d: approvals.Detail) -> dict[str, Any]:
    return {
        "kind": d.kind,
        "kind_label": approvals.KIND_LABELS[d.kind],
        "id": str(d.id),
        "person": d.person,
        "title": d.title,
        "facts": [{"label": k, "value": v} for k, v in d.facts],
        "text": d.text,
        "lines": [
            {
                "title": li.title,
                "subtitle": li.subtitle,
                "amount": li.amount,
                "file_url": li.file_url,
            }
            for li in d.lines
        ],
        "flags": d.flags,
        "history": [{"label": k, "note": v} for k, v in d.history],
        "decisions": list(d.decisions) if d.can_decide else [],
    }


@api.get("/approvals/{kind}/{item_id}")
@requires_login
def approval(db: Db, actor: CurrentActor, kind: str, item_id: uuid.UUID) -> dict[str, Any]:
    """One request waiting for a decision, with what's needed to decide it."""
    return _detail(approvals.detail(db, actor, kind, item_id))


@api.post("/approvals/{kind}/{item_id}")
@requires_login
def decide_approval(
    db: Db, actor: CurrentActor, kind: str, item_id: uuid.UUID, body: Decision
) -> dict[str, str]:
    approvals.decide(db, actor, kind, item_id, decision=body.decision, note=body.note)
    return {"status": body.decision}


@api.get("/approvals")
@requires_login
def list_approvals(db: Db, actor: CurrentActor) -> dict[str, Any]:
    items = approvals.waiting_for(db, actor)
    return {
        "counts": approvals.counts(items),
        "items": [
            {
                "kind": i.kind,
                "id": str(i.id),
                "person": i.person,
                "summary": i.summary,
                "link": i.link,
                "since": i.since.isoformat() if i.since else None,
            }
            for i in items
        ],
    }
