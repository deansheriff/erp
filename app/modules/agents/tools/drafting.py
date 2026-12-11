"""Drafts (ADR 0041, 18b). A drafting tool doesn't change anything: it stores the change
as a draft on the task, with a readable title and the values the agent filled in. The
person who gave the task opens it as a form, corrects anything, fills the blanks the
agent never sees (bank and statutory fields), and confirms it, which runs the module's
service as them. A later draft can name an earlier one ("draft:1") for something it
makes, such as the new employee to give a position to."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, ValidationFailed
from app.identity.schemas import Actor
from app.modules.agents.models import AgentDraft, AgentTask
from app.modules.agents.tools import Context, Tool, register

Choices = Callable[[Session], list[tuple[str, str]]]
Resolve = Callable[[str], uuid.UUID]


@dataclass(frozen=True, slots=True)
class FormField:
    name: str
    label: str
    kind: str = "text"  # text, email, date, number, textarea, select, attachment
    required: bool = False
    choices: Choices | None = None
    blank: bool = False  # sensitive: never offered to the agent; the person fills it
    hint: str = ""
    description: str = ""  # for the model


@dataclass(frozen=True, slots=True)
class DraftKind:
    tool: str
    noun: str
    fields: tuple[FormField, ...]
    title: Callable[[dict[str, str]], str]
    # Runs as the person on confirm: (db, actor, values, resolve) -> (id made, link).
    apply: Callable[[Session, Actor, dict[str, str], Resolve], tuple[str | None, str | None]]
    # Turns what the model sent (names) into form values (ids); returns notes for the
    # person about anything it couldn't match.
    prepare: Callable[[Session, dict[str, str]], list[str]] = lambda db, v: []
    icon: str = "file-text"
    extra: dict[str, Any] = field(default_factory=dict)


KINDS: dict[str, DraftKind] = {}


def _schema(kind: DraftKind) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for f in kind.fields:
        if f.blank:
            continue
        props[f.name] = {"type": "string", "description": f.description or f.label}
    props["suggested"] = {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "The names of the fields above that you filled with your own suggestion rather "
            "than what the person said. They're marked for the person to check."
        ),
    }
    return {
        "type": "object",
        "properties": props,
        "required": [f.name for f in kind.fields if f.required and not f.blank],
        "additionalProperties": False,
    }


def _make(kind: DraftKind) -> Callable[[Context, dict[str, Any]], dict[str, Any]]:
    def run(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
        if ctx.task_id is None:
            return {"error": "Drafts need a task."}
        allowed = {f.name for f in kind.fields if not f.blank}
        values = {
            k: str(v).strip()[:4000] for k, v in args.items() if k in allowed and v is not None
        }
        raw = args.get("suggested") or []
        suggested = sorted(
            {str(n) for n in raw if str(n) in allowed} if isinstance(raw, list) else set()
        )
        missing = [
            f.label for f in kind.fields if f.required and not f.blank and not values.get(f.name)
        ]
        if missing:
            return {"error": f"Give these first: {', '.join(missing)}."}
        notes = kind.prepare(ctx.db, values)
        notes += _attachments(ctx, kind, values)
        for f in kind.fields:
            values.setdefault(f.name, "")
        position = (
            ctx.db.scalar(
                select(func.max(AgentDraft.position)).where(AgentDraft.task_id == ctx.task_id)
            )
            or 0
        ) + 1
        title = kind.title(values)[:200]
        ctx.db.add(
            AgentDraft(
                task_id=ctx.task_id,
                position=position,
                kind=kind.tool,
                title=title,
                proposed=dict(values),
                values=dict(values),
                note="\n".join(notes) or None,
                suggested=[n for n in suggested if values.get(n)],
            )
        )
        ctx.db.flush()
        return {
            "drafted": title,
            "ref": f"draft:{position}",
            "notes": notes,
            "next": "Nothing has changed yet: the person will check and confirm it.",
        }

    return run


def _label(kind: DraftKind) -> Callable[[dict[str, Any]], str]:
    def label(args: dict[str, Any]) -> str:
        return f"Drafted: {kind.title({key: str(v) for key, v in args.items()})}"

    return label


def _attachments(ctx: Context, kind: DraftKind, values: dict[str, str]) -> list[str]:
    """Swap the name of a file attached to the task for a reference to it."""
    notes = []
    task = ctx.db.get(AgentTask, ctx.task_id) if ctx.task_id else None
    attached = [a for a in (task.attachments if task else []) if not a.get("removed")]
    for f in kind.fields:
        name = values.get(f.name, "")
        if f.kind != "attachment" or not name:
            continue
        found = [a for a in attached if a["name"].lower() == name.lower()]
        values[f.name] = f"file:{found[0]['id']}" if len(found) == 1 else ""
        if not found:
            notes.append(f"Couldn't find the attached file “{name}”.")
    return notes


def attachment_choices(task: AgentTask) -> list[tuple[str, str]]:
    return [(f"file:{a['id']}", a["name"]) for a in task.attachments if not a.get("removed")]


def draft_kind(
    kind: DraftKind, *, description: str, permission: str, data_kind: str, area: str
) -> DraftKind:
    KINDS[kind.tool] = kind
    register(
        Tool(
            name=kind.tool,
            description=description,
            parameters=_schema(kind),
            permission=permission,
            kind=data_kind,
            area=area,
            label=_label(kind),
            run=_make(kind),
            reads=False,
        )
    )
    return kind


# ------------------------------------------------------------------ helpers for kinds


def match(choices: list[tuple[str, str]], text: str) -> str | None:
    """The id of the choice whose label matches the text (case-insensitive), exactly or
    as the label's start; None when nothing or several match."""
    wanted = text.strip().lower()
    if not wanted:
        return None
    exact = [i for i, label in choices if label.strip().lower() == wanted]
    if len(exact) == 1:
        return exact[0]
    loose = [i for i, label in choices if wanted in label.lower()]
    return loose[0] if len(loose) == 1 else None


