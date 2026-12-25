"""Customer conversations web routes (ADR 0042, 19a to 19d): the conversations list with
a chat, its reply box (with WhatsApp's templates) and its customer panel, a chat's files
through the ERP, and the settings. Routes translate forms and render; the services do the work."""

import contextlib
import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login, screen
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations import chats, common, customer, replies, setup
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
ReplyUpload = Annotated[ReceivedUpload, Depends(upload_body(replies.MAX_FILE))]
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
    return _page(request, db, actor, f, c)


def _chat_context(db: Session, actor: Actor, chat_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    """What the header, the messages and the reply box need."""
    chat = chats.chat(db, actor, chat_id)
    has_reply_box = extra.get("main", "reply") == "reply"
    return {
        "chat": chat,
        "version": chats.version(chat),
        "box": replies.box(db, actor, chat_id),
        "me": actor.user_id,
        "mode": "reply",
        "content": "",
        "errors": {},
        "send_error": "",
        "header_error": "",
        "warning": "",
        "had_file": False,
        "sent": False,
        "templates": replies.templates(db, actor, chat_id) if has_reply_box else [],
        "chosen": "",
        "given": {},
        "oob": False,
        **extra,
    }


def _customer_context(
    db: Session, actor: Actor, chat_id: uuid.UUID, *, find: bool = False, q: str = "", **extra: Any
) -> dict[str, Any]:
    """What the customer panel needs. `find` shows the search and the new customer form."""
    panel = customer.panel(db, actor, chat_id)
    find = panel.may_link and (find or not (panel.linked or panel.suggestions))
    return {
        "panel": panel,
        "find": find,
        "find_q": q,
        "found": customer.search(db, actor, chat_id, q) if find and q.strip() else [],
        "customer_error": "",
        "customer_errors": {},
        "customer_given": {},
        **extra,
    }


def _page(
    request: Request,
    db: Session,
    actor: Actor,
    f: chats.Filters,
    c: str = "",
    status: int = 200,
    customer_panel: dict[str, Any] | None = None,
    **extra: Any,
) -> HTMLResponse:
    listing = chats.listing(db, actor, f)
    chosen: dict[str, Any] = {"chat": None}
    if c:
        with contextlib.suppress(NotFound):
            chosen = _chat_context(db, actor, _uuid(c), **extra)
            chosen.update(customer_panel or _customer_context(db, actor, _uuid(c)))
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
            **chosen,
            "params": params,
            "tabs": chats.TABS,
            "can_settings": common.can(db, actor.user_id, common.SETTINGS),
            "set_up": bool(common.shown_inbox_ids(db)),
        },
        status,
    )


# ------------------------------------------------------------------ answering (19b)


def _fragment(request: Request) -> bool:
    """One of the chat's own htmx requests, not a boosted link or form (a whole page)."""
    return "HX-Request" in request.headers and "HX-Boosted" not in request.headers


def _after(
    request: Request,
    db: Session,
    actor: Actor,
    chat_id: uuid.UUID,
    main: str,
    *,
    problem: Problem | None = None,
    **extra: Any,
) -> Response:
    """Show the chat as it is now: just its parts for htmx, or the whole page."""
    status = 422 if problem is not None else 200
    if _fragment(request):
        context = _chat_context(db, actor, chat_id, main=main, **extra)
        return _render(request, "conversations/_changed.html", context, status)
    if problem is None and not extra.get("warning"):
        return _see_other(f"/conversations?c={chat_id}")
    f = chats.clean("open", "")
    return _page(request, db, actor, f, str(chat_id), status, **extra)


def _message(exc: Problem) -> str:
    errors = getattr(exc, "field_errors", None)
    return next(iter(errors.values())) if errors else exc.message


@router.get("/conversations/{chat_id}/thread", response_class=HTMLResponse)
@requires_login
@screen("conversations.list")
def thread(
    request: Request,
    db: Db,
    actor: CurrentActor,
    chat_id: str,
    seen: str = "",
    closed: str = "0",
) -> Response:
    """An open chat asks for changes every few seconds. Nothing changed: 204."""
    context = _chat_context(db, actor, _uuid(chat_id), main="thread")
    now_closed = "1" if context["box"].window_closed else "0"
    if seen == context["version"] and closed == now_closed:
        return Response(status_code=204)
    return _render(request, "conversations/_changed.html", context)


