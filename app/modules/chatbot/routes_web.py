"""Chat bot web routes (ADR 0038): the overview and the Playground (16b), the settings
(switch, Chatwoot connection, branch inboxes, rules and messages) and the knowledge files
(list, search, import, editor with preview, versions, delete and restore) (16a). Routes
translate forms and render; the services do the work."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, screen
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.chatbot import (
    analytics,
    common,
    customers,
    importer,
    knowledge,
    overview,
    panel,
    playground,
    setup,
    spend,
)
from app.modules.chatbot.models import CATEGORIES
from app.modules.finance import service as finance
from app.modules.pos import service as pos
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
Upload = Annotated[ReceivedUpload, Depends(upload_body(importer.MAX_BYTES))]
Problem = ValidationFailed | Conflict | PermissionDenied

TABS = ("connection", "inboxes", "rules")
TAB_LABELS = {
    "connection": "Connection",
    "inboxes": "Branch inboxes",
    "rules": "Rules and messages",
}
NOTICES = {
    "switch": "The bot's switch is changed.",
    "connection": "Connection saved.",
    "inbox": "Inbox linked.",
    "removed": "Inbox removed. Its messages now go to people.",
    "rules": "Rules and messages saved.",
    "saved": "Version saved. The bot uses it now.",
    "deleted": "File deleted. The bot no longer uses it.",
    "restored": "File restored. The bot uses it again.",
    "purged": "File deleted forever, with its versions.",
    "rolled_back": "That version is now the current one.",
}


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: Problem) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _shell(db: Session, actor: Actor, section: str, *crumbs: str) -> Any:
    return build_shell(
        db,
        actor,
        active_module="chatbot",
        active_section=section,
        crumbs=["Chat bot", section, *crumbs],
    )


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise NotFound() from exc


# ------------------------------------------------------------------ settings


def _settings_values(db: Session) -> dict[str, Any]:
    row = common.settings(db)
    values: dict[str, Any] = {
        "url": row.chatwoot_url or "",
        "public_url": row.chatwoot_public_url or "",
        "account_id": str(row.chatwoot_account_id or ""),
        "phrases": ", ".join(row.human_phrases or []),
        "max_turns": str(row.max_turns),
        "confidence": f"{row.confidence:.2f}",
        "daily_cap": f"{row.daily_cap_usd:.2f}",
        "keep_days": str(row.keep_days),
        "greeting": row.greeting,
        "holding_message": row.holding_message,
        "accepted_message": row.accepted_message,
        "rejected_message": row.rejected_message,
    }
    for c in CATEGORIES:
        values[f"kw_{c}"] = ", ".join((row.handoff_keywords or {}).get(c, []))
    return values


def _settings_context(db: Session, actor: Actor, tab: str, **extra: Any) -> dict[str, Any]:
    tab = tab if tab in TABS else "connection"
    row = common.settings(db)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Settings"),
        "page_title": "Chat bot settings",
        "s": row,
        "tab": tab,
        "tabs": TABS,
        "tab_labels": TAB_LABELS,
        "switch_labels": common.SWITCH_LABELS,
        "switch_hints": common.SWITCH_HINTS,
        "can_switch": common.can(db, actor.user_id, common.SWITCH),
        "ready": common.readiness(db),
        "ai_problem": common.ai_problem(db),
        "inboxes": setup.inboxes(db),
        "branches": pos.restaurant_branches(db),
        "accounts": finance.transfer_accounts(db),
        "categories": CATEGORIES,
        "category_labels": common.CATEGORY_LABELS,
        "webhook_url": "",
        "values": _settings_values(db),
        "editing": None,
        "rows": [_blank_row()],  # the inbox form's branch rows
        "max_rows": setup.MAX_INBOX_BRANCHES,
        "errors": {},
        "notice": None,
        "check": None,
    }
    context.update(extra)
    return context


@router.get("/chatbot/settings", response_class=HTMLResponse)
@requires("chatbot.settings.manage")
@screen("chatbot.settings")
def settings_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "connection",
    edit: str = "",
    notice: str = "",
) -> HTMLResponse:
    context = _settings_context(db, actor, tab, notice=NOTICES.get(notice))
    if edit:
        found = next((i for i in context["inboxes"] if str(i.id) == edit), None)
        if found is not None:
            context["editing"] = found
            context["values"].update({"inbox_id": str(found.inbox_id), "inbox_name": found.name})
            context["rows"] = [
                {
                    "branch_id": str(b.branch_id),
                    "transfer_account_id": str(b.transfer_account_id or ""),
                    "team_id": str(b.team_id or ""),
                }
                for b in found.branches
            ] or [_blank_row()]
    context["webhook_url"] = str(request.base_url).rstrip("/") + "/webhooks/chatwoot"
    return _render(request, "chatbot/settings.html", context)


def _blank_row() -> dict[str, str]:
    return {"branch_id": "", "transfer_account_id": "", "team_id": ""}


def _form_rows(f: dict[str, str]) -> list[dict[str, str]]:
    """The inbox form's numbered branch rows (branch_id_0, transfer_account_id_0, …)."""
    rows = []
    for n in range(setup.MAX_INBOX_BRANCHES + 5):
        if f"branch_id_{n}" not in f:
            break
        rows.append({k: f.get(f"{k}_{n}", "") for k in _blank_row()})
    return rows