def resolve_choice(
    db: Session, values: dict[str, str], key: str, choices: Choices, label: str
) -> list[str]:
    """Swap a name the agent gave for its id; a note if it can't."""
    text = values.get(key, "")
    if not text or text.startswith("draft:"):
        return []
    options = choices(db)
    if text in {i for i, _ in options}:
        return []
    found = match(options, text)
    values[key] = found or ""
    return [] if found else [f"Couldn't find the {label} “{text}”; choose it before confirming."]


def parse_date(values: dict[str, str], key: str, errors: dict[str, str]) -> date | None:
    text = values.get(key, "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        errors[key] = "Enter a date like 2027-01-05."
        return None


def make_resolver(db: Session, task_id: uuid.UUID) -> Resolve:
    """Turns "draft:N" into what draft N made, once it's confirmed; any other value must
    already be an id."""

    def resolve(value: str) -> uuid.UUID:
        text = (value or "").strip()
        if text.startswith("file:"):  # only a file attached to this task
            task = db.get(AgentTask, task_id)
            ids = {a["id"] for a in (task.attachments if task else []) if not a.get("removed")}
            if text[5:] not in ids:
                raise ValidationFailed(field_errors={"form": "That file isn't on this task."})
            return uuid.UUID(text[5:])
        if text.startswith("draft:"):
            try:
                position = int(text.split(":", 1)[1])
            except ValueError:
                raise ValidationFailed(field_errors={"form": "That draft doesn't exist."}) from None
            earlier = db.scalars(
                select(AgentDraft).where(
                    AgentDraft.task_id == task_id, AgentDraft.position == position
                )
            ).first()
            if earlier is None or earlier.status != "confirmed" or not earlier.result_id:
                raise Conflict(
                    f"Confirm draft {position} ({earlier.title if earlier else '?'}) first."
                )
            return uuid.UUID(earlier.result_id)
        try:
            return uuid.UUID(text)
        except ValueError:
            raise ValidationFailed(
                field_errors={"form": "Choose who or what this is for."}
            ) from None

    return resolve


def describe(value: str, choices: list[tuple[str, str]]) -> str:
    """A value as the person reads it: a choice's label, or a draft reference."""
    if value.startswith("draft:"):
        return f"the new record from draft {value.split(':', 1)[1]}"
    return next((label for i, label in choices if i == value), value)