@router.post("/conversations/{chat_id}/reply", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def reply(
    request: Request, db: Db, actor: CurrentActor, chat_id: str, upload: ReplyUpload
) -> Response:
    found = _uuid(chat_id)
    mode = "note" if upload.fields.get("mode") == "note" else "reply"
    content = upload.fields.get("content", "")
    try:
        if upload.errors:
            raise ValidationFailed(field_errors=upload.errors)
        file = replies.Upload(upload.filename, upload.data) if upload.data else None
        with db.begin_nested():
            warning = replies.send(db, actor, found, content, private=mode == "note", upload=file)
    except (ValidationFailed, Conflict) as exc:
        return _after(
            request,
            db,
            actor,
            found,
            "reply",
            problem=exc,
            mode=mode,
            content=content,
            send_error=_message(exc),
            had_file=bool(upload.filename),
        )
    return _after(request, db, actor, found, "reply", mode=mode, warning=warning or "", sent=True)


@router.post("/conversations/{chat_id}/template", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def send_template(
    request: Request, db: Db, actor: CurrentActor, chat_id: str, fields: Fields
) -> Response:
    found, chosen = _uuid(chat_id), fields.get("template", "")
    try:
        with db.begin_nested():
            warning = replies.send_template(db, actor, found, _uuid(chosen), fields)
    except (ValidationFailed, Conflict) as exc:
        errors = getattr(exc, "field_errors", None) or {}
        # A blank's problem shows under it; the rest at the top.
        text = errors.get("form") or ("" if errors else exc.message)
        return _after(
            request,
            db,
            actor,
            found,
            "reply",
            problem=exc,
            chosen=chosen,
            given=fields,
            errors=errors,
            send_error=text,
        )
    return _after(request, db, actor, found, "reply", warning=warning or "")


@router.post("/conversations/{chat_id}/assign", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def assign(request: Request, db: Db, actor: CurrentActor, chat_id: str, fields: Fields) -> Response:
    found, user = _uuid(chat_id), fields.get("user", "")
    try:
        with db.begin_nested():
            replies.assign(db, actor, found, _uuid(user) if user else None)
    except (ValidationFailed, Conflict) as exc:
        text = _message(exc)
        return _after(request, db, actor, found, "header", problem=exc, header_error=text)
    return _after(request, db, actor, found, "header")


@router.post("/conversations/{chat_id}/status", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def set_status(
    request: Request, db: Db, actor: CurrentActor, chat_id: str, fields: Fields
) -> Response:
    found = _uuid(chat_id)
    try:
        with db.begin_nested():
            replies.set_status(db, actor, found, fields.get("status", ""))
    except (ValidationFailed, Conflict) as exc:
        text = _message(exc)
        return _after(request, db, actor, found, "header", problem=exc, header_error=text)
    return _after(request, db, actor, found, "header")


@router.post("/conversations/{chat_id}/token", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def save_token(
    request: Request, db: Db, actor: CurrentActor, chat_id: str, fields: Fields
) -> Response:
    found = _uuid(chat_id)
    try:
        with db.begin_nested():
            replies.save_token(db, actor, fields.get("token", ""))
    except (ValidationFailed, Conflict) as exc:
        errors = {"token": _message(exc)}
        return _after(request, db, actor, found, "reply", problem=exc, errors=errors)
    return _see_other(f"/conversations?c={found}")


# ------------------------------------------------------------------ the customer (19d)


def _customer_panel(
    request: Request,
    db: Session,
    actor: Actor,
    chat_id: uuid.UUID,
    status: int = 200,
    **extra: Any,
) -> Response:
    """The panel as it is now: on its own for htmx, or in the whole page."""
    context = _customer_context(db, actor, chat_id, **extra)
    if _fragment(request):
        return _render(request, "conversations/_customer.html", context, status)
    f = chats.clean("open", "")
    return _page(request, db, actor, f, str(chat_id), status, customer_panel=context)


def _customer_done(request: Request, db: Session, actor: Actor, chat_id: uuid.UUID) -> Response:
    if _fragment(request):
        return _customer_panel(request, db, actor, chat_id)
    return _see_other(f"/conversations?c={chat_id}")


@router.get("/conversations/{chat_id}/customer", response_class=HTMLResponse)
@requires_login
@screen("conversations.list")
def customer_panel(
    request: Request, db: Db, actor: CurrentActor, chat_id: str, find: str = "", q: str = ""
) -> Response:
    return _customer_panel(request, db, actor, _uuid(chat_id), find=find == "1", q=q[:80])


@router.post("/conversations/{chat_id}/customer/link", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def link_customer(
    request: Request, db: Db, actor: CurrentActor, chat_id: str, fields: Fields
) -> Response:
    found = _uuid(chat_id)
    try:
        with db.begin_nested():
            customer.link(db, actor, found, _uuid(fields.get("customer", "")))
    except (ValidationFailed, Conflict) as exc:
        text = _message(exc)
        return _customer_panel(request, db, actor, found, 422, customer_error=text)
    return _customer_done(request, db, actor, found)


@router.post("/conversations/{chat_id}/customer/unlink", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def unlink_customer(request: Request, db: Db, actor: CurrentActor, chat_id: str) -> Response:
    found = _uuid(chat_id)
    try:
        with db.begin_nested():
            customer.remove_link(db, actor, found)
    except (ValidationFailed, Conflict) as exc:
        text = _message(exc)
        return _customer_panel(request, db, actor, found, 422, customer_error=text)
    return _customer_done(request, db, actor, found)


@router.post("/conversations/{chat_id}/customer/add", response_class=HTMLResponse)
@requires("conversations.chat.reply")
@screen("conversations.list")
def add_customer(
    request: Request, db: Db, actor: CurrentActor, chat_id: str, fields: Fields
) -> Response:
    found = _uuid(chat_id)
    try:
        with db.begin_nested():
            customer.add(
                db,
                actor,
                found,
                name=fields.get("customer_name", ""),
                phone=fields.get("customer_phone", ""),
                email=fields.get("customer_email", ""),
            )
    except (ValidationFailed, Conflict) as exc:
        errors = getattr(exc, "field_errors", None) or {}
        return _customer_panel(
            request,
            db,
            actor,
            found,
            422,
            find=True,
            customer_errors=errors,
            customer_error="" if errors else exc.message,
            customer_given=fields,
        )
    return _customer_done(request, db, actor, found)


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
        "inbox_templates": [],
        "values": {"copy_days": str(v.copy_days)},
        "errors": {},
        "notice": None,
    }
    context.update(extra)
    return context


def _edit(db: Session, actor: Actor, context: dict[str, Any], row_id: str) -> None:
    """Open the side panel for one inbox."""
    row = next((i for i in context["v"].inboxes if str(i.id) == row_id), None)
    context["editing"] = row
    if row is not None and row.has_templates:
        context["inbox_templates"] = setup.templates(db, actor, row.id)


@router.get("/conversations/settings", response_class=HTMLResponse)
@requires("conversations.settings.manage")
@screen("conversations.settings")
def settings_page(
    request: Request, db: Db, actor: CurrentActor, edit: str = "", notice: str = ""
) -> HTMLResponse:
    context = _settings_context(request, db, actor, notice=NOTICES.get(notice))
    if edit:
        _edit(db, actor, context, edit)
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
    prefix = "template_"
    chosen = [k.removeprefix(prefix) for k, v in fields.items() if k.startswith(prefix) and v]
    try:
        with db.begin_nested():
            setup.save_inbox(
                db, actor, _uuid(row_id), shown=fields.get("shown") == "on", branch_ids=picked
            )
            if fields.get("templates"):  # the panel listed them
                setup.save_templates(db, actor, _uuid(row_id), chosen)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        errors = getattr(exc, "field_errors", None) or {"form": exc.message}
        context = _settings_context(request, db, actor, errors=errors)
        _edit(db, actor, context, row_id)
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
