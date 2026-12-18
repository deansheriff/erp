"""Drafts (ADR 0041, 18b). A drafting tool doesn't change anything: it stores the change
as a draft on the task, with a readable title and the values the agent filled in. The
person who gave the task opens it as a form, corrects anything, fills the blanks the
agent never sees (bank and statutory fields), and confirms it, which runs the module's
service as them. A later draft can name an earlier one ("draft:1") for something it
makes, such as the new employee to give a position to."""

import json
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
    # text, email, date, number, textarea, select, attachment; lines (a table, 18e) and
    # hidden (a column the person doesn't edit, like a bill line's order line)
    kind: str = "text"
    required: bool = False
    choices: Choices | None = None
    blank: bool = False  # sensitive: never offered to the agent; the person fills it
    hint: str = ""
    description: str = ""  # for the model
    # A "lines" field (18e) is a table: these are its columns. Its value is kept as JSON.
    columns: tuple["FormField", ...] = ()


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
    # Checks needing the person (18e): fills suggestions it makes itself (returns their
    # names, "lines.0.unit_price" for a cell) and adds notes, such as a possible duplicate.
    check: Callable[[Context, dict[str, str]], tuple[list[str], list[str]]] | None = None
    icon: str = "file-text"
    extra: dict[str, Any] = field(default_factory=dict)


KINDS: dict[str, DraftKind] = {}


def _schema(kind: DraftKind) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for f in kind.fields:
        if f.blank:
            continue
        if f.kind == "lines":
            props[f.name] = {
                "type": "array",
                "description": f.description or f.label,
                "items": {
                    "type": "object",
                    "properties": {
                        c.name: {"type": "string", "description": c.description or c.label}
                        for c in f.columns
                        if c.kind != "hidden"
                    },
                    "additionalProperties": False,
                },
            }
            continue
        props[f.name] = {"type": "string", "description": f.description or f.label}
    props["suggested"] = {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "The names of the fields above that you filled with your own suggestion rather "
            "than what the person said; for a line's cell, like lines.0.unit_price. They're "
            "marked for the person to check."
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
        tables = {f.name: f for f in kind.fields if f.kind == "lines"}
        values = {
            k: (_table(tables[k], v) if k in tables else str(v).strip()[:4000])
            for k, v in args.items()
            if k in allowed and v is not None
        }
        raw = args.get("suggested") or []
        suggested = sorted(
            {str(n) for n in raw if _suggestable(str(n), allowed)}
            if isinstance(raw, list)
            else set()
        )
        missing = [
            f.label for f in kind.fields if f.required and not f.blank and not values.get(f.name)
        ]
        if missing:
            return {"error": f"Give these first: {', '.join(missing)}."}
        notes = kind.prepare(ctx.db, values)
        notes += _attachments(ctx, kind, values)
        if kind.check is not None:
            filled, more = kind.check(ctx, values)
            suggested = sorted({*suggested, *filled})
            notes += more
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
                suggested=[n for n in suggested if _filled(values, n)],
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


def _suggestable(name: str, allowed: set[str]) -> bool:
    return name in allowed or (name.count(".") == 2 and name.split(".", 1)[0] in allowed)


def _filled(values: dict[str, str], name: str) -> bool:
    """Whether a field, or a line's cell ("lines.0.unit_price"), has a value."""
    if name.count(".") != 2:
        return bool(values.get(name))
    field, n, column = name.split(".")
    found = rows(values, field)
    return n.isdigit() and int(n) < len(found) and bool(found[int(n)].get(column))


MAX_ROWS = 50


def _table(f: FormField, raw: Any) -> str:
    """What the model sent for a lines field, as JSON rows of the columns' text."""
    names = {c.name for c in f.columns}
    out = []
    for row in raw if isinstance(raw, list) else []:
        if isinstance(row, dict):
            kept = {k: str(v).strip()[:400] for k, v in row.items() if k in names and v is not None}
            if any(kept.values()):
                out.append(kept)
    return json.dumps(out[:MAX_ROWS])


def rows(values: dict[str, str], name: str) -> list[dict[str, str]]:
    """A lines field's rows."""
    try:
        found = json.loads(values.get(name) or "[]")
    except ValueError:
        return []
    return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []


def set_rows(values: dict[str, str], name: str, found: list[dict[str, str]]) -> None:
    values[name] = json.dumps(found[:MAX_ROWS])


def pack(kind: DraftKind, submitted: dict[str, str]) -> dict[str, str]:
    """The confirm form's cells ("lines.0.description") gathered back into each lines
    field's JSON; rows left empty are dropped."""
    out = {k: v for k, v in submitted.items() if k.count(".") != 2}
    for f in kind.fields:
        if f.kind != "lines":
            continue
        found: dict[int, dict[str, str]] = {}
        for key, value in submitted.items():
            name, _, rest = key.partition(".")
            n, _, column = rest.partition(".")
            if name == f.name and n.isdigit() and column in {c.name for c in f.columns}:
                found.setdefault(int(n), {})[column] = str(value).strip()[:400]
        if found or f.name in submitted:
            kept = [found[n] for n in sorted(found) if any(found[n].values())]
            out[f.name] = json.dumps(kept[:MAX_ROWS])
    return out


def resolve_rows(
    db: Session,
    values: dict[str, str],
    name: str,
    columns: dict[str, tuple[Choices, str]],
) -> list[str]:
    """`resolve_choice` for each row's columns: names the agent gave become ids."""
    notes: list[str] = []
    found = rows(values, name)
    for n, row in enumerate(found, start=1):
        for column, (choices, label) in columns.items():
            cell = {"v": row.get(column, "")}
            for note in resolve_choice(db, cell, "v", choices, label):
                notes.append(f"Line {n}: {note}")
            row[column] = cell["v"]
    set_rows(values, name, found)
    return notes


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
