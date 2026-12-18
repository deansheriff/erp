"""AI workforce web routes (ADR 0041), stage 18a: the Tasks page (give a task, the list),
a task's timeline (answer, carry on, follow up, cancel; it refreshes while the agent
works), and the agents' settings. Routes translate forms and render; the services do the
work."""

import uuid
from typing import Annotated, Any

import markdown as md
import nh3
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, screen
from app.core import clock
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files.web import ReceivedUpload, upload_files
from app.identity.schemas import Actor
from app.modules.agents import common, setup, work
from app.modules.agents import files as agent_files
from app.modules.agents.setup import AgentInput
from app.modules.agents.tools import drafting
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
# The task form, with up to five files of up to 10 MB (18c).
Uploads = Annotated[
    ReceivedUpload, Depends(upload_files(agent_files.MAX_BYTES, agent_files.MAX_FILES))
]
Problem = ValidationFailed | Conflict | PermissionDenied
TAB_LABELS = {"waiting": "Waiting for you", "working": "Working", "done": "Done", "all": "All"}
NOTICES = {
    "confirmed": "Confirmed.",
    "discarded": "Draft discarded.",
    "all": "Every draft is confirmed.",
    "saved": "Agent saved.",
    "limits": "Limits saved.",
    "cancelled": "Task cancelled.",
}
TAGS = {
    "p",
    "ul",
    "ol",
    "li",
    "strong",
    "em",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "br",
    "code",
}


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: Problem) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _shell(db: Session, actor: Actor, section: str, *crumbs: str) -> Any:
    return build_shell(
        db, actor, active_module="agents", active_section=section, crumbs=["Agents", *crumbs]
    )


def as_html(text: str) -> str:
    """An agent's message: simple Markdown (lists, tables, emphasis), no links or HTML."""
    html = md.markdown(text, extensions=["tables", "sane_lists"])
    return nh3.clean(html, tags=TAGS, attributes={})


def _labels() -> dict[str, Any]:
    return {"status_labels": common.STATUS_LABELS, "status_tones": common.STATUS_TONES}


# ------------------------------------------------------------------ tasks


@router.get("/agents")
@requires(common.GIVE)
def agents_home(db: Db, actor: CurrentActor) -> RedirectResponse:
    return _see_other("/agents/tasks")


def _tasks_context(db: Session, actor: Actor, tab: str, **extra: Any) -> dict[str, Any]:
    tab = tab if tab in TAB_LABELS else "waiting"
    rows, counts = work.mine(db, actor, tab)
    return {
        "shell": _shell(db, actor, "Tasks", "Tasks"),
        "rows": rows,
        "counts": counts,
        "tab": tab,
        "tabs": TAB_LABELS,
        "choices": work.choices(db, actor),
        "max_files": agent_files.MAX_FILES,
        "file_days": common.settings(db).file_days,
        "problem": work.problem(db),
        "tasks_left": work.tasks_left(db, actor),
        "task_cap": common.settings(db).task_cap,
        "values": {},
        "errors": {},
        "notice": None,
        "page_title": "Tasks",
        **_labels(),
        **extra,
    }


