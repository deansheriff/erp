"""Customer conversations web routes (ADR 0042, 19a): the conversations list with a chat
and its customer card, a chat's files through the ERP, and the settings. Routes translate
forms and render; the services do the work."""

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login, screen
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations import chats, common, setup
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
Problem = ValidationFailed | Conflict | PermissionDenied

MAX_FILE_BYTES = 20 * 1024 * 1024
INLINE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
NOTICES = {
    "inbox": "Inbox saved.",
    "sync": "Saved.",
    "reader_removed": "Reading token removed. Copying stops until you save another.",
    "webhook": "New webhook address made. Paste it into Chatwoot; the old one no longer works.",
    "checking": "Checking Chatwoot now. New chats appear in a minute or two.",
}


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise NotFound() from exc


def _shell(db: Session, actor: Actor, section: str, *crumbs: str) -> Any:
    return build_shell(
        db,
        actor,
        active_module="conversations",
        active_section=section,
        crumbs=["Conversations", *crumbs],
    )


# ------------------------------------------------------------------ the list and a chat


@router.get("/conversations", response_class=HTMLResponse)
@requires_login
@screen("conversations.list")
def conversations_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "open",
    q: str = "",
    branch: str = "",
    channel: str = "",
    assigned: str = "anyone",
    page: str = "1",
    c: str = "",
) -> HTMLResponse:
    f = chats.clean(tab, q, branch=branch, channel=channel, assigned=assigned, page=page)
    listing = chats.listing(db, actor, f)
    selected = None
    if c:
        try:
            selected = chats.chat(db, actor, _uuid(c))
        except NotFound:
            selected = None
    params = {
        k: v
        for k, v in {
            "tab": f.tab,
            "q": f.q,
            "branch": f.branch,
            "channel": f.channel,
            "assigned": f.assigned,
        }.items()
        if v and not (k == "assigned" and v == "anyone")
    }
    return _render(
        request,
        "conversations/list.html",
        {
            "shell": _shell(db, actor, "Conversations"),
            "page_title": "Conversations",
            "f": f,
            "listing": listing,
            "chat": selected,
            "params": params,
            "tabs": chats.TABS,
            "can_settings": common.can(db, actor.user_id, common.SETTINGS),
            "set_up": bool(common.shown_inbox_ids(db)),
        },
    )


@router.get("/conversations/{chat_id}/files/{message_id}/{n}")
@requires_login
def conversation_file(
    db: Db, actor: CurrentActor, chat_id: str, message_id: str, n: int
) -> Response:
    """A photo or file from the chat, passed through after checking who is asking."""
    link = chats.file(db, actor, _uuid(chat_id), _uuid(message_id), n)
    try:
        fetched = bot.fetch_chatwoot_file(link.url, common.chatwoot_hosts(db), MAX_FILE_BYTES)
    except bot.ChatwootError as exc:
        raise NotFound() from exc
    kind = (fetched.content_type or "").split(";")[0].strip().lower()
    inline = kind in INLINE_TYPES
    name = "".join(ch for ch in (link.name or fetched.filename) if ch.isalnum() or ch in "._- ")
    disposition = "inline" if inline else "attachment"
    return Response(
        fetched.data,
        media_type=kind if inline else "application/octet-stream",
        headers={
            "Content-Disposition": f'{disposition}; filename="{name[:100] or "file"}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )


# ------------------------------------------------------------------ settings


def _settings_context(request: Request, db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    v = setup.view(db, actor)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Settings", "Settings"),
        "page_title": "Conversations settings",
        "v": v,
        "branches": setup.branch_choices(db),
        "webhook_url": setup.webhook_url(db, actor, str(request.base_url)),
        "editing": None,
        "values": {"copy_days": str(v.copy_days)},
        "errors": {},
        "notice": None,
    }
    context.update(extra)
    return context


@router.get("/conversations/settings", response_class=HTMLResponse)
@requires("conversations.settings.manage")
@screen("conversations.settings")
def settings_page(
    request: Request, db: Db, actor: CurrentActor, edit: str = "", notice: str = ""
) -> HTMLResponse:
    context = _settings_context(request, db, actor, notice=NOTICES.get(notice))
    if edit:
        context["editing"] = next((i for i in context["v"].inboxes if str(i.id) == edit), None)
    return _render(request, "conversations/settings.html", context)


def _problem(
    request: Request, db: Session, actor: Actor, exc: Problem, **extra: Any
) -> HTMLResponse:
    errors = getattr(exc, "field_errors", None) or {"form": exc.message}
    context = _settings_context(request, db, actor, errors=errors, **extra)
    return _render(request, "conversations/settings.html", context, status=422)


@router.post("/conversations/settings/inboxes/{row_id}", response_class=HTMLResponse)
@requires("conversations.settings.manage")
@screen("conversations.settings")
def save_inbox(
    request: Request, db: Db, actor: CurrentActor, row_id: str, fields: Fields
) -> Response:
    picked = [k.removeprefix("branch_") for k, v in fields.items() if k.startswith("branch_") and v]
    try:
        with db.begin_nested():
            setup.save_inbox(
                db, actor, _uuid(row_id), shown=fields.get("shown") == "on", branch_ids=picked
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        errors = getattr(exc, "field_errors", None) or {"form": exc.message}
        context = _settings_context(request, db, actor, errors=errors)
        context["editing"] = next((i for i in context["v"].inboxes if str(i.id) == row_id), None)
        return _render(request, "conversations/settings.html", context, status=422)
    return _see_other("/conversations/settings?notice=inbox")


@router.post("/conversations/settings/sync", response_class=HTMLResponse)
@requires("conversations.settings.manage")
@screen("conversations.settings")
def save_sync(request: Request, db: Db, actor: CurrentActor, fields: Fields) -> Response:
    data = setup.SyncInput(fields.get("copy_days", ""), fields.get("reader_token", ""))
    try:
        with db.begin_nested():
            setup.save_sync(db, actor, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _problem(request, db, actor, exc, values={"copy_days": data.copy_days})
    return _see_other("/conversations/settings?notice=sync")


@router.post("/conversations/settings/reader/remove", response_class=HTMLResponse)
@requires("conversations.settings.manage")
@screen("conversations.settings")
def remove_reader(db: Db, actor: CurrentActor) -> Response:
    setup.remove_reader(db, actor)
    return _see_other("/conversations/settings?notice=reader_removed")


@router.post("/conversations/settings/webhook", response_class=HTMLResponse)
@requires("conversations.settings.manage")
@screen("conversations.settings")
def new_webhook(db: Db, actor: CurrentActor) -> Response:
    setup.new_webhook_key(db, actor)
    return _see_other("/conversations/settings?notice=webhook")


@router.post("/conversations/settings/check", response_class=HTMLResponse)
@requires("conversations.settings.manage")
@screen("conversations.settings")
def check_now(request: Request, db: Db, actor: CurrentActor) -> Response:
    from app.modules.conversations import routes_webhook  # noqa: PLC0415

    try:
        with db.begin_nested():
            setup.check_now(db, actor)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _problem(request, db, actor, exc)
    try:
        routes_webhook.dispatch("sync", None)
    except Exception:  # a missing broker: the regular check runs anyway
        log.exception("conversations.queue_failed")
    return _see_other("/conversations/settings?notice=checking")
