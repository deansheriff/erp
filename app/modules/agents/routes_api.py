"""AI workforce for the phone app (ADR 0041, stage 18g): give an agent a task with photos,
follow it, answer its questions, confirm or discard its drafts and copy its replies, as on
the Tasks page. Line items on a draft are shown but edited on the web. The agent services
do the work; this module only translates."""

import html
import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login
from app.core import clock
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files.web import ReceivedUpload, upload_files
from app.identity.schemas import Actor
from app.modules.agents import common, work
from app.modules.agents import files as agent_files
from app.modules.agents.models import AgentDraft, AgentReply, AgentTask, TaskEvent
from app.modules.agents.routes_web import TAB_LABELS, as_html
from app.modules.agents.tools import drafting
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/agents", tags=["agents"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Uploads = Annotated[
    ReceivedUpload, Depends(upload_files(agent_files.MAX_BYTES, agent_files.MAX_FILES))
]
WAITING_LABELS = {"question": "Needs your answer", "drafts": "Drafts to confirm"}
# Fields the phone edits; line tables are shown and edited on the web.
NOT_ON_PHONE = ("lines", "hidden")
_STATUS = {ValidationFailed: 422, Conflict: 409, PermissionDenied: 403}


def plain(text: str) -> str:
    """An agent's message (simple Markdown) as plain text for the phone: lists as
    bullets, table cells spaced out, no markup."""
    out = re.sub(r">\s+<", "><", as_html(text))
    out = re.sub(r"<li>", "• ", out)
    out = re.sub(r"</(p|ul|ol|table)>", "\n\n", out)
    out = re.sub(r"</(li|tr|h\d)>|<br\s*/?>", "\n", out)
    out = re.sub(r"</t[dh]>", "   ", out)
    out = html.unescape(re.sub(r"<[^>]+>", "", out))
    out = "\n".join(line.rstrip() for line in out.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def _badge(t: AgentTask) -> dict[str, str]:
    if t.status == "waiting":
        return {
            "label": WAITING_LABELS.get(t.waiting_for or "", "Needs a go-ahead"),
            "tone": "warning",
        }
    return {"label": common.STATUS_LABELS[t.status], "tone": common.STATUS_TONES[t.status]}


def _row(t: AgentTask, agent: str) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "number": t.number,
        "agent": agent,
        "request": t.request[:300],
        "status": t.status,
        "waiting_for": t.waiting_for,
        "badge": _badge(t),
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


def _error(exc: ValidationFailed | Conflict | PermissionDenied) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": exc.code, "message": exc.message}}
    if isinstance(exc, ValidationFailed) and exc.field_errors:
        body["error"]["fields"] = exc.field_errors
    status = next((s for cls, s in _STATUS.items() if isinstance(exc, cls)), 400)
    return JSONResponse(body, status_code=status)


# ------------------------------------------------------------------ tasks


@api.get("/summary")
@requires_login
def summary(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """For the More tab: whether this person may give tasks, and how many wait for them."""
    if not common.can(db, actor, common.GIVE):
        return {"can_give": False, "waiting": 0}
    _, counts = work.mine(db, actor, "waiting")
    return {"can_give": True, "waiting": counts.get("waiting", 0)}


@api.get("/tasks")
@requires(common.GIVE)
def tasks(db: Db, actor: CurrentActor, tab: str = "waiting") -> dict[str, Any]:
    tab = tab if tab in TAB_LABELS else "waiting"
    rows, counts = work.mine(db, actor, tab)
    limits = common.settings(db)
    return {
        "tab": tab,
        "tabs": [{"key": k, "label": v, "count": counts.get(k, 0)} for k, v in TAB_LABELS.items()],
        "tasks": [_row(r.task, r.agent) for r in rows],
        "agents": [
            {"id": str(c.agent.id), "name": c.agent.name, "job": c.agent.job, "areas": c.areas}
            for c in work.choices(db, actor)
        ],
        "problem": work.problem(db),
        "tasks_left": work.tasks_left(db, actor),
        "task_cap": limits.task_cap,
        "max_files": agent_files.MAX_FILES,
        "file_days": limits.file_days,
    }


@api.post("/tasks")
@requires(common.GIVE)
def give(db: Db, actor: CurrentActor, form: Uploads) -> dict[str, Any]:
    """Multipart: `agent_id`, `request` and up to five `files` (photos)."""
    if form.errors:
        raise ValidationFailed(field_errors={"files": "; ".join(form.errors.values())})
    f = form.fields
    try:
        agent_id: uuid.UUID | None = uuid.UUID(f.get("agent_id", ""))
    except ValueError:
        agent_id = None
    uploads = [
        work.Upload(name, kind, data)
        for key, (name, kind, data) in form.files.items()
        if key.split("#")[0] == "files" and data
    ]
    task_id = work.give(db, actor, agent_id, f.get("request", ""), uploads)
    return {"id": str(task_id)}


def _event(e: TaskEvent, states: dict[str, tuple[str, str]]) -> dict[str, Any]:
    data = e.data or {}
    agent_text = e.kind in ("message", "result", "question")
    return {
        "id": str(e.id),
        "kind": e.kind,
        "text": plain(e.text) if agent_text else e.text,
        "created_at": e.created_at.isoformat(),
        "drafted": bool(data.get("drafted")),
        "links": [{"label": link["label"], "url": link["url"]} for link in data.get("links", [])],
        "files": [
            {
                "id": a["id"],
                "name": a["name"],
                "size": a.get("size"),
                "state": states.get(a["id"], ("neutral", ""))[1],
                "tone": states.get(a["id"], ("neutral", ""))[0],
            }
            for a in data.get("files", [])
        ],
    }


def _options(db: Session, task: AgentTask, f: drafting.FormField) -> list[tuple[str, str]]:
    if f.kind == "attachment":
        return drafting.attachment_choices(task)
    return f.choices(db) if f.choices else []


def _draft(db: Session, task: AgentTask, d: AgentDraft) -> dict[str, Any]:
    kind = drafting.KINDS.get(d.kind)
    fields, lines = [], []
    for f in kind.fields if kind else ():
        if f.kind == "hidden":
            continue
        if f.kind == "lines":
            shown = {c.name: _options(db, task, c) for c in f.columns if c.kind != "hidden"}
            lines.append(
                {
                    "name": f.name,
                    "label": f.label,
                    "columns": [
                        {"name": c.name, "label": c.label} for c in f.columns if c.name in shown
                    ],
                    "rows": [
                        {
                            name: drafting.describe(str(row.get(name, "") or ""), options)
                            for name, options in shown.items()
                        }
                        for row in drafting.rows(d.values, f.name)
                    ],
                }
            )
            continue
        options = _options(db, task, f)
        value = "" if f.blank else str(d.values.get(f.name, "") or "")
        fields.append(
            {
                "name": f.name,
                "label": f.label,
                "kind": f.kind,
                "required": f.required,
                "blank": f.blank,
                "hint": f.hint,
                "value": value,
                "shown": drafting.describe(value, options) if value else "",
                "options": [{"value": v, "label": label} for v, label in options],
                "suggested": f.name in d.suggested,
            }
        )
    expires_in = None
    if d.status == "pending":
        age = (clock.now() - d.created_at).days
        expires_in = max(0, common.settings(db).draft_days - age)
    return {
        "id": str(d.id),
        "position": d.position,
        "noun": kind.noun if kind else d.kind,
        "title": d.title,
        "status": d.status,
        "note": d.note,
        "error": d.error,
        "link": d.link,
        "expires_in": expires_in,
        "fields": fields,
        "lines": lines,
    }


def _reply(r: AgentReply) -> dict[str, Any]:
    return {
        "position": r.position,
        "recipient": r.recipient,
        "language": r.language,
        "body": r.body,
        "figures": [
            {"label": f.get("label", ""), "value": f.get("value", ""), "link": f.get("link")}
            for f in r.figures
        ],
        "note": r.note,
    }


def task_json(db: Session, actor: Actor, task_id: uuid.UUID) -> dict[str, Any]:
    v = work.get(db, actor, task_id)
    t = v.task
    states = work.file_states(db, t)
    working = t.status in ("queued", "working")
    if t.status == "waiting" and t.waiting_for == "question":
        composer = "answer"
    elif t.status == "done" or t.waiting_for == "drafts":
        composer = "more"
    else:
        composer = None
    events = [_event(e, states) for e in v.events]
    if t.status == "waiting" and t.waiting_for in ("question", "steps"):
        last = next((e for e in reversed(events) if e["kind"] == "question"), None)
        if last is not None:
            last["open"] = True
    return {
        "task": {
            **_row(t, v.agent.name),
            "request": t.request,
            "error": t.error,
            "working": working,
            "checking_files": working
            and any(label == "Checking for viruses…" for _, label in states.values()),
            "can_cancel": t.status in common.OPEN,
            "carry_on": t.status == "waiting" and t.waiting_for == "steps",
            "composer": composer,
            "web_url": f"/agents/tasks/{t.id}",
        },
        "agent": {"name": v.agent.name, "job": v.agent.job, "areas": v.areas},
        "tasks_left": v.tasks_left,
        "events": events,
        "drafts": [_draft(db, t, d) for d in v.drafts],
        "pending": sum(1 for d in v.drafts if d.status == "pending"),
        "replies": [_reply(r) for r in v.replies],
    }


@api.get("/tasks/{task_id}")
@requires(common.GIVE)
def task(db: Db, actor: CurrentActor, task_id: uuid.UUID) -> dict[str, Any]:
    return task_json(db, actor, task_id)


class ReplyIn(BaseModel):
    text: str = Field(default="", max_length=8000)


class CarryOnIn(BaseModel):
    go_on: bool


@api.post("/tasks/{task_id}/reply")
@requires(common.GIVE)
def reply(db: Db, actor: CurrentActor, task_id: uuid.UUID, body: ReplyIn) -> dict[str, Any]:
    """Answer the agent's question, or add more to the task."""
    work.reply(db, actor, task_id, body.text)
    return task_json(db, actor, task_id)


@api.post("/tasks/{task_id}/carry-on")
@requires(common.GIVE)
def carry_on(db: Db, actor: CurrentActor, task_id: uuid.UUID, body: CarryOnIn) -> dict[str, Any]:
    work.carry_on(db, actor, task_id, go_on=body.go_on)
    return task_json(db, actor, task_id)


@api.post("/tasks/{task_id}/cancel")
@requires(common.GIVE)
def cancel(db: Db, actor: CurrentActor, task_id: uuid.UUID) -> dict[str, Any]:
    work.cancel(db, actor, task_id)
    return task_json(db, actor, task_id)


# ------------------------------------------------------------------ drafts


class ConfirmIn(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)


def _editable(draft: AgentDraft) -> set[str]:
    kind = drafting.KINDS.get(draft.kind)
    return {f.name for f in kind.fields if f.kind not in NOT_ON_PHONE} if kind else set()


@api.post("/drafts/{draft_id}/confirm", response_model=None)
@requires(common.GIVE)
def confirm(
    db: Db, actor: CurrentActor, draft_id: uuid.UUID, body: ConfirmIn
) -> dict[str, Any] | JSONResponse:
    """Confirm a draft with the person's corrections and filled blanks (`values`, by field
    name). Line items aren't changed here. A problem keeps the draft pending with the
    reason, as on the web."""
    task_id = work.draft_task_id(db, actor, draft_id)
    draft = db.get(AgentDraft, draft_id)
    if draft is None:
        raise NotFound()
    allowed = _editable(draft)
    submitted = {k: v[:4000] for k, v in body.values.items() if k in allowed}
    try:
        with db.begin_nested():
            work.confirm(db, actor, draft_id, submitted)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        with db.begin_nested():
            work.remember_problem(db, draft_id, submitted, exc)
        return _error(exc)
    return task_json(db, actor, task_id)


@api.post("/drafts/{draft_id}/discard")
@requires(common.GIVE)
def discard(db: Db, actor: CurrentActor, draft_id: uuid.UUID) -> dict[str, Any]:
    task_id = work.draft_task_id(db, actor, draft_id)
    work.discard(db, actor, draft_id)
    return task_json(db, actor, task_id)


@api.post("/tasks/{task_id}/confirm-all")
@requires(common.GIVE)
def confirm_all(db: Db, actor: CurrentActor, task_id: uuid.UUID) -> dict[str, Any]:
    """Confirm every pending draft in order, stopping at the first problem."""
    with db.begin_nested():
        result = work.confirm_all(db, actor, task_id)
    out = task_json(db, actor, task_id)
    out["confirmed"] = result.confirmed
    out["stopped_at"] = str(result.stopped_at.id) if result.stopped_at else None
    out["problem"] = result.problem
    return out