@router.get("/agents/tasks", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.tasks")
def tasks_page(
    request: Request, db: Db, actor: CurrentActor, tab: str = "waiting", notice: str = ""
) -> HTMLResponse:
    context = _tasks_context(db, actor, tab, notice=NOTICES.get(notice))
    return _render(request, "agents/tasks.html", context)


@router.post("/agents/tasks", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.tasks")
def give_task(request: Request, db: Db, actor: CurrentActor, form: Uploads) -> Response:
    f = form.fields
    if form.errors:
        problem = "; ".join(form.errors.values())
        context = _tasks_context(db, actor, "waiting", values=f, errors={"files": problem})
        return _render(request, "agents/tasks.html", context, 422)
    agent_id = None
    try:
        agent_id = uuid.UUID(f.get("agent_id", ""))
    except ValueError:
        agent_id = None
    uploads = [
        work.Upload(name, kind, data)
        for key, (name, kind, data) in form.files.items()
        if key.split("#")[0] == "files" and data
    ]
    try:
        with db.begin_nested():
            task_id = work.give(db, actor, agent_id, f.get("request", ""), uploads)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _tasks_context(db, actor, "waiting", values=f, errors=_errors(exc))
        return _render(request, "agents/tasks.html", context, 422)
    return _see_other(f"/agents/tasks/{task_id}")


def _lines_field(db: Session, v: work.View, d: Any, f: drafting.FormField) -> dict[str, Any]:
    """A lines field (18e): its rows and an empty one to add, each cell with its choices."""
    options = {
        c.name: (
            drafting.attachment_choices(v.task)
            if c.kind == "attachment"
            else (c.choices(db) if c.choices else [])
        )
        for c in f.columns
    }
    found = drafting.rows(d.values, f.name)
    shown = f"{len(found)} line{'s' if len(found) != 1 else ''}" if found else ""
    return {
        "f": f,
        "options": options,
        "value": d.values.get(f.name, ""),
        "rows": [*found, {}] if d.status == "pending" else found,
        "shown": shown,
    }


def _draft_forms(db: Session, v: work.View) -> list[dict[str, Any]]:
    """Each draft with its kind's fields and their choices, for the cards."""
    out = []
    for d in v.drafts:
        kind = drafting.KINDS.get(d.kind)
        fields = []
        for f in kind.fields if kind else ():
            options = f.choices(db) if f.choices else []
            if f.kind == "attachment":
                options = drafting.attachment_choices(v.task)
            value = str(d.values.get(f.name, "") or "")
            if f.kind == "lines":
                fields.append(_lines_field(db, v, d, f))
                continue
            fields.append(
                {
                    "f": f,
                    "options": options,
                    "value": value,
                    "shown": drafting.describe(value, options) if value else "",
                }
            )
        left = None
        if d.status == "pending":
            age = (clock.now() - d.created_at).days
            left = max(0, common.settings(db).draft_days - age)
        out.append({"d": d, "kind": kind, "fields": fields, "expires_in": left})
    return out


def _task_context(db: Session, actor: Actor, task_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    v = work.get(db, actor, task_id)
    return {
        "drafts": _draft_forms(db, v),
        "file_states": work.file_states(db, v.task),
        "pending": sum(1 for d in v.drafts if d.status == "pending"),
        "draft_errors": {},
        "open_draft": None,
        "shell": _shell(db, actor, "Tasks", "Tasks", v.task.number),
        "v": v,
        "t": v.task,
        "as_html": as_html,
        "values": {},
        "errors": {},
        "notice": None,
        "page_title": v.task.number,
        **_labels(),
        **extra,
    }


@router.get("/agents/tasks/{task_id:uuid}", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def task_page(
    request: Request, db: Db, actor: CurrentActor, task_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    context = _task_context(db, actor, task_id, notice=NOTICES.get(notice))
    return _render(request, "agents/task.html", context)


@router.get("/agents/tasks/{task_id:uuid}/timeline", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def task_timeline(
    request: Request, db: Db, actor: CurrentActor, task_id: uuid.UUID
) -> HTMLResponse:
    """The timeline alone, polled while the agent works (htmx)."""
    return _render(request, "agents/_timeline.html", _task_context(db, actor, task_id))


def _task_action(
    request: Request, db: Session, actor: Actor, task_id: uuid.UUID, f: dict[str, str], action: Any
) -> Response:
    try:
        with db.begin_nested():
            action()
    except (ValidationFailed, Conflict, PermissionDenied, NotFound) as exc:
        if isinstance(exc, NotFound):
            raise
        context = _task_context(db, actor, task_id, values=f, errors=_errors(exc))
        return _render(request, "agents/task.html", context, 422)
    return _see_other(f"/agents/tasks/{task_id}")


@router.post("/agents/tasks/{task_id:uuid}/reply", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def reply_to_task(
    request: Request, db: Db, actor: CurrentActor, task_id: uuid.UUID, f: Fields
) -> Response:
    return _task_action(
        request, db, actor, task_id, f, lambda: work.reply(db, actor, task_id, f.get("reply", ""))
    )


@router.post("/agents/tasks/{task_id:uuid}/carry-on", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def carry_on(
    request: Request, db: Db, actor: CurrentActor, task_id: uuid.UUID, f: Fields
) -> Response:
    go_on = f.get("go_on") == "1"
    return _task_action(
        request, db, actor, task_id, f, lambda: work.carry_on(db, actor, task_id, go_on=go_on)
    )


@router.post("/agents/tasks/{task_id:uuid}/cancel", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def cancel_task(
    request: Request, db: Db, actor: CurrentActor, task_id: uuid.UUID, f: Fields
) -> Response:
    return _task_action(request, db, actor, task_id, f, lambda: work.cancel(db, actor, task_id))


# ------------------------------------------------------------------ drafts (18b)


@router.post("/agents/drafts/{draft_id:uuid}/confirm", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def confirm_draft(
    request: Request, db: Db, actor: CurrentActor, draft_id: uuid.UUID, f: Fields
) -> Response:
    task_id = work.draft_task_id(db, actor, draft_id)
    submitted = {k[2:]: v for k, v in f.items() if k.startswith("f_")}
    try:
        with db.begin_nested():
            work.confirm(db, actor, draft_id, submitted)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        with db.begin_nested():
            work.remember_problem(db, draft_id, submitted, exc)
        context = _task_context(
            db,
            actor,
            task_id,
            draft_errors={draft_id: _errors(exc)},
            open_draft=draft_id,
        )
        return _render(request, "agents/task.html", context, 422)
    return _see_other(f"/agents/tasks/{task_id}?notice=confirmed")


@router.post("/agents/drafts/{draft_id:uuid}/discard", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def discard_draft(request: Request, db: Db, actor: CurrentActor, draft_id: uuid.UUID) -> Response:
    task_id = work.draft_task_id(db, actor, draft_id)
    try:
        with db.begin_nested():
            work.discard(db, actor, draft_id)
    except (Conflict, PermissionDenied) as exc:
        context = _task_context(db, actor, task_id, errors=_errors(exc))
        return _render(request, "agents/task.html", context, 422)
    return _see_other(f"/agents/tasks/{task_id}?notice=discarded")


@router.post("/agents/tasks/{task_id:uuid}/confirm-all", response_class=HTMLResponse)
@requires(common.GIVE)
@screen("agents.task")
def confirm_all(request: Request, db: Db, actor: CurrentActor, task_id: uuid.UUID) -> Response:
    with db.begin_nested():
        result = work.confirm_all(db, actor, task_id)
    if result.stopped_at is not None:
        context = _task_context(
            db,
            actor,
            task_id,
            notice=(f"Confirmed {result.confirmed}. " if result.confirmed else None),
            draft_errors={result.stopped_at.id: {"form": result.problem or ""}},
            open_draft=result.stopped_at.id,
        )
        return _render(request, "agents/task.html", context, 422)
    return _see_other(f"/agents/tasks/{task_id}?notice=all")


# ------------------------------------------------------------------ settings


def _settings_context(
    db: Session, actor: Actor, selected: uuid.UUID | None, *, new: bool = False, **extra: Any
) -> dict[str, Any]:
    agents = setup.list_agents(db, actor)
    current = None
    if not new:
        current = next((a.agent for a in agents if a.agent.id == selected), None)
        if current is None and agents:
            current = agents[0].agent
    values = (
        {
            "name": current.name,
            "job": current.job,
            "instructions": current.instructions,
            "role_id": str(current.role_id or ""),
            "is_active": current.is_active,
        }
        if current
        else {"is_active": True}
    )
    limits = common.settings(db)
    return {
        "shell": _shell(db, actor, "Agents", "Settings"),
        "agents": agents,
        "current": current,
        "new": new or not agents,
        "roles": setup.role_choices(db),
        "values": values,
        "limits": {
            "task_cap": limits.task_cap,
            "step_cap": limits.step_cap,
            "draft_days": limits.draft_days,
            "file_days": limits.file_days,
        },
        "usage": setup.usage(db, actor),
        "errors": {},
        "section": "",
        "notice": None,
        "page_title": "Agents",
        **extra,
    }


@router.get("/agents/settings", response_class=HTMLResponse)
@requires(common.MANAGE)
@screen("agents.settings")
def settings_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    agent: str = "",
    new: str = "",
    notice: str = "",
) -> HTMLResponse:
    selected = None
    try:
        selected = uuid.UUID(agent) if agent else None
    except ValueError:
        selected = None
    context = _settings_context(db, actor, selected, new=new == "1", notice=NOTICES.get(notice))
    return _render(request, "agents/settings.html", context)


def _agent_input(f: dict[str, str]) -> AgentInput:
    return AgentInput(
        name=f.get("name", ""),
        job=f.get("job", ""),
        instructions=f.get("instructions", ""),
        role_id=f.get("role_id", ""),
        is_active=f.get("is_active") == "on",
    )


@router.post("/agents/settings/agents", response_class=HTMLResponse)
@requires(common.MANAGE)
@screen("agents.settings")
def create_agent(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            agent_id = setup.save(db, actor, None, _agent_input(f))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _settings_context(db, actor, None, new=True, section="agent", errors=_errors(exc))
        context["values"] = {**f, "is_active": f.get("is_active") == "on"}
        return _render(request, "agents/settings.html", context, 422)
    return _see_other(f"/agents/settings?agent={agent_id}&notice=saved")


@router.post("/agents/settings/agents/{agent_id:uuid}", response_class=HTMLResponse)
@requires(common.MANAGE)
@screen("agents.settings")
def update_agent(
    request: Request, db: Db, actor: CurrentActor, agent_id: uuid.UUID, f: Fields
) -> Response:
    try:
        with db.begin_nested():
            setup.save(db, actor, agent_id, _agent_input(f))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _settings_context(db, actor, agent_id, section="agent", errors=_errors(exc))
        context["values"] = {**f, "is_active": f.get("is_active") == "on"}
        return _render(request, "agents/settings.html", context, 422)
    return _see_other(f"/agents/settings?agent={agent_id}&notice=saved")


@router.post("/agents/settings/limits", response_class=HTMLResponse)
@requires(common.MANAGE)
@screen("agents.settings")
def save_limits(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            setup.save_limits(
                db,
                actor,
                f.get("task_cap", ""),
                f.get("step_cap", ""),
                draft_days=f.get("draft_days", ""),
                file_days=f.get("file_days", ""),
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _settings_context(db, actor, None, section="limits", errors=_errors(exc))
        context["limits"] = {
            "task_cap": f.get("task_cap", ""),
            "step_cap": f.get("step_cap", ""),
            "draft_days": f.get("draft_days", ""),
            "file_days": f.get("file_days", ""),
        }
        return _render(request, "agents/settings.html", context, 422)
    return _see_other("/agents/settings?notice=limits#limits")
