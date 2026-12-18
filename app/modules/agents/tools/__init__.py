"""Agents' tools (ADR 0041). Each is a thin wrapper over a module's service, declaring the
permission it needs and the kind of data it sends to the provider.

- **Offered** to the model only when the person who gave the task holds the permission,
  the agent's role holds it at least as widely (or as widely as the tool reaches: a tool
  reading only the person's own records needs Self), and the data kind is accepted.
- **Run as the person**, so the module's own scope rules apply; with the check above, an
  agent never reaches more than either of them.
- **Output** carries only the fields the tool chooses: never pay, bank or statutory
  fields, and personal details only when that kind is accepted.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.authz import engine
from app.authz.permissions import Scope
from app.identity.schemas import Actor


@dataclass(frozen=True, slots=True)
class Context:
    db: Session
    asker: Actor
    today: date
    kinds: frozenset[str]  # data kinds accepted to leave
    task_id: Any = None  # the task drafts go on (18b)

    def allows(self, kind: str) -> bool:
        return kind in self.kinds


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    permission: str
    kind: str  # the data kind it sends
    area: str  # what people see: People, Leave, Expenses, Customers…
    label: Callable[[dict[str, Any]], str]  # the timeline line: what it looked up
    run: Callable[[Context, dict[str, Any]], dict[str, Any]]
    reads: bool = True
    # The widest reach the tool ever uses. A tool reading only the person's own records
    # says Self, so both holding the permission at any scope is enough.
    reach: Scope | None = None
    # A tool that reads and writes no records (a reply to copy, 18f) needs only the
    # person's permission, not the agent's.
    asker_only: bool = False


@dataclass(slots=True)
class Registry:
    tools: dict[str, Tool] = field(default_factory=dict)

    def add(self, tool: Tool) -> None:
        if tool.name in self.tools:
            raise ValueError(f"duplicate tool {tool.name}")
        self.tools[tool.name] = tool


REGISTRY = Registry()


def register(tool: Tool) -> Tool:
    REGISTRY.add(tool)
    return tool


def offered(db: Session, *, asker_id: Any, agent_user_id: Any, kinds: frozenset[str]) -> list[Tool]:
    """The tools this agent may use for this person: both hold the permission (the agent
    at least as widely) and the data kind is accepted."""
    asker = engine.load_grants(db, asker_id)
    agent = engine.load_grants(db, agent_user_id)
    out = []
    for tool in REGISTRY.tools.values():
        mine, theirs = asker.widest(tool.permission), agent.widest(tool.permission)
        if mine is None:
            continue
        if tool.asker_only:
            if tool.kind in kinds:
                out.append(tool)
            continue
        if theirs is None:
            continue
        needed = mine if tool.reach is None else min(mine, tool.reach, key=lambda s: s.rank)
        if theirs.rank < needed.rank:
            continue
        if tool.kind not in kinds:
            continue
        out.append(tool)
    return sorted(out, key=lambda t: t.name)


def output_text(data: dict[str, Any]) -> str:
    """A tool's result as the model sees it: compact JSON, capped."""
    text = json.dumps(data, default=str, ensure_ascii=False, separators=(",", ":"))
    return text[:12000]


def load() -> None:
    """Import every tool module so they register."""
    from app.modules.agents.tools import (  # noqa: F401, PLC0415
        finance_drafts,
        hr_drafts,
        lookups,
        replies,
    )