def _settings_problem(
    request: Request,
    db: Session,
    actor: Actor,
    tab: str,
    f: dict[str, str],
    exc: Problem | None,
    rows: list[dict[str, str]] | None = None,
) -> HTMLResponse:
    context = _settings_context(db, actor, tab, errors=_errors(exc) if exc else {})
    context["values"].update(f)
    context["rows"] = rows if rows is not None else (_form_rows(f) or [_blank_row()])
    context["webhook_url"] = str(request.base_url).rstrip("/") + "/webhooks/chatwoot"
    if f.get("edit"):
        context["editing"] = next((i for i in context["inboxes"] if str(i.id) == f["edit"]), None)
    return _render(request, "chatbot/settings.html", context, 422 if exc else 200)


@router.post("/chatbot/settings/switch", response_class=HTMLResponse)
@requires("chatbot.bot.switch")
@screen("chatbot.settings")
def switch(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    tab = f.get("tab", "connection")
    try:
        with db.begin_nested():
            setup.set_switch(db, actor, f.get("switch", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        if not common.can(db, actor.user_id, common.SETTINGS):
            raise
        return _settings_problem(request, db, actor, tab, {}, exc)
    return _see_other(f"/chatbot/settings?tab={tab}&notice=switch")


@router.post("/chatbot/settings/connection", response_class=HTMLResponse)
@requires("chatbot.settings.manage")
@screen("chatbot.settings")
def save_connection(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    data = setup.ConnectionInput(
        f.get("url", ""),
        f.get("public_url", ""),
        f.get("account_id", ""),
        f.get("bot_token", ""),
        f.get("webhook_secret", ""),
    )
    try:
        with db.begin_nested():
            setup.save_connection(db, actor, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        safe = {k: v for k, v in f.items() if k not in ("bot_token", "webhook_secret")}
        return _settings_problem(request, db, actor, "connection", safe, exc)
    return _see_other("/chatbot/settings?tab=connection&notice=connection")


@router.post("/chatbot/settings/test", response_class=HTMLResponse)
@requires("chatbot.settings.manage")
@screen("chatbot.settings")
def test_connection(request: Request, db: Db, actor: CurrentActor) -> Response:
    try:
        with db.begin_nested():
            result = setup.test_connection(db, actor)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _settings_problem(request, db, actor, "connection", {}, exc)
    context = _settings_context(db, actor, "connection", check=result)
    context["webhook_url"] = str(request.base_url).rstrip("/") + "/webhooks/chatwoot"
    return _render(request, "chatbot/settings.html", context)


@router.post("/chatbot/settings/inboxes", response_class=HTMLResponse)
@requires("chatbot.settings.manage")
@screen("chatbot.settings")
def save_inbox(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    """Save an inbox; or, for the form's own buttons, add a branch row or remove one."""
    edit = f.get("edit", "")
    rows = _form_rows(f)
    if "more" in f:
        if len(rows) < setup.MAX_INBOX_BRANCHES:
            rows.append(_blank_row())
        return _settings_problem(request, db, actor, "inboxes", f, None, rows)
    if f.get("drop", "").isdigit():
        drop = int(f["drop"])
        rows = [r for n, r in enumerate(rows) if n != drop] or [_blank_row()]
        return _settings_problem(request, db, actor, "inboxes", f, None, rows)
    data = setup.InboxInput(
        f.get("inbox_id", ""),
        f.get("inbox_name", ""),
        tuple(setup.BranchInput(**r) for r in rows),
    )
    try:
        with db.begin_nested():
            setup.save_inbox(db, actor, _uuid(edit) if edit else None, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _settings_problem(request, db, actor, "inboxes", f, exc)
    return _see_other("/chatbot/settings?tab=inboxes&notice=inbox")


@router.post("/chatbot/settings/inboxes/{row_id}/remove", response_class=HTMLResponse)
@requires("chatbot.settings.manage")
@screen("chatbot.settings")
def remove_inbox(request: Request, db: Db, actor: CurrentActor, row_id: str) -> Response:
    with db.begin_nested():
        setup.remove_inbox(db, actor, _uuid(row_id))
    return _see_other("/chatbot/settings?tab=inboxes&notice=removed")


@router.post("/chatbot/settings/rules", response_class=HTMLResponse)
@requires("chatbot.settings.manage")
@screen("chatbot.settings")
def save_rules(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    data = setup.RulesInput(
        {c: f.get(f"kw_{c}", "") for c in CATEGORIES},
        f.get("phrases", ""),
        f.get("max_turns", ""),
        f.get("confidence", ""),
        f.get("daily_cap", ""),
        f.get("keep_days", ""),
        f.get("greeting", ""),
        f.get("holding_message", ""),
        f.get("accepted_message", ""),
        f.get("rejected_message", ""),
    )
    try:
        with db.begin_nested():
            setup.save_rules(db, actor, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _settings_problem(request, db, actor, "rules", f, exc)
    return _see_other("/chatbot/settings?tab=rules&notice=rules")


# ------------------------------------------------------------------ knowledge


def _knowledge_context(db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    rows = knowledge.files(db, actor)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Knowledge"),
        "page_title": "Knowledge",
        "files": [r for r in rows if r.deleted_at is None],
        "deleted": [r for r in rows if r.deleted_at is not None],
        "q": "",
        "hits": None,
        "values": {},
        "errors": {},
        "notice": None,
        "max_mb": importer.MAX_BYTES // 1_000_000,
    }
    context.update(extra)
    return context


@router.get("/chatbot/knowledge", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge")
def knowledge_page(
    request: Request, db: Db, actor: CurrentActor, q: str = "", notice: str = ""
) -> HTMLResponse:
    q = q.strip()[:200]
    hits = knowledge.search(db, q) if q else None
    context = _knowledge_context(db, actor, q=q, hits=hits, notice=NOTICES.get(notice))
    return _render(request, "chatbot/knowledge.html", context)


def _edit_context(
    db: Session,
    actor: Actor,
    row: Any,
    text: str,
    **extra: Any,
) -> dict[str, Any]:
    name = row.filename if row is not None else extra.pop("filename", "")
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Knowledge", name or "New file"),
        "page_title": name or "New file",
        "file": row,
        "filename": name,
        "text": text,
        "preview": knowledge.preview(text) if text.strip() else "",
        "sections": len(knowledge.sections(name or "file.md", text)),
        "versions": knowledge.versions(db, actor, row.id) if row is not None else [],
        "max_chars": knowledge.MAX_BYTES,
        "note": "",
        "imported": None,
        "warnings": [],
        "viewing": None,
        "diff": [],
        "errors": {},
        "notice": None,
    }
    context.update(extra)
    return context


@router.post("/chatbot/knowledge/import", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge_edit")
def import_document(request: Request, db: Db, actor: CurrentActor, upload: Upload) -> Response:
    """Convert the upload and open it in the editor. Nothing is saved until a person
    reviews it and saves a version."""
    try:
        common.require(db, actor, common.KNOWLEDGE)
        if upload.errors:
            raise ValidationFailed(field_errors=upload.errors)
        converted = importer.convert(upload.data, upload.filename or "")
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _knowledge_context(db, actor, values=upload.fields, errors=_errors(exc))
        return _render(request, "chatbot/knowledge.html", context, 422)
    wanted = (upload.fields.get("save_as") or "").strip().lower() or converted.filename
    if not wanted.endswith(".md"):
        wanted += ".md"
    context = _edit_context(
        db,
        actor,
        None,
        converted.markdown,
        filename=wanted,
        imported=upload.filename or "the document",
        warnings=converted.warnings,
        note=f"Imported from {upload.filename or 'a document'}"[:200],
    )
    return _render(request, "chatbot/knowledge_edit.html", context)


@router.get("/chatbot/knowledge/new", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge_edit")
def new_file(request: Request, db: Db, actor: CurrentActor) -> HTMLResponse:
    common.require(db, actor, common.KNOWLEDGE)
    text = "# Title\n\n## A question customers ask\n\nThe answer.\n"
    return _render(request, "chatbot/knowledge_edit.html", _edit_context(db, actor, None, text))


@router.post("/chatbot/knowledge/new", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge_edit")
def create_file(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    text, name, note = f.get("content", ""), f.get("filename", ""), f.get("note", "")
    if f.get("action") == "preview":
        context = _edit_context(db, actor, None, text, filename=name, note=note)
        return _render(request, "chatbot/knowledge_edit.html", context)
    try:
        with db.begin_nested():
            file_id = knowledge.save(db, actor, None, name, text, note=note)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _edit_context(
            db, actor, None, text, filename=name, note=note, errors=_errors(exc)
        )
        return _render(request, "chatbot/knowledge_edit.html", context, 422)
    return _see_other(f"/chatbot/knowledge/{file_id}?notice=saved")


@router.get("/chatbot/knowledge/{file_id}", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge_edit")
def edit_file(
    request: Request,
    db: Db,
    actor: CurrentActor,
    file_id: str,
    version: int | None = None,
    notice: str = "",
) -> HTMLResponse:
    row = knowledge.get(db, actor, _uuid(file_id))
    current = knowledge.content(db, row)
    extra: dict[str, Any] = {"notice": NOTICES.get(notice)}
    text = current
    if version is not None and version != row.version:
        old = knowledge.content(db, row, version)
        extra["viewing"] = version
        extra["diff"] = knowledge.diff(old, current, f"v{version}", f"v{row.version}")
        text = old
    context = _edit_context(db, actor, row, text, **extra)
    return _render(request, "chatbot/knowledge_edit.html", context)


@router.post("/chatbot/knowledge/{file_id}", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge_edit")
def save_file(request: Request, db: Db, actor: CurrentActor, file_id: str, f: Fields) -> Response:
    row = knowledge.get(db, actor, _uuid(file_id))
    text, note = f.get("content", ""), f.get("note", "")
    if f.get("action") == "preview":
        context = _edit_context(db, actor, row, text, note=note)
        return _render(request, "chatbot/knowledge_edit.html", context)
    try:
        with db.begin_nested():
            knowledge.save(db, actor, row.id, row.filename, text, note=note)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _edit_context(db, actor, row, text, note=note, errors=_errors(exc))
        return _render(request, "chatbot/knowledge_edit.html", context, 422)
    return _see_other(f"/chatbot/knowledge/{row.id}?notice=saved")


@router.post("/chatbot/knowledge/{file_id}/versions/{version}/restore", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge_edit")
def roll_back(
    request: Request, db: Db, actor: CurrentActor, file_id: str, version: int
) -> Response:
    row_id = _uuid(file_id)
    try:
        with db.begin_nested():
            knowledge.restore_version(db, actor, row_id, version)
    except (ValidationFailed, Conflict) as exc:
        row = knowledge.get(db, actor, row_id)
        context = _edit_context(db, actor, row, knowledge.content(db, row), errors=_errors(exc))
        return _render(request, "chatbot/knowledge_edit.html", context, 422)
    return _see_other(f"/chatbot/knowledge/{row_id}?notice=rolled_back")


@router.post("/chatbot/knowledge/{file_id}/{action}", response_class=HTMLResponse)
@requires("chatbot.knowledge.manage")
@screen("chatbot.knowledge")
def file_action(
    request: Request, db: Db, actor: CurrentActor, file_id: str, action: str
) -> Response:
    """delete, restore or purge (delete forever)."""
    run = {"delete": knowledge.remove, "restore": knowledge.restore, "purge": knowledge.purge}
    if action not in run:
        raise NotFound()
    try:
        with db.begin_nested():
            run[action](db, actor, _uuid(file_id))
    except Conflict as exc:
        context = _knowledge_context(db, actor, errors=_errors(exc))
        return _render(request, "chatbot/knowledge.html", context, 409)
    notice = {"delete": "deleted", "restore": "restored", "purge": "purged"}[action]
    return _see_other(f"/chatbot/knowledge?notice={notice}")


# ------------------------------------------------------------------ overview (16b)


@router.get("/chatbot", response_class=HTMLResponse)
@requires("chatbot.report.read")
@screen("chatbot.overview")
def overview_page(request: Request, db: Db, actor: CurrentActor, notice: str = "") -> HTMLResponse:
    row = common.settings(db)
    context = {
        "shell": _shell(db, actor, "Overview"),
        "page_title": "Chat bot",
        "s": row,
        "o": overview.today(db, actor),
        "ready": common.readiness(db),
        "can_switch": common.can(db, actor.user_id, common.SWITCH),
        "can_knowledge": common.can(db, actor.user_id, common.KNOWLEDGE),
        "switch_labels": common.SWITCH_LABELS,
        "switch_hints": common.SWITCH_HINTS,
        "notice": NOTICES.get(notice),
        "errors": {},
    }
    return _render(request, "chatbot/overview.html", context)


@router.post("/chatbot/switch", response_class=HTMLResponse)
@requires("chatbot.bot.switch")
@screen("chatbot.overview")
def overview_switch(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            setup.set_switch(db, actor, f.get("switch", ""))
    except (ValidationFailed, Conflict) as exc:
        if not common.can(db, actor.user_id, common.REPORT):
            raise
        context = {
            "shell": _shell(db, actor, "Overview"),
            "page_title": "Chat bot",
            "s": common.settings(db),
            "o": overview.today(db, actor),
            "ready": common.readiness(db),
            "can_switch": True,
            "can_knowledge": common.can(db, actor.user_id, common.KNOWLEDGE),
            "switch_labels": common.SWITCH_LABELS,
            "switch_hints": common.SWITCH_HINTS,
            "notice": None,
            "errors": _errors(exc),
        }
        return _render(request, "chatbot/overview.html", context, 422)
    if not common.can(db, actor.user_id, common.REPORT):
        return _see_other("/chatbot/settings?notice=switch")
    return _see_other("/chatbot?notice=switch")


# ------------------------------------------------------------------ playground (16b)

PLAYGROUND_TABS = {"ask": "Ask the bot", "simulate": "Simulate a chat"}


def _playground_context(db: Session, actor: Actor, tab: str, **extra: Any) -> dict[str, Any]:
    usage = spend.usage_today(db)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Playground"),
        "page_title": "Playground",
        "tab": tab if tab in PLAYGROUND_TABS else "ask",
        "tabs": PLAYGROUND_TABS,
        "branches": [
            (
                b,
                [
                    i.inbox_id
                    for i in setup.inboxes(db)
                    if any(x.branch_id == b.id for x in i.branches)
                ],
            )
            for b in pos.restaurant_branches(db)
        ],
        "shared_inboxes": [i for i in setup.inboxes(db) if i.asks],  # ADR 0039
        "spent": usage["spent"],
        "cap": usage["cap"],
        "values": {},
        "errors": {},
        "result": None,
        "summary_note": "",
        "ai_problem": common.ai_problem(db),
    }
    context.update(extra)
    return context


@router.get("/chatbot/playground", response_class=HTMLResponse)
@requires("chatbot.playground.use")
@screen("chatbot.playground")
def playground_page(
    request: Request, db: Db, actor: CurrentActor, tab: str = "ask"
) -> HTMLResponse:
    context = _playground_context(db, actor, tab)
    return _render(request, "chatbot/playground.html", context)


@router.post("/chatbot/playground", response_class=HTMLResponse)
@requires("chatbot.playground.use")
@screen("chatbot.playground")
def playground_run(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    tab = f.get("tab", "ask")
    text = f.get("transcript", "") if tab == "simulate" else f.get("message", "")
    try:
        with db.begin_nested():
            result = playground.run(
                db,
                actor,
                f.get("branch_id", ""),
                text,
                name=f.get("name", ""),
                phone=f.get("phone", ""),
                force_handoff=tab == "simulate" and f.get("mode") == "force",
                receipt_sent=tab == "simulate" and bool(f.get("receipt")),
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        errors = _errors(exc)
        if tab == "ask" and "transcript" in errors:
            errors["message"] = "Write the customer's message."
        context = _playground_context(db, actor, tab, values=f, errors=errors)
        return _render(request, "chatbot/playground.html", context, 422)
    context = _playground_context(
        db, actor, tab, values=f, result=result, summary_note=playground.summary_note(result)
    )
    return _render(request, "chatbot/playground.html", context)


# ------------------------------------------------------------------ the Chatwoot panel (16d)

PANEL_NOTICES = {
    "token": "Your Chatwoot token is saved.",
    "token_removed": "Your Chatwoot token is removed. The panel can't send as you without one.",
    "linked": 'The panel is linked. Go back to Chatwoot and choose "I\'ve confirmed it".',
    "signed_out": "Signed out.",
}


def _panel_link_context(db: Session, actor: Actor, code: str = "", **extra: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Chatwoot panel"),
        "page_title": "Chatwoot panel",
        "token": panel.agent_token(db, actor),
        "sessions": panel.sessions(db, actor),
        "code": panel.normalise_code(code) or code[:9],
        "connected": bool(common.settings(db).chatwoot_url),
        "errors": {},
        "notice": None,
    }
    context.update(extra)
    return context


@router.get("/chatbot/panel-link", response_class=HTMLResponse)
@requires("chatbot.panel.use")
@screen("chatbot.panel_link")
def panel_link_page(
    request: Request, db: Db, actor: CurrentActor, code: str = "", notice: str = ""
) -> HTMLResponse:
    context = _panel_link_context(db, actor, code, notice=PANEL_NOTICES.get(notice))
    return _render(request, "chatbot/panel_link.html", context)


@router.post("/chatbot/panel-link/{action}", response_class=HTMLResponse)
@requires("chatbot.panel.use")
@screen("chatbot.panel_link")
def panel_link_action(
    request: Request, db: Db, actor: CurrentActor, action: str, f: Fields
) -> Response:
    """token, remove-token, confirm or sign-out (one panel with `session`, else all)."""
    try:
        with db.begin_nested():
            if action == "token":
                panel.save_token(db, actor, f.get("token", ""))
                notice = "token"
            elif action == "remove-token":
                panel.remove_token(db, actor)
                notice = "token_removed"
            elif action == "confirm":
                panel.confirm(db, actor, f.get("code", ""))
                notice = "linked"
            elif action == "sign-out":
                session_id = f.get("session", "")
                panel.sign_out(db, actor, _uuid(session_id) if session_id else None)
                notice = "signed_out"
            else:
                raise NotFound()
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _panel_link_context(db, actor, f.get("code", ""), errors=_errors(exc))
        return _render(request, "chatbot/panel_link.html", context, 422)
    return _see_other(f"/chatbot/panel-link?notice={notice}")


# ------------------------------------------------------------------ customers (16e)


@router.get("/chatbot/customers", response_class=HTMLResponse)
@requires("chatbot.customer.manage")
@screen("chatbot.customers")
def customers_page(
    request: Request, db: Db, actor: CurrentActor, q: str = "", page: int = 1, notice: str = ""
) -> HTMLResponse:
    rows, total = customers.search(db, actor, q, page)
    context = {
        "shell": _shell(db, actor, "Customers"),
        "page_title": "Customers",
        "rows": rows,
        "total": total,
        "q": q.strip()[:100],
        "page": max(page, 1),
        "per_page": customers.PAGE,
        "keep_days": common.settings(db).keep_days,
        "notice": CUSTOMER_NOTICES.get(notice),
    }
    return _render(request, "chatbot/customers.html", context)


CUSTOMER_NOTICES = {
    "memory": (
        "The customer's memory is deleted. Their chats stay until they're past the keeping period."
    ),
    "all": (
        "Everything the bot kept about this customer is deleted. Delete it in Chatwoot too "
        "for an erasure request."
    ),
}
LANGUAGE_LABELS = {"": "Auto", "en": "English", "pcm": "Pidgin", "yo": "Yoruba"}


@router.get("/chatbot/customers/{row_id}", response_class=HTMLResponse)
@requires("chatbot.customer.manage")
@screen("chatbot.customer")
def customer_page(request: Request, db: Db, actor: CurrentActor, row_id: str) -> HTMLResponse:
    found = customers.detail(db, actor, _uuid(row_id))
    context = {
        "shell": _shell(db, actor, "Customers", found.contact.name or "A customer"),
        "page_title": found.contact.name or "A customer",
        "d": found,
        "keep_days": common.settings(db).keep_days,
        "languages": LANGUAGE_LABELS,
    }
    return _render(request, "chatbot/customer.html", context)


@router.post("/chatbot/customers/{row_id}/{action}", response_class=HTMLResponse)
@requires("chatbot.customer.manage")
@screen("chatbot.customer")
def customer_delete(
    request: Request, db: Db, actor: CurrentActor, row_id: str, action: str
) -> Response:
    """delete-memory or delete-all."""
    run = {
        "delete-memory": (customers.delete_memory, "memory"),
        "delete-all": (customers.delete_all, "all"),
    }
    if action not in run:
        raise NotFound()
    fn, notice = run[action]
    with db.begin_nested():
        fn(db, actor, _uuid(row_id))
    return _see_other(f"/chatbot/customers?notice={notice}")


# ------------------------------------------------------------------ analytics (16e)


@router.get("/chatbot/analytics", response_class=HTMLResponse)
@requires("chatbot.report.read")
@screen("chatbot.analytics")
def analytics_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    period: str = "month",
    start: str = "",
    end: str = "",
    branch: str = "",
) -> HTMLResponse:
    f = analytics.filters(period, start, end, branch)
    context = {
        "shell": _shell(db, actor, "Analytics"),
        "page_title": "Analytics",
        "r": analytics.report(db, actor, f),
        "periods": analytics.PERIODS,
        "branches": pos.restaurant_branches(db),
        "query": f"period={f.period}&start={f.start}&end={f.end}&branch={f.branch_id or ''}",
    }
    return _render(request, "chatbot/analytics.html", context)


@router.get("/chatbot/analytics.csv")
@requires("chatbot.report.read")
def analytics_csv(
    db: Db,
    actor: CurrentActor,
    table: str = "reasons",
    period: str = "month",
    start: str = "",
    end: str = "",
    branch: str = "",
) -> Response:
    if table not in analytics.TABLES:
        raise NotFound()
    f = analytics.filters(period, start, end, branch)
    body = analytics.as_csv(analytics.report(db, actor, f), table)
    name = f"chatbot-{table}-{f.start:%Y%m%d}-{f.end:%Y%m%d}.csv"
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
